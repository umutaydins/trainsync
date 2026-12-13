"""Hevy's muscle groups and equipment in trainsync's terms (P9.13 spec, item 3). Pure.

The tables are approximations: the user can re-link a template. A muscle group without a
counterpart (`cardio`, `neck`, `full_body`, `other`) maps to `None`: such a template is not
tracked. Hevy has no cable category, so its cable exercises arrive as `machine`.

The reverse tables (P9.17, A3 of docs/log/P9.17-brief.md) describe a trainsync exercise that the
routine push makes as a custom template at Hevy: each muscle and each piece of equipment has one
Hevy value, and a bodyweight exercise is `reps_only` (the type of Hevy's own bodyweight templates;
`bodyweight_reps` was on none of them, docs/research/hevy-real-api-observations.md, implication 8),
every other `weight_reps`.
"""

import hashlib
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from trainsync.integrations.hevy.models import EquipmentCategory, ExerciseType, MuscleGroup
from trainsync.modules.training.models import Equipment, Muscle

MUSCLES: Mapping[str, Muscle | None] = MappingProxyType(
    {
        "abdominals": Muscle.CORE,
        "shoulders": Muscle.SHOULDERS,
        "biceps": Muscle.BICEPS,
        "triceps": Muscle.TRICEPS,
        "forearms": Muscle.FOREARMS,
        "quadriceps": Muscle.QUADS,
        "hamstrings": Muscle.HAMSTRINGS,
        "calves": Muscle.CALVES,
        "glutes": Muscle.GLUTES,
        "abductors": Muscle.GLUTES,
        "adductors": Muscle.GLUTES,
        "lats": Muscle.BACK,
        "upper_back": Muscle.BACK,
        "traps": Muscle.BACK,
        "lower_back": Muscle.BACK,
        "chest": Muscle.CHEST,
        "cardio": None,
        "neck": None,
        "full_body": None,
        "other": None,
    }
)
EQUIPMENT: Mapping[str, Equipment] = MappingProxyType(
    {
        "none": Equipment.BODYWEIGHT,
        "barbell": Equipment.BARBELL,
        "dumbbell": Equipment.DUMBBELL,
        "kettlebell": Equipment.KETTLEBELL,
        "machine": Equipment.MACHINE,
        "plate": Equipment.DUMBBELL,
        "resistance_band": Equipment.BAND,
        "suspension": Equipment.BODYWEIGHT,
        "other": Equipment.MACHINE,
    }
)
HEVY_MUSCLES: Mapping[Muscle, MuscleGroup] = MappingProxyType(
    {
        Muscle.CHEST: "chest",
        Muscle.BACK: "upper_back",
        Muscle.SHOULDERS: "shoulders",
        Muscle.BICEPS: "biceps",
        Muscle.TRICEPS: "triceps",
        Muscle.FOREARMS: "forearms",
        Muscle.QUADS: "quadriceps",
        Muscle.HAMSTRINGS: "hamstrings",
        Muscle.GLUTES: "glutes",
        Muscle.CALVES: "calves",
        Muscle.CORE: "abdominals",
    }
)
HEVY_EQUIPMENT: Mapping[Equipment, EquipmentCategory] = MappingProxyType(
    {
        Equipment.BARBELL: "barbell",
        Equipment.DUMBBELL: "dumbbell",
        Equipment.MACHINE: "machine",
        Equipment.CABLE: "machine",  # Hevy has no cable category
        Equipment.BODYWEIGHT: "none",
        Equipment.KETTLEBELL: "kettlebell",
        Equipment.BAND: "resistance_band",
    }
)
# What Hevy may add later is read as its `other`.
UNKNOWN_EQUIPMENT = "other"
# The slug of an exercise the sync makes: never a built-in's (a unit test checks the seed).
CREATED_PREFIX = "hevy-"
SLUG_MAX_LENGTH = 64  # exercises.slug is String(64)
_HASHED_LENGTH = 32


def muscle(group: str | None) -> Muscle | None:
    """trainsync's muscle for a Hevy muscle group; `None` without a counterpart or unknown."""
    if group is None:
        return None
    return MUSCLES.get(group)


def equipment(category: str | None) -> Equipment:
    """trainsync's equipment for a Hevy equipment category; an unknown one as Hevy's `other`."""
    return EQUIPMENT.get(category or UNKNOWN_EQUIPMENT, EQUIPMENT[UNKNOWN_EQUIPMENT])


def secondary(groups: Sequence[str], primary: Muscle) -> list[Muscle]:
    """Hevy's secondary muscle groups as trainsync muscles, in Hevy's order: each once, without
    the primary muscle and without the groups that have no counterpart."""
    found: list[Muscle] = []
    for group in groups:
        mapped = muscle(group)
        if mapped is not None and mapped is not primary and mapped not in found:
            found.append(mapped)
    return found


def hevy_muscle(value: Muscle) -> MuscleGroup:
    """Hevy's muscle group for a trainsync muscle, for a template the routine push makes."""
    return HEVY_MUSCLES[value]


def hevy_other_muscles(values: Sequence[Muscle], primary: Muscle) -> list[MuscleGroup]:
    """Hevy's groups for the other muscles, in their order: each once, without the primary's."""
    found: list[MuscleGroup] = []
    for value in values:
        group = hevy_muscle(value)
        if group != hevy_muscle(primary) and group not in found:
            found.append(group)
    return found


def hevy_equipment(value: Equipment) -> EquipmentCategory:
    """Hevy's equipment category for trainsync's equipment (cable as Hevy's `machine`)."""
    return HEVY_EQUIPMENT[value]


def hevy_exercise_type(value: Equipment) -> ExerciseType:
    """`reps_only` for a bodyweight exercise, `weight_reps` for every other (A3)."""
    return "reps_only" if value is Equipment.BODYWEIGHT else "weight_reps"


def created_slug(template_id: str) -> str:
    """The slug of the exercise made for a template: `hevy-` and the template id in lower case,
    the same on every run and after a reconnect, so a second sync finds the exercise again. An
    id too long for the column gives `hevy-` and the first 32 hex characters of its SHA-256."""
    slug = CREATED_PREFIX + template_id.lower()
    if len(slug) <= SLUG_MAX_LENGTH:
        return slug
    return CREATED_PREFIX + hashlib.sha256(template_id.encode()).hexdigest()[:_HASHED_LENGTH]
