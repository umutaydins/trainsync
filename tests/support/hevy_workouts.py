"""Hevy workouts for the tests (P9.14): an invented workout in the shape Hevy sends it, its rows
written straight into `workouts`, `workout_sets` and `hevy_workouts`, as the import will write
them, and a user's rows of those three tables read back."""

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.integrations.hevy.models import Workout as HevyWorkoutJson
from trainsync.modules.hevy.models import HevyWorkout
from trainsync.modules.training.models import Workout, WorkoutSet, WorkoutSource
from trainsync.modules.training.repository import SetValues

Json = dict[str, object]


def hevy_workout_json(
    workout_id: str,
    *,
    title: str = "Push",
    description: str | None = None,
    start: str = "2026-11-02T17:00:00Z",
    end: str = "2026-11-02T18:00:00Z",
    updated_at: str = "2026-11-02T18:01:00Z",
    template_id: str = "79D0BB3A",
    sets: int = 2,
) -> Json:
    """One exercise of `sets` working sets, with the field names of Hevy's document."""
    return {
        "id": workout_id,
        "title": title,
        "routine_id": None,
        "description": description,
        "start_time": start,
        "end_time": end,
        "updated_at": updated_at,
        "created_at": updated_at,
        "exercises": [
            {
                "index": 0,
                "title": "Bench Press (Barbell)",
                "notes": None,
                "exercise_template_id": template_id,
                "superset_id": None,
                "sets": [
                    {
                        "index": i,
                        "type": "normal",
                        "weight_kg": 60,
                        "reps": 8,
                        "distance_meters": None,
                        "duration_seconds": None,
                        "rpe": None,
                        "custom_metric": None,
                    }
                    for i in range(sets)
                ],
            }
        ],
    }


def hevy_set(
    index: int,
    *,
    kind: str = "normal",
    weight_kg: float | None = 60,
    reps: int | None = 8,
    duration_seconds: float | None = None,
) -> Json:
    """One set as Hevy sends it (`kind` is its `type`)."""
    return {
        "index": index,
        "type": kind,
        "weight_kg": weight_kg,
        "reps": reps,
        "distance_meters": None,
        "duration_seconds": duration_seconds,
        "rpe": None,
        "custom_metric": None,
    }


def hevy_workout_with(
    workout_id: str,
    exercises: Sequence[tuple[str, Sequence[Json]]],
    *,
    title: str = "Push",
    updated_at: str = "2026-11-02T18:01:00Z",
) -> Json:
    """A workout of these (template id, sets) exercises, from 17:00 to 18:00."""
    workout = hevy_workout_json(workout_id, title=title, updated_at=updated_at)
    workout["exercises"] = [
        {
            "index": position,
            "title": f"Exercise {position}",
            "notes": None,
            "exercise_template_id": template_id,
            "superset_id": None,
            "sets": list(sets),
        }
        for position, (template_id, sets) in enumerate(exercises)
    ]
    return workout


async def store_hevy_workout(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    raw: Json,
    *,
    skipped: Mapping[str, int] | None = None,
    sets: Sequence[SetValues] = (),
    synced_at: datetime | None = None,
) -> int:
    """The workout, its sets and its raw row; the user's Hevy connection must exist. Returns the
    id of the `workouts` row."""
    parsed = HevyWorkoutJson.model_validate(raw)
    notes = parsed.title if not parsed.description else f"{parsed.title}\n{parsed.description}"
    async with sessionmaker.begin() as session:
        workout = Workout(
            user_id=user_id,
            client_id=uuid.uuid4(),
            started_at=parsed.start_time,
            ended_at=parsed.end_time,
            notes=notes,
            source=WorkoutSource.HEVY.value,
        )
        session.add(workout)
        # The models have no relationship, so the flush would not order the inserts by their
        # foreign keys: the workout goes in first.
        await session.flush()
        session.add_all(
            [
                WorkoutSet(
                    user_id=user_id,
                    client_id=uuid.uuid4(),
                    workout_id=workout.id,
                    exercise_id=s.exercise_id,
                    set_index=s.set_index,
                    reps=s.reps,
                    weight_kg=s.weight_kg,
                    rpe=s.rpe,
                    is_warmup=s.is_warmup,
                    completed_at=s.completed_at,
                    rest_seconds=s.rest_seconds,
                )
                for s in sets
            ]
        )
        row = HevyWorkout(
            user_id=user_id,
            hevy_workout_id=parsed.id,
            workout_id=workout.id,
            raw=parsed.raw(),
            hevy_updated_at=parsed.updated_at,
            projected_sets=len(sets),
            skipped=dict(skipped or {}),
        )
        if synced_at is not None:
            row.synced_at = synced_at
        session.add(row)
        return workout.id


def _tables() -> tuple[tuple[Table, str], ...]:
    """The three tables a Hevy workout lives in, each with the column that orders its rows."""
    return (
        (Workout.__table__, "id"),
        (WorkoutSet.__table__, "id"),
        (HevyWorkout.__table__, "hevy_workout_id"),
    )


async def rows_of(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> dict[str, list[dict[str, object]]]:
    """Every row of the user's in `workouts`, `workout_sets` and `hevy_workouts`, every column,
    by table name and in a fixed order: equal before and after means no row changed."""
    found: dict[str, list[dict[str, object]]] = {}
    async with sessionmaker() as session:
        for table, order in _tables():
            rows = await session.execute(
                select(table).where(table.c.user_id == user_id).order_by(table.c[order])
            )
            found[table.name] = [dict(row) for row in rows.mappings()]
    return found


async def set_ids_of(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, workout_id: int
) -> list[uuid.UUID]:
    """The client ids of the user's sets of this workout, in the order they were done."""
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(WorkoutSet.client_id)
            .where(WorkoutSet.user_id == user_id, WorkoutSet.workout_id == workout_id)
            .order_by(WorkoutSet.completed_at, WorkoutSet.id)
        )
        return list(rows)
