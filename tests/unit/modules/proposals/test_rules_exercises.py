"""P9.5, ADR 0045: the four rules that judge one planned exercise by its own sessions: `deload_end`,
`deload`, `stalled_lift` and `overperformance`. Pure; the review is of Sunday 13 December 2026.
Sets of 0 reps: P9.6, scope item 6.

Each case runs the whole of `evaluate`, so what it expects is what a user would be shown: a rule of
higher precedence that took the exercise first would show here. An e1RM is Epley's,
`weight x (1 + reps / 30)`.
"""

from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal
from random import Random
from typing import Any

import pytest

from tests.support.reviews import (
    ID,
    LIBRARY,
    SUNDAY,
    at,
    content_after,
    custom,
    dec,
    ex,
    nov,
    program,
    proposed,
    reasons_of,
    review,
    session,
    sets,
    version,
)
from trainsync.modules.proposals.changes import (
    DeloadEndReason,
    DeloadReason,
    OverperformanceReason,
    ProposedChange,
    Reason,
    StalledLiftReason,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules.values import PastProposal, Session
from trainsync.modules.training.models import Muscle, ProgramGoal
from trainsync.modules.training.program_diff import ExerciseSwapped, SetsChanged, WeightChanged
from trainsync.modules.training.program_snapshot import ProgramSnapshot, SnapshotExercise
from trainsync.modules.training.progression import Action, Rules, Suggestion, suggest

D = Decimal
SQUAT, FRONT_SQUAT, LEG_PRESS = ID["back-squat"], ID["front-squat"], ID["leg-press"]
BENCH, INCLINE, PULL_UP = ID["bench-press"], ID["incline-bench-press"], ID["pull-up"]
CURL, HAMMER, BARBELL_CURL = ID["dumbbell-curl"], ID["hammer-curl"], ID["barbell-curl"]
LATERAL, HIP_THRUST = ID["lateral-raise"], ID["hip-thrust"]
MON, TUE, THU, SAT = dec(7), dec(8), dec(10), dec(12)
APPROVED, REJECTED = ProposalStatus.APPROVED, ProposalStatus.REJECTED


def squat(kg: float | None = 80, count: int = 3, reps: tuple[int, int] = (5, 8)) -> ProgramSnapshot:
    """One day with the squat alone: nothing but its own sessions can fire on it."""
    return program([ex(SQUAT, count, *reps, kg)])


def two(first: Sequence[int], second: Sequence[int], kg: float = 100) -> list[Session]:
    """Squats on Monday and Thursday at one weight."""
    return [session(MON, sets(SQUAT, kg, *first)), session(THU, sets(SQUAT, kg, *second))]


# ---------------------------------------------------------------- deload


def test_two_sessions_below_the_minimum_deload() -> None:
    """3 x 5-8 at 100 kg with a set of 4 in each of the two sessions: 100 x 0.9 = 90.00, a multiple
    of 1.25, and one set less. The e1RMs are 100 x (1 + 6/30) = 120.00 and 116.67."""
    made = review(squat(), two((6, 5, 4), (5, 5, 4)))
    assert proposed(made) == [
        ("deload", "sets_changed", 0, 0, 3, 2),
        ("deload", "weight_changed", 0, 0, D(80), D(90)),
    ]
    assert reasons_of(made) == [
        DeloadReason(
            rule="deload",
            atomic=False,
            exercise_id=SQUAT,
            trigger="missed_rep_min",
            rep_min=5,
            reps=((6, 5, 4), (5, 5, 4)),
            e1rm_kg=(D("120.00"), D("116.67")),
            average_rpe=None,
            from_kg=D(100),
            to_kg=D(90),
        )
    ]


def test_a_regression_at_a_high_rpe_deloads() -> None:
    """3 x 3-5 at 100 kg: fives (e1RM 116.67), then fours (113.33), none below 3. The RPEs add up to
    8.5 + 8.5 + 9 + 9 + 9.5 + 9.5 = 54.0 over 6 sets: 9.0, the least that counts."""
    rated = [
        session(MON, sets(SQUAT, 100, 5, 5, 5, rpe=(8.5, 8.5, 9))),
        session(THU, sets(SQUAT, 100, 4, 4, 4, rpe=(9, 9.5, 9.5))),
    ]
    made = review(squat(reps=(3, 5)), rated)
    assert proposed(made) == [
        ("deload", "sets_changed", 0, 0, 3, 2),
        ("deload", "weight_changed", 0, 0, D(80), D(90)),
    ]
    [reason] = reasons_of(made)
    assert isinstance(reason, DeloadReason)
    assert (reason.trigger, reason.average_rpe) == ("rpe", 9.0)
    assert reason.e1rm_kg == (D("116.67"), D("113.33"))


def test_the_average_is_over_the_sets_that_carry_an_rpe() -> None:
    """Two of six sets do, 9 and 9.5: their average is 9.25, not (9 + 9.5) / 6."""
    rated = [
        session(MON, sets(SQUAT, 100, 5, 5, 5, rpe=(None, None, 9))),
        session(THU, sets(SQUAT, 100, 4, 4, 4, rpe=(9.5,))),
    ]
    made = review(squat(reps=(3, 5)), rated)
    assert [r.average_rpe for r in reasons_of(made) if isinstance(r, DeloadReason)] == [9.25]


@pytest.mark.parametrize(
    ("first", "second", "rpe"),
    [
        # 53.5 / 6 = 8.92.
        pytest.param((5, 5, 5), (4, 4, 4), (8.5, 8.5, 8.5, 9, 9.5, 9.5), id="an average below 9"),
        pytest.param((5, 5, 5), (5, 5, 5), (9.5,) * 6, id="the same e1RM"),
        pytest.param((4, 4, 4), (5, 5, 5), (9.5,) * 6, id="a better e1RM"),
        pytest.param((5, 5, 5), (4, 4, 4), (None,) * 6, id="no RPE"),
    ],
)
def test_a_regression_needs_both_halves(
    first: Sequence[int], second: Sequence[int], rpe: Sequence[float | None]
) -> None:
    rated = [
        session(MON, sets(SQUAT, 100, *first, rpe=rpe[:3])),
        session(THU, sets(SQUAT, 100, *second, rpe=rpe[3:])),
    ]
    assert proposed(review(squat(reps=(3, 5)), rated)) == []


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param(two((5, 5, 5), (5, 5, 4)), id="only the last"),
        pytest.param(two((5, 5, 4), (6, 5, 5)), id="only the one before"),
        pytest.param([session(THU, sets(SQUAT, 100, 5, 5, 4))], id="one session"),
        pytest.param(
            [
                session(on, sets(SQUAT, 60, 3, warmup=True), sets(SQUAT, 100, 5, 5, 5))
                for on in (MON, THU)
            ],
            id="warm-ups",
        ),
    ],
)
def test_one_miss_is_no_deload(sessions: list[Session]) -> None:
    """Both of the last two sessions must hold a working set below the minimum."""
    assert proposed(review(squat(), sessions)) == []


