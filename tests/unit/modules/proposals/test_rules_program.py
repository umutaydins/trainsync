"""P9.5, ADR 0045: the four rules that judge the whole program: `low_adherence`, `goal_volume_cut`,
`template_switch` and `volume_rebalance`. Pure; the review is of Sunday 13 December 2026, its two
weeks of adherence start on 30 November and 7 December.

Each case runs the whole of `evaluate`, so what it expects is what a user would be shown.
"""

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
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
from trainsync.modules.checkin.models import CheckinStatus
from trainsync.modules.proposals.build import build
from trainsync.modules.proposals.changes import (
    AdherenceWeek,
    DeloadReason,
    GoalVolumeCutReason,
    LowAdherenceReason,
    ProposedChange,
    Reason,
    TemplateSwitchReason,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules import evaluate
from trainsync.modules.proposals.rules.values import (
    Lift,
    PastProposal,
    Review,
    Session,
    StrengthGoal,
    WeightGoal,
)
from trainsync.modules.training.models import Equipment, MovementPattern, Muscle, ProgramGoal
from trainsync.modules.training.program_diff import SetsChanged
from trainsync.modules.training.program_snapshot import ProgramSnapshot

D = Decimal
DONE, PARTIAL, SKIPPED = CheckinStatus.DONE, CheckinStatus.PARTIAL, CheckinStatus.SKIPPED
REST, SICK = CheckinStatus.REST, CheckinStatus.SICK_OR_INJURED
STRENGTH, HYPERTROPHY = ProgramGoal.STRENGTH, ProgramGoal.HYPERTROPHY
MINE, MINE_TOO = 100, 101  # custom exercises without a movement pattern
CUSTOM = {MINE: custom(MINE, Muscle.CHEST), MINE_TOO: custom(MINE_TOO, Muscle.BICEPS)}
LIFTS = {**LIBRARY, **CUSTOM}
BENCH, INCLINE, DUMBBELL_BENCH = (
    ID["bench-press"],
    ID["incline-bench-press"],
    ID["dumbbell-bench-press"],
)
FLY, LATERAL = ID["dumbbell-fly"], ID["lateral-raise"]
SQUAT, DEADLIFT, LUNGE, LEG_CURL = (
    ID["back-squat"],
    ID["deadlift"],
    ID["barbell-lunge"],
    ID["leg-curl"],
)
PRESS, ROW = ID["overhead-press"], ID["barbell-row"]
CURL, HAMMER, TRICEPS = ID["dumbbell-curl"], ID["hammer-curl"], ID["triceps-pushdown"]


def rules(made: Review) -> list[str]:
    return [reason.rule for reason in reasons_of(made)]


def answered(reason: Reason, status: ProposalStatus) -> PastProposal:
    """A proposal of an earlier Sunday with this firing. What it changed does not matter here."""
    return PastProposal(
        id=9,
        status=status,
        decided_at=None if status is ProposalStatus.EXPIRED else at(dec(7), 8),
        changes=(),
        reasons=(reason,),
        applied=frozenset(),
    )


# ---------------------------------------------------------------- low_adherence

FIRST_WEEK, SECOND_WEEK = nov(30), dec(7)


def checked(**weeks: Sequence[CheckinStatus | None]) -> dict[date, CheckinStatus]:
    """The check-ins of the two weeks, from Monday on; None: no check-in that day."""
    found: dict[date, CheckinStatus] = {}
    for name, monday in (("first", FIRST_WEEK), ("second", SECOND_WEEK)):
        for offset, status in enumerate(weeks.get(name, ())):
            if status is not None:
                found[monday + timedelta(offset)] = status
    return found


# One exercise per movement pattern, and one on a machine that the program below has no use for:
# with machines allowed, a machine comes before a bodyweight exercise.
_P = MovementPattern
SMALL = {
    number: Lift(number, f"e{number}", f"E{number}", equipment, pattern, muscle)
    for number, (pattern, equipment, muscle) in enumerate(
        (
            (_P.SQUAT, Equipment.BARBELL, Muscle.QUADS),  # 1
            (_P.HORIZONTAL_PUSH, Equipment.BARBELL, Muscle.CHEST),  # 2
            (_P.HORIZONTAL_PULL, Equipment.BARBELL, Muscle.BACK),  # 3
            (_P.HINGE, Equipment.BARBELL, Muscle.HAMSTRINGS),  # 4
            (_P.VERTICAL_PUSH, Equipment.BARBELL, Muscle.SHOULDERS),  # 5
            (_P.VERTICAL_PULL, Equipment.BODYWEIGHT, Muscle.BACK),  # 6
            (_P.LUNGE, Equipment.DUMBBELL, Muscle.QUADS),  # 7
            (_P.BICEPS, Equipment.DUMBBELL, Muscle.BICEPS),  # 8
            (_P.VERTICAL_PULL, Equipment.MACHINE, Muscle.BACK),  # 9
        ),
        start=1,
    )
} | CUSTOM

# The longest day is the first: 5 sets with 180 s of rest take 60 + 5 x 45 + 4 x 180 = 1005 s,
# 4 sets 780 s, the curls 60 + 3 x 45 + 2 x 90 = 375 s: 2160 s, 36 minutes.
FOUR_DAYS = program(
    [ex(1, 5, 3, 6, 100, rest=180), ex(5, 4, 3, 6, 40, rest=180), ex(8, 3, 6, 10, 12)],
    [ex(2, 4, 3, 6, 60, rest=180, progression="none"), ex(MINE, 3, 10, 15, 5, rest=60)],
    [ex(1, 3, 8, 10, 85)],
    [ex(4, 3, 3, 6, 120, rest=180), ex(2, 3, 3, 6, 70, rest=180)],
    goal=STRENGTH,
)
# Two of four days in the first week, one in the second, where Sunday has no check-in yet.
TWO_THEN_ONE = checked(first=(DONE, SKIPPED, PARTIAL), second=(DONE, SKIPPED))


def four(checkins: Mapping[date, CheckinStatus] = TWO_THEN_ONE, **fields: Any) -> Review:
    return review(FOUR_DAYS, **{"checkins": checkins, "lifts": SMALL, **fields})


def test_low_adherence_makes_the_program_again_with_a_day_less() -> None:
    """Three full-body days of 40 minutes, 36 rounded up to the next 5: 2400 s a day. With an
    exercise per pattern the template's days are

    - A: 1, 2, 3 (5, 4 and 4 sets, 2565 s) and the curl 8: the curl goes, then a set of 3 (225 s):
      2340 s;
    - B: 4, 5, 6, 7 (5, 4, 4, 4 sets, 3345 s): 7, 6 and 5 down to 3 sets leave 2670 s, 4 down to
      3 sets 2220 s;
    - C: 1, 2, 6, 4 and the curl 8: the same.

    6, not the machine 9: the program shows no machine. The start weight and the progression come
    from the same place of the program (1 on the third day: 85), else from the exercise's first
    place (4, and 2 with the second day's 60, not the fourth's 70), and an exercise it did not have
    has none."""
    expected = program(
        [
            ex(1, 5, 3, 6, 100, rest=180),
            ex(2, 4, 3, 6, 60, rest=180, progression="none"),
            ex(3, 3, 3, 6, None, rest=180),
        ],
        [
            ex(4, 3, 3, 6, 120, rest=180),
            ex(5, 3, 3, 6, 40, rest=180),
            ex(6, 3, 3, 6, None, rest=180),
            ex(7, 3, 3, 6, None, rest=180),
        ],
        [
            ex(1, 3, 3, 6, 85, rest=180),
            ex(2, 3, 3, 6, 60, rest=180, progression="none"),
            ex(6, 3, 3, 6, None, rest=180),
            ex(4, 3, 3, 6, 120, rest=180),
        ],
        goal=STRENGTH,
    )
    after = content_after(four())
    assert after.goal == STRENGTH
    assert [day.exercises for day in after.days] == [day.exercises for day in expected.days]


def test_fewer_days_are_one_group_for_one_reason() -> None:
    """The first week has two trained days of four, the second one; for this user, who trained on a
    Sunday in November, today counts as trained in the condition (2 of 4) and is not shown as a day
    done."""
    made = four({**TWO_THEN_ONE, nov(22): DONE})
    changes, reasons = build(made.content, evaluate(made))
    assert reasons == [
        LowAdherenceReason(
            rule="low_adherence",
            atomic=True,
            weeks=(
                AdherenceWeek(week_start=FIRST_WEEK, planned=4, done=2),
                AdherenceWeek(week_start=SECOND_WEEK, planned=4, done=1),
            ),
            action="fewer_days",
            days_per_week=4,
        )
    ]
    assert {change.reason for change in changes} == {0}
    assert proposed(made)  # the list an approval takes


def test_a_regeneration_never_changes_a_start_weight() -> None:
    """A weight a proposal changed would be the next session's (A1, A6)."""
    made = four()
    kinds = {row[1] for row in proposed(made)}
    assert "weight_changed" not in kinds
    assert "progression_changed" not in kinds


def test_the_regenerated_program_keeps_its_name_and_weeks() -> None:
    """The program's own name and weeks stay; the days have the template's names and no schedule."""
    planned = FOUR_DAYS.model_copy(
        update={
            "name": "Winter",
            "weeks": 12,
            "days": tuple(
                d.model_copy(update={"weekday": i}) for i, d in enumerate(FOUR_DAYS.days)
            ),
        }
    )
    made = review(planned, checkins=TWO_THEN_ONE, lifts=SMALL)
    after = content_after(made)
    assert (after.name, after.weeks, after.goal) == ("Winter", 12, STRENGTH)
    assert [(d.name, d.weekday, d.start_time) for d in after.days] == [
        ("Full Body A", None, None),
        ("Full Body B", None, None),
        ("Full Body C", None, None),
    ]


def test_a_regenerated_session_has_at_least_twenty_minutes() -> None:
    """Four days of one set, not two minutes each. 1200 s: of day A the curl goes, then 3 sets each
    leave 3 x 555 s, and the last of the three goes: 1110 s."""
    short = program(*[[ex(1, 1, 3, 6, 100)]] * 4, goal=STRENGTH)
    day = content_after(review(short, checkins=TWO_THEN_ONE, lifts=SMALL)).days[0]
    assert [(e.exercise_id, e.sets) for e in day.exercises] == [(1, 3), (2, 3)]


WORKED_OUT = [session(on, sets(8, 12, 10, 10, 10)) for on in (dec(2), dec(4))]


@pytest.mark.parametrize(
    ("checkins", "fields"),
    [
        pytest.param(
            checked(first=(DONE, DONE, DONE), second=(DONE, SKIPPED)), {}, id="one good week before"
        ),
        pytest.param(
            checked(first=(DONE, SKIPPED), second=(DONE, DONE, DONE)), {}, id="one good week since"
        ),
        # One check-in and two logged workouts on days without one: 3 of 4.
        pytest.param(
            checked(first=(DONE,), second=(DONE, SKIPPED)),
            {"sessions": WORKED_OUT},
            id="workouts without a check-in",
        ),
        pytest.param(checked(second=(DONE, SKIPPED)), {}, id="no check-in in the first week"),
        pytest.param(checked(first=(DONE, SKIPPED)), {}, id="no check-in in the second week"),
        pytest.param(checked(first=(SICK,) * 7, second=(DONE,)), {}, id="a week of sick days"),
        pytest.param(
            TWO_THEN_ONE,
            {"versions": (version(nov(30), FOUR_DAYS),)},
            id="a program younger than the two weeks",
        ),
        pytest.param(
            TWO_THEN_ONE,
            {
                "versions": (
                    version(nov(1), program(*[[ex(1, 3, 3, 6)]] * 3)),
                    version(dec(2), FOUR_DAYS),
                )
            },
            id="other days in the two weeks",
        ),
    ],
)
def test_adherence_stays_silent(
    checkins: Mapping[date, CheckinStatus], fields: dict[str, Any]
) -> None:
    assert "low_adherence" not in rules(four(checkins, **fields))


@pytest.mark.parametrize(
    ("checkins", "sessions", "fires"),
    [
        pytest.param({nov(22): DONE}, (), False, id="done three weeks ago"),
        pytest.param({nov(29): PARTIAL}, (), False, id="partial two weeks ago"),
        pytest.param({dec(6): DONE}, (), False, id="done last sunday"),
        pytest.param({}, (nov(29),), False, id="a workout on a sunday"),
        pytest.param({nov(29): SKIPPED}, (nov(29),), False, id="a workout on one checked skipped"),
        pytest.param({}, (), True, id="no earlier sunday"),
        pytest.param({nov(22): SKIPPED, nov(29): REST, dec(6): SICK}, (), True, id="others only"),
        pytest.param({nov(28): DONE}, (nov(27),), True, id="a friday and a saturday"),
    ],
)
def test_this_sunday_is_in_doubt_for_who_trains_on_sundays(
    checkins: Mapping[date, CheckinStatus], sessions: Sequence[date], fires: bool
) -> None:
    """Four days a week: none or one trained in the first week, two in the second, which are 3 of 4
    with this Sunday. It has no check-in at 20:00 yet, and counts as trained for a user who trained
    on one of the three before it (A37)."""
    two_weeks = checked(first=(SKIPPED,), second=(DONE, DONE, SKIPPED))
    made = four(
        {**two_weeks, **checkins}, sessions=[session(on, sets(8, 12, 10)) for on in sessions]
    )
    assert ("low_adherence" in rules(made)) is fires


@pytest.mark.parametrize(
    "versions",
    [
        pytest.param(
            (
                version(nov(1), program(*[[ex(1, 3, 3, 6)]] * 3)),
                version(nov(29), FOUR_DAYS),
            ),
            id="other days before the two weeks",
        ),
        pytest.param(
            (
                version(nov(1), program(*[[ex(1, 3, 3, 6)]] * 4)),
                version(dec(2), FOUR_DAYS),
            ),
            id="other exercises in the two weeks",
        ),
    ],
)
def test_only_a_change_of_the_days_in_the_two_weeks_silences_it(versions: object) -> None:
    assert rules(four(versions=versions)) == ["low_adherence"]


@pytest.mark.parametrize(
    ("third", "fires"),
    [pytest.param(None, True, id="two of five"), pytest.param(DONE, False, id="three of five")],
)
def test_exactly_sixty_percent_is_enough(third: CheckinStatus | None, fires: bool) -> None:
    """Five days a week, and the same two weeks, Sunday checked in as skipped."""
    five = program(*[[ex(1, 3, 3, 6, 100)]] * 5)
    week = (DONE, DONE, third, None, None, None, SKIPPED)
    made = review(five, checkins=checked(first=week, second=week), lifts=SMALL)
    assert rules(made) == (["low_adherence"] if fires else [])


def test_a_check_in_says_more_than_a_workout() -> None:
    """A workout fills only a day without a check-in, and so does Sunday's benefit of the doubt,
    which this user has since the 22nd."""
    said_no = checked(
        first=(DONE, None, SKIPPED, None, SKIPPED),
        second=(DONE, DONE, None, None, None, None, SKIPPED),
    )
    made = four({**said_no, nov(22): DONE}, sessions=WORKED_OUT)
    [reason] = reasons_of(made)
    assert isinstance(reason, LowAdherenceReason)
    assert [week.done for week in reason.weeks] == [1, 2]


def test_a_logged_workout_is_shown_as_a_day_done() -> None:
    made = four(checked(first=(DONE,), second=(DONE, SKIPPED)), sessions=WORKED_OUT[:1])
    [reason] = reasons_of(made)
    assert isinstance(reason, LowAdherenceReason)
    assert [week.done for week in reason.weeks] == [2, 1]


def test_a_workout_under_way_makes_its_day_a_trained_one() -> None:
    """Sunday's, with its first set logged at 20:00: no rule judges its sets, and the day is trained
    (A13, A28)."""
    under_way = session(SUNDAY, sets(8, 12, 10), ended=False)
    [reason] = reasons_of(four(sessions=[under_way]))
    assert isinstance(reason, LowAdherenceReason)
    assert [week.done for week in reason.weeks] == [2, 2]


SIX_DAYS = program(
    # 4 sets and 90 s: 60 + 180 + 270 = 510 s; 3 sets 375 s; 3 sets and 60 s: 315 s. 1830 s are
    # 30.5 minutes, less 15 is under 20: 1200 s. The pushdown and the raise go: 1200 s are left.
    [
        ex(BENCH, 4, 8, 12, 60),
        ex(PRESS, 3, 8, 12, 40),
        ex(FLY, 3, 10, 15, 12, rest=60),
        ex(LATERAL, 3, 10, 15, 8, rest=60),
        ex(TRICEPS, 3, 10, 15, 20, rest=60),
    ],
    # 1005 + 780 + 780 + 375 = 2940 s, 49 minutes: 34, 2040 s. The leg curl goes (2565), then a set
    # each of the lunge and the deadlift (2115), and one of the squat (1890).
    [
        ex(SQUAT, 5, 3, 6, 100, rest=180),
        ex(DEADLIFT, 4, 3, 6, 120, rest=180),
        ex(LUNGE, 4, 3, 6, 40, rest=180),
        ex(LEG_CURL, 3, 6, 10, 30),
    ],
    # 315 + 510 + 375 + 510 = 1710 s, 28.5 minutes: 1200 s. The exercise without a pattern is the
    # accessory (A6): it goes (1395), then a set each of the row and the bench press (1125).
    [
        ex(MINE, 3, 10, 15, 5, rest=60),
        ex(BENCH, 4, 8, 12, 60),
        ex(PRESS, 3, 8, 12, 40),
        ex(ROW, 4, 8, 12, 60),
    ],
    # 8 sets and 120 s: 1260 s, 21 minutes, too long for 20. A day never loses its only exercise.
    [ex(CURL, 8, 8, 12, 12, rest=120)],
    # 5 and 6 minutes: as short as they can be.
    [ex(CURL, 3, 10, 15, 12, rest=60)],
    [ex(LATERAL, 3, 8, 12, 8)],
)


def test_low_adherence_without_a_template_makes_shorter_sessions() -> None:
    """No template has five days, so six stay six, each with 15 minutes less but at least 20."""
    made = review(SIX_DAYS, checkins=TWO_THEN_ONE, lifts=LIFTS)
    days = [[(e.exercise_id, e.sets) for e in day.exercises] for day in content_after(made).days]
    assert days == [
        [(BENCH, 4), (PRESS, 3), (FLY, 3)],
        [(SQUAT, 4), (DEADLIFT, 3), (LUNGE, 3)],
        [(BENCH, 3), (PRESS, 3), (ROW, 3)],
        [(CURL, 8)],
        [(CURL, 3)],
        [(LATERAL, 3)],
    ]
    [reason] = reasons_of(made)
    assert isinstance(reason, LowAdherenceReason)
    assert (reason.action, reason.atomic, reason.days_per_week) == ("shorter_sessions", True, 6)
    assert proposed(made)


def test_a_shorter_session_keeps_the_first_of_an_exercise_planned_twice() -> None:
    """780 s of squats, 375 of the fly and 60 + 90 + 90 = 240 of its second place: 1395 s, 23
    minutes, so 20. The last accessory goes: 1155 s."""
    day = [ex(SQUAT, 4, 3, 6, 100, rest=180), ex(FLY, 3, 10, 15, 12), ex(FLY, 2, 12, 15, 8)]
    never = checked(first=(SKIPPED,), second=(*(None,) * 6, SKIPPED))
    after = content_after(review(program(day), checkins=never))
    assert list(after.days[0].exercises) == day[:2]


def test_sessions_that_cannot_be_shorter_are_no_proposal() -> None:
    """Two days of a few minutes: the same program comes out, so nothing fires (A16)."""
    short = program([ex(SQUAT, 3, 5, 8, 100)], [ex(BENCH, 3, 5, 8, 60)])
    made = review(short, checkins=checked(first=(SKIPPED,), second=(SKIPPED,)))
    assert rules(made) == []


LOW = LowAdherenceReason(
    rule="low_adherence",
    atomic=True,
    weeks=(AdherenceWeek(week_start=nov(23), planned=4, done=1),) * 2,
    action="fewer_days",
    days_per_week=4,
)
SWITCH = TemplateSwitchReason(rule="template_switch", atomic=False, goal_id=8, exercise_id=SQUAT)
CUT = GoalVolumeCutReason(
    rule="goal_volume_cut",
    atomic=False,
    goal_id=7,
    trend_kg=D(80),
    target_kg=D(75),
    strength_change_pct=-6.0,
)


# ---------------------------------------------------------------- goal_volume_cut

LOSING: dict[str, Any] = {"weight_goal": WeightGoal(7, D(75)), "trend_kg": D("80.00")}
CUTTING = program(
    [ex(SQUAT, 4, 3, 5, 80), ex(LEG_CURL, 3, 8, 12, 30), ex(MINE, 3, 8, 12, 10)],
    [ex(BENCH, 3, 6, 8, 60), ex(CURL, 2, 8, 12, 10)],
)


def drops(
    *changes: tuple[int, int, tuple[float, int], tuple[float, int]],
) -> list[Session]:
    """Per lift: its day, and the best set of each half of the 28 days."""
    return [
        session(on, sets(exercise_id, kg, reps), day=day)
        for exercise_id, day, first, second in changes
        for on, (kg, reps) in ((nov(18), first), (dec(8), second))
    ]


# Squat 90 kg for 5 (105.00), then 85 for 5 (99.17): -5.55 %. Bench press 75 kg for 8 (95.00), then
# 70 for 8 (88.67): -6.66 %. The median of the two is -6.11 %.
BOTH_FELL = drops((SQUAT, 0, (90, 5), (85, 5)), (BENCH, 1, (75, 8), (70, 8)))


def test_strength_that_falls_on_the_way_to_a_lower_weight_cuts_the_volume() -> None:
    """One set less wherever there are three or more; the two sets of curls stay, and no weight
    moves. The hamstrings and the biceps have fewer than six sets a week, and get none (A15)."""
    made = review(CUTTING, BOTH_FELL, lifts=LIFTS, **LOSING)
    assert proposed(made) == [
        ("goal_volume_cut", "sets_changed", 0, 0, 4, 3),
        ("goal_volume_cut", "sets_changed", 0, 1, 3, 2),
        ("goal_volume_cut", "sets_changed", 0, 2, 3, 2),
        ("goal_volume_cut", "sets_changed", 1, 0, 3, 2),
    ]
    assert reasons_of(made) == [
        GoalVolumeCutReason(
            rule="goal_volume_cut",
            atomic=False,
            goal_id=7,
            trend_kg=D("80.00"),
            target_kg=D(75),
            strength_change_pct=-6.1,
        )
    ]


def lifts_of(*percent: float) -> list[Session]:
    """Squat, bench press and barbell row: a single of 100 kg, then one this many percent off."""
    places = ((SQUAT, 0), (BENCH, 1), (ROW, 2))
    return drops(
        *[(i, d, (100, 1), (100 + p, 1)) for (i, d), p in zip(places, percent, strict=False)]
    )


SINGLES = program(*[[ex(i, 3, 1, 3, 80)] for i in (SQUAT, BENCH, ROW)])


@pytest.mark.parametrize(
    ("percent", "fires"),
    [
        pytest.param((-5, -5), True, id="5.00 %"),
        pytest.param((-4.75, -5), False, id="4.88 %"),
        # Their mean is -5.83 %.
        pytest.param((-3, -4, -10.5), False, id="a median of 4 %"),
        pytest.param((-10,), False, id="one lift"),
    ],
)
def test_the_median_of_two_lifts_or_more_decides(percent: Sequence[float], fires: bool) -> None:
    made = review(SINGLES, lifts_of(*percent), **LOSING)
    assert rules(made) == (["goal_volume_cut"] if fires else [])


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({**LOSING, "weight_goal": WeightGoal(7, D(85))}, id="a goal to gain"),
        pytest.param({**LOSING, "weight_goal": WeightGoal(7, D("80.00"))}, id="a goal reached"),
        pytest.param({**LOSING, "weight_goal": None}, id="no weight goal"),
        pytest.param({**LOSING, "trend_kg": None}, id="no trend weight"),
        pytest.param(
            {**LOSING, "past": (answered(CUT, ProposalStatus.REJECTED),)}, id="answered before"
        ),
    ],
)
def test_the_volume_stays(fields: dict[str, Any]) -> None:
    assert "goal_volume_cut" not in rules(review(CUTTING, BOTH_FELL, lifts=LIFTS, **fields))


