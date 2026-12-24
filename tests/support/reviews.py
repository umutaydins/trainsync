"""What a weekly review reads, made by hand for the tests of its rules (P9.5, ADR 0045).

Every review here is of Sunday 13 December 2026. Its 28 days start on Monday 16 November, their
second half on Monday 30 November, which is also the first day of the adherence's two weeks.
The exercises are the built-in library's, with its ids.
"""

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from decimal import Decimal
from importlib import resources
from typing import Any

from trainsync.modules.proposals.apply import apply
from trainsync.modules.proposals.build import build
from trainsync.modules.proposals.changes import Reason
from trainsync.modules.proposals.rules import evaluate
from trainsync.modules.proposals.rules.values import (
    Lift,
    LoggedSet,
    Review,
    Session,
    Version,
)
from trainsync.modules.training.models import Equipment, MovementPattern, Muscle, ProgramGoal
from trainsync.modules.training.program_diff import (
    DiffEntry,
    ExerciseSwapped,
    RepRange,
    diff,
)
from trainsync.modules.training.program_schemas import ProgramIn
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
)
from trainsync.modules.training.progression import Rules

SUNDAY = date(2026, 12, 13)


def nov(day: int) -> date:
    return date(2026, 11, day)


def dec(day: int) -> date:
    return date(2026, 12, day)


def at(day: date, hour: int = 18) -> datetime:
    return datetime.combine(day, time(hour), tzinfo=UTC)


def _library() -> dict[int, Lift]:
    seed = resources.files("trainsync.modules.training").joinpath("seed_exercises.json")
    rows = json.loads(seed.read_text(encoding="utf-8"))
    return {
        number: Lift(
            id=number,
            slug=row["slug"],
            name=row["name"],
            equipment=Equipment(row["equipment"]),
            movement_pattern=MovementPattern(row["movement_pattern"]),
            primary_muscle=Muscle(row["primary_muscle"]),
        )
        for number, row in enumerate(rows, start=1)
    }


LIBRARY = _library()
ID = {lift.slug: lift.id for lift in LIBRARY.values()}


def custom(
    exercise_id: int,
    muscle: Muscle,
    equipment: Equipment = Equipment.DUMBBELL,
    pattern: MovementPattern | None = None,
) -> Lift:
    """A custom exercise, without a movement pattern unless the user gave it one."""
    slug = f"custom-{exercise_id}"
    return Lift(exercise_id, slug, "Custom", equipment, pattern, muscle, is_custom=True)


def ex(
    exercise_id: int,
    sets: int,
    rep_min: int,
    rep_max: int,
    kg: float | None = None,
    *,
    rest: int = 90,
    progression: str = "double",
) -> SnapshotExercise:
    """A planned exercise: `ex(SQUAT, 3, 5, 8, 100)` is 3 x 5-8 with a start weight of 100 kg."""
    return SnapshotExercise.model_validate(
        {
            "exercise_id": exercise_id,
            "sets": sets,
            "rep_min": rep_min,
            "rep_max": rep_max,
            "rest_seconds": rest,
            "start_weight_kg": kg,
            "progression": progression,
        }
    )


def program(
    *days: Sequence[SnapshotExercise], goal: ProgramGoal = ProgramGoal.GENERAL
) -> ProgramSnapshot:
    return ProgramSnapshot(
        format=1,
        name="Mine",
        goal=goal,
        weeks=8,
        days=tuple(
            SnapshotDay(name=f"Day {i}", weekday=None, start_time=None, exercises=tuple(day))
            for i, day in enumerate(days)
        ),
    )


def version(on: date, content: ProgramSnapshot) -> Version:
    """A version of the program, written at noon of that day."""
    return Version(written_at=at(on, 12), written_on=on, content=content)


def sets(
    exercise_id: int, kg: float, *reps: int, rpe: Sequence[float | None] = (), warmup: bool = False
) -> list[LoggedSet]:
    """The sets of one exercise at one weight; `rpe` of each, or of none."""
    rated = [*rpe, *[None] * (len(reps) - len(rpe))]
    return [
        LoggedSet(
            session=0,
            exercise_id=exercise_id,
            reps=count,
            weight_kg=Decimal(str(kg)),
            is_warmup=warmup,
            rpe=None if value is None else Decimal(str(value)),
        )
        for count, value in zip(reps, rated, strict=True)
    ]


def session(
    on: date,
    *logged: Sequence[LoggedSet],
    day: int | None = 0,
    hour: int = 18,
    ended: bool = True,
) -> Session:
    """A workout of that day, on a day of the program or on none."""
    return Session(
        started_at=at(on, hour),
        day=on,
        day_index=day,
        sets=tuple(entry for group in logged for entry in group),
        ended=ended,
    )


def review(content: ProgramSnapshot, sessions: Sequence[Session] = (), **fields: Any) -> Review:
    """A review of the program, which has not changed since 1 November."""
    given: dict[str, Any] = {
        "review_date": SUNDAY,
        "program_id": 7,
        "base_version": 1,
        "content": content,
        "versions": (version(nov(1), content),),
        "lifts": LIBRARY,
        "sessions": tuple(sessions),
        "checkins": {},
        "past": (),
        "progression": Rules(),
        **fields,
    }
    return Review(**given)


# (rule, kind of change, day, position, before, after)
Row = tuple[str, str, int, int, Any, Any]


def proposed(made: Review) -> list[Row]:
    """The changes the review ends with, each with its rule. The list is one an approval takes:
    `approval.py` compares the diff again and validates the content as the program routes do."""
    changes, reasons = build(made.content, evaluate(made))
    entries = [change.change for change in changes]
    content = apply(made.content, entries)
    assert diff(made.content, content) == entries
    ProgramIn.model_validate(content.model_dump())
    return [_row(reasons[change.reason].rule, change.change) for change in changes]


def _row(rule: str, entry: DiffEntry) -> Row:
    kind, before, after = entry.type, getattr(entry, "before", None), getattr(entry, "after", None)
    if isinstance(entry, ExerciseSwapped):
        before, after = entry.before.exercise_id, entry.after.exercise_id
    if isinstance(before, RepRange) and isinstance(after, RepRange):
        before, after = (before.rep_min, before.rep_max), (after.rep_min, after.rep_max)
    return (
        rule,
        kind,
        getattr(entry, "day_index", -1),
        getattr(entry, "position", -1),
        before,
        after,
    )


def reasons_of(made: Review) -> list[Reason]:
    return [firing.reason for firing in evaluate(made)]


def content_after(made: Review) -> ProgramSnapshot:
    """The program with everything the review proposes."""
    changes, _ = build(made.content, evaluate(made))
    return apply(made.content, [change.change for change in changes])
