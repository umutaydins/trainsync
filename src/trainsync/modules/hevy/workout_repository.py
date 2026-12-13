"""A user's Hevy workouts as Hevy sent them (`hevy_workouts`, P9.14; ADR 0040, "Raw plus
projection"; ADR 0035: every read and write is the user's).

The raw copy, the `workouts` row it is projected into and the sets that could not be stored, by
reason. The rows of `workouts` and `workout_sets` are written through `training`'s
`WorkoutRepository`.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import (
    ColumnElement,
    Integer,
    ScalarSelect,
    column,
    exists,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.hevy.models import HevyExerciseLink, HevyWorkout, SkipReason

# The values of a row that an apply gives; `synced_at` follows them.
VALUES = ("workout_id", "raw", "hevy_updated_at", "projected_sets", "skipped")


@dataclass(frozen=True, slots=True)
class StoredWorkout:
    workout_id: int
    hevy_updated_at: datetime


@dataclass(frozen=True, slots=True)
class RawWorkout:
    """One row of `hevy_workouts` as an apply writes it."""

    hevy_workout_id: str
    workout_id: int
    raw: Mapping[str, object]  # every key Hevy sent (`Workout.raw()`)
    hevy_updated_at: datetime
    projected_sets: int
    skipped: Mapping[SkipReason, int]


class HevyWorkoutRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    def _mine(self) -> ColumnElement[bool]:
        return HevyWorkout.user_id == self._user_id

    async def stored(self, hevy_workout_id: str) -> StoredWorkout | None:
        """The user's stored copy of this Hevy workout: its `workouts` row and Hevy's
        `updated_at`."""
        row = (
            await self._session.execute(
                select(HevyWorkout.workout_id, HevyWorkout.hevy_updated_at).where(
                    self._mine(), HevyWorkout.hevy_workout_id == hevy_workout_id
                )
            )
        ).one_or_none()
        return None if row is None else StoredWorkout(row.workout_id, row.hevy_updated_at)

    async def put(self, row: RawWorkout, now: datetime) -> bool:
        """Insert the row, or update it where a value differs; `synced_at` becomes `now` only
        then. `True` when the row was written."""
        stmt = insert(HevyWorkout).values(
            user_id=self._user_id,
            hevy_workout_id=row.hevy_workout_id,
            workout_id=row.workout_id,
            raw=dict(row.raw),
            hevy_updated_at=row.hevy_updated_at,
            projected_sets=row.projected_sets,
            skipped={reason.value: count for reason, count in row.skipped.items()},
            synced_at=now,
        )
        current = HevyWorkout.__table__.c
        stmt = stmt.on_conflict_do_update(
            index_elements=[HevyWorkout.user_id, HevyWorkout.hevy_workout_id],
            set_={name: stmt.excluded[name] for name in (*VALUES, "synced_at")},
            where=or_(*(current[name].is_distinct_from(stmt.excluded[name]) for name in VALUES)),
        )
        written = await self._session.scalar(stmt.returning(HevyWorkout.hevy_workout_id))
        return written is not None

    async def raw_of(self, hevy_workout_id: str) -> dict[str, object] | None:
        """The user's raw copy of this Hevy workout."""
        raw: dict[str, object] | None = await self._session.scalar(
            select(HevyWorkout.raw).where(
                self._mine(), HevyWorkout.hevy_workout_id == hevy_workout_id
            )
        )
        return raw

    async def for_reprojection(self, template_id: str | None) -> list[tuple[str, int]]:
        """(Hevy id, workout id) of the user's Hevy workouts that use this template (all of them
        with `None`), in workout id order."""
        stmt = (
            select(HevyWorkout.hevy_workout_id, HevyWorkout.workout_id)
            .where(self._mine())
            .order_by(HevyWorkout.workout_id)
        )
        if template_id is not None:
            uses = {"exercises": [{"exercise_template_id": template_id}]}
            stmt = stmt.where(HevyWorkout.raw.contains(uses))
        return [(hevy_id, workout_id) for hevy_id, workout_id in await self._session.execute(stmt)]

    async def for_routines(self, routine_ids: Collection[str]) -> list[tuple[str, int]]:
        """(Hevy id, workout id) of the user's Hevy workouts started from one of these routines
        (their raw copy's `routine_id`), in workout id order: the workouts a routine id the push
        has just stored gives a day to (P9.17)."""
        if not routine_ids:
            return []
        stmt = (
            select(HevyWorkout.hevy_workout_id, HevyWorkout.workout_id)
            .where(self._mine(), HevyWorkout.raw["routine_id"].astext.in_(sorted(routine_ids)))
            .order_by(HevyWorkout.workout_id)
        )
        return [(hevy_id, workout_id) for hevy_id, workout_id in await self._session.execute(stmt)]

    async def has_repairable_skips(self) -> bool:
        """Whether one of the user's Hevy workouts has a set skipped as `no_link` whose template
        has a link now (R10): fewer of its sets lack a link than it counted. Links are never
        removed while the connection lives, so that number only goes down."""
        counted = HevyWorkout.skipped[SkipReason.NO_LINK.value].astext.cast(Integer)
        found = await self._session.scalar(
            select(
                exists().where(self._mine(), counted.is_not(None), _sets_without_link() < counted)
            )
        )
        return bool(found)


def _sets_without_link() -> ScalarSelect[int]:
    """The sets of the outer `hevy_workouts` row's raw copy whose template has no link of the
    row's user now."""
    exercise = func.jsonb_array_elements(HevyWorkout.raw["exercises"]).table_valued(
        column("value", JSONB), name="exercise"
    )
    item = func.jsonb_array_elements(exercise.c.value["sets"]).table_valued(
        column("value", JSONB), name="item"
    )
    linked = exists().where(
        HevyExerciseLink.user_id == HevyWorkout.user_id,
        HevyExerciseLink.hevy_template_id == exercise.c.value["exercise_template_id"].astext,
    )
    return (
        select(func.count())
        .select_from(exercise)
        .join(item, true())
        .where(~linked)
        .scalar_subquery()
    )
