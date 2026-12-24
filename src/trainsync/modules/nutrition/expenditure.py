"""A day's energy expenditure, estimated from the food log and the daily weights (ADR 0046).

Pure functions over plain values. A window of days gives its mean logged intake minus the slope of
the weight in kcal. The slope is the median of the slopes between every two daily weights: the
trend weight (`body/trend.py`) lags by nine weighings and would make the estimate too low while a
loss is young. The windows that end on the day and one, two and three weeks before it are smoothed
from the oldest on, so a day's estimate depends on the data up to that day and on nothing stored.

What the data does not give is a `TdeeGap`, never a guess. `Decimal` throughout, and only the
estimate is rounded.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import reduce
from itertools import combinations
from statistics import median
from typing import Literal

from trainsync.modules.body.daily import DailyValue
from trainsync.modules.nutrition.energy import tenth

KCAL_PER_KG = Decimal(7700)

# A window is the longest of 21 to 14 days that begins with a logged day and has enough of them.
LONGEST_DAYS, SHORTEST_DAYS = 21, 14
LOGGED_SHARE = Decimal("0.8")
MIN_WEIGHTS = 6
MIN_WEIGHT_SPAN = timedelta(days=12)  # from the first weight to the last

# Four windows, a week apart. A new one counts one third: 2 parts of the estimate so far, 1 of it.
WINDOWS = 4
WEEK = timedelta(weeks=1)
# What the oldest window can reach back to: the days of the log an estimate reads.
LOG_DAYS = LONGEST_DAYS + (WINDOWS - 1) * WEEK.days

# The multiples of the BMR are in `docs/research/energy-expenditure-range.md`.
# A day of entries below this is left out. The limit of a plausible day there is 0.87 to 0.90; the
# lower mark keeps the true low days of someone who eats little on purpose.
LOGGED_DAY = Decimal("0.8")
# Nobody who is up and about burns less than 1.2 times the BMR, and about 2.5 times is the most that
# can be kept up. The BMR is itself off by more than 10 % for some, so these are the outermost
# bounds: beyond them the numbers do not fit together. Within them a log can still be incomplete.
LOWEST, HIGHEST = Decimal("1.2"), Decimal("2.5")


class TdeeGap(StrEnum):
    """Why there is no estimate."""

    NO_PROFILE = "no_profile"
    NO_BODY_WEIGHT = "no_body_weight"
    NOT_ENOUGH_LOGGED_DAYS = "not_enough_logged_days"
    NOT_ENOUGH_WEIGHTS = "not_enough_weights"
    OUT_OF_RANGE = "out_of_range"


WindowGap = Literal[TdeeGap.NOT_ENOUGH_LOGGED_DAYS, TdeeGap.NOT_ENOUGH_WEIGHTS]


@dataclass(frozen=True, slots=True)
class Window:
    """What the days `first_day`..`last_day` hold; with a `gap` no intake and no slope."""

    first_day: date
    last_day: date
    logged_days: int
    partly_logged_days: int  # with entries that do not reach the mark of a logged day
    weights: int  # days with a weight
    gap: WindowGap | None = None
    mean_intake: Decimal | None = None  # kcal a day, over the logged days
    kg_per_day: Decimal | None = None

    @property
    def days(self) -> int:
        return (self.last_day - self.first_day).days + 1

    @property
    def tdee(self) -> Decimal | None:
        if self.mean_intake is None or self.kg_per_day is None:
            return None
        return self.mean_intake - self.kg_per_day * KCAL_PER_KG


@dataclass(frozen=True, slots=True)
class Estimate:
    """The estimate in kcal a day, rounded to 0.1, or why there is none."""

    tdee: Decimal | None
    gap: TdeeGap | None
    windows: tuple[Window, ...]  # the latest first; empty without a BMR


def logged_day_kcal(bmr: Decimal) -> Decimal:
    """What a day's entries reach for the day to count as logged."""
    return tenth(LOGGED_DAY * bmr)


def estimate(
    intake: Mapping[date, Decimal], weights: Sequence[DailyValue], bmr: Decimal, as_of: date
) -> Estimate:
    """The expenditure as of the end of `as_of`. `intake` holds the kcal of each day with entries,
    `LOG_DAYS` back; `weights` are the daily weights in day order."""
    mark = logged_day_kcal(bmr)
    windows = tuple(_window(as_of - n * WEEK, intake, weights, mark) for n in range(WINDOWS))
    if windows[0].gap is not None:
        return Estimate(None, windows[0].gap, windows)
    tdee = tenth(reduce(_smoothed, [w.tdee for w in reversed(windows) if w.tdee is not None]))
    if not LOWEST * bmr <= tdee <= HIGHEST * bmr:
        return Estimate(None, TdeeGap.OUT_OF_RANGE, windows)
    return Estimate(tdee, None, windows)


def _smoothed(so_far: Decimal, window: Decimal) -> Decimal:
    return (2 * so_far + window) / 3


def _window(
    last_day: date, intake: Mapping[date, Decimal], weights: Sequence[DailyValue], mark: Decimal
) -> Window:
    """The window that ends on `last_day`. The logged days alone decide its length: where its
    weights are too few, a shorter one has no more of them. Without enough logged days at any
    length it has `LONGEST_DAYS`, so its counts show what is missing."""
    first_days = [
        last_day - timedelta(days=days - 1) for days in range(LONGEST_DAYS, SHORTEST_DAYS - 1, -1)
    ]
    found = next((d for d in first_days if _enough_logged(d, last_day, intake, mark)), None)
    first_day = found or first_days[0]
    entries = [kcal for day, kcal in intake.items() if first_day <= day <= last_day]
    logged = [kcal for kcal in entries if kcal >= mark]
    inside = [w for w in weights if first_day <= w.day <= last_day]
    counted = Window(
        first_day, last_day, len(logged), len(entries) - len(logged), weights=len(inside)
    )
    if found is None:
        return replace(counted, gap=TdeeGap.NOT_ENOUGH_LOGGED_DAYS)
    if len(inside) < MIN_WEIGHTS or inside[-1].day - inside[0].day < MIN_WEIGHT_SPAN:
        return replace(counted, gap=TdeeGap.NOT_ENOUGH_WEIGHTS)
    return replace(
        counted, mean_intake=sum(logged, Decimal(0)) / len(logged), kg_per_day=_slope(inside)
    )


def _enough_logged(
    first_day: date, last_day: date, intake: Mapping[date, Decimal], mark: Decimal
) -> bool:
    """The days begin with a logged one, and `LOGGED_SHARE` of them are logged."""
    logged = [day for day, kcal in intake.items() if first_day <= day <= last_day and kcal >= mark]
    days = (last_day - first_day).days + 1
    return first_day in logged and len(logged) >= LOGGED_SHARE * days


def _slope(weights: Sequence[DailyValue]) -> Decimal:
    """kg a day: the median over every two weights, so one mistyped weight or a few days of illness
    do not move it."""
    return median((b.value - a.value) / (b.day - a.day).days for a, b in combinations(weights, 2))
