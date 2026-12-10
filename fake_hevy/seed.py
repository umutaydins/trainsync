"""Deterministic fake Hevy accounts and their data, in Hevy's JSON shapes.

Every account gets the built-in templates (one per exercise type, with the ids and titles of
Hevy's library, so that trainsync's map of built-in templates works against the fake; one id is
made up, for the type no real template has), one custom template, a year of workouts before the
fake's clock, one deleted workout, a routine folder with two routines, and body measurements
every two weeks. The first seeded workout of every account
holds every kind of set the importer must handle: warm-up, normal, drop and failure sets,
bodyweight, assisted, duration and distance sets, a superset and the custom exercise.
"""

import random
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from fake_strava.seed import format_ts

SEED_WINDOW = timedelta(days=365)
KEY_PREFIX = "fake-hevy-key-"
FIRST_CUSTOM_TEMPLATE_ID = 900_001
FIRST_FOLDER_ID = 1001
MEASUREMENT_EVERY = timedelta(days=14)

_NAMES = ["Ada", "Kemal", "Lena", "Mateo", "Noor", "Sven"]
_TITLES = ["Push Day", "Pull Day", "Leg Day", "Full Body", "Conditioning"]


@dataclass(frozen=True)
class FakeTemplate:
    id: str
    title: str
    type: str
    primary_muscle_group: str
    secondary_muscle_groups: tuple[str, ...]
    equipment: str
    is_custom: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "type": self.type,
            "primary_muscle_group": self.primary_muscle_group,
            "secondary_muscle_groups": list(self.secondary_muscle_groups),
            "equipment": self.equipment,
            "is_custom": self.is_custom,
        }


BUILTIN_TEMPLATES: tuple[FakeTemplate, ...] = (
    FakeTemplate(
        "79D0BB3A", "Bench Press (Barbell)", "weight_reps", "chest", ("triceps",), "barbell"
    ),
    FakeTemplate(
        "D04AC939", "Squat (Barbell)", "weight_reps", "quadriceps", ("glutes",), "barbell"
    ),
    FakeTemplate(
        "C6272009",
        "Deadlift (Barbell)",
        "weight_reps",
        "hamstrings",
        ("glutes", "lower_back"),
        "barbell",
    ),
    FakeTemplate(
        "55E6546F", "Bent Over Row (Barbell)", "weight_reps", "upper_back", ("biceps",), "barbell"
    ),
    FakeTemplate("392887AA", "Push Up", "reps_only", "chest", ("triceps",), "none"),
    FakeTemplate("1B2B1E7C", "Pull Up", "bodyweight_reps", "lats", ("biceps",), "none"),
    FakeTemplate(
        "2C37EC5E", "Pull Up (Assisted)", "bodyweight_assisted_reps", "lats", ("biceps",), "machine"
    ),
    FakeTemplate("C6C9B8A0", "Plank", "duration", "abdominals", (), "none"),
    # No real template has this type: its id is made up and is no real id.
    FakeTemplate("FA4E0009", "Weighted Plank", "weight_duration", "abdominals", (), "plate"),
    FakeTemplate("AC1BB830", "Running", "distance_duration", "cardio", (), "none"),
    FakeTemplate(
        "50C613D0", "Farmers Walk", "short_distance_weight", "forearms", ("traps",), "dumbbell"
    ),
)


@dataclass
class FakeSet:
    index: int
    type: str = "normal"
    weight_kg: float | None = None
    reps: int | None = None
    distance_meters: float | None = None
    duration_seconds: int | None = None
    rpe: float | None = None
    custom_metric: float | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "type": self.type,
            "weight_kg": self.weight_kg,
            "reps": self.reps,
            "distance_meters": self.distance_meters,
            "duration_seconds": self.duration_seconds,
            "rpe": self.rpe,
            "custom_metric": self.custom_metric,
        }


@dataclass
class FakeExercise:
    index: int
    template: FakeTemplate
    sets: list[FakeSet]
    superset_id: int | None = None
    notes: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "title": self.template.title,
            "notes": self.notes,
            "exercise_template_id": self.template.id,
            "superset_id": self.superset_id,
            "sets": [s.to_json() for s in self.sets],
        }


@dataclass
class FakeWorkout:
    id: str
    title: str
    start_time: datetime
    end_time: datetime
    created_at: datetime
    updated_at: datetime
    exercises: list[FakeExercise]
    routine_id: str | None = None
    description: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "routine_id": self.routine_id,
            "description": self.description,
            "start_time": format_ts(self.start_time),
            "end_time": format_ts(self.end_time),
            "updated_at": format_ts(self.updated_at),
            "created_at": format_ts(self.created_at),
            "exercises": [e.to_json() for e in self.exercises],
        }


