"""A program's content as one immutable value: what a version stores (P9.4, ADR 0043).

Format 1 holds the program's name, goal and weeks and its days in place order, each with its
schedule and its planned exercises in position order. It holds no id: a day is its place, and
nothing points at a planned exercise. Left out: `active` (a state), `created_at`,
`days_per_week` (the number of days), the exercises' names and details (rows of the library),
suggestions and the progression's state (computed from the history), workouts.

What is stored is `model_dump(mode="json")`: a weight as a JSON number, a time as `HH:MM:SS`, enums
as their values. A start time is kept as the `time` column keeps it, without an offset
(`18:00:00+03:00` is `18:00:00`), so a body sent with an offset compares equal to the rows it wrote,
and a version stored with one before P9.17 reads back without it (P9.4's QA finding 1). Two contents
are equal when their models are: `Decimal("100")` equals `Decimal("100.00")`. The models set no
length limit, so a limit tightened later never makes a stored version unreadable; a write from the
API has passed `ProgramIn` first. A new format is a new number, read beside the older one.
"""

from collections.abc import Sequence
from datetime import time
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from trainsync.modules.training.models import Program, ProgramDay, ProgramExercise, ProgramGoal
from trainsync.modules.training.models import Progression as ProgressionKind

# Kilograms as `Kg` of `schemas.py` sends them. Not imported from there: `schemas.py` imports the
# repository, and the repository takes its snapshots from this module.
SnapshotKg = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]

SNAPSHOT_EXERCISE_EXAMPLE: dict[str, Any] = {
    "exercise_id": 20,
    "sets": 3,
    "rep_min": 8,
    "rep_max": 12,
    "rest_seconds": 90,
    "start_weight_kg": 60.0,
    "progression": "double",
}
SNAPSHOT_DAY_EXAMPLE: dict[str, Any] = {
    "name": "Upper A",
    "weekday": 0,
    "start_time": "18:00:00",
    "exercises": [SNAPSHOT_EXERCISE_EXAMPLE],
}


class SnapshotExercise(BaseModel):
    """A planned exercise of a version: the library's exercise and its dose."""

    model_config = ConfigDict(
        frozen=True, json_schema_extra={"examples": [SNAPSHOT_EXERCISE_EXAMPLE]}
    )

    exercise_id: int
    sets: int
    rep_min: int
    rep_max: int
    rest_seconds: int
    start_weight_kg: SnapshotKg | None = Field(description="kg; null: no start weight")
    progression: ProgressionKind


class SnapshotDay(BaseModel):
    """A day of a version; its place is its index in the version's list of days."""

    model_config = ConfigDict(frozen=True, json_schema_extra={"examples": [SNAPSHOT_DAY_EXAMPLE]})

    name: str
    weekday: int | None = Field(description="0 = Monday; null = the default spread")
    start_time: time | None = Field(description="Local start time; null = the default")
    exercises: tuple[SnapshotExercise, ...] = Field(description="In order of position")

    @field_validator("start_time")
    @classmethod
    def _as_the_column_keeps_it(cls, value: time | None) -> time | None:
        return None if value is None else value.replace(tzinfo=None)


class ProgramSnapshot(BaseModel):
    """The whole content of a program, format 1."""

    model_config = ConfigDict(frozen=True)

    format: Literal[1]
    name: str
    goal: ProgramGoal
    weeks: int
    days: tuple[SnapshotDay, ...]


def snapshot_of(
    program: Program, days: Sequence[tuple[ProgramDay, Sequence[ProgramExercise]]]
) -> ProgramSnapshot:
    """The content of these rows: days by `day_index`, a day's exercises by `position`."""
    return ProgramSnapshot(
        format=1,
        name=program.name,
        goal=ProgramGoal(program.goal),
        weeks=program.weeks,
        days=tuple(
            SnapshotDay(
                name=day.name,
                weekday=day.weekday,
                start_time=day.start_time,
                exercises=tuple(
                    _exercise(row) for row in sorted(exercises, key=lambda row: row.position)
                ),
            )
            for day, exercises in sorted(days, key=lambda pair: pair[0].day_index)
        ),
    )


def _exercise(row: ProgramExercise) -> SnapshotExercise:
    return SnapshotExercise(
        exercise_id=row.exercise_id,
        sets=row.sets,
        rep_min=row.rep_min,
        rep_max=row.rep_max,
        rest_seconds=row.rest_seconds,
        start_weight_kg=row.start_weight_kg,
        progression=ProgressionKind(row.progression),
    )
