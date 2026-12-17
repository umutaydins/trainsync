"""Every user-facing message key and the fields its templates may use.

A pack must define every key (tests/unit/modules/coach/packs/test_bot_messages.py). Templates are
`str.format` strings; a variant may leave a field out but never use one that is not listed here. An
empty template means "no line" (the neutral packs use that for the coach's week verdicts).
"""

from collections.abc import Mapping
from enum import StrEnum


class Key(StrEnum):
    HELP = "help"
    NO_ASSISTANT = "no_assistant"
    UNKNOWN_COMMAND = "unknown_command"
    USAGE_STATS = "usage_stats"
    API_DOWN = "api_down"

    WEEK_THIS = "week.this"
    WEEK_LAST = "week.last"
    WEEK_NONE_YET = "week.none_yet"
    WEEK_NONE = "week.none"
    WEEK_DELTA = "week.delta"
    VERDICT_PUSH = "week.verdict.push"
    VERDICT_STEADY = "week.verdict.steady"
    VERDICT_UP = "week.verdict.up"
    VERDICT_ZERO_STREAK = "week.verdict.zero_streak"

    LAST_NONE = "last.none"
    LAST_HEARTRATE = "last.heartrate"
    ACTIVITY_WHEN = "activity.when"

    STATS_TITLE = "stats.title"
    STATS_NONE = "stats.none"
    STATS_BEST_WEEK = "stats.best_week"
    STATS_LONGEST = "stats.longest"
    # Progress (P8.11, ADR 0038): /stats week|month|... and the weekly / monthly digests.
    PROGRESS_TITLE = "progress.title"
    PERIOD_WEEK = "period.week"
    PERIOD_MONTH = "period.month"
    PERIOD_3M = "period.3m"
    PERIOD_6M = "period.6m"
    PERIOD_YEAR = "period.year"
    PERIOD_ALL = "period.all"
    DIGEST_WEEK = "digest.week"
    DIGEST_MONTH = "digest.month"
    PROGRESS_ENDURANCE = "progress.endurance"
    PROGRESS_STRENGTH = "progress.strength"
    PROGRESS_PRS = "progress.prs"
    PROGRESS_CONSISTENCY = "progress.consistency"
    PROGRESS_NONE = "progress.none"
    PROGRESS_UP = "progress.up"
    PROGRESS_DOWN = "progress.down"
    PROGRESS_FLAT = "progress.flat"
    PROGRESS_RECOVERY = "progress.recovery"
    # The week's own lines (P9.9, ADR 0048), in Monday's digest and in /progress. The plan is the
    # program's of today, whatever it was in that week.
    PROGRESS_NO_TRAINING = "progress.no_training"
    PROGRESS_RUNNING = "progress.running"
    PROGRESS_PLAN = "progress.plan"
    PROGRESS_PLAN_SO_FAR = "progress.plan_so_far"

    TOTALS = "totals"
    ACTIVITY_ONE = "unit.activity_one"
    ACTIVITY_MANY = "unit.activity_many"

    FRESH_NEVER = "freshness.never"
    FRESH_STALE = "freshness.stale"

    STATUS_NEVER = "status.never"
    STATUS_SYNCED = "status.synced"
    STATUS_WEBHOOKS = "status.webhooks"
    STATUS_CIRCUIT = "status.circuit"
    STATUS_RATE_LIMIT = "status.rate_limit"
    AGO_NOW = "ago.now"
    AGO_MINUTES = "ago.minutes"
    AGO_HOURS = "ago.hours"
    AGO_DAYS = "ago.days"

    NEW_ACTIVITY = "new_activity"

    ASSISTANT_RATE_LIMITED = "assistant.rate_limited"
    ASSISTANT_TIMED_OUT = "assistant.timed_out"
    ASSISTANT_UNAVAILABLE = "assistant.unavailable"
    ASSISTANT_TOO_MANY_CALLS = "assistant.too_many_calls"
    ASSISTANT_REFUSED = "assistant.refused"

    # Training commands (P6.8). Units and numbers are computed in code and passed as fields.
    TODAY_NO_PROGRAM = "today.no_program"
    TODAY_TITLE = "today.title"
    TODAY_EXERCISE = "today.exercise"
    TODAY_IN_PROGRESS = "today.in_progress"
    TODAY_FOOTER = "today.footer"
    USAGE_PLATES = "usage.plates"
    PLATES = "plates"
    PLATES_NONE = "plates.none"
    PLATES_INEXACT = "plates.inexact"
    USAGE_LOG = "usage.log"
    LOG_UNKNOWN_EXERCISE = "log.unknown_exercise"
    LOG_CHOOSE_EXERCISE = "log.choose_exercise"
    LOG_SAVED = "log.saved"
    DONE_NO_WORKOUT = "done.no_workout"
    DONE_SUMMARY = "done.summary"
    PRS_TITLE = "prs.title"
    PR_WEIGHT_FOR_REPS = "pr.weight_for_reps"
    PR_E1RM = "pr.e1rm"
    PR_VOLUME = "pr.volume"
    # The header of a new Hevy workout's summary (P9.15), above the `/done` lines.
    HEVY_WORKOUT = "hevy.workout"

    # Daily check-in (P6.9). Rest and sick/injured answers are calm in every tone (ADR 0020).
    CHECKIN_PROMPT = "checkin.prompt"
    CHECKIN_REMINDER = "checkin.reminder"
    CHECKIN_BTN_DONE = "checkin.button.done"
    CHECKIN_BTN_PARTIAL = "checkin.button.partial"
    CHECKIN_BTN_SKIPPED = "checkin.button.skipped"
    CHECKIN_BTN_REST = "checkin.button.rest"
    CHECKIN_BTN_SICK = "checkin.button.sick"
    CHECKIN_BTN_AS_PLANNED = "checkin.button.as_planned"
    CHECKIN_BTN_STEP = "checkin.button.step"
    CHECKIN_BTN_SKIP_EXERCISE = "checkin.button.skip_exercise"
    CHECKIN_BTN_FINISH = "checkin.button.finish"
    CHECKIN_BTN_EDIT = "checkin.button.edit"
    CHECKIN_EXERCISE = "checkin.exercise"
    CHECKIN_SETS_SAVED = "checkin.sets_saved"
    CHECKIN_EXERCISE_SKIPPED = "checkin.exercise_skipped"
    CHECKIN_ALREADY_LOGGED = "checkin.already_logged"
    CHECKIN_ASK_FREEFORM = "checkin.ask_freeform"
    CHECKIN_INVALID_SETS = "checkin.invalid_sets"
    CHECKIN_ASK_REASON = "checkin.ask_reason"
    CHECKIN_REASON_SAVED = "checkin.reason_saved"
    CHECKIN_SKIPPED_NO_REASON = "checkin.skipped_no_reason"
    CHECKIN_REST_SAVED = "checkin.rest_saved"
    CHECKIN_SICK_SAVED = "checkin.sick_saved"
    CHECKIN_SUMMARY = "checkin.summary"
    CHECKIN_SUMMARY_WORKOUT = "checkin.summary.workout"
    CHECKIN_SUMMARY_STREAK = "checkin.summary.streak"
    CHECKIN_STALE = "checkin.stale"

    # Coach (P6.11, ADR 0030): timed messages and their facts, in normal intensity.
    COACH_REMINDER_BEFORE = "coach.reminder_before"
    COACH_REMINDER_NOW = "coach.reminder_now"
    COACH_NUDGE = "coach.nudge"
    COACH_MISSED = "coach.missed"
    COACH_WORKOUT_START = "coach.workout_start"
    COACH_REST_OVER = "coach.rest_over"
    COACH_UNDER_TARGET = "coach.under_target"
    COACH_DONE_GOOD = "coach.done_good"
    COACH_DONE_BAD = "coach.done_bad"
    COACH_SOFT_ON = "coach.soft_on"
    COACH_SOFT_OFF = "coach.soft_off"
    # /lang (P6.12, ADR 0031)
    LANG_CHOOSE = "lang.choose"
    LANG_SET = "lang.set"
    LANG_USAGE = "lang.usage"
    # /swear and the /help pointer (P6.13, ADR 0032)
    SWEAR_CHOOSE = "swear.choose"
    SWEAR_SET_MAX = "swear.set_max"
    SWEAR_SET_ROAST = "swear.set_roast"
    SWEAR_USAGE = "swear.usage"
    HELP_POINTER = "help_pointer"
    COACH_FACT_SESSION = "coach.fact.session"
    COACH_FACT_UNDER = "coach.fact.under"
    COACH_FACT_MISSING = "coach.fact.missing"
    COACH_ACTION_PLANNED = "coach.action.planned"
    COACH_ACTION_FALLBACK = "coach.action.fallback"
    COACH_FREE_WORKOUT = "coach.free_workout"
    # A proposal of the weekly review (P9.9, ADR 0048): its reasons and changes are in the neutral
    # layer. `PROPOSAL_APPLIED` is the title over minor changes the review applied by itself.
    PROPOSAL_TITLE = "proposal.title"
    PROPOSAL_APPLIED = "proposal.applied"
    PROPOSAL_FOOTER = "proposal.footer"
    # The answer to a press that went through on a program's proposal.
    PROPOSAL_APPROVED = "proposal.approved"
    PROPOSAL_REJECTED = "proposal.rejected"