@pytest.mark.parametrize(
    ("second", "reason"),
    [
        pytest.param((LEG_CURL, 0, (40, 10), (30, 10)), "an accessory", id="an accessory"),
        pytest.param((MINE, 0, (20, 10), (15, 10)), "no pattern", id="a custom exercise"),
        pytest.param((PRESS, None, (50, 5), (40, 5)), "not planned", id="a lift not planned"),
        # 13 reps at the top weight give no e1RM (A11).
        pytest.param((BENCH, 1, (75, 8), (60, 13)), "no e1RM", id="a lift without an e1rm"),
        pytest.param((BENCH, 1, (0, 8), (0, 6)), "no load", id="a lift without a load"),
    ],
)
def test_only_planned_compound_lifts_with_an_e1rm_count(
    second: tuple[int, int, tuple[float, int], tuple[float, int]], reason: str
) -> None:
    """The squat fell by 5.55 % and needs a second lift beside it."""
    sessions = drops((SQUAT, 0, (90, 5), (85, 5)), second)
    assert "goal_volume_cut" not in rules(review(CUTTING, sessions, lifts=LIFTS, **LOSING)), reason


@pytest.mark.parametrize(
    ("middle", "fires"),
    [pytest.param(nov(29), True, id="first half"), pytest.param(nov(30), False, id="second half")],
)
def test_the_halves_meet_between_the_second_and_the_third_week(middle: date, fires: bool) -> None:
    """The good session of both lifts in the middle: in the first half it is what the later ones
    fell from, in the second half there is nothing before it."""
    sessions = [
        session(on, sets(SQUAT, kg, 5), sets(BENCH, less, 8))
        for on, kg, less in ((middle, 90, 75), (dec(8), 85, 70))
    ]
    assert rules(review(CUTTING, sessions, lifts=LIFTS, **LOSING))[:1] == (
        ["goal_volume_cut"] if fires else ["volume_rebalance"]
    )


