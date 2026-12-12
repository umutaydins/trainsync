"""P9.1, ADR 0042: the two forms of a measurement's dedup key, and a day entry's values.

The hashes were computed outside the code under test (Python's hashlib on the texts below, and
PostgreSQL's `sha256` for the day key, as migration 0024 builds it).
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from trainsync.modules.body.keys import (
    day_entry_values,
    day_key,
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
