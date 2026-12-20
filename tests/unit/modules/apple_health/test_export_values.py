"""P9.3, ADR 0050: a value, a unit and a date as the export file writes them
(`docs/research/apple-health-export-file.md`, Implication 5): the point is always the decimal sign,
a unit keeps its case, a body fat is a share, and a value is rounded as it is stored, not before."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from trainsync.modules.apple_health.export_xml import (
    LeftOutError,
    export_value,
    moment,
    stored_value,
)
from trainsync.modules.apple_health.import_schemas import LeftOutCode
from trainsync.modules.apple_health.kinds import Kind
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import MeasurementKind, TotalKind

WEIGHT = MeasurementKind.WEIGHT
BODY_FAT = MeasurementKind.BODY_FAT_PCT
LEAN_MASS = MeasurementKind.LEAN_MASS_KG
HEIGHT = MeasurementKind.HEIGHT_CM
RESTING_HR = MeasurementKind.RESTING_HR
STEPS = TotalKind.STEPS
ACTIVE_KCAL = TotalKind.ACTIVE_KCAL


def left_out(kind: Kind, text: str | None, unit: str | None) -> LeftOutCode:
    with pytest.raises(LeftOutError) as raised:
        export_value(kind, text, unit)
    return raised.value.code


@pytest.mark.parametrize(
    ("kind", "text", "unit", "stored"),
    [
        (ACTIVE_KCAL, "412.338", "Cal", "412.34"),
        (ACTIVE_KCAL, "412.338", "kcal", "412.34"),
        (ACTIVE_KCAL, "1725.222", "kJ", "412.34"),  # 412.338...
        (ACTIVE_KCAL, "41.81908", "kJ", "10.00"),  # 9.995 exactly: half up
        (WEIGHT, "78.4", "kg", "78.40"),
        (WEIGHT, "172.842", "lb", "78.40"),
        (WEIGHT, "12.35", "st", "78.43"),
        (LEAN_MASS, "134.9", "lb", "61.19"),
        (HEIGHT, "1.78", "m", "178.00"),
        (HEIGHT, "70", "in", "177.80"),
        (HEIGHT, "5.84", "ft", "178.00"),
        (RESTING_HR, "52", "count/min", "52.00"),
        (STEPS, "8214", "count", "8214.00"),
    ],
)
def test_a_value_in_its_unit_is_the_number_stored(
    kind: Kind, text: str, unit: str, stored: str
) -> None:
    assert round_value(export_value(kind, text, unit)) == Decimal(stored)


@pytest.mark.parametrize(
    ("text", "percent"), [("0.221", "22.10"), ("0.18", "18.00"), ("0.005", "0.50")]
)
def test_a_body_fat_is_always_a_share(text: str, percent: str) -> None:
    assert stored_value(BODY_FAT, export_value(BODY_FAT, text, "%")) == Decimal(percent)


def test_a_body_fat_above_1_is_no_share_and_out_of_range() -> None:
    """The Shortcut takes 22.1 as 22.1 %; in the file it is 2,210 %, never guessed."""
    number = export_value(BODY_FAT, "22.1", "%")
    assert number == Decimal("2210")
    with pytest.raises(LeftOutError) as raised:
        stored_value(BODY_FAT, number)
    assert raised.value.code is LeftOutCode.VALUE_RANGE


@pytest.mark.parametrize("unit", ["cal", "CAL", "KCAL", "Kcal", "kj", "KJ", "J"])
def test_an_energy_unit_is_matched_with_its_case(unit: str) -> None:
    """`cal` is the small calorie: taken for `Cal` every value would be a thousand times too
    large or too small. Nothing is lower-cased."""
    assert left_out(ACTIVE_KCAL, "412", unit) is LeftOutCode.UNIT


@pytest.mark.parametrize(
    ("kind", "unit"),
    [
        (WEIGHT, "KG"),
        (WEIGHT, "g"),
        (BODY_FAT, "percent"),
        (HEIGHT, "mm"),
        (RESTING_HR, "bpm"),
        (RESTING_HR, "count"),
        (STEPS, "steps"),
        (STEPS, "Count"),
        (WEIGHT, ""),
        (WEIGHT, None),
    ],
)
def test_any_other_unit_is_left_out_and_never_guessed(kind: Kind, unit: str | None) -> None:
    assert left_out(kind, "70", unit) is LeftOutCode.UNIT


@pytest.mark.parametrize(
    "text",
    [
        "78,4",  # a comma: the file writes a point
        "1,234",
        "1e3",
        "1E3",
        "-5",
        "+5",
        " 78.4",
        "78.4 ",
        "78.",
        ".5",
        "",
        "NaN",
        "Infinity",
        "\u0667\u0668",  # Arabic-Indic digits, which `Decimal` would read
        "1" * 41,
        "1." + "1" * 39,
    ],
)
def test_a_value_in_another_form_is_left_out(text: str) -> None:
    assert left_out(WEIGHT, text, "kg") is LeftOutCode.VALUE_FORM


def test_a_value_of_40_characters_is_read() -> None:
    assert export_value(STEPS, "1" * 40, "count") == Decimal("1" * 40)
    assert export_value(WEIGHT, "0." + "1" * 38, "kg") == Decimal("0." + "1" * 38)


def test_a_record_without_a_value_is_left_out_as_such() -> None:
    assert left_out(WEIGHT, None, "kg") is LeftOutCode.NO_VALUE


def test_nothing_is_rounded_before_the_sum() -> None:
    """A record of a total keeps every digit; only the day's sum is rounded."""
    assert export_value(ACTIVE_KCAL, "0.004", "Cal") == Decimal("0.004")
    assert abs(export_value(ACTIVE_KCAL, "0.004184", "kJ") - Decimal("0.001")) < Decimal("1e-45")
    long = "1234567890.123456789012345678901234567"
    assert export_value(STEPS, long, "count") == Decimal(long)