@pytest.mark.parametrize(("ended", "fires"), [(False, False), (True, True)])
def test_a_workout_under_way_is_no_fall_of_strength(ended: bool, fires: bool) -> None:
    """The second half has Sunday's workout alone, so far with a light set of each lift (A28)."""
    sessions = [
        session(nov(18), sets(SQUAT, 90, 5), sets(BENCH, 75, 8)),
        session(SUNDAY, sets(SQUAT, 60, 5), sets(BENCH, 50, 8), ended=ended),
    ]
    made = review(CUTTING, sessions, lifts=LIFTS, **LOSING)
    assert ("goal_volume_cut" in rules(made)) is fires


# ---------------------------------------------------------------- template_switch

FOR_SQUAT: dict[str, Any] = {"strength_goal": StrengthGoal(8, SQUAT)}
MUSCLE = program(
    [
        ex(BENCH, 4, 8, 12, 60),
        ex(PRESS, 3, 8, 12, 40),
        ex(MINE, 3, 10, 15, 5, rest=60),
        ex(LATERAL, 3, 10, 15, 8, rest=60),
    ],
    [ex(CURL, 3, 10, 15, 12, rest=60), ex(SQUAT, 4, 8, 12, 80), ex(DEADLIFT, 3, 3, 6, 100)],
    goal=HYPERTROPHY,
)


