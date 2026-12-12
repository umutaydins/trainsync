"""`/v1/body`: the caller's body measurements and trend weight (P9.1, ADR 0042).

Dates (`from`, `to`) are local days in the caller's time zone (`users.timezone`), both inclusive.
The routes are not registered yet: P9.1 part 2 registers them and writes their bodies.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from trainsync.core.deps import ClockDep, SessionmakerDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.schemas import MeasurementIn, MeasurementOut, MeasurementPage, TrendOut

router = APIRouter(prefix="/v1/body", tags=["training"], responses=UNAUTHORIZED)

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
TREND_DEFAULT_DAYS = 90  # `from` defaults to `to` minus 89 days
NOT_FOUND = error("No such measurement of yours", "measurement not found")

StartQuery = Annotated[
    date | None, Query(alias="from", description="Local day, inclusive", examples=["2026-10-01"])
]
EndQuery = Annotated[
    date | None, Query(alias="to", description="Local day, inclusive", examples=["2026-10-31"])
]


@router.put(
    "/measurements",
    summary="Record a body measurement (idempotent)",
    description=(
        "Stores one sample with source `manual`. The server rounds `measured_at` half up to the "
        "second and keys the sample by its kind, that second, its value and its source name: "
        "the same measurement again is the same row, `201` the first time and `200` with the "
        "stored row after that. The unit follows from the kind."
    ),
    response_model=MeasurementOut,
    responses={
        200: {"description": "The same measurement was stored before: the stored row"},
        201: {"description": "Stored: a new measurement", "model": MeasurementOut},
    },
)
async def put_measurement(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    response: Response,
    body: MeasurementIn,
) -> MeasurementOut:
    raise NotImplementedError("P9.1 part 2")


@router.get(
    "/measurements",
    summary="List my body measurements",
    description=(
        "Newest first (`measured_at`, then `id`), of one kind or of all; `from` and `to` are "
        "local days, both inclusive. Pages are keyset-based: pass `next_cursor` back as `cursor`."
    ),
    response_model=MeasurementPage,
    responses={
        400: error("`to` before `from`, or an invalid cursor", "`to` is before `from`"),
    },
)
async def list_measurements(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    kind: Annotated[MeasurementKind | None, Query(description="Omitted: every kind")] = None,
    start: StartQuery = None,
    end: EndQuery = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(description="`next_cursor` of the previous page")] = None,
) -> MeasurementPage:
    raise NotImplementedError("P9.1 part 2")


@router.delete(
    "/measurements/{measurement_id}",
    summary="Delete one of my body measurements",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"description": "Deleted"}, 404: NOT_FOUND},
)
async def delete_measurement(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    measurement_id: Annotated[int, Path(examples=[42])],
) -> Response:
    raise NotImplementedError("P9.1 part 2")


@router.get(
    "/trend",
    summary="My trend weight",
    description=(
        "The trend weight is an exponential moving average (alpha 0.1) over each local day's "
        "weight, its latest sample: one step per day with a weight, from your first weight on, "
        "so a day's trend does not depend on the range asked for; a day without a weight adds "
        "no point and keeps the trend. The 7- and 28-day changes are taken at `to`. Lean mass "
        "is measured, or derived from a body fat and the nearest weight within 5 minutes. "
        "`to` defaults to today, `from` to 89 days before `to`."
    ),
    response_model=TrendOut,
    response_model_by_alias=True,
    responses={400: error("`to` before `from`", "`to` is before `from`")},
)
async def get_trend(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    start: StartQuery = None,
    end: EndQuery = None,
) -> TrendOut:
    raise NotImplementedError("P9.1 part 2")