@pytest.mark.parametrize(
    ("kind", "number", "stored"),
    [
        (WEIGHT, "0.005", "0.01"),
        (WEIGHT, "499.994", "499.99"),
        (BODY_FAT, "99.99", "99.99"),
        (HEIGHT, "299.99", "299.99"),
        (RESTING_HR, "299.994", "299.99"),
    ],
)
def test_a_sample_inside_its_kind_s_range_is_kept(kind: Kind, number: str, stored: str) -> None:
    assert stored_value(kind, Decimal(number)) == Decimal(stored)


@pytest.mark.parametrize(
    ("kind", "number"),
    [
        (WEIGHT, "0"),
        (WEIGHT, "0.004"),  # 0.00 as stored
        (WEIGHT, "499.995"),  # 500.00 as stored
        (WEIGHT, "500"),
        (WEIGHT, "1" * 40),
        (BODY_FAT, "100"),
        (HEIGHT, "300"),
        (RESTING_HR, "300"),
    ],
)
def test_a_sample_outside_its_kind_s_range_is_left_out(kind: Kind, number: str) -> None:
    with pytest.raises(LeftOutError) as raised:
        stored_value(kind, Decimal(number))
    assert raised.value.code is LeftOutCode.VALUE_RANGE


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-01 10:00:00 +0300", datetime(2026, 12, 1, 7, tzinfo=UTC)),
        ("2026-12-01 10:00:00 -0400", datetime(2026, 12, 1, 14, tzinfo=UTC)),
        ("2026-12-01 10:00:00 +0000", datetime(2026, 12, 1, 10, tzinfo=UTC)),
        ("2026-12-01 10:00:00 +0530", datetime(2026, 12, 1, 4, 30, tzinfo=UTC)),
        ("2026-12-01 10:00:00 -2359", datetime(2026, 12, 2, 9, 59, tzinfo=UTC)),
    ],
)
def test_a_date_is_the_moment_its_offset_places(text: str, expected: datetime) -> None:
    read = moment(text)
    assert read == expected
    assert read.utcoffset() == _offset_of(text)


def _offset_of(text: str) -> timedelta:
    sign = -1 if text[20] == "-" else 1
    return sign * timedelta(hours=int(text[21:23]), minutes=int(text[23:25]))


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "2026-12-01T10:00:00+0300",
        "2026-12-01T10:00:00 +0300",
        "2026-12-01 10:00:00 +03:00",
        "2026-12-01 10:00:00",
        "2026-12-01 10:00 +0300",
        "2026-12-01 10:00:00.5 +0300",
        "2026-12-01 10:00:00 +0300 ",
        "2026-W48 10:00:00 +0300",
        "2026-13-01 10:00:00 +0300",
        "2026-02-30 10:00:00 +0300",
        "2026-12-01 24:00:00 +0300",
        "2026-12-01 10:00:60 +0300",
        "0000-12-01 10:00:00 +0300",
        "2026-12-01 10:00:00 +2400",
        "2026-12-01 10:00:00 +0360",
        "\uff12\uff10\uff12\uff16-12-01 10:00:00 +0300",  # full-width digits
    ],
)
def test_a_date_in_another_form_is_left_out(text: str | None) -> None:
    with pytest.raises(LeftOutError) as raised:
        moment(text)
    assert raised.value.code is LeftOutCode.DATE_FORM


def test_an_offset_is_kept_as_written() -> None:
    assert moment("2026-12-01 10:00:00 -0430").utcoffset() == -timedelta(hours=4, minutes=30)
    assert moment("2026-12-01 10:00:00 +0000").tzinfo == UTC