def test_a_strength_goal_switches_a_hypertrophy_program() -> None:
    """The generator's strength doses by role: the day's first compound 5 x 3-6, the others 4 x 3-6,
    both with 180 s, accessories 3 x 6-10 with 90 s. The exercise without a pattern keeps its own,
    and no weight moves."""
    made = review(MUSCLE, lifts=LIFTS, **FOR_SQUAT)
    assert content_after(made) == program(
        [
            ex(BENCH, 5, 3, 6, 60, rest=180),
            ex(PRESS, 4, 3, 6, 40, rest=180),
            ex(MINE, 3, 10, 15, 5, rest=60),
            ex(LATERAL, 3, 6, 10, 8, rest=90),
        ],
        [
            ex(CURL, 3, 6, 10, 12, rest=90),
            ex(SQUAT, 5, 3, 6, 80, rest=180),
            ex(DEADLIFT, 4, 3, 6, 100, rest=180),
        ],
        goal=STRENGTH,
    )
    assert reasons_of(made) == [SWITCH]
    assert proposed(made)[0] == ("template_switch", "goal_changed", -1, -1, HYPERTROPHY, STRENGTH)


@pytest.mark.parametrize(
    ("content", "fields"),
    [
        pytest.param(MUSCLE, {}, id="no strength goal"),
        pytest.param(MUSCLE, LOSING, id="only a weight goal"),
        pytest.param(
            MUSCLE.model_copy(update={"goal": ProgramGoal.GENERAL}), FOR_SQUAT, id="a general plan"
        ),
        pytest.param(
            MUSCLE.model_copy(update={"goal": STRENGTH}), FOR_SQUAT, id="a strength program"
        ),
        pytest.param(
            MUSCLE,
            {**FOR_SQUAT, "past": (answered(SWITCH, ProposalStatus.REJECTED),)},
            id="answered before",
        ),
    ],
)
def test_the_template_stays(content: ProgramSnapshot, fields: dict[str, Any]) -> None:
    assert "template_switch" not in rules(review(content, lifts=LIFTS, **fields))


