"""P9.5, ADR 0045: the order of the rules (`rules/__init__.py`), so that two never change one
exercise in one week, and what fired as the two lists a proposal stores (`build.py`). Pure; the
review is of Sunday 13 December 2026.
"""

from decimal import Decimal

import pytest

from tests.support.reviews import (
    ID,
    LIBRARY,
    Row,
    at,
    content_after,
    dec,
    ex,
    nov,
    program,
    proposed,
    reasons_of,
    review,
    session,
    sets,
)
from trainsync.modules.checkin.models import CheckinStatus
from trainsync.modules.proposals.apply import apply
from trainsync.modules.proposals.build import ConflictingFiringsError, build
from trainsync.modules.proposals.changes import (
    DeloadReason,
    ProposedChange,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules import evaluate
from trainsync.modules.proposals.rules.values import (
    Firing,
    PastProposal,
    Session,
    StrengthGoal,
    WeightGoal,
)
from trainsync.modules.training.generator import Request, Template, generate
from trainsync.modules.training.models import Equipment, Muscle, ProgramGoal
from trainsync.modules.training.program_diff import SetsChanged, diff
from trainsync.modules.training.program_snapshot import SnapshotExercise

D = Decimal
SQUAT, BENCH, ROW, FLY = ID["back-squat"], ID["bench-press"], ID["barbell-row"], ID["dumbbell-fly"]
CURL, HAMMER, CABLE_CURL = ID["dumbbell-curl"], ID["hammer-curl"], ID["cable-curl"]
MON, THU, SAT = dec(7), dec(10), dec(12)
SKIPPED = CheckinStatus.SKIPPED


def missed(exercise_id: int, kg: float, day: int = 0) -> list[Session]:
    """Two sessions with a set of 4: below the minimum of every range here."""
    return [session(on, sets(exercise_id, kg, 5, 5, 4), day=day) for on in (MON, THU)]


# ---------------------------------------------------------------- the order of the rules

THREE_DAYS = program(
    [ex(SQUAT, 3, 5, 8, 80)], [ex(BENCH, 3, 5, 8, 60)], [], goal=ProgramGoal.HYPERTROPHY
)
NEVER_TRAINED = {nov(30): SKIPPED, dec(7): SKIPPED, dec(13): SKIPPED}
FOR_SQUAT = StrengthGoal(8, SQUAT)


def test_low_adherence_stands_alone() -> None:
    """Beside a squat that missed twice, and before a switch of the template."""
    made = review(THREE_DAYS, missed(SQUAT, 100), checkins=NEVER_TRAINED, strength_goal=FOR_SQUAT)
    assert {row[0] for row in proposed(made)} == {"low_adherence"}


def test_a_template_switch_stands_alone() -> None:
    made = review(THREE_DAYS, missed(SQUAT, 100), strength_goal=FOR_SQUAT)
    assert {row[0] for row in proposed(made)} == {"template_switch"}


def _last_week_s_deload() -> PastProposal:
    fewer = SetsChanged(
        type="sets_changed", day_index=0, position=0, exercise_id=SQUAT, before=3, after=2
    )
    reason = DeloadReason(
        rule="deload",
        atomic=False,
        exercise_id=SQUAT,
        trigger="missed_rep_min",
        rep_min=5,
        reps=((5, 5, 4), (5, 5, 4)),
        from_kg=D(100),
        to_kg=D(90),
    )
    return PastProposal(
        id=9,
        status=ProposalStatus.APPROVED,
        decided_at=at(dec(6), 21),
        changes=(ProposedChange(change=fewer, reason=0, minor=False),),
        reasons=(reason,),
        applied=frozenset({0}),
    )


def test_the_end_of_a_deload_comes_before_another_deload() -> None:
    made = review(
        program([ex(SQUAT, 2, 5, 8, 90)]), missed(SQUAT, 90), past=(_last_week_s_deload(),)
    )
    assert proposed(made) == [("deload_end", "sets_changed", 0, 0, 2, 3)]


def test_a_deload_comes_before_a_stall() -> None:
    """Three sessions of 5, 5, 4 at 100 kg: no gain, and the last two missed."""
    same = [session(on, sets(SQUAT, 100, 5, 5, 4)) for on in (MON, THU, SAT)]
    rows = proposed(review(program([ex(SQUAT, 3, 5, 8, 80)]), same))
    assert {row[0] for row in rows} == {"deload"}


def test_a_volume_cut_leaves_out_what_another_rule_changes() -> None:
    """The squat missed twice and fell from 100 kg for 5 (116.67) to 85 for 5 (99.17): -15.0 %; the
    bench press from 75 for 8 (95.00) to 70 for 8 (88.67): -6.7 %. The squat gets its deload,
    85 x 0.9 = 76.50, rounded down 76.25, the bench press and the row lose a set."""
    plan = program([ex(SQUAT, 4, 5, 8, 80), ex(BENCH, 3, 6, 8, 60)], [ex(ROW, 3, 8, 10, 60)])
    sessions = [
        session(nov(18), sets(SQUAT, 100, 5, 5, 5), sets(BENCH, 75, 8)),
        session(dec(3), sets(SQUAT, 85, 5, 5, 4)),
        session(dec(8), sets(SQUAT, 85, 5, 5, 4), sets(BENCH, 70, 8)),
    ]
    losing = {"weight_goal": WeightGoal(7, D(75)), "trend_kg": D(80)}
    assert proposed(review(plan, sessions, **losing)) == [
        ("deload", "sets_changed", 0, 0, 4, 3),
        ("deload", "weight_changed", 0, 0, D(80), D("76.25")),
        ("goal_volume_cut", "sets_changed", 0, 1, 3, 2),
        ("goal_volume_cut", "sets_changed", 1, 0, 3, 2),
    ]


def test_a_rebalance_leaves_a_muscle_whose_sets_another_rule_changes() -> None:
    """Chest has 3 + 2 = 5 sets, one under its bound, and the bench press loses one to its deload:
    the fly does not get one in the same proposal (A15)."""
    plan = program([ex(BENCH, 3, 5, 8, 60), ex(FLY, 2, 10, 15)])
    assert proposed(review(plan, missed(BENCH, 80))) == [
        ("deload", "sets_changed", 0, 0, 3, 2),
        # 80 x 0.9 = 72.00, rounded down to 71.25.
        ("deload", "weight_changed", 0, 0, D(60), D("71.25")),
    ]


def stalled_curls(*day: SnapshotExercise) -> list[Row]:
    """Dumbbell curls at 12 kg for 12, 11, 10, three times: at 10-15 a swap for the hammer curl."""
    same = [session(on, sets(CURL, 12, 12, 11, 10)) for on in (MON, THU, SAT)]
    return proposed(review(program(day), same))


def test_a_rebalance_takes_an_accessory_no_other_rule_changes() -> None:
    """Biceps: 3 + 2 = 5 sets. The swap changes no set count, so the muscle still gets its set, on
    the accessory that is left; without one it gets none."""
    swap = ("stalled_lift", "exercise_swapped", 0, 0, CURL, HAMMER)
    assert stalled_curls(ex(CURL, 3, 10, 15, 10), ex(CABLE_CURL, 2, 10, 15)) == [
        swap,
        ("volume_rebalance", "sets_changed", 0, 1, 2, 3),
    ]
    assert stalled_curls(ex(CURL, 3, 10, 15, 10)) == [swap]


# ---------------------------------------------------------------- the two lists


def test_each_change_names_the_firing_that_made_it() -> None:
    """The bench press, second in the day, fires first: the deload stands before the bigger step
    among the rules. The changes stand in the order of the program."""
    plan = program([ex(SQUAT, 3, 8, 10, 80), ex(BENCH, 3, 5, 8, 60)])
    sessions = [
        session(on, sets(SQUAT, 100, 12, 12, 12), sets(BENCH, 80, 5, 5, 4)) for on in (MON, THU)
    ]
    made = review(plan, sessions)
    changes, reasons = build(plan, evaluate(made))
    assert [reason.rule for reason in reasons] == ["deload", "overperformance"]
    assert [(c.change.type, c.reason) for c in changes] == [
        ("weight_changed", 1),
        ("sets_changed", 0),
        ("weight_changed", 0),
    ]
    entries = [c.change for c in changes]
    assert entries == diff(plan, apply(plan, entries))


@pytest.mark.parametrize(
    ("kg", "minor"),
    [
        # 100 + 2 x 2.5 = 105: 5 % of the 100 last lifted, and 110 % off the start weight of 50.
        pytest.param(100, True, id="5 % of the last weight"),
        pytest.param(90, False, id="5.6 % of the last weight"),
    ],
)
def test_a_weight_is_minor_by_the_weight_last_lifted(kg: float, minor: bool) -> None:
    sessions = [session(on, sets(BENCH, kg, 12, 12, 12)) for on in (MON, THU)]
    plan = program([ex(BENCH, 3, 8, 10, 50)])
    changes, _ = build(plan, evaluate(review(plan, sessions)))
    assert [c.minor for c in changes] == [minor]


def test_a_stall_s_weight_is_minor_by_the_stalled_weight() -> None:
    """4 x 3-5 at 80 kg with a first set of 9: the e1RM of 104.00 gives 82.11 for 8 reps, more than
    the 80 it stays at. The weight is minor, the set and the reps beside it are not."""
    plan = program([ex(BENCH, 4, 3, 5, 50)])
    same = [session(on, sets(BENCH, 80, 9, 4, 4, 4)) for on in (MON, THU, SAT)]
    changes, _ = build(plan, evaluate(review(plan, same)))
    assert [(c.change.type, c.minor) for c in changes] == [
        ("sets_changed", False),
        ("reps_changed", False),
        ("weight_changed", True),
    ]


def test_nothing_fired_is_two_empty_lists() -> None:
    plan = program([ex(SQUAT, 3, 5, 8, 80)])
    assert build(plan, evaluate(review(plan))) == ([], [])


def _firing(before: int, after: int) -> Firing:
    reason = VolumeRebalanceReason(
        rule="volume_rebalance", atomic=False, muscle=Muscle.CHEST, weekly_sets=5, bound=6
    )
    change = SetsChanged(
        type="sets_changed",
        day_index=0,
        position=0,
        exercise_id=BENCH,
        before=before,
        after=after,
    )
    return Firing(reason, (change,))


@pytest.mark.parametrize(
    "firings",
    [
        pytest.param([_firing(3, 4), _firing(3, 4)], id="one change for two reasons"),
        pytest.param([_firing(3, 4), _firing(3, 2)], id="two values for one place"),
        pytest.param([_firing(4, 5)], id="a change of another program"),
    ],
)
def test_firings_that_do_not_fit_together_fail(firings: list[Firing]) -> None:
    """No review reaches this: the order of the rules gives each place to one of them. A proposal
    that says it changes one thing and changes another would be worse than none."""
    with pytest.raises(ConflictingFiringsError):
        build(program([ex(BENCH, 3, 5, 8)]), firings)


# ---------------------------------------------------------------- programs nobody has trained yet


@pytest.mark.parametrize("goal", ProgramGoal)
@pytest.mark.parametrize(
    ("template", "days"),
    [(None, 2), (None, 3), (Template.PUSH_PULL_LEGS, 3), (None, 4), (None, 6)],
)
def test_a_fresh_program_only_gets_its_volume_balanced(
    template: Template | None, days: int, goal: ProgramGoal
) -> None:
    """A generated program without a session: no rule but `volume_rebalance` fires, what it
    proposes is what an approval takes (`proposed` checks it), and approved each Sunday it comes
    to an end: three sets a week, the generator's smallest muscle, are six after three."""
    request = Request(days, goal, frozenset(Equipment), 60, template)
    made = generate(request, list(LIBRARY.values()))
    content = program(
        *[
            [
                ex(p.exercise.id, p.sets, p.rep_min, p.rep_max, rest=p.rest_seconds)
                for p in day.exercises
            ]
            for day in made.days
        ],
        goal=goal,
    )
    for _sunday in range(3):
        assert {reason.rule for reason in reasons_of(review(content))} <= {"volume_rebalance"}
        assert all(row[0] == "volume_rebalance" for row in proposed(review(content)))
        content = content_after(review(content))
    assert proposed(review(content)) == []
