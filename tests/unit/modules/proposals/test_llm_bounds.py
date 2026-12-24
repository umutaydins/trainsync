"""P9.7, ADR 0047: what a draft may change. Each code of a change that is left out, on its bound and
one step past it; changes that stand alone and not together; what a kept change becomes. Pure; the
drafts are asked for on Sunday 13 December 2026, the day of every review in `reviews.py`.

The entries are what a model's answer holds, read as the real one is.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from tests.support.reviews import (
    ID,
    LIBRARY,
    SUNDAY,
    at,
    custom,
    dec,
    ex,
    nov,
    program,
    review,
    session,
    sets,
    version,
)
from trainsync.integrations.anthropic.draft_schema import DRAFT_SCHEMA
from trainsync.modules.proposals.apply import apply
from trainsync.modules.proposals.build import build
from trainsync.modules.proposals.changes import (
    AdherenceWeek,
    DeloadReason,
    GoalVolumeCutReason,
    LlmDraftReason,
    LowAdherenceReason,
    ProposedChange,
    Reason,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.llm import bounds
from trainsync.modules.proposals.llm.bounds import Judged, judge, offered
from trainsync.modules.proposals.llm.changes import read
from trainsync.modules.proposals.llm.schemas import LeftOutChange
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules.values import PastProposal, Review
from trainsync.modules.training.models import Equipment, MovementPattern, Muscle, ProgramGoal
from trainsync.modules.training.program_diff import SetsChanged
from trainsync.modules.training.program_schemas import ProgramIn
from trainsync.modules.training.program_snapshot import ProgramSnapshot

D = Decimal
BENCH, INCLINE, DB_BENCH = ID["bench-press"], ID["incline-bench-press"], ID["dumbbell-bench-press"]
MACHINE_PRESS, PUSH_UP = ID["machine-chest-press"], ID["push-up"]
FLY, CABLE_FLY = ID["dumbbell-fly"], ID["cable-fly"]
SQUAT, LEG_EXTENSION = ID["back-squat"], ID["leg-extension"]
ROW, DB_ROW, CHIN_UP = ID["barbell-row"], ID["dumbbell-row"], ID["chin-up"]
CURL, HAMMER, PLANK = ID["dumbbell-curl"], ID["hammer-curl"], ID["plank"]
MINE, MY_PRESS = 900, 901
LIFTS = {
    **LIBRARY,
    MINE: custom(MINE, Muscle.CHEST),
    MY_PRESS: custom(MY_PRESS, Muscle.CHEST, Equipment.BARBELL, MovementPattern.HORIZONTAL_PUSH),
}
STRENGTH, HYPERTROPHY = ProgramGoal.STRENGTH, ProgramGoal.HYPERTROPHY


def set_(day: int, place: int, count: int) -> dict[str, Any]:
    return {"type": "sets", "day": day, "place": place, "sets": count}


def reps(day: int, place: int, low: int, high: int) -> dict[str, Any]:
    return {"type": "reps", "day": day, "place": place, "rep_min": low, "rep_max": high}


def rest(day: int, place: int, seconds: int) -> dict[str, Any]:
    return {"type": "rest", "day": day, "place": place, "rest_seconds": seconds}


def swap(day: int, place: int, exercise_id: int) -> dict[str, Any]:
    return {"type": "swap", "day": day, "place": place, "exercise_id": exercise_id}


def drafted(made: Review, *entries: object) -> Judged:
    return judge(made, read(entries))


def codes(made: Review, *entries: object) -> list[str]:
    return [change.code for change in drafted(made, *entries).left_out]


def content(made: Review, *entries: object) -> ProgramSnapshot:
    """The program with the whole draft, made as an approval makes it. None may be left out."""
    judged = drafted(made, *entries)
    assert judged.left_out == []
    changes, _ = build(made.content, judged.firings)
    after = apply(made.content, [change.change for change in changes])
    ProgramIn.model_validate(after.model_dump())
    return after


def stands(made: Review, *entries: object) -> bool:
    return codes(made, *entries) == []


def week(*counts: int, exercise_ids: Sequence[int] = (BENCH, INCLINE, DB_BENCH, FLY)) -> Review:
    """One day whose exercises are all for the chest, with these sets."""
    planned = [ex(i, n, 8, 12) for i, n in zip(exercise_ids, counts, strict=False)]
    return review(program(planned), lifts=LIFTS)


# A chest of 8 sets a week and a back of 8, on two days; the curls are planned twice on the second.
TWO_DAYS = program(
    [ex(BENCH, 4, 8, 12), ex(ROW, 4, 8, 12)],
    [ex(FLY, 4, 10, 15), ex(DB_ROW, 4, 8, 12), ex(CURL, 3, 10, 15), ex(CURL, 3, 8, 12)],
)


# ---------------------------------------------------------------- what can be read


@pytest.mark.parametrize(
    "entry",
    [
        None,
        "sets",
        4,
        [],
        {},
        {"type": "sets", "day": 0, "place": 0},
        {"type": "weight", "day": 0, "place": 0, "start_weight_kg": 200},
        {**set_(0, 0, 3), "start_weight_kg": 200},
        {**set_(0, 0, 3), "type": ["sets"]},
        set_(0, 0, "3"),  # type: ignore[arg-type]
        set_(0, 0, 3.0),  # type: ignore[arg-type]
        set_(0, True, 3),
        set_(0, 0, None),  # type: ignore[arg-type]
        {"type": "reps", "day": 0, "place": 0, "rep_min": 6, "rep_max": float("nan")},
        {"type": "sets_changed", "day_index": 0, "position": 0, "before": 4, "after": 3},
    ],
)
def test_an_entry_of_another_form_is_left_out_and_the_others_stand(entry: object) -> None:
    judged = drafted(review(TWO_DAYS), entry, set_(0, 0, 3))
    assert judged.left_out == [LeftOutChange(code="unreadable")]
    assert len(judged.firings) == 1


def test_the_case_of_the_kind_is_not_the_schema_s_promise() -> None:
    assert stands(
        review(TWO_DAYS), {**set_(0, 0, 3), "type": "Sets"}, {**rest(0, 0, 60), "type": "REST"}
    )


def test_a_list_of_thousands_is_judged_like_any_other() -> None:
    huge = 10**400
    entries: list[object] = [
        *(set_(0, 0, n % 9 - 2) for n in range(3000)),
        *(reps(day, day, -day, huge) for day in range(-500, 500)),
        *(swap(1, 0, huge + n) for n in range(1000)),
        set_(huge, -huge, huge),
        {"type": "sets" * 10_000},
        [[[[]]]] * 1000,
    ]
    judged = drafted(review(TWO_DAYS), *entries)
    assert len(judged.left_out) + 1 == len(entries)
    [firing] = judged.firings
    assert len(firing.changes) == 1


# ---------------------------------------------------------------- the place


@pytest.mark.parametrize(
    ("day", "place", "there"),
    [(0, 0, True), (1, 1, True), (2, 0, False), (0, 2, False), (-1, 0, False), (0, -1, False)],
)
def test_a_place_the_program_does_not_have(day: int, place: int, there: bool) -> None:
    judged = drafted(review(TWO_DAYS), rest(day, place, 60))
    assert judged.left_out == ([] if there else [LeftOutChange(type="rest", code="unknown_place")])


def test_an_exercise_its_day_plans_twice_is_left_alone() -> None:
    made = review(TWO_DAYS)
    assert codes(made, rest(1, 2, 60), rest(1, 3, 60)) == ["planned_twice", "planned_twice"]
    assert stands(made, rest(1, 1, 60))  # its neighbour is not
    on_two_days = program([ex(CURL, 3, 8, 12)], [ex(CURL, 3, 8, 12)])
    assert stands(review(on_two_days), rest(0, 0, 60), rest(1, 0, 75))


def test_one_change_of_a_kind_at_a_place_and_a_swap_beside_none() -> None:
    made = review(TWO_DAYS)
    assert stands(made, set_(0, 0, 3), reps(0, 0, 6, 10), rest(0, 0, 120))
    assert codes(made, set_(0, 0, 3), set_(0, 0, 5)) == ["changed_already"]
    assert codes(made, swap(0, 0, INCLINE), rest(0, 0, 120)) == ["changed_already"]
    assert codes(made, rest(0, 0, 120), swap(0, 0, INCLINE)) == ["changed_already"]
    # One that did not stand changed nothing there.
    assert codes(made, set_(0, 0, 9), set_(0, 0, 3)) == ["sets_out_of_range"]


def test_eight_places_and_no_ninth() -> None:
    nine = program([ex(i, 3, 8, 12) for i in range(20, 29)])
    places = [rest(0, place, 60) for place in range(9)]
    assert codes(review(nine), *places) == ["draft_full"]
    # At the eight another kind still has room.
    assert codes(review(nine), *places, reps(0, 7, 6, 10), reps(0, 8, 6, 10)) == ["draft_full"] * 2


def test_what_the_program_has_already_is_no_change() -> None:
    made = review(TWO_DAYS)
    same = [set_(0, 0, 4), reps(0, 0, 8, 12), rest(0, 0, 90), swap(0, 0, BENCH)]
    assert codes(made, *same) == ["no_change"] * 4


# ---------------------------------------------------------------- sets


def test_one_to_five_sets() -> None:
    # 11 for the chest: the bounds of the week leave room both ways.
    assert stands(week(4, 4, 3), set_(0, 0, 5))
    assert stands(week(4, 4, 3), set_(0, 0, 1))
    for count in (-1, 0, 6, 100):
        assert codes(week(4, 4, 3), set_(0, 0, count)) == ["sets_out_of_range"], count


def test_a_muscle_does_not_go_above_24_sets_a_week() -> None:
    assert stands(week(3, 10, 9), set_(0, 0, 5))  # 22 to 24
    assert codes(week(4, 10, 9), set_(0, 0, 5)) == []  # 23 to 24
    assert codes(week(4, 10, 10), set_(0, 0, 5)) == ["weekly_sets_above"]  # 24 to 25
    # One that is above already may come down, also to a number that is still above.
    assert stands(week(4, 10, 10, 10), set_(0, 0, 1))


def test_a_muscle_is_not_cut_below_6_sets_a_week() -> None:
    assert stands(week(4, 4), set_(0, 0, 2))  # 8 to 6
    assert codes(week(4, 4), set_(0, 0, 1)) == ["weekly_sets_below"]  # 8 to 5
    assert codes(week(3, 2), set_(0, 0, 2)) == ["weekly_sets_below"]  # 5 to 4: further below
    assert stands(week(1, 2), set_(0, 0, 3))  # 3 to 5: nearer


def test_at_most_2_sets_more_than_seven_days_ago() -> None:
    assert stands(week(3, 3, 3), set_(0, 0, 5))  # 9 to 11
    assert codes(week(2, 4, 3), set_(0, 0, 5)) == ["weekly_rise"]  # 9 to 12


@pytest.mark.parametrize(
    ("edited", "left_out"),
    [(dec(6), []), (dec(7), ["weekly_rise"])],
    ids=["seven days before", "six days before"],
)
def test_the_rise_counts_from_the_program_of_seven_days_before(
    edited: date, left_out: list[str]
) -> None:
    """3 sets for the chest until the user's own edit, 5 since: 7 are two more than one of them."""
    before = program([ex(BENCH, 3, 8, 12)])
    now = program([ex(BENCH, 3, 8, 12), ex(FLY, 2, 8, 12)])
    made = review(now, versions=(version(nov(1), before), version(edited, now)))
    assert codes(made, set_(0, 1, 4)) == left_out


