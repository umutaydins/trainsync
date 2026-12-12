"""The three forms of a measurement's dedup key (ADR 0042), built here and nowhere else.

- A sample key, `sha256(kind|measured_at to the second|value|source_name)`, for one sample of a
  device or a person: the same sample written twice is one row (insert, or nothing).
- A day key, `sha256(day|kind|date)`, for the writers that keep one value per local date (the
  web's and the bot's `PUT /v1/training/body-metrics/{day}`, the check-in, the rows migration
  0024 moved): the next writer replaces the row (upsert, the last writer wins).
- A Hevy key, `sha256(hevy|kind|date)` (P9.16, ADR 0040), for the one entry per date that Hevy
  keeps: the body read updates the row when Hevy's value changes. It never equals a day key, so a
  day entry and Hevy's value of the same date are two rows, and the day's rank decides.

All are unique per user (`uq_body_measurements_user_dedup_key`), so the same sample of two users
is two rows. Migration 0024 builds the day key in SQL the same way.
"""

import hashlib
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from trainsync.core.localtime import local_moment
from trainsync.modules.body.models import KIND_UNITS, MeasurementKind, MeasurementSource

# A day entry stands at noon local time: the local date holds through a later change of zone
# of up to 11 hours, and no zone has a daylight saving gap at noon.
DAY_ENTRY_TIME = time(12, 0)
HALF_SECOND = timedelta(microseconds=500_000)
HUNDREDTH = Decimal("0.01")
HEVY_SOURCE_NAME = "Hevy"


def round_to_second(moment: datetime) -> datetime:
    """`moment` in UTC, half up to the whole second (what is stored and hashed)."""
    return (moment.astimezone(UTC) + HALF_SECOND).replace(microsecond=0)


def round_value(value: Decimal) -> Decimal:
    """Half up to 0.01 (what is stored and hashed)."""
    return value.quantize(HUNDREDTH, rounding=ROUND_HALF_UP)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sample_key(
    kind: MeasurementKind, measured_at: datetime, value: Decimal, source_name: str | None
) -> str:
    stamp = round_to_second(measured_at).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _sha256(f"{kind}|{stamp}|{round_value(value)}|{source_name or ''}")


def day_key(kind: MeasurementKind, day: date) -> str:
    return _sha256(f"day|{kind}|{day.isoformat()}")


def hevy_day_key(kind: MeasurementKind, day: date) -> str:
    return _sha256(f"hevy|{kind}|{day.isoformat()}")


def sample_values(
    user_id: int,
    kind: MeasurementKind,
    measured_at: datetime,
    value: Decimal,
    source: MeasurementSource,
    source_name: str | None,
) -> dict[str, object]:
    """The columns of a sample: the time and value stored as they are hashed."""
    return {
        "user_id": user_id,
        "measured_at": round_to_second(measured_at),
        "kind": kind.value,
        "value": round_value(value),
        "unit": KIND_UNITS[kind],
        "source": source.value,
        "source_name": source_name,
        "dedup_key": sample_key(kind, measured_at, value, source_name),
    }


def day_entry_values(
    user_id: int,
    kind: MeasurementKind,
    day: date,
    value: Decimal,
    source: MeasurementSource,
    zone: ZoneInfo,
) -> dict[str, object]:
    """The columns of a day entry: `value` of `kind` on the local `day` in `zone`."""
    return {
        "user_id": user_id,
        "measured_at": local_moment(day, DAY_ENTRY_TIME, zone).astimezone(UTC),
        "kind": kind.value,
        "value": round_value(value),
        "unit": KIND_UNITS[kind],
        "source": source.value,
        "source_name": None,
        "dedup_key": day_key(kind, day),
    }


def hevy_entry_values(
    user_id: int, kind: MeasurementKind, day: date, value: Decimal, zone: ZoneInfo
) -> dict[str, object]:
    """The columns of Hevy's `value` of `kind` on its `day`, at noon of that day in `zone`."""
    return {
        "user_id": user_id,
        "measured_at": local_moment(day, DAY_ENTRY_TIME, zone).astimezone(UTC),
        "kind": kind.value,
        "value": round_value(value),
        "unit": KIND_UNITS[kind],
        "source": MeasurementSource.HEVY.value,
        "source_name": HEVY_SOURCE_NAME,
        "dedup_key": hevy_day_key(kind, day),
    }