def test_a_set_past_twelve_reps_at_the_top_weight_gives_no_e1rm() -> None:
    """60 kg for 12, 12, 12 (84.00), then 14, 13, 11: the 11 alone would read as 82.00, a regression
    at RPE 9.5, though the lift got better (A11)."""
    rated = [
        session(MON, sets(BENCH, 60, 12, 12, 12, rpe=(9.5, 9.5, 9.5))),
        session(THU, sets(BENCH, 60, 14, 13, 11, rpe=(9.5, 9.5, 9.5))),
    ]
    assert proposed(review(program([ex(BENCH, 3, 10, 12, 50)]), rated)) == []


@pytest.mark.parametrize(
    "exercise",
    [
        pytest.param(ex(SQUAT, 3, 5, 8, 80, progression="none"), id="no progression"),
        pytest.param(ex(PULL_UP, 3, 5, 8, None), id="no load"),
    ],
)
def test_only_a_loaded_lift_in_double_progression_is_judged(exercise: SnapshotExercise) -> None:
    kg = 0 if exercise.exercise_id == PULL_UP else 100
    missed = [session(on, sets(exercise.exercise_id, kg, 5, 5, 4)) for on in (MON, THU)]
    assert proposed(review(program([exercise]), missed)) == []


def test_a_deload_to_the_stored_start_weight_goes_one_step_lower() -> None:
    """Start weight 60, now at 67.5: 67.5 x 0.9 = 60.75, rounded down 60.00, the stored weight. It
    would make no change at all, so the deload goes to 58.75 (A1)."""
    made = review(squat(60), two((5, 5, 4), (5, 5, 4), kg=67.5))
    assert proposed(made) == [
        ("deload", "sets_changed", 0, 0, 3, 2),
        ("deload", "weight_changed", 0, 0, D(60), D("58.75")),
    ]


def test_a_deload_without_a_weight_above_zero_takes_only_the_set() -> None:
    """1.25 x 0.9 = 1.125, rounded down 0: no weight is proposed (A1)."""
    light = [session(on, sets(LATERAL, 1.25, 9, 9, 9)) for on in (MON, THU)]
    made = review(program([ex(LATERAL, 3, 10, 15, 2.5)]), light)
    assert proposed(made) == [("deload", "sets_changed", 0, 0, 3, 2)]
    assert [r.to_kg for r in reasons_of(made) if isinstance(r, DeloadReason)] == [None]


def test_a_single_set_stays() -> None:
    made = review(squat(count=1), [session(on, sets(SQUAT, 100, 4)) for on in (MON, THU)])
    assert proposed(made) == [("deload", "weight_changed", 0, 0, D(80), D(90))]


def test_a_deload_that_changes_nothing_is_none() -> None:
    """One set, and no weight above 0 to go to: nothing is left of the deload, so the next rule has
    the exercise (A16). Shoulders get 1 set a week, fewer than 6."""
    light = [session(on, sets(LATERAL, 1.25, 9)) for on in (MON, THU)]
    made = review(program([ex(LATERAL, 1, 10, 15, 2.5)]), light)
    assert proposed(made) == [("volume_rebalance", "sets_changed", 0, 0, 1, 2)]


# ---------------------------------------------------------------- which sessions count (A9)

FIVES, EIGHTS = squat(reps=(5, 5)), squat(reps=(8, 8))
MISSED = two((5, 5, 5), (5, 5, 5))  # against 8-8; no miss against 5-5
DELOADED = [
    ("deload", "sets_changed", 0, 0, 3, 2),
    ("deload", "weight_changed", 0, 0, D(80), D(90)),
]


@pytest.mark.parametrize(
    ("earlier", "changed_on", "fires"),
    [
        pytest.param(FIVES, SAT, False, id="another rep range since"),
        pytest.param(squat(70, reps=(8, 8)), SAT, False, id="another start weight since"),
        pytest.param(FIVES, TUE, False, id="one session since"),
        pytest.param(FIVES, dec(1), True, id="another rep range before"),
        pytest.param(squat(count=4, reps=(8, 8)), SAT, True, id="only other sets since"),
        pytest.param(
            program([ex(BENCH, 3, 5, 8)], [ex(SQUAT, 3, 8, 8, 80)]), SAT, False, id="moved here"
        ),
    ],
)
def test_sessions_count_from_the_last_change_of_the_place(
    earlier: ProgramSnapshot, changed_on: date, fires: bool
) -> None:
    """Sets of 5 are no misses of 8-8 when 5-5 was the plan; one set of sessions is answered once:
    an approval changes the start weight, and only sessions after it count."""
    made = review(EIGHTS, MISSED, versions=(version(nov(1), earlier), version(changed_on, EIGHTS)))
    assert proposed(made) == (DELOADED if fires else [])


def test_a_dose_that_was_changed_back_counts_from_the_change_back() -> None:
    """8-8, then 5-5 from the 1st, and 8-8 again after both sessions."""
    there_and_back = (version(nov(1), EIGHTS), version(dec(1), FIVES), version(SAT, EIGHTS))
    assert proposed(review(EIGHTS, MISSED, versions=there_and_back)) == []


def test_a_place_that_was_one_of_two_counts_from_when_it_was_the_only_one() -> None:
    """The day planned the squat twice until Saturday: the sessions before were of both places."""
    twice = program([ex(SQUAT, 3, 8, 8, 80), ex(SQUAT, 2, 8, 8, 60)])
    versions = (version(nov(1), twice), version(SAT, EIGHTS))
    assert proposed(review(EIGHTS, MISSED, versions=versions)) == []


def test_sessions_before_the_program_do_not_count() -> None:
    assert proposed(review(EIGHTS, MISSED, versions=(version(SAT, EIGHTS),))) == []


def test_a_heavy_and_a_light_day_are_judged_apart() -> None:
    """Monday 100 kg for fives (116.67), Thursday 75 kg for nines (97.50), all at RPE 9: read as one
    lift, a regression; each day has one session of its own."""
    week = program([ex(SQUAT, 3, 3, 5, 90)], [ex(SQUAT, 3, 8, 10, 60)])
    rated = [
        session(MON, sets(SQUAT, 100, 5, 5, 5, rpe=(9, 9, 9)), day=0),
        session(THU, sets(SQUAT, 75, 9, 9, 9, rpe=(9, 9, 9)), day=1),
    ]
    assert proposed(review(week, rated)) == []


@pytest.mark.parametrize(
    ("days", "day", "fires"),
    [
        pytest.param(1, None, True, id="no day, planned once"),
        pytest.param(2, None, False, id="no day, planned on two days"),
        pytest.param(2, 0, True, id="its day, planned on two days"),
    ],
)
def test_which_place_a_session_belongs_to(days: int, day: int | None, fires: bool) -> None:
    week = program(*[[ex(SQUAT, 3, 5, 8, 80)]] * days)
    missed = [session(on, sets(SQUAT, 100, 5, 5, 4), day=day) for on in (MON, THU)]
    assert proposed(review(week, missed)) == (DELOADED if fires else [])


def test_an_exercise_planned_twice_on_a_day_is_not_judged() -> None:
    """Heavy fives, then eights at less weight in one workout: nothing says which sets belong to
    which place, and the fives are below the minimum of the second."""
    day = program([ex(SQUAT, 3, 3, 5, 90), ex(SQUAT, 3, 8, 10, 60)])
    both = [session(on, sets(SQUAT, 100, 5, 5, 5), sets(SQUAT, 75, 8, 8, 8)) for on in (MON, THU)]
    assert proposed(review(day, both)) == []


