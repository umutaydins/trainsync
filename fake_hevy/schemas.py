"""Request bodies of fake_hevy: Hevy's create and update bodies, and the control routes."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

ExerciseType = Literal[
    "weight_reps",
    "reps_only",
    "bodyweight_reps",
    "bodyweight_assisted_reps",
    "duration",
    "weight_duration",
    "distance_duration",
    "short_distance_weight",
]


class ExerciseFields(BaseModel):
    title: str = Field(min_length=1)
    exercise_type: ExerciseType
    equipment_category: str
    muscle_group: str
    other_muscles: list[str] = Field(default_factory=list)


class NewTemplateBody(BaseModel):
    """`POST /v1/exercise_templates`."""

    exercise: ExerciseFields


class RepRangeFields(BaseModel):
    start: int | None = None
    end: int | None = None


class RoutineSetFields(BaseModel):
    type: Literal["warmup", "normal", "failure", "dropset"] = "normal"
    weight_kg: float | None = None
    reps: int | None = None
    distance_meters: int | None = None
    duration_seconds: int | None = None
    custom_metric: float | None = None
    rep_range: RepRangeFields | None = None


class RoutineExerciseFields(BaseModel):
    exercise_template_id: str
    superset_id: int | None = None
    rest_seconds: int | None = None
    notes: str | None = None
    sets: list[RoutineSetFields]


class RoutineFields(BaseModel):
    title: str = Field(min_length=1)
    folder_id: int | None = None
    notes: str | None = None
    exercises: list[RoutineExerciseFields]


class RoutineBody(BaseModel):
    """`POST /v1/routines` and `PUT /v1/routines/{routineId}`."""

    routine: RoutineFields


class FolderFields(BaseModel):
    title: str = Field(min_length=1)


class FolderBody(BaseModel):
    """`POST /v1/routine_folders`."""

    routine_folder: FolderFields


# ---------------------------------------------------------------- control routes


class WorkoutChange(BaseModel):
    """`POST /_control/workouts`: the user adds, edits or deletes a workout in the Hevy app."""

    action: Literal["add", "edit", "delete"]
    # The account by its number: 1 is the account of `fake-hevy-key-1`.
    account: int = Field(default=1, ge=1)
    id: str | None = None
    title: str | None = None
    description: str | None = None
    start_time: datetime | None = None
    # An add: the routine the workout was started from (P9.17); none for a free workout.
    routine_id: str | None = None


class BodyMeasurementChange(BaseModel):
    """`POST /_control/body_measurements`: the user enters, changes or deletes a body measurement
    in the Hevy app. A put replaces the entry of `date` with the values it gives (a value left out
    is null), a delete removes that entry, a clear removes every entry of the account."""

    action: Literal["put", "delete", "clear"]
    # The account by its number: 1 is the account of `fake-hevy-key-1`.
    account: int = Field(default=1, ge=1)
    # `date` in the body. Named apart from its type: a class body binds the default first.
    day: date | None = Field(default=None, alias="date")
    weight_kg: float | None = None
    fat_percent: float | None = None
    lean_mass_kg: float | None = None


class WebhookRequest(BaseModel):
    """`POST /_control/webhook`: what Hevy sends when a workout is saved."""

    target_url: str
    workout_id: str
    # The `Authorization` value the user entered on Hevy's site.
    authorization: str
    timeout_s: float = Field(default=5.0, gt=0)
