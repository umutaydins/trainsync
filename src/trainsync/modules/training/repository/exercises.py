"""Exercises: the built-in library (shared) plus the user's own custom exercises."""

from collections.abc import Sequence

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.training.models import Equipment, Exercise, Muscle

DEFAULT_SEARCH_LIMIT = 200


class ExerciseRepository:
    """The built-in library (shared) plus the user's own custom exercises."""

    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    def _visible(self) -> ColumnElement[bool]:
        return or_(Exercise.user_id.is_(None), Exercise.user_id == self._user_id)

    async def get(self, exercise_id: int) -> Exercise | None:
        return await self._session.scalar(
            select(Exercise).where(Exercise.id == exercise_id, self._visible())
        )

    async def by_slug(self, slug: str) -> Exercise | None:
        return await self._session.scalar(
            select(Exercise)
            .where(Exercise.slug == slug, self._visible())
            .order_by(Exercise.user_id.nulls_first())
            .limit(1)
        )

    async def by_ids(self, ids: Sequence[int]) -> dict[int, Exercise]:
        rows = await self._session.scalars(
            select(Exercise).where(Exercise.id.in_(ids), self._visible())
        )
        return {row.id: row for row in rows}

    async def search(
        self,
        q: str | None = None,
        muscle: str | None = None,
        equipment: Sequence[str] | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> list[Exercise]:
        """Name/slug substring (case-insensitive), primary or secondary muscle, equipment."""
        stmt = (
            select(Exercise)
            .where(self._visible())
            .order_by(Exercise.name, Exercise.id)
            .limit(limit)
        )
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(or_(Exercise.name.ilike(pattern), Exercise.slug.ilike(pattern)))
        if muscle:
            stmt = stmt.where(
                or_(
                    Exercise.primary_muscle == muscle, Exercise.secondary_muscles.contains([muscle])
                )
            )
        if equipment:
            stmt = stmt.where(Exercise.equipment.in_(equipment))
        return list(await self._session.scalars(stmt))

    async def with_pattern(self) -> list[Exercise]:
        """Every exercise with a movement pattern (what the program generator picks from)."""
        stmt = (
            select(Exercise)
            .where(Exercise.movement_pattern.is_not(None), self._visible())
            .order_by(Exercise.id)
        )
        return list(await self._session.scalars(stmt))

    async def add(self, exercise: Exercise) -> Exercise:
        exercise.user_id = self._user_id
        self._session.add(exercise)
        await self._session.flush()
        return exercise

    async def ensure_custom(
        self,
        slug: str,
        *,
        name: str,
        primary_muscle: Muscle,
        secondary_muscles: Sequence[Muscle],
        equipment: Equipment,
    ) -> int:
        """The id of the user's custom exercise with this slug, made once (`movement_pattern`
        null). An exercise the user already has with the slug is kept as it is. Two callers at
        once end with one row: `uq_exercises_user_slug` decides, and the second finds the
        first's row."""
        made = await self._session.scalar(
            insert(Exercise)
            .values(
                user_id=self._user_id,
                slug=slug,
                name=name,
                primary_muscle=primary_muscle.value,
                secondary_muscles=[m.value for m in secondary_muscles],
                equipment=equipment.value,
                is_custom=True,
            )
            .on_conflict_do_nothing(index_elements=[Exercise.user_id, Exercise.slug])
            .returning(Exercise.id)
        )
        if made is None:
            made = await self._session.scalar(
                select(Exercise.id).where(Exercise.user_id == self._user_id, Exercise.slug == slug)
            )
        if made is None:  # pragma: no cover - the conflict above names this row
            raise LookupError("exercise")
        return int(made)
