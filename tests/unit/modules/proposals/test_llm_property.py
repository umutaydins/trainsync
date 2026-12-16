"""P9.7, ADR 0047: no draft holds anything the rules refuse, over 20,000 random programs, histories
and lists of changes from a fixed seed; and no part of one that a user could approve does.

The bounds are written out here from ADR 0047 and the table of its brief (docs/log/P9.7-brief.md,
section 4.3) and take nothing from the code that judges: what it calls a week's sets, a role or the
highest range is what this test doubts.
"""

import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any, get_args

from tests.support.reviews import (
    LIBRARY,
    SUNDAY,
    at,
    custom,
    ex,
    program,
    review,
    session,
    sets,
    version,
)
from trainsync.modules.proposals.apply import apply
from trainsync.modules.proposals.build import build
from trainsync.modules.proposals.changes import (
    DeloadReason,
    GoalVolumeCutReason,
    LowAdherenceReason,
    ProposedChange,
    Reason,
)
from trainsync.modules.proposals.llm.bounds import judge
from trainsync.modules.proposals.llm.changes import read
from trainsync.modules.proposals.llm.schemas import LeftOutCode
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules.values import PastProposal, Review, Session
from trainsync.modules.training.models import Equipment, MovementPattern, Muscle, ProgramGoal
from trainsync.modules.training.program_diff import (
    DiffEntry,
    ExerciseSwapped,
    RepsChanged,
    RestChanged,
    SetsChanged,
    WeightChanged,
    diff,
)
from trainsync.modules.training.program_schemas import ProgramIn
from trainsync.modules.training.program_snapshot import ProgramSnapshot, SnapshotExercise

D = Decimal
CASES = 20_000
PARTS = 3  # random parts of each draft, beside the whole
COMPOUND = {
    "squat",
    "hinge",
    "lunge",
    "horizontal_push",
    "vertical_push",
    "horizontal_pull",
    "vertical_pull",
}
OWN = {
    900: custom(900, Muscle.CHEST),
    901: custom(901, Muscle.BACK, Equipment.CABLE),
    902: custom(902, Muscle.CHEST, Equipment.BARBELL, MovementPattern.HORIZONTAL_PUSH),
    903: custom(903, Muscle.BICEPS, Equipment.BODYWEIGHT, MovementPattern.BICEPS),
}
LIFTS = {**LIBRARY, **OWN}
IDS = list(LIFTS)
WEEK_AGO = SUNDAY - timedelta(days=7)


@dataclass(frozen=True)
class Case:
    review: Review
    entries: list[object]


# ---------------------------------------------------------------- the bounds, from ADR 0047


def _muscle(exercise: SnapshotExercise) -> Muscle:
    return LIFTS[exercise.exercise_id].primary_muscle


def _role(exercise_id: int) -> str | None:
    pattern = LIFTS[exercise_id].movement_pattern
    if pattern is None:
        return None
    return "compound" if pattern.value in COMPOUND else "accessory"


def _week(content: ProgramSnapshot) -> Counter[Muscle]:
    return Counter(_muscle(e) for day in content.days for e in day.exercises for _ in range(e.sets))


def _a_week_ago(made: Review) -> Counter[Muscle]:
    """Of the version in force seven days before, else of the first there was."""
    in_force = [v for v in made.versions if v.written_on <= WEEK_AGO] or [made.versions[0]]
    return _week(in_force[-1].content)


def _highest(made: Review, exercise_id: int) -> int:
    """Three past the generator's dose for the goal and the role, and never past 15."""
    if made.content.goal is not ProgramGoal.STRENGTH or _role(exercise_id) is None:
        return 15
    return 9 if _role(exercise_id) == "compound" else 13


def _trained_there(made: Review, day: int, exercise_id: int) -> list[Session]:
    """The workouts of the place: those of its day, or any when no other day plans the exercise."""
    days = [
        n
        for n, d in enumerate(made.content.days)
        for e in d.exercises
        if e.exercise_id == exercise_id
    ]
    return [
        s
        for s in made.sessions
        if (s.ended or s.day < SUNDAY)
        and (len(days) == 1 or s.day_index == day)
        and any(e.exercise_id == exercise_id and e.reps >= 1 for e in s.sets)
    ]


def _weight_for(rep_max: int, last: Session, exercise_id: int) -> Decimal:
    """Epley from the heaviest set with a rep, at most 12 reps of it counted, down to 1.25 kg and
    not above that set's own weight."""
    kg, done = max(
        (e.weight_kg, e.reps) for e in last.sets if e.exercise_id == exercise_id and e.reps
    )
    done = min(done, 12)
    best = (
        kg if done == 1 else (kg * (1 + D(done) / 30)).quantize(D("0.01"), rounding="ROUND_HALF_UP")
    )
    given = min(best / (1 + D(rep_max) / 30), kg)
    return (given / D("1.25")).to_integral_value(rounding=ROUND_FLOOR) * D("1.25")