@dataclass
class FakeRoutine:
    id: str
    title: str
    folder_id: int | None
    notes: str | None
    # Hevy's routine exercises as JSON: what the routine endpoints take and give back.
    exercises: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "folder_id": self.folder_id,
            "notes": self.notes,
            "updated_at": format_ts(self.updated_at),
            "created_at": format_ts(self.created_at),
            "exercises": self.exercises,
        }


@dataclass
class FakeFolder:
    id: int
    index: int
    title: str
    created_at: datetime

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "title": self.title,
            "updated_at": format_ts(self.created_at),
            "created_at": format_ts(self.created_at),
        }


@dataclass
class FakeMeasurement:
    date: date
    weight_kg: float
    fat_percent: float | None = None
    waist: float | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat(),
            "weight_kg": self.weight_kg,
            "lean_mass_kg": None,
            "fat_percent": self.fat_percent,
            "waist": self.waist,
        }


@dataclass
class FakeAccount:
    key: str
    id: str
    username: str
    name: str
    workouts: dict[str, FakeWorkout] = field(default_factory=dict)
    # Deleted workouts by id, with the time they were deleted (the `deleted` events).
    deleted: dict[str, datetime] = field(default_factory=dict)
    templates: dict[str, FakeTemplate] = field(default_factory=dict)  # custom ones
    routines: dict[str, FakeRoutine] = field(default_factory=dict)
    folders: dict[int, FakeFolder] = field(default_factory=dict)
    measurements: dict[date, FakeMeasurement] = field(default_factory=dict)

    def user_json(self) -> dict[str, Any]:
        return {
            "data": {
                "id": self.id,
                "username": self.username,
                "name": self.name,
                "url": f"https://hevy.invalid/user/{self.username}",
                "weight_unit": "kg",
                "distance_unit": "kilometers",
                "is_pro": True,
            }
        }


def account_key(index: int) -> str:
    """The API key of the `index`-th seeded account (0-based): `fake-hevy-key-1`, ..."""
    return f"{KEY_PREFIX}{index + 1}"


def new_uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def seed_accounts(count: int, workouts: int, rng_seed: int, end: datetime) -> list[FakeAccount]:
    end = end.replace(microsecond=0)
    accounts = []
    for index in range(count):
        rng = random.Random(f"hevy:{rng_seed}:{index}")
        name = _NAMES[index % len(_NAMES)]
        account = FakeAccount(
            key=account_key(index),
            id=new_uuid(rng),
            username=f"{name.lower()}_{index + 1}",
            name=name,
        )
        custom = FakeTemplate(
            str(FIRST_CUSTOM_TEMPLATE_ID + index),
            "Landmine Press",
            "weight_reps",
            "shoulders",
            ("triceps",),
            "other",
            is_custom=True,
        )
        account.templates[custom.id] = custom
        _seed_routines(account, rng, index, end)
        _seed_workouts(account, rng, workouts, custom, end)
        _seed_measurements(account, rng, end)
        accounts.append(account)
    return accounts


def _seed_workouts(
    account: FakeAccount, rng: random.Random, count: int, custom: FakeTemplate, end: datetime
) -> None:
    gaps = [rng.randint(24 * 3600, 96 * 3600) for _ in range(count)]
    scale = min(1.0, SEED_WINDOW.total_seconds() / sum(gaps)) if gaps else 1.0
    starts: list[datetime] = []
    elapsed = 0
    for gap in gaps:
        elapsed += gap
        starts.append(end - timedelta(seconds=int(elapsed * scale)))
    starts.reverse()
    routine_ids = list(account.routines)
    for position, start in enumerate(starts):
        start = start.replace(minute=0, second=0)
        exercises = showcase(custom) if position == 0 else _random_exercises(rng)
        workout = make_workout(new_uuid(rng), start, exercises, rng.choice(_TITLES))
        if routine_ids and rng.random() < 0.3:
            workout.routine_id = rng.choice(routine_ids)
        account.workouts[workout.id] = workout
    if count:
        account.deleted[new_uuid(rng)] = end - timedelta(days=2)


def make_workout(
    workout_id: str, start: datetime, exercises: list[FakeExercise], title: str
) -> FakeWorkout:
    end_time = start + timedelta(minutes=15 * len(exercises))
    saved = end_time + timedelta(minutes=1)
    return FakeWorkout(
        id=workout_id,
        title=title,
        start_time=start,
        end_time=end_time,
        created_at=saved,
        updated_at=saved,
        exercises=exercises,
    )


def template(template_id: str) -> FakeTemplate:
    return next(t for t in BUILTIN_TEMPLATES if t.id == template_id)