def test_what_was_cut_within_the_week_can_come_back_with_two_more() -> None:
    before = program([ex(BENCH, 4, 8, 12), ex(FLY, 4, 8, 12)])
    now = program([ex(BENCH, 3, 8, 12), ex(FLY, 2, 8, 12)])
    made = review(now, versions=(version(nov(1), before), version(dec(11), now)))
    assert stands(made, set_(0, 0, 5), set_(0, 1, 5))  # 5 to 10, and it was 8
    assert codes(review(now), set_(0, 0, 5), set_(0, 1, 5)) == ["weekly_rise"]


def test_a_younger_program_counts_from_its_beginning() -> None:
    now = program([ex(BENCH, 4, 8, 12)])
    for began, left_out in ((3, []), (2, ["weekly_rise"])):
        first = program([ex(BENCH, began, 8, 12)])
        made = review(now, versions=(version(dec(9), first), version(dec(11), now)))
        assert codes(made, set_(0, 0, 5)) == left_out


def test_an_exercise_of_an_older_version_that_is_gone_counts_for_nothing() -> None:
    """It can be one of the user's own without a pattern, which the review does not read."""
    before = program([ex(999, 4, 8, 12), ex(BENCH, 3, 8, 12)])
    now = program([ex(BENCH, 3, 8, 12)])
    made = review(now, versions=(version(nov(1), before), version(dec(11), now)))
    assert stands(made, set_(0, 0, 5))