@pytest.mark.parametrize(
    ("on", "ended", "fires"),
    [
        pytest.param(SUNDAY, False, False, id="the Sunday's, under way"),
        pytest.param(SUNDAY, True, True, id="the Sunday's, ended"),
        pytest.param(SAT, False, True, id="an earlier one nobody ended"),
    ],
)
def test_a_workout_under_way_is_not_judged(on: date, ended: bool, fires: bool) -> None:
    """Monday missed the minimum, and at 20:00 on Sunday one set is logged, of 4 reps: with it, two
    misses in a row (A28). A workout the user forgot to end counts."""
    sessions = [
        session(MON, sets(SQUAT, 100, 5, 5, 4)),
        session(on, sets(SQUAT, 100, 4), ended=ended),
    ]
    assert proposed(review(squat(), sessions)) == (DELOADED if fires else [])


# ---------------------------------------------------------------- sets of 0 reps


def suggested(sessions: Sequence[Session]) -> Suggestion:
    """The weight suggestion for the next session of 3 x 8-10 (ADR 0018)."""
    return suggest([s.sets for s in reversed(sessions)], 8, 10, planned_sets=3)


def test_a_set_of_0_reps_is_a_miss_as_in_the_weight_suggestion() -> None:
    """3 x 8-10 at 60 kg, twice 12, 12, 12 and a set without a rep: 60 x 0.9 = 54.00, rounded down
    to 53.75, in the review and in the suggestion. The twelves alone took the bigger step to 65."""
    failed = [session(on, sets(BENCH, 60, 12, 12, 12, 0)) for on in (MON, THU)]
    made = review(program([ex(BENCH, 3, 8, 10, 50)]), failed)
    assert proposed(made) == [
        ("deload", "sets_changed", 0, 0, 3, 2),
        ("deload", "weight_changed", 0, 0, D(50), D("53.75")),
    ]
    [reason] = reasons_of(made)
    assert isinstance(reason, DeloadReason)
    assert (reason.trigger, reason.reps) == ("missed_rep_min", ((12, 12, 12, 0),) * 2)
    assert suggested(failed) == Suggestion(Action.DELOAD, D("53.75"), D(60))


def test_two_sessions_with_a_set_of_0_reps_deload() -> None:
    """5, 5, 0 twice in 3 x 5-8: without the sets of 0 no session missed the minimum."""
    assert proposed(review(squat(), two((5, 5, 0), (5, 5, 0)))) == DELOADED


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param(two((0, 0, 0), (0, 0, 0)), id="two of them"),
        pytest.param(two((5, 5, 4), (0, 0, 0)), id="one after a miss"),
    ],
)
def test_a_session_of_sets_of_0_reps_alone_is_none(sessions: list[Session]) -> None:
    assert proposed(review(squat(), sessions)) == []


@pytest.mark.parametrize(
    ("planned", "before", "last", "after", "kg"),
    [
        # 75 x (1 + 5/30) = 87.50, for 11 reps 87.5 / (1 + 11/30) = 64.02 → 63.75.
        pytest.param((5, 8), (5, 5, 5), (5, 5), (8, 11), "63.75", id="from the 75 kg"),
        # 75 x (1 + 9/30) = 97.50, for 8 reps 97.5 / (1 + 8/30) = 76.97 → 76.25: above 75.
        pytest.param((3, 5), (4, 4, 4), (9, 3), (6, 8), "75", id="never above the 75 kg"),
    ],
)
def test_a_stall_whose_last_top_weight_was_missed_gets_a_weight(
    planned: tuple[int, int],
    before: Sequence[int],
    last: Sequence[int],
    after: tuple[int, int],
    kg: str,
) -> None:
    """80 kg for three sets in two sessions, then 80 for 0 reps and two sets at 75: a third session
    with three sets and no gain. The weight for the new range comes from the best set with a rep."""
    sessions = [
        session(MON, sets(BENCH, 80, *before)),
        session(THU, sets(BENCH, 80, *before)),
        session(SAT, sets(BENCH, 80, 0), sets(BENCH, 75, *last)),
    ]
    made = review(program([ex(BENCH, 3, *planned, 60)]), sessions)
    assert proposed(made) == [
        ("stalled_lift", "reps_changed", 0, 0, planned, after),
        ("stalled_lift", "weight_changed", 0, 0, D(60), D(kg)),
    ]
    [reason] = reasons_of(made)
    assert isinstance(reason, StalledLiftReason)
    assert (reason.weight_kg, reason.reps) == (D(80), (before, before, (0, *last)))


def test_a_missed_heavier_set_hides_no_set_past_twelve_reps() -> None:
    """60 kg for 12, 12, 12 (84.00), then 62.5 kg for 0 and 60 for 14 and 11, all at RPE 9.5: the
    best set is the 14, so the session has no e1RM. The 11 alone would read as 82.00, a regression
    (A11 of P9.5)."""
    rated = [
        session(MON, sets(BENCH, 60, 12, 12, 12, rpe=(9.5, 9.5, 9.5))),
        session(THU, sets(BENCH, 62.5, 0, rpe=(9.5,)), sets(BENCH, 60, 14, 11, rpe=(9.5, 9.5))),
    ]
    assert proposed(review(program([ex(BENCH, 3, 10, 12, 50)]), rated)) == []


def test_the_bigger_step_never_stands_beside_a_suggested_deload() -> None:
    """Random sessions of 3 x 8-10, each with a set that has a rep: a session of sets of 0 alone is
    none to the review and a miss to the suggestion, so there the two can still differ."""
    random = Random(96)
    plan = program([ex(BENCH, 3, 8, 10, 50)])
    bigger_steps = deloads = 0
    for _ in range(3000):
        sessions = []
        for on in (MON, TUE, THU)[: random.choice((2, 3))]:
            reps = random.choices((0, 7, 9, 12, 13), (3, 1, 1, 8, 8), k=random.choice((3, 4)))
            if any(reps):
                kilos = random.choices((60, 62.5), k=len(reps))
                lifted = [sets(BENCH, kg, n) for kg, n in zip(kilos, reps, strict=True)]
                sessions.append(session(on, *lifted))
        stepped = "overperformance" in {r.rule for r in reasons_of(review(plan, sessions))}
        deloaded_too = suggested(sessions).action is Action.DELOAD
        assert not (stepped and deloaded_too), [s.sets for s in sessions]
        bigger_steps, deloads = bigger_steps + stepped, deloads + deloaded_too
    assert min(bigger_steps, deloads) >= 300, (bigger_steps, deloads)


# ---------------------------------------------------------------- deload_end


Place = tuple[int, int]  # an exercise and the day it stands on


def _fewer(place: Place, before: int, after: int) -> SetsChanged:
    exercise_id, day = place
    return SetsChanged(
        type="sets_changed",
        day_index=day,
        position=0,
        exercise_id=exercise_id,
        before=before,
        after=after,
    )


