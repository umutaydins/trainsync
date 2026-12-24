"""The progress summary in the chat (P8.11, ADR 0038): `/stats week|month|…` and the month's
digest. The week's digest and `/progress` are in `weekly.py`, made of the same lines.

Facts first (code-built numbers, the user's language), then one verdict line in the coach's voice:
the mean change of training time, tonnage and active days against the previous period. Gains are
praised, drops roasted in savage — unless the period had sick or injured days: then a calm line in
every tone, and no max opener. Body weight is never part of it (ADR 0030 guardrails).
"""

from dataclasses import dataclass
from enum import StrEnum

from trainsync.modules.chat.common import thousands
from trainsync.modules.chat.formatting import day_range
from trainsync.modules.chat.units import duration, km
from trainsync.modules.coach.categories import Category
from trainsync.modules.coach.packs import Key, Messages, NeutralKey
from trainsync.modules.coach.voice import CoachVoice
from trainsync.modules.stats.periods import Period
from trainsync.modules.stats.schemas import Change
from trainsync.modules.stats.totals import StatsSummary

GAIN_FROM_PCT = 10.0
DROP_FROM_PCT = -10.0
UP_ARROW, DOWN_ARROW, LEVEL = "▲", "▼", "="

# /stats arguments → (period, title key)
BOT_PERIODS: dict[str, tuple[Period, Key]] = {
    "week": (Period.WEEK, Key.PERIOD_WEEK),
    "month": (Period.MONTH, Key.PERIOD_MONTH),
    "3m": (Period.THREE_MONTHS, Key.PERIOD_3M),
    "6m": (Period.SIX_MONTHS, Key.PERIOD_6M),
    "year": (Period.YEAR, Key.PERIOD_YEAR),
    "all": (Period.ALL, Key.PERIOD_ALL),
}
DEFAULT_BOT_PERIOD = "week"


class Trend(StrEnum):
    UP = "up"
    DOWN = "down"
    FLAT = "flat"
    RECOVERY = "recovery"


@dataclass(frozen=True, slots=True)
class Verdict:
    trend: Trend
    percent: int


def trend(summary: StatsSummary) -> Verdict | None:
    """None without a previous period or without anything to compare."""
    if summary.previous is None:
        return None
    changes = [
        c.change_pct
        for c in (
            summary.endurance.totals.moving_time_s,
            summary.strength.tonnage_kg,
            summary.consistency.active_days,
        )
        if c.change_pct is not None
    ]
    if not changes:
        return None
    mean = sum(changes) / len(changes)
    percent = round(abs(mean))
    if mean <= DROP_FROM_PCT:
        down = Trend.RECOVERY if summary.consistency.sick_days else Trend.DOWN
        return Verdict(down, percent)
    return Verdict(Trend.UP if mean >= GAIN_FROM_PCT else Trend.FLAT, percent)


def arrow(change: Change) -> str:
    if change.change_pct is None:
        return ""
    if change.change_pct > 0:
        return f"{UP_ARROW}{round(change.change_pct)}%"
    if change.change_pct < 0:
        return f"{DOWN_ARROW}{round(abs(change.change_pct))}%"
    return LEVEL


def trained(summary: StatsSummary) -> bool:
    return bool(summary.endurance.totals.count.value or summary.strength.sessions.value)


# Each line of a period, or None where it has nothing to say.


def endurance_line(summary: StatsSummary, msg: Messages) -> str | None:
    endurance = summary.endurance.totals
    count = int(endurance.count.value or 0)
    if not count:
        return None
    return msg(
        Key.PROGRESS_ENDURANCE,
        count=count,
        noun=msg(Key.ACTIVITY_ONE if count == 1 else Key.ACTIVITY_MANY),
        distance=km(endurance.distance_m.value or 0),
        time=duration(int(endurance.moving_time_s.value or 0)),
        change=arrow(endurance.moving_time_s),
    ).rstrip()


def strength_line(summary: StatsSummary, msg: Messages) -> str | None:
    strength = summary.strength
    sessions = int(strength.sessions.value or 0)
    if not sessions:
        return None
    return msg(
        Key.PROGRESS_STRENGTH,
        sessions=sessions,
        sets=int(strength.sets.value or 0),
        tonnage=thousands(strength.tonnage_kg.value or 0),
        change=arrow(strength.tonnage_kg),
    ).rstrip()


def records_line(summary: StatsSummary, msg: Messages) -> str | None:
    count = int(summary.strength.pr_count.value or 0)
    return msg(Key.PROGRESS_PRS, count=count) if count else None


def consistency_line(summary: StatsSummary, msg: Messages) -> str | None:
    active = int(summary.consistency.active_days.value or 0)
    if not active:
        return None
    weeks = summary.consistency.training_streak_weeks
    return msg(Key.PROGRESS_CONSISTENCY, days=active, weeks=weeks)


def calories_line(summary: StatsSummary, msg: Messages) -> str | None:
    """The period's average beside the target of today: the profile keeps no earlier one."""
    nutrition = summary.nutrition
    if nutrition.avg_kcal.value is None:
        return None
    kcal, target = round(nutrition.avg_kcal.value), nutrition.kcal_target
    if not target:
        return msg.neutral(NeutralKey.KCAL_AVERAGE, kcal=kcal)
    return msg.neutral(NeutralKey.KCAL_AVERAGE_TARGET, kcal=kcal, target=target)


def title_line(summary: StatsSummary, title_key: Key, msg: Messages) -> str:
    span = day_range(summary.window.start, summary.window.end, msg)
    if title_key in (Key.DIGEST_WEEK, Key.DIGEST_MONTH):
        return msg(title_key, range=span)
    return msg(Key.PROGRESS_TITLE, label=msg(title_key), range=span)


def facts(summary: StatsSummary, title_key: Key, msg: Messages) -> list[str]:
    lines = [
        title_line(summary, title_key, msg),
        None if trained(summary) else msg(Key.PROGRESS_NONE),
        endurance_line(summary, msg),
        strength_line(summary, msg),
        records_line(summary, msg),
        consistency_line(summary, msg),
        calories_line(summary, msg),
    ]
    return [line for line in lines if line is not None]


VERDICT_KEYS = {
    Trend.UP: Key.PROGRESS_UP,
    Trend.DOWN: Key.PROGRESS_DOWN,
    Trend.FLAT: Key.PROGRESS_FLAT,
}
VERDICT_LINES = {Trend.UP: Category.PROGRESS_UP, Trend.DOWN: Category.PROGRESS_DOWN}


async def verdict_line(verdict: Verdict, msg: Messages, voice: CoachVoice | None) -> str:
    if verdict.trend is Trend.RECOVERY:
        return msg(Key.PROGRESS_RECOVERY)
    key = VERDICT_KEYS[verdict.trend]
    category = VERDICT_LINES.get(verdict.trend)
    if voice is not None and category is not None:
        return await voice.line(category, key, percent=verdict.percent)
    return msg(key, percent=verdict.percent)


async def progress_message(
    summary: StatsSummary, title_key: Key, msg: Messages, voice: CoachVoice | None
) -> str:
    """The whole message: title, facts, the verdict line; savage max puts its opener in front."""
    lines = facts(summary, title_key, msg)
    verdict = trend(summary)
    if verdict is not None:
        line = await verdict_line(verdict, msg, voice)
        if line:  # the neutral packs have no verdicts
            lines.extend(["", line])
    text = "\n".join(lines)
    if voice is None or (verdict is not None and verdict.trend is Trend.RECOVERY):
        return text
    return await voice.decorate(text)