# ---------------------------------------------------------------- more sets, held back


def past(reason: Reason, *changes: SetsChanged, applied: bool = True) -> PastProposal:
    """A proposal of Sunday 6 December with one reason."""
    return PastProposal(
        id=9,
        status=ProposalStatus.APPROVED if applied else ProposalStatus.REJECTED,
        decided_at=at(dec(6), 21),
        changes=tuple(ProposedChange(change=c, reason=0, minor=False) for c in changes),
        reasons=(reason,),
        applied=frozenset(range(len(changes))) if applied else frozenset(),
    )


def fewer(exercise_id: int, day: int, before: int, after: int) -> SetsChanged:
    return SetsChanged(
        type="sets_changed",
        day_index=day,
        position=0,
        exercise_id=exercise_id,
        before=before,
        after=after,
    )


VOLUME_CUT = GoalVolumeCutReason(
    rule="goal_volume_cut",
    atomic=False,
    goal_id=1,
    target_kg=D(75),
    trend_kg=D(80),
    strength_change_pct=-5.9,
)
LOW_ADHERENCE = LowAdherenceReason(
    rule="low_adherence",
    atomic=True,
    weeks=(
        AdherenceWeek(week_start=nov(23), planned=3, done=1),
        AdherenceWeek(week_start=nov(30), planned=3, done=1),
    ),
    action="fewer_days",
    days_per_week=2,
)
DELOAD = DeloadReason(
    rule="deload",
    atomic=False,
    exercise_id=BENCH,
    trigger="missed_rep_min",
    rep_min=8,
    reps=((7, 7, 6), (7, 6, 6)),
    e1rm_kg=None,
    average_rpe=None,
    from_kg=D(80),
    to_kg=D("71.25"),
)
DECLINED = VolumeRebalanceReason(
    rule="volume_rebalance", atomic=False, muscle=Muscle.CHEST, weekly_sets=5, bound=6
)


