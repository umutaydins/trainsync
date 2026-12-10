"""Hevy's muscle groups and equipment in trainsync's terms (P9.13 spec, item 3). Pure.

The tables are approximations: the user can re-link a template. A muscle group without a
counterpart (`cardio`, `neck`, `full_body`, `other`) maps to `None`: such a template is not
tracked. Hevy has no cable category, so its cable exercises arrive as `machine`.
"""

import hashlib
from collections.abc import Mapping, Sequence
from types import MappingProxyType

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


def created_slug(template_id: str) -> str:
    """The slug of the exercise made for a template: `hevy-` and the template id in lower case,
    the same on every run and after a reconnect, so a second sync finds the exercise again. An
    id too long for the column gives `hevy-` and the first 32 hex characters of its SHA-256."""
    slug = CREATED_PREFIX + template_id.lower()
    if len(slug) <= SLUG_MAX_LENGTH:
        return slug
    return CREATED_PREFIX + hashlib.sha256(template_id.encode()).hexdigest()[:_HASHED_LENGTH]
