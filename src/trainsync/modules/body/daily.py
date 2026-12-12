"""A kind's value per local day (ADR 0042): the one place that decides it.

The value of a day is the latest sample of that day in the user's zone, after a rank by source
(`SOURCE_RANK`, a lower rank wins); a tie in time goes to the later row. Every P9.1 source ranks
equal; P9.16 adds `hevy` with a lower rank (a higher number) here, and nowhere else.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Date, Select, case, cast, func, select

from trainsync.core.localtime import local_moment
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource

SOURCE_RANK: dict[MeasurementSource, int] = {
    MeasurementSource.MANUAL: 0,
    MeasurementSource.APPLE_HEALTH: 0,
    MeasurementSource.APPLE_HEALTH_EXPORT: 0,
    MeasurementSource.CHECKIN: 0,
}
MIDNIGHT = time(0, 0)


@dataclass(frozen=True, slots=True)
class DailyValue:
    day: date
    value: Decimal


def _ranked(
    user_id: int, kind: MeasurementKind, zone: ZoneInfo, start: date | None, end: date | None
) -> Select[date, Decimal, int, datetime, int]:
    """The user's samples of `kind` on the local days `start`..`end` (open ends allowed), each
    with its local day and its source's rank."""
    m = BodyMeasurement
    day = cast(func.timezone(zone.key, m.measured_at), Date).label("day")
    rank = case({s.value: r for s, r in SOURCE_RANK.items()}, value=m.source).label("rank")
    stmt = select(day, m.value, rank, m.measured_at, m.id).where(
        m.user_id == user_id, m.kind == kind.value
    )
    # Bounds as instants (DST-safe), so the index on (user_id, kind, measured_at) serves them.
    if start is not None:
        stmt = stmt.where(m.measured_at >= local_moment(start, MIDNIGHT, zone))
    if end is not None:
        stmt = stmt.where(m.measured_at < local_moment(end + timedelta(days=1), MIDNIGHT, zone))
    return stmt


def daily_values(
    user_id: int,
    kind: MeasurementKind,
    zone: ZoneInfo,
    start: date | None = None,
    end: date | None = None,
    *,
    newest_first: bool = False,
) -> Select[date, Decimal]:
    """One row (day, value) per local day that has a sample, in day order."""
    s = _ranked(user_id, kind, zone, start, end).subquery()
    day_order = s.c.day.desc() if newest_first else s.c.day
    return (
        select(s.c.day, s.c.value)
        .distinct(s.c.day)
        .order_by(day_order, s.c.rank, s.c.measured_at.desc(), s.c.id.desc())
    )