# ---------------------------------------------------------------- at most once in four reviews


@pytest.mark.parametrize("status", [ProposalStatus.EXPIRED, ProposalStatus.APPROVED])
def test_any_answer_or_none_keeps_low_adherence_silent(status: ProposalStatus) -> None:
    assert "low_adherence" not in rules(four(past=(answered(LOW, status),)))


def test_another_rule_s_firing_keeps_nothing_silent() -> None:
    assert rules(four(past=(answered(SWITCH, ProposalStatus.REJECTED),))) == ["low_adherence"]


# ---------------------------------------------------------------- volume_rebalance


def chest(bench: int, *others: tuple[int, int]) -> ProgramSnapshot:
    """Bench press and these exercises, on two days."""
    return program([ex(BENCH, bench, 5, 8, 60)], [ex(i, count, 10, 15) for i, count in others])


def test_a_muscle_below_six_sets_gets_one_more() -> None:
    """Chest: 3 + 2 = 5 sets. The fly is the accessory."""
    made = review(chest(3, (FLY, 2)))
    assert proposed(made) == [("volume_rebalance", "sets_changed", 1, 0, 2, 3)]
    assert reasons_of(made) == [
        VolumeRebalanceReason(
            rule="volume_rebalance", atomic=False, muscle=Muscle.CHEST, weekly_sets=5, bound=6
        )
    ]