def held(*proposals: PastProposal) -> Review:
    """A chest of 9 sets and a back of 9 on two days."""
    chest, back = ex(BENCH, 3, 8, 12), ex(ROW, 3, 8, 12)
    second = [ex(FLY, 3, 10, 15), ex(DB_ROW, 3, 8, 12), ex(CABLE_FLY, 3, 10, 15)]
    return review(program([chest, back], [*second, ex(CHIN_UP, 3, 8, 12)]), past=proposals)


@pytest.mark.parametrize(
    ("proposals", "chest", "back"),
    [
        ((), [], []),
        ((past(VOLUME_CUT, applied=False),), ["held_back"], ["held_back"]),
        ((past(LOW_ADHERENCE, applied=False),), ["held_back"], ["held_back"]),
        ((past(DELOAD, fewer(BENCH, 0, 4, 3)),), ["held_back"], []),
        ((past(DELOAD, fewer(BENCH, 0, 4, 3), applied=False),), [], []),
        ((past(DELOAD, fewer(BENCH, 0, 3, 2)),), [], []),
        ((past(DECLINED, fewer(FLY, 1, 2, 3), applied=False),), [], []),
    ],
    ids=[
        "nothing past",
        "a volume cut",
        "a low adherence",
        "a deload whose set is off",
        "a deload the user said no to",
        "a deload whose set is back",
        "the user's no to more sets",
    ],
)
def test_more_sets_wait_where_the_weekly_rules_hold_them_back(
    proposals: tuple[PastProposal, ...], chest: list[str], back: list[str]
) -> None:
    made = held(*proposals)
    assert codes(made, set_(1, 0, 4)) == chest  # another place of the deload's muscle
    assert codes(made, set_(1, 1, 4)) == back
    assert stands(made, set_(1, 0, 2), set_(1, 1, 2))  # a cut never waits


