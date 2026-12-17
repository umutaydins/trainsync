"""What the provider is sent for an explanation of a program's proposal, beside the constant
instructions of `prompt.py` (P9.7, ADR 0047): the fields of these models and nothing else.

For each reason a fixed sentence on what its rule saw, which claims no more than that rule checks,
the numbers the rule saw, and the changes that follow from it with what was before, what comes after
and what lies between. No place, index or id is among them: each would be a number that a text may
name (`numbers.py`).

What stays here: the names the user gave (a program's, a day's, an exercise's of their own), every
date, and of a volume cut the trend weight, the goal and its target. Not even the sentence says that
there is such a goal.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal

from pydantic import BaseModel

from trainsync.core.settings import BotLang
from trainsync.modules.proposals.build import working_kg
from trainsync.modules.proposals.changes import (
    DeloadEndReason,
    DeloadReason,
    GoalVolumeCutReason,
    LlmDraftReason,
    LowAdherenceReason,
    OverperformanceReason,
    ProposedChange,
    Reason,
    StalledLiftReason,
    TemplateSwitchReason,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.llm.facts import OWN_EXERCISE
from trainsync.modules.proposals.rules.adherence import LOW_SHARE
from trainsync.modules.proposals.rules.exercises import REPS_PAST
from trainsync.modules.training.models import Muscle
from trainsync.modules.training.program_diff import (
    DiffEntry,
    ExerciseAdded,
    ExerciseRemoved,
    ExerciseSwapped,
    GoalChanged,
    ProgressionChanged,
    RepRange,
    RepsChanged,
    RestChanged,
    SetsChanged,
    WeeksChanged,
    WeightChanged,
)
from trainsync.modules.training.program_snapshot import SnapshotExercise, SnapshotKg

MAX_CHANGES = 20
LANGUAGES: Mapping[BotLang, str] = {"en": "English", "tr": "Turkish"}

# What each rule saw and what it does about it: for the model, which writes the user's text.
_STALLED = (
    "In the last sessions with all the planned sets the top weight was the same, and neither the "
    "best set nor the total reps of the planned sets grew. "
)
WHY_STALLED_REPS = f"{_STALLED}A higher rep range gives a new way forward."
WHY_STALLED_SWAP = f"{_STALLED}Another exercise for the same muscle takes its place."
WHY_DELOAD_RPE = (
    "The estimated one-rep max fell over the last two sessions, and the sets that were rated in "
    "them were very hard on average (RPE). The exercise is made lighter for a while, so that "
    "recovery catches up."
)
WHY_DELOAD_MISSED = (
    "In each of the last two sessions a working set stayed under the planned minimum of reps. The "
    "exercise is made lighter for a while, so that the planned reps are in reach again."
)
WHY_DELOAD_END = (
    "The exercise was made lighter before and has been trained since. The set it lost comes back."
)
WHY_OVERPERFORMANCE = (
    f"In each of the last two sessions every working set went at least {REPS_PAST} reps past the "
    "planned maximum. The weight goes up by more than the usual step."
)
_LOW_ADHERENCE = (
    f"In each of the last two weeks fewer than {LOW_SHARE:.0%} of the planned days were trained. "
)
WHY_FEWER_DAYS = f"{_LOW_ADHERENCE}The program is made again with one day less a week."
WHY_SHORTER_SESSIONS = f"{_LOW_ADHERENCE}The days stay, with less to do in them."
WHY_VOLUME_CUT = (
    "The estimated one-rep max of the main lifts fell within the last four weeks; "
    "`strength_change_percent` is the median of their changes. The exercises in `changes` get one "
    "set less, so that recovery catches up."
)
WHY_TEMPLATE_SWITCH = (
    "The person set a strength goal for this exercise, and the program was built for muscle "
    "growth. It becomes a strength program, with the sets, the reps and the rest for it."
)
WHY_FEW_SETS = (
    "The planned sets a week for this muscle lie under the least the app plans for a muscle, "
    "`bound`. One set more brings them closer to it."
)
WHY_MANY_SETS = (
    "The planned sets a week for this muscle lie above the most the app plans for a muscle, "
    "`bound`. One set less brings them closer to it."
)
WHY_DRAFT = (
    "The person asked for changes in their own words, which are not known here. An AI model "
    "drafted this one, and the rules of the app let it stand. With a higher rep range the app sets "
    "a lower weight where a recent session gives it one."
)

Amount = int | SnapshotKg


class DoseFacts(BaseModel):
    """A planned exercise on one side of a change."""

    exercise: str
    sets: int
    rep_min: int
    rep_max: int
    rest_seconds: int


class StepFacts(BaseModel):
    before: Amount
    after: Amount
    difference: Amount


class ChangeFacts(BaseModel):
    change: str  # the entry's kind (ADR 0043)
    exercise: str | None = None
    before: Amount | RepRange | DoseFacts | str | None = None
    after: Amount | RepRange | DoseFacts | str | None = None
    difference: Amount | RepRange | None = None


class SessionFacts(BaseModel):
    sets: int
    reps: tuple[int, ...]


class WeekFacts(BaseModel):
    planned_days: int
    trained_days: int


class ReasonFacts(BaseModel):
    why: str
    exercise: str | None = None
    muscle: Muscle | None = None
    # Of the later session alone: the ones before it can have had another.
    last_session_top_weight_kg: SnapshotKg | None = None
    sessions: int | None = None
    reps_by_session: list[SessionFacts] | None = None
    planned_rep_min: int | None = None
    planned_rep_max: int | None = None
    estimated_one_rep_max_kg: StepFacts | None = None
    average_rpe: float | None = None
    strength_change_percent: float | None = None
    weeks: list[WeekFacts] | None = None
    days_per_week: StepFacts | None = None
    weekly_sets: StepFacts | int | None = None
    bound: int | None = None
    changes: list[ChangeFacts]


class ExplanationFacts(BaseModel):
    language: str
    changes_in_all: int | None = None  # where not every change is listed
    reasons: list[ReasonFacts]


def explanation_facts(
    changes: Sequence[ProposedChange],
    reasons: Sequence[Reason],
    names: Mapping[int, str],
    lang: BotLang,
) -> str:
    """The message to the model, as one JSON object; a field without a value is left out. `names`
    are those of the built-in exercises: one that is not there is the user's own. Of a large
    proposal it holds the first changes, the reasons for them and how many there are."""
    of_reason: dict[int, list[DiffEntry]] = {}
    for proposed in changes[:MAX_CHANGES]:
        of_reason.setdefault(proposed.reason, []).append(proposed.change)
    facts = ExplanationFacts(
        language=LANGUAGES[lang],
        changes_in_all=len(changes) if len(changes) > MAX_CHANGES else None,
        reasons=[
            _reason(
                reasons[place],
                names,
                [_change(change, names, working_kg(reasons[place])) for change in entries],
            )
            for place, entries in sorted(of_reason.items())
        ],
    )
    return facts.model_dump_json(exclude_none=True)


def _reason(reason: Reason, names: Mapping[int, str], changes: list[ChangeFacts]) -> ReasonFacts:
    match reason:
        case StalledLiftReason():
            return ReasonFacts(
                why=WHY_STALLED_REPS if reason.action == "reps" else WHY_STALLED_SWAP,
                exercise=_name(reason.exercise_id, names),
                last_session_top_weight_kg=reason.weight_kg,
                sessions=len(reason.reps),
                reps_by_session=_sessions(reason.reps),
                changes=changes,
            )
        case DeloadReason():
            return ReasonFacts(
                why=WHY_DELOAD_RPE if reason.trigger == "rpe" else WHY_DELOAD_MISSED,
                exercise=_name(reason.exercise_id, names),
                last_session_top_weight_kg=reason.from_kg,
                sessions=len(reason.reps),
                reps_by_session=_sessions(reason.reps),
                planned_rep_min=reason.rep_min,
                estimated_one_rep_max_kg=None if reason.e1rm_kg is None else _step(*reason.e1rm_kg),
                average_rpe=reason.average_rpe,
                changes=changes,
            )
        case DeloadEndReason():
            return ReasonFacts(
                why=WHY_DELOAD_END, exercise=_name(reason.exercise_id, names), changes=changes
            )
        case OverperformanceReason():
            return ReasonFacts(
                why=WHY_OVERPERFORMANCE,
                exercise=_name(reason.exercise_id, names),
                last_session_top_weight_kg=reason.from_kg,
                sessions=len(reason.reps),
                reps_by_session=_sessions(reason.reps),
                planned_rep_max=reason.rep_max,
                changes=changes,
            )
        case LowAdherenceReason():
            fewer = reason.action == "fewer_days"
            return ReasonFacts(
                why=WHY_FEWER_DAYS if fewer else WHY_SHORTER_SESSIONS,
                weeks=[
                    WeekFacts(planned_days=w.planned, trained_days=w.done) for w in reason.weeks
                ],
                days_per_week=_step(reason.days_per_week, reason.days_per_week - fewer),
                changes=changes,
            )
        case GoalVolumeCutReason():
            return ReasonFacts(
                why=WHY_VOLUME_CUT,
                strength_change_percent=reason.strength_change_pct,
                changes=changes,
            )
        case TemplateSwitchReason():
            return ReasonFacts(
                why=WHY_TEMPLATE_SWITCH, exercise=_name(reason.exercise_id, names), changes=changes
            )
        case VolumeRebalanceReason():
            few = reason.weekly_sets < reason.bound
            return ReasonFacts(
                why=WHY_FEW_SETS if few else WHY_MANY_SETS,
                muscle=reason.muscle,
                weekly_sets=reason.weekly_sets,
                bound=reason.bound,
                changes=changes,
            )
        case LlmDraftReason():
            return ReasonFacts(
                why=WHY_DRAFT,
                exercise=_name(reason.exercise_id, names),
                muscle=reason.muscle,
                last_session_top_weight_kg=reason.from_kg,
                weekly_sets=_step(reason.weekly_sets_before, reason.weekly_sets_after),
                changes=changes,
            )


def _change(change: DiffEntry, names: Mapping[int, str], lifted_kg: Decimal | None) -> ChangeFacts:
    """A name that changes, a schedule, an order and a whole day are their kind alone."""
    kind = change.type
    match change:
        case SetsChanged() | RestChanged():
            return ChangeFacts(
                change=kind,
                exercise=_name(change.exercise_id, names),
                before=change.before,
                after=change.after,
                difference=abs(change.after - change.before),
            )
        case WeightChanged():
            # What is stored as `before` is the program's start weight, which can be months old. The
            # weight before is to the user the one they lifted last, which the reason holds.
            before, after = change.before if lifted_kg is None else lifted_kg, change.after
            return ChangeFacts(
                change=kind,
                exercise=_name(change.exercise_id, names),
                before=before,
                after=after,
                difference=None if before is None or after is None else abs(after - before),
            )
        case RepsChanged():
            return ChangeFacts(
                change=kind,
                exercise=_name(change.exercise_id, names),
                before=change.before,
                after=change.after,
                difference=RepRange(
                    rep_min=abs(change.after.rep_min - change.before.rep_min),
                    rep_max=abs(change.after.rep_max - change.before.rep_max),
                ),
            )
        case ProgressionChanged():
            return ChangeFacts(
                change=kind,
                exercise=_name(change.exercise_id, names),
                before=change.before,
                after=change.after,
            )
        case ExerciseSwapped():
            return ChangeFacts(
                change=kind, before=_dose(change.before, names), after=_dose(change.after, names)
            )
        case ExerciseAdded():
            return ChangeFacts(change=kind, after=_dose(change.exercise, names))
        case ExerciseRemoved():
            return ChangeFacts(change=kind, before=_dose(change.exercise, names))
        case GoalChanged() | WeeksChanged():
            return ChangeFacts(change=kind, before=change.before, after=change.after)
        case _:
            return ChangeFacts(change=kind)


def _dose(exercise: SnapshotExercise, names: Mapping[int, str]) -> DoseFacts:
    return DoseFacts(
        exercise=_name(exercise.exercise_id, names),
        sets=exercise.sets,
        rep_min=exercise.rep_min,
        rep_max=exercise.rep_max,
        rest_seconds=exercise.rest_seconds,
    )


def _sessions(reps: Sequence[Sequence[int]]) -> list[SessionFacts]:
    return [SessionFacts(sets=len(session), reps=tuple(session)) for session in reps]


def _step[N: (int, Decimal)](before: N, after: N) -> StepFacts:
    return StepFacts(before=before, after=after, difference=abs(after - before))


def _name(exercise_id: int, names: Mapping[int, str]) -> str:
    return names.get(exercise_id, OWN_EXERCISE)
