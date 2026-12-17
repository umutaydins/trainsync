"""The week in the chat (P9.9, ADR 0048): Monday's digest over the last one, and `/progress` over
this one so far. One function for the worker and the bot: each reads what the API answers, and this
makes the message of it.

Training comes first, with the verdict in the coach's voice. Then, under a heading of its own, the
scale, food and the goals, the same in every tone, so that no savage line stands beside them
(ADR 0030).

What a line says is true of the day it is sent on: the plan, the calorie target, the trend and the
goals are those of today, also under the title of last week.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from trainsync.modules.body.schemas import TrendOut
from trainsync.modules.chat.common import Reply, kg, number, thousands
from trainsync.modules.chat.progress import (
    arrow,
    calories_line,
    consistency_line,
    endurance_line,
    records_line,
    strength_line,
    title_line,
    trained,
    trend,
    verdict_line,
)
from trainsync.modules.chat.units import km
from trainsync.modules.coach.packs import Key, Messages, NeutralKey
from trainsync.modules.coach.voice import CoachVoice
from trainsync.modules.stats.endurance import SportGroup
from trainsync.modules.stats.goal_schemas import GoalProgressOut, GoalStatus
from trainsync.modules.stats.models import GoalKind
from trainsync.modules.stats.periods import Period
from trainsync.modules.stats.totals import StatsSummary

MAX_GOALS = 5
TREND_WINDOW = timedelta(days=7)
# The API rounds the share of the way: 99.96 is 100.0 there, while its status says "not yet".
MOST_ON_THE_WAY = 99
# Nobody sets one of these to lift or run less.
ONLY_UPWARD = frozenset({GoalKind.E1RM, GoalKind.WEEKLY_VOLUME, GoalKind.RUNNING_KM})


@dataclass(frozen=True, slots=True)
class GoalState:
    progress: GoalProgressOut | None  # None: an error kept it from being worked out
    exercise: str | None = None  # the name, for an e1rm goal


@dataclass(frozen=True, slots=True)
class Week:
    summary: StatsSummary  # of `week` or `last_week`
    trend: TrendOut  # as of today
    goals: Sequence[GoalState]  # every active one, by id


async def weekly_message(week: Week, title: Key, msg: Messages, voice: CoachVoice | None) -> Reply:
    """`plain` with a sick day in the week: then no tone puts an opener above it."""
    summary = week.summary
    lines: list[str | None] = [
        title_line(summary, title, msg),
        None if trained(summary) else msg(Key.PROGRESS_NO_TRAINING),
        endurance_line(summary, msg),
        _running(summary, msg),
        strength_line(summary, msg),
        _plan(summary, msg),
        records_line(summary, msg),
        consistency_line(summary, msg),
    ]
    verdict = trend(summary)
    if verdict is not None and (said := await verdict_line(verdict, msg, voice)):
        lines += ["", said]  # the neutral packs have no verdicts
    block = [_scale(week.trend, msg), calories_line(summary, msg), *_goals(week.goals, msg)]
    if any(line is not None for line in block):
        lines += ["", msg.neutral(NeutralKey.WEEK_NEUTRAL), *block]
    text = "\n".join(line for line in lines if line is not None)
    return Reply(text, plain=summary.consistency.sick_days > 0)


def _running(summary: StatsSummary, msg: Messages) -> str | None:
    """None without a run, and where every activity is one: the line above says it then."""
    endurance = summary.endurance
    run = next((group for group in endurance.by_group if group.group is SportGroup.RUN), None)
    if run is None or not run.distance_m.value or run.count.value == endurance.totals.count.value:
        return None
    distance = f"{km(run.distance_m.value)} {arrow(run.distance_m)}".rstrip()
    return msg(Key.PROGRESS_RUNNING, distance=distance)


def _plan(summary: StatsSummary, msg: Messages) -> str | None:
    """The sessions of the period against the program of today. The count of a week that still runs
    goes up to today: a program of four days has no four planned ones on a Tuesday."""
    plan = summary.strength.adherence
    if plan is None or not plan.planned_sessions:
        return None
    so_far = summary.period is Period.WEEK
    key = Key.PROGRESS_PLAN_SO_FAR if so_far else Key.PROGRESS_PLAN
    return msg(key, done=plan.done_sessions, planned=plan.planned_sessions)


def _scale(trend: TrendOut, msg: Messages) -> str | None:
    """None without a weigh-in in the last 7 days: the API carries the last trend forward."""
    latest, change = trend.latest, trend.change_7d_kg
    if latest is None or latest.date <= trend.end - TREND_WINDOW:
        return None
    value = kg(latest.trend_kg)
    if change is None:
        return msg.neutral(NeutralKey.WEEK_TREND_ONLY, value=value)
    sign = "+" if change > 0 else ""
    return msg.neutral(NeutralKey.WEEK_TREND, value=value, change=f"{sign}{kg(change)}")


def _goals(goals: Sequence[GoalState], msg: Messages) -> list[str]:
    lines = [
        line
        for goal in goals
        if goal.progress is not None and (line := _goal(goal.progress, goal.exercise, msg))
    ]
    if len(lines) > MAX_GOALS:
        left = len(goals) - MAX_GOALS  # also one without a value to show: it is a goal all the same
        lines[MAX_GOALS:] = [msg.neutral(NeutralKey.GOAL_MORE, count=left)]
    return lines


def _goal(progress: GoalProgressOut, exercise: str | None, msg: Messages) -> str | None:
    """None where the API has no value, or only one carried forward from more than 28 days ago
    (`points` is empty then): that is not where the user stands."""
    if progress.current is None or not progress.points:
        return None
    fields = {
        "name": _name(progress.kind, exercise, msg),
        "current": _amount(progress.kind, progress.current, msg),
        "target": _amount(progress.kind, progress.target, msg),
    }
    start, share = progress.start, progress.progress_pct
    if progress.kind in ONLY_UPWARD and start is not None and start > progress.target:
        # The API takes a target below the start for a way down, whatever the kind: 5 km a week
        # would have "reached" one of 25 that was set after a week of 30.
        return msg.neutral(NeutralKey.GOAL, **fields)
    reached = progress.status is GoalStatus.ACHIEVED
    if progress.kind in ONLY_UPWARD and start is None:
        # Set before the first value: the API takes it for a way down too, once it is passed.
        reached = progress.current >= progress.target
    if reached:
        return msg.neutral(NeutralKey.GOAL_REACHED, **fields)
    if share is None or share < 0:  # no start to count from, or further away than at the start
        return msg.neutral(NeutralKey.GOAL, **fields)
    percent = min(int(share), MOST_ON_THE_WAY)
    return msg.neutral(NeutralKey.GOAL_PART, **fields, percent=percent)


def _name(kind: GoalKind, exercise: str | None, msg: Messages) -> str:
    match kind:
        case GoalKind.WEIGHT:
            return msg.neutral(NeutralKey.GOAL_SCALE)
        case GoalKind.BODY_FAT_PCT:
            return msg.neutral(NeutralKey.GOAL_FAT_SHARE)
        case GoalKind.E1RM:
            return msg.neutral(NeutralKey.GOAL_E1RM, name=exercise or "?")
        case GoalKind.WEEKLY_VOLUME:
            return msg.neutral(NeutralKey.GOAL_VOLUME)
        case GoalKind.RUNNING_KM:
            return msg.neutral(NeutralKey.GOAL_RUNNING)


def _amount(kind: GoalKind, value: Decimal, msg: Messages) -> str:
    match kind:
        case GoalKind.WEEKLY_VOLUME:
            return thousands(value)
        case GoalKind.RUNNING_KM:
            return f"{number(value)} km"
        case GoalKind.BODY_FAT_PCT:
            return f"%{number(value)}" if msg.lang == "tr" else f"{number(value)}%"
        case _:
            return kg(value)
