"""What a draft may change (P9.7, ADR 0047): every change the model asked for is judged by the rules
of the weekly review and the generator's doses, one after another, each together with those that
stand already. Pure.

Raises of a muscle's weekly sets are added up among themselves, and cuts among themselves, never one
against the other. So a user who approves a part of the draft stays inside the bounds too.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import assert_never

from trainsync.modules.proposals.changes import LlmDraftReason
from trainsync.modules.proposals.llm.changes import (
    Asked,
    RepsAsked,
    RestAsked,
    SetsAsked,
    SwapAsked,
)
from trainsync.modules.proposals.llm.schemas import DraftKind, LeftOutChange, LeftOutCode
from trainsync.modules.proposals.rules.exercises import highest_range, start_weight, weight_for
from trainsync.modules.proposals.rules.exposures import at_place
from trainsync.modules.proposals.rules.values import (
    Address,
    Firing,
    Lift,
    Planned,
    Review,
    at_places,
)
from trainsync.modules.proposals.rules.volume import (
    MAX_WEEKLY_SETS,
    MIN_WEEKLY_SETS,
    more_sets_held_back,
    weekly_sets,
)
from trainsync.modules.training.generator import DOSES, MIN_SETS
from trainsync.modules.training.models import Equipment, Muscle, Progression
from trainsync.modules.training.program_snapshot import ProgramSnapshot, SnapshotExercise

_DOSES = [dose for doses in DOSES.values() for dose in doses]
MAX_SETS = max(dose.sets for dose in _DOSES)
MIN_REPS = min(dose.rep_min for dose in _DOSES)
_WIDTHS = [dose.rep_max - dose.rep_min for dose in _DOSES]
# Under a range with fewer reps to add, the double progression misses the minimum more often: in the
# simulation of ADR 0047 in 8.9 % of the sets at this width, in 25.7 % with one number for a range.
NARROWEST_RANGE, WIDEST_RANGE = min(_WIDTHS), max(_WIDTHS)
MIN_REST = min(dose.rest_seconds for dose in _DOSES)
MAX_REST = max(dose.rest_seconds for dose in _DOSES)
REST_STEP = 15
# The next two have no source but a simulation (ADR 0047): of 60 lifters with a model that asks for
# the most sets every day, the one who gained the most added 49 within a week to a program of 79
# without the first, and 21 with it. The second keeps a draft short enough to be read.
MAX_WEEKLY_RISE, RISE_WINDOW = 2, timedelta(days=7)
MAX_PLACES = 8


@dataclass(frozen=True, slots=True)
class Judged:
    firings: list[Firing]  # one per place that changes, in the order of the program
    left_out: list[LeftOutChange]  # in the order of the answer


def judge(review: Review, asked: Sequence[Asked | None]) -> Judged:
    """`review` is of the day the draft is asked for, with what is past up to that day: a set that
    last Sunday's deload took must not come back on Monday."""
    draft = _Draft(review)
    left_out = []
    for change in asked:
        code = draft.take(change)
        if code is not None:
            left_out.append(_left_out(review, change, code))
    return Judged(draft.firings(), left_out)


def offered(review: Review, planned: Planned) -> list[Lift]:
    """The exercises that can take this one's place: built-in ones for the same primary muscle in
    the same role, with equipment the program uses or none, that no day plans. None for an exercise
    of the user's own."""
    lift = review.lifts[planned.exercise.exercise_id]
    if lift.is_custom:
        return []
    ids = {p.exercise.exercise_id for p in review.planned}
    equipment = {review.lifts[i].equipment for i in ids} | {Equipment.BODYWEIGHT}
    return [
        other
        for other in review.lifts.values()
        if not other.is_custom
        and (other.primary_muscle, other.role) == (lift.primary_muscle, lift.role)
        and other.equipment in equipment
        and other.id not in ids
    ]


