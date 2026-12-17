"""P9.2, ADR 0049: a value as a phone writes it, to the number that is stored, or why it is not.

The table is the plan's (`docs/log/P9.2-brief.md`, Q4 and Q5). A number is refused where it can be
read as thousands and as decimals for its kind, and never guessed.
"""

# The Turkish word, the other digits and the narrow space are meant.
# ruff: noqa: RUF001

from collections.abc import Sequence
from decimal import Decimal

import pytest

from trainsync.modules.apple_health.amounts import UnusableLineError, read_amount
from trainsync.modules.apple_health.kinds import Kind
from trainsync.modules.apple_health.schemas import ProblemCode
from trainsync.modules.body.models import MeasurementKind, TotalKind

WEIGHT = MeasurementKind.WEIGHT
BODY_FAT = MeasurementKind.BODY_FAT_PCT
LEAN_MASS = MeasurementKind.LEAN_MASS_KG
HEIGHT = MeasurementKind.HEIGHT_CM
RESTING_HR = MeasurementKind.RESTING_HR
STEPS = TotalKind.STEPS
KCAL = TotalKind.ACTIVE_KCAL

NOT_A_NUMBER = ProblemCode.VALUE
TWO_READINGS = ProblemCode.VALUE_TWO_READINGS
OUT_OF_RANGE = ProblemCode.VALUE_RANGE
NO_UNIT = ProblemCode.UNIT_MISSING
OTHER_UNIT = ProblemCode.UNIT

TAKEN: list[tuple[Kind, str, str, str]] = [
    (WEIGHT, "78.4", "kg", "78.40"),
    (WEIGHT, "78,4", "kg", "78.40"),
    (WEIGHT, "78", "kg", "78.00"),
    (WEIGHT, " 78 ", " kg ", "78.00"),
    (WEIGHT, "78.40000152587891", "kg", "78.40"),
    (WEIGHT, "78,40000152587891", "kg", "78.40"),
    (WEIGHT, "78.00000000000000000001", "kg", "78.00"),  # 20 digits after the point
    (WEIGHT, "78,400", "kg", "78.40"),  # 78,400 kg is no weight
    (WEIGHT, "78.125", "kg", "78.13"),  # half up
    (WEIGHT, "172.8", "lb", "78.38"),
    (WEIGHT, "172,842", "lb", "78.40"),
    (WEIGHT, "1,103", "lb", "0.50"),  # 1,103 lb are 500.31 kg: above the limit
    (WEIGHT, "12.35", "st", "78.43"),
    (WEIGHT, "1,234", "kg", "1.23"),  # a known oddity: nothing here is that light
    (WEIGHT, "499.994", "kg", "499.99"),
    (WEIGHT, "0.005", "kg", "0.01"),
    (LEAN_MASS, "61.2", "kg", "61.20"),
    (BODY_FAT, "22.1", "%", "22.10"),
    (BODY_FAT, "22,1", "%", "22.10"),
    (BODY_FAT, "0.221", "%", "22.10"),
    (BODY_FAT, "0,221", "%", "22.10"),
    (BODY_FAT, "22,134", "%", "22.13"),
    (BODY_FAT, "0.5", "", "50.00"),
    (BODY_FAT, "1.1", "yüzde", "1.10"),
    (HEIGHT, "178", "cm", "178.00"),
    (HEIGHT, "1.78", "m", "178.00"),
    (HEIGHT, "1,78", "m", "178.00"),
    (HEIGHT, "1,780", "m", "178.00"),
    (HEIGHT, "5.8399", "ft", "178.00"),
    (HEIGHT, "70.08", "in", "178.00"),
    (RESTING_HR, "52", "count/min", "52.00"),
    (RESTING_HR, "52", "vuru/dk", "52.00"),
    (RESTING_HR, "52.0", "", "52.00"),
    (RESTING_HR, "52,333", "", "52.33"),
    (STEPS, "8214", "count", "8214.00"),
    (STEPS, "8214.0", "adım", "8214.00"),
    (STEPS, "8213,999999", "", "8214.00"),
    (STEPS, "950", "", "950.00"),
    (STEPS, "999999.994", "", "999999.99"),
    (STEPS, "0,125", "", "0.13"),  # a grouped number never starts with a 0
    (KCAL, "412.338", "kcal", "412.34"),
    (KCAL, "412,338", "kcal", "412.34"),  # 412,338 kcal are no day
    (KCAL, "412.3379999999999", "kcal", "412.34"),
    (KCAL, "20,000", "kcal", "20.00"),  # the limit of a day is below 20,000
    (KCAL, "1725.222", "kJ", "412.34"),
    (KCAL, "83,680", "kJ", "20.00"),  # 20,000 kcal
    (KCAL, "412", "KCAL", "412.00"),
]
REFUSED: list[tuple[Kind, str, str, ProblemCode]] = [
    (WEIGHT, "", "kg", NOT_A_NUMBER),
    (WEIGHT, "78.4 kg", "kg", NOT_A_NUMBER),
    (WEIGHT, "-78.4", "kg", NOT_A_NUMBER),
    (WEIGHT, "+78.4", "kg", NOT_A_NUMBER),
    (WEIGHT, "7.84E1", "kg", NOT_A_NUMBER),
    (WEIGHT, "NaN", "kg", NOT_A_NUMBER),
    (WEIGHT, "Infinity", "kg", NOT_A_NUMBER),
    (WEIGHT, "78.", "kg", NOT_A_NUMBER),
    (WEIGHT, ",4", "kg", NOT_A_NUMBER),
    (WEIGHT, "78_4", "kg", NOT_A_NUMBER),
    (WEIGHT, "78.000000000000000000001", "kg", NOT_A_NUMBER),  # 21 digits after the point
    (WEIGHT, "٧٨٫٤", "kg", NOT_A_NUMBER),
    (WEIGHT, "７８.4", "kg", NOT_A_NUMBER),
    (BODY_FAT, "22.1 %", "%", NOT_A_NUMBER),
    (STEPS, "12 345", "", NOT_A_NUMBER),
    (STEPS, "12 345", "", NOT_A_NUMBER),
    (STEPS, "1,234,567", "", NOT_A_NUMBER),
    (KCAL, "1,234.5", "kcal", NOT_A_NUMBER),
    (KCAL, "1.234,5", "kcal", NOT_A_NUMBER),
    (WEIGHT, "1,050", "lb", TWO_READINGS),
    (WEIGHT, "1,102", "lb", TWO_READINGS),  # 499.86 kg: the last one that could be a weight
    (STEPS, "8,214", "count", TWO_READINGS),
    (STEPS, "8.214", "adım", TWO_READINGS),
    (STEPS, "12,345", "", TWO_READINGS),
    (STEPS, "412,338", "", TWO_READINGS),
    (KCAL, "1,234", "kcal", TWO_READINGS),
    (KCAL, "12.345", "kcal", TWO_READINGS),
    (KCAL, "19,999", "kcal", TWO_READINGS),
    (KCAL, "1,725", "kJ", TWO_READINGS),
    (KCAL, "83,679", "kJ", TWO_READINGS),  # 19,999.76 kcal
    (WEIGHT, "0", "kg", OUT_OF_RANGE),
    (WEIGHT, "0.004", "kg", OUT_OF_RANGE),  # 0.00 as it would be stored
    (WEIGHT, "784", "kg", OUT_OF_RANGE),
    (WEIGHT, "499.995", "kg", OUT_OF_RANGE),  # 500.00 as it would be stored
    (LEAN_MASS, "500", "kg", OUT_OF_RANGE),
    (BODY_FAT, "1", "%", OUT_OF_RANGE),  # a share: 100 %
    (BODY_FAT, "99.995", "%", OUT_OF_RANGE),
    (HEIGHT, "178", "m", OUT_OF_RANGE),
    (RESTING_HR, "300", "", OUT_OF_RANGE),
    (STEPS, "999999.996", "", OUT_OF_RANGE),  # more than the column's type holds once rounded
    (STEPS, "1000000", "", OUT_OF_RANGE),
    (KCAL, "20000", "kcal", OUT_OF_RANGE),
    (WEIGHT, "78.4", "", NO_UNIT),
    (LEAN_MASS, "61.2", "  ", NO_UNIT),
    (HEIGHT, "178", "", NO_UNIT),
    (KCAL, "412", "", NO_UNIT),
    (WEIGHT, "78.4", "lbs", OTHER_UNIT),
    (WEIGHT, "78400", "g", OTHER_UNIT),
    (WEIGHT, "78.4", "cm", OTHER_UNIT),
    (HEIGHT, "178", "kg", OTHER_UNIT),
    (KCAL, "412", "Cal", OTHER_UNIT),
    (KCAL, "412", "cal", OTHER_UNIT),
]