def _held_back(made: Review, muscle: Muscle) -> bool:
    for past in made.past:
        if any(reason.rule in ("goal_volume_cut", "low_adherence") for reason in past.reasons):
            return True
        for index in past.applied:
            took = past.changes[index].change
            assert isinstance(took, SetsChanged)
            if LIFTS[took.exercise_id].primary_muscle is muscle and any(
                (e.exercise_id, e.sets) == (took.exercise_id, took.after)
                for e in made.content.days[took.day_index].exercises
            ):
                return True
    return False


def _place(entry: DiffEntry) -> tuple[int, int]:
    """A draft has no other kind of change than these."""
    assert isinstance(
        entry, SetsChanged | RepsChanged | RestChanged | WeightChanged | ExerciseSwapped
    )
    return entry.day_index, entry.position


def _check_week(made: Review, after: ProgramSnapshot) -> None:
    base, now, ago = _week(made.content), _week(after), _a_week_ago(made)
    for muscle in base | now:
        assert min(6, base[muscle]) <= now[muscle] <= max(24, base[muscle])
        assert now[muscle] <= max(base[muscle], ago[muscle] + 2)


def _check_place(made: Review, day: int, place: int, entries: Sequence[DiffEntry]) -> None:
    """One place as the user would approve it: all of its changes."""
    before = made.content.days[day].exercises[place]
    kinds = {type(entry) for entry in entries}
    assert len(kinds) == len(entries)
    raised = False
    for entry in entries:
        match entry:
            case SetsChanged():
                assert 1 <= entry.after <= 5
                assert entry.after < entry.before or not _held_back(made, _muscle(before))
            case RepsChanged():
                low, high = entry.after.rep_min, entry.after.rep_max
                assert 3 <= low <= high <= _highest(made, before.exercise_id)
                assert 3 <= high - low <= 5
                raised = low > entry.before.rep_min or high > entry.before.rep_max
            case RestChanged():
                assert 60 <= entry.after <= 180
                assert entry.after % 15 == 0
            case WeightChanged():
                assert RepsChanged in kinds
            case ExerciseSwapped():
                assert kinds == {ExerciseSwapped}
                _check_swap(made, entry)
            case _:
                raise AssertionError(entry.type)
    trained = _trained_there(made, day, before.exercise_id)
    if raised:
        assert trained or not before.start_weight_kg
    given = [entry.after for entry in entries if isinstance(entry, WeightChanged)]
    if not raised or not trained or before.progression.value != "double":
        assert given == []
        return
    load = max(e.weight_kg for e in trained[-1].sets if e.exercise_id == before.exercise_id)
    high = next(entry.after.rep_max for entry in entries if isinstance(entry, RepsChanged))
    fitting = _weight_for(high, trained[-1], before.exercise_id)
    if fitting == before.start_weight_kg:  # it would be no change
        fitting -= D("1.25")
    assert given == ([fitting] if 0 < fitting < load else [])


def _check_swap(made: Review, entry: ExerciseSwapped) -> None:
    planned = {e.exercise_id for day in made.content.days for e in day.exercises}
    out, into = LIFTS[entry.before.exercise_id], LIFTS[entry.after.exercise_id]
    assert into.id not in OWN
    assert out.id not in OWN
    assert into.id not in planned
    assert into.primary_muscle is out.primary_muscle
    assert _role(into.id) == _role(out.id)
    assert into.equipment in {LIFTS[i].equipment for i in planned} | {Equipment.BODYWEIGHT}
    same = {"exercise_id": into.id, "start_weight_kg": None}
    assert entry.after == entry.before.model_copy(update=same)


# ---------------------------------------------------------------- the cases


def _exercise(r: random.Random) -> SnapshotExercise:
    low = r.choice([1, 3, 3, 5, 5, 6, 8, 8, 10, 12, 20])
    return ex(
        r.choice(IDS),
        r.choice([1, 2, 3, 3, 4, 5, 6, 8, 10]),
        low,
        low + r.randint(0, 10),
        r.choice([None, 0, 20, 60, 71.25, 100.25]),
        rest=r.choice([0, 45, 60, 90, 120, 300, 900]),
        progression=r.choice(["double", "double", "none"]),
    )


def _program(r: random.Random, goal: ProgramGoal) -> ProgramSnapshot:
    days = [[_exercise(r) for _ in range(r.randint(0, 7))] for _ in range(r.randint(1, 5))]
    if days[0] and r.random() < 0.2:
        days[0].append(days[0][0])  # one day plans an exercise twice
    return program(*days, goal=goal)


def _sessions(r: random.Random, content: ProgramSnapshot) -> list[Session]:
    found = []
    for _ in range(r.randint(0, 10)):
        day = r.randrange(len(content.days))
        logged = [
            sets(
                e.exercise_id,
                r.choice([0, 1.25, 20, 62.5, 83.91, 500]),
                *r.choices(range(16), k=r.randint(1, 5)),
            )
            for e in content.days[day].exercises
            if r.random() < 0.7
        ]
        on = SUNDAY - timedelta(days=r.randint(0, 27))
        followed = None if r.random() < 0.1 else day
        found.append(session(on, *logged, day=followed, ended=r.random() < 0.9))
    return sorted(found, key=lambda s: s.started_at)