class _Draft:
    """The program with the changes that stand so far."""

    def __init__(self, review: Review) -> None:
        self._review = review
        self._planned = {p.address: p for p in review.planned}
        self._now = weekly_sets(review.content, review.lifts)
        self._week_ago = weekly_sets(_a_week_ago(review), review.lifts)
        self._raised, self._cut = Counter[Muscle](), Counter[Muscle]()
        self._kinds: dict[Address, set[DraftKind]] = {}
        self._places: dict[Address, SnapshotExercise] = {}
        self._from_kg: dict[Address, Decimal] = {}
        self._brought_in: set[int] = set()

    def take(self, change: Asked | None) -> LeftOutCode | None:
        """Why the change is left out; None when it stands."""
        if change is None:
            return "unreadable"
        planned = self._planned.get(Address(change.day, change.place))
        if planned is None:
            return "unknown_place"
        address, exercise = planned.address, planned.exercise
        day = self._review.content.days[address.day_index]
        if sum(e.exercise_id == exercise.exercise_id for e in day.exercises) > 1:
            return "planned_twice"
        kinds = self._kinds.get(address, set())
        if change.type in kinds or (kinds and "swap" in {change.type, *kinds}):
            return "changed_already"
        if not kinds and len(self._kinds) == MAX_PLACES:
            return "draft_full"
        fields = self._judged(planned, change)
        if not isinstance(fields, dict):
            return fields
        self._places[address] = self._places.get(address, exercise).model_copy(update=fields)
        self._kinds.setdefault(address, set()).add(change.type)
        return None

    def _judged(self, planned: Planned, change: Asked) -> LeftOutCode | dict[str, object]:
        """The fields of the planned exercise that the change sets, or why it is left out."""
        match change:
            case SetsAsked():
                return self._sets(planned, change)
            case RepsAsked():
                return self._reps(planned, change)
            case RestAsked():
                return self._rest(planned, change)
            case SwapAsked():
                return self._swap(planned, change)
            case _:  # pragma: no cover
                assert_never(change)

    def _sets(self, planned: Planned, change: SetsAsked) -> LeftOutCode | dict[str, object]:
        muscle = self._muscle(planned)
        more = change.sets - planned.exercise.sets
        if more == 0:
            return "no_change"
        if not MIN_SETS <= change.sets <= MAX_SETS:
            return "sets_out_of_range"
        if more < 0:
            if self._now[muscle] - self._cut[muscle] + more < MIN_WEEKLY_SETS:
                return "weekly_sets_below"
            self._cut[muscle] -= more
            return {"sets": change.sets}
        raised = self._now[muscle] + self._raised[muscle] + more
        if raised > MAX_WEEKLY_SETS:
            return "weekly_sets_above"
        if raised > self._week_ago[muscle] + MAX_WEEKLY_RISE:
            return "weekly_rise"
        if more_sets_held_back(self._review, muscle):
            return "held_back"
        self._raised[muscle] += more
        return {"sets": change.sets}

    def _reps(self, planned: Planned, change: RepsAsked) -> LeftOutCode | dict[str, object]:
        """A range that goes up, at either end, comes with the weight for it, as a stalled lift's
        does: with the old weight the next session would miss the new minimum."""
        exercise, low, high = planned.exercise, change.rep_min, change.rep_max
        if (low, high) == (exercise.rep_min, exercise.rep_max):
            return "no_change"
        highest = highest_range(self._review, planned)
        if low < MIN_REPS or high > highest:
            return "reps_out_of_range"
        if not NARROWEST_RANGE <= high - low <= WIDEST_RANGE:
            return "reps_out_of_range"
        fields: dict[str, object] = {"rep_min": low, "rep_max": high}
        if low <= exercise.rep_min and high <= exercise.rep_max:
            return fields
        exposures = at_place(self._review, planned)
        if not exposures:
            return "no_recent_session" if exercise.start_weight_kg else fields
        latest = exposures[-1]
        if exercise.progression is Progression.DOUBLE:
            to_kg = start_weight(weight_for(high, latest), exercise)
            if to_kg is not None and to_kg < latest.load:
                self._from_kg[planned.address] = latest.load
                fields["start_weight_kg"] = to_kg
        return fields

    def _rest(self, planned: Planned, change: RestAsked) -> LeftOutCode | dict[str, object]:
        if change.rest_seconds == planned.exercise.rest_seconds:
            return "no_change"
        if not MIN_REST <= change.rest_seconds <= MAX_REST or change.rest_seconds % REST_STEP:
            return "rest_out_of_range"
        return {"rest_seconds": change.rest_seconds}

    def _swap(self, planned: Planned, change: SwapAsked) -> LeftOutCode | dict[str, object]:
        """The dose stays, without a start weight: the old one is another exercise's."""
        if change.exercise_id == planned.exercise.exercise_id:
            return "no_change"
        others = {lift.id for lift in offered(self._review, planned)} - self._brought_in
        if change.exercise_id not in others:
            return "exercise_not_offered"
        self._brought_in.add(change.exercise_id)
        return {"exercise_id": change.exercise_id, "start_weight_kg": None}

    def firings(self) -> list[Firing]:
        found = []
        for address, exercise in sorted(self._places.items()):
            planned = self._planned[address]
            muscle = self._muscle(planned)
            reason = LlmDraftReason(
                rule="llm_draft",
                atomic=True,
                exercise_id=planned.exercise.exercise_id,
                muscle=muscle,
                weekly_sets_before=self._now[muscle],
                weekly_sets_after=self._now[muscle] + self._raised[muscle] - self._cut[muscle],
                from_kg=self._from_kg.get(address),
            )
            firing = at_places(self._review, reason, {address: exercise})
            if firing is not None:  # it never is: each change that stands is one
                found.append(firing)
        return found

    def _muscle(self, planned: Planned) -> Muscle:
        return self._review.lifts[planned.exercise.exercise_id].primary_muscle


def _a_week_ago(review: Review) -> ProgramSnapshot:
    """The program as it was planned seven days before, or as it began when it is younger."""
    day = review.review_date - RISE_WINDOW
    in_force = [version for version in review.versions if version.written_on <= day]
    return (in_force[-1] if in_force else review.versions[0]).content


def _left_out(review: Review, change: Asked | None, code: LeftOutCode) -> LeftOutChange:
    if change is None:
        return LeftOutChange(code=code)
    if code == "unknown_place":
        return LeftOutChange(type=change.type, code=code)
    planned = review.content.days[change.day].exercises[change.place]
    return LeftOutChange(
        type=change.type,
        day_index=change.day,
        position=change.place,
        exercise_name=review.lifts[planned.exercise_id].name,
        code=code,
    )