def test_a_muscle_above_twenty_four_sets_loses_one() -> None:
    """Biceps: 9 + 10 + 8 = 27 sets. The curl with the most loses one."""
    arms = program([ex(CURL, 9, 10, 15), ex(HAMMER, 10, 10, 15)], [ex(CURL, 8, 10, 15)])
    made = review(arms)
    assert proposed(made) == [("volume_rebalance", "sets_changed", 0, 1, 10, 9)]
    assert [(r.weekly_sets, r.bound) for r in reasons_of(made) if r.rule == "volume_rebalance"] == [
        (27, 24)
    ]


def test_the_first_of_equal_accessories_changes() -> None:
    cable = ID["cable-fly"]
    below = review(chest(3, (FLY, 1), (cable, 1)))
    assert proposed(below) == [("volume_rebalance", "sets_changed", 1, 0, 1, 2)]
    above = review(chest(7, (FLY, 9), (cable, 9)))
    assert proposed(above) == [("volume_rebalance", "sets_changed", 1, 0, 9, 8)]


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(chest(3, (FLY, 3)), id="six"),
        pytest.param(chest(10, (INCLINE, 10), (FLY, 4)), id="twenty-four"),
        pytest.param(chest(3, (INCLINE, 2)), id="no accessory below"),
        pytest.param(chest(10, (INCLINE, 10), (DUMBBELL_BENCH, 5)), id="no accessory above"),
        # The custom exercise counts for the muscle and has no role.
        pytest.param(chest(3, (MINE, 2)), id="a custom exercise"),
        pytest.param(chest(10, (INCLINE, 10), (MINE, 5)), id="too much of a custom exercise"),
        pytest.param(chest(10, (INCLINE, 10), (MINE, 4), (FLY, 1)), id="one set of the accessory"),
    ],
)
def test_the_balance_stays(content: ProgramSnapshot) -> None:
    assert proposed(review(content, lifts=LIFTS)) == []


