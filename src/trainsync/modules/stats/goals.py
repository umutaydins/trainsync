"""Goals of one user (ADR 0035, ADR 0042).

At most one active goal per kind, and per exercise for `e1rm`: the two partial unique indexes of
migration 0024 decide it, so two requests at once cannot both pass.
"""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.stats.models import Goal, GoalKind

ACTIVE_INDEXES = frozenset({"uq_goals_active_kind", "uq_goals_active_exercise"})


class ActiveGoalExistsError(Exception):
    """The user has an active goal of this kind, or of this exercise for `e1rm`."""


class GoalRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    def _mine(self) -> Select[Goal]:
        return select(Goal).where(Goal.user_id == self._user_id)

    async def add(
        self,
        kind: GoalKind,
        target: Decimal,
        target_date: date | None,
        exercise_id: int | None,
        now: datetime,
    ) -> Goal:
        """A new active goal; `ActiveGoalExistsError` when one of its kind (or exercise) is."""
        goal = Goal(
            user_id=self._user_id,
            kind=kind.value,
            target=target,
            target_date=target_date,
            exercise_id=exercise_id,
            active=True,
            created_at=now,
            updated_at=now,
        )
        self._session.add(goal)
        await self.save()
        return goal

    async def list(self, active: bool | None = None) -> Sequence[Goal]:
        stmt = self._mine().order_by(Goal.id)
        if active is not None:
            stmt = stmt.where(Goal.active.is_(active))
        return (await self._session.scalars(stmt)).all()

    async def get(self, goal_id: int) -> Goal | None:
        """None when the caller has no goal of that id (another user's goal included)."""
        return await self._session.scalar(self._mine().where(Goal.id == goal_id))

    async def save(self) -> None:
        """Writes the changed goals; `ActiveGoalExistsError` when one would be a second active
        goal of its kind (or exercise)."""
        try:
            await self._session.flush()
        except IntegrityError as exc:
            if _index_of(exc) in ACTIVE_INDEXES:
                raise ActiveGoalExistsError from None
            raise

    async def delete(self, goal_id: int) -> bool:
        """False when the caller has no goal of that id (another user's goal included)."""
        result = await self._session.execute(
            delete(Goal).where(Goal.id == goal_id, Goal.user_id == self._user_id).returning(Goal.id)
        )
        return result.scalar_one_or_none() is not None


def _index_of(exc: IntegrityError) -> str | None:
    """The constraint or unique index the database refused the write for (asyncpg names it)."""
    cause = exc.orig.__cause__ if exc.orig is not None else None
    name = getattr(cause, "constraint_name", None)
    return name if isinstance(name, str) else None