def _past(r: random.Random, content: ProgramSnapshot) -> tuple[PastProposal, ...]:
    """A volume cut, a low adherence, or a deload that took a set of one exercise; or none."""
    kind = r.random()
    if kind > 0.3:
        return ()
    changes: list[ProposedChange] = []
    reason: Reason
    if kind < 0.05:
        reason = GoalVolumeCutReason.model_construct(rule="goal_volume_cut")
    elif kind < 0.1:
        reason = LowAdherenceReason.model_construct(rule="low_adherence")
    else:
        reason = DeloadReason.model_construct(rule="deload")
        places = [
            (d, p, e) for d, day in enumerate(content.days) for p, e in enumerate(day.exercises)
        ]
        if not places:
            return ()
        day_index, position, exercise = r.choice(places)
        after = exercise.sets if r.random() < 0.8 else exercise.sets - 1
        took = SetsChanged(
            type="sets_changed",
            day_index=day_index,
            position=position,
            exercise_id=exercise.exercise_id,
            before=after + 1,
            after=after,
        )
        changes.append(ProposedChange(change=took, reason=0, minor=False))
    applied = frozenset(range(len(changes))) if r.random() < 0.8 else frozenset[int]()
    status = ProposalStatus.APPROVED if applied else ProposalStatus.REJECTED
    return (PastProposal(9, status, at(WEEK_AGO, 21), tuple(changes), (reason,), applied),)


def _entry(r: random.Random, content: ProgramSnapshot) -> object:
    """Mostly one of the four kinds at a place there is, with a value near the bounds; else a place
    or a value there is not, or no change at all."""
    day = r.randint(-1, len(content.days)) if r.random() < 0.1 else r.randrange(len(content.days))
    there = len(content.days[day].exercises) if 0 <= day < len(content.days) else 3
    place = r.randrange(there) if there and r.random() < 0.95 else r.choice([-1, there, 10**30])
    low = r.randint(2, 13)
    others = [*IDS, 0, -3, 10**15]
    if 0 <= day < len(content.days) and 0 <= place < there and r.random() < 0.8:
        muscle = _muscle(content.days[day].exercises[place])
        others = [i for i in IDS if LIFTS[i].primary_muscle is muscle]
    values: dict[str, dict[str, Any]] = {
        "sets": {"sets": r.choice([0, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 10**9, -(10**40)])},
        "reps": {"rep_min": low, "rep_max": low + r.choice([-1, 0, 2, 3, 4, 4, 5, 6])},
        "rest": {"rest_seconds": r.choice([45, 60, 75, 90, 100, 120, 180, 195, 10**20])},
        "swap": {"exercise_id": r.choice(others)},
    }
    kind = r.choice(list(values))
    entry = {"type": kind, "day": day, "place": place, **values[kind]}
    if r.random() < 0.03:
        return r.choice([None, "sets", [], 7.5, {**entry, "weight": 500}, {**entry, "day": "0"}])
    return entry


def _case(r: random.Random) -> Case:
    goal = r.choice(list(ProgramGoal))
    content = _program(r, goal)
    versions = [version(date(2026, 11, 1), content if r.random() < 0.6 else _program(r, goal))]
    edited = SUNDAY - timedelta(days=r.randint(0, 12))
    versions.append(version(edited, content))
    made = review(
        content,
        _sessions(r, content),
        lifts=LIFTS,
        versions=tuple(versions),
        past=_past(r, content),
    )
    return Case(made, [_entry(r, content) for _ in range(r.randint(0, 25))])


# ---------------------------------------------------------------- the test


def test_no_part_of_a_draft_holds_what_the_rules_refuse() -> None:
    r = random.Random(20261216)
    left_out: Counter[str] = Counter()
    standing: Counter[str] = Counter()
    for _ in range(CASES):
        case = _case(r)
        made = case.review
        judged = judge(made, read(case.entries))
        changes, reasons = build(made.content, judged.firings)
        left_out.update(change.code for change in judged.left_out)
        standing.update(change.change.type for change in changes)
        kinds = [c for c in changes if not isinstance(c.change, WeightChanged)]
        assert len(kinds) + len(judged.left_out) == len(case.entries)
        assert len(reasons) <= 8
        places: dict[int, list[DiffEntry]] = {}
        for change in changes:
            places.setdefault(change.reason, []).append(change.change)
        for entries in places.values():
            [at_one] = {_place(entry) for entry in entries}
            _check_place(made, *at_one, entries)
        parts = [set(places), *({n for n in places if r.random() < 0.5} for _ in range(PARTS))]
        for part in parts:
            chosen = [c.change for c in changes if c.reason in part]
            after = apply(made.content, chosen)
            assert diff(made.content, after) == chosen  # what an approval asks
            into = [e.after.exercise_id for e in chosen if isinstance(e, ExerciseSwapped)]
            assert len(into) == len(set(into))
            ProgramIn.model_validate(after.model_dump())
            _check_week(made, after)
    # Every code and every kind came up, each often enough to mean something.
    assert set(left_out) == set(get_args(LeftOutCode))
    assert min(left_out.values()) > 100, left_out
    assert min(standing.values()) > 1000, standing
