"""Typed views of the Hevy JSON we use, with the field names of Hevy's OpenAPI document.

Answers keep unknown fields (`extra="allow"`): a field Hevy adds never breaks a sync, and
`Workout.raw()` gives back every key Hevy sent. Only what later tasks rely on is required. Request
bodies are ours and refuse unknown fields.
"""

import datetime as dt
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# Documented values. Answers read them as plain strings, so a value Hevy adds later still parses.
SetType = Literal["normal", "warmup", "dropset", "failure"]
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
EquipmentCategory = Literal[
    "none",
    "barbell",
    "dumbbell",
    "kettlebell",
    "machine",
    "plate",
    "resistance_band",
    "suspension",
    "other",
]
MuscleGroup = Literal[
    "abdominals",
    "shoulders",
    "biceps",
    "triceps",
    "forearms",
    "quadriceps",
    "hamstrings",
    "calves",
    "glutes",
    "abductors",
    "adductors",
    "lats",
    "upper_back",
    "traps",
    "lower_back",
    "chest",
    "cardio",
    "neck",
    "full_body",
    "other",
]


class HevyModel(BaseModel):
    """An answer from Hevy: unknown fields are kept, not rejected."""

    model_config = ConfigDict(extra="allow")


class UserInfo(HevyModel):
    """`GET /v1/user/info` (the `data` object)."""

    id: str
    username: str | None = None
    name: str | None = None
    url: str | None = None
    weight_unit: str | None = None
    distance_unit: str | None = None
    is_pro: bool | None = None


class UserInfoResponse(HevyModel):
    data: UserInfo


class WorkoutSet(HevyModel):
    index: int
    type: str  # one of SetType
    weight_kg: float | None = None
    reps: int | None = None
    distance_meters: float | None = None
    duration_seconds: float | None = None
    rpe: float | None = None
    custom_metric: float | None = None


class WorkoutExercise(HevyModel):
    index: int
    title: str
    notes: str | None = None
    exercise_template_id: str
    superset_id: int | None = None
    sets: list[WorkoutSet] = Field(default_factory=list)


class Workout(HevyModel):
    id: str
    title: str
    routine_id: str | None = None
    description: str | None = None
    start_time: AwareDatetime
    end_time: AwareDatetime
    updated_at: AwareDatetime
    created_at: AwareDatetime | None = None
    exercises: list[WorkoutExercise] = Field(default_factory=list)

    def raw(self) -> dict[str, object]:
        """The workout as Hevy sent it: every key it sent, unknown ones included."""
        return self.model_dump(mode="json", exclude_unset=True)


class WorkoutCount(HevyModel):
    workout_count: int


class UpdatedWorkoutEvent(HevyModel):
    type: Literal["updated"]
    workout: Workout


class DeletedWorkoutEvent(HevyModel):
    type: Literal["deleted"]
    id: str
    deleted_at: AwareDatetime | None = None


WorkoutEvent = Annotated[UpdatedWorkoutEvent | DeletedWorkoutEvent, Field(discriminator="type")]


class Page(HevyModel):
    page: int
    page_count: int


class WorkoutEventsPage(Page):
    """`GET /v1/workouts/events`: newest first."""

    # An empty feed has been reported to come back without this key
    # (docs/research/hevy-builtin-template-ids.md, section 3): an empty page.
    events: list[WorkoutEvent] = Field(default_factory=list)


class ExerciseTemplate(HevyModel):
    id: str
    title: str
    type: str  # one of ExerciseType
    primary_muscle_group: str | None = None
    secondary_muscle_groups: list[str] = Field(default_factory=list)
    equipment: str | None = None
    is_custom: bool = False


class ExerciseTemplatesPage(Page):
    exercise_templates: list[ExerciseTemplate]


class RepRange(HevyModel):
    start: int | None = None
    end: int | None = None


class RoutineSet(HevyModel):
    index: int
    type: str  # one of SetType
    weight_kg: float | None = None
    reps: int | None = None
    rep_range: RepRange | None = None
    distance_meters: float | None = None
    duration_seconds: float | None = None
    custom_metric: float | None = None


class RoutineExercise(HevyModel):
    index: int
    title: str
    rest_seconds: int | None = None
    notes: str | None = None
    exercise_template_id: str
    superset_id: int | None = None
    sets: list[RoutineSet] = Field(default_factory=list)


class Routine(HevyModel):
    id: str
    title: str
    folder_id: int | None = None
    updated_at: AwareDatetime | None = None
    created_at: AwareDatetime | None = None
    exercises: list[RoutineExercise] = Field(default_factory=list)


class RoutineResponse(HevyModel):
    """The answer of `POST /v1/routines` (201) and `PUT /v1/routines/{routineId}` (200)."""

    routine: Routine


class RoutinesPage(Page):
    routines: list[Routine]


class RoutineFolder(HevyModel):
    id: int
    index: int | None = None
    title: str
    updated_at: AwareDatetime | None = None
    created_at: AwareDatetime | None = None


class RoutineFoldersPage(Page):
    routine_folders: list[RoutineFolder]


class BodyMeasurement(HevyModel):
    """One entry per date. Hevy's order of these is not documented: the body read (P9.16) checks
    the dates of page 1 on every run and reads every page unless they fall strictly."""

    date: dt.date
    weight_kg: float | None = None
    lean_mass_kg: float | None = None
    fat_percent: float | None = None
    neck_cm: float | None = None
    shoulder_cm: float | None = None
    chest_cm: float | None = None
    left_bicep_cm: float | None = None
    right_bicep_cm: float | None = None
    left_forearm_cm: float | None = None
    right_forearm_cm: float | None = None
    abdomen: float | None = None
    waist: float | None = None
    hips: float | None = None
    left_thigh: float | None = None
    right_thigh: float | None = None
    left_calf: float | None = None
    right_calf: float | None = None


class BodyMeasurementsPage(Page):
    body_measurements: list[BodyMeasurement]


# ---------------------------------------------------------------- request bodies (ours)


class HevyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewExerciseTemplate(HevyRequest):
    """A custom exercise, sent as `{"exercise": ...}`."""

    title: str = Field(min_length=1)
    exercise_type: ExerciseType
    equipment_category: EquipmentCategory
    muscle_group: MuscleGroup
    other_muscles: list[MuscleGroup] = Field(default_factory=list)


class RoutineDraftSet(HevyRequest):
    type: SetType = "normal"
    weight_kg: float | None = None
    reps: int | None = None
    distance_meters: int | None = None
    duration_seconds: int | None = None
    custom_metric: float | None = None
    rep_range: RepRange | None = None


class RoutineDraftExercise(HevyRequest):
    exercise_template_id: str
    superset_id: int | None = None
    rest_seconds: int | None = None
    notes: str | None = None
    sets: list[RoutineDraftSet]


class RoutineDraft(HevyRequest):
    """A routine to create or to replace, sent as `{"routine": ...}`."""

    title: str = Field(min_length=1)
    folder_id: int | None = None
    notes: str | None = None
    exercises: list[RoutineDraftExercise]
