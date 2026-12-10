"""P9.13, third criterion: the mapping tables cover every muscle group and equipment value of
Hevy's documented enums (`integrations/hevy/models.py`), and fail when the enum gains one."""

import hashlib
from typing import get_args

import pytest

from trainsync.integrations.hevy.models import EquipmentCategory, MuscleGroup
from trainsync.modules.hevy import mapping
from trainsync.modules.training.models import Equipment, Muscle

# The spec's tables (item 3), written out: one dict equality, so no entry escapes.
SPEC_MUSCLES: dict[str, Muscle | None] = {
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
SPEC_EQUIPMENT: dict[str, Equipment] = {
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
NO_COUNTERPART = {"cardio", "neck", "full_body", "other"}


def test_every_documented_muscle_group_has_an_answer() -> None:
    assert set(mapping.MUSCLES) == set(get_args(MuscleGroup))
    assert dict(mapping.MUSCLES) == SPEC_MUSCLES
    for group in get_args(MuscleGroup):
        answer = mapping.muscle(group)
        if group in NO_COUNTERPART:
            assert answer is None, group
        else:
            assert isinstance(answer, Muscle), group


def test_every_documented_equipment_has_an_answer() -> None:
    assert set(mapping.EQUIPMENT) == set(get_args(EquipmentCategory))
    assert dict(mapping.EQUIPMENT) == SPEC_EQUIPMENT
    for category in get_args(EquipmentCategory):
        assert isinstance(mapping.equipment(category), Equipment), category


def test_unknown_values_fall_back() -> None:
    """A value Hevy adds later: no muscle (not tracked), and equipment as Hevy's `other`."""
    assert mapping.muscle(None) is None
    assert mapping.muscle("tail") is None
    assert mapping.equipment(None) is Equipment.MACHINE
    assert mapping.equipment("hoverboard") is Equipment.MACHINE


def test_secondary_muscles() -> None:
    primary = mapping.muscle("lats")
    assert primary is Muscle.BACK
    hevy = ["upper_back", "biceps", "neck", "biceps"]
    assert mapping.secondary(hevy, primary) == [Muscle.BICEPS]
    assert mapping.secondary(["triceps", "shoulders"], Muscle.CHEST) == [
        Muscle.TRICEPS,
        Muscle.SHOULDERS,
    ]


LONG_ID = "T" * 70


@pytest.mark.parametrize(
    ("template_id", "slug"),
    [
        ("79D0BB3A", "hevy-79d0bb3a"),
        ("4B2E8F10-6C3D-4A1B-9E7F-2D5C8A0B3E61", "hevy-4b2e8f10-6c3d-4a1b-9e7f-2d5c8a0b3e61"),
        (LONG_ID, "hevy-" + hashlib.sha256(LONG_ID.encode()).hexdigest()[:32]),
    ],
    ids=["8 characters", "uuid", "too long"],
)
def test_created_slug(template_id: str, slug: str) -> None:
    made = mapping.created_slug(template_id)
    assert made == slug
    assert len(made) <= 64  # exercises.slug is String(64)
    assert mapping.created_slug(template_id) == made  # the same on every run
