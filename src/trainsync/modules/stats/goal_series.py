"""The series of a goal's kind as of a day (P9.1, ADR 0042), for `projection.py`.

- `weight`, `body_fat_pct`: the trend of `modules/body` (from the user's first value) on the days
  with a value in the 28 days ending that day; current: the trend on that day (carried forward).
- `e1rm`: the best e1RM of the goal's exercise per local day of the same 28 days, as the
  statistics count it (working sets of 1 to `STATS_E1RM_MAX_REPS` reps); current: the last point.
- `weekly_volume`, `running_km`: the tonnage of working sets, or the distance of the `run` group in
  km, per ISO week of the 8 complete weeks before that day's week (its own week is left out), a
  week without data counting 0; current: the last of these weeks.

Days and weeks are local to the user's zone (`Scope`), and activities count as `/v1/stats` counts
them (the user's active athletes, not deleted).
"""

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.activities.reads import ReadRepository
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.body.trend import TrendPoint, ema, trend_on
from trainsync.modules.stats import series as series_data
from trainsync.modules.stats.endurance import SportGroup
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.stats.periods import Bucket, Window, bucket_start
from trainsync.modules.stats.projection import Series
from trainsync.modules.stats.scope import Scope
from trainsync.modules.stats.strength import daily_best_e1rm

DAYS = 28
WEEKS = 8
METRES_PER_KM = 1000
TREND_KINDS = {
    GoalKind.WEIGHT: MeasurementKind.WEIGHT,
    GoalKind.BODY_FAT_PCT: MeasurementKind.BODY_FAT_PCT,
}


def _first_of_days(day: date) -> date:
    return day - timedelta(days=DAYS - 1)


def trend_series(points: Sequence[TrendPoint], day: date) -> Series:
    """The trend on the days with a value in the 28 days ending `day`."""
    first = _first_of_days(day)
    inside = [(p.day, float(p.trend)) for p in points if first <= p.day <= day]
    current = trend_on(points, day)
    if current is None:
        return Series(inside, None, None, 0)
    last_day = max(p.day for p in points if p.day <= day)
    return Series(inside, float(current), last_day, len(inside))


def daily_series(best: Mapping[date, Decimal], day: date) -> Series:
    """The values of the days in the 28 days ending `day`; the last one is current."""
    first = _first_of_days(day)
    inside = sorted((d, float(v)) for d, v in best.items() if first <= d <= day)
    if not inside:
        return Series([], None, None, 0)
    last_day, current = inside[-1]
    return Series(inside, current, last_day, len(inside))


def weeks_before(day: date) -> Window:
    """The 8 complete ISO weeks before the week of `day`, as local days (Monday .. Sunday)."""
    monday = bucket_start(day, Bucket.WEEK)
    return Window(monday - timedelta(weeks=WEEKS), monday - timedelta(days=1))


def weekly_series(totals: Mapping[date, float], day: date, scale: float = 1) -> Series:
    """The sum of each of the weeks before `day`'s week (`weeks_before`), divided by `scale`."""
    weeks = series_data.bucketize(dict(totals), weeks_before(day), Bucket.WEEK, mean=False)
    points = [(p.start, (p.value or 0.0) / scale) for p in weeks]
    last_day, current = points[-1]
    return Series(points, current, last_day, sum(1 for _, value in points if value > 0))


async def goal_scope(session: AsyncSession, user_id: int, zone: ZoneInfo) -> Scope:
    """The statistics' scope of the user, as `/v1/stats` builds it (every active athlete)."""
    athletes = await ReadRepository(session, user_id).active_athlete_ids()
    return Scope(user_id, zone, athletes)


async def series_at(
    session: AsyncSession, scope: Scope, goal: Goal, max_reps: int, day: date
) -> Series:
    """The series of `goal`'s kind as of the local day `day`."""
    kind = GoalKind(goal.kind)
    if kind in TREND_KINDS:
        repository = BodyMeasurementRepository(session, scope.user_id)
        # From the first value on, whatever the window: a day's trend never depends on it.
        days = await repository.daily(TREND_KINDS[kind], scope.zone, end=day)
        return trend_series(ema(days), day)
    if kind is GoalKind.E1RM:
        if goal.exercise_id is None:  # `ck_goals_exercise` refuses such a row
            raise ValueError("an e1rm goal names an exercise")
        window = Window(_first_of_days(day), day)
        return daily_series(
            await daily_best_e1rm(session, scope, window, goal.exercise_id, max_reps), day
        )
    window = weeks_before(day)
    if kind is GoalKind.WEEKLY_VOLUME:
        tonnage = await series_data.daily(session, scope, window, series_data.Metric.TONNAGE)
        return weekly_series(tonnage, day)
    distance = await series_data.daily(
        session, scope, window, series_data.Metric.DISTANCE, SportGroup.RUN
    )
    return weekly_series(distance, day, scale=METRES_PER_KM)