def deloaded(
    *places: Place,
    proposal_id: int = 9,
    before: int = 3,
    applied: frozenset[int] | None = None,
) -> PastProposal:
    """Last Sunday's deload, approved that evening: one set less, and 90 kg, at each place.
    `applied`: the changes the approval took, all of them unless given; none is a rejection."""
    changes: list[ProposedChange] = []
    reasons = []
    for number, (exercise_id, day) in enumerate(places):
        lighter = WeightChanged(
            type="weight_changed",
            day_index=day,
            position=0,
            exercise_id=exercise_id,
            before=D(80),
            after=D(90),
        )
        for change in (_fewer((exercise_id, day), before, before - 1), lighter):
            changes.append(ProposedChange(change=change, reason=number, minor=False))
        reasons.append(
            DeloadReason(
                rule="deload",
                atomic=False,
                exercise_id=exercise_id,
                trigger="missed_rep_min",
                rep_min=5,
                reps=((5, 5, 4), (5, 5, 4)),
                from_kg=D(100),
                to_kg=D(90),
            )
        )
    return PastProposal(
        id=proposal_id,
        status=APPROVED if applied != frozenset() else REJECTED,
        decided_at=at(dec(6), 21),
        changes=tuple(changes),
        reasons=tuple(reasons),
        applied=frozenset(range(len(changes))) if applied is None else applied,
    )


def ended(
    status: ProposalStatus,
    *places: Place,
    of: int = 9,
    applied: frozenset[int] = frozenset(),
) -> PastProposal:
    """A proposal that gave the set of deload `of` back at these places, and its answer."""
    return PastProposal(
        id=20,
        status=status,
        decided_at=None if status is ProposalStatus.EXPIRED else at(dec(7), 8),
        changes=tuple(
            ProposedChange(change=_fewer(place, 2, 3), reason=number, minor=False)
            for number, place in enumerate(places)
        ),
        reasons=tuple(
            DeloadEndReason(
                rule="deload_end", atomic=False, exercise_id=exercise_id, proposal_id=of
            )
            for exercise_id, _ in places
        ),
        applied=applied,
    )


def rebalanced() -> PastProposal:
    """Another rule's proposal that took a set of the squat, approved."""
    reason = VolumeRebalanceReason(
        rule="volume_rebalance", atomic=False, muscle=Muscle.QUADS, weekly_sets=25, bound=24
    )
    return PastProposal(
        id=9,
        status=APPROVED,
        decided_at=at(dec(6), 21),
        changes=(ProposedChange(change=_fewer(HERE, 3, 2), reason=0, minor=False),),
        reasons=(reason,),
        applied=frozenset({0}),
    )


HERE, THERE = (SQUAT, 0), (SQUAT, 1)
LIGHT = squat(90, count=2)  # as the deload left it
LIGHT_SESSION = session(TUE, sets(SQUAT, 90, 6, 6))
LIGHT_WEEK = program([ex(SQUAT, 2, 5, 8, 90)], [ex(SQUAT, 2, 5, 8, 90)])
SET_BACK = ("deload_end", "sets_changed", 0, 0, 2, 3)


def test_a_trained_deload_gives_the_set_back() -> None:
    made = review(LIGHT, [LIGHT_SESSION], past=(deloaded(HERE),))
    assert proposed(made) == [SET_BACK]
    assert reasons_of(made) == [
        DeloadEndReason(rule="deload_end", atomic=False, exercise_id=SQUAT, proposal_id=9)
    ]


@pytest.mark.parametrize(
    ("content", "sessions", "past"),
    [
        pytest.param(
            squat(90, count=4), [LIGHT_SESSION], (deloaded(HERE),), id="the user set 4 sets"
        ),
        pytest.param(
            LIGHT, [LIGHT_SESSION], (deloaded(HERE, applied=frozenset()),), id="a rejected deload"
        ),
        pytest.param(LIGHT, [LIGHT_SESSION], (rebalanced(),), id="a set another rule took"),
        pytest.param(
            LIGHT,
            [LIGHT_SESSION],
            (deloaded(HERE, applied=frozenset({1})),),
            id="a deload approved without its set",
        ),
        pytest.param(LIGHT, [], (deloaded(HERE),), id="not trained yet"),
        pytest.param(
            # Sunday's own session, at 18:00; the approval came at 21:00.
            LIGHT,
            [session(dec(6), sets(SQUAT, 100, 5, 5, 4))],
            (deloaded(HERE),),
            id="trained only before the approval",
        ),
        pytest.param(
            LIGHT,
            [session(SUNDAY, sets(SQUAT, 90, 6), ended=False)],
            (deloaded(HERE),),
            id="its first session is under way",
        ),
        pytest.param(
            LIGHT_WEEK,
            [session(TUE, sets(SQUAT, 90, 6, 6), day=1)],
            (deloaded(HERE),),
            id="trained only on its other day",
        ),
        pytest.param(
            program([ex(FRONT_SQUAT, 2, 5, 8, 60)]),
            [session(TUE, sets(FRONT_SQUAT, 60, 6, 6))],
            (deloaded(HERE),),
            id="another exercise there",
        ),
        pytest.param(
            LIGHT, [LIGHT_SESSION], (deloaded(THERE),), id="a day the program has no more"
        ),
        pytest.param(
            LIGHT,
            [LIGHT_SESSION],
            (deloaded(HERE), ended(REJECTED, HERE)),
            id="its end was rejected",
        ),
        pytest.param(
            LIGHT_WEEK,
            [LIGHT_SESSION],
            (deloaded(HERE), ended(APPROVED, HERE, THERE, applied=frozenset({1}))),
            id="its end was approved without this change",
        ),
    ],
)
def test_a_deload_stays(
    content: ProgramSnapshot, sessions: list[Session], past: tuple[PastProposal, ...]
) -> None:
    assert proposed(review(content, sessions, past=past)) == []


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(ended(ProposalStatus.EXPIRED, HERE), id="nobody answered"),
        pytest.param(ended(REJECTED, THERE), id="a rejection for the other day"),
        pytest.param(ended(REJECTED, (BENCH, 0)), id="a rejection for another exercise"),
        pytest.param(ended(REJECTED, HERE, of=8), id="a rejection for an earlier deload"),
    ],
)
def test_an_end_that_was_not_declined_comes_again(answer: PastProposal) -> None:
    made = review(LIGHT_WEEK, [LIGHT_SESSION], past=(deloaded(HERE), answer))
    assert proposed(made) == [SET_BACK]


def test_a_deload_is_trained_whatever_the_user_changed_after_it() -> None:
    """The session counts though the start weight is another one since Thursday: only the rules on
    the load itself start again."""
    versions = (version(nov(1), squat(95, count=2)), version(THU, LIGHT))
    made = review(LIGHT, [LIGHT_SESSION], past=(deloaded(HERE),), versions=versions)
    assert proposed(made) == [SET_BACK]


def test_the_place_is_found_where_the_exercise_stands_now() -> None:
    """The user put the bench press before the squat since."""
    moved = program([ex(BENCH, 3, 5, 8, 60), ex(SQUAT, 2, 5, 8, 90)])
    made = review(moved, [LIGHT_SESSION], past=(deloaded(HERE),))
    assert proposed(made) == [("deload_end", "sets_changed", 0, 1, 2, 3)]


# ---------------------------------------------------------------- stalled_lift


def three(exercise_id: int, *lifted: tuple[float, Sequence[int]]) -> list[Session]:
    """Monday, Thursday and Saturday, each one weight and its sets."""
    return trained(exercise_id, (MON, THU, SAT), *lifted)


