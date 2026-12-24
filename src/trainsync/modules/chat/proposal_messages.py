"""A proposal of the weekly review as a chat message (P9.9, ADR 0048). Pure: it is made of the
answer of `GET /v1/proposals/{id}` alone.

A program's proposal: one sentence per rule, and under it a line for each place of the program with
what changes there and, in brackets, what the rule saw. A proposal of targets: the numbers, the
fixed text of `proposals/nutrition/explanation.py`, then what a target does not know about the user
(ADR 0046). The words are in the message packs: only a program's title and last line follow the
tone.

What a sentence claims is what its rule checks, no more: a load in the brackets is the top load of
the sessions, and the goal behind a volume cut is named without its weights.
"""

from collections.abc import Sequence
from itertools import groupby
from typing import NamedTuple, assert_never

from trainsync.integrations.telegram.client import Button, Keyboard, LinkButton
from trainsync.modules.chat.common import Reply, kg, number
from trainsync.modules.coach.packs import Key, Messages, NeutralKey
from trainsync.modules.proposals.build import working_kg
from trainsync.modules.proposals.changes import (
    DeloadEndReason,
    DeloadReason,
    GoalVolumeCutReason,
    LlmDraftReason,
    LowAdherenceReason,
    OverperformanceReason,
    Reason,
    StalledLiftReason,
    TemplateSwitchReason,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.models import ProposalKind, ProposalStatus
from trainsync.modules.proposals.nutrition.changes import (
    EnergyTargetReason,
    KcalTargetChanged,
    NutritionReason,
    ProposedTarget,
    ProteinTargetChanged,
    ProteinTargetReason,
)
from trainsync.modules.proposals.nutrition.explanation import targets_text
from trainsync.modules.proposals.rules.exercises import REPS_PAST
from trainsync.modules.proposals.schemas import ProposalOut
from trainsync.modules.training.models import Muscle
from trainsync.modules.training.program_diff import (
    DayAdded,
    DayRemoved,
    DayRenamed,
    DayRescheduled,
    DiffEntry,
    ExerciseAdded,
    ExerciseRemoved,
    ExercisesReordered,
    ExerciseSwapped,
    GoalChanged,
    ProgramRenamed,
    ProgressionChanged,
    RepRange,
    RepsChanged,
    RestChanged,
    SetsChanged,
    WeeksChanged,
    WeightChanged,
)
from trainsync.modules.training.program_snapshot import SnapshotExercise

# The buttons' callback data is `pr:{proposal id}:{action}`. It names no user: the API decides for
# whoever the chat is linked to when one is pressed.
PREFIX = "pr"
APPROVE, REJECT, EXPLAIN = "a", "r", "e"
INBOX = "/proposals"  # the web's inbox of proposals (P9.21)

# The longest message the API's content can make stays under Telegram's 4096 characters with these.
MAX_LINES = 16  # sentences and places together
NAME_LENGTH = 40
SAW_LENGTH = 60

Dosed = SetsChanged | RepsChanged | RestChanged | WeightChanged | ProgressionChanged


class _Line(NamedTuple):
    text: str
    changes: int  # how many of the proposal's changes stand in it


def proposal_message(
    proposal: ProposalOut, msg: Messages, dashboard_url: str, *, explain: bool
) -> Reply:
    """The message of a proposal that waits, or of one the review applied by itself: that one has
    nothing to decide."""
    pending, calm = proposal.status is ProposalStatus.PENDING, is_calm(proposal)
    if proposal.kind is ProposalKind.NUTRITION:
        text = _targets(proposal, msg)
        return Reply(text, _buttons(proposal.id, msg, dashboard_url, pending), plain=calm)
    explain = explain and pending
    text = _program(proposal, msg, pending)
    if explain:
        text = f"{text}\n\n{msg.neutral(NeutralKey.EXPLAIN_NOTICE)}"
    keyboard = _buttons(proposal.id, msg, dashboard_url, pending, explain=explain)
    return Reply(text, keyboard, plain=calm)


def is_calm(proposal: ProposalOut) -> bool:
    """No tone puts an opener above its message or above the answer to its buttons (ADR 0048): for
    targets, and for what follows from a low adherence, which can be two weeks of illness, or from a
    goal for the scale."""
    return proposal.kind is ProposalKind.NUTRITION or any(
        isinstance(reason, LowAdherenceReason | GoalVolumeCutReason) for reason in proposal.reasons
    )


def callback(proposal_id: int, action: str) -> str:
    return f"{PREFIX}:{proposal_id}:{action}"


def _buttons(
    proposal_id: int, msg: Messages, dashboard_url: str, decide: bool, *, explain: bool = False
) -> Keyboard | None:
    rows: list[tuple[Button | LinkButton, ...]] = []
    if decide:
        rows.append(
            (
                Button(
                    msg.neutral(NeutralKey.PROPOSAL_BTN_APPROVE), callback(proposal_id, APPROVE)
                ),
                Button(msg.neutral(NeutralKey.PROPOSAL_BTN_REJECT), callback(proposal_id, REJECT)),
            )
        )
    # Telegram refuses a whole message for one button it does not take, and the default address of
    # the local stack is http://localhost.
    if dashboard_url.startswith("https://"):
        inbox = f"{dashboard_url.rstrip('/')}{INBOX}"
        rows.append((LinkButton(msg.neutral(NeutralKey.PROPOSAL_BTN_WEB), inbox),))
    if explain:
        rows.append(
            (Button(msg.neutral(NeutralKey.PROPOSAL_BTN_EXPLAIN), callback(proposal_id, EXPLAIN)),)
        )
    return tuple(rows) or None


# ---------------------------------------------------------------- targets


def _targets(proposal: ProposalOut, msg: Messages) -> str:
    say = msg.neutral
    head, after_text = [say(NeutralKey.TARGETS_TITLE)], [say(NeutralKey.TARGET_STAYS)]
    targets: list[ProposedTarget] = []
    for proposed in proposal.changes:
        match proposed.change:
            case KcalTargetChanged() as change:
                head.append(
                    _target(
                        msg, NeutralKey.TARGETS_KCAL, NeutralKey.TARGETS_KCAL_NEW, change, "kcal"
                    )
                )
                after_text += [say(NeutralKey.TARGET_LAG), say(NeutralKey.TARGET_HEALTH_CALORIES)]
            case ProteinTargetChanged() as change:
                head.append(
                    _target(
                        msg, NeutralKey.TARGETS_PROTEIN, NeutralKey.TARGETS_PROTEIN_NEW, change, "g"
                    )
                )
                after_text.append(say(NeutralKey.TARGET_HEALTH_PROTEIN))
            case _:
                continue
        targets.append(ProposedTarget(change=change, reason=proposed.reason, minor=proposed.minor))
    reasons: list[NutritionReason] = [
        r for r in proposal.reasons if isinstance(r, EnergyTargetReason | ProteinTargetReason)
    ]
    why = targets_text(targets, reasons, msg.lang)
    return "\n\n".join(("\n".join(head), why, *after_text, say(NeutralKey.TARGETS_FOOTER)))


def _target(
    msg: Messages,
    moved: NeutralKey,
    first: NeutralKey,
    change: KcalTargetChanged | ProteinTargetChanged,
    unit: str,
) -> str:
    after = f"{change.after} {unit}"
    if change.before is None:
        return msg.neutral(first, after=after)
    return msg.neutral(moved, before=f"{change.before} {unit}", after=after)


# ---------------------------------------------------------------- a program


def _program(proposal: ProposalOut, msg: Messages, pending: bool) -> str:
    words = _Words(proposal, msg)
    # Reasons with the same sentence stand under one, in the order the sentences come up.
    said: dict[str, list[_Line]] = {}
    for place, reason in enumerate(proposal.reasons):
        if isinstance(reason, EnergyTargetReason | ProteinTargetReason):
            continue  # a program's proposal has none
        entries = [
            entry
            for proposed in proposal.changes
            if proposed.reason == place
            and not isinstance(entry := proposed.change, KcalTargetChanged | ProteinTargetChanged)
        ]
        said.setdefault(words.why(reason), []).extend(words.lines(entries, reason))
    shown: list[str] = []
    room, left = MAX_LINES, len(proposal.changes)
    for why, lines in said.items():
        if room < 2:  # a sentence and a line under it
            break
        fits = lines[: room - 1]
        shown += ["", why, *(line.text for line in fits)]
        room -= 1 + len(fits)
        left -= sum(line.changes for line in fits)
    if left:  # apart from the last sentence: it can count changes that follow from another one
        shown += ["", msg.neutral(NeutralKey.CHANGE_MORE, count=left)]
    if pending:
        return "\n".join((msg(Key.PROPOSAL_TITLE), *shown, "", msg(Key.PROPOSAL_FOOTER)))
    return "\n".join((msg(Key.PROPOSAL_APPLIED), *shown))


class _Words:
    """The sentence, the brackets and the lines of one proposal's reasons."""

    def __init__(self, proposal: ProposalOut, msg: Messages) -> None:
        self._names = {e.id: _short(e.name) for e in proposal.exercises}
        self._say = msg.neutral

    def why(self, reason: Reason) -> str:
        say = self._say
        match reason:
            case StalledLiftReason():
                reps = reason.action == "reps"
                return say(NeutralKey.WHY_STALLED_REPS if reps else NeutralKey.WHY_STALLED_SWAP)
            case DeloadReason():
                rated = reason.trigger == "rpe"
                return say(NeutralKey.WHY_DELOAD_RPE if rated else NeutralKey.WHY_DELOAD_MISSED)
            case DeloadEndReason():
                return say(NeutralKey.WHY_DELOAD_END)
            case OverperformanceReason():
                return say(NeutralKey.WHY_OVERPERFORMANCE, past=REPS_PAST)
            case LowAdherenceReason():
                weeks = ", ".join(f"{week.done}/{week.planned}" for week in reason.weeks)
                days = reason.days_per_week
                if reason.action == "shorter_sessions":
                    return say(NeutralKey.WHY_SHORTER_SESSIONS, weeks=weeks)
                return say(NeutralKey.WHY_FEWER_DAYS, weeks=weeks, days=days, fewer=days - 1)
            case GoalVolumeCutReason():
                fall = number(abs(reason.strength_change_pct))
                return say(NeutralKey.WHY_VOLUME_CUT, percent=fall)
            case TemplateSwitchReason():
                return say(NeutralKey.WHY_TEMPLATE_SWITCH, name=self._name(reason.exercise_id))
            case VolumeRebalanceReason():
                few = reason.weekly_sets < reason.bound
                key = NeutralKey.WHY_FEW_SETS if few else NeutralKey.WHY_MANY_SETS
                return say(key, bound=reason.bound)
            case LlmDraftReason():
                return say(NeutralKey.WHY_DRAFT)
            case _:
                assert_never(reason)

    def lines(self, entries: Sequence[DiffEntry], reason: Reason) -> list[_Line]:
        """A line per place: what changes in the dose of one planned exercise stands in one line.
        What the rule saw stands behind the first."""
        found: list[_Line] = []
        for place, group in groupby(entries, _place):
            if place is None:
                found += [_Line(f"• {self._other(entry)}", 1) for entry in group]
                continue
            day, _, exercise_id = place
            parts = [self._dose(entry, reason) for entry in group if isinstance(entry, Dosed)]
            name, what = self._name(exercise_id), " · ".join(parts)
            line = self._say(NeutralKey.CHANGE_PLACE, name=name, day=day + 1, parts=what)
            found.append(_Line(f"• {line}", len(parts)))
        saw = self._saw(reason)
        if found and saw:
            found[0] = _Line(f"{found[0].text} ({_whole_words(saw)})", found[0].changes)
        return found

    def _saw(self, reason: Reason) -> str:
        """The numbers of the rule that its sentence does not hold."""
        say = self._say
        match reason:
            case StalledLiftReason():
                load, reps = kg(reason.weight_kg), _sessions(reason.reps)
                return say(NeutralKey.SAW_TOP_LOAD, load=load, reps=reps)
            case DeloadReason():
                if reason.trigger == "rpe" and reason.e1rm_kg and reason.average_rpe is not None:
                    before, after = map(kg, reason.e1rm_kg)
                    return f"1RM {before} → {after}, RPE {number(reason.average_rpe)}"
                reps = _sessions(reason.reps)
                return say(NeutralKey.SAW_MINIMUM, minimum=reason.rep_min, reps=reps)
            case OverperformanceReason():
                reps = _sessions(reason.reps)
                return say(NeutralKey.SAW_MAXIMUM, maximum=reason.rep_max, reps=reps)
            case VolumeRebalanceReason():
                muscle = self._muscle(reason.muscle)
                return say(NeutralKey.SAW_SETS, muscle=muscle, sets=reason.weekly_sets)
            case LlmDraftReason():
                sets = f"{reason.weekly_sets_before} → {reason.weekly_sets_after}"
                return say(NeutralKey.SAW_SETS, muscle=self._muscle(reason.muscle), sets=sets)
            case _:
                return ""

    def _dose(self, entry: Dosed, reason: Reason) -> str:
        say = self._say
        match entry:
            case SetsChanged():
                return say(NeutralKey.CHANGE_SETS, before=entry.before, after=entry.after)
            case RepsChanged():
                before, after = _reps(entry.before), _reps(entry.after)
                return say(NeutralKey.CHANGE_REPS, before=before, after=after)
            case RestChanged():
                return say(NeutralKey.CHANGE_REST, before=entry.before, after=entry.after)
            case WeightChanged():
                return self._load(entry, reason)
            case ProgressionChanged():
                return say(NeutralKey.CHANGE_PROGRESSION)
            case _:
                assert_never(entry)

    def _load(self, entry: WeightChanged, reason: Reason) -> str:
        """From the load last lifted, where the reason holds it: the stored start weight acts only
        until the first session (ADR 0018) and can be months old."""
        if entry.after is None:
            return self._say(NeutralKey.CHANGE_LOAD_NONE)
        before, after = working_kg(reason) or entry.before, kg(entry.after)
        if before is None or before == entry.after:
            return self._say(NeutralKey.CHANGE_LOAD_NEW, after=after)
        return self._say(NeutralKey.CHANGE_LOAD, before=kg(before), after=after)

    def _other(self, entry: DiffEntry) -> str:
        """Every change that is no dose of one exercise."""
        say = self._say
        match entry:
            case ProgramRenamed():
                before, after = _short(entry.before), _short(entry.after)
                return say(NeutralKey.CHANGE_NAME, before=before, after=after)
            case GoalChanged():
                before, after = (say(NeutralKey(f"aim.{g}")) for g in (entry.before, entry.after))
                return say(NeutralKey.CHANGE_GOAL, before=before, after=after)
            case WeeksChanged():
                return say(NeutralKey.CHANGE_WEEKS, before=entry.before, after=entry.after)
            case DayAdded():
                name, count = _short(entry.day.name), len(entry.day.exercises)
                what = say(NeutralKey.CHANGE_DAY_ADD, name=name, count=count)
            case DayRemoved():
                what = say(NeutralKey.CHANGE_DAY_REMOVE, name=_short(entry.day.name))
            case DayRenamed():
                before, after = _short(entry.before), _short(entry.after)
                what = say(NeutralKey.CHANGE_DAY_NAME, before=before, after=after)
            case DayRescheduled():
                what = say(NeutralKey.CHANGE_DAY_TIME)
            case ExerciseAdded():
                name, plan = self._name(entry.exercise.exercise_id), _plan(entry.exercise)
                what = say(NeutralKey.CHANGE_ADD, name=name, plan=plan)
            case ExerciseRemoved():
                what = say(NeutralKey.CHANGE_REMOVE, name=self._name(entry.exercise.exercise_id))
            case ExerciseSwapped():
                before, after = (self._name(e.exercise_id) for e in (entry.before, entry.after))
                plan = _plan(entry.after)
                what = say(NeutralKey.CHANGE_SWAP, before=before, after=after, plan=plan)
            case ExercisesReordered():
                what = say(NeutralKey.CHANGE_ORDER)
            case _:
                raise TypeError(f"a dose is no change of its own line: {entry.type}")
        return say(NeutralKey.CHANGE_DAY, day=entry.day_index + 1, what=what)

    def _name(self, exercise_id: int) -> str:
        return self._names.get(exercise_id, "?")  # an exercise that is gone

    def _muscle(self, muscle: Muscle) -> str:
        return self._say(NeutralKey(f"muscle.{muscle}"))


def _place(entry: DiffEntry) -> tuple[int, int, int] | None:
    """Where a planned exercise stands whose dose changes; None for any other change."""
    if isinstance(entry, Dosed):
        return entry.day_index, entry.position, entry.exercise_id
    return None


def _reps(reps: RepRange) -> str:
    low, high = reps.rep_min, reps.rep_max
    return str(low) if low == high else f"{low}-{high}"


def _plan(exercise: SnapshotExercise) -> str:
    reps = RepRange(rep_min=exercise.rep_min, rep_max=exercise.rep_max)
    return f"{exercise.sets} x {_reps(reps)}"


def _sessions(reps: Sequence[Sequence[int]]) -> str:
    """`5, 5, 4 · 5, 4, 4`: the sets of each session, the earlier one first."""
    return " · ".join(", ".join(map(str, session)) for session in reps)


def _short(name: str) -> str:
    return name if len(name) <= NAME_LENGTH else f"{name[: NAME_LENGTH - 1]}…"


def _whole_words(saw: str) -> str:
    """Cut between two numbers, never through one: 12 reps cut short would read as 1."""
    if len(saw) <= SAW_LENGTH:
        return saw
    return f"{saw[: SAW_LENGTH - 1].rsplit(' ', 1)[0]} …"
