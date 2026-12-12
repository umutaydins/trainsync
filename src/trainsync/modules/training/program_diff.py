"""What changed between two contents of a program, as a typed list (P9.4, ADR 0043).

Sixteen kinds of entry, told apart by `type`. `before` and `after` are the values on each side:
the version the diff starts from and the one it goes to. `day_index` is a day's place, from 0.
`position` is an exercise's place in its day on the `after` side, but in `exercise_removed`,
where it is its place on the `before` side.

The order of the list: the program's own fields; then each place in order, a day only on one
side as `day_added` or `day_removed` with the whole day, a day on both sides as `day_renamed`,
`day_rescheduled` and its exercise entries. The exercises of a day are paired by exercise id and
occurrence (the k-th of an id with the k-th); the unpaired ones in order of place pair up as
`exercise_swapped`, the rest are `exercise_removed` or `exercise_added`. Within a day: removals,
swaps, additions, one `exercises_reordered` when the paired ids changed their order, then the
dose of each pair (`sets_changed` to `progression_changed`) in order of place.

The adaptive engine (P9.5) and the LLM layer (P9.7) use the same kinds for their proposals.
"""

from datetime import time
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from trainsync.modules.training.models import ProgramGoal
from trainsync.modules.training.models import Progression as ProgressionKind
from trainsync.modules.training.program_snapshot import (
    SNAPSHOT_EXERCISE_EXAMPLE,
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
    SnapshotKg,
)

DayIndex = Annotated[int, Field(description="The day's place in the program, from 0")]
Position = Annotated[
    int, Field(description="The exercise's place in the day on the `after` side, from 0")
]
ExerciseId = Annotated[int, Field(description="The exercise of the library on both sides")]

SCHEDULE_EXAMPLE: dict[str, Any] = {"weekday": 0, "start_time": "18:00:00"}
REP_RANGE_EXAMPLE: dict[str, Any] = {"rep_min": 8, "rep_max": 12}
SWAPPED_IN_EXAMPLE: dict[str, Any] = {
    **SNAPSHOT_EXERCISE_EXAMPLE,
    "exercise_id": 22,
    "sets": 4,
    "rep_min": 6,
    "rep_max": 8,
    "rest_seconds": 120,
    "start_weight_kg": 50.0,
}
OTHER_DAY_EXAMPLE: dict[str, Any] = {
    "name": "Lower B",
    "weekday": 4,
    "start_time": "07:30:00",
    "exercises": [{**SNAPSHOT_EXERCISE_EXAMPLE, "exercise_id": 1, "start_weight_kg": 100.0}],
}


def _example(example: dict[str, Any]) -> ConfigDict:
    return ConfigDict(frozen=True, json_schema_extra={"examples": [example]})


class DaySchedule(BaseModel):
    """When the coach expects a day (ADR 0030)."""

    model_config = _example(SCHEDULE_EXAMPLE)

    weekday: int | None = Field(description="0 = Monday; null = the default spread")
    start_time: time | None = Field(description="Local start time; null = the default")


class RepRange(BaseModel):
    model_config = _example(REP_RANGE_EXAMPLE)

    rep_min: int
    rep_max: int


class ProgramRenamed(BaseModel):
    model_config = _example(
        {"type": "program_renamed", "before": "Upper/Lower", "after": "Upper/Lower, heavy"}
    )

    type: Literal["program_renamed"]
    before: str
    after: str


class GoalChanged(BaseModel):
    model_config = _example({"type": "goal_changed", "before": "hypertrophy", "after": "strength"})

    type: Literal["goal_changed"]
    before: ProgramGoal
    after: ProgramGoal


class WeeksChanged(BaseModel):
    model_config = _example({"type": "weeks_changed", "before": 8, "after": 12})

    type: Literal["weeks_changed"]
    before: int
    after: int


class DayAdded(BaseModel):
    """A place only on the `after` side; its exercises have no entries of their own."""

    model_config = _example({"type": "day_added", "day_index": 2, "day": OTHER_DAY_EXAMPLE})

    type: Literal["day_added"]
    day_index: DayIndex
    day: SnapshotDay


class DayRemoved(BaseModel):
    """A place only on the `before` side; its exercises have no entries of their own."""

    model_config = _example({"type": "day_removed", "day_index": 2, "day": OTHER_DAY_EXAMPLE})

    type: Literal["day_removed"]
    day_index: DayIndex
    day: SnapshotDay


class DayRenamed(BaseModel):
    model_config = _example(
        {"type": "day_renamed", "day_index": 0, "before": "Upper A", "after": "Push"}
    )

    type: Literal["day_renamed"]
    day_index: DayIndex
    before: str
    after: str


