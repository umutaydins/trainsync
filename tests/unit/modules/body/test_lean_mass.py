"""P9.1, ADR 0042: lean mass, measured or derived on read (`docs/log/P9.1-brief.md`, plan 3.4,
answer A8).

A body fat derives `weight x (1 - body fat / 100)` from the nearest weight within 5 minutes
(300 s, inclusive; a tie goes to the earlier weight, then the lower id), unless a measured lean
mass lies within 5 minutes of that weight. The fixture is the plan's four cases, Europe/Istanbul
(UTC+3), computed by hand. Invented values only.
"""

from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from trainsync.modules.body.lean_mass import LeanMass, Sample, lean_masses

ISTANBUL = ZoneInfo("Europe/Istanbul")


def _at(day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, second, tzinfo=ISTANBUL)


def _utc(day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, second, tzinfo=UTC)


def _s(row_id: int, at: datetime, value: str) -> Sample:
    return Sample(row_id, at, Decimal(value))


# (1) 300 s apart, inclusive: 80.00 x (1 - 20.0 / 100) = 80.00 x 0.80 = 64.00, at the weight's time.
# (2) 301 s apart: nothing.
# (3) two weights 150 s on either side: the earlier, 80.10 x 0.81 = 64.8810 -> 64.88 (the later
#     would give 80.30 x 0.81 = 65.0430 -> 65.04).
# (4) a measured lean mass 180 s from the weight: nothing derived, 63.90 returned as measured
#     (derived it would be 79.80 x 0.80 = 63.84).
WEIGHTS = [
    _s(1, _at(1, 7, 0), "80.00"),
    _s(3, _at(2, 7, 0), "80.40"),
    _s(5, _at(3, 7, 57, 30), "80.10"),
    _s(6, _at(3, 8, 2, 30), "80.30"),
    _s(8, _at(4, 9, 0), "79.80"),
]
BODY_FATS = [
    _s(2, _at(1, 7, 5), "20.0"),
    _s(4, _at(2, 7, 5, 1), "18.5"),
    _s(7, _at(3, 8, 0), "19.0"),
    _s(9, _at(4, 9, 1), "20.0"),
]
MEASURED = [_s(10, _at(4, 9, 3), "63.90")]


def test_the_four_cases_of_the_fixture() -> None:
    assert lean_masses(WEIGHTS, BODY_FATS, MEASURED) == [
        LeanMass(_utc(1, 4, 0), Decimal("64.00"), derived=True),
        LeanMass(_utc(3, 4, 57, 30), Decimal("64.88"), derived=True),
        LeanMass(_utc(4, 6, 3), Decimal("63.90"), derived=False),
    ]


def test_each_case_alone() -> None:
    assert lean_masses(WEIGHTS[:1], BODY_FATS[:1], []) == [
        LeanMass(_utc(1, 4, 0), Decimal("64.00"), derived=True)
    ]
    assert lean_masses(WEIGHTS[1:2], BODY_FATS[1:2], []) == []
    assert lean_masses(WEIGHTS[2:4], BODY_FATS[2:3], []) == [
        LeanMass(_utc(3, 4, 57, 30), Decimal("64.88"), derived=True)
    ]
    # Without the measured one, case 4 derives: 79.80 x 0.80 = 63.84.
    assert lean_masses(WEIGHTS[4:], BODY_FATS[3:], []) == [
        LeanMass(_utc(4, 6, 0), Decimal("63.84"), derived=True)
    ]
    assert lean_masses(WEIGHTS[4:], BODY_FATS[3:], MEASURED) == [
        LeanMass(_utc(4, 6, 3), Decimal("63.90"), derived=False)
    ]


def test_one_weight_is_paired_once_and_a_tie_in_time_goes_to_the_lower_id() -> None:
    # Two body fats near one weight: one derived value, from the first body fat in time:
    # 78.00 x 0.80 = 62.40 (the second would give 78.00 x 0.75 = 58.50).
    once = lean_masses(
        [_s(11, _at(5, 7, 0), "78.00")],
        [_s(13, _at(5, 7, 2), "25.0"), _s(12, _at(5, 7, 1), "20.0")],
        [],
    )
    assert once == [LeanMass(_utc(5, 4, 0), Decimal("62.40"), derived=True)]
    # Two weights at the same instant: the lower id, 79.50 x 0.80 = 63.60 (not 79.00 x 0.80).
    tie = lean_masses(
        [_s(15, _at(6, 7, 0), "79.00"), _s(14, _at(6, 7, 0), "79.50")],
        [_s(16, _at(6, 7, 1), "20.0")],
        [],
    )
    assert tie == [LeanMass(_utc(6, 4, 0), Decimal("63.60"), derived=True)]


def test_nothing_without_a_body_fat() -> None:
    assert lean_masses(WEIGHTS, [], []) == []
    assert lean_masses([], BODY_FATS, []) == []
