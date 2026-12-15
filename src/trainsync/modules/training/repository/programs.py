"""Programs with their days and planned exercises, and their versions (ADR 0043); one active
program per user.

Every change of a program's content goes through `change`, one version per change. A writer of
programs locks the program rows it changes before its first write, in id order, so it holds no
`user_data_versions` row (ADR 0038) while it waits for another writer of the same user. A writer
of the user's Hevy workouts holds them `FOR KEY SHARE` first (`hold_shared`, P9.17)."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.training.models import (
    ChangeSource,
    Program,
    ProgramDay,
    ProgramExercise,
    ProgramVersion,
)
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
    snapshot_of,
)


@dataclass(frozen=True, slots=True)
class ProgramTree:
    program: Program
    days: list[tuple[ProgramDay, list[ProgramExercise]]]


class ProgramWithoutDaysError(Exception):
    """A content without days cannot be a program's content (`days_per_week` counts its days, 1
    to 7). No request can send one, but a stored version can hold it: migration 0026 wrote
    version 1 of a program that had no days as `[]` (P9.4's QA finding 2)."""


@dataclass(frozen=True, slots=True)
class WrittenVersion:
    """The program's version after a change: a new one, or the current one when the content was
    already the same (nothing written)."""

    version: int
    created: bool


@dataclass(frozen=True, slots=True)
class ChangedProgram:
    """The program of a day, its place in it, and when the first version of some sources was
    written."""

    program_id: int
    day_index: int
    first_change: datetime


class ProgramRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    async def get(self, program_id: int) -> Program | None:
        return await self._session.scalar(
            select(Program).where(Program.id == program_id, Program.user_id == self._user_id)
        )

    async def locked(self, program_id: int) -> Program | None:
        """The user's program as it is now, its row locked until the transaction ends. `change`
        takes this lock itself; a caller that makes the new content from the current one (an
        approval, P9.5) takes it before it reads."""
        return await self._session.scalar(
            select(Program)
            .where(Program.id == program_id, Program.user_id == self._user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def all(self) -> list[Program]:
        stmt = (
            select(Program)
            .where(Program.user_id == self._user_id)
            .order_by(Program.created_at.desc(), Program.id.desc())
        )
        return list(await self._session.scalars(stmt))

    async def active(self) -> Program | None:
        return await self._session.scalar(
            select(Program).where(Program.active, Program.user_id == self._user_id)
        )

    async def tree(self, program_id: int) -> ProgramTree | None:
        program = await self.get(program_id)
        if program is None:
            return None
        return ProgramTree(program, await self._days(program_id))

    async def _days(self, program_id: int) -> list[tuple[ProgramDay, list[ProgramExercise]]]:
        """The days by place with their planned exercises, as the database holds them now: also
        rows this session read before are read again."""
        days = list(
            await self._session.scalars(
                select(ProgramDay)
                .where(ProgramDay.program_id == program_id, ProgramDay.user_id == self._user_id)
                .order_by(ProgramDay.day_index)
                .execution_options(populate_existing=True)
            )
        )
        exercises = await self.day_exercises([d.id for d in days])
        return [(d, exercises.get(d.id, [])) for d in days]

    async def day(self, program_day_id: int) -> ProgramDay | None:
        return await self._session.scalar(
            select(ProgramDay).where(
                ProgramDay.id == program_day_id, ProgramDay.user_id == self._user_id
            )
        )

    async def day_exercises(self, day_ids: Sequence[int]) -> dict[int, list[ProgramExercise]]:
        rows = await self._session.scalars(
            select(ProgramExercise)
            .where(
                ProgramExercise.program_day_id.in_(day_ids),
                ProgramExercise.user_id == self._user_id,
            )
            .order_by(ProgramExercise.program_day_id, ProgramExercise.position)
            .execution_options(populate_existing=True)
        )
        grouped: dict[int, list[ProgramExercise]] = {}
        for row in rows:
            grouped.setdefault(row.program_day_id, []).append(row)
        return grouped

    async def versions(
        self, program_id: int, limit: int, before: int | None = None
    ) -> tuple[list[ProgramVersion], int | None]:
        """Up to `limit` versions of the program numbered below `before`, newest first, and the
        `before` of the next page (`None` on the last)."""
        stmt = (
            select(ProgramVersion)
            .where(ProgramVersion.program_id == program_id, ProgramVersion.user_id == self._user_id)
            .order_by(ProgramVersion.version.desc())
            .limit(limit + 1)
        )
        if before is not None:
            stmt = stmt.where(ProgramVersion.version < before)
        rows = list(await self._session.scalars(stmt))
        page = rows[:limit]
        return page, page[-1].version if len(rows) > limit else None

    async def version(self, program_id: int, number: int) -> ProgramVersion | None:
        return await self._session.scalar(
            select(ProgramVersion).where(
                ProgramVersion.program_id == program_id,
                ProgramVersion.version == number,
                ProgramVersion.user_id == self._user_id,
            )
        )

    async def versions_since(self, program_id: int, since: datetime) -> list[ProgramVersion]:
        """The version in force when `since` came, if there was one, and every later one, oldest
        first. A version written at that very moment is a later one. The first is what the second
        is compared with; what it holds has stood since it was written, or longer."""
        mine = and_(
            ProgramVersion.program_id == program_id, ProgramVersion.user_id == self._user_id
        )
        in_force = (
            select(func.max(ProgramVersion.version))
            .where(mine, ProgramVersion.created_at < since)
            .scalar_subquery()
        )
        stmt = (
            select(ProgramVersion)
            .where(mine, ProgramVersion.version >= func.coalesce(in_force, 1))
            .order_by(ProgramVersion.version)
        )
        return list(await self._session.scalars(stmt))

    async def changed_by(
        self, program_day_id: int, sources: Collection[ChangeSource]
    ) -> ChangedProgram | None:
        """The day's program when one of these sources wrote a version of it; None otherwise, as
        for most programs: asked before any version is read."""
        stmt = (
            select(ProgramDay.program_id, ProgramDay.day_index, func.min(ProgramVersion.created_at))
            .join(ProgramVersion, ProgramVersion.program_id == ProgramDay.program_id)
            .where(
                ProgramDay.id == program_day_id,
                ProgramDay.user_id == self._user_id,
                ProgramVersion.change_source.in_(sources),
            )
            .group_by(ProgramDay.id)
        )
        row = (await self._session.execute(stmt)).one_or_none()
        return None if row is None else ChangedProgram(*row)

    async def add(
        self, program: Program, days: Sequence[tuple[ProgramDay, Sequence[ProgramExercise]]]
    ) -> Program:
        """Insert a program with its days and exercises (ids are assigned on flush), and its
        version 1: the content of these rows, made by the user (ADR 0043)."""
        program.user_id = self._user_id
        program.current_version = 1
        self._session.add(program)
        await self._session.flush()
        await self._add_days(program.id, days)
        self._session.add(
            ProgramVersion(
                user_id=self._user_id,
                program_id=program.id,
                version=program.current_version,
                snapshot=snapshot_of(program, days).model_dump(mode="json"),
                change_source=ChangeSource.USER.value,
            )
        )
        await self._session.flush()
        return program

    async def change(
        self,
        program_id: int,
        content: ProgramSnapshot,
        *,
        source: ChangeSource,
        reason: str | None = None,
        restores: int | None = None,
    ) -> WrittenVersion | None:
        """Make `content` the program's content as its next version (ADR 0043); None when the
        program is not the user's.

        The program row is locked before anything is read or written, so two changes of one
        program take turns, and the second compares its content with what the first committed:
        nothing is written when they are equal, else the days are written by place and one
        version numbered `current_version + 1` records the content, its source, its reason and,
        for a revert, the number it restored. A content without days that differs from the
        current one raises `ProgramWithoutDaysError` before anything is written."""
        program = await self.locked(program_id)
        if program is None:
            return None
        days = await self._days(program_id)
        current = snapshot_of(program, days)
        if current == content:
            return WrittenVersion(program.current_version, created=False)
        if not content.days:
            raise ProgramWithoutDaysError(program_id)
        program.name, program.goal, program.weeks = content.name, content.goal.value, content.weeks
        program.days_per_week = len(content.days)
        number = program.current_version + 1
        program.current_version = number
        await self._write_days(program_id, days, current, content)
        self._session.add(
            ProgramVersion(
                user_id=self._user_id,
                program_id=program_id,
                version=number,
                snapshot=content.model_dump(mode="json"),
                change_source=source.value,
                reason=reason,
                restored_version=restores,
            )
        )
        await self._session.flush()
        return WrittenVersion(number, created=True)

    async def _write_days(
        self,
        program_id: int,
        days: Sequence[tuple[ProgramDay, Sequence[ProgramExercise]]],
        current: ProgramSnapshot,
        content: ProgramSnapshot,
    ) -> None:
        """A day is its place (ADR 0043): a kept place keeps its row, and its planned exercises
        unless they differ (nothing points at them); new places are added at the end and the
        places past the new end removed, their workouts' link becoming null."""
        for place, (row, _) in enumerate(days[: len(content.days)]):
            wanted = content.days[place]
            row.name, row.weekday, row.start_time = wanted.name, wanted.weekday, wanted.start_time
            if wanted.exercises != current.days[place].exercises:
                await self._session.execute(
                    delete(ProgramExercise).where(
                        ProgramExercise.program_day_id == row.id,
                        ProgramExercise.user_id == self._user_id,
                    )
                )
                await self._add_exercises(row.id, [_planned(e) for e in wanted.exercises])
        if len(days) > len(content.days):
            await self._session.execute(
                delete(ProgramDay).where(
                    ProgramDay.program_id == program_id,
                    ProgramDay.user_id == self._user_id,
                    ProgramDay.day_index >= len(content.days),
                )
            )
        added = list(enumerate(content.days))[len(days) :]
        await self._add_days(program_id, [_day(place, day) for place, day in added])

    async def _add_days(
        self, program_id: int, days: Sequence[tuple[ProgramDay, Sequence[ProgramExercise]]]
    ) -> None:
        for day, exercises in days:
            day.program_id = program_id
            day.user_id = self._user_id
            self._session.add(day)
            await self._session.flush()
            await self._add_exercises(day.id, exercises)

    async def _add_exercises(self, day_id: int, exercises: Sequence[ProgramExercise]) -> None:
        for position, exercise in enumerate(exercises):
            exercise.program_day_id = day_id
            exercise.position = position
            exercise.user_id = self._user_id
            self._session.add(exercise)
        await self._session.flush()

    async def activate(self, program_id: int) -> None:
        """Make this the user's only active program. The programs it changes, the active one and
        this one, are locked in id order before anything is written: an activation and a change
        of one of them take turns instead of deadlocking (ADR 0043)."""
        mine = Program.user_id == self._user_id
        await self._session.execute(
            select(Program.id)
            .where(mine, or_(Program.active, Program.id == program_id))
            .order_by(Program.id)
            .with_for_update()
        )
        await self._session.execute(
            update(Program)
            .where(mine, Program.active, Program.id != program_id)
            .values(active=False)
        )
        await self._session.execute(
            update(Program).where(mine, Program.id == program_id).values(active=True)
        )

    async def hold_shared(self) -> None:
        """Hold every program row of the user's `FOR KEY SHARE`, in id order, until the
        transaction ends: what a writer of the user's Hevy workouts does after its connection and
        before its first workout row (ADR 0040, "Routine push"; Q12 of docs/log/P9.17-brief.md).
        A program writer locks its rows `FOR UPDATE` before its first write (`change`,
        `activate`; a delete by its own row lock), so the two take turns: beside an edit that
        removes a day, a writer of a workout of that day deadlocked on the user's
        `user_data_versions` row (ADR 0038). Readers, and other Hevy writers, do not wait for
        it."""
        await self._session.execute(
            select(Program.id)
            .where(Program.user_id == self._user_id)
            .order_by(Program.id)
            .with_for_update(read=True, key_share=True)
        )

    async def delete(self, program_id: int) -> bool:
        result = await self._session.execute(
            delete(Program)
            .where(Program.id == program_id, Program.user_id == self._user_id)
            .returning(Program.id)
        )
        return result.scalar_one_or_none() is not None


def _day(place: int, day: SnapshotDay) -> tuple[ProgramDay, list[ProgramExercise]]:
    row = ProgramDay(day_index=place, name=day.name, weekday=day.weekday, start_time=day.start_time)
    return row, [_planned(e) for e in day.exercises]


def _planned(exercise: SnapshotExercise) -> ProgramExercise:
    return ProgramExercise(
        exercise_id=exercise.exercise_id,
        sets=exercise.sets,
        rep_min=exercise.rep_min,
        rep_max=exercise.rep_max,
        rest_seconds=exercise.rest_seconds,
        start_weight_kg=exercise.start_weight_kg,
        progression=exercise.progression.value,
    )
