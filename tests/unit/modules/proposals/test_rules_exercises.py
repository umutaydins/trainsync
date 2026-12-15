"""P9.5, ADR 0045: the four rules that judge one planned exercise by its own sessions: `deload_end`,
`deload`, `stalled_lift` and `overperformance`. Pure; the review is of Sunday 13 December 2026.

Each case runs the whole of `evaluate`, so what it expects is what a user would be shown: a rule of
higher precedence that took the exercise first would show here. An e1RM is Epley's,
`weight x (1 + reps / 30)`.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from tests.support.reviews import (
    ID,
    LIBRARY,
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
    StalledLiftReason,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules.values import PastProposal, Session
from trainsync.modules.training.models import Muscle
from trainsync.modules.training.program_diff import SetsChanged, WeightChanged
from trainsync.modules.training.program_snapshot import ProgramSnapshot, SnapshotExercise
from trainsync.modules.training.progression import Rules

D = Decimal
SQUAT, FRONT_SQUAT, LEG_PRESS = ID["back-squat"], ID["front-squat"], ID["leg-press"]
BENCH, PULL_UP = ID["bench-press"], ID["pull-up"]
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
        pytest.param(two((5, 5, 0), (5, 5, 0)), id="sets without a rep"),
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
    return [
        session(on, sets(exercise_id, kg, *reps))
        for on, (kg, reps) in zip((MON, THU, SAT), lifted, strict=True)
    ]


def bench(
    sessions: list[Session], count: int, reps: tuple[int, int], kg: float | None = 60
) -> list[tuple[object, ...]]:
    return [
        tuple(row) for row in proposed(review(program([ex(BENCH, count, *reps, kg)]), sessions))
    ]


def test_three_sessions_without_a_gain_change_the_rep_range() -> None:
    """Bench press 5 x 5 at 80 kg three times. One set less and 8 reps: the e1RM is
    80 x (1 + 5/30) = 93.33, for 8 reps 93.33 / (1 + 8/30) = 73.68, rounded down to 72.50. The one
    set of 4 is no deload: the last two sessions do not both miss."""
    same = three(BENCH, (80, (5,) * 5), (80, (5, 5, 5, 5, 4)), (80, (5,) * 5))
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
            reps=((5,) * 5, (5, 5, 5, 5, 4), (5,) * 5),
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
    ("reps", "lifted", "stored", "kg"),
    [
        # 60 x (1 + 12/30) = 84.00, for 15 reps 84 / 1.5 = 56.00 → 55.00. Uncapped, the set of 14
        # would give 88.00, 58.67 and 57.50.
        pytest.param((8, 12), (60, (14, 9, 8)), 40, "55", id="reps capped at 12"),
        # 80 x (1 + 9/30) = 104.00, for 8 reps 104 / (1 + 8/30) = 82.11 → 81.25: above 80.
        pytest.param((5, 5), (80, (9, 5, 5)), 60, "80", id="never above the current load"),
        # As in the 5 x 5 above, 72.50: the stored weight, so one step lower (A1).
        pytest.param((5, 5), (80, (5, 5, 5)), 72.5, "71.25", id="the stored start weight"),
    ],
)
def test_the_weight_for_the_new_range(
    reps: tuple[int, int], lifted: tuple[float, Sequence[int]], stored: float, kg: str
) -> None:
    rows = bench(three(BENCH, lifted, lifted, lifted), 3, reps, stored)
    assert rows[-1] == ("stalled_lift", "weight_changed", 0, 0, D(str(stored)), D(kg))


def test_the_weight_comes_from_the_best_set_at_the_top_weight() -> None:
    """80 kg for 5, then 60 kg for 12 twice: from the 80 kg, 72.50 as above. The back-off sets'
    reps at 80 kg would give 112.00 and the full 80."""
    backed_off = [
        session(on, sets(BENCH, 80, 5), sets(BENCH, 60, 12, 12)) for on in (MON, THU, SAT)
    ]
    assert bench(backed_off, 3, (5, 5))[-1][-1] == D("72.5")


def test_a_back_off_set_is_no_best_set() -> None:
    """One more rep at 60 kg and one less at 80: the total stays at 25, the best set too."""
    sessions = [
        session(MON, sets(BENCH, 80, 6, 7), sets(BENCH, 60, 12)),
        session(THU, sets(BENCH, 80, 5, 7), sets(BENCH, 60, 13)),
        session(SAT, sets(BENCH, 80, 5, 7), sets(BENCH, 60, 13)),
    ]
    assert [row[0] for row in bench(sessions, 3, (5, 8))] == ["stalled_lift"] * 3


def test_a_single_set_gets_the_range_and_the_weight() -> None:
    rows = bench(three(BENCH, *[(80, (5,))] * 3), 1, (5, 5))
    assert [row[1] for row in rows] == ["reps_changed", "weight_changed"]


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
        pytest.param(12, "sets_changed", id="12 rises to 15"),
        pytest.param(13, "exercise_swapped", id="13 would be 16"),
    ],
)
def test_the_range_rises_to_fifteen_at_most(rep_max: int, kind: str) -> None:
    assert arms(ex(CURL, 3, 8, rep_max, 10))[0][1] == kind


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


def test_an_exercise_without_a_pattern_has_no_variation() -> None:
    """Two custom exercises of one muscle and equipment, neither with a movement pattern (A4)."""
    mine = {100: custom(100, Muscle.BICEPS), 101: custom(101, Muscle.BICEPS)}
    assert arms(ex(100, 3, 10, 15, 10), lifts={**LIBRARY, **mine}) == []


def test_two_stalled_exercises_of_a_day_never_become_the_same() -> None:
    """The walking lunge and the Bulgarian split squat are dumbbell lunges, and the step-up is the
    one that is left: the first takes it, the second stays."""
    lunge, split, step_up = ID["walking-lunge"], ID["bulgarian-split-squat"], ID["step-up"]
    day = program([ex(lunge, 3, 10, 15, 10), ex(split, 3, 10, 15, 10)])
    both = [
        session(on, sets(lunge, 12, 12, 11, 10), sets(split, 12, 12, 11, 10))
        for on in (MON, THU, SAT)
    ]
    assert proposed(review(day, both)) == [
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
