"""Hevy workouts for the tests (P9.14): an invented workout in the shape Hevy sends it, and its
rows written straight into `workouts`, `workout_sets` and `hevy_workouts`, as the import will
write them."""

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime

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
