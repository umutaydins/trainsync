"""Consistency: active days, streaks, check-in completion and the year heatmap (ADR 0038).

A training day has at least one activity or workout (local day). An activity that a workout of
the user links to (`workouts.strava_activity_id`: the Strava twin of a Hevy workout, or an app
workout's activity as the demo seed links them) is the same session: it counts as that workout,
on the workout's day with the workout's minutes, and not on its own (P9.15, ADR 0040 "One session
once"). The training streak counts ISO weeks in a row with a training day — a rest day must not
break the habit — and, like the check-in streak (ADR 0020), the current week still counts while it
has none yet.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import exists, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.activities.models import Activity
from trainsync.modules.checkin import streaks
from trainsync.modules.checkin.models import CheckinStatus
from trainsync.modules.checkin.repository import CheckinRepository
from trainsync.modules.stats.periods import Window
from trainsync.modules.stats.scope import Scope
from trainsync.modules.training.models import Workout

SECONDS_PER_MINUTE = 60
WEEK = timedelta(7)
# The default heatmap: the last 12 months, ending today.
ROLLING_DAYS = 365


@dataclass(slots=True)
class TrainingDay:
    sessions: int = 0
    minutes: float = 0.0


@dataclass(frozen=True, slots=True)
class Consistency:
    active_days: int
    training_streak_weeks: int
    longest_training_streak_weeks: int
    checkin_streak_days: int
    longest_checkin_streak_days: int
    checkin_days: int
    sick_days: int
    window_days: int

    @property
    def checkin_rate(self) -> float | None:
        return self.checkin_days / self.window_days if self.window_days else None


async def training_days(
    session: AsyncSession, scope: Scope, start: date, end: date
) -> dict[date, TrainingDay]:
    """Sessions and minutes per local day: activities (moving time) that no workout links to,
    and workouts (duration)."""
    window = Window(start, end)
    lower, upper = window.bounds(scope.zone)
    day = scope.local_date(Activity.start_date)
    # The link of any workout of the user, app or Hevy (A12 of docs/log/P9.15-brief.md): an
    # anti-join over the user's workouts, with no index of its own (the brief's plan 3.4).
    linked = exists().where(
        Workout.user_id == Activity.user_id,
        Workout.strava_activity_id == Activity.strava_activity_id,
    )
    activities = (
        select(day, func.count(), func.sum(Activity.moving_time_s))
        .where(
            Activity.user_id == scope.user_id,
            Activity.athlete_id.in_(scope.athlete_ids),
            Activity.deleted_at.is_(None),
            Activity.start_date >= lower,
            Activity.start_date < upper,
            ~linked,
        )
        .group_by(day)
    )
    workout_day = scope.local_date(Workout.started_at)
    duration = func.coalesce(extract("epoch", Workout.ended_at - Workout.started_at), 0)
    workouts = (
        select(workout_day, func.count(), func.sum(duration))
        .where(
            Workout.user_id == scope.user_id,
            Workout.started_at >= lower,
            Workout.started_at < upper,
        )
        .group_by(workout_day)
    )
    days: dict[date, TrainingDay] = defaultdict(TrainingDay)
    for stmt in (activities, workouts):
        for local_day, sessions, seconds in (await session.execute(stmt)).all():
            days[local_day].sessions += sessions
            days[local_day].minutes += float(seconds or 0) / SECONDS_PER_MINUTE
    return dict(sorted(days.items()))


def _monday(day: date) -> date:
    return day - timedelta(day.weekday())


def week_streaks(days: set[date], today: date) -> tuple[int, int]:
    """(current, longest) runs of consecutive ISO weeks with a training day."""
    weeks = sorted({_monday(d) for d in days if d <= today})
    longest = run = 0
    previous: date | None = None
    for monday in weeks:
        run = run + 1 if previous is not None and monday - previous == WEEK else 1
        longest, previous = max(longest, run), monday
    week = _monday(today) if _monday(today) in weeks else _monday(today) - WEEK
    current = 0
    while week in weeks:
        current, week = current + 1, week - WEEK
    return current, longest


async def consistency(
    session: AsyncSession, scope: Scope, window: Window, first_day: date, today: date
) -> Consistency:
    history = await training_days(session, scope, min(first_day, window.start), today)
    current, longest = week_streaks(set(history), today)
    statuses = await CheckinRepository(session, scope.user_id).statuses(today)
    return Consistency(
        active_days=sum(1 for d in history if d in window),
        training_streak_weeks=current,
        longest_training_streak_weeks=longest,
        checkin_streak_days=streaks.current_streak(statuses, today),
        longest_checkin_streak_days=streaks.longest_streak(statuses, today),
        checkin_days=sum(1 for d in statuses if d in window),
        sick_days=sum(
            1 for d, s in statuses.items() if d in window and s is CheckinStatus.SICK_OR_INJURED
        ),
        window_days=window.days,
    )


@dataclass(frozen=True, slots=True)
class HeatmapDay:
    day: date
    sessions: int
    minutes: float
    checkin: CheckinStatus | None


def heatmap_window(year: int | None, today: date) -> Window:
    """A calendar year cut at today (never a future day); no year: the 365 days up to today."""
    if year is None:
        return Window(today - timedelta(ROLLING_DAYS - 1), today)
    return Window(date(year, 1, 1), min(date(year, 12, 31), today))


async def heatmap(session: AsyncSession, scope: Scope, window: Window) -> list[HeatmapDay]:
    """One entry per local day of `window`, zero-filled."""
    days = await training_days(session, scope, window.start, window.end)
    checkins = {
        c.date: CheckinStatus(c.status)
        for c in await CheckinRepository(session, scope.user_id).between(window.start, window.end)
    }
    result: list[HeatmapDay] = []
    for offset in range(window.days):
        day = window.start + timedelta(offset)
        training = days.get(day, TrainingDay())
        result.append(HeatmapDay(day, training.sessions, training.minutes, checkins.get(day)))
    return result
