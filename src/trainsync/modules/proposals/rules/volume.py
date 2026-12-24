"""`volume_rebalance`: a muscle whose planned weekly sets lie outside 6 to 24 gets one set more, or
one less, on an accessory (P9.5, ADR 0045). Pure.

A week trains each day of the program once, and a set counts for the exercise's primary muscle. The
change is one set per muscle and review, so a muscle far off its bound takes several. The rule
looks at the program alone, which says the same every Sunday, so what the last three reviews said
holds it back: the user's no, a volume cut, a low adherence, and a deload that is not over.
"""

from collections import Counter
from collections.abc import Mapping, Sequence

from trainsync.modules.proposals.changes import VolumeRebalanceReason
from trainsync.modules.proposals.rules.past import balance_declined, sets_off
from trainsync.modules.proposals.rules.values import Firing, Lift, Planned, Review, at_places
from trainsync.modules.training.generator import Role
from trainsync.modules.training.models import Muscle
from trainsync.modules.training.program_diff import SetsChanged
from trainsync.modules.training.program_snapshot import ProgramSnapshot

MIN_WEEKLY_SETS, MAX_WEEKLY_SETS = 6, 24


def volume_rebalance(review: Review, fired: Sequence[Firing]) -> list[Firing]:
    """Nothing beside a volume cut, and nothing for a muscle whose sets another rule changes: one
    proposal does not take sets away and add them."""
    if any(firing.reason.rule == "goal_volume_cut" for firing in fired):
        return []
    weekly = weekly_sets(review.content, review.lifts)
    changed = {
        review.lifts[change.exercise_id].primary_muscle
        for firing in fired
        for change in firing.changes
        if isinstance(change, SetsChanged)
    }
    taken = {address for firing in fired for address in firing.addresses}
    accessories = [
        p
        for p in review.planned
        if p.address not in taken and review.lifts[p.exercise.exercise_id].role is Role.ACCESSORY
    ]
    found = []
    for muscle, count in weekly.items():
        own = [p for p in accessories if _muscle(review, p) is muscle]
        if (
            muscle in changed
            or not own
            or MIN_WEEKLY_SETS <= count <= MAX_WEEKLY_SETS
            or _held_back(review, muscle, count)
        ):
            continue
        firing = _one_set(review, muscle, count, own)
        if firing is not None:
            found.append(firing)
    return found


def weekly_sets(content: ProgramSnapshot, lifts: Mapping[int, Lift]) -> Counter[Muscle]:
    """The planned sets per primary muscle, in the order of the program. An exercise that is not
    among `lifts` counts for none: an older version can plan one."""
    weekly: Counter[Muscle] = Counter()
    for day in content.days:
        for exercise in day.exercises:
            if exercise.exercise_id in lifts:
                weekly[lifts[exercise.exercise_id].primary_muscle] += exercise.sets
    return weekly


def _held_back(review: Review, muscle: Muscle, count: int) -> bool:
    """By the user's no to a change of the muscle, and a set more also by `more_sets_held_back`."""
    if balance_declined(review, muscle):
        return True
    return count < MIN_WEEKLY_SETS and more_sets_held_back(review, muscle)


def more_sets_held_back(review: Review, muscle: Muscle) -> bool:
    """By a volume cut and by a low adherence, whatever became of them, and by a deload at one of
    the muscle's places: `deload_end` gives that set back."""
    return (
        review.answered("goal_volume_cut")
        or review.answered("low_adherence")
        or any(sets_off(review, p) for p in review.planned if _muscle(review, p) is muscle)
    )


def _one_set(
    review: Review, muscle: Muscle, weekly_sets: int, accessories: Sequence[Planned]
) -> Firing | None:
    """One more for the first accessory, or one less, but never the last, for the one with the
    most."""
    if weekly_sets < MIN_WEEKLY_SETS:
        bound, chosen = MIN_WEEKLY_SETS, accessories[0]
        sets = chosen.exercise.sets + 1
    else:
        bound, chosen = MAX_WEEKLY_SETS, max(accessories, key=lambda p: p.exercise.sets)
        sets = max(1, chosen.exercise.sets - 1)
    reason = VolumeRebalanceReason(
        rule="volume_rebalance", atomic=False, muscle=muscle, weekly_sets=weekly_sets, bound=bound
    )
    changed = chosen.exercise.model_copy(update={"sets": sets})
    return at_places(review, reason, {chosen.address: changed})


def _muscle(review: Review, planned: Planned) -> Muscle:
    return review.lifts[planned.exercise.exercise_id].primary_muscle