def _fields(*names: str) -> frozenset[str]:
    return frozenset(names)


FIELDS: Mapping[Key, frozenset[str]] = {
    Key.HELP: _fields(),
    Key.NO_ASSISTANT: _fields("help"),
    Key.UNKNOWN_COMMAND: _fields("command", "help"),
    Key.USAGE_STATS: _fields(),
    Key.API_DOWN: _fields(),
    Key.WEEK_THIS: _fields("range"),
    Key.WEEK_LAST: _fields("range"),
    Key.WEEK_NONE_YET: _fields(),
    Key.WEEK_NONE: _fields(),
    Key.WEEK_DELTA: _fields("delta"),
    Key.VERDICT_PUSH: _fields("percent"),
    Key.VERDICT_STEADY: _fields("percent"),
    Key.VERDICT_UP: _fields(),
    Key.VERDICT_ZERO_STREAK: _fields(),
    Key.LAST_NONE: _fields(),
    Key.LAST_HEARTRATE: _fields("bpm"),
    Key.ACTIVITY_WHEN: _fields("sport", "when"),
    Key.STATS_TITLE: _fields("label", "sport", "range"),
    Key.STATS_NONE: _fields(),
    Key.STATS_BEST_WEEK: _fields("day", "distance", "time"),
    Key.STATS_LONGEST: _fields("name", "distance", "day"),
    Key.PROGRESS_TITLE: _fields("label", "range"),
    **dict.fromkeys(
        (Key.PERIOD_WEEK, Key.PERIOD_MONTH, Key.PERIOD_3M, Key.PERIOD_6M, Key.PERIOD_YEAR),
        _fields(),
    ),
    Key.PERIOD_ALL: _fields(),
    Key.DIGEST_WEEK: _fields("range"),
    Key.DIGEST_MONTH: _fields("range"),
    Key.PROGRESS_ENDURANCE: _fields("count", "noun", "distance", "time", "change"),
    Key.PROGRESS_STRENGTH: _fields("sessions", "sets", "tonnage", "change"),
    Key.PROGRESS_PRS: _fields("count"),
    Key.PROGRESS_CONSISTENCY: _fields("days", "weeks"),
    Key.PROGRESS_NONE: _fields(),
    Key.PROGRESS_UP: _fields("percent"),
    Key.PROGRESS_DOWN: _fields("percent"),
    Key.PROGRESS_FLAT: _fields(),
    Key.PROGRESS_RECOVERY: _fields(),
    Key.PROGRESS_NO_TRAINING: _fields(),
    Key.PROGRESS_RUNNING: _fields("distance"),
    Key.PROGRESS_PLAN: _fields("done", "planned"),
    Key.PROGRESS_PLAN_SO_FAR: _fields("done", "planned"),
    Key.TOTALS: _fields("count", "noun", "distance", "time", "elevation"),
    Key.ACTIVITY_ONE: _fields(),
    Key.ACTIVITY_MANY: _fields(),
    Key.FRESH_NEVER: _fields(),
    Key.FRESH_STALE: _fields("when"),
    Key.STATUS_NEVER: _fields(),
    Key.STATUS_SYNCED: _fields("ago"),
    Key.STATUS_WEBHOOKS: _fields("pending", "failed", "dead"),
    Key.STATUS_CIRCUIT: _fields("state"),
    Key.STATUS_RATE_LIMIT: _fields("percent"),
    Key.AGO_NOW: _fields(),
    Key.AGO_MINUTES: _fields("n"),
    Key.AGO_HOURS: _fields("n"),
    Key.AGO_DAYS: _fields("n"),
    Key.NEW_ACTIVITY: _fields(),
    Key.ASSISTANT_RATE_LIMITED: _fields(),
    Key.ASSISTANT_TIMED_OUT: _fields(),
    Key.ASSISTANT_UNAVAILABLE: _fields(),
    Key.ASSISTANT_TOO_MANY_CALLS: _fields(),
    Key.ASSISTANT_REFUSED: _fields(),
    Key.TODAY_NO_PROGRAM: _fields(),
    Key.TODAY_TITLE: _fields("program", "day_name"),
    Key.TODAY_EXERCISE: _fields("name", "plan", "suggested"),
    Key.TODAY_IN_PROGRESS: _fields("count"),
    Key.TODAY_FOOTER: _fields(),
    Key.USAGE_PLATES: _fields(),
    Key.PLATES: _fields("target", "per_side", "bar"),
    Key.PLATES_NONE: _fields(),
    Key.PLATES_INEXACT: _fields("achieved", "difference"),
    Key.USAGE_LOG: _fields(),
    Key.LOG_UNKNOWN_EXERCISE: _fields("query"),
    Key.LOG_CHOOSE_EXERCISE: _fields("choices"),
    Key.LOG_SAVED: _fields("exercise", "sets", "volume"),
    Key.DONE_NO_WORKOUT: _fields(),
    Key.DONE_SUMMARY: _fields("count", "exercises", "volume", "duration"),
    Key.PRS_TITLE: _fields(),
    Key.PR_WEIGHT_FOR_REPS: _fields("exercise", "load", "reps"),
    Key.PR_E1RM: _fields("exercise", "value"),
    Key.PR_VOLUME: _fields("exercise", "value"),
    Key.HEVY_WORKOUT: _fields(),
    Key.CHECKIN_PROMPT: _fields(),
    Key.CHECKIN_REMINDER: _fields(),
    Key.CHECKIN_BTN_DONE: _fields(),
    Key.CHECKIN_BTN_PARTIAL: _fields(),
    Key.CHECKIN_BTN_SKIPPED: _fields(),
    Key.CHECKIN_BTN_REST: _fields(),
    Key.CHECKIN_BTN_SICK: _fields(),
    Key.CHECKIN_BTN_AS_PLANNED: _fields(),
    Key.CHECKIN_BTN_STEP: _fields("step"),
    Key.CHECKIN_BTN_SKIP_EXERCISE: _fields(),
    Key.CHECKIN_BTN_FINISH: _fields(),
    Key.CHECKIN_BTN_EDIT: _fields(),
    Key.CHECKIN_EXERCISE: _fields("index", "total", "name", "plan", "suggested"),
    Key.CHECKIN_SETS_SAVED: _fields("name", "sets"),
    Key.CHECKIN_EXERCISE_SKIPPED: _fields("name"),
    Key.CHECKIN_ALREADY_LOGGED: _fields("name", "sets"),
    Key.CHECKIN_ASK_FREEFORM: _fields(),
    Key.CHECKIN_INVALID_SETS: _fields(),
    Key.CHECKIN_ASK_REASON: _fields(),
    Key.CHECKIN_REASON_SAVED: _fields(),
    Key.CHECKIN_SKIPPED_NO_REASON: _fields(),
    Key.CHECKIN_REST_SAVED: _fields(),
    Key.CHECKIN_SICK_SAVED: _fields(),
    Key.CHECKIN_SUMMARY: _fields("day", "status"),
    Key.CHECKIN_SUMMARY_WORKOUT: _fields("count", "volume"),
    Key.CHECKIN_SUMMARY_STREAK: _fields("days"),
    Key.CHECKIN_STALE: _fields(),
    Key.COACH_REMINDER_BEFORE: _fields("day", "time"),
    Key.COACH_REMINDER_NOW: _fields("day", "time"),
    Key.COACH_NUDGE: _fields("day", "time"),
    Key.COACH_MISSED: _fields("day"),
    Key.COACH_WORKOUT_START: _fields("day"),
    Key.COACH_REST_OVER: _fields(),
    Key.COACH_UNDER_TARGET: _fields("exercise", "done", "target"),
    Key.COACH_DONE_GOOD: _fields(),
    Key.COACH_DONE_BAD: _fields("missing"),
    Key.COACH_SOFT_ON: _fields(),
    Key.COACH_SOFT_OFF: _fields(),
    Key.LANG_CHOOSE: _fields(),
    Key.LANG_SET: _fields(),
    Key.LANG_USAGE: _fields(),
    Key.SWEAR_CHOOSE: _fields(),
    Key.SWEAR_SET_MAX: _fields(),
    Key.SWEAR_SET_ROAST: _fields(),
    Key.SWEAR_USAGE: _fields(),
    Key.HELP_POINTER: _fields(),
    Key.COACH_FACT_SESSION: _fields("day", "time"),
    Key.COACH_FACT_UNDER: _fields("exercise", "done", "target"),
    Key.COACH_FACT_MISSING: _fields("missing"),
    Key.COACH_ACTION_PLANNED: _fields("day", "time"),
    Key.COACH_ACTION_FALLBACK: _fields(),
    Key.COACH_FREE_WORKOUT: _fields(),
    Key.PROPOSAL_TITLE: _fields(),
    Key.PROPOSAL_APPLIED: _fields(),
    Key.PROPOSAL_FOOTER: _fields(),
    Key.PROPOSAL_APPROVED: _fields(),
    Key.PROPOSAL_REJECTED: _fields(),
}

# Answers that stay calm in every tone: no pushing on rest or on being sick or injured
# (tests/unit/modules/coach/packs/test_bot_messages.py checks the hardcore wording of these, too).
RESPECTFUL: frozenset[Key] = frozenset(
    {
        Key.CHECKIN_REST_SAVED,
        Key.CHECKIN_SICK_SAVED,
        Key.CHECKIN_BTN_REST,
        Key.CHECKIN_BTN_SICK,
        Key.PROGRESS_RECOVERY,
    }
)