# ---------------------------------------------------------------- the rep range and its weight


@pytest.mark.parametrize(
    ("goal", "exercise_id", "highest"),
    [
        (STRENGTH, BENCH, 9),
        (STRENGTH, FLY, 13),
        (HYPERTROPHY, BENCH, 15),
        (HYPERTROPHY, FLY, 15),
        (STRENGTH, MINE, 15),
    ],
    ids=["strength", "strength, accessory", "hypertrophy", "accessory", "an exercise of their own"],
)
def test_a_range_ends_at_the_rules_highest(
    goal: ProgramGoal, exercise_id: int, highest: int
) -> None:
    made = review(program([ex(exercise_id, 3, 4, 6)], goal=goal), lifts=LIFTS)
    assert stands(made, reps(0, 0, highest - 3, highest))
    assert codes(made, reps(0, 0, highest - 3, highest + 1)) == ["reps_out_of_range"]


@pytest.mark.parametrize(
    ("low", "high", "left_out"),
    [
        (3, 8, []),
        (2, 7, ["reps_out_of_range"]),
        (3, 9, ["reps_out_of_range"]),
        (5, 8, []),
        (6, 8, ["reps_out_of_range"]),
        (6, 6, ["reps_out_of_range"]),
        (10, 6, ["reps_out_of_range"]),
        (0, 4, ["reps_out_of_range"]),
        (-8, -5, ["reps_out_of_range"]),
    ],
    ids=[
        "from 3, 5 wide",
        "from 2",
        "6 wide",
        "3 wide",
        "2 wide",
        "one number",
        "the wrong way",
        "zero",
        "negative",
    ],
)
def test_a_range_starts_at_3_and_is_3_to_5_wide(low: int, high: int, left_out: list[str]) -> None:
    assert codes(review(program([ex(BENCH, 3, 8, 12)])), reps(0, 0, low, high)) == left_out


def lifted(
    kg: float,
    *done: int,
    start: float | None = 60,
    day: int | None = 0,
    planned: tuple[int, int] = (6, 8),
    **fields: Any,
) -> Review:
    """Bench press at 3 x 6-8, or another range, last trained on Friday."""
    plan = program([ex(BENCH, 3, *planned, start, **fields)], [ex(SQUAT, 3, 6, 8)])
    return review(plan, [session(dec(11), sets(BENCH, kg, *done), day=day)])


def range_and_weight(made: Review, low: int, high: int) -> tuple[int, int, Decimal | None]:
    exercise = content(made, reps(0, 0, low, high)).days[0].exercises[0]
    return exercise.rep_min, exercise.rep_max, exercise.start_weight_kg


def test_a_higher_range_comes_with_the_weight_the_best_set_gives_for_it() -> None:
    # 80 kg x 8 is an e1RM of 101.33; for 12 reps 72.38, and plates make 71.25 of it.
    made = lifted(80, 8, 8, 7)
    assert range_and_weight(made, 8, 12) == (8, 12, D("71.25"))
    [firing] = drafted(made, reps(0, 0, 8, 12)).firings
    assert isinstance(firing.reason, LlmDraftReason)
    assert firing.reason.from_kg == 80
    # A start weight that is the same number would be no change, so it goes one step lower.
    assert range_and_weight(lifted(80, 8, 8, 7, start=71.25), 8, 12) == (8, 12, D(70))


def test_a_range_that_goes_up_at_one_end_comes_with_a_weight_too() -> None:
    """80 kg x 7 is an e1RM of 98.67: for 10 reps 74, and for 9 reps 75.90. With the old weight
    the sets of 6 would miss a minimum of 7."""
    made = lifted(80, 7, 6, 6)
    assert range_and_weight(made, 6, 10) == (6, 10, D("73.75"))
    assert range_and_weight(made, 5, 9) == (5, 9, D("75"))
    from_6 = lifted(80, 7, 6, 6, planned=(6, 10))
    assert range_and_weight(from_6, 7, 10) == (7, 10, D("73.75"))


