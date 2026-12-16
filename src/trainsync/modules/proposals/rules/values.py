"""What the rules of the weekly review read, and what one that fires gives back (P9.5, ADR 0045).

Plain values of one user as of one Sunday: `inputs.py` reads them from the database, nothing in
this package does. A day is a local day of the user's, a weight is in kilograms.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple

from trainsync.modules.checkin.models import CheckinStatus
from trainsync.modules.proposals.changes import ProposedChange, Reason
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.training.generator import LibraryExercise, Role
from trainsync.modules.training.generator_templates import TEMPLATES
from trainsync.modules.training.math import SetEntry
from trainsync.modules.training.models import Muscle
from trainsync.modules.training.program_diff import DiffEntry, diff
from trainsync.modules.training.program_snapshot import ProgramSnapshot, SnapshotExercise
from trainsync.modules.training.progression import Rules

COMPOUND_PATTERNS = frozenset(
    slot.pattern
    for days in TEMPLATES.values()
    for _, slots in days
    for slot in slots
    if slot.role is Role.COMPOUND
)


@dataclass(frozen=True, slots=True)
class Lift(LibraryExercise):
    """An exercise the user can see."""

    primary_muscle: Muscle
    is_custom: bool = False  # the user's own; it can have a movement pattern too

    @property
    def role(self) -> Role | None:
        """What the generator's templates use its movement pattern for; None without a pattern."""
        if self.movement_pattern is None:
            return None
        return Role.COMPOUND if self.movement_pattern in COMPOUND_PATTERNS else Role.ACCESSORY


@dataclass(frozen=True, slots=True)
class LoggedSet(SetEntry):
    rpe: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Session:
    """A workout of the user's with a logged set or more, from the app or from Hevy."""

    started_at: datetime
    day: date
    day_index: int | None  # the day of the program it followed; None for any other workout
    sets: tuple[LoggedSet, ...]
    ended: bool  # False while it runs, and for good when the user never ended it


@dataclass(frozen=True, slots=True)
class Version:
    """The program's content from `written_at` to the next version."""

    written_at: datetime
    written_on: date
    content: ProgramSnapshot


@dataclass(frozen=True, slots=True)
class PastProposal:
    """A proposal of an earlier review of the program."""

    id: int
    status: ProposalStatus
    decided_at: datetime | None
    changes: tuple[ProposedChange, ...]
    reasons: tuple[Reason, ...]
    applied: frozenset[int]  # the indexes of the changes that went into the program


@dataclass(frozen=True, slots=True)
class WeightGoal:
    id: int
    target_kg: Decimal


@dataclass(frozen=True, slots=True)
class StrengthGoal:
    id: int
    exercise_id: int


class Address(NamedTuple):
    """Where a planned exercise stands."""

    day_index: int
    position: int


@dataclass(frozen=True, slots=True)
class Planned:
    address: Address
    exercise: SnapshotExercise


@dataclass(frozen=True, slots=True)
class Review:
    """One review of a user's active program, or what a draft for it is judged against
    (`llm/bounds.py`)."""

    review_date: date  # a Sunday; of a draft the day it is asked for
    program_id: int
    base_version: int
    content: ProgramSnapshot
    # The version in force when the 28 days began, if there was one, and every later one, oldest
    # first: the last is the program's content.
    versions: tuple[Version, ...]
    lifts: Mapping[int, Lift]  # at least every planned exercise and every one with a pattern
    sessions: tuple[Session, ...]  # of the 28 days that end on the Sunday, oldest first
    checkins: Mapping[date, CheckinStatus]  # of the same 28 days
    # Of the program's three reviews before this one; of a draft up to its day, last Sunday's too.
    past: tuple[PastProposal, ...]
    progression: Rules
    weight_goal: WeightGoal | None = None
    trend_kg: Decimal | None = None  # on the Sunday
    strength_goal: StrengthGoal | None = None

    @property
    def planned(self) -> list[Planned]:
        return [
            Planned(Address(day_index, position), exercise)
            for day_index, day in enumerate(self.content.days)
            for position, exercise in enumerate(day.exercises)
        ]

    @property
    def finished(self) -> list[Session]:
        """The sessions without one still under way, a workout of the Sunday that has no end: with
        half its sets logged it would read as a worse one. An earlier workout without an end
        counts, its user forgot to end it."""
        return [s for s in self.sessions if s.ended or s.day < self.review_date]

    def answered(self, rule: str) -> bool:
        """A proposal of the last three reviews held a firing of the rule, whatever became of it."""
        return any(reason.rule == rule for past in self.past for reason in past.reasons)


@dataclass(frozen=True, slots=True)
class Firing:
    """A rule that fired: why, and the changes it asks for, which are entries of a diff."""

    reason: Reason
    changes: tuple[DiffEntry, ...]
    addresses: frozenset[Address] = frozenset()  # of the exercises it changes one by one


def toward(review: Review, reason: Reason, target: ProgramSnapshot) -> Firing | None:
    """The firing that makes the program `target`; None when it is that already."""
    changes = diff(review.content, target)
    return Firing(reason, tuple(changes)) if changes else None


def at_places(
    review: Review, reason: Reason, places: Mapping[Address, SnapshotExercise]
) -> Firing | None:
    """The firing that puts these exercises at their addresses; None when they stand there
    already."""
    days = tuple(
        day.model_copy(
            update={
                "exercises": tuple(
                    places.get(Address(day_index, position), exercise)
                    for position, exercise in enumerate(day.exercises)
                )
            }
        )
        for day_index, day in enumerate(review.content.days)
    )
    changes = diff(review.content, review.content.model_copy(update={"days": days}))
    return Firing(reason, tuple(changes), frozenset(places)) if changes else None