def _ids(cases: Sequence[tuple[Kind, str, str, str]]) -> list[str]:
    return [f"{kind}:{text!a}:{unit!a}" for kind, text, unit, _ in cases]


@pytest.mark.parametrize(("kind", "text", "unit", "stored"), TAKEN, ids=_ids(TAKEN))
def test_a_plain_number_is_taken(kind: Kind, text: str, unit: str, stored: str) -> None:
    value = read_amount(kind, text, unit)
    assert (value, value.as_tuple().exponent) == (Decimal(stored), -2)


@pytest.mark.parametrize(("kind", "text", "unit", "code"), REFUSED, ids=_ids(REFUSED))
def test_another_one_is_refused_and_says_why(
    kind: Kind, text: str, unit: str, code: ProblemCode
) -> None:
    with pytest.raises(UnusableLineError) as refused:
        read_amount(kind, text, unit)
    assert refused.value.code == code


@pytest.mark.parametrize("kind", [WEIGHT, BODY_FAT, HEIGHT, STEPS, KCAL])
@pytest.mark.parametrize("digits", [100, 5_000])
def test_a_number_of_a_hundred_digits_is_out_of_range(kind: Kind, digits: int) -> None:
    """Python refuses to round it and to read a longer one as an `int`."""
    unit = {WEIGHT: "lb", HEIGHT: "m", KCAL: "kJ"}.get(kind, "")
    for text in ("9" * digits, "9" * digits + ",4"):
        with pytest.raises(UnusableLineError) as refused:
            read_amount(kind, text, unit)
        assert refused.value.code == OUT_OF_RANGE


@pytest.mark.parametrize(
    ("kind", "unit"), [(STEPS, ""), (KCAL, "kcal")], ids=["steps", "active_kcal"]
)
def test_a_total_of_0_is_a_number(kind: TotalKind, unit: str) -> None:
    """C4: the line has no fault, so who reads it goes on to its day and leaves it out then."""
    for text in ("0", "0,0", "0.004"):
        assert read_amount(kind, text, unit) == 0
    assert read_amount(kind, "0.005", unit) == Decimal("0.01")


def test_the_error_holds_no_word_of_the_line() -> None:
    """Its text can be logged, and a line with its parts in another order has a person's name
    where the number belongs."""
    with pytest.raises(UnusableLineError) as refused:
        read_amount(WEIGHT, "Example's iPhone", "kg")
    assert str(refused.value) == "value"
    assert refused.value.__context__ is None
