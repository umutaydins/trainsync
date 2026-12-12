"""P9.16 spec item 2: what the body read takes from Hevy's entries (plan 3.2, A5), the order
check of page 1 (A3), and what a read may remove (A4; P9.16's QA findings 1 and 2, closed in
P9.17)."""

from datetime import date
from decimal import Decimal

import pytest

from trainsync.integrations.hevy.models import BodyMeasurement
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import DayValue, HevyRemoval
from trainsync.modules.hevy.body import (
    BODY_MAX_PAGES,
    BodyRead,
    DayValues,
    day_values,
    newest_first,
)

DAY = date(2026, 12, 1)
WEIGHT = MeasurementKind.WEIGHT
BODY_FAT = MeasurementKind.BODY_FAT_PCT
LEAN = MeasurementKind.LEAN_MASS_KG


def _entry(day: date = DAY, **values: object) -> BodyMeasurement:
    return BodyMeasurement.model_validate({"date": day.isoformat(), **values})


def test_the_three_fields_become_their_kinds_and_nothing_else() -> None:
    entry = _entry(
        weight_kg=81.4, fat_percent=17.2, lean_mass_kg=66.0, waist=84.5, neck_cm=39, hips=99.0
    )
    assert day_values([entry]) == DayValues(
        values=[
            DayValue(WEIGHT, DAY, Decimal("81.40")),
            DayValue(BODY_FAT, DAY, Decimal("17.20")),
            DayValue(LEAN, DAY, Decimal("66.00")),
        ],
        skipped=0,
        entries=1,
    )


def test_a_value_rounds_half_up_to_a_hundredth() -> None:
    found = day_values([_entry(weight_kg=82.345, fat_percent=17.125)])
    assert [v.value for v in found.values] == [Decimal("82.35"), Decimal("17.13")]


def test_a_null_is_no_value_and_is_not_counted() -> None:
    assert day_values([_entry(weight_kg=None, fat_percent=None)]) == DayValues([], 0, 1)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("weight_kg", 0.0),
        ("weight_kg", -1.5),
        ("weight_kg", 500.0),
        ("weight_kg", 499.996),  # 500.00 once rounded
        ("fat_percent", 0.004),  # 0.00 once rounded
        ("fat_percent", 100.0),
        ("lean_mass_kg", 500.0),
        ("weight_kg", float("nan")),
        ("weight_kg", float("inf")),
    ],
    ids=[
        "zero",
        "negative",
        "500 kg",
        "500 kg rounded",
        "0 % rounded",
        "100 %",
        "lean 500 kg",
        "nan",
        "infinity",
    ],
)
def test_a_value_that_cannot_be_stored_is_skipped(field: str, value: float) -> None:
    """A5: counted as `skipped`, never written; a kept value of the same entry is written."""
    assert day_values([_entry(**{field: value}, neck_cm=40.0)]) == DayValues([], 1, 1)
    other = "weight_kg" if field == "fat_percent" else "fat_percent"
    beside = day_values([_entry(**{field: value, other: 20.0})])
    assert (len(beside.values), beside.skipped) == (1, 1)


def test_an_entry_seen_twice_counts_once_as_first_seen() -> None:
    """The list moved between two pages: the first copy is the one read."""
    other = date(2026, 11, 30)
    found = day_values(
        [_entry(weight_kg=80.0), _entry(other, weight_kg=79.5), _entry(weight_kg=90.0)]
    )
    assert found == DayValues(
        [DayValue(WEIGHT, DAY, Decimal("80.00")), DayValue(WEIGHT, other, Decimal("79.50"))],
        skipped=0,
        entries=2,
    )


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        ([5, 3, 1], True),
        ([], True),
        ([4], True),
        ([1, 3, 5], False),
        ([5, 5, 1], False),
        ([5, 1, 3], False),
    ],
    ids=["falling", "empty", "one entry", "rising", "a date twice", "unsorted"],
)
def test_page_1_is_newest_first_only_while_its_dates_fall_strictly(
    days: list[int], expected: bool
) -> None:
    entries = [_entry(date(2026, 12, day), weight_kg=80.0) for day in days]
    assert newest_first(entries) is expected


def _read(newest: bool, pages: int, page_count: int, *days: date) -> BodyRead:
    entries = [_entry(day, weight_kg=80.0) for day in days]
    return BodyRead(
        full=False, newest_first=newest, pages=pages, page_count=page_count, entries=entries
    )


# Three pages of a list whose page 1 falls (10 entries a page at Hevy, two here).
PAGE_1 = (date(2026, 12, 9), date(2026, 12, 8))
FALLING = (*PAGE_1, date(2026, 12, 5), date(2026, 12, 4), date(2026, 11, 20), date(2026, 11, 12))
# QA's demo of P9.16's finding 1: page 2 holds an entry back-dated to 2024, page 3 ends later.
BACK_DATED = (*PAGE_1, date(2026, 12, 5), date(2024, 1, 1), date(2026, 11, 20), date(2026, 11, 12))


@pytest.mark.parametrize(
    ("read", "expected"),
    [
        (_read(True, 3, 3, *FALLING), "all"),
        (_read(True, 3, 9, *FALLING), date(2026, 11, 12)),
        (_read(True, 3, 9, *BACK_DATED), "none"),
        (_read(False, BODY_MAX_PAGES, 1200, date(2026, 11, 12), date(2026, 12, 9)), "none"),
    ],
    ids=["every_page", "newest", "newest_not_falling_after_page_1", "other_order_capped"],
)
def test_the_removal_of_each_kind_of_read(read: BodyRead, expected: HevyRemoval) -> None:
    """A read of every page removes every row it lacks; a newest read removes from its oldest
    date on only while every entry it read falls strictly (page 1's order covers no later page);
    a read in another order that stopped at the page cap removes nothing."""
    assert read.removal == expected
