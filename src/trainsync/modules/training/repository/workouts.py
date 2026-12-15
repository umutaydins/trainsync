"""Workouts and their sets: idempotent starts and set upserts by client id (ADR 0017), pages,
history and recent performances."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    ColumnElement,
    ScalarSelect,
    Select,
    and_,
    delete,
    func,
    literal_column,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.hevy.models import HevyWorkout
from trainsync.modules.training.models import (
    Program,
    ProgramDay,
    ProgramExercise,
    ProgramVersion,
    Workout,
    WorkoutSet,
    WorkoutSource,
)


@dataclass(frozen=True, slots=True)
class WorkoutKeyset:
    """Position after the last row of a page: `(started_at, id)` descending."""

    started_at: datetime
    id: int


@dataclass(frozen=True, slots=True)
class SetValues:
    exercise_id: int
    set_index: int
    reps: int
    weight_kg: Decimal
    completed_at: datetime
    rpe: Decimal | None = None
    is_warmup: bool = False
    rest_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class ImportedWorkout:
    """A workout another source owns (`source`), written by its client id (P9.14)."""

    client_id: uuid.UUID
    started_at: datetime
    ended_at: datetime
    notes: str
    source: WorkoutSource


# The columns of a set that a write gives; `user_id`, `client_id` and `workout_id` name the row.
SET_FIELDS = (
    "exercise_id",
    "set_index",
    "reps",
    "weight_kg",
    "rpe",
    "is_warmup",
    "completed_at",
    "rest_seconds",
)


def _set_fields(values: SetValues) -> dict[str, object]:
    return {name: getattr(values, name) for name in SET_FIELDS}


def _imported_fields(workout: ImportedWorkout) -> dict[str, object]:
    return {
        "client_id": workout.client_id,
        "started_at": workout.started_at,
        "ended_at": workout.ended_at,
        "notes": workout.notes,
        "source": workout.source.value,
    }


class WorkoutRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    def _mine(self) -> ColumnElement[bool]:
        return Workout.user_id == self._user_id

    async def get(self, workout_id: int) -> Workout | None:
        return await self._session.scalar(
            select(Workout).where(Workout.id == workout_id, self._mine())
        )

    async def start(
        self,
        client_id: uuid.UUID,
        started_at: datetime,
        program_day_id: int | None = None,
        notes: str = "",
    ) -> tuple[Workout, bool]:
        """Idempotent start by `client_id`: (workout, created). The first start wins; a repeat
        returns that workout unchanged, with the program version it started under (ADR 0043)."""
        stmt = (
            insert(Workout)
            .values(
                user_id=self._user_id,
                client_id=client_id,
                started_at=started_at,
                program_day_id=program_day_id,
                program_version_id=(
                    None if program_day_id is None else self._current_version(program_day_id)
                ),
                notes=notes,
            )
            .on_conflict_do_nothing(index_elements=[Workout.user_id, Workout.client_id])
            .returning(Workout.id)
        )
        created = await self._session.scalar(stmt) is not None
        workout = await self._session.scalar(
            select(Workout)
            .where(Workout.client_id == client_id, self._mine())
            .execution_options(populate_existing=True)
        )
        if workout is None:  # pragma: no cover - inserted or already there
            raise LookupError(client_id)
        return workout, created

    def _current_version(self, program_day_id: int) -> ScalarSelect[int]:
        """The version of the day's program that is current when the statement runs."""
        return (
            select(ProgramVersion.id)
            .join(
                Program,
                and_(
                    Program.id == ProgramVersion.program_id,
                    Program.current_version == ProgramVersion.version,
                ),
            )
            .join(ProgramDay, ProgramDay.program_id == Program.id)
            .where(ProgramDay.id == program_day_id, ProgramDay.user_id == self._user_id)
            .scalar_subquery()
        )

    async def open_workout(self) -> Workout | None:
        """The latest unfinished workout, if any."""
        stmt = (
            select(Workout)
            .where(Workout.ended_at.is_(None), self._mine())
            .order_by(Workout.started_at.desc(), Workout.id.desc())
            .limit(1)
        )
        return await self._session.scalar(stmt)

    async def latest_for_days(self, program_day_ids: Sequence[int]) -> Workout | None:
        """The most recent workout that followed one of these program days."""
        if not program_day_ids:
            return None
        stmt = (
            select(Workout)
            .where(Workout.program_day_id.in_(program_day_ids), self._mine())
            .order_by(Workout.started_at.desc(), Workout.id.desc())
            .limit(1)
        )
        return await self._session.scalar(stmt)

    async def finish(self, workout_id: int, ended_at: datetime) -> None:
        await self._session.execute(
            update(Workout)
            .where(Workout.id == workout_id, Workout.ended_at.is_(None), self._mine())
            .values(ended_at=ended_at)
        )

    async def delete(self, workout_id: int) -> bool:
        result = await self._session.execute(
            delete(Workout).where(Workout.id == workout_id, self._mine()).returning(Workout.id)
        )
        return result.scalar_one_or_none() is not None

    async def page(self, limit: int, after: WorkoutKeyset | None = None) -> list[Workout]:
        stmt: Select[Workout] = (
            select(Workout)
            .where(self._mine())
            .order_by(Workout.started_at.desc(), Workout.id.desc())
        )
        if after is not None:
            stmt = stmt.where(
                tuple_(Workout.started_at, Workout.id) < tuple_(after.started_at, after.id)
            )
        return list(await self._session.scalars(stmt.limit(limit)))

    async def sets(self, workout_ids: Sequence[int]) -> list[WorkoutSet]:
        stmt = (
            select(WorkoutSet)
            .where(WorkoutSet.workout_id.in_(workout_ids), WorkoutSet.user_id == self._user_id)
            .order_by(WorkoutSet.workout_id, WorkoutSet.completed_at, WorkoutSet.id)
        )
        return list(await self._session.scalars(stmt))

    async def put_set(
        self, workout_id: int, client_id: uuid.UUID, values: SetValues
    ) -> tuple[WorkoutSet, bool] | None:
        """Idempotent upsert by `client_id`: (row, created). A retry with the same id updates
        the same row; None if that id already belongs to another workout."""
        fields = _set_fields(values)
        values_stmt = insert(WorkoutSet).values(
            user_id=self._user_id, client_id=client_id, workout_id=workout_id, **fields
        )
        stmt = values_stmt.on_conflict_do_update(
            index_elements=[WorkoutSet.user_id, WorkoutSet.client_id],
            set_={name: values_stmt.excluded[name] for name in fields},
            where=WorkoutSet.workout_id == values_stmt.excluded.workout_id,
        ).returning(WorkoutSet.id, literal_column("xmax = 0", Boolean()).label("created"))
        row = (await self._session.execute(stmt)).one_or_none()
        if row is None:
            return None
        stored = await self._session.scalar(
            select(WorkoutSet)
            .where(WorkoutSet.id == row.id)
            .execution_options(populate_existing=True)
        )
        if stored is None:  # pragma: no cover - just returned by the upsert
            raise LookupError(row.id)
        return stored, bool(row.created)

    # Imported workouts (P9.14). The importer is the only writer of a workout whose `source` is
    # not `app`; the routes refuse to change one (`409 managed_by_hevy`).

    async def lock_imported(self, workout: ImportedWorkout) -> tuple[Workout, bool]:
        """The workout by client id, inserted if new (`ON CONFLICT DO NOTHING`), then held
        `FOR UPDATE` until the transaction ends: writers of one workout take turns.
        `True` when it was inserted."""
        inserted = await self._session.scalar(
            insert(Workout)
            .values(user_id=self._user_id, **_imported_fields(workout))
            .on_conflict_do_nothing(index_elements=[Workout.user_id, Workout.client_id])
            .returning(Workout.id)
        )
        held = await self._session.scalar(
            select(Workout)
            .where(Workout.client_id == workout.client_id, self._mine())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if held is None:  # pragma: no cover - inserted or already there
            raise LookupError(workout.client_id)
        return held, inserted is not None

    async def update_imported(self, workout_id: int, workout: ImportedWorkout) -> bool:
        """`started_at`, `ended_at`, `notes`, `source`, only where one differs; never
        `program_day_id` (`link_program_day` sets it once) or `strava_activity_id` (P9.15).
        `True` when the row changed."""
        fields = _imported_fields(workout)
        del fields["client_id"]
        current = Workout.__table__.c
        changed = await self._session.scalar(
            update(Workout)
            .where(
                Workout.id == workout_id,
                self._mine(),
                or_(*(current[name].is_distinct_from(value) for name, value in fields.items())),
            )
            .values(**fields)
            .returning(Workout.id)
            .execution_options(synchronize_session=False)
        )
        return changed is not None

    async def link_program_day(self, workout_id: int, program_day_id: int, version_id: int) -> bool:
        """The program day and version of an imported workout, set once: only while it has no day,
        as an app workout keeps the day and version it started with (ADR 0043). Only
        `modules/hevy/apply.py` writes it, for a Hevy workout started from a routine trainsync
        pushed (P9.17). A removed day clears it by its own `SET NULL`. `True` when the row
        changed."""
        changed = await self._session.scalar(
            update(Workout)
            .where(Workout.id == workout_id, self._mine(), Workout.program_day_id.is_(None))
            .values(program_day_id=program_day_id, program_version_id=version_id)
            .returning(Workout.id)
            .execution_options(synchronize_session=False)
        )
        return changed is not None

    async def link_strava_activity(self, workout_id: int, strava_activity_id: int | None) -> bool:
        """The workout's link to its Strava twin (`None`: none), only where it differs, so an
        equal link bumps no statistics version (ADR 0038). Only `modules/hevy/match.py` writes it,
        for Hevy workouts (P9.15). `True` when the row changed."""
        changed = await self._session.scalar(
            update(Workout)
            .where(
                Workout.id == workout_id,
                self._mine(),
                Workout.strava_activity_id.is_distinct_from(strava_activity_id),
            )
            .values(strava_activity_id=strava_activity_id)
            .returning(Workout.id)
            .execution_options(synchronize_session=False)
        )
        return changed is not None

    async def replace_imported_sets(
        self, workout_id: int, sets: Sequence[tuple[uuid.UUID, SetValues]]
    ) -> int:
        """Make the workout's sets exactly these: insert, or update where a value differs, by
        client id; delete its other sets. The rows written or deleted."""
        written = 0
        if sets:
            stmt = insert(WorkoutSet).values(
                [
                    {
                        "user_id": self._user_id,
                        "client_id": client_id,
                        "workout_id": workout_id,
                        **_set_fields(values),
                    }
                    for client_id, values in sets
                ]
            )
            current = WorkoutSet.__table__.c
            stmt = stmt.on_conflict_do_update(
                index_elements=[WorkoutSet.user_id, WorkoutSet.client_id],
                set_={name: stmt.excluded[name] for name in SET_FIELDS},
                # A set of another workout keeps its own; an equal set writes nothing, so the
                # statistics' version is not bumped (ADR 0038).
                where=(current.workout_id == stmt.excluded.workout_id)
                & or_(
                    *(current[name].is_distinct_from(stmt.excluded[name]) for name in SET_FIELDS)
                ),
            )
            written = len((await self._session.execute(stmt.returning(WorkoutSet.id))).all())
        others = delete(WorkoutSet).where(
            WorkoutSet.workout_id == workout_id, WorkoutSet.user_id == self._user_id
        )
        if sets:
            others = others.where(WorkoutSet.client_id.not_in([client_id for client_id, _ in sets]))
        deleted = len((await self._session.execute(others.returning(WorkoutSet.id))).all())
        return written + deleted

    async def lock(self, workout_id: int) -> Workout | None:
        """The user's workout `FOR UPDATE` (the re-projection)."""
        return await self._session.scalar(
            select(Workout)
            .where(Workout.id == workout_id, self._mine())
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def delete_imported(self, client_id: uuid.UUID, source: WorkoutSource) -> bool:
        """The user's workout of `source` with this client id, and by cascade its sets and its
        raw row. `False` when there is none."""
        deleted = await self._session.scalar(
            delete(Workout)
            .where(Workout.client_id == client_id, Workout.source == source.value, self._mine())
            .returning(Workout.id)
        )
        return deleted is not None

    async def delete_from(self, source: WorkoutSource) -> int:
        """Every workout of the user from `source` (the disconnect), and by cascade their sets.
        The workouts deleted."""
        deleted = await self._session.execute(
            delete(Workout)
            .where(Workout.source == source.value, self._mine())
            .returning(Workout.id)
        )
        return len(deleted.all())

    async def skipped_sets(self, workout_ids: Sequence[int]) -> dict[int, dict[str, int]]:
        """`hevy_workouts.skipped` of these workouts of the user's, by workout id; a workout
        without a raw row is absent."""
        if not workout_ids:
            return {}
        rows = await self._session.execute(
            select(HevyWorkout.workout_id, HevyWorkout.skipped).where(
                HevyWorkout.workout_id.in_(workout_ids), HevyWorkout.user_id == self._user_id
            )
        )
        return {workout_id: dict(skipped) for workout_id, skipped in rows}

    async def delete_set(self, workout_id: int, client_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            delete(WorkoutSet)
            .where(
                WorkoutSet.workout_id == workout_id,
                WorkoutSet.client_id == client_id,
                WorkoutSet.user_id == self._user_id,
            )
            .returning(WorkoutSet.id)
        )
        return result.scalar_one_or_none() is not None

    async def exercise_history(
        self,
        exercise_ids: Sequence[int] | None,
        before: datetime | None = None,
        exclude_workout_id: int | None = None,
        since: datetime | None = None,
    ) -> list[tuple[Workout, WorkoutSet]]:
        """Every logged set of these exercises (None: of all exercises) with its workout,
        oldest first; `since` ≤ started_at < `before`."""
        stmt = (
            select(Workout, WorkoutSet)
            .join(WorkoutSet, WorkoutSet.workout_id == Workout.id)
            .where(self._mine())
            .order_by(Workout.started_at, Workout.id, WorkoutSet.set_index, WorkoutSet.id)
        )
        if exercise_ids is not None:
            stmt = stmt.where(WorkoutSet.exercise_id.in_(exercise_ids))
        if since is not None:
            stmt = stmt.where(Workout.started_at >= since)
        if before is not None:
            stmt = stmt.where(Workout.started_at < before)
        if exclude_workout_id is not None:
            stmt = stmt.where(Workout.id != exclude_workout_id)
        result = await self._session.execute(stmt)
        return [(workout, workout_set) for workout, workout_set in result]

    async def last_performance(
        self, exercise_ids: Sequence[int], exclude_workout_id: int | None = None
    ) -> dict[int, list[WorkoutSet]]:
        """Per exercise, the working sets of the most recent other workout that logged it."""
        recent = await self.recent_performances(exercise_ids, 1, exclude_workout_id)
        return {exercise_id: sessions[0] for exercise_id, sessions in recent.items()}

    async def last_trained(
        self,
        exercise_ids: Sequence[int],
        *,
        program_id: int,
        program_day_id: int,
        exclude_workout_id: int | None = None,
    ) -> dict[int, datetime]:
        """Per exercise, the start of the last other workout that trained it at its place in this
        program day; an exercise without one is left out. Every workout with a working set of it
        counts, one without a program day included, but not one on another day of the program that
        plans the exercise too: that one trained the place there (ADR 0045)."""
        elsewhere = (
            select(ProgramExercise.id)
            .join(ProgramDay, ProgramDay.id == ProgramExercise.program_day_id)
            .where(
                ProgramDay.id == Workout.program_day_id,
                ProgramDay.id != program_day_id,
                ProgramDay.program_id == program_id,
                ProgramExercise.exercise_id == WorkoutSet.exercise_id,
            )
            .correlate(Workout, WorkoutSet)
            .exists()
        )
        stmt = (
            select(WorkoutSet.exercise_id, func.max(Workout.started_at))
            .join(Workout, Workout.id == WorkoutSet.workout_id)
            .where(
                WorkoutSet.user_id == self._user_id,
                WorkoutSet.exercise_id.in_(exercise_ids),
                WorkoutSet.is_warmup.is_(False),
                ~elsewhere,
            )
            .group_by(WorkoutSet.exercise_id)
        )
        if exclude_workout_id is not None:
            stmt = stmt.where(WorkoutSet.workout_id != exclude_workout_id)
        result = await self._session.execute(stmt)
        return {exercise_id: started_at for exercise_id, started_at in result}

    async def recent_performances(
        self, exercise_ids: Sequence[int], sessions: int, exclude_workout_id: int | None = None
    ) -> dict[int, list[list[WorkoutSet]]]:
        """Per exercise, the working sets of its `sessions` most recent other workouts,
        newest workout first."""
        conditions: list[ColumnElement[bool]] = [
            WorkoutSet.user_id == self._user_id,
            WorkoutSet.exercise_id.in_(exercise_ids),
            WorkoutSet.is_warmup.is_(False),
        ]
        if exclude_workout_id is not None:
            conditions.append(WorkoutSet.workout_id != exclude_workout_id)
        ranked = (
            select(
                WorkoutSet.id,
                func.dense_rank()
                .over(
                    partition_by=WorkoutSet.exercise_id,
                    order_by=(Workout.started_at.desc(), Workout.id.desc()),
                )
                .label("rank"),
            )
            .join(Workout, Workout.id == WorkoutSet.workout_id)
            .where(and_(*conditions))
            .subquery()
        )
        stmt = (
            select(WorkoutSet, ranked.c.rank)
            .join(ranked, ranked.c.id == WorkoutSet.id)
            .where(ranked.c.rank <= sessions)
            .order_by(WorkoutSet.exercise_id, ranked.c.rank, WorkoutSet.set_index, WorkoutSet.id)
        )
        grouped: dict[int, dict[int, list[WorkoutSet]]] = {}
        for row, rank in await self._session.execute(stmt):
            grouped.setdefault(row.exercise_id, {}).setdefault(rank, []).append(row)
        return {
            exercise_id: [by_rank[rank] for rank in sorted(by_rank)]
            for exercise_id, by_rank in grouped.items()
        }
