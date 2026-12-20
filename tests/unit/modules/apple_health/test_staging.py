"""P9.3, ADR 0050: the staging file of an import. The records of totals without their exact
repeats, the total of a day as the source with the largest sum (never a sum over sources), rounded
once, and the samples in the order they were read."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from trainsync.modules.apple_health.staging import STAGED_ROWS, Staging
from trainsync.modules.body.models import MeasurementKind, TotalKind
from trainsync.modules.body.repository import SampleValue
from trainsync.modules.body.totals import DayTotal

STEPS = TotalKind.STEPS
ACTIVE_KCAL = TotalKind.ACTIVE_KCAL
DAY = date(2026, 3, 14)
OTHER_DAY = date(2026, 3, 15)
T0 = 1_773_446_400  # some second of that day


def totals_of(staging: Staging) -> list[DayTotal]:
    return [total for batch in staging.totals(1000) for total in batch]


def add(
    staging: Staging,
    kind: TotalKind,
    source: int,
    start: int,
    value: str,
    day: date = DAY,
    end: int | None = None,
) -> None:
    finish = start + 60 if end is None else end
    staging.add_record(kind, source, start, finish, Decimal(value), day.toordinal())


@pytest.fixture
def staging(tmp_path: Path) -> Iterator[Staging]:
    with Staging(tmp_path / "staging.sqlite") as made:
        yield made


def test_a_day_s_total_is_its_largest_source_not_a_sum(staging: Staging) -> None:
    """A Watch and a phone that both saw the day: the larger one, never both added up."""
    for minute in range(10):
        add(staging, STEPS, 0, T0 + 600 * minute, "500")  # the Watch: 5,000
        add(staging, STEPS, 1, T0 + 600 * minute + 1, "450")  # the phone: 4,500
    sums = staging.sum_days()
    assert totals_of(staging) == [DayTotal(STEPS, DAY, Decimal("5000.00"))]
    assert sums.days == {STEPS: 1}
    assert sums.out_of_range == 0


def test_a_source_that_writes_the_day_as_one_record_counts_once(staging: Staging) -> None:
    """Three sources with one record a day each: the largest, not their sum."""
    add(staging, ACTIVE_KCAL, 0, T0, "410.5")
    add(staging, ACTIVE_KCAL, 1, T0, "395")
    add(staging, ACTIVE_KCAL, 2, T0 + 1, "412.25")
    staging.sum_days()
    assert totals_of(staging) == [DayTotal(ACTIVE_KCAL, DAY, Decimal("412.25"))]


def test_each_kind_and_day_has_its_own_largest_source(staging: Staging) -> None:
    add(staging, STEPS, 0, T0, "100")
    add(staging, STEPS, 1, T0 + 1, "200")
    add(staging, STEPS, 0, T0 + 86_400, "300", OTHER_DAY)
    add(staging, STEPS, 1, T0 + 86_401, "250", OTHER_DAY)
    add(staging, ACTIVE_KCAL, 1, T0, "20")
    add(staging, ACTIVE_KCAL, 0, T0 + 1, "30")
    sums = staging.sum_days()
    assert totals_of(staging) == [
        DayTotal(STEPS, DAY, Decimal("200.00")),
        DayTotal(STEPS, OTHER_DAY, Decimal("300.00")),
        DayTotal(ACTIVE_KCAL, DAY, Decimal("30.00")),
    ]
    assert sums.days == {STEPS: 2, ACTIVE_KCAL: 1}


def test_nothing_is_rounded_before_the_sum(staging: Staging) -> None:
    """1,000 records of 0.004 kcal are 4 kcal, not 1,000 times 0.00."""
    for second in range(1000):
        add(staging, ACTIVE_KCAL, 0, T0 + second, "0.004")
    add(staging, ACTIVE_KCAL, 1, T0, "3.995")  # 4.00 rounded, 3.995 before: smaller
    staging.sum_days()
    assert totals_of(staging) == [DayTotal(ACTIVE_KCAL, DAY, Decimal("4.00"))]


def test_the_day_s_sum_is_rounded_half_up_once(staging: Staging) -> None:
    add(staging, ACTIVE_KCAL, 0, T0, "0.0025")
    add(staging, ACTIVE_KCAL, 0, T0 + 1, "0.0025")
    staging.sum_days()
    assert totals_of(staging) == [DayTotal(ACTIVE_KCAL, DAY, Decimal("0.01"))]


def test_an_exact_repeat_is_counted_once(staging: Staging) -> None:
    """The same kind, source, start, end and value, whatever the device said."""
    add(staging, STEPS, 0, T0, "500")
    add(staging, STEPS, 0, T0, "500")
    add(staging, STEPS, 0, T0, "500")
    add(staging, STEPS, 0, T0, "501")  # another value
    add(staging, STEPS, 0, T0, "500", end=T0 + 61)  # another end
    add(staging, STEPS, 1, T0, "500")  # another source
    add(staging, STEPS, 0, T0 + 1, "500")  # another start
    staging.sum_days()
    assert staging.repeats == 2
    assert totals_of(staging) == [DayTotal(STEPS, DAY, Decimal("2001.00"))]


def test_repeats_are_counted_across_flushes(staging: Staging) -> None:
    for second in range(STAGED_ROWS + 5):
        add(staging, STEPS, 0, T0 + second % 7, "1")
    staging.sum_days()
    assert staging.repeats == STAGED_ROWS + 5 - 7


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        (STEPS, ["999999.996"]),  # 1,000,000.00 as stored
        (STEPS, ["600000", "400000"]),
        (ACTIVE_KCAL, ["20000"]),
        (ACTIVE_KCAL, ["0.001", "0.003"]),  # 0.00 as stored
        (STEPS, ["0"]),
    ],
)
def test_a_day_whose_total_is_out_of_range_gives_none(
    staging: Staging, kind: TotalKind, values: list[str]
) -> None:
    """Its records are counted, and the other days are kept."""
    for second, value in enumerate(values):
        add(staging, kind, 0, T0 + second, value)
    add(staging, kind, 0, T0 + 86_400, "10", OTHER_DAY)
    sums = staging.sum_days()
    assert totals_of(staging) == [DayTotal(kind, OTHER_DAY, Decimal("10.00"))]
    assert sums.days == {kind: 1}
    assert sums.out_of_range == len(values)


def test_the_largest_total_inside_its_range_is_kept(staging: Staging) -> None:
    add(staging, STEPS, 0, T0, "999999.994")
    add(staging, ACTIVE_KCAL, 0, T0, "19999.99")
    sums = staging.sum_days()
    assert totals_of(staging) == [
        DayTotal(STEPS, DAY, Decimal("999999.99")),
        DayTotal(ACTIVE_KCAL, DAY, Decimal("19999.99")),
    ]
    assert sums.out_of_range == 0


def test_the_samples_come_back_in_the_order_they_were_read(staging: Staging) -> None:
    written = [
        SampleValue(
            MeasurementKind.WEIGHT,
            datetime(2026, 3, 14, 7, minute, tzinfo=UTC),
            Decimal("78.40") + minute,
            "Made-up Scale" if minute % 2 else None,
        )
        for minute in (5, 1, 3, 2)
    ]
    for sample in written:
        staging.add_sample(sample.kind, sample.measured_at, sample.value, sample.source_name)
    staging.flush()
    assert [sample for batch in staging.samples(3) for sample in batch] == written
    assert [len(batch) for batch in staging.samples(3)] == [3, 1]


def test_dropped_samples_are_gone_before_and_after_a_flush(staging: Staging) -> None:
    moment = datetime(2026, 3, 14, 7, tzinfo=UTC)
    for minute in range(STAGED_ROWS + 1):
        staging.add_sample(MeasurementKind.WEIGHT, moment, Decimal(minute % 400 + 1), None)
    staging.drop_samples()
    staging.flush()
    assert list(staging.samples(1000)) == []


def test_a_staging_file_is_made_anew(tmp_path: Path) -> None:
    """A read that runs again does not find the records of the one before."""
    path = tmp_path / "staging.sqlite"
    with Staging(path) as first:
        add(first, STEPS, 0, T0, "500")
        first.sum_days()
    with Staging(path) as second:
        add(second, STEPS, 0, T0, "500")
        second.sum_days()
        assert second.repeats == 0
        assert totals_of(second) == [DayTotal(STEPS, DAY, Decimal("500.00"))]