CHEST_FIVE = chest(3, (FLY, 2))
MORE_FLY = [("volume_rebalance", "sets_changed", 1, 0, 2, 3)]
EXPIRED, APPROVED, REJECTED = (
    ProposalStatus.EXPIRED,
    ProposalStatus.APPROVED,
    ProposalStatus.REJECTED,
)


@pytest.mark.parametrize("status", [EXPIRED, APPROVED, REJECTED])
@pytest.mark.parametrize("reason", [CUT, LOW], ids=["a volume cut", "a low adherence"])
def test_no_set_is_added_after(reason: Reason, status: ProposalStatus) -> None:
    """Whatever became of it: the strength was falling (A29), or the user trained fewer days than
    the program has (A38)."""
    assert proposed(review(CHEST_FIVE, past=(answered(reason, status),))) == []


def test_another_earlier_proposal_leaves_the_balance_alone() -> None:
    assert proposed(review(CHEST_FIVE, past=(answered(SWITCH, REJECTED),))) == MORE_FLY


@pytest.mark.parametrize("reason", [CUT, LOW], ids=["a volume cut", "a low adherence"])
def test_a_set_above_the_bound_still_goes_after(reason: Reason) -> None:
    """Chest: 10 + 10 + 5 = 25 sets, one too many also then."""
    made = review(chest(10, (INCLINE, 10), (FLY, 5)), past=(answered(reason, APPROVED),))
    assert proposed(made) == [("volume_rebalance", "sets_changed", 1, 1, 5, 4)]


def _set(exercise_id: int, day: int, before: int, after: int) -> SetsChanged:
    return SetsChanged(
        type="sets_changed",
        day_index=day,
        position=0,
        exercise_id=exercise_id,
        before=before,
        after=after,
    )


def deloaded(exercise_id: int, day: int = 0, *, applied: bool = True) -> PastProposal:
    """Last Sunday's deload of a lift on that day, from 4 sets to 3: approved, or rejected."""
    reason = DeloadReason(
        rule="deload",
        atomic=False,
        exercise_id=exercise_id,
        trigger="missed_rep_min",
        rep_min=5,
        reps=((5, 5, 4), (5, 5, 4)),
        from_kg=D(100),
        to_kg=D(90),
    )
    return PastProposal(
        id=9,
        status=APPROVED if applied else REJECTED,
        decided_at=at(dec(7), 8),
        changes=(ProposedChange(change=_set(exercise_id, day, 4, 3), reason=0, minor=False),),
        reasons=(reason,),
        applied=frozenset({0}) if applied else frozenset(),
    )


