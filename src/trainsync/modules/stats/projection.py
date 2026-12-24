"""A goal's progress (P9.1, ADR 0042): a least-squares line through its kind's series, projected
to its target. Pure: `goal_series.py` builds the series; an answer rounds, this code does not.

The slope is `body.slope_per_week`'s, per day. A goal is `down` when its target lies below its
start (below the current value without a start). `achieved` once the current value reached the
target; `insufficient_data` without a current value or with fewer than 2 points that hold data,
and then nothing is projected. A line so flat that it reaches the target only after the last day a
date can name gives no date: rounding leaves one of values that are all the same.
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta

from trainsync.modules.stats.body import DAYS_PER_WEEK, slope_per_week
from trainsync.modules.stats.goal_schemas import GoalStatus

MIN_POINTS = 2


@dataclass(frozen=True, slots=True)
class Series:
    """A kind's series as of a day: the points the line goes through, in day order; the current
    value and the day it belongs to; how many points hold data (a week without data is a point
    of 0 that holds none)."""

    points: list[tuple[date, float]]
    current: float | None
    last_day: date | None
    with_data: int


@dataclass(frozen=True, slots=True)
class Progress:
    status: GoalStatus
    progress_pct: float | None
    rate_per_week: float | None
    projected_value: float | None
    projected_date: date | None
    on_track: bool | None


def project(
    series: Series, start: float | None, target: float, target_date: date | None
) -> Progress:
    """`start` is the series' current value as of the day the goal was created."""
    current, last_day = series.current, series.last_day
    if current is None or last_day is None:
        return Progress(GoalStatus.INSUFFICIENT_DATA, None, None, None, None, None)
    down = target < (current if start is None else start)
    reached = current <= target if down else current >= target
    pct = _progress_pct(start, current, target)
    if not reached and series.with_data < MIN_POINTS:
        return Progress(GoalStatus.INSUFFICIENT_DATA, pct, None, None, None, None)
    rate = slope_per_week(series.points)
    slope = None if rate is None else rate / DAYS_PER_WEEK
    value = None
    if target_date is not None and slope is not None:
        value = current + slope * (target_date - last_day).days
    on_date = None
    if not reached and slope is not None and (slope < 0 if down else slope > 0):
        on_date = _days_after(last_day, (target - current) / slope)
    on_track = None
    if target_date is not None:
        on_track = reached or (value is not None and (value <= target if down else value >= target))
    status = GoalStatus.ACHIEVED if reached else GoalStatus.OK
    return Progress(status, pct, rate, value, on_date, on_track)


def _days_after(day: date, days: float) -> date | None:
    """The day on which that many days have passed; None after the last day a date can name."""
    if days > (date.max - day).days:
        return None
    return day + timedelta(days=math.ceil(days))


def _progress_pct(start: float | None, current: float, target: float) -> float | None:
    """How far from the start toward the target, in % (not clamped); None without a start."""
    if start is None or start == target:
        return None
    return (start - current) / (start - target) * 100
