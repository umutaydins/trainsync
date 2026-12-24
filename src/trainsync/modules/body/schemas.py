"""Requests and answers of `/v1/body` (P9.1, ADR 0042; the totals of a day P9.2, ADR 0049).

Units are fixed per kind (`KIND_UNITS`); these routes never convert. Every number of an answer is
a JSON number.
"""

import base64
import binascii
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Self

from fastapi import HTTPException, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PlainSerializer, model_validator

from trainsync.modules.body.models import (
    KIND_LIMITS,
    MeasurementKind,
    MeasurementSource,
    TotalKind,
)
from trainsync.modules.body.repository import MeasurementKeyset

# Exact decimals in the database and in requests; answers send JSON numbers.
Number = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]

MEASUREMENT_EXAMPLE: dict[str, Any] = {
    "id": 42,
    "kind": "weight",
    "value": 78.4,
    "unit": "kg",
    "measured_at": "2026-10-18T04:42:10Z",
    "source": "apple_health",
    "source_name": "Xiaomi Home",
    "created_at": "2026-10-18T04:45:00Z",
}
# The trend fixture of the plan (`docs/log/P9.1-brief.md`, 3.3 and 3.4), Europe/Istanbul.
LATEST_EXAMPLE: dict[str, Any] = {"date": "2026-10-29", "weight_kg": 78.0, "trend_kg": 79.83}
TREND_EXAMPLE: dict[str, Any] = {
    "timezone": "Europe/Istanbul",
    "from": "2026-10-01",
    "to": "2026-10-29",
    "alpha": 0.1,
    "latest": LATEST_EXAMPLE,
    "change_7d_kg": -0.2,
    "change_28d_kg": -0.17,
    "points": [
        {"date": "2026-10-01", "weight_kg": 80.0, "trend_kg": 80.0},
        {"date": "2026-10-02", "weight_kg": 81.0, "trend_kg": 80.1},
        {"date": "2026-10-04", "weight_kg": 79.0, "trend_kg": 79.99},
        {"date": "2026-10-08", "weight_kg": 79.9, "trend_kg": 79.98},
        {"date": "2026-10-09", "weight_kg": 80.5, "trend_kg": 80.03},
        LATEST_EXAMPLE,
    ],
    "lean_mass": [{"measured_at": "2026-10-01T04:00:00Z", "lean_mass_kg": 64.0, "derived": True}],
}
DAILY_TOTALS_EXAMPLE: dict[str, Any] = {
    "kind": "steps",
    "from": "2026-10-12",
    "to": "2026-10-18",
    "days": [
        {"date": "2026-10-16", "value": 9800.0},
        {"date": "2026-10-17", "value": 12345.0},
        {"date": "2026-10-18", "value": 8214.0},
    ],
}


class MeasurementIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"kind": "weight", "value": 78.4, "measured_at": "2026-10-18T07:42:10+03:00"}
            ]
        },
    )

    kind: MeasurementKind
    value: Decimal = Field(
        gt=0,
        lt=max(KIND_LIMITS.values()),
        decimal_places=2,
        description=(
            "In the kind's unit, above 0 and below the kind's limit: weight and lean_mass_kg "
            "500 kg, body_fat_pct 100 %, height_cm 300 cm, bmi 200 kg/m2, resting_hr 300 bpm"
        ),
    )
    measured_at: AwareDatetime = Field(
        description="With an offset; stored rounded half up to the second"
    )

    @model_validator(mode="after")
    def _below_the_kind_s_limit(self) -> Self:
        limit = KIND_LIMITS[self.kind]
        if self.value >= limit:
            raise ValueError(f"a {self.kind.value} value must be below {limit}")
        return self


class MeasurementOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [MEASUREMENT_EXAMPLE]})

    id: int
    kind: MeasurementKind
    value: Number
    unit: str = Field(description="Fixed per kind: kg, %, cm, kg/m2 or bpm")
    measured_at: datetime
    source: MeasurementSource
    source_name: str | None = Field(description="The device or app that measured; null if none")
    created_at: datetime


class MeasurementPage(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [MEASUREMENT_EXAMPLE],
                    "next_cursor": "eyJtZWFzdXJlZF9hdCI6ICIyMDI2LTEwLTE4VDA0OjQyOjEwKzAwOjAwIiwgImlkIjogNDJ9",  # noqa: E501
                }
            ]
        }
    )

    items: list[MeasurementOut] = Field(description="Newest first: `measured_at`, then `id`")
    next_cursor: str | None = Field(
        description="Pass as `cursor` for the next page; `null` on the last page"
    )


class TrendPointOut(BaseModel):
    date: date
    weight_kg: Number = Field(description="The day's weight: its latest sample")
    trend_kg: Number = Field(description="The trend weight at the end of that day")


class LeanMassOut(BaseModel):
    measured_at: datetime
    lean_mass_kg: Number
    derived: bool = Field(
        description="true: weight x (1 - body fat / 100), from a body fat and the nearest weight "
        "within 5 minutes; false: measured"
    )


class TrendOut(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True, json_schema_extra={"examples": [TREND_EXAMPLE]}
    )

    timezone: str = Field(description="Your time zone, which decides the local days")
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    alpha: Number = Field(description="The smoothing factor of the moving average")
    latest: TrendPointOut | None = Field(
        description="The last weigh-in on or before `to`; null if none"
    )
    change_7d_kg: Number | None = Field(
        description="Trend at `to` minus trend 7 days earlier; null without a weight by then"
    )
    change_28d_kg: Number | None = Field(
        description="Trend at `to` minus trend 28 days earlier; null without a weight by then"
    )
    points: list[TrendPointOut] = Field(
        description="One per local day with a weight in `from`..`to`, oldest first"
    )
    lean_mass: list[LeanMassOut] = Field(
        description="Measured and derived lean masses in `from`..`to`, by `measured_at`"
    )


class DailyTotalOut(BaseModel):
    date: date
    value: Number = Field(
        description=(
            "The day's total, the highest that trainsync could use for that day: the one your "
            "phone worked out, or an import's sum of the source that counted most that day"
        )
    )


class DailyTotalsOut(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True, json_schema_extra={"examples": [DAILY_TOTALS_EXAMPLE]}
    )

    kind: TotalKind = Field(description="`steps`, a count, or `active_kcal`, in kcal")
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    days: list[DailyTotalOut] = Field(
        description="One per day with a total in `from`..`to`, oldest first"
    )


def encode_cursor(keyset: MeasurementKeyset) -> str:
    """The keyset of a page's last row (ADR 0009), as the activities and workouts encode theirs."""
    raw = json.dumps({"measured_at": keyset.measured_at.isoformat(), "id": keyset.id})
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> MeasurementKeyset:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        measured_at = datetime.fromisoformat(data["measured_at"])
        row_id = data["id"]
        if not isinstance(row_id, int) or measured_at.tzinfo is None:
            raise ValueError("bad cursor fields")
    except (ValueError, KeyError, TypeError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid cursor") from exc
    return MeasurementKeyset(measured_at, row_id)
