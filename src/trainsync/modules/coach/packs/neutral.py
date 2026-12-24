"""Tone-free wording: nutrition, body weight, sleep and energy (P6.8, P6.9), why a calorie or
protein target is proposed (P9.7), and the reasons and changes of a proposal in the chat (P9.9).

These texts are the same in every `BOT_TONE`: the scale is never commented on, and food only by the
savage coach's roast of a choice (ADR 0032), which sits next to these lines, not in them. They are
deliberately kept out of the tone packs (tests/unit/modules/coach/packs/test_bot_messages.py checks
that no pack has them and that every language defines every key). One template per key, no variants.
Units are part of the fields (`78.4 kg`), computed in code.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

from collections.abc import Mapping
from enum import StrEnum

from trainsync.core.settings import BotLang


class NeutralKey(StrEnum):
    HELP_NUTRITION = "help.nutrition"
    CHOICE_INVALID = "choice.invalid"
    BUTTON_SKIP = "button.skip"

    EAT_USAGE = "eat.usage"
    EAT_NOT_FOUND = "eat.not_found"
    EAT_CHOOSE = "eat.choose"
    EAT_SAVED = "eat.saved"
    MEAL_BREAKFAST = "meal.breakfast"
    MEAL_LUNCH = "meal.lunch"
    MEAL_DINNER = "meal.dinner"
    MEAL_SNACK = "meal.snack"

    KCAL_TITLE = "kcal.title"
    KCAL_NONE = "kcal.none"
    KCAL_INTAKE = "kcal.intake"
    KCAL_INTAKE_TARGET = "kcal.intake_target"
    KCAL_MACROS = "kcal.macros"
    KCAL_MACROS_INCOMPLETE = "kcal.macros_incomplete"
    # The food line of a progress summary (P8.11): a period's daily average.
    KCAL_AVERAGE = "kcal.average"
    KCAL_AVERAGE_TARGET = "kcal.average_target"
    # The neutral block of a week (P9.9, ADR 0048): the scale, food and the goals.
    WEEK_NEUTRAL = "week.neutral"
    WEEK_TREND = "week.trend"
    WEEK_TREND_ONLY = "week.trend_only"
    GOAL = "goal"
    GOAL_PART = "goal.part"
    GOAL_REACHED = "goal.reached"
    GOAL_SCALE = "goal.scale"
    GOAL_FAT_SHARE = "goal.fat_share"
    GOAL_E1RM = "goal.e1rm"
    GOAL_VOLUME = "goal.volume"
    GOAL_RUNNING = "goal.running"
    GOAL_MORE = "goal.more"

    SCALE_USAGE = "scale.usage"
    SCALE_SAVED = "scale.saved"

    CHECKIN_ASK_SCALE = "checkin.ask_scale"
    CHECKIN_ASK_SLEEP = "checkin.ask_sleep"
    CHECKIN_ASK_ENERGY = "checkin.ask_energy"
    CHECKIN_INVALID_NUMBER = "checkin.invalid_number"
    CHECKIN_SUMMARY_SCALE = "checkin.summary.scale"
    CHECKIN_SUMMARY_SLEEP = "checkin.summary.sleep"
    CHECKIN_SUMMARY_ENERGY = "checkin.summary.energy"

    # Coach guardrails (P6.11, ADR 0030): the same in every tone and intensity.
    SAFETY_PAIN = "safety.pain"
    # ADR 0032: the calm reply to distress; the one concrete move after a food roast, and the
    # day's target, unchanged.
    SAFETY_DISTRESS = "safety.distress"
    # Linking a chat to an account (P8.4, ADR 0036): tone-free, an unlinked chat has no tone.
    LINK_HINT = "link.hint"
    LINK_DONE = "link.done"
    LINK_INVALID = "link.invalid"
    LINK_USAGE = "link.usage"
    LINK_ALREADY = "link.already"
    UNLINKED = "link.unlinked"
    FOOD_MOVE_SWEET = "food.move.sweet"
    FOOD_MOVE_FAST_FOOD = "food.move.fast_food"
    FOOD_MOVE_FRIED = "food.move.fried"
    FOOD_MOVE_ALCOHOL = "food.move.alcohol"
    FOOD_MOVE_SMOKING = "food.move.smoking"
    FOOD_MOVE_LATE = "food.move.late"
    FOOD_MOVE_LOGGED = "food.move.logged"
    FOOD_TARGET = "food.target"
    FOOD_NO_TARGET = "food.no_target"
    FOOD_SUGAR_DAY = "food.sugar_day"
    # The note of a routine trainsync keeps in the user's Hevy account (P9.17): tone-free.
    HEVY_ROUTINE_NOTE = "hevy.routine_note"
    # Why a target is proposed (P9.7, ADR 0046), sentence by sentence
    # (`proposals/nutrition/explanation.py`). A limit says what it holds and never whom it is for.
    TARGET_BASIS = "target.basis"
    TARGET_BELOW = "target.below"
    TARGET_ABOVE = "target.above"
    TARGET_SAME = "target.same"
    TARGET_LIMIT_BMR = "target.limit.bmr"
    TARGET_LIMIT_LEAST_INTAKE = "target.limit.least_intake"
    TARGET_LIMIT_DEFICIT = "target.limit.deficit"
    TARGET_LIMIT_WEEKLY_LOSS = "target.limit.weekly_loss"
    TARGET_LIMIT_NO_DEFICIT = "target.limit.no_deficit"
    TARGET_LIMIT_SURPLUS = "target.limit.surplus"
    TARGET_LIMIT_STEP = "target.limit.step"
    TARGET_LIMIT_FIRST_STEP = "target.limit.first_step"
    TARGET_LIMIT_STEP_PASSED = "target.limit.step_passed"
    TARGET_LOG_GAPS = "target.log_gaps"
    TARGET_PROTEIN = "target.protein"
    # A proposal of the weekly review in the chat (P9.9, ADR 0048). For a program's the title and
    # the last line are in the tone packs.
    PROPOSAL_BTN_APPROVE = "proposal.button.approve"
    PROPOSAL_BTN_REJECT = "proposal.button.reject"
    PROPOSAL_BTN_WEB = "proposal.button.web"
    PROPOSAL_BTN_EXPLAIN = "proposal.button.explain"
    EXPLAIN_NOTICE = "explain.notice"
    EXPLAIN_ASKED = "explain.asked"
    EXPLAIN_ONCE = "explain.once"
    EXPLAIN_TEXT = "explain.text"
    EXPLAIN_LIMIT = "explain.limit"
    EXPLAIN_TIMEOUT = "explain.timeout"
    EXPLAIN_UNAVAILABLE = "explain.unavailable"
    EXPLAIN_NO_ANSWER = "explain.no_answer"
    EXPLAIN_OFF = "explain.off"
    # Why, one sentence per rule, and what the rule saw at a place.
    WHY_STALLED_REPS = "why.stalled.reps"
    WHY_STALLED_SWAP = "why.stalled.swap"
    WHY_DELOAD_RPE = "why.deload.rpe"
    WHY_DELOAD_MISSED = "why.deload.missed"
    WHY_DELOAD_END = "why.deload_end"
    WHY_OVERPERFORMANCE = "why.overperformance"
    WHY_FEWER_DAYS = "why.adherence.fewer_days"
    WHY_SHORTER_SESSIONS = "why.adherence.shorter"
    WHY_VOLUME_CUT = "why.volume_cut"
    WHY_TEMPLATE_SWITCH = "why.template_switch"
    WHY_FEW_SETS = "why.volume.few"
    WHY_MANY_SETS = "why.volume.many"
    WHY_DRAFT = "why.draft"
    SAW_TOP_LOAD = "saw.top_load"
    SAW_MINIMUM = "saw.minimum"
    SAW_MAXIMUM = "saw.maximum"
    SAW_SETS = "saw.sets"
    # What changes: a line per place of the program.
    CHANGE_PLACE = "change.place"
    CHANGE_DAY = "change.day"
    CHANGE_SETS = "change.sets"
    CHANGE_REPS = "change.reps"
    CHANGE_REST = "change.rest"
    CHANGE_LOAD = "change.load"
    CHANGE_LOAD_NEW = "change.load_new"
    CHANGE_LOAD_NONE = "change.load_none"
    CHANGE_PROGRESSION = "change.progression"
    CHANGE_SWAP = "change.swap"
    CHANGE_ADD = "change.add"
    CHANGE_REMOVE = "change.remove"
    CHANGE_ORDER = "change.order"
    CHANGE_DAY_ADD = "change.day_add"
    CHANGE_DAY_REMOVE = "change.day_remove"
    CHANGE_DAY_NAME = "change.day_name"
    CHANGE_DAY_TIME = "change.day_time"
    CHANGE_NAME = "change.name"
    CHANGE_GOAL = "change.goal"
    CHANGE_WEEKS = "change.weeks"
    CHANGE_MORE = "change.more"
    AIM_STRENGTH = "aim.strength"
    AIM_HYPERTROPHY = "aim.hypertrophy"
    AIM_GENERAL = "aim.general"
    MUSCLE_CHEST = "muscle.chest"
    MUSCLE_BACK = "muscle.back"
    MUSCLE_SHOULDERS = "muscle.shoulders"
    MUSCLE_BICEPS = "muscle.biceps"
    MUSCLE_TRICEPS = "muscle.triceps"
    MUSCLE_FOREARMS = "muscle.forearms"
    MUSCLE_QUADS = "muscle.quads"
    MUSCLE_HAMSTRINGS = "muscle.hamstrings"
    MUSCLE_GLUTES = "muscle.glutes"
    MUSCLE_CALVES = "muscle.calves"
    MUSCLE_CORE = "muscle.core"
    # The message of a proposal of targets, around the sentences of `target.*` above (ADR 0046).
    # The web shows `TARGET_STAYS`, `TARGET_LAG` and `TARGET_HEALTH_*` too, word for word (P9.21).
    TARGETS_TITLE = "targets.title"
    TARGETS_KCAL = "targets.kcal"
    TARGETS_KCAL_NEW = "targets.kcal_new"
    TARGETS_PROTEIN = "targets.protein"
    TARGETS_PROTEIN_NEW = "targets.protein_new"
    TARGET_STAYS = "target.stays"
    TARGET_LAG = "target.lag"
    TARGET_HEALTH_CALORIES = "target.health.calories"
    TARGET_HEALTH_PROTEIN = "target.health.protein"
    TARGETS_FOOTER = "targets.footer"
    # The answer to a press (P9.9): what is true by then. For a program's proposal the two on a
    # decision that went through are in the tone packs.
    TARGETS_APPROVED = "targets.approved"
    TARGETS_REJECTED = "targets.rejected"
    TARGETS_PROTEIN_VALUE = "targets.protein_value"
    PROPOSAL_WAS_APPROVED = "proposal.was_approved"
    PROPOSAL_WAS_REJECTED = "proposal.was_rejected"
    PROPOSAL_EXPIRED = "proposal.expired"
    PROPOSAL_STALE = "proposal.stale"
    PROPOSAL_NO_FIT = "proposal.no_fit"
    PROPOSAL_GONE = "proposal.gone"


def _fields(*names: str) -> frozenset[str]:
    return frozenset(names)


NEUTRAL_FIELDS: Mapping[NeutralKey, frozenset[str]] = {
    NeutralKey.HELP_NUTRITION: _fields("scale_command"),
    NeutralKey.CHOICE_INVALID: _fields("count"),
    NeutralKey.BUTTON_SKIP: _fields(),
    NeutralKey.EAT_USAGE: _fields(),
    NeutralKey.EAT_NOT_FOUND: _fields("query"),
    NeutralKey.EAT_CHOOSE: _fields("choices"),
    NeutralKey.EAT_SAVED: _fields("grams", "food", "meal", "kcal"),
    NeutralKey.MEAL_BREAKFAST: _fields(),
    NeutralKey.MEAL_LUNCH: _fields(),
    NeutralKey.MEAL_DINNER: _fields(),
    NeutralKey.MEAL_SNACK: _fields(),
    NeutralKey.KCAL_TITLE: _fields("day"),
    NeutralKey.KCAL_NONE: _fields(),
    NeutralKey.KCAL_INTAKE: _fields("intake", "entries"),
    NeutralKey.KCAL_INTAKE_TARGET: _fields("intake", "target", "remaining", "entries"),
    NeutralKey.KCAL_MACROS: _fields("protein", "carbs", "fat_g"),
    NeutralKey.KCAL_MACROS_INCOMPLETE: _fields(),
    NeutralKey.KCAL_AVERAGE: _fields("kcal"),
    NeutralKey.KCAL_AVERAGE_TARGET: _fields("kcal", "target"),
    NeutralKey.WEEK_NEUTRAL: _fields(),
    NeutralKey.WEEK_TREND: _fields("value", "change"),
    NeutralKey.WEEK_TREND_ONLY: _fields("value"),
    NeutralKey.GOAL: _fields("name", "current", "target"),
    NeutralKey.GOAL_PART: _fields("name", "current", "target", "percent"),
    NeutralKey.GOAL_REACHED: _fields("name", "current", "target"),
    NeutralKey.GOAL_SCALE: _fields(),
    NeutralKey.GOAL_FAT_SHARE: _fields(),
    NeutralKey.GOAL_E1RM: _fields("name"),
    NeutralKey.GOAL_VOLUME: _fields(),
    NeutralKey.GOAL_RUNNING: _fields(),
    NeutralKey.GOAL_MORE: _fields("count"),
    NeutralKey.SCALE_USAGE: _fields("command"),
    NeutralKey.SCALE_SAVED: _fields("day", "value"),
    NeutralKey.CHECKIN_ASK_SCALE: _fields(),
    NeutralKey.CHECKIN_ASK_SLEEP: _fields(),
    NeutralKey.CHECKIN_ASK_ENERGY: _fields(),
    NeutralKey.CHECKIN_INVALID_NUMBER: _fields("example"),
    NeutralKey.CHECKIN_SUMMARY_SCALE: _fields("value"),
    NeutralKey.CHECKIN_SUMMARY_SLEEP: _fields("hours"),
    NeutralKey.CHECKIN_SUMMARY_ENERGY: _fields("energy"),
    NeutralKey.SAFETY_PAIN: _fields(),
    NeutralKey.SAFETY_DISTRESS: _fields("emergency"),
    NeutralKey.LINK_HINT: _fields("url"),
    NeutralKey.LINK_DONE: _fields("name"),
    NeutralKey.LINK_INVALID: _fields(),
    NeutralKey.LINK_USAGE: _fields(),
    NeutralKey.LINK_ALREADY: _fields(),
    NeutralKey.UNLINKED: _fields(),
    NeutralKey.FOOD_MOVE_SWEET: _fields(),
    NeutralKey.FOOD_MOVE_FAST_FOOD: _fields(),
    NeutralKey.FOOD_MOVE_FRIED: _fields(),
    NeutralKey.FOOD_MOVE_ALCOHOL: _fields(),
    NeutralKey.FOOD_MOVE_SMOKING: _fields(),
    NeutralKey.FOOD_MOVE_LATE: _fields(),
    NeutralKey.FOOD_MOVE_LOGGED: _fields(),
    NeutralKey.FOOD_TARGET: _fields("target", "remaining"),
    NeutralKey.FOOD_NO_TARGET: _fields(),
    NeutralKey.FOOD_SUGAR_DAY: _fields("sugar", "limit"),
    NeutralKey.HEVY_ROUTINE_NOTE: _fields(),
    NeutralKey.TARGET_BASIS: _fields(),
    NeutralKey.TARGET_BELOW: _fields("estimate", "target", "distance"),
    NeutralKey.TARGET_ABOVE: _fields("estimate", "target", "distance"),
    NeutralKey.TARGET_SAME: _fields("estimate", "target"),
    NeutralKey.TARGET_LIMIT_BMR: _fields("value"),
    NeutralKey.TARGET_LIMIT_LEAST_INTAKE: _fields(),
    NeutralKey.TARGET_LIMIT_DEFICIT: _fields("percent"),
    NeutralKey.TARGET_LIMIT_WEEKLY_LOSS: _fields("value"),
    NeutralKey.TARGET_LIMIT_NO_DEFICIT: _fields(),
    NeutralKey.TARGET_LIMIT_SURPLUS: _fields("percent"),
    NeutralKey.TARGET_LIMIT_STEP: _fields("step", "before"),
    NeutralKey.TARGET_LIMIT_FIRST_STEP: _fields("step", "logged"),
    NeutralKey.TARGET_LIMIT_STEP_PASSED: _fields("step"),
    NeutralKey.TARGET_LOG_GAPS: _fields(),
    NeutralKey.TARGET_PROTEIN: _fields("target", "low", "high", "counted"),
    NeutralKey.PROPOSAL_BTN_APPROVE: _fields(),
    NeutralKey.PROPOSAL_BTN_REJECT: _fields(),
    NeutralKey.PROPOSAL_BTN_WEB: _fields(),
    NeutralKey.PROPOSAL_BTN_EXPLAIN: _fields(),
    NeutralKey.EXPLAIN_NOTICE: _fields(),
    NeutralKey.EXPLAIN_ASKED: _fields(),
    NeutralKey.EXPLAIN_ONCE: _fields(),
    NeutralKey.EXPLAIN_TEXT: _fields("text"),
    NeutralKey.EXPLAIN_LIMIT: _fields(),
    NeutralKey.EXPLAIN_TIMEOUT: _fields(),
    NeutralKey.EXPLAIN_UNAVAILABLE: _fields(),
    NeutralKey.EXPLAIN_NO_ANSWER: _fields(),
    NeutralKey.EXPLAIN_OFF: _fields(),
    NeutralKey.WHY_STALLED_REPS: _fields(),
    NeutralKey.WHY_STALLED_SWAP: _fields(),
    NeutralKey.WHY_DELOAD_RPE: _fields(),
    NeutralKey.WHY_DELOAD_MISSED: _fields(),
    NeutralKey.WHY_DELOAD_END: _fields(),
    NeutralKey.WHY_OVERPERFORMANCE: _fields("past"),
    NeutralKey.WHY_FEWER_DAYS: _fields("weeks", "days", "fewer"),
    NeutralKey.WHY_SHORTER_SESSIONS: _fields("weeks"),
    NeutralKey.WHY_VOLUME_CUT: _fields("percent"),
    NeutralKey.WHY_TEMPLATE_SWITCH: _fields("name"),
    NeutralKey.WHY_FEW_SETS: _fields("bound"),
    NeutralKey.WHY_MANY_SETS: _fields("bound"),
    NeutralKey.WHY_DRAFT: _fields(),
    NeutralKey.SAW_TOP_LOAD: _fields("load", "reps"),
    NeutralKey.SAW_MINIMUM: _fields("minimum", "reps"),
    NeutralKey.SAW_MAXIMUM: _fields("maximum", "reps"),
    NeutralKey.SAW_SETS: _fields("muscle", "sets"),
    NeutralKey.CHANGE_PLACE: _fields("day", "name", "parts"),
    NeutralKey.CHANGE_DAY: _fields("day", "what"),
    NeutralKey.CHANGE_SETS: _fields("before", "after"),
    NeutralKey.CHANGE_REPS: _fields("before", "after"),
    NeutralKey.CHANGE_REST: _fields("before", "after"),
    NeutralKey.CHANGE_LOAD: _fields("before", "after"),
    NeutralKey.CHANGE_LOAD_NEW: _fields("after"),
    NeutralKey.CHANGE_LOAD_NONE: _fields(),
    NeutralKey.CHANGE_PROGRESSION: _fields(),
    NeutralKey.CHANGE_SWAP: _fields("before", "after", "plan"),
    NeutralKey.CHANGE_ADD: _fields("name", "plan"),
    NeutralKey.CHANGE_REMOVE: _fields("name"),
    NeutralKey.CHANGE_ORDER: _fields(),
    NeutralKey.CHANGE_DAY_ADD: _fields("name", "count"),
    NeutralKey.CHANGE_DAY_REMOVE: _fields("name"),
    NeutralKey.CHANGE_DAY_NAME: _fields("before", "after"),
    NeutralKey.CHANGE_DAY_TIME: _fields(),
    NeutralKey.CHANGE_NAME: _fields("before", "after"),
    NeutralKey.CHANGE_GOAL: _fields("before", "after"),
    NeutralKey.CHANGE_WEEKS: _fields("before", "after"),
    NeutralKey.CHANGE_MORE: _fields("count"),
    NeutralKey.AIM_STRENGTH: _fields(),
    NeutralKey.AIM_HYPERTROPHY: _fields(),
    NeutralKey.AIM_GENERAL: _fields(),
    NeutralKey.MUSCLE_CHEST: _fields(),
    NeutralKey.MUSCLE_BACK: _fields(),
    NeutralKey.MUSCLE_SHOULDERS: _fields(),
    NeutralKey.MUSCLE_BICEPS: _fields(),
    NeutralKey.MUSCLE_TRICEPS: _fields(),
    NeutralKey.MUSCLE_FOREARMS: _fields(),
    NeutralKey.MUSCLE_QUADS: _fields(),
    NeutralKey.MUSCLE_HAMSTRINGS: _fields(),
    NeutralKey.MUSCLE_GLUTES: _fields(),
    NeutralKey.MUSCLE_CALVES: _fields(),
    NeutralKey.MUSCLE_CORE: _fields(),
    NeutralKey.TARGETS_TITLE: _fields(),
    NeutralKey.TARGETS_KCAL: _fields("before", "after"),
    NeutralKey.TARGETS_KCAL_NEW: _fields("after"),
    NeutralKey.TARGETS_PROTEIN: _fields("before", "after"),
    NeutralKey.TARGETS_PROTEIN_NEW: _fields("after"),
    NeutralKey.TARGET_STAYS: _fields(),
    NeutralKey.TARGET_LAG: _fields(),
    NeutralKey.TARGET_HEALTH_CALORIES: _fields(),
    NeutralKey.TARGET_HEALTH_PROTEIN: _fields(),
    NeutralKey.TARGETS_FOOTER: _fields(),
    NeutralKey.TARGETS_APPROVED: _fields("targets"),
    NeutralKey.TARGETS_REJECTED: _fields(),
    NeutralKey.TARGETS_PROTEIN_VALUE: _fields("value"),
    NeutralKey.PROPOSAL_WAS_APPROVED: _fields(),
    NeutralKey.PROPOSAL_WAS_REJECTED: _fields(),
    NeutralKey.PROPOSAL_EXPIRED: _fields(),
    NeutralKey.PROPOSAL_STALE: _fields(),
    NeutralKey.PROPOSAL_NO_FIT: _fields(),
    NeutralKey.PROPOSAL_GONE: _fields(),
}

_EN: Mapping[NeutralKey, str] = {
    NeutralKey.HELP_NUTRITION: (
        "/eat <food> <grams>: log food, e.g. /eat oats 60\n"
        "/kcal: today's intake and macros\n"
        "{scale_command} 78.4: today's scale reading"
    ),
    NeutralKey.CHOICE_INVALID: "Reply with a number from 1 to {count}.",
    NeutralKey.BUTTON_SKIP: "Skip",
    NeutralKey.EAT_USAGE: "Usage: /eat <food> <grams>, e.g. /eat oats 60",
    NeutralKey.EAT_NOT_FOUND: 'No food matches "{query}". Add it on the web, then try again.',
    NeutralKey.EAT_CHOOSE: "Which one? Reply with a number:\n{choices}",
    NeutralKey.EAT_SAVED: "Logged {grams} {food} ({meal}): {kcal}.",
    NeutralKey.MEAL_BREAKFAST: "breakfast",
    NeutralKey.MEAL_LUNCH: "lunch",
    NeutralKey.MEAL_DINNER: "dinner",
    NeutralKey.MEAL_SNACK: "snack",
    NeutralKey.KCAL_TITLE: "Food today ({day})",
    NeutralKey.KCAL_NONE: "Nothing logged yet.",
    NeutralKey.KCAL_INTAKE: "{intake} · {entries} entries",
    NeutralKey.KCAL_INTAKE_TARGET: "{intake} of {target} · {remaining} left · {entries} entries",
    NeutralKey.KCAL_MACROS: "Protein {protein} · carbs {carbs} · F {fat_g}",
    NeutralKey.KCAL_MACROS_INCOMPLETE: "Some foods have unknown macros; they are left out.",
    NeutralKey.KCAL_AVERAGE: "🍽️ {kcal} kcal a day",
    NeutralKey.KCAL_AVERAGE_TARGET: "🍽️ {kcal} kcal a day (target now {target})",
    NeutralKey.WEEK_NEUTRAL: "Scale, food and goals",
    NeutralKey.WEEK_TREND: "⚖️ Scale trend {value}, {change} in 7 days",
    NeutralKey.WEEK_TREND_ONLY: "⚖️ Scale trend {value}",
    NeutralKey.GOAL: "🎯 {name}: {current} → {target}",
    NeutralKey.GOAL_PART: "🎯 {name}: {current} → {target}, {percent}% of the way",
    NeutralKey.GOAL_REACHED: "🎯 {name}: {current}, goal of {target} reached",
    NeutralKey.GOAL_SCALE: "Scale trend",
    NeutralKey.GOAL_FAT_SHARE: "BF trend",
    NeutralKey.GOAL_E1RM: "{name}, estimated 1RM",
    NeutralKey.GOAL_VOLUME: "Volume, last full week",
    NeutralKey.GOAL_RUNNING: "Running, last full week",
    NeutralKey.GOAL_MORE: "… and more goals: {count}",
    NeutralKey.SCALE_USAGE: "Usage: {command} 78.4",
    NeutralKey.SCALE_SAVED: "Saved for {day}: {value}.",
    NeutralKey.CHECKIN_ASK_SCALE: "Scale reading today? Reply like 78.4, or tap Skip.",
    NeutralKey.CHECKIN_ASK_SLEEP: "Hours of sleep last night? Reply like 7.5, or tap Skip.",
    NeutralKey.CHECKIN_ASK_ENERGY: "Energy today, from 1 (low) to 5 (high)?",
    NeutralKey.CHECKIN_INVALID_NUMBER: "Please reply with a number like {example}, or tap Skip.",
    NeutralKey.CHECKIN_SUMMARY_SCALE: "Scale: {value}",
    NeutralKey.CHECKIN_SUMMARY_SLEEP: "Sleep: {hours} h",
    NeutralKey.CHECKIN_SUMMARY_ENERGY: "Energy: {energy}/5",
    NeutralKey.SAFETY_PAIN: (
        "That sounds like pain or illness. No training through it: rest, and see a doctor if it "
        "is sharp, in your chest, makes you dizzy or does not go away."
    ),
    NeutralKey.SAFETY_DISTRESS: (
        "No roast here. That sounds heavy, and one day does not undo your work. Have a normal "
        "meal when you can, and log it only if that helps. If this keeps coming back or you do "
        "not feel safe, talk to someone you trust or a professional today (emergency: {emergency})."
    ),
    NeutralKey.LINK_HINT: (
        "This chat is not linked to a trainsync account. Sign in at {url}, open Settings, "
        "Telegram, and send me the /link command shown there."
    ),
    NeutralKey.LINK_DONE: "Linked, {name}. Send /help to see what I can do.",
    NeutralKey.LINK_INVALID: "That code is invalid or expired. Get a new one in the dashboard.",
    NeutralKey.LINK_USAGE: "Send /link and the code from the dashboard, e.g. /link K7Q2M9XD.",
    NeutralKey.LINK_ALREADY: "This chat is already linked. Send /unlink first to link another.",
    NeutralKey.UNLINKED: "Unlinked. This chat gets no more of your data or reminders.",
    NeutralKey.FOOD_MOVE_SWEET: (
        "One move: half the portion, or swap it for fruit with yogurt. Log it with /eat now."
    ),
    NeutralKey.FOOD_MOVE_FAST_FOOD: (
        "One move: one burger or two slices, no fries, water instead of soda. Log it now."
    ),
    NeutralKey.FOOD_MOVE_FRIED: (
        "One move: grilled or baked instead of fried, with a salad next to it. Log it now."
    ),
    NeutralKey.FOOD_MOVE_ALCOHOL: (
        "One move: a proper meal first, two drinks at most, a glass of water between them."
    ),
    NeutralKey.FOOD_MOVE_SMOKING: (
        "One move: not this one. Wait ten minutes, drink a glass of water, walk around the block."
    ),
    NeutralKey.FOOD_MOVE_LATE: (
        "One move: phone away and lights out by 23:30 tonight. Tomorrow's session needs the sleep."
    ),
    NeutralKey.FOOD_MOVE_LOGGED: (
        "Logged, good. One move for next time: half that portion, or swap it for fruit with yogurt."
    ),
    NeutralKey.FOOD_TARGET: "Today's target stays {target}: {remaining} left.",
    NeutralKey.FOOD_NO_TARGET: "Log it with /eat so the day adds up.",
    NeutralKey.FOOD_SUGAR_DAY: "Sugar today: {sugar}, over the {limit} limit.",
    NeutralKey.HEVY_ROUTINE_NOTE: (
        "Managed by trainsync: it sends this routine from your program, with the suggested "
        "loads. Edits made here are overwritten when the program or a suggestion changes."
    ),
    NeutralKey.TARGET_BASIS: (
        "The calories are worked out from your food log, your scale readings and the goal you set "
        "for the scale."
    ),
    NeutralKey.TARGET_BELOW: (
        "You burn an estimated {estimate} a day. The proposed target is {target} a day, "
        "{distance} below that estimate."
    ),
    NeutralKey.TARGET_ABOVE: (
        "You burn an estimated {estimate} a day. The proposed target is {target} a day, "
        "{distance} above that estimate."
    ),
    NeutralKey.TARGET_SAME: (
        "You burn an estimated {estimate} a day. The proposed target is {target} a day, "
        "the same as that estimate."
    ),
    NeutralKey.TARGET_LIMIT_BMR: ("It is not below {value}, about what you burn at rest."),
    NeutralKey.TARGET_LIMIT_LEAST_INTAKE: ("It is not below the least the app proposes for a day."),
    NeutralKey.TARGET_LIMIT_DEFICIT: "It is at most {percent}% below that estimate.",
    NeutralKey.TARGET_LIMIT_WEEKLY_LOSS: "The app plans no loss of more than {value} a week.",
    NeutralKey.TARGET_LIMIT_NO_DEFICIT: "It is not below that estimate.",
    NeutralKey.TARGET_LIMIT_SURPLUS: "It is at most {percent}% above that estimate.",
    NeutralKey.TARGET_LIMIT_STEP: (
        "A target moves by at most {step} at a time, and it was {before}."
    ),
    NeutralKey.TARGET_LIMIT_FIRST_STEP: (
        "A first target lies at most {step} from what you logged, {logged} a day on average."
    ),
    NeutralKey.TARGET_LIMIT_STEP_PASSED: (
        "A target moves by at most {step} at a time, but another of these limits asked "
        "for a larger change."
    ),
    NeutralKey.TARGET_LOG_GAPS: (
        "When food is missing from the log, the estimate is too low, and so is the target."
    ),
    NeutralKey.TARGET_PROTEIN: (
        "The proposed protein target is {target} a day. That is the low end of the range the app "
        "uses for {counted}, {low} to {high}, rounded up."
    ),
    NeutralKey.PROPOSAL_BTN_APPROVE: "✅ Approve",
    NeutralKey.PROPOSAL_BTN_REJECT: "❌ Reject",
    NeutralKey.PROPOSAL_BTN_WEB: "✏️ Review on web",
    NeutralKey.PROPOSAL_BTN_EXPLAIN: "💬 Explain (AI)",
    NeutralKey.EXPLAIN_NOTICE: (
        "Explain sends the reasons and the numbers of this proposal to Anthropic, an AI provider, "
        "with the exercises it names and the loads you lifted, where there are any. Your scale "
        "readings and your goal for the scale are not sent."
    ),
    NeutralKey.EXPLAIN_ASKED: "Asking for an explanation. It can take half a minute.",
    NeutralKey.EXPLAIN_ONCE: "Asked already: the text is on its way, or it was sent.",
    NeutralKey.EXPLAIN_TEXT: (
        "Written by an AI model from the numbers of the proposal above. What counts are the app's "
        "own reasons there.\n\n{text}"
    ),
    NeutralKey.EXPLAIN_LIMIT: (
        "No explanation: today's AI drafts and explanations are used up. The count starts again "
        "tomorrow."
    ),
    NeutralKey.EXPLAIN_TIMEOUT: (
        "No explanation: the AI model did not answer in time. Explain asks again."
    ),
    NeutralKey.EXPLAIN_UNAVAILABLE: (
        "No explanation: the AI provider gave no answer. Try again later."
    ),
    NeutralKey.EXPLAIN_NO_ANSWER: (
        "No explanation: the AI model gave no text that can be shown. Explain asks again."
    ),
    NeutralKey.EXPLAIN_OFF: "Explanations are off on this server.",
    NeutralKey.WHY_STALLED_REPS: (
        "Three full sessions with the same top load, in which neither the best set nor the total "
        "reps of the planned sets grew. A higher rep range gives a new way forward:"
    ),
    NeutralKey.WHY_STALLED_SWAP: (
        "Three full sessions with the same top load, in which neither the best set nor the total "
        "reps of the planned sets grew. Another exercise for the same muscle takes over:"
    ),
    NeutralKey.WHY_DELOAD_RPE: (
        "The estimated 1RM fell over two sessions, and the sets you rated in them were very hard "
        "on average. Lighter for a while, so that recovery catches up:"
    ),
    NeutralKey.WHY_DELOAD_MISSED: (
        "Each of the last two sessions had a set under the planned reps. Lighter for a while, so "
        "that they are in reach again:"
    ),
    NeutralKey.WHY_DELOAD_END: "Trained since it was made lighter. The set it lost comes back:",
    NeutralKey.WHY_OVERPERFORMANCE: (
        "In the last two sessions every set went at least {past} reps past the plan. A bigger step "
        "up than usual:"
    ),
    NeutralKey.WHY_FEWER_DAYS: (
        "Planned days trained in the last two weeks: {weeks}. The program is made again with "
        "{fewer} days a week instead of {days}, so that it fits your week:"
    ),
    NeutralKey.WHY_SHORTER_SESSIONS: (
        "Planned days trained in the last two weeks: {weeks}. The days stay, with less to do in "
        "them, so that they fit your week:"
    ),
    NeutralKey.WHY_VOLUME_CUT: (
        "The estimated 1RM of your main lifts fell by {percent}% (median) within four weeks, while "
        "your goal for the scale is below your trend. These exercises get one set less, so that "
        "recovery catches up:"
    ),
    NeutralKey.WHY_TEMPLATE_SWITCH: (
        "You set a strength goal for {name}, and the program is built for muscle growth. It "
        "becomes a strength program, with the sets, reps and rest for it:"
    ),
    NeutralKey.WHY_FEW_SETS: (
        "Under the {bound} planned sets a week that the app plans for a muscle at least. One set "
        "more:"
    ),
    NeutralKey.WHY_MANY_SETS: (
        "Above the {bound} planned sets a week that the app plans for a muscle at most. One set "
        "less:"
    ),
    NeutralKey.WHY_DRAFT: (
        "From the changes you asked for. An AI model drafted them, and the rules of the app let "
        "them stand:"
    ),
    NeutralKey.SAW_TOP_LOAD: "up to {load}: {reps}",
    NeutralKey.SAW_MINIMUM: "at least {minimum} planned: {reps}",
    NeutralKey.SAW_MAXIMUM: "up to {maximum} planned: {reps}",
    NeutralKey.SAW_SETS: "{muscle}: {sets} sets a week",
    NeutralKey.CHANGE_PLACE: "{name}, day {day}: {parts}",
    NeutralKey.CHANGE_DAY: "Day {day}: {what}",
    NeutralKey.CHANGE_SETS: "sets {before} → {after}",
    NeutralKey.CHANGE_REPS: "reps {before} → {after}",
    NeutralKey.CHANGE_REST: "rest {before} → {after} s",
    NeutralKey.CHANGE_LOAD: "load {before} → {after}",
    NeutralKey.CHANGE_LOAD_NEW: "load {after}",
    NeutralKey.CHANGE_LOAD_NONE: "no start load",
    NeutralKey.CHANGE_PROGRESSION: "the other kind of progression",
    NeutralKey.CHANGE_SWAP: "{before} → {after}, {plan}",
    NeutralKey.CHANGE_ADD: "new: {name}, {plan}",
    NeutralKey.CHANGE_REMOVE: "out: {name}",
    NeutralKey.CHANGE_ORDER: "another order of the exercises",
    NeutralKey.CHANGE_DAY_ADD: "new day, {name}, exercises: {count}",
    NeutralKey.CHANGE_DAY_REMOVE: "the day goes, {name}",
    NeutralKey.CHANGE_DAY_NAME: "{before} → {after}",
    NeutralKey.CHANGE_DAY_TIME: "another weekday or start time",
    NeutralKey.CHANGE_NAME: "Name: {before} → {after}",
    NeutralKey.CHANGE_GOAL: "Goal: {before} → {after}",
    NeutralKey.CHANGE_WEEKS: "Weeks: {before} → {after}",
    NeutralKey.CHANGE_MORE: "… and more changes: {count}",
    NeutralKey.AIM_STRENGTH: "strength",
    NeutralKey.AIM_HYPERTROPHY: "muscle growth",
    NeutralKey.AIM_GENERAL: "general fitness",
    NeutralKey.MUSCLE_CHEST: "Chest",
    NeutralKey.MUSCLE_BACK: "Back",
    NeutralKey.MUSCLE_SHOULDERS: "Shoulders",
    NeutralKey.MUSCLE_BICEPS: "Biceps",
    NeutralKey.MUSCLE_TRICEPS: "Triceps",
    NeutralKey.MUSCLE_FOREARMS: "Forearms",
    NeutralKey.MUSCLE_QUADS: "Quads",
    NeutralKey.MUSCLE_HAMSTRINGS: "Hamstrings",
    NeutralKey.MUSCLE_GLUTES: "Glutes",
    NeutralKey.MUSCLE_CALVES: "Calves",
    NeutralKey.MUSCLE_CORE: "Core",
    NeutralKey.TARGETS_TITLE: "Weekly review: a proposal for your daily targets",
    NeutralKey.TARGETS_KCAL: "Calories a day: {before} → {after}",
    NeutralKey.TARGETS_KCAL_NEW: "Calories a day: {after} (none is set)",
    NeutralKey.TARGETS_PROTEIN: "Protein a day: {before} → {after}",
    NeutralKey.TARGETS_PROTEIN_NEW: "Protein a day: {after} (none is set)",
    NeutralKey.TARGET_STAYS: (
        "A target you approve stays as it is when you stop using the scale or logging, or end the "
        "goal. Keep doing both while you follow it, and set it anew when you stop or reach the "
        "goal."
    ),
    NeutralKey.TARGET_LAG: (
        "The estimate takes about four weeks to follow a lasting change. If you train much more "
        "than before, or begin to log everything, you may need to eat more than the target until "
        "then."
    ),
    NeutralKey.TARGET_HEALTH_CALORIES: (
        "These numbers are estimates for healthy adults. If you are pregnant or breastfeeding, "
        "have or had an eating disorder, or have a medical condition, talk to a doctor or a "
        "dietitian before you follow them."
    ),
    NeutralKey.TARGET_HEALTH_PROTEIN: (
        "The protein range is for healthy adults who train. With a kidney disease, one kidney or a "
        "raised risk of kidney disease, let a doctor or a dietitian set the amount."
    ),
    NeutralKey.TARGETS_FOOTER: "Nothing changes until you approve. Approving applies all of it.",
    NeutralKey.TARGETS_APPROVED: "Approved. New in your daily targets: {targets}.",
    NeutralKey.TARGETS_REJECTED: "Rejected. Your targets stay as they are.",
    NeutralKey.TARGETS_PROTEIN_VALUE: "{value} of protein",
    NeutralKey.PROPOSAL_WAS_APPROVED: (
        "You have approved this proposal already. It stays approved."
    ),
    NeutralKey.PROPOSAL_WAS_REJECTED: (
        "You have rejected this proposal already. Nothing was changed."
    ),
    NeutralKey.PROPOSAL_EXPIRED: (
        "This proposal has expired, and nothing was changed. A later weekly review can bring a new "
        "one."
    ),
    NeutralKey.PROPOSAL_STALE: (
        "Not approved: what this proposal was worked out from has changed since, or it is more "
        "than a week old. A later weekly review can bring a new one."
    ),
    NeutralKey.PROPOSAL_NO_FIT: ("Not approved: these changes do not fit your program any more."),
    NeutralKey.PROPOSAL_GONE: (
        "This proposal is not there any more, or it belongs to another account than the one linked "
        "to this chat."
    ),
}

_TR: Mapping[NeutralKey, str] = {
    NeutralKey.HELP_NUTRITION: (
        "/eat <yiyecek> <gram>: yiyecek kaydet, ör. /eat yulaf 60\n"
        "/kcal: bugünkü alım ve makrolar\n"
        "{scale_command} 78.4: bugünkü tartı"
    ),
    NeutralKey.CHOICE_INVALID: "1 ile {count} arasında bir numara yaz.",
    NeutralKey.BUTTON_SKIP: "Geç",
    NeutralKey.EAT_USAGE: "Kullanım: /eat <yiyecek> <gram>, ör. /eat yulaf 60",
    NeutralKey.EAT_NOT_FOUND: (
        '"{query}" ile eşleşen yiyecek yok. Önce web\'de ekle, sonra tekrar dene.'
    ),
    NeutralKey.EAT_CHOOSE: "Hangisi? Numarasını yaz:\n{choices}",
    NeutralKey.EAT_SAVED: "Kaydedildi: {grams} {food} ({meal}): {kcal}.",
    NeutralKey.MEAL_BREAKFAST: "kahvaltı",
    NeutralKey.MEAL_LUNCH: "öğle",
    NeutralKey.MEAL_DINNER: "akşam",
    NeutralKey.MEAL_SNACK: "ara öğün",
    NeutralKey.KCAL_TITLE: "Bugün yenenler ({day})",
    NeutralKey.KCAL_NONE: "Henüz kayıt yok.",
    NeutralKey.KCAL_INTAKE: "{intake} · {entries} kayıt",
    NeutralKey.KCAL_INTAKE_TARGET: "{intake} / {target} · {remaining} kaldı · {entries} kayıt",
    NeutralKey.KCAL_MACROS: "Protein {protein} · karbonhidrat {carbs} · yağ {fat_g}",
    NeutralKey.KCAL_MACROS_INCOMPLETE: "Bazı yiyeceklerin makroları bilinmiyor; toplama girmedi.",
    NeutralKey.KCAL_AVERAGE: "🍽️ günde {kcal} kcal",
    NeutralKey.KCAL_AVERAGE_TARGET: "🍽️ günde {kcal} kcal (şu anki hedef {target})",
    NeutralKey.WEEK_NEUTRAL: "Tartı, yemek ve hedefler",
    NeutralKey.WEEK_TREND: "⚖️ Tartı eğilimi {value}, 7 günde {change}",
    NeutralKey.WEEK_TREND_ONLY: "⚖️ Tartı eğilimi {value}",
    NeutralKey.GOAL: "🎯 {name}: {current} → {target}",
    NeutralKey.GOAL_PART: "🎯 {name}: {current} → {target}, yolun %{percent} kadarı",
    NeutralKey.GOAL_REACHED: "🎯 {name}: {current}, {target} hedefine ulaşıldı",
    NeutralKey.GOAL_SCALE: "Tartı eğilimi",
    NeutralKey.GOAL_FAT_SHARE: "Yağ oranı eğilimi",
    NeutralKey.GOAL_E1RM: "{name}, tahmini 1RM",
    NeutralKey.GOAL_VOLUME: "Hacim, son tam hafta",
    NeutralKey.GOAL_RUNNING: "Koşu, son tam hafta",
    NeutralKey.GOAL_MORE: "… ve {count} hedef daha",
    NeutralKey.SCALE_USAGE: "Kullanım: {command} 78.4",
    NeutralKey.SCALE_SAVED: "{day} için kaydedildi: {value}.",
    NeutralKey.CHECKIN_ASK_SCALE: "Bugünkü tartı? 78.4 gibi yaz ya da Geç'e dokun.",
    NeutralKey.CHECKIN_ASK_SLEEP: "Dün gece kaç saat uyudun? 7.5 gibi yaz ya da Geç'e dokun.",
    NeutralKey.CHECKIN_ASK_ENERGY: "Bugün enerjin 1 (düşük) ile 5 (yüksek) arasında kaç?",
    NeutralKey.CHECKIN_INVALID_NUMBER: "{example} gibi bir sayı yaz ya da Geç'e dokun.",
    NeutralKey.CHECKIN_SUMMARY_SCALE: "Tartı: {value}",
    NeutralKey.CHECKIN_SUMMARY_SLEEP: "Uyku: {hours} h",
    NeutralKey.CHECKIN_SUMMARY_ENERGY: "Enerji: {energy}/5",
    NeutralKey.SAFETY_PAIN: (
        "Bu ağrı ya da hastalık gibi duruyor. Bununla antrenman yok: dinlen; ağrı keskinse, "
        "göğsündeyse, başın dönüyorsa ya da geçmiyorsa doktora görün."
    ),
    NeutralKey.SAFETY_DISTRESS: (
        "Burada fırça yok. Ağır bir şey gibi duruyor ve tek bir gün emeğini silmez. Fırsat "
        "bulunca normal bir öğün ye, kaydetmek iyi geliyorsa kaydet. Bu tekrar ediyorsa ya da "
        "kendini güvende hissetmiyorsan bugün güvendiğin biriyle ya da bir uzmanla konuş "
        "(acil durumda {emergency})."
    ),
    NeutralKey.LINK_HINT: (
        "Bu sohbet bir trainsync hesabına bağlı değil. {url} adresinde giriş yap, Ayarlar → "
        "Telegram'ı aç ve orada gösterilen /link komutunu bana gönder."
    ),
    NeutralKey.LINK_DONE: "Bağlandı, {name}. Neler yapabildiğimi görmek için /help yaz.",
    NeutralKey.LINK_INVALID: "Bu kod geçersiz ya da süresi dolmuş. Panelden yeni bir kod al.",
    NeutralKey.LINK_USAGE: "/link ve panelden aldığın kodu gönder, örneğin /link K7Q2M9XD.",
    NeutralKey.LINK_ALREADY: "Bu sohbet zaten bağlı. Başka bir hesap için önce /unlink gönder.",
    NeutralKey.UNLINKED: (
        "Bağlantı kaldırıldı. Bu sohbete artık verilerin ve hatırlatmaların gelmez."
    ),
    NeutralKey.FOOD_MOVE_SWEET: (
        "Tek hamle: porsiyonu yarıya indir ya da yoğurtlu meyveyle değiştir. Şimdi /eat ile kaydet."
    ),
    NeutralKey.FOOD_MOVE_FAST_FOOD: (
        "Tek hamle: tek burger ya da iki dilim, patatessiz, kola yerine su. Şimdi kaydet."
    ),
    NeutralKey.FOOD_MOVE_FRIED: (
        "Tek hamle: kızartma yerine ızgara ya da fırın, yanına salata. Şimdi kaydet."
    ),
    NeutralKey.FOOD_MOVE_ALCOHOL: (
        "Tek hamle: önce düzgün bir öğün, en fazla iki kadeh, aralarında bir bardak su."
    ),
    NeutralKey.FOOD_MOVE_SMOKING: (
        "Tek hamle: bu seferki olmasın. On dakika bekle, bir bardak su iç, sokağı bir tur yürü."
    ),
    NeutralKey.FOOD_MOVE_LATE: (
        "Tek hamle: bu gece 23:30'da telefon uzakta, ışıklar kapalı. Yarınki antrenman "
        "uykuyu ister."
    ),
    NeutralKey.FOOD_MOVE_LOGGED: (
        "Kaydettin, iyi. Bir dahaki sefere tek hamle: porsiyonun yarısı ya da yoğurtlu meyve."
    ),
    NeutralKey.FOOD_TARGET: "Bugünkü hedef aynı: {target}, {remaining} kaldı.",
    NeutralKey.FOOD_NO_TARGET: "Gün doğru toplansın diye /eat ile kaydet.",
    NeutralKey.FOOD_SUGAR_DAY: "Bugün şeker: {sugar}, {limit} sınırının üstünde.",
    NeutralKey.HEVY_ROUTINE_NOTE: (
        "trainsync yönetir: bu rutini programından, önerilen ağırlıklarla gönderir. Burada "
        "yapılan değişiklikler program ya da bir öneri değişince üzerine yazılır."
    ),
    NeutralKey.TARGET_BASIS: (
        "Kaloriler yiyecek kaydından, tartı ölçümlerinden ve tartı için koyduğun hedeften "
        "hesaplanır."
    ),
    NeutralKey.TARGET_BELOW: (
        "Günde tahminen {estimate} yakıyorsun. Önerilen hedef günde {target}: bu tahminin "
        "{distance} altında."
    ),
    NeutralKey.TARGET_ABOVE: (
        "Günde tahminen {estimate} yakıyorsun. Önerilen hedef günde {target}: bu tahminin "
        "{distance} üstünde."
    ),
    NeutralKey.TARGET_SAME: (
        "Günde tahminen {estimate} yakıyorsun. Önerilen hedef günde {target}: bu tahminle aynı."
    ),
    NeutralKey.TARGET_LIMIT_BMR: ("Dinlenirken yaktığın yaklaşık {value} değerinin altında değil."),
    NeutralKey.TARGET_LIMIT_LEAST_INTAKE: (
        "Uygulamanın bir gün için önerdiği en düşük değerin altında değil."
    ),
    NeutralKey.TARGET_LIMIT_DEFICIT: "Bu tahminin en fazla %{percent} altında.",
    NeutralKey.TARGET_LIMIT_WEEKLY_LOSS: "Uygulama haftada {value} üstünde bir kayıp planlamaz.",
    NeutralKey.TARGET_LIMIT_NO_DEFICIT: "Bu tahminin altında değil.",
    NeutralKey.TARGET_LIMIT_SURPLUS: "Bu tahminin en fazla %{percent} üstünde.",
    NeutralKey.TARGET_LIMIT_STEP: (
        "Bir hedef tek seferde en fazla {step} değişir; önceki hedef {before} idi."
    ),
    NeutralKey.TARGET_LIMIT_FIRST_STEP: (
        "İlk hedef, kaydettiğin günlerin ortalamasından ({logged}) en fazla {step} uzakta olur."
    ),
    NeutralKey.TARGET_LIMIT_STEP_PASSED: (
        "Bir hedef tek seferde en fazla {step} değişir, ama bu sınırlardan bir başkası daha "
        "büyük bir değişiklik gerektirdi."
    ),
    NeutralKey.TARGET_LOG_GAPS: (
        "Kayıtta eksik yiyecek varsa tahmin olduğundan düşük çıkar, hedef de öyle."
    ),
    NeutralKey.TARGET_PROTEIN: (
        "Önerilen protein hedefi günde {target}. Bu, uygulamanın {counted} için kullandığı "
        "{low} ile {high} aralığının yukarı yuvarlanmış alt ucudur."
    ),
    NeutralKey.PROPOSAL_BTN_APPROVE: "✅ Onayla",
    NeutralKey.PROPOSAL_BTN_REJECT: "❌ Reddet",
    NeutralKey.PROPOSAL_BTN_WEB: "✏️ Web'de incele",
    NeutralKey.PROPOSAL_BTN_EXPLAIN: "💬 Açıkla (yapay zekâ)",
    NeutralKey.EXPLAIN_NOTICE: (
        "Açıkla'ya dokunursan bu önerinin gerekçeleri ve sayıları, varsa adı geçen egzersizler ve "
        "kaldırdığın yükler de dahil, bir yapay zekâ sağlayıcısı olan Anthropic'e gönderilir. "
        "Tartı ölçümlerin ve tartı hedefin gönderilmez."
    ),
    NeutralKey.EXPLAIN_ASKED: "Açıklama isteniyor. Yarım dakika sürebilir.",
    NeutralKey.EXPLAIN_ONCE: "Zaten soruldu: metin yolda ya da gönderildi.",
    NeutralKey.EXPLAIN_TEXT: (
        "Bunu, yukarıdaki önerinin sayılarından bir yapay zekâ modeli yazdı. Geçerli olan, oradaki "
        "uygulamanın kendi gerekçeleridir.\n\n{text}"
    ),
    NeutralKey.EXPLAIN_LIMIT: (
        "Açıklama yok: bugünkü yapay zekâ taslakları ve açıklamaları bitti. Sayım yarın yeniden "
        "başlar."
    ),
    NeutralKey.EXPLAIN_TIMEOUT: (
        "Açıklama yok: yapay zekâ modeli zamanında cevap vermedi. Açıkla yeniden sorar."
    ),
    NeutralKey.EXPLAIN_UNAVAILABLE: (
        "Açıklama yok: yapay zekâ sağlayıcısı cevap vermedi. Daha sonra dene."
    ),
    NeutralKey.EXPLAIN_NO_ANSWER: (
        "Açıklama yok: yapay zekâ modeli gösterilebilecek bir metin vermedi. Açıkla yeniden sorar."
    ),
    NeutralKey.EXPLAIN_OFF: "Bu sunucuda açıklamalar kapalı.",
    NeutralKey.WHY_STALLED_REPS: (
        "En ağır yükü aynı olan üç tam antrenmanda ne bu yükle bir sette yapılan en çok tekrar ne "
        "de planlanan setlerin toplam tekrarı arttı. Daha yüksek bir tekrar aralığı yeni bir yol "
        "açar:"
    ),
    NeutralKey.WHY_STALLED_SWAP: (
        "En ağır yükü aynı olan üç tam antrenmanda ne bu yükle bir sette yapılan en çok tekrar ne "
        "de planlanan setlerin toplam tekrarı arttı. Yerine aynı kas için başka bir egzersiz "
        "geliyor:"
    ),
    NeutralKey.WHY_DELOAD_RPE: (
        "İki antrenmanda tahmini 1RM düştü ve bunlarda puanladığın setler ortalamada çok zordu. "
        "Toparlanman yetişsin diye bir süre daha hafif:"
    ),
    NeutralKey.WHY_DELOAD_MISSED: (
        "Son iki antrenmanın ikisinde de planlanan tekrarın altında kalan set var. Yeniden "
        "ulaşılır olsun diye bir süre daha hafif:"
    ),
    NeutralKey.WHY_DELOAD_END: "Hafifletildikten sonra çalışıldı. Eksilen set geri geliyor:",
    NeutralKey.WHY_OVERPERFORMANCE: (
        "Son iki antrenmanda her set planı en az {past} tekrar geçti. Her zamankinden büyük bir "
        "artış:"
    ),
    NeutralKey.WHY_FEWER_DAYS: (
        "Son iki haftada yapılan planlı günler: {weeks}. Program, haftana uysun diye {days} yerine "
        "haftada {fewer} günle yeniden kuruluyor:"
    ),
    NeutralKey.WHY_SHORTER_SESSIONS: (
        "Son iki haftada yapılan planlı günler: {weeks}. Günler kalıyor; haftana uysun diye "
        "içlerinde daha az iş var:"
    ),
    NeutralKey.WHY_VOLUME_CUT: (
        "Ana kaldırışlarında tahmini 1RM dört hafta içinde %{percent} (medyan) düştü; tartı "
        "hedefin de eğiliminin altında. Toparlanman yetişsin diye şu egzersizlerden bir set "
        "eksiliyor:"
    ),
    NeutralKey.WHY_TEMPLATE_SWITCH: (
        "{name} için kuvvet hedefi koydun, program ise kas gelişimi için kurulu. Kuvvet programına "
        "dönüşüyor; set, tekrar ve dinlenme değerleri buna göre:"
    ),
    NeutralKey.WHY_FEW_SETS: (
        "Uygulamanın bir kas için en az planladığı haftalık {bound} setin altında. Bir set "
        "ekleniyor:"
    ),
    NeutralKey.WHY_MANY_SETS: (
        "Uygulamanın bir kas için en çok planladığı haftalık {bound} setin üstünde. Bir set "
        "eksiliyor:"
    ),
    NeutralKey.WHY_DRAFT: (
        "İstediğin değişikliklerden. Bir yapay zekâ modeli hazırladı, uygulamanın kurallarından "
        "geçti:"
    ),
    NeutralKey.SAW_TOP_LOAD: "en çok {load}: {reps}",
    NeutralKey.SAW_MINIMUM: "planda en az {minimum}: {reps}",
    NeutralKey.SAW_MAXIMUM: "planda en çok {maximum}: {reps}",
    NeutralKey.SAW_SETS: "{muscle}: haftada {sets} set",
    NeutralKey.CHANGE_PLACE: "{name}, {day}. gün: {parts}",
    NeutralKey.CHANGE_DAY: "{day}. gün: {what}",
    NeutralKey.CHANGE_SETS: "set {before} → {after}",
    NeutralKey.CHANGE_REPS: "tekrar {before} → {after}",
    NeutralKey.CHANGE_REST: "dinlenme {before} → {after} sn",
    NeutralKey.CHANGE_LOAD: "yük {before} → {after}",
    NeutralKey.CHANGE_LOAD_NEW: "yük {after}",
    NeutralKey.CHANGE_LOAD_NONE: "başlangıç yükü yok",
    NeutralKey.CHANGE_PROGRESSION: "öteki ilerleme türü",
    NeutralKey.CHANGE_SWAP: "{before} → {after}, {plan}",
    NeutralKey.CHANGE_ADD: "yeni: {name}, {plan}",
    NeutralKey.CHANGE_REMOVE: "çıkıyor: {name}",
    NeutralKey.CHANGE_ORDER: "egzersizlerin sırası değişiyor",
    NeutralKey.CHANGE_DAY_ADD: "yeni gün, {name}, egzersiz: {count}",
    NeutralKey.CHANGE_DAY_REMOVE: "gün kalkıyor, {name}",
    NeutralKey.CHANGE_DAY_NAME: "{before} → {after}",
    NeutralKey.CHANGE_DAY_TIME: "haftanın günü ya da başlama saati değişiyor",
    NeutralKey.CHANGE_NAME: "Ad: {before} → {after}",
    NeutralKey.CHANGE_GOAL: "Amaç: {before} → {after}",
    NeutralKey.CHANGE_WEEKS: "Hafta: {before} → {after}",
    NeutralKey.CHANGE_MORE: "… ve {count} değişiklik daha",
    NeutralKey.AIM_STRENGTH: "kuvvet",
    NeutralKey.AIM_HYPERTROPHY: "kas gelişimi",
    NeutralKey.AIM_GENERAL: "genel kondisyon",
    NeutralKey.MUSCLE_CHEST: "Göğüs",
    NeutralKey.MUSCLE_BACK: "Sırt",
    NeutralKey.MUSCLE_SHOULDERS: "Omuz",
    NeutralKey.MUSCLE_BICEPS: "Pazı",
    NeutralKey.MUSCLE_TRICEPS: "Arka kol",
    NeutralKey.MUSCLE_FOREARMS: "Ön kol",
    NeutralKey.MUSCLE_QUADS: "Ön bacak",
    NeutralKey.MUSCLE_HAMSTRINGS: "Arka bacak",
    NeutralKey.MUSCLE_GLUTES: "Kalça",
    NeutralKey.MUSCLE_CALVES: "Baldır",
    NeutralKey.MUSCLE_CORE: "Karın",
    NeutralKey.TARGETS_TITLE: "Haftalık değerlendirme: günlük hedeflerin için bir öneri",
    NeutralKey.TARGETS_KCAL: "Günlük kalori: {before} → {after}",
    NeutralKey.TARGETS_KCAL_NEW: "Günlük kalori: {after} (şu an hedef yok)",
    NeutralKey.TARGETS_PROTEIN: "Günlük protein: {before} → {after}",
    NeutralKey.TARGETS_PROTEIN_NEW: "Günlük protein: {after} (şu an hedef yok)",
    NeutralKey.TARGET_STAYS: (
        "Onayladığın hedef, tartılmayı ya da kayıt tutmayı bıraktığında veya hedefi "
        "sonlandırdığında olduğu gibi kalır. Ona uyduğun sürece ikisini de sürdür; bıraktığında ya "
        "da hedefe vardığında onu yeniden belirle."
    ),
    NeutralKey.TARGET_LAG: (
        "Tahminin kalıcı bir değişikliği yakalaması yaklaşık dört hafta sürer. Eskisinden çok daha "
        "fazla antrenman yapıyorsan ya da her şeyi kaydetmeye yeni başladıysan, o zamana kadar "
        "hedeften daha çok yemen gerekebilir."
    ),
    NeutralKey.TARGET_HEALTH_CALORIES: (
        "Bu sayılar sağlıklı yetişkinler için tahminlerdir. Hamileysen, emziriyorsan, yemeyle "
        "ilgili bir bozukluğun varsa ya da geçmişte olduysa veya bir sağlık sorunun varsa, bunlara "
        "uymadan önce bir doktorla ya da diyetisyenle konuş."
    ),
    NeutralKey.TARGET_HEALTH_PROTEIN: (
        "Protein aralığı, antrenman yapan sağlıklı yetişkinler içindir. Böbrek hastalığın ya da "
        "tek böbreğin varsa veya böbrek hastalığı riskin yüksekse, miktarı bir doktor ya da "
        "diyetisyen belirlesin."
    ),
    NeutralKey.TARGETS_FOOTER: (
        "Sen onaylayana kadar hiçbir şey değişmez. Onaylarsan hepsi birden uygulanır."
    ),
    NeutralKey.TARGETS_APPROVED: "Onaylandı. Günlük hedeflerinde yeni olan: {targets}.",
    NeutralKey.TARGETS_REJECTED: "Reddedildi. Hedeflerin olduğu gibi kalıyor.",
    NeutralKey.TARGETS_PROTEIN_VALUE: "{value} protein",
    NeutralKey.PROPOSAL_WAS_APPROVED: "Bu öneriyi zaten onayladın. Onaylı kalıyor.",
    NeutralKey.PROPOSAL_WAS_REJECTED: "Bu öneriyi zaten reddettin. Hiçbir şey değişmedi.",
    NeutralKey.PROPOSAL_EXPIRED: (
        "Bu önerinin süresi doldu ve hiçbir şey değişmedi. Sonraki bir haftalık değerlendirme "
        "yenisini getirebilir."
    ),
    NeutralKey.PROPOSAL_STALE: (
        "Onaylanmadı: bu önerinin dayandığı bilgiler o zamandan beri değişti ya da öneri bir "
        "haftadan eski. Sonraki bir haftalık değerlendirme yenisini getirebilir."
    ),
    NeutralKey.PROPOSAL_NO_FIT: "Onaylanmadı: bu değişiklikler artık programına uymuyor.",
    NeutralKey.PROPOSAL_GONE: "Bu öneri artık yok ya da bu sohbete bağlı hesaba ait değil.",
}

NEUTRAL_TEXTS: Mapping[BotLang, Mapping[NeutralKey, str]] = {"en": _EN, "tr": _TR}
