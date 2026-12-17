"""P9.2, ADR 0049: what a Shortcut calls a kind, and its value in the unit that trainsync stores."""

# The Turkish words are meant.
# ruff: noqa: RUF001

from decimal import Decimal

import pytest

from trainsync.modules.apple_health.kinds import (
    KIND_NAMES,
    UNITS,
    Kind,
    in_stored_unit,
    kind_named,
    limit_of,
)
from trainsync.modules.apple_health.schemas import KINDS
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import MeasurementKind, TotalKind

WEIGHT = MeasurementKind.WEIGHT
BODY_FAT = MeasurementKind.BODY_FAT_PCT
LEAN_MASS = MeasurementKind.LEAN_MASS_KG
HEIGHT = MeasurementKind.HEIGHT_CM
RESTING_HR = MeasurementKind.RESTING_HR
STEPS = TotalKind.STEPS
ACTIVE_KCAL = TotalKind.ACTIVE_KCAL

NAMES: dict[str, Kind] = {
    "weight": WEIGHT,
    "body mass": WEIGHT,
    "body fat percentage": BODY_FAT,
    "lean body mass": LEAN_MASS,
    "height": HEIGHT,
    "resting heart rate": RESTING_HR,
    "steps": STEPS,
    "active energy": ACTIVE_KCAL,
    "active calories": ACTIVE_KCAL,
}


@pytest.mark.parametrize(("name", "kind"), NAMES.items(), ids=NAMES)
def test_a_name_in_any_case_is_its_kind(name: str, kind: Kind) -> None:
    assert [kind_named(n) for n in (name, name.upper(), name.title(), f"  {name} ")] == [kind] * 4


def test_the_names_are_the_ones_above_and_hold_the_seven_the_answer_lists() -> None:
    assert NAMES == KIND_NAMES
    assert {kind_named(word) for word in KINDS.split(", ")} == set(NAMES.values())
    assert len(KINDS.split(", ")) == 7


@pytest.mark.parametrize(
    "name",
    ["Kilo", "Ağırlık", "body mass index", "bmi", "weight kg", "active", "body_fat_pct", ""],
)
def test_another_word_is_no_kind(name: str) -> None:
    """Nor is a word of trainsync's own tables, such as `body_fat_pct`."""
    assert kind_named(name) is None


@pytest.mark.parametrize(
    ("kind", "number", "unit", "stored"),
    [
        (WEIGHT, "78.4", "kg", "78.40"),
        (WEIGHT, "172.842", "lb", "78.40"),  # 78.3999...
        (WEIGHT, "12.35", "st", "78.43"),  # 78.4261...
        (LEAN_MASS, "61.2", "kg", "61.20"),
        (LEAN_MASS, "134.9", "lb", "61.19"),
        (LEAN_MASS, "9.5", "st", "60.33"),
        (HEIGHT, "178", "cm", "178.00"),
        (HEIGHT, "1.78", "m", "178.00"),
        (HEIGHT, "70", "in", "177.80"),
        (HEIGHT, "5.84", "ft", "178.00"),  # 178.0032
        (ACTIVE_KCAL, "412.338", "kcal", "412.34"),
        (ACTIVE_KCAL, "1725.222", "kj", "412.34"),  # 412.338...
        (ACTIVE_KCAL, "41.81908", "kj", "10.00"),  # 9.995 exactly: half up
    ],
)
def test_a_number_in_the_unit_its_kind_is_stored_in(
    kind: Kind, number: str, unit: str, stored: str
) -> None:
    assert round_value(in_stored_unit(kind, Decimal(number), unit)) == Decimal(stored)


def test_the_units_that_are_read() -> None:
    """The other kinds have one unit on every phone, and nothing is read from its name."""
    masses = {"kg", "lb", "st"}
    assert {kind: set(units) for kind, units in UNITS.items()} == {
        WEIGHT: masses,
        LEAN_MASS: masses,
        HEIGHT: {"cm", "m", "in", "ft"},
        ACTIVE_KCAL: {"kcal", "kj"},
    }
    assert in_stored_unit(RESTING_HR, Decimal(52), "vuru/dk") == 52
    assert in_stored_unit(STEPS, Decimal(8214), "adım") == 8214


@pytest.mark.parametrize(
    ("number", "percent"),
    [
        ("22.1", "22.10"),
        ("0.221", "22.10"),
        ("0.005", "0.50"),
        ("1", "100.00"),  # nobody has 1 % of body fat; the limit refuses 100 %
        ("1.01", "1.01"),
    ],
)
def test_a_body_fat_up_to_1_is_a_share(number: str, percent: str) -> None:
    assert round_value(in_stored_unit(BODY_FAT, Decimal(number), "%")) == Decimal(percent)


def test_only_a_body_fat_is_ever_a_share() -> None:
    for kind, unit in ((WEIGHT, "kg"), (HEIGHT, "cm"), (STEPS, ""), (ACTIVE_KCAL, "kcal")):
        assert in_stored_unit(kind, Decimal("0.5"), unit) == Decimal("0.5")


def test_a_kind_s_limit_is_the_one_its_table_has() -> None:
    assert {kind: limit_of(kind) for kind in NAMES.values()} == {
        WEIGHT: 500,
        BODY_FAT: 100,
        LEAN_MASS: 500,
        HEIGHT: 300,
        RESTING_HR: 300,
        STEPS: 1_000_000,
        ACTIVE_KCAL: 20_000,
    }