@pytest.mark.parametrize(
    ("made", "low", "high", "start"),
    [
        (lifted(80, 8, 8, 7), 4, 7, 60),
        (lifted(80, 4, 4, 3, planned=(6, 10)), 6, 9, 60),
        (lifted(80, 4, 4, 3), 5, 8, 60),
        (lifted(80, 8, 8, 7, progression="none"), 8, 12, 60),
        (lifted(0, 8, 8, 7), 8, 12, 60),
        (lifted(80, 12, 12, 12), 8, 12, 60),
        (lifted(1.25, 8, 8, 7), 8, 12, 60),
        (review(program([ex(BENCH, 3, 6, 8)])), 8, 12, None),
        (review(program([ex(BENCH, 3, 6, 8, 0)])), 8, 12, 0),
    ],
    ids=[
        "lower",
        "a lower maximum alone",
        "a lower minimum alone",
        "no progression",
        "no weight lifted",
        "as many reps already",
        "nothing lighter to load",
        "no start weight and no session",
        "a start weight of 0 and no session",
    ],
)
def test_where_the_weight_stays_as_it_is(
    made: Review, low: int, high: int, start: int | None
) -> None:
    assert range_and_weight(made, low, high) == (low, high, start)
    [firing] = drafted(made, reps(0, 0, low, high)).firings
    assert isinstance(firing.reason, LlmDraftReason)
    assert firing.reason.from_kg is None


def test_a_higher_range_waits_for_a_session_there() -> None:
    never = review(program([ex(BENCH, 3, 6, 10, 60)]))
    assert codes(never, reps(0, 0, 8, 12)) == ["no_recent_session"]
    assert codes(never, reps(0, 0, 7, 10)) == ["no_recent_session"]
    assert codes(never, reps(0, 0, 6, 11)) == ["no_recent_session"]
    assert codes(never, reps(0, 0, 7, 11)) == ["no_recent_session"]
    assert stands(never, reps(0, 0, 5, 10))
    assert stands(never, reps(0, 0, 4, 8))
    # The session of another day's bench press says nothing about this one.
    both = program([ex(BENCH, 3, 6, 8, 60)], [ex(BENCH, 3, 6, 8, 60)])
    made = review(both, [session(dec(11), sets(BENCH, 80, 8, 8, 7), day=1)])
    assert codes(made, reps(0, 0, 8, 12), reps(1, 0, 8, 12)) == ["no_recent_session"]
    # Nor does a workout that is still under way.
    running = session(SUNDAY, sets(BENCH, 80, 8), ended=False)
    assert codes(review(never.content, [running]), reps(0, 0, 8, 12)) == ["no_recent_session"]


# ---------------------------------------------------------------- the rest


@pytest.mark.parametrize(
    ("seconds", "left_out"),
    [
        (60, []),
        (180, []),
        (75, []),
        (45, ["rest_out_of_range"]),
        (195, ["rest_out_of_range"]),
        (100, ["rest_out_of_range"]),
        (0, ["rest_out_of_range"]),
        (-60, ["rest_out_of_range"]),
    ],
)
def test_a_rest_is_60_to_180_seconds_in_steps_of_15(seconds: int, left_out: list[str]) -> None:
    assert codes(review(TWO_DAYS), rest(0, 0, seconds)) == left_out


# ---------------------------------------------------------------- another exercise


def test_another_exercise_takes_the_dose_and_no_start_weight() -> None:
    made = review(program([ex(BENCH, 4, 5, 7, 60, rest=150), ex(CURL, 3, 10, 15)]))
    [swapped, _] = content(made, swap(0, 0, DB_BENCH)).days[0].exercises
    assert swapped == ex(DB_BENCH, 4, 5, 7, None, rest=150)


