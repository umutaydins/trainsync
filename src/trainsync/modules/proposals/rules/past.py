"""What became of the proposals of the last three reviews, as a later review reads it (P9.5,
ADR 0045). Pure.

A set a deload took is off until a proposal or the user gives it back, a change the user said no to
is left alone for a while, and an exercise a swap took out does not come back by another one.
Whether a rule fired before at all is `Review.answered`.
"""

from trainsync.modules.proposals.changes import (
    DeloadEndReason,
    OverperformanceReason,
    StalledLiftReason,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules.values import PastProposal, Planned, Review
from trainsync.modules.training.models import Muscle
from trainsync.modules.training.program_diff import ExerciseSwapped, SetsChanged

# The proposals the user answered: one that expired says nothing.
ANSWERED = (ProposalStatus.APPROVED, ProposalStatus.REJECTED)


def sets_off(review: Review, planned: Planned) -> list[tuple[PastProposal, SetsChanged]]:
    """The deloads whose set is still off at this place: the sets are as the deload left them."""
    return [
        (past, fewer)
        for past in review.past
        if (fewer := _set_taken(past, planned)) is not None and fewer.after == planned.exercise.sets
    ]


def _set_taken(past: PastProposal, planned: Planned) -> SetsChanged | None:
    """The change with which a deload of that proposal took a set here, if it was applied."""
    for index, change in enumerate(past.changes):
        if (
            index in past.applied
            and past.reasons[change.reason].rule == "deload"
            and isinstance(change.change, SetsChanged)
            and _is_at(change.change, planned)
        ):
            return change.change
    return None


def _is_at(change: SetsChanged, planned: Planned) -> bool:
    """The exercise and its day: its position may have moved since. A day that plans an exercise
    twice is judged by no rule here."""
    return (change.day_index, change.exercise_id) == (
        planned.address.day_index,
        planned.exercise.exercise_id,
    )


def end_answered(review: Review, deload_id: int, fewer: SetsChanged) -> bool:
    """The user approved or rejected a proposal that gave this place its set back. An approval
    that left the change out is a no too; one that took it is done, whatever the sets are now."""
    return any(
        isinstance(reason := past.reasons[change.reason], DeloadEndReason)
        and reason.proposal_id == deload_id
        and isinstance(change.change, SetsChanged)
        and (change.change.day_index, change.change.exercise_id)
        == (fewer.day_index, fewer.exercise_id)
        for past in review.past
        if past.status in ANSWERED
        for change in past.changes
    )


def balance_declined(review: Review, muscle: Muscle) -> bool:
    """The user rejected a `volume_rebalance` of the muscle, or approved the proposal without it."""
    return any(
        isinstance(reason := past.reasons[change.reason], VolumeRebalanceReason)
        and reason.muscle is muscle
        and index not in past.applied
        for past in review.past
        if past.status in ANSWERED
        for index, change in enumerate(past.changes)
    )


def place_declined(
    review: Review,
    planned: Planned,
    rule: type[StalledLiftReason] | type[OverperformanceReason],
) -> bool:
    """The user said no to the rule for this exercise on this day: they rejected the proposal, or
    approved it without any of the firing's changes."""
    return any(
        isinstance(reason, rule)
        and reason.exercise_id == planned.exercise.exercise_id
        and _day_of(past, number) == planned.address.day_index
        and not any(past.changes[index].reason == number for index in past.applied)
        for past in review.past
        if past.status in ANSWERED
        for number, reason in enumerate(past.reasons)
    )


def _day_of(past: PastProposal, number: int) -> int | None:
    """The day of a firing that changed one planned exercise, which all its changes name."""
    days = (getattr(c.change, "day_index", None) for c in past.changes if c.reason == number)
    return next(days, None)


def swapped_out(review: Review) -> set[int]:
    """The exercises that a swap the user took replaced with another, on any day."""
    return {
        swap.before.exercise_id
        for past in review.past
        for index in past.applied
        if isinstance(swap := past.changes[index].change, ExerciseSwapped)
    }