def trained(
    exercise_id: int, days: Sequence[date], *lifted: tuple[float, Sequence[int]]
) -> list[Session]:
    return [
        session(on, sets(exercise_id, kg, *reps))
        for on, (kg, reps) in zip(days, lifted, strict=True)
    ]


def bench(
    sessions: list[Session],
    count: int,
    reps: tuple[int, int],
    kg: float | None = 60,
    goal: ProgramGoal = ProgramGoal.GENERAL,
) -> list[tuple[object, ...]]:
    plan = program([ex(BENCH, count, *reps, kg)], goal=goal)
    return [tuple(row) for row in proposed(review(plan, sessions))]


def test_three_sessions_without_a_gain_change_the_rep_range() -> None:
    """Bench press 5 x 5 at 80 kg three times. One set less and 8 reps: the e1RM is
    80 x (1 + 5/30) = 93.33, for 8 reps 93.33 / (1 + 8/30) = 73.68, rounded down to 72.50. The set
    of 4 is the last session's: with five fives it would have earned 82.50 kg (A27). It is no
    deload, since the last two sessions do not both miss."""
    same = three(BENCH, (80, (5,) * 5), (80, (5,) * 5), (80, (5, 5, 5, 5, 4)))
    made = review(program([ex(BENCH, 5, 5, 5, 60)]), same)
    assert proposed(made) == [
        ("stalled_lift", "sets_changed", 0, 0, 5, 4),
        ("stalled_lift", "reps_changed", 0, 0, (5, 5), (8, 8)),
        ("stalled_lift", "weight_changed", 0, 0, D(60), D("72.5")),
    ]
    assert reasons_of(made) == [
        StalledLiftReason(
            rule="stalled_lift",
            atomic=False,
            exercise_id=BENCH,
            weight_kg=D(80),
            reps=((5,) * 5, (5,) * 5, (5, 5, 5, 5, 4)),
            action="reps",
            to_kg=D("72.5"),
        )
    ]


@pytest.mark.parametrize(
    "sessions",
    [
        # 3 x 5-8 at 80 kg. The best set grows, the total of 17 does not.
        pytest.param(
            three(BENCH, (80, (6, 6, 5)), (80, (7, 5, 5)), (80, (6, 6, 5))), id="best set, 2nd"
        ),
        pytest.param(
            three(BENCH, (80, (6, 6, 5)), (80, (6, 6, 5)), (80, (7, 5, 5))), id="best set, 3rd"
        ),
        # The total grows from 16, the best set does not.
        pytest.param(
            three(BENCH, (80, (6, 5, 5)), (80, (6, 6, 5)), (80, (6, 5, 5))), id="total, 2nd"
        ),
        pytest.param(
            three(BENCH, (80, (6, 5, 5)), (80, (6, 5, 5)), (80, (6, 6, 5))), id="total, 3rd"
        ),
        pytest.param(
            three(BENCH, (77.5, (6, 6, 5)), (80, (6, 6, 5)), (80, (6, 6, 5))), id="lighter before"
        ),
        pytest.param(
            three(BENCH, (80, (6, 6, 5)), (80, (6, 6, 5)), (82.5, (6, 6, 5))), id="heavier since"
        ),
        pytest.param(
            three(BENCH, (80, (6, 6, 5)), (80, (6, 6, 5)), (80, (6, 6, 5)))[1:], id="two sessions"
        ),
    ],
)
def test_a_lift_that_moved_is_not_stalled(sessions: list[Session]) -> None:
    assert bench(sessions, 3, (5, 8)) == []


@pytest.mark.parametrize(
    ("last", "fires"),
    [
        pytest.param((10, 10, 10), False, id="every set at the maximum"),
        pytest.param((10, 10, 9), True, id="one set a rep short"),
        pytest.param((10, 10), True, id="a set left out"),
    ],
)
def test_a_session_that_earned_the_next_weight_is_no_stall(
    last: Sequence[int], fires: bool
) -> None:
    """3 x 8-10 at 60 kg, three full sessions of tens and a fourth: after 10, 10, 10 the
    progression itself gives 62.50 (A27)."""
    tens = (60.0, (10, 10, 10))
    sessions = trained(BENCH, (MON, TUE, THU, SAT), tens, tens, tens, (60, last))
    assert {row[0] for row in bench(sessions, 3, (8, 10))} == ({"stalled_lift"} if fires else set())


def test_a_lift_past_its_range_gets_the_bigger_step_and_no_stall() -> None:
    """13, 12, 12 three times at 60 kg in 3 x 8-10: not a set off and 57.50 kg, but 65 kg (A27)."""
    strong = three(BENCH, *[(60, (13, 12, 12))] * 3)
    assert bench(strong, 3, (8, 10)) == [("overperformance", "weight_changed", 0, 0, D(60), D(65))]


FULL = (80.0, (6, 6, 5))  # 3 x 5-8 at 80 kg, 17 reps


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param(
            trained(BENCH, (MON, TUE, THU, SAT), FULL, (80, (6, 6)), FULL, FULL),
            id="a short session between them",
        ),
        # Four sets: over the three planned ones 6 + 6 + 5 = 17, as before.
        pytest.param(three(BENCH, FULL, (80, (6, 6, 5, 5)), FULL), id="a set more in one"),
        pytest.param(
            trained(BENCH, (MON, TUE, THU, SAT), (82.5, (8, 8, 8)), FULL, FULL, FULL),
            id="other numbers before them",
        ),
    ],
)
def test_three_full_sessions_stall_over_the_planned_sets(sessions: list[Session]) -> None:
    """A full session has the planned sets at least, and is compared over them (A28)."""
    assert {row[0] for row in bench(sessions, 3, (5, 8))} == {"stalled_lift"}


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param(three(BENCH, FULL, (80, (6, 6)), FULL), id="two full sessions and a short"),
        # 9 + 9 = 18 in two sets, more than any full session.
        pytest.param(three(BENCH, (80, (9, 9)), FULL, FULL), id="a short one first"),
        pytest.param(
            trained(BENCH, (MON, TUE, THU, SAT), FULL, (80, (7, 5)), FULL, FULL),
            id="a better best set in a short one",
        ),
        pytest.param(
            trained(BENCH, (MON, TUE, THU, SAT), FULL, (75, (6, 6)), FULL, FULL),
            id="another load in a short one",
        ),
        # 6 + 5 + 5 = 16 with a fourth set of 5 beside it; then 17 in three sets.
        pytest.param(three(BENCH, (80, (6, 5, 5, 5)), FULL, FULL), id="a set more at first"),
    ],
)
def test_a_session_of_another_length_is_no_stall(sessions: list[Session]) -> None:
    """Fewer than three full sessions, or a gain that the lengths of the sessions would hide
    (A28)."""
    assert bench(sessions, 3, (5, 8)) == []


def test_the_reason_and_the_weight_are_the_full_sessions() -> None:
    """A fourth session of one set of 5 is in neither: 80 x (1 + 6/30) = 96.00, for 11 reps
    96 / (1 + 11/30) = 70.24, rounded down to 70.00. The 5 would give 93.33, 68.29 and 67.50. The
    full sessions show all their sets."""
    sessions = trained(
        BENCH, (MON, TUE, THU, SAT), FULL, (80, (6, 6, 5, 4)), (80, (6, 5, 5)), (80, (5,))
    )
    made = review(program([ex(BENCH, 3, 5, 8, 60)]), sessions)
    [reason] = reasons_of(made)
    assert isinstance(reason, StalledLiftReason)
    assert reason.reps == ((6, 6, 5), (6, 6, 5, 4), (6, 5, 5))
    assert reason.to_kg == D(70)