@pytest.mark.parametrize(
    ("other", "left_out"),
    [
        (INCLINE, []),
        (DB_BENCH, []),
        (PUSH_UP, []),
        (MACHINE_PRESS, ["exercise_not_offered"]),
        (FLY, ["exercise_not_offered"]),
        (ROW, ["exercise_not_offered"]),
        (CABLE_FLY, ["exercise_not_offered"]),
        (MY_PRESS, ["exercise_not_offered"]),
        (10**6, ["exercise_not_offered"]),
        (-1, ["exercise_not_offered"]),
    ],
    ids=[
        "the same equipment",
        "equipment of another place",
        "without equipment",
        "equipment the program does not use",
        "another role",
        "another muscle",
        "another role, other equipment",
        "one of their own, with a pattern",
        "none there is",
        "a negative id",
    ],
)
def test_the_exercises_offered_for_a_bench_press(other: int, left_out: list[str]) -> None:
    """In a program with a barbell and dumbbells."""
    planned = program([ex(BENCH, 4, 8, 12), ex(CURL, 4, 10, 15)])
    made = review(planned, lifts=LIFTS)
    assert codes(made, swap(0, 0, other)) == left_out
    assert (other in {lift.id for lift in offered(made, made.planned[0])}) is (left_out == [])


def test_an_exercise_any_day_plans_is_not_offered_again() -> None:
    made = review(program([ex(BENCH, 4, 8, 12)], [ex(INCLINE, 4, 8, 12)]))
    assert codes(made, swap(0, 0, INCLINE)) == ["exercise_not_offered"]
    assert codes(made, swap(1, 0, BENCH)) == ["exercise_not_offered"]
    # Also not once a swap of the draft takes it out: the user may approve the other swap alone.
    assert codes(made, swap(0, 0, PUSH_UP), swap(1, 0, BENCH)) == ["exercise_not_offered"]


@pytest.mark.parametrize("own", [MINE, MY_PRESS], ids=["without a pattern", "with one"])
def test_an_exercise_of_their_own_stays(own: int) -> None:
    made = review(program([ex(own, 4, 8, 12), ex(ROW, 4, 8, 12)]), lifts=LIFTS)
    assert offered(made, made.planned[0]) == []
    assert codes(made, swap(0, 0, BENCH), swap(0, 0, PUSH_UP)) == ["exercise_not_offered"] * 2
    assert stands(made, set_(0, 0, 5), reps(0, 0, 6, 10), rest(0, 0, 120))


# ---------------------------------------------------------------- alone, and not together


@pytest.mark.parametrize(
    ("made", "first", "second", "code"),
    [
        (week(3, 3, 3), set_(0, 0, 5), set_(0, 1, 4), "weekly_rise"),
        (week(4, 4, 4, 11), set_(0, 0, 5), set_(0, 1, 5), "weekly_sets_above"),
        (week(4, 4), set_(0, 0, 3), set_(0, 1, 2), "weekly_sets_below"),
        (review(TWO_DAYS), swap(0, 0, PUSH_UP), swap(0, 0, INCLINE), "changed_already"),
        (
            review(program([ex(BENCH, 4, 8, 12)], [ex(INCLINE, 4, 8, 12)])),
            swap(0, 0, PUSH_UP),
            swap(1, 0, PUSH_UP),
            "exercise_not_offered",
        ),
    ],
    ids=["two raises", "two raises at the top", "two cuts", "two swaps of one", "two to one"],
)
def test_of_two_that_stand_alone_the_second_is_left_out(
    made: Review, first: dict[str, Any], second: dict[str, Any], code: str
) -> None:
    assert stands(made, first)
    assert stands(made, second)
    assert codes(made, first, second) == [code]
    [kept] = drafted(made, first, second).firings
    [alone] = drafted(made, first).firings
    assert kept == alone


def test_a_cut_does_not_pay_for_a_raise_nor_a_raise_for_a_cut() -> None:
    """The user may approve the one without the other."""
    assert codes(week(3, 3, 3), set_(0, 2, 1), set_(0, 0, 5), set_(0, 1, 4)) == ["weekly_rise"]
    assert codes(week(4, 4), set_(0, 0, 5), set_(0, 1, 1)) == ["weekly_sets_below"]


# ---------------------------------------------------------------- what the draft is


