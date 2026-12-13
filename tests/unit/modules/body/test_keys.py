"""P9.1, ADR 0042: the forms of a measurement's dedup key, and a day entry's values. P9.16: the
Hevy key per date and a Hevy entry's values.

The hashes were computed outside the code under test (Python's hashlib on the texts below, and
PostgreSQL's `sha256` for the day key, as migration 0024 builds it).
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from trainsync.modules.body.keys import (
    day_entry_values,
    day_key,
    hevy_day_key,
    hevy_entry_values,
    round_to_second,
    round_value,
    sample_key,
)
from trainsync.modules.body.models import MeasurementKind, MeasurementSource

ISTANBUL = ZoneInfo("Europe/Istanbul")
WEIGHT = MeasurementKind.WEIGHT


def test_a_sample_key_hashes_the_rounded_second_and_value() -> None:
    # The text hashed: "weight|2026-10-18T04:42:11Z|78.36|Xiaomi Home" (UTC, half up).
    measured_at = datetime(2026, 10, 18, 7, 42, 10, 600_000, tzinfo=ISTANBUL)
    key = sample_key(WEIGHT, measured_at, Decimal("78.355"), "Xiaomi Home")
    assert key == "eadfe6a7258cc00944a7400a58e787b1aaf54db040bf11262b3d29f80efc6a38"
    # The same sample, written in UTC and a hair later within the same rounded second.
    again = datetime(2026, 10, 18, 4, 42, 10, 999_999, tzinfo=UTC)
    assert sample_key(WEIGHT, again, Decimal("78.36"), "Xiaomi Home") == key
    # Another source name, another value, another second: another key.
    assert sample_key(WEIGHT, measured_at, Decimal("78.355"), None) != key
    assert sample_key(WEIGHT, measured_at, Decimal("78.37"), "Xiaomi Home") != key
    assert (
        sample_key(MeasurementKind.LEAN_MASS_KG, measured_at, Decimal("78.355"), "Xiaomi Home")
        != key
    )


def test_a_day_key_hashes_the_kind_and_the_date_only() -> None:
    assert day_key(WEIGHT, date(2026, 10, 18)) == (
        "b72bac859473f23b2794d9060c5afc3367b71df2b945c5040656dc5b4c8d8fe8"
    )
    assert day_key(WEIGHT, date(2026, 10, 17)) == (
        "2530ed6c0a1aacbe057800fbba42d0e228edc43f3d244b171f90befb1a5721c9"
    )
    assert day_key(MeasurementKind.BODY_FAT_PCT, date(2026, 10, 18)) != day_key(
        WEIGHT, date(2026, 10, 18)
    )


def test_rounding_is_half_up_to_the_second_and_the_hundredth() -> None:
    at = datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)
    assert round_to_second(at.replace(microsecond=500_000)) == at.replace(second=11)
    assert round_to_second(at.replace(microsecond=499_999)) == at
    assert round_to_second(datetime(2026, 10, 18, 7, 42, 10, 600_000, tzinfo=ISTANBUL)) == (
        at.replace(second=11)
    )
    assert round_to_second(at).tzinfo == UTC
    assert round_value(Decimal("78.345")) == Decimal("78.35")  # half up, not half even
    assert round_value(Decimal("78.344")) == Decimal("78.34")
    assert round_value(Decimal("78.4")) == Decimal("78.40")


def test_a_day_entry_is_the_day_s_weight_at_noon_local_time() -> None:
    values = day_entry_values(
        7, WEIGHT, date(2026, 10, 18), Decimal("78.4"), MeasurementSource.CHECKIN, ISTANBUL
    )
    assert values == {
        "user_id": 7,
        "measured_at": datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
        "kind": "weight",
        "value": Decimal("78.40"),
        "unit": "kg",
        "source": "checkin",
        "source_name": None,
        "dedup_key": day_key(WEIGHT, date(2026, 10, 18)),
    }
    # West of UTC, on the day the US leaves daylight saving time: 12:00 PST is 20:00 UTC.
    later = day_entry_values(
        7,
        WEIGHT,
        date(2026, 11, 1),
        Decimal("70.25"),
        MeasurementSource.MANUAL,
        ZoneInfo("America/Los_Angeles"),
    )
    assert later["measured_at"] == datetime(2026, 11, 1, 20, 0, tzinfo=UTC)


def test_the_hevy_key_of_a_date() -> None:
    # The texts hashed: "hevy|weight|2026-12-01" and "hevy|body_fat_pct|2026-12-01".
    key = hevy_day_key(WEIGHT, date(2026, 12, 1))
    assert key == "27a158e65aa5dc2e15c4da1c3b0db2a4968a22c061e56ae9033a13b3097ccbee"
    assert hevy_day_key(MeasurementKind.BODY_FAT_PCT, date(2026, 12, 1)) == (
        "a60c4bf7725237d64e8899a6d89de9900b6e2ed3661b79f9e96d7cfc0bdce79f"
    )
    # Never a day entry's key: the web's weight of that date is a row of its own.
    assert key != day_key(WEIGHT, date(2026, 12, 1))


@pytest.mark.parametrize(
    ("zone", "kind", "unit", "noon"),
    [
        ("Europe/Istanbul", WEIGHT, "kg", datetime(2026, 12, 1, 9, 0, tzinfo=UTC)),
        (
            "America/Los_Angeles",
            MeasurementKind.BODY_FAT_PCT,
            "%",
            datetime(2026, 12, 1, 20, 0, tzinfo=UTC),
        ),
        # 12:00 in Auckland (UTC+13 in December) is 23:00 UTC of the day before.
        (
            "Pacific/Auckland",
            MeasurementKind.LEAN_MASS_KG,
            "kg",
            datetime(2026, 11, 30, 23, 0, tzinfo=UTC),
        ),
    ],
    ids=["istanbul", "los_angeles", "auckland"],
)
def test_a_hevy_entry_stands_at_noon_in_the_user_s_zone(
    zone: str, kind: MeasurementKind, unit: str, noon: datetime
) -> None:
    values = hevy_entry_values(7, kind, date(2026, 12, 1), Decimal("21.355"), ZoneInfo(zone))
    assert values == {
        "user_id": 7,
        "measured_at": noon,
        "kind": kind.value,
        "value": Decimal("21.36"),
        "unit": unit,
        "source": "hevy",
        "source_name": "Hevy",
        "dedup_key": hevy_day_key(kind, date(2026, 12, 1)),
    }