class DayRescheduled(BaseModel):
    model_config = _example(
        {
            "type": "day_rescheduled",
            "day_index": 0,
            "before": SCHEDULE_EXAMPLE,
            "after": {"weekday": 1, "start_time": "07:30:00"},
        }
    )

    type: Literal["day_rescheduled"]
    day_index: DayIndex
    before: DaySchedule
    after: DaySchedule


class ExerciseAdded(BaseModel):
    model_config = _example(
        {
            "type": "exercise_added",
            "day_index": 0,
            "position": 2,
            "exercise": SNAPSHOT_EXERCISE_EXAMPLE,
        }
    )

    type: Literal["exercise_added"]
    day_index: DayIndex
    position: Position
    exercise: SnapshotExercise


class ExerciseRemoved(BaseModel):
    model_config = _example(
        {
            "type": "exercise_removed",
            "day_index": 0,
            "position": 1,
            "exercise": SNAPSHOT_EXERCISE_EXAMPLE,
        }
    )

    type: Literal["exercise_removed"]
    day_index: DayIndex
    position: int = Field(description="The exercise's place in the day on the `before` side")
    exercise: SnapshotExercise


class ExerciseSwapped(BaseModel):
    """One exercise put in for another at a place; `after` carries its whole dose."""

    model_config = _example(
        {
            "type": "exercise_swapped",
            "day_index": 0,
            "position": 0,
            "before": SNAPSHOT_EXERCISE_EXAMPLE,
            "after": SWAPPED_IN_EXAMPLE,
        }
    )

    type: Literal["exercise_swapped"]
    day_index: DayIndex
    position: Position
    before: SnapshotExercise
    after: SnapshotExercise


class ExercisesReordered(BaseModel):
    """The exercises paired across both sides stand in another order."""

    model_config = _example(
        {"type": "exercises_reordered", "day_index": 0, "before": [20, 1], "after": [1, 20]}
    )

    type: Literal["exercises_reordered"]
    day_index: DayIndex
    before: tuple[int, ...] = Field(description="The paired exercise ids in `before`'s order")
    after: tuple[int, ...] = Field(description="The same ids in `after`'s order")


class SetsChanged(BaseModel):
    model_config = _example(
        {
            "type": "sets_changed",
            "day_index": 0,
            "position": 0,
            "exercise_id": 20,
            "before": 3,
            "after": 4,
        }
    )

    type: Literal["sets_changed"]
    day_index: DayIndex
    position: Position
    exercise_id: ExerciseId
    before: int
    after: int


class RepsChanged(BaseModel):
    model_config = _example(
        {
            "type": "reps_changed",
            "day_index": 0,
            "position": 0,
            "exercise_id": 20,
            "before": REP_RANGE_EXAMPLE,
            "after": {"rep_min": 6, "rep_max": 10},
        }
    )

    type: Literal["reps_changed"]
    day_index: DayIndex
    position: Position
    exercise_id: ExerciseId
    before: RepRange
    after: RepRange


class RestChanged(BaseModel):
    model_config = _example(
        {
            "type": "rest_changed",
            "day_index": 0,
            "position": 0,
            "exercise_id": 20,
            "before": 90,
            "after": 120,
        }
    )

    type: Literal["rest_changed"]
    day_index: DayIndex
    position: Position
    exercise_id: ExerciseId
    before: int = Field(description="Seconds")
    after: int = Field(description="Seconds")


class WeightChanged(BaseModel):
    model_config = _example(
        {
            "type": "weight_changed",
            "day_index": 1,
            "position": 0,
            "exercise_id": 1,
            "before": 100.0,
            "after": 90.0,
        }
    )

    type: Literal["weight_changed"]
    day_index: DayIndex
    position: Position
    exercise_id: ExerciseId
    before: SnapshotKg | None = Field(description="Start weight in kg; null: none")
    after: SnapshotKg | None = Field(description="Start weight in kg; null: none")


class ProgressionChanged(BaseModel):
    model_config = _example(
        {
            "type": "progression_changed",
            "day_index": 0,
            "position": 0,
            "exercise_id": 20,
            "before": "double",
            "after": "none",
        }
    )

    type: Literal["progression_changed"]
    day_index: DayIndex
    position: Position
    exercise_id: ExerciseId
    before: ProgressionKind
    after: ProgressionKind


DiffEntry = Annotated[
    ProgramRenamed
    | GoalChanged
    | WeeksChanged
    | DayAdded
    | DayRemoved
    | DayRenamed
    | DayRescheduled
    | ExerciseAdded
    | ExerciseRemoved
    | ExerciseSwapped
    | ExercisesReordered
    | SetsChanged
    | RepsChanged
    | RestChanged
    | WeightChanged
    | ProgressionChanged,
    Field(discriminator="type"),
]


def diff(before: ProgramSnapshot, after: ProgramSnapshot) -> list[DiffEntry]:
    """The entries that turn `before` into `after`, in the order above; `[]` when equal."""
    raise NotImplementedError("P9.4 part 3")