def test_a_draft_is_a_list_of_changes_with_one_reason_per_place() -> None:
    plan = program(
        [ex(BENCH, 3, 6, 8, 60), ex(ROW, 4, 8, 12)], [ex(FLY, 4, 10, 15), ex(CHIN_UP, 4, 8, 12)]
    )
    made = review(plan, [session(dec(11), sets(BENCH, 80, 8, 8, 7))])
    judged = drafted(
        made, set_(1, 0, 3), reps(0, 0, 8, 12), swap(1, 1, DB_ROW), set_(0, 0, 5), rest(5, 5, 60)
    )
    changes, reasons = build(made.content, judged.firings)
    assert [(c.change.type, c.reason) for c in changes] == [
        ("sets_changed", 0),
        ("reps_changed", 0),
        ("weight_changed", 0),
        ("exercise_swapped", 2),
        ("sets_changed", 1),
    ]
    chest = {"rule": "llm_draft", "atomic": True, "muscle": "chest"}
    # 7 for the chest, and 5 + 3 with the whole draft; a swap keeps the back's 8.
    assert [reason.model_dump(exclude_none=True) for reason in reasons] == [
        {
            **chest,
            "exercise_id": BENCH,
            "weekly_sets_before": 7,
            "weekly_sets_after": 8,
            "from_kg": D(80),
        },
        {**chest, "exercise_id": FLY, "weekly_sets_before": 7, "weekly_sets_after": 8},
        {
            **chest,
            "muscle": "back",
            "exercise_id": CHIN_UP,
            "weekly_sets_before": 8,
            "weekly_sets_after": 8,
        },
    ]
    assert judged.left_out == [LeftOutChange(type="rest", code="unknown_place")]


def test_nothing_of_a_draft_is_minor() -> None:
    """Not a rest, and not 77.50 kg after 80, which is within 5 %: a change that is minor is one the
    weekly review may make without asking."""
    made = lifted(80, 7, 6, 6)
    judged = drafted(made, rest(0, 0, 120), reps(0, 0, 5, 9), rest(1, 0, 60))
    changes, _ = build(made.content, judged.firings)
    assert [(c.change.type, c.minor) for c in changes] == [
        ("reps_changed", False),
        ("rest_changed", False),
        ("weight_changed", False),
        ("rest_changed", False),
    ]


def test_what_is_left_out_names_the_exercise_that_is_planned_there() -> None:
    judged = drafted(review(TWO_DAYS), set_(1, 1, 9), swap(0, 0, INCLINE), swap(0, 0, SQUAT))
    assert judged.left_out == [
        LeftOutChange(
            type="sets",
            day_index=1,
            position=1,
            exercise_name="One-Arm Dumbbell Row",
            code="sets_out_of_range",
        ),
        LeftOutChange(
            type="swap",
            day_index=0,
            position=0,
            exercise_name="Bench Press",
            code="changed_already",
        ),
    ]


def test_no_change_asked_is_no_draft() -> None:
    assert drafted(review(TWO_DAYS)) == Judged([], [])


# ---------------------------------------------------------------- the schema says the same


def _allowed(kind: str, field: str) -> list[int]:
    changes: Any = DRAFT_SCHEMA["properties"]
    for member in changes["changes"]["items"]["anyOf"]:
        if member["properties"]["type"]["enum"] == [kind]:
            values: list[int] = member["properties"][field]["enum"]
            return values
    raise AssertionError(kind)


def test_the_schema_allows_the_sets_and_the_rests_the_bounds_take() -> None:
    """No import holds them together: `integrations` lies below `modules`."""
    assert _allowed("sets", "sets") == list(range(1, bounds.MAX_SETS + 1))
    rests = range(bounds.MIN_REST, bounds.MAX_REST + 1, bounds.REST_STEP)
    assert _allowed("rest", "rest_seconds") == list(rests)
    made = week(3, 3, 3)
    assert [n for n in range(-5, 20) if "sets_out_of_range" not in codes(made, set_(0, 0, n))] == (
        _allowed("sets", "sets")
    )
    assert [n for n in range(0, 1000) if "rest_out_of_range" not in codes(made, rest(0, 0, n))] == (
        _allowed("rest", "rest_seconds")
    )
