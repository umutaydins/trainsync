"""`/v1/training/body-metrics`: body weight per local day (upserted by date).

Backed by `body_measurements` since P9.1 (ADR 0042): `PUT` writes the day entry of the date, so
the next writer of that date (this route or the check-in) replaces it; `GET` lists each local
day's value, the latest sample of the day, in the user's time zone.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from trainsync.core.deps import SessionmakerDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.body.models import MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.training.schemas import Kg, check_range

router = APIRouter(prefix="/v1/training", tags=["training"])

BAD_RANGE = error("`to` before `from`", "`to` is before `from`")
MAX_WEIGHT_KG = 500  # exclusive


BODY_EXAMPLE: dict[str, Any] = {"date": "2026-10-18", "weight_kg": 78.4}


class BodyMetricIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"weight_kg": 78.4}]})

    weight_kg: Decimal = Field(gt=0, lt=MAX_WEIGHT_KG, decimal_places=2)


class BodyMetricOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [BODY_EXAMPLE]})

    date: date
    weight_kg: Kg


class BodyMetricList(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [BODY_EXAMPLE]}]})

    items: list[BodyMetricOut]


@router.put(
    "/body-metrics/{day}",
    summary="Record body weight for a day",
    description=(
        "Upsert by date (idempotent): the weight entry of that local day in your time zone. The "
        "next writer of the date, this route or a check-in's `body_weight_kg`, replaces it."
    ),
    response_model=BodyMetricOut,
    responses={**UNAUTHORIZED},
)
async def put_body_metric(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    day: Annotated[date, Path(examples=["2026-10-18"])],
    body: BodyMetricIn,
) -> BodyMetricOut:
    async with sessionmaker.begin() as session:
        row = await BodyMeasurementRepository(session, principal.user_id).put_day_entry(
            MeasurementKind.WEIGHT,
            day,
            body.weight_kg,
            MeasurementSource.MANUAL,
            ZoneInfo(principal.timezone),
        )
        return BodyMetricOut(date=day, weight_kg=row.value)


@router.get(
    "/body-metrics",
    summary="List body metrics",
    description=(
        "Each local day's weight in your time zone, oldest first; `from`/`to` inclusive. A day's "
        "weight is its latest measurement, so a later one of the same day "
        "(`PUT /v1/body/measurements`) is what this lists for it."
    ),
    response_model=BodyMetricList,
    responses={**UNAUTHORIZED, 400: BAD_RANGE},
)
async def list_body_metrics(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    start: Annotated[date | None, Query(alias="from", examples=["2026-09-01"])] = None,
    end: Annotated[date | None, Query(alias="to", examples=["2026-10-31"])] = None,
) -> BodyMetricList:
    check_range(start, end)
    async with sessionmaker() as session:
        days = await BodyMeasurementRepository(session, principal.user_id).daily(
            MeasurementKind.WEIGHT, ZoneInfo(principal.timezone), start, end
        )
    return BodyMetricList(items=[BodyMetricOut(date=d.day, weight_kg=d.value) for d in days])
