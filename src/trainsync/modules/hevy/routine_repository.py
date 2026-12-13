"""A user's Hevy routines: the mapping of the active program's days to the routines trainsync keeps
at Hevy (P9.17, ADR 0040, "Routine push"; ADR 0035: every read and write is the user's).

Answers are frozen dataclasses, never API schemas: the router builds those. Every write here runs
in a transaction that took the user's connection first (`HevyConnectionRepository.lock_live`): the
push is a writer of the user's Hevy rows (ADR 0040, "One user's Hevy writers take turns").
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.hevy.models import HevyConnection, HevyRoutine
from trainsync.modules.hevy.pacing import WriteKind, decide_write
from trainsync.modules.training.models import ProgramDay, ProgramVersion


@dataclass(frozen=True, slots=True)
class RoutineCounts:
    managed: int  # rows with a routine id: routines trainsync keeps up to date
    # Routines this connection made at Hevy that no row maps any more.
    unmanaged: int
    errors: int  # rows with a `last_error`
    pushed_at: datetime | None  # the latest write of a routine at Hevy


@dataclass(frozen=True, slots=True)
class LinkedDay:
    """The day a routine of the user's mapping stands for, and the version row of the program
    version it was last pushed with: what a Hevy workout started from it is projected with."""

    program_day_id: int
    program_version_id: int


@dataclass(frozen=True, slots=True)
class RoutineRow:
    program_day_id: int
    hevy_routine_id: str | None  # None: no routine made yet
    hevy_folder_id: int | None
    program_version: int
    payload_hash: bytes | None
    create_sent_at: datetime | None  # a create whose result is not stored
    last_error: str | None


class HevyRoutineRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    async def counts(self) -> RoutineCounts:
        """The user's routines, in one query. `unmanaged` is the connection's `routines_created`
        less the rows that hold a routine, never below 0: a row goes when its day is removed, its
        program deleted or another program becomes active, and its routine stays in Hevy."""
        created = (
            select(HevyConnection.routines_created)
            .where(HevyConnection.user_id == self._user_id)
            .scalar_subquery()
        )
        managed, errors, pushed_at, made = (
            await self._session.execute(
                select(
                    func.count().filter(HevyRoutine.hevy_routine_id.is_not(None)),
                    func.count().filter(HevyRoutine.last_error.is_not(None)),
                    func.max(HevyRoutine.pushed_at),
                    func.coalesce(created, 0),
                ).where(HevyRoutine.user_id == self._user_id)
            )
        ).one()
        return RoutineCounts(
            managed=managed,
            unmanaged=max(made - managed, 0),
            errors=errors,
            pushed_at=pushed_at,
        )

    async def rows(self) -> dict[int, RoutineRow]:
        """The user's rows by program day."""
        found = await self._session.scalars(
            select(HevyRoutine).where(HevyRoutine.user_id == self._user_id)
        )
        return {
            row.program_day_id: RoutineRow(
                row.program_day_id,
                row.hevy_routine_id,
                row.hevy_folder_id,
                row.program_version,
                row.payload_hash,
                row.create_sent_at,
                row.last_error,
            )
            for row in found
        }

    async def day_of(self, routine_id: str) -> LinkedDay | None:
        """The user's day of this Hevy routine and the version row its row names; `None` for a
        routine the user's mapping does not hold (another user's, one left unmanaged, or one not
        stored yet)."""
        row = (
            await self._session.execute(
                select(HevyRoutine.program_day_id, ProgramVersion.id)
                .join(
                    ProgramDay,
                    and_(
                        ProgramDay.id == HevyRoutine.program_day_id,
                        ProgramDay.user_id == self._user_id,
                    ),
                )
                .join(
                    ProgramVersion,
                    and_(
                        ProgramVersion.program_id == ProgramDay.program_id,
                        ProgramVersion.version == HevyRoutine.program_version,
                    ),
                )
                .where(
                    HevyRoutine.user_id == self._user_id, HevyRoutine.hevy_routine_id == routine_id
                )
            )
        ).one_or_none()
        return None if row is None else LinkedDay(row[0], row[1])

    async def remove_except(self, day_ids: Collection[int]) -> int:
        """Remove the rows of days outside `day_ids` (the active program's); their routines stay
        in Hevy and count as left unmanaged. Answers how many went."""
        stmt = delete(HevyRoutine).where(HevyRoutine.user_id == self._user_id)
        if day_ids:
            stmt = stmt.where(HevyRoutine.program_day_id.not_in(list(day_ids)))
        result = await self._session.execute(stmt.returning(HevyRoutine.program_day_id))
        return len(result.all())

    async def insert_missing(
        self, day_ids: Collection[int], version: int, folder_id: int | None
    ) -> None:
        """A row for each day without one, before any call: no routine yet, the program's folder
        if it has one. A row that exists stays as it is."""
        if not day_ids:
            return
        stmt = insert(HevyRoutine).values(
            [
                {
                    "user_id": self._user_id,
                    "program_day_id": day_id,
                    "program_version": version,
                    "hevy_folder_id": folder_id,
                }
                for day_id in sorted(day_ids)
            ]
        )
        await self._session.execute(stmt.on_conflict_do_nothing())

    async def set_version(self, day_ids: Collection[int], version: int) -> None:
        """The program's current version on these rows, without a call: a routine whose payload
        did not change stands for the new version too."""
        await self._session.execute(
            update(HevyRoutine)
            .where(self._days(day_ids), HevyRoutine.program_version != version)
            .values(program_version=version)
        )

    async def push_on(self) -> bool:
        found = await self._session.scalar(
            select(HevyConnection.push_routines).where(HevyConnection.user_id == self._user_id)
        )
        return bool(found)

    async def pace(self, kind: WriteKind, now: datetime) -> datetime | None:
        """Log one write of `kind` in the connection's sliding logs, if it fits Hevy's limit;
        else write nothing and answer when it will fit."""
        log = await self._session.scalar(
            select(HevyConnection.routine_writes).where(HevyConnection.user_id == self._user_id)
        )
        decision = decide_write(log or {}, kind, now)
        if decision.resume_at is None:
            await self._session.execute(
                update(HevyConnection)
                .where(HevyConnection.user_id == self._user_id)
                .values(routine_writes=decision.log)
            )
        return decision.resume_at

    async def mark_sent(self, day_ids: Collection[int], now: datetime) -> None:
        """The marker of a create about to be sent, committed before the call."""
        await self._session.execute(
            update(HevyRoutine).where(self._days(day_ids)).values(create_sent_at=now)
        )

    async def clear_marks(self, day_ids: Collection[int]) -> None:
        await self._session.execute(
            update(HevyRoutine).where(self._days(day_ids)).values(create_sent_at=None)
        )

    async def store_folder(self, day_ids: Collection[int], folder_id: int) -> None:
        """The program's folder, made or taken from Hevy's list, on every row of the program."""
        await self._session.execute(
            update(HevyRoutine)
            .where(self._days(day_ids))
            .values(hevy_folder_id=folder_id, create_sent_at=None)
        )

    async def store_created(self, day_id: int, routine_id: str, written: "Written") -> None:
        """A routine this connection made: its id right after the call, counted as made."""
        await self._session.execute(
            update(HevyRoutine)
            .where(self._days([day_id]))
            .values(hevy_routine_id=routine_id, create_sent_at=None, **written.values())
        )
        await self._count_created(1)

    async def store_taken(self, day_id: int, routine_id: str) -> None:
        """A routine a create made whose answer was not stored, found in Hevy's list: stored as
        made, with no hash, so the run writes trainsync's content into it."""
        await self._session.execute(
            update(HevyRoutine)
            .where(self._days([day_id]))
            .values(hevy_routine_id=routine_id, create_sent_at=None, payload_hash=None)
        )
        await self._count_created(1)

    async def store_updated(self, day_id: int, written: "Written") -> None:
        await self._session.execute(
            update(HevyRoutine).where(self._days([day_id])).values(**written.values())
        )

    async def store_refused(self, day_id: int, payload_hash: bytes, error: str) -> None:
        """A payload Hevy refused: the day's hash kept (its payload with the templates it leaves
        out, `payload_hash`), so the day is not sent again until the day changes."""
        await self._session.execute(
            update(HevyRoutine)
            .where(self._days([day_id]))
            .values(payload_hash=payload_hash, last_error=error, create_sent_at=None)
        )

    async def forget_routine(self, day_id: int) -> None:
        """Hevy no longer has the routine (the user deleted it in the app): the row loses it and
        it no longer counts as made."""
        await self._session.execute(
            update(HevyRoutine)
            .where(self._days([day_id]))
            .values(hevy_routine_id=None, payload_hash=None)
        )
        await self._count_created(-1)

    async def store_unsent(self, day_id: int, payload_hash: bytes, error: str) -> None:
        """A day with nothing to send: why, and its hash, so the same day is not tried again
        until it changes (A34); its routine and a create's marker stay as they are."""
        await self._session.execute(
            update(HevyRoutine)
            .where(self._days([day_id]))
            .values(payload_hash=payload_hash, last_error=error)
        )

    async def _count_created(self, change: int) -> None:
        await self._session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == self._user_id)
            .values(routines_created=func.greatest(HevyConnection.routines_created + change, 0))
        )

    def _days(self, day_ids: Collection[int]) -> ColumnElement[bool]:
        return and_(
            HevyRoutine.user_id == self._user_id, HevyRoutine.program_day_id.in_(list(day_ids))
        )


@dataclass(frozen=True, slots=True)
class Written:
    """What a routine written at Hevy leaves on its row."""

    payload_hash: bytes
    program_version: int
    pushed_at: datetime
    last_error: str | None  # `template_failed:<ids>` when an exercise was left out
    folder_id: int

    def values(self) -> dict[str, object]:
        return {
            "payload_hash": self.payload_hash,
            "program_version": self.program_version,
            "pushed_at": self.pushed_at,
            "last_error": self.last_error,
            "hevy_folder_id": self.folder_id,
        }