@pytest.mark.parametrize(
    ("reps", "lifted", "stored", "kg"),
    [
        # 60 x (1 + 12/30) = 84.00, for 15 reps 84 / 1.5 = 56.00 → 55.00. Uncapped, the set of 14
        # would give 88.00, 58.67 and 57.50.
        pytest.param((8, 12), (60, (14, 9, 8)), 40, "55", id="reps capped at 12"),
        # 80 x (1 + 9/30) = 104.00, for 8 reps 104 / (1 + 8/30) = 82.11 → 81.25: above 80.
        pytest.param((3, 5), (80, (9, 4, 4)), 60, "80", id="never above the current load"),
        # As in the 5 x 5 above, 72.50: the stored weight, so one step lower (A1).
        pytest.param((3, 5), (80, (5, 4, 4)), 72.5, "71.25", id="the stored start weight"),
    ],
)
def test_the_weight_for_the_new_range(
    reps: tuple[int, int], lifted: tuple[float, Sequence[int]], stored: float, kg: str
) -> None:
    rows = bench(three(BENCH, lifted, lifted, lifted), 3, reps, stored)
    assert rows[-1] == ("stalled_lift", "weight_changed", 0, 0, D(str(stored)), D(kg))


def test_the_weight_comes_from_the_best_set_at_the_top_weight() -> None:
    """80 kg for 5, then 60 kg for 12 twice, in 3 x 4-6: from the 80 kg 93.33, for 9 reps
    93.33 / (1 + 9/30) = 71.79, rounded down to 71.25. The back-off sets' reps at 80 kg would give
    112.00 and the full 80."""
    backed_off = [
        session(on, sets(BENCH, 80, 5), sets(BENCH, 60, 12, 12)) for on in (MON, THU, SAT)
    ]
    assert bench(backed_off, 3, (4, 6))[-1][-1] == D("71.25")


def test_a_back_off_set_is_no_best_set() -> None:
    """One more rep at 60 kg and one less at 80: the total stays at 25, the best set too."""
    sessions = [
        session(MON, sets(BENCH, 80, 6, 7), sets(BENCH, 60, 12)),
        session(THU, sets(BENCH, 80, 5, 7), sets(BENCH, 60, 13)),
        session(SAT, sets(BENCH, 80, 5, 7), sets(BENCH, 60, 13)),
    ]
    assert [row[0] for row in bench(sessions, 3, (5, 8))] == ["stalled_lift"] * 2


@pytest.mark.parametrize(("count", "fewer"), [(1, False), (3, False), (4, True)])
def test_a_set_goes_only_from_more_than_three(count: int, fewer: bool) -> None:
    """No rule gives the set of a stall back (A31)."""
    rows = bench(three(BENCH, *[(80, (4,) * count)] * 3), count, (3, 5))
    taken = [("stalled_lift", "sets_changed", 0, 0, count, count - 1)] if fewer else []
    assert [row for row in rows if row[1] == "sets_changed"] == taken
    assert [row[1] for row in rows][-2:] == ["reps_changed", "weight_changed"]


TWELVE = (12, (12, 11, 10))  # 12 kg


def arms(*day: SnapshotExercise, **fields: Any) -> list[tuple[object, ...]]:
    """What is proposed for a stalled first exercise of the day, at 12 kg three times."""
    stalled = three(day[0].exercise_id, TWELVE, TWELVE, TWELVE)
    rows = proposed(review(program(day), stalled, **fields))
    return [tuple(row) for row in rows if row[0] == "stalled_lift"]


def test_a_range_that_cannot_rise_swaps_the_exercise() -> None:
    """Dumbbell curl 3 x 10-15 (18 reps would be past 15) for the hammer curl: the same pattern,
    equipment and muscle. The barbell curl has a lower id and other equipment."""
    stalled = three(CURL, TWELVE, TWELVE, TWELVE)
    made = review(program([ex(CURL, 3, 10, 15, 10, rest=60)]), stalled)
    assert proposed(made) == [("stalled_lift", "exercise_swapped", 0, 0, CURL, HAMMER)]
    [reason] = reasons_of(made)
    assert isinstance(reason, StalledLiftReason)
    assert (reason.action, reason.to_kg) == ("swap", None)


def test_the_swapped_exercise_keeps_the_dose_without_a_start_weight() -> None:
    stalled = three(CURL, TWELVE, TWELVE, TWELVE)
    made = review(program([ex(CURL, 3, 10, 15, 10, rest=60)]), stalled)
    assert content_after(made) == program([ex(HAMMER, 3, 10, 15, None, rest=60)])


def test_the_variation_is_the_first_of_the_library() -> None:
    """Deadlift, Romanian deadlift and good morning are barbell hinges for the hamstrings."""
    romanian, deadlift = ID["romanian-deadlift"], ID["deadlift"]
    assert arms(ex(romanian, 3, 10, 15, 10)) == [
        ("stalled_lift", "exercise_swapped", 0, 0, romanian, deadlift)
    ]


@pytest.mark.parametrize(
    ("rep_max", "kind"),
    [
        pytest.param(12, "reps_changed", id="12 rises to 15"),
        pytest.param(13, "exercise_swapped", id="13 would be 16"),
    ],
)
def test_the_range_rises_to_fifteen_at_most(rep_max: int, kind: str) -> None:
    assert arms(ex(CURL, 3, 8, rep_max, 10))[0][1] == kind


STRENGTH, HYPERTROPHY = ProgramGoal.STRENGTH, ProgramGoal.HYPERTROPHY


@pytest.mark.parametrize(
    ("goal", "reps", "after"),
    [
        # The generator's dose for a compound lift: 3-6 for strength, 8-12 for muscle.
        pytest.param(STRENGTH, (3, 6), (6, 9), id="strength, 6 rises to 9"),
        pytest.param(STRENGTH, (4, 7), None, id="strength, 7 would be 10"),
        pytest.param(STRENGTH, (6, 9), None, id="strength, 9 would be 12"),
        pytest.param(HYPERTROPHY, (6, 9), (9, 12), id="hypertrophy, 9 rises to 12"),
    ],
)
def test_a_lift_stays_near_the_range_of_its_goal(
    goal: ProgramGoal, reps: tuple[int, int], after: tuple[int, int] | None
) -> None:
    """At most 3 above the dose's maximum (A31); past it the lift is swapped, at the same dose."""
    low = reps[0]
    rows = bench(three(BENCH, *[(80, (low + 1, low, low))] * 3), 3, reps, goal=goal)
    assert rows[:1] == [
        ("stalled_lift", "exercise_swapped", 0, 0, BENCH, INCLINE)
        if after is None
        else ("stalled_lift", "reps_changed", 0, 0, reps, after)
    ]