def showcase(custom: FakeTemplate) -> list[FakeExercise]:
    """Every set type and exercise type, a superset and the custom exercise."""
    by_type = {t.type: t for t in BUILTIN_TEMPLATES}
    bench = [
        FakeSet(0, "warmup", 40.0, 10),
        FakeSet(1, "normal", 80.0, 5, rpe=8.0),
        FakeSet(2, "dropset", 60.0, 8),
        FakeSet(3, "failure", 60.0, 6, rpe=10.0),
    ]
    specs: list[tuple[FakeTemplate, list[FakeSet], int | None]] = [
        (by_type["weight_reps"], bench, None),
        (by_type["reps_only"], [FakeSet(0, reps=20)], 0),
        (by_type["bodyweight_reps"], [FakeSet(0, weight_kg=10.0, reps=8)], 0),
        (by_type["bodyweight_assisted_reps"], [FakeSet(0, weight_kg=25.0, reps=8)], None),
        (by_type["duration"], [FakeSet(0, duration_seconds=60)], None),
        (by_type["weight_duration"], [FakeSet(0, weight_kg=20.0, duration_seconds=45)], None),
        (
            by_type["distance_duration"],
            [FakeSet(0, distance_meters=2000.0, duration_seconds=600)],
            None,
        ),
        (
            by_type["short_distance_weight"],
            [FakeSet(0, weight_kg=30.0, distance_meters=40.0)],
            None,
        ),
        (custom, [FakeSet(0, weight_kg=30.0, reps=10)], None),
    ]
    return [
        FakeExercise(index, spec_template, sets, superset_id)
        for index, (spec_template, sets, superset_id) in enumerate(specs)
    ]


def _random_exercises(rng: random.Random) -> list[FakeExercise]:
    chosen = rng.sample(BUILTIN_TEMPLATES, rng.randint(3, 5))
    superset = rng.random() < 0.3
    return [
        FakeExercise(
            index,
            chosen_template,
            _random_sets(rng, chosen_template),
            superset_id=0 if superset and index < 2 else None,
        )
        for index, chosen_template in enumerate(chosen)
    ]


def _random_sets(rng: random.Random, chosen: FakeTemplate) -> list[FakeSet]:
    sets = []
    for index in range(rng.randint(2, 4)):
        kind = "warmup" if index == 0 and rng.random() < 0.5 else "normal"
        sets.append(_random_set(rng, chosen.type, index, kind))
    return sets


def _random_set(rng: random.Random, exercise_type: str, index: int, kind: str) -> FakeSet:
    weight = round(rng.randint(8, 48) * 2.5, 1)
    reps = rng.randint(5, 12)
    by_type: dict[str, dict[str, Any]] = {
        "weight_reps": {"weight_kg": weight, "reps": reps},
        "reps_only": {"reps": reps * 2},
        "bodyweight_reps": {"weight_kg": None, "reps": reps},
        "bodyweight_assisted_reps": {"weight_kg": round(weight / 3, 1), "reps": reps},
        "duration": {"duration_seconds": rng.randint(30, 90)},
        "weight_duration": {"weight_kg": weight / 2, "duration_seconds": rng.randint(30, 60)},
        "distance_duration": {
            "distance_meters": float(rng.randint(1000, 8000)),
            "duration_seconds": rng.randint(300, 2400),
        },
        "short_distance_weight": {"weight_kg": weight / 2, "distance_meters": 40.0},
    }
    return FakeSet(index, kind, **by_type[exercise_type])


def _seed_routines(account: FakeAccount, rng: random.Random, index: int, end: datetime) -> None:
    created = end - SEED_WINDOW
    folder = FakeFolder(FIRST_FOLDER_ID + index * 100, 0, "Push Pull", created)
    account.folders[folder.id] = folder
    for title, ids in (("Push", ("79D0BB3A", "392887AA")), ("Pull", ("55E6546F", "1B2B1E7C"))):
        routine = FakeRoutine(
            id=new_uuid(rng),
            title=title,
            folder_id=folder.id,
            notes=None,
            exercises=[routine_exercise(position, template(t)) for position, t in enumerate(ids)],
            created_at=created,
            updated_at=created,
        )
        account.routines[routine.id] = routine


def routine_exercise(index: int, chosen: FakeTemplate) -> dict[str, Any]:
    return {
        "index": index,
        "title": chosen.title,
        "rest_seconds": 90,
        "notes": None,
        "exercise_template_id": chosen.id,
        "superset_id": None,
        "sets": [
            {
                "index": position,
                "type": "normal",
                "weight_kg": None,
                "reps": None,
                "rep_range": {"start": 8, "end": 12},
                "distance_meters": None,
                "duration_seconds": None,
                "custom_metric": None,
            }
            for position in range(3)
        ],
    }


def _seed_measurements(account: FakeAccount, rng: random.Random, end: datetime) -> None:
    weight = round(rng.uniform(65.0, 95.0), 1)
    day = (end - SEED_WINDOW).date()
    while day <= end.date():
        weight = round(weight + rng.uniform(-0.6, 0.5), 1)
        account.measurements[day] = FakeMeasurement(
            day, weight, fat_percent=round(rng.uniform(12.0, 25.0), 1), waist=None
        )
        day += MEASUREMENT_EVERY
