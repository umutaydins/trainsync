"""A user's Hevy routines: the mapping of the active program's days to the routines trainsync keeps
at Hevy (P9.17, ADR 0040, "Routine push"; ADR 0035: every read and write is the user's).

Answers are frozen dataclasses, never API schemas: the router builds those.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.hevy.models import HevyConnection, HevyRoutine


@dataclass(frozen=True, slots=True)
class RoutineCounts:
    managed: int  # rows with a routine id: routines trainsync keeps up to date
    # Routines this connection made at Hevy that no row maps any more.
    unmanaged: int
    errors: int  # rows with a `last_error`
    pushed_at: datetime | None  # the latest write of a routine at Hevy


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