@pytest.mark.parametrize(
    ("exercise_id", "reps", "after"),
    [
        # An accessory's dose for strength is 6-10: 3 above it is 13.
        pytest.param(CURL, (6, 10), (9, 13), id="an accessory"),
        pytest.param(CURL, (6, 11), None, id="an accessory, 11 would be 14"),
        # A custom exercise without a movement pattern has no role, and so no dose.
        pytest.param(100, (6, 12), (9, 15), id="no role"),
    ],
)
def test_the_range_is_the_one_of_the_role(
    exercise_id: int, reps: tuple[int, int], after: tuple[int, int] | None
) -> None:
    lifts = {**LIBRARY, 100: custom(100, Muscle.BICEPS)}
    plan = program([ex(exercise_id, 3, *reps, 10)], goal=STRENGTH)
    stalled = three(exercise_id, *[(12, (8, 7, 6))] * 3)
    rows = [row for row in proposed(review(plan, stalled, lifts=lifts)) if row[0] == "stalled_lift"]
    assert rows[:1] == [
        ("stalled_lift", "exercise_swapped", 0, 0, CURL, HAMMER)
        if after is None
        else ("stalled_lift", "reps_changed", 0, 0, reps, after)
    ]


@pytest.mark.parametrize(
    "day",
    [
        pytest.param([ex(BARBELL_CURL, 3, 10, 15, 10)], id="no other of its equipment"),
        # A dumbbell press for the shoulders has the muscle and the equipment, not the pattern.
        pytest.param([ex(LATERAL, 3, 10, 15, 10)], id="another movement"),
        # The deadlift is a barbell hinge too, for the hamstrings.
        pytest.param([ex(HIP_THRUST, 3, 10, 15, 10)], id="another muscle"),
        pytest.param([ex(CURL, 3, 10, 15, 10), ex(HAMMER, 3, 10, 15, 10)], id="planned that day"),
    ],
)
def test_without_a_variation_nothing_is_proposed(day: list[SnapshotExercise]) -> None:
    assert arms(*day) == []


def test_a_variation_is_new_to_the_program() -> None:
    """Dumbbell curls on one day, hammer curls on the other: they would swap with each other, again
    and again (A30)."""
    week = program([ex(CURL, 3, 10, 15, 10)], [ex(HAMMER, 3, 10, 15, 10)])
    assert proposed(review(week, three(CURL, TWELVE, TWELVE, TWELVE))) == []


def test_an_exercise_without_a_pattern_has_no_variation() -> None:
    """Two custom exercises of one muscle and equipment, neither with a movement pattern (A4)."""
    mine = {100: custom(100, Muscle.BICEPS), 101: custom(101, Muscle.BICEPS)}
    assert arms(ex(100, 3, 10, 15, 10), lifts={**LIBRARY, **mine}) == []


@pytest.mark.parametrize("together", [True, False], ids=["one day", "two days"])
def test_two_stalled_exercises_never_become_the_same(together: bool) -> None:
    """The walking lunge and the Bulgarian split squat are dumbbell lunges, and the step-up is the
    one that is left: the first takes it, the second stays."""
    lunge, split, step_up = ID["walking-lunge"], ID["bulgarian-split-squat"], ID["step-up"]
    planned = [ex(lunge, 3, 10, 15, 10), ex(split, 3, 10, 15, 10)]
    week = program(planned) if together else program(*[[e] for e in planned])
    both = [
        session(on, sets(lunge, 12, 12, 11, 10), sets(split, 12, 12, 11, 10))
        for on in (MON, THU, SAT)
    ]
    assert proposed(review(week, both)) == [
        ("stalled_lift", "exercise_swapped", 0, 0, lunge, step_up)
    ]


# ---------------------------------------------------------------- overperformance


def strong(
    exercise_id: int, kg: float, start: float | None, *, rules: Rules | None = None
) -> list[tuple[object, ...]]:
    """3 x 8-10, and two sessions in which every set reached 12."""
    sessions = [
        session(MON, sets(exercise_id, kg, 12, 12, 12)),
        session(THU, sets(exercise_id, kg, 13, 12, 12)),
    ]
    plan = program([ex(exercise_id, 3, 8, 10, start)])
    made = review(plan, sessions, progression=rules or Rules())
    return [tuple(row) for row in proposed(made)]


def test_two_sessions_past_the_range_take_a_bigger_step() -> None:
    """60 kg and twice the increment of 2.5 kg."""
    sessions = [
        session(MON, sets(BENCH, 60, 12, 12, 12)),
        session(THU, sets(BENCH, 60, 13, 12, 12)),
    ]
    made = review(program([ex(BENCH, 3, 8, 10, 50)]), sessions)
    assert proposed(made) == [("overperformance", "weight_changed", 0, 0, D(50), D(65))]
    assert reasons_of(made) == [
        OverperformanceReason(
            rule="overperformance",
            atomic=False,
            exercise_id=BENCH,
            rep_max=10,
            reps=((12, 12, 12), (13, 12, 12)),
            from_kg=D(60),
            to_kg=D(65),
        )
    ]


@pytest.mark.parametrize(
    ("exercise_id", "kg", "start", "to_kg"),
    [
        pytest.param(SQUAT, 100, 80, "110", id="a lower-body lift"),
        pytest.param(BENCH, 60, 65, "63.75", id="the stored start weight"),
        # 135 lb from Hevy: 61.23 + 5 = 66.23; a start weight is a multiple of 0.25.
        pytest.param(BENCH, 61.23, 50, "66", id="a weight in pounds"),
    ],
)
def test_the_weight_of_the_bigger_step(
    exercise_id: int, kg: float, start: float, to_kg: str
) -> None:
    assert strong(exercise_id, kg, start) == [
        ("overperformance", "weight_changed", 0, 0, D(start), D(to_kg))
    ]


def test_the_step_is_the_deployment_s_increment() -> None:
    small = Rules(increment_kg=D("1.25"), lower_body_increment_kg=D("1.25"))
    assert strong(BENCH, 60, 50, rules=small)[0][-1] == D("62.5")


@pytest.mark.parametrize(
    ("exercise_id", "kg", "start", "rules"),
    [
        # 60 + 2 x 0.5 = 61, the stored weight; one step lower is below the 60 just lifted.
        pytest.param(BENCH, 60, 61, Rules(increment_kg=D("0.5")), id="no heavier weight"),
        pytest.param(LEG_PRESS, 495, 300, None, id="past the 500 kg a program holds"),
    ],
)
def test_no_step_where_no_weight_fits(
    exercise_id: int, kg: float, start: float, rules: Rules | None
) -> None:
    assert strong(exercise_id, kg, start, rules=rules) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param((12, 12, 11), (12, 12, 12), id="a set one rep past the range, before"),
        pytest.param((12, 12, 12), (12, 12, 11), id="a set one rep past the range, last"),
        pytest.param((12, 12), (12, 12, 12), id="a set left out, before"),
        pytest.param((12, 12, 12), (12, 12), id="a set left out, last"),
        pytest.param((), (12, 12, 12), id="one session"),
    ],
)
def test_one_session_short_is_no_overperformance(
    first: Sequence[int], second: Sequence[int]
) -> None:
    sessions = [session(MON, sets(BENCH, 60, *first)), session(THU, sets(BENCH, 60, *second))]
    assert proposed(review(program([ex(BENCH, 3, 8, 10, 50)]), sessions)) == []


# ---------------------------------------------------------------- after the user's answer


