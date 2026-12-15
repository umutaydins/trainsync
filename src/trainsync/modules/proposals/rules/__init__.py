"""The eight rules of the weekly review and their order (P9.5, ADR 0045): pure functions over the
plain values of `values.py`, each with a stable id, the `rule` of its reason.

`low_adherence` and `template_switch` change the whole program, so one that fires stands alone. Of
the others, the first that fires on a planned exercise has it, and a later one leaves it out: two
rules never change one exercise in one week.
"""

from collections.abc import Callable, Sequence

from trainsync.modules.proposals.rules.adherence import low_adherence
from trainsync.modules.proposals.rules.exercises import (
    deload,
    deload_end,
    overperformance,
    stalled_lift,
)
from trainsync.modules.proposals.rules.goals import goal_volume_cut, template_switch
from trainsync.modules.proposals.rules.values import Firing, Planned, Review
from trainsync.modules.proposals.rules.volume import volume_rebalance

ALONE: tuple[Callable[[Review], Firing | None], ...] = (low_adherence, template_switch)
# The rest are given what fired before them.
PER_EXERCISE: tuple[Callable[[Review, Planned, Sequence[Firing]], Firing | None], ...] = (
    deload_end,
    deload,
    stalled_lift,
    overperformance,
)
PER_PROGRAM: tuple[Callable[[Review, Sequence[Firing]], list[Firing]], ...] = (
    goal_volume_cut,
    volume_rebalance,
)


def evaluate(review: Review) -> list[Firing]:
    """What the review finds, in the order of the rules, then of the program."""
    for stands_alone in ALONE:
        alone = stands_alone(review)
        if alone is not None:
            return [alone]
    fired: list[Firing] = []
    for for_exercise in PER_EXERCISE:
        for planned in review.planned:
            if any(planned.address in firing.addresses for firing in fired):
                continue
            firing = for_exercise(review, planned, fired)
            if firing is not None:
                fired.append(firing)
    for for_program in PER_PROGRAM:
        fired.extend(for_program(review, fired))
    return fired
