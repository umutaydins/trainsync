"""Trend weight (ADR 0042): an exponential moving average over the daily weights. Pure.

One step per local day that has a weight, `T1 = w1`, `Tk = Tk-1 + ALPHA x (wk - Tk-1)`, seeded at
the user's first weight and run over the whole history, so a day's trend never depends on the
range a caller asks for. A day without a weight adds no point and keeps the trend (carried
forward). `Decimal`, unrounded: an answer rounds, this code does not.
"""

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from trainsync.modules.body.daily import DailyValue

ALPHA = Decimal("0.1")


@dataclass(frozen=True, slots=True)
class TrendPoint:
    day: date
    weight: Decimal  # the day's weight (`daily.py`)
    trend: Decimal  # the trend at the end of that day


def ema(days: Iterable[DailyValue]) -> list[TrendPoint]:
    """One point per day of `days` (in day order, from the user's first weight)."""
    points: list[TrendPoint] = []
    for d in days:
        trend = d.value if not points else points[-1].trend + ALPHA * (d.value - points[-1].trend)
        points.append(TrendPoint(d.day, d.value, trend))
    return points


def trend_on(points: Sequence[TrendPoint], day: date) -> Decimal | None:
    """The trend of the last day on or before `day` that has a weight; None before the first."""
    i = bisect_right([p.day for p in points], day)
    return points[i - 1].trend if i else None


def change(points: Sequence[TrendPoint], as_of: date, days: int) -> Decimal | None:
    """`trend_on(as_of) - trend_on(as_of - days)`; None without a weight on or before either."""
    now = trend_on(points, as_of)
    then = trend_on(points, as_of - timedelta(days=days))
    return None if now is None or then is None else now - then