def asked(
    rule: str,
    *places: Place,
    status: ProposalStatus = REJECTED,
    applied: frozenset[int] = frozenset(),
) -> PastProposal:
    """An earlier proposal with a firing of the rule at each place, two changes for each, and the
    user's answer: `applied` holds the changes they took."""
    reasons: dict[str, Callable[[int], Reason]] = {
        "stalled_lift": lambda exercise_id: StalledLiftReason(
            rule="stalled_lift",
            atomic=False,
            exercise_id=exercise_id,
            weight_kg=D(60),
            reps=((9, 8, 8),) * 3,
            action="reps",
        ),
        "overperformance": lambda exercise_id: OverperformanceReason(
            rule="overperformance",
            atomic=False,
            exercise_id=exercise_id,
            rep_max=10,
            reps=((12, 12, 12),) * 2,
            from_kg=D(60),
            to_kg=D(65),
        ),
        "deload": lambda exercise_id: DeloadReason(
            rule="deload",
            atomic=False,
            exercise_id=exercise_id,
            trigger="missed_rep_min",
            rep_min=8,
            reps=((8, 7, 7),) * 2,
            from_kg=D(60),
        ),
    }
    return PastProposal(
        id=9,
        status=status,
        decided_at=None if status is ProposalStatus.EXPIRED else at(dec(6), 21),
        changes=tuple(
            ProposedChange(change=change, reason=number, minor=False)
            for number, (exercise_id, day) in enumerate(places)
            for change in (
                _fewer((exercise_id, day), 4, 3),
                WeightChanged(
                    type="weight_changed",
                    day_index=day,
                    position=0,
                    exercise_id=exercise_id,
                    before=D(50),
                    after=D(60),
                ),
            )
        ),
        reasons=tuple(reasons[rule](exercise_id) for exercise_id, _ in places),
        applied=applied,
    )


PRESS_DAY, NEXT_DAY, OTHER_LIFT = (BENCH, 0), (BENCH, 1), (INCLINE, 0)
LIFTED = {"stalled_lift": [(9, 8, 8)] * 3, "overperformance": [(12, 12, 12)] * 3}


@pytest.mark.parametrize("rule", list(LIFTED))
@pytest.mark.parametrize(
    ("answer", "fires"),
    [
        pytest.param({}, False, id="rejected"),
        # Changes 0 and 1 are the next day's, 2 and 3 this place's.
        pytest.param(
            {"first": NEXT_DAY, "status": APPROVED, "applied": frozenset({0, 1})},
            False,
            id="approved without it",
        ),
        pytest.param(
            {"first": NEXT_DAY, "status": APPROVED, "applied": frozenset({3})},
            True,
            id="approved in part",
        ),
        pytest.param({"status": ProposalStatus.EXPIRED}, True, id="expired"),
        pytest.param({"place": NEXT_DAY}, True, id="rejected for the other day"),
        pytest.param({"place": OTHER_LIFT}, True, id="rejected for another exercise"),
        pytest.param({"rule": "deload"}, True, id="another rule rejected"),
    ],
)
def test_a_place_the_user_declined_is_left_alone(
    rule: str, answer: dict[str, Any], fires: bool
) -> None:
    """Bench press 3 x 8-10 on two days, the first stalled at 60 kg or past its range: after a no
    the rule leaves that exercise on that day alone for three reviews (A40)."""
    given = {"rule": rule, "place": PRESS_DAY, **answer}
    places = (given.pop("first"),) if "first" in given else ()
    past = asked(given.pop("rule"), *places, given.pop("place"), **given)
    week = program([ex(BENCH, 3, 8, 10, 60)], [ex(BENCH, 3, 8, 10, 60)])
    sessions = three(BENCH, *[(60, reps) for reps in LIFTED[rule]])
    assert {row[0] for row in proposed(review(week, sessions, past=(past,)))} == (
        {rule} if fires else set()
    )


def swapped(
    out: int, brought: int, day: int, status: ProposalStatus, *applied: int
) -> PastProposal:
    """An earlier proposal with a swap of a day's first exercise, and beside it, as change 1, the
    bigger step of another lift; `applied`: which of the two the user took."""
    swap = ExerciseSwapped(
        type="exercise_swapped",
        day_index=day,
        position=0,
        before=ex(out, 3, 10, 15, 10),
        after=ex(brought, 3, 10, 15),
    )
    stall = StalledLiftReason(
        rule="stalled_lift",
        atomic=False,
        exercise_id=out,
        weight_kg=D(12),
        reps=((12, 11, 10),) * 3,
        action="swap",
    )
    other = asked("overperformance", (PULL_UP, 0))
    return PastProposal(
        id=9,
        status=status,
        decided_at=None if status is ProposalStatus.EXPIRED else at(dec(6), 21),
        changes=(
            ProposedChange(change=swap, reason=0, minor=False),
            ProposedChange(change=other.changes[0].change, reason=1, minor=False),
        ),
        reasons=(stall, *other.reasons),
        applied=frozenset(applied),
    )


@pytest.mark.parametrize(
    ("past", "fires"),
    [
        pytest.param(swapped(HAMMER, CURL, 0, APPROVED, 0, 1), False, id="taken, this day"),
        pytest.param(swapped(HAMMER, BARBELL_CURL, 1, APPROVED, 0), False, id="taken, another day"),
        pytest.param(swapped(HAMMER, CURL, 0, REJECTED), True, id="rejected"),
        pytest.param(swapped(HAMMER, CURL, 0, APPROVED, 1), True, id="approved without it"),
        pytest.param(swapped(BARBELL_CURL, HAMMER, 1, APPROVED, 0), True, id="it was brought in"),
    ],
)
def test_an_exercise_a_swap_took_out_is_no_variation(past: PastProposal, fires: bool) -> None:
    """The hammer curl is the dumbbell curl's only variation. Where a swap of the last three reviews
    took it out of the program, it does not come back by another one (A39)."""
    rows = arms(ex(CURL, 3, 10, 15, 10), past=(past,))
    assert rows == ([("stalled_lift", "exercise_swapped", 0, 0, CURL, HAMMER)] if fires else [])


def test_a_swap_the_user_declined_is_left_alone() -> None:
    no = swapped(CURL, HAMMER, 0, REJECTED)
    assert arms(ex(CURL, 3, 10, 15, 10), past=(no,)) == []


def test_a_rejected_deload_comes_back() -> None:
    """A no holds no deload back (A40): it comes again while the place's last two sessions say so,
    the same two included (ADR 0045, "Consequences")."""
    made = review(squat(), two((5, 5, 4), (5, 5, 4)), past=(asked("deload", HERE),))
    assert proposed(made) == DELOADED


# ---------------------------------------------------------------- two places, one review


def test_each_place_has_its_own_firing() -> None:
    """The squat missed twice on Mondays and went past its range on Thursdays."""
    week = program([ex(SQUAT, 3, 5, 8, 80)], [ex(SQUAT, 3, 8, 10, 60)])
    sessions = [
        session(nov(30), sets(SQUAT, 100, 5, 5, 4), day=0),
        session(dec(3), sets(SQUAT, 70, 12, 12, 12), day=1),
        session(MON, sets(SQUAT, 100, 5, 5, 4), day=0),
        session(THU, sets(SQUAT, 70, 12, 12, 12), day=1),
    ]
    assert proposed(review(week, sessions)) == [
        *DELOADED,
        ("overperformance", "weight_changed", 1, 0, D(60), D(80)),
    ]
