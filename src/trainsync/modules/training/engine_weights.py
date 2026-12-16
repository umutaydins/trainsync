"""The start weights that are the next session's weight: those a proposal changed, approved or
applied by itself, until a session has used them (P9.5, ADR 0045). Pure.

A planned exercise's start weight counts only before its first session (ADR 0018). One that a
version of the adaptive engine or the LLM layer changed is the suggestion for that place of the
program once more. It ends

- with the first session of the exercise after the version. Which sessions count for a place,
  when two days plan the exercise, is `WorkoutRepository.last_trained`'s to say;
- with a later version that changes the exercise or the start weight at that place.

A place is a day and the occurrence of an exercise in it, the pairing of `program_diff`. The weight
of an exercise that a version put in or swapped in never counts: it may have been lifted before, at
another weight.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from itertools import pairwise
from typing import NamedTuple

from trainsync.modules.training.models import ChangeSource, ProgramVersion
from trainsync.modules.training.program_diff import WeightChanged, diff
from trainsync.modules.training.program_snapshot import ProgramSnapshot

# Who writes a version from an approved proposal, or from one applied by itself.
PROPOSING = (ChangeSource.ENGINE, ChangeSource.LLM)


class Place(NamedTuple):
    """An exercise's place in a day: the k-th time (from 0) that the day plans it."""

    exercise_id: int
    occurrence: int


def places(exercise_ids: Iterable[int]) -> list[Place]:
    """The places of a day's exercises, given in their order."""
    seen: Counter[int] = Counter()
    found = []
    for exercise_id in exercise_ids:
        found.append(Place(exercise_id, seen[exercise_id]))
        seen[exercise_id] += 1
    return found


def engine_weights(
    versions: Sequence[ProgramVersion], day_index: int, trained: Mapping[int, datetime]
) -> dict[Place, Decimal]:
    """The places of the day that wait for an engine's weight. `versions`: consecutive versions of
    the program, oldest first, to the current one; each is compared with the one before it.
    `trained`: when each exercise was last trained there, missing when it never was."""
    waiting: dict[Place, tuple[Decimal, datetime]] = {}
    contents = [(v, ProgramSnapshot.model_validate(v.snapshot)) for v in versions]
    for (_, before), (version, after) in pairwise(contents):
        day = after.days[day_index].exercises if day_index < len(after.days) else ()
        here = places(e.exercise_id for e in day)
        waiting = {place: found for place, found in waiting.items() if place in here}
        for change in diff(before, after):
            if not isinstance(change, WeightChanged) or change.day_index != day_index:
                continue
            waiting.pop(here[change.position], None)
            if version.change_source in PROPOSING and change.after is not None:
                waiting[here[change.position]] = (change.after, version.created_at)
    return {
        place: weight
        for place, (weight, written_at) in waiting.items()
        if place.exercise_id not in trained or trained[place.exercise_id] <= written_at
    }
