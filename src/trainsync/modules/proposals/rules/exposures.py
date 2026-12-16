"""The sessions of an exercise, as the rules judge them (P9.5, ADR 0045). Pure.

An exposure is a workout with at least one working set of the exercise that has a rep; no warm-up
is one. Its working sets of 0 reps are sets of it too, as the progression counts them (P9.6). A
workout still under way is none (`Review.finished`). The rules that answer one planned exercise look
at the exposures of its own place in the program, and only at those since its rep range and start
weight last changed: sets of 5 are no misses of a range of 8, a heavy and a light day of one lift
are two histories, and an approved weight or rep range is not proposed again from the same sessions.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple

from trainsync.modules.proposals.rules.values import LoggedSet, Planned, Review, Session, Version
from trainsync.modules.training.math import E1RM_MAX_REPS, best_e1rm


class BestSet(NamedTuple):
    weight_kg: Decimal
    reps: int


@dataclass(frozen=True, slots=True)
class Exposure:
    started_at: datetime
    day: date
    sets: tuple[LoggedSet, ...]  # the working sets of one exercise, at least one with a rep

    @property
    def load(self) -> Decimal:
        """The top weight, also when no rep was done with it."""
        return max(s.weight_kg for s in self.sets)

    @property
    def reps(self) -> tuple[int, ...]:
        return tuple(s.reps for s in self.sets)

    @property
    def best(self) -> BestSet:
        """The most reps at the heaviest weight that has one: the top weight, or a lighter one when
        every set at the top weight was missed."""
        return max(BestSet(s.weight_kg, s.reps) for s in self.sets if s.reps >= 1)

    @property
    def e1rm(self) -> Decimal | None:
        """The best e1RM of the sets. None when the best set went past the 12 reps an e1RM is
        computed for: what is left would read as a worse session than it was."""
        return None if self.best.reps > E1RM_MAX_REPS else best_e1rm(self.sets)


def of_exercise(sessions: Sequence[Session], exercise_id: int) -> list[Exposure]:
    """Every exposure of the exercise, wherever it was trained, in the order of the sessions."""
    found = []
    for session in sessions:
        worked = tuple(s for s in session.sets if s.exercise_id == exercise_id and not s.is_warmup)
        if any(s.reps >= 1 for s in worked):
            found.append(Exposure(session.started_at, session.day, worked))
    return found


def at_place(review: Review, planned: Planned) -> list[Exposure]:
    """The exposures that followed this place of the program, oldest first: those on its day, and,
    when the program plans the exercise nowhere else, those of any workout. None when its day
    plans the exercise twice: nothing says which sets belong to which."""
    exercise_id, day_index = planned.exercise.exercise_id, planned.address.day_index
    days = [p.address.day_index for p in review.planned if p.exercise.exercise_id == exercise_id]
    if days.count(day_index) > 1:
        return []
    followed = [s for s in review.finished if len(days) == 1 or s.day_index == day_index]
    return of_exercise(followed, exercise_id)


def judged(review: Review, planned: Planned) -> list[Exposure]:
    """The place's exposures since its rep range and start weight last changed, oldest first."""
    since = _unchanged_since(review.versions, planned)
    return [exposure for exposure in at_place(review, planned) if exposure.started_at > since]


def _unchanged_since(versions: Sequence[Version], planned: Planned) -> datetime:
    """When the version was written that gave the place the rep range and start weight it has."""
    since = versions[-1].written_at
    for version in reversed(versions):
        if _dose(version, planned) != _dose(versions[-1], planned):
            break
        since = version.written_at
    return since


def _dose(version: Version, planned: Planned) -> tuple[int, int, Decimal | None] | None:
    """The place's rep range and start weight in a version; None where the day does not plan the
    exercise, or plans it twice."""
    days, day_index = version.content.days, planned.address.day_index
    found = [
        (e.rep_min, e.rep_max, e.start_weight_kg)
        for e in (days[day_index].exercises if day_index < len(days) else ())
        if e.exercise_id == planned.exercise.exercise_id
    ]
    return found[0] if len(found) == 1 else None
