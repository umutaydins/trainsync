"""`/v1/body`: the caller's body measurements and trend weight (P9.1, ADR 0042), and the totals of
a day (P9.2, ADR 0049; from an imported export P9.3, ADR 0050).

Dates (`from`, `to`) are local days in the caller's time zone (`users.timezone`), both inclusive.
The day of a total is the one the phone wrote (`apple_health`), or for an imported export the local
day of its records in the time zone the account had when the file was read (`apple_health_export`).
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.deps import ClockDep, SessionmakerDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.auth.service import Principal
from trainsync.modules.body.daily import ONE_DAY, day_bounds, day_start
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.lean_mass import WINDOW, Sample, lean_masses
from trainsync.modules.body.models import (
    BodyMeasurement,
    MeasurementKind,
    MeasurementSource,
    TotalKind,
)
from trainsync.modules.body.repository import BodyMeasurementRepository, MeasurementKeyset
from trainsync.modules.body.schemas import (
    DailyTotalOut,
    DailyTotalsOut,
    LeanMassOut,
    MeasurementIn,
    MeasurementOut,
    MeasurementPage,
    TrendOut,
    TrendPointOut,
    decode_cursor,
    encode_cursor,
)
from trainsync.modules.body.totals import DailyTotalRepository
from trainsync.modules.body.trend import ALPHA, TrendPoint, change, ema

router = APIRouter(prefix="/v1/body", tags=["training"], responses=UNAUTHORIZED)

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
DEFAULT_DAYS = 90  # the trend and the totals: `from` defaults to `to` minus 89 days
NOT_FOUND = error("No such measurement of yours", "measurement not found")

# The lean masses of a range are paired from the rows of the range widened by twice the window:
# every weight a body fat within one window of the range could pair with is read, so a pairing at
# the range's edge is the one the whole history gives.
LEAN_MARGIN = 2 * WINDOW
LEAN_KINDS = (
    MeasurementKind.WEIGHT,
    MeasurementKind.BODY_FAT_PCT,
    MeasurementKind.LEAN_MASS_KG,
)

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
    async with sessionmaker.begin() as session:
        row, created = await BodyMeasurementRepository(session, principal.user_id).put_sample(
            body.kind, body.measured_at, body.value, MeasurementSource.MANUAL
        )
        out = _out(row)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return out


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
    _check_range(start, end)
    after = decode_cursor(cursor) if cursor else None
    first, past = day_bounds(ZoneInfo(principal.timezone), start, end)
    async with sessionmaker() as session:
        rows = await BodyMeasurementRepository(session, principal.user_id).page(
            kind, first, past, limit + 1, after
        )
    page, more = rows[:limit], len(rows) > limit
    last = page[-1] if more else None
    return MeasurementPage(
        items=[_out(r) for r in page],
        next_cursor=encode_cursor(MeasurementKeyset(last.measured_at, last.id)) if last else None,
    )


@router.delete(
    "/measurements/{measurement_id}",
    summary="Delete one of my body measurements",
    description=(
        "A measurement from Hevy (`source` `hevy`) comes back with the next read of your Hevy "
        "body measurements while Hevy still holds it: change or delete it in Hevy. One from Apple "
        "Health (`apple_health`) comes back with the next run of your Shortcut while it is within "
        "its days: delete it in the Health app first."
    ),
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"description": "Deleted"}, 404: NOT_FOUND},
)
async def delete_measurement(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    measurement_id: Annotated[int, Path(examples=[42])],
) -> Response:
    async with sessionmaker.begin() as session:
        deleted = await BodyMeasurementRepository(session, principal.user_id).delete(measurement_id)
    if not deleted:  # another user's row answers as one that does not exist (ADR 0035)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "measurement not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
    async with sessionmaker() as session:
        return await trend_of(session, principal, clock(), start, end)


@router.get(
    "/daily-totals",
    summary="My steps or active energy per day",
    description=(
        "One total per day, from your iOS Shortcut or from an import of your Apple Health export; "
        "trainsync never adds up two sources. A Shortcut's total is the one your phone worked out, "
        "on the day your phone wrote; of the totals of a day that came in separate requests the "
        "highest is kept. An import's total is the sum of the one source, a device or an app, that "
        "counted most on that day, of the records that start on it in the time zone your account "
        "had when the file was read; of two imports the higher total of a day is kept. Where both "
        "have a total for a day, the higher one is shown. A day without a total is left out. `to` "
        "defaults to today in your time zone, `from` to 89 days before `to`."
    ),
    response_model=DailyTotalsOut,
    response_model_by_alias=True,
    responses={400: error("`to` before `from`", "`to` is before `from`")},
)
async def get_daily_totals(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    kind: Annotated[TotalKind, Query(description="`steps` or `active_kcal`")],
    start: StartQuery = None,
    end: EndQuery = None,
) -> DailyTotalsOut:
    start, end = _days_asked_for(principal, clock(), start, end)
    async with sessionmaker() as session:
        totals = await DailyTotalRepository(session, principal.user_id).between(kind, start, end)
    return DailyTotalsOut.model_validate(
        {
            "kind": kind,
            "from": start,
            "to": end,
            "days": [DailyTotalOut(date=total.day, value=total.value) for total in totals],
        }
    )


async def trend_of(
    session: AsyncSession,
    principal: Principal,
    now: datetime,
    start: date | None = None,
    end: date | None = None,
) -> TrendOut:
    """The answer of `GET /v1/body/trend`, for the worker's weekly message too (P9.9)."""
    zone = ZoneInfo(principal.timezone)
    start, end = _days_asked_for(principal, now, start, end)
    first, past = day_start(start, zone), day_start(end + ONE_DAY, zone)
    repo = BodyMeasurementRepository(session, principal.user_id)
    # From the first weight on, whatever `from` is: a day's trend never depends on the range.
    points = ema(await repo.daily(MeasurementKind.WEIGHT, zone, end=end))
    rows = await repo.between(LEAN_KINDS, first - LEAN_MARGIN, past + LEAN_MARGIN)
    lean = [
        LeanMassOut(measured_at=lm.measured_at, lean_mass_kg=lm.value, derived=lm.derived)
        for lm in lean_masses(*(_samples(rows, kind) for kind in LEAN_KINDS))
        if first <= lm.measured_at < past
    ]
    return TrendOut.model_validate(
        {
            "timezone": principal.timezone,
            "from": start,
            "to": end,
            "alpha": ALPHA,
            "latest": _point(points[-1]) if points else None,
            "change_7d_kg": _rounded(change(points, end, 7)),
            "change_28d_kg": _rounded(change(points, end, 28)),
            "points": [_point(p) for p in points if p.day >= start],
            "lean_mass": lean,
        }
    )


def _days_asked_for(
    principal: Principal, now: datetime, start: date | None, end: date | None
) -> tuple[date, date]:
    """Both ends: `to` is the caller's today when it is left out, and `from` 89 days before `to`,
    or the first date there is."""
    end = end or now.astimezone(ZoneInfo(principal.timezone)).date()
    start = start or end - min(timedelta(days=DEFAULT_DAYS - 1), end - date.min)
    _check_range(start, end)
    return start, end


def _check_range(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and end < start:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "`to` is before `from`")


def _out(row: BodyMeasurement) -> MeasurementOut:
    return MeasurementOut.model_validate(row, from_attributes=True)


def _samples(rows: list[BodyMeasurement], kind: MeasurementKind) -> list[Sample]:
    return [Sample(r.id, r.measured_at, r.value) for r in rows if r.kind == kind.value]


def _point(point: TrendPoint) -> TrendPointOut:
    return TrendPointOut(date=point.day, weight_kg=point.weight, trend_kg=round_value(point.trend))


def _rounded(value: Decimal | None) -> Decimal | None:
    return None if value is None else round_value(value)