@pytest.mark.parametrize(
    ("content", "past", "fires"),
    [
        pytest.param(CHEST_FIVE, deloaded(BENCH), False, id="the set is off"),
        pytest.param(CHEST_FIVE, deloaded(BENCH, applied=False), True, id="a rejected deload"),
        # The user made it 2 sets, and the fly 3.
        pytest.param(chest(2, (FLY, 3)), deloaded(BENCH), True, id="other sets since"),
        pytest.param(CHEST_FIVE, deloaded(BENCH, 1), True, id="another day's deload"),
    ],
)
def test_the_set_of_a_deload_stays_off(
    content: ProgramSnapshot, past: PastProposal, fires: bool
) -> None:
    """`deload_end` gives it back once the deload was trained, and no session is logged here
    (A29). Chest has 5 sets."""
    assert bool(proposed(review(content, past=(past,)))) is fires


def test_a_deload_holds_the_set_of_its_own_muscle_alone() -> None:
    """The squat's set is off, and chest has 3 + 2 = 5 sets."""
    plan = program([ex(SQUAT, 3, 5, 8, 90)], [ex(BENCH, 3, 5, 8, 60), ex(FLY, 2, 10, 15)])
    assert proposed(review(plan, past=(deloaded(SQUAT),))) == [
        ("volume_rebalance", "sets_changed", 1, 1, 2, 3)
    ]


def test_a_deload_keeps_nothing_above_the_bound() -> None:
    """Chest: 3 + 10 + 10 + 2 = 25 sets, the bench press one of them off."""
    plan = chest(3, (INCLINE, 10), (DUMBBELL_BENCH, 10), (FLY, 2))
    assert proposed(review(plan, past=(deloaded(BENCH),))) == [
        ("volume_rebalance", "sets_changed", 1, 2, 2, 1)
    ]


def balanced(
    status: ProposalStatus, *muscles: Muscle, applied: frozenset[int] = frozenset()
) -> PastProposal:
    """Last Sunday's proposal of a set for each of the muscles, and which the user took."""
    return PastProposal(
        id=9,
        status=status,
        decided_at=None if status is EXPIRED else at(dec(7), 8),
        changes=tuple(
            ProposedChange(change=_set(FLY, number, 1, 2), reason=number, minor=False)
            for number, _ in enumerate(muscles)
        ),
        reasons=tuple(
            VolumeRebalanceReason(
                rule="volume_rebalance", atomic=False, muscle=muscle, weekly_sets=4, bound=6
            )
            for muscle in muscles
        ),
        applied=applied,
    )


CHEST, BICEPS = Muscle.CHEST, Muscle.BICEPS


@pytest.mark.parametrize(
    ("past", "fires"),
    [
        pytest.param(balanced(REJECTED, CHEST), False, id="rejected"),
        pytest.param(
            balanced(APPROVED, BICEPS, CHEST, applied=frozenset({0})),
            False,
            id="approved without it",
        ),
        pytest.param(balanced(EXPIRED, CHEST), True, id="expired"),
        pytest.param(
            balanced(APPROVED, BICEPS, CHEST, applied=frozenset({1})), True, id="approved"
        ),
        pytest.param(balanced(REJECTED, BICEPS), True, id="another muscle rejected"),
    ],
)
def test_a_muscle_the_user_declined_is_left_alone(past: PastProposal, fires: bool) -> None:
    """For three reviews; a proposal nobody answered says nothing, and after an approval the next
    set may follow (A32)."""
    assert proposed(review(CHEST_FIVE, past=(past,))) == (MORE_FLY if fires else [])


def test_a_muscle_declined_above_the_bound_is_left_alone_too() -> None:
    too_much = chest(10, (INCLINE, 10), (FLY, 5))
    assert proposed(review(too_much, past=(balanced(REJECTED, CHEST),))) == []


def test_each_muscle_gets_its_own_firing() -> None:
    """Biceps 3 sets, chest 4, shoulders 8 with the press."""
    plan = program(
        [ex(BENCH, 3, 5, 8), ex(PRESS, 8, 5, 8)], [ex(CURL, 3, 10, 15), ex(FLY, 1, 10, 15)]
    )
    assert proposed(review(plan)) == [
        ("volume_rebalance", "sets_changed", 1, 0, 3, 4),
        ("volume_rebalance", "sets_changed", 1, 1, 1, 2),
    ]


def test_a_day_without_exercises_is_left_alone() -> None:
    """A day kept for running, in a program whose sessions could be shorter."""
    made = review(program([]), checkins=checked(first=(SKIPPED,), second=(*(None,) * 6, SKIPPED)))
    assert proposed(made) == []


def test_a_program_without_days_gets_nothing() -> None:
    """Migration 0026 wrote such versions (`ProgramWithoutDaysError`)."""
    assert rules(review(program(), checkins=TWO_THEN_ONE, **LOSING)) == []
