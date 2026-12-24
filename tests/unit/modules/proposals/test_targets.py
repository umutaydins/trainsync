"""P9.6, ADR 0046 (row B of docs/log/P9.6-brief.md): the target rule and its limits. Pure,
hand-computed; the review is of Sunday 13 December 2026.

1 kg a week is 7700 / 7 = 1100 kcal a day; E is the estimate. The persons, all of them invented:

- `HIM`: male, born 1991, 180 cm, 80.00 kg. BMR 10 x 80 + 6.25 x 180 - 5 x 35 + 5 = 1755, a BMI of
  20 at 64.80 kg and of 30 at 97.20 kg. E 2500: the floor is 75 % of it, 1875, above 2500 - 0.0075 x
  80 x 1100 = 1840, and the ceiling 115 %, 2875. He wants 75 kg without a date, 0.5 % a week: 0.4 x
  1100 = 440 kcal, so the goal asks for 2060.
- `HER`: female, born 1996, 170 cm, 60.00 kg. BMR 600 + 1062.5 - 150 - 161 = 1351.5, a BMI of 20 at
  57.80 kg. E 2600: 75 % is 1950, and 0.75 % of her weight a week, 495 kcal, leaves 2105. She wants
  58.20 kg in four weeks: 1.8 kg, 0.45 a week, exactly those 495 kcal.
- `SMALL`: female, born 1962, 150 cm, 56.00 kg. BMR 560 + 937.5 - 320 - 161 = 1016.5, a BMI of 20 at
  45.00 kg. E 1400: she wants 50 kg, 0.5 % a week is 308 kcal, so the goal asks for 1092.
- `LIGHT`: female, born 1996, 165 cm, 58.00 kg. BMR 580 + 1031.25 - 150 - 161 = 1300.3, a BMI of 20
  at 54.45 kg. E 1950: she wants 54.45 kg, 0.5 % a week is 319 kcal, so the goal asks for 1631.
"""

import math
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from trainsync.modules.nutrition.models import Sex
from trainsync.modules.proposals.nutrition.changes import (
    CAPPED_PROTEIN_REASON_EXAMPLE,
    ENERGY_REASON_EXAMPLE,
    KCAL_CHANGE_EXAMPLE,
    PROTEIN_CHANGE_EXAMPLE,
    PROTEIN_REASON_EXAMPLE,
    ChangeType,
    EnergyTargetReason,
    KcalTargetChanged,
    ProteinTargetChanged,
    ProteinTargetReason,
)
from trainsync.modules.proposals.nutrition.targets import (
    Answer,
    TargetReview,
    WeightGoal,
    propose,
)

D = Decimal
WEEK = timedelta(weeks=1)
SUNDAY = date(2026, 12, 13)
IN_FOUR_WEEKS = SUNDAY + 4 * WEEK
NEW_YEAR = date(2034, 1, 1)  # a Sunday

type Kcal = tuple[int, list[str]] | None


def goal(kg: str, by: date | None = None, *, start: str | None = "99") -> WeightGoal:
    """`start`: the trend weight on the day it was set, by default above every goal here."""
    return WeightGoal(7, D(kg), by, None if start is None else D(start))


HIM = TargetReview(
    review_date=SUNDAY,
    sex=Sex.MALE,
    birth_year=1991,
    height_cm=D("180.0"),
    kcal_target=2400,
    protein_target_g=150,
    goal=goal("75"),
    trend_kg=D("80.00"),
    latest_kg=D("80.00"),
    tdee_kcal=D("2500.0"),
    mean_intake_kcal=D("2600.0"),
    logged_days=7,
    answers=(),
)


def who(
    person: TargetReview,
    *,
    weight: str | None = None,  # the trend weight and the latest one
    tdee: str | None = None,
    eats: str | None = None,
    **fields: Any,
) -> TargetReview:
    if weight is not None:
        fields = {"trend_kg": D(weight), "latest_kg": D(weight)} | fields
    if tdee is not None:
        fields["tdee_kcal"] = D(tdee)
    if eats is not None:
        fields["mean_intake_kcal"] = D(eats)
    return replace(person, **fields)


def woman(born: int, cm: int, kg: str, tdee: str, wants: WeightGoal) -> TargetReview:
    return who(
        HIM, weight=kg, tdee=tdee, sex=Sex.FEMALE, birth_year=born, height_cm=D(cm), goal=wants
    )


def man(born: int, cm: int, kg: str, tdee: str, wants: WeightGoal) -> TargetReview:
    return replace(woman(born, cm, kg, tdee, wants), sex=Sex.MALE)


HER = woman(1996, 170, "60.00", "2600", goal("58.20", IN_FOUR_WEEKS))
SMALL = woman(1962, 150, "56.00", "1400", goal("50"))
LIGHT = woman(1996, 165, "58.00", "1950", goal("54.45"))


def energy(review: TargetReview) -> tuple[KcalTargetChanged, EnergyTargetReason] | None:
    for change, reason in propose(review):
        if isinstance(change, KcalTargetChanged):
            assert isinstance(reason, EnergyTargetReason)
            assert change.before == review.kcal_target
            return change, reason
    return None


def kcal(review: TargetReview, present: int | None) -> Kcal:
    """The calories proposed in the place of `present`, and the limits that moved them."""
    found = energy(replace(review, kcal_target=present))
    return None if found is None else (found[0].after, list(found[1].limits))


def aimed(review: TargetReview) -> Decimal:
    found = energy(review)
    assert found is not None
    return found[1].aimed_kcal


def protein(review: TargetReview) -> int | None:
    for change, reason in propose(review):
        if isinstance(change, ProteinTargetChanged):
            assert isinstance(reason, ProteinTargetReason)
            assert change.before == review.protein_target_g
            return change.after
    return None


# ---------------------------------------------------------------- what a proposal holds


def test_the_targets_with_their_numbers() -> None:
    """The person of the API's examples, whose numbers are worked out in `changes.py`."""
    him = who(HIM, tdee="2522.2", eats="2290.0", latest_kg=D("79.40"), protein_target_g=120)
    (calories, why_calories), (grams, why_grams) = propose(him)
    assert calories.model_dump(mode="json") == KCAL_CHANGE_EXAMPLE
    assert why_calories.model_dump(mode="json", exclude_none=True) == ENERGY_REASON_EXAMPLE
    assert grams.model_dump(mode="json") == PROTEIN_CHANGE_EXAMPLE
    assert why_grams.model_dump(mode="json") == PROTEIN_REASON_EXAMPLE


def test_the_reason_holds_the_date_and_the_weight_behind_the_bmr() -> None:
    # 2 kg in four weeks is 0.5 a week: 2500 - 550 = 1950. BMR 812 + 1125 - 175 + 5 = 1767.
    # (2250 - 2500) / 1100 = -0.227 kg a week.
    found = energy(who(HIM, latest_kg=D("81.20"), goal=goal("78.00", IN_FOUR_WEEKS)))
    assert found is not None
    assert found[1] == EnergyTargetReason(
        rule="energy_target",
        atomic=False,
        goal_id=7,
        goal_kg=D("78.00"),
        goal_date=IN_FOUR_WEEKS,
        trend_kg=D("80.00"),
        weight_kg=D("81.20"),
        bmr_kcal=D("1767.0"),
        tdee_kcal=D("2500.0"),
        mean_intake_kcal=D("2600.0"),
        aimed_kcal=D("1950.0"),
        planned_kg_per_week=D("-0.23"),
        limits=("step",),
    )


def test_a_target_at_the_estimate_plans_no_change_and_no_minus_zero() -> None:
    # The goal is reached: 2503.9 is 153.9 from 2350, one step is 2500, and 3.9 / 1100 rounds to 0.
    found = energy(who(HIM, tdee="2503.9", goal=goal("80"), kcal_target=2350))
    assert found is not None
    assert (found[0].after, found[1].planned_kg_per_week) == (2500, D(0))
    assert math.copysign(1, found[1].model_dump(mode="json")["planned_kg_per_week"]) == 1


# ---------------------------------------------------------------- each limit, on its bound

# A present target 150 from where the rule stops, and one 149 from it.
ON_THE_BOUND: dict[str, tuple[TargetReview, Mapping[int, Kcal]]] = {
    # 2.4 kg in four weeks is 0.6 a week, as much as he may lose: 2200 - 660 = 1540, below 1755.
    # 1750 is the step from 1900 and lies under it.
    "the BMR": (
        who(HIM, tdee="2200", goal=goal("77.60", IN_FOUR_WEEKS)),
        {1905: (1760, ["bmr"]), 1904: None},
    ),
    # From 81.20 kg the BMR is 1767, so 1910 is 143 away; from the trend alone it would be 155.
    "the BMR of a higher latest weight": (
        who(HIM, tdee="2200", goal=goal("77.60", IN_FOUR_WEEKS), latest_kg=D("81.20")),
        {1917: (1770, ["bmr"]), 1910: None},
    ),
    # From 78.80 kg alone it would be 1743, and 1904 is 161 from that.
    "the BMR of a lower latest weight": (
        who(HIM, tdee="2200", goal=goal("77.60", IN_FOUR_WEEKS), latest_kg=D("78.80")),
        {1905: (1760, ["bmr"]), 1904: None},
    ),
    # 5 kg in four weeks is 1.25 a week, held at 0.6: 1840, below 1875.
    "75 % of the estimate": (
        who(HIM, goal=goal("75", IN_FOUR_WEEKS)),
        {2025: (1880, ["deficit", "weekly_loss"]), 2024: None},
    ),
    "the date asks for 0.75 % a week": (HER, {2255: (2110, []), 2254: None}),
    # 1.84 kg is 0.46 a week, 506 kcal: 2094 without the limit, and 2254 is 160 from that. Taken
    # from the goal and not from the weight, the limit would be 479.8: 2255 is 134.8 from 2120.2.
    "the date asks for more than 0.75 % a week": (
        replace(HER, goal=goal("58.16", IN_FOUR_WEEKS)),
        {2255: (2110, ["weekly_loss"]), 2254: None},
    ),
    # 10 kg in four weeks. 2880 would be above the ceiling of 2875.
    "115 % of the estimate": (
        who(HIM, goal=goal("90", IN_FOUR_WEEKS, start="80")),
        {2725: (2870, ["surplus"]), 2726: None},
    ),
    "1200 kcal, female": (SMALL, {1350: (1200, ["least_intake"]), 1349: None}),
    # BMR 600 + 1050 - 340 + 5 = 1315, 75 % is 1387.5. 3 kg in four weeks is 0.75 a week, held at
    # 0.45: 1850 - 495 = 1355.
    "1500 kcal, male": (
        man(1958, 168, "60.00", "1850", goal("57", IN_FOUR_WEEKS)),
        {1650: (1500, ["least_intake", "weekly_loss"]), 1649: None},
    ),
    # At 54.44 kg her BMI would be 19.996.
    "no deficit": (
        replace(LIGHT, goal=goal("54.44")),
        {1800: (1950, ["no_deficit"]), 1801: None},
    ),
    "one step down": (HIM, {2400: (2250, ["step"]), 2210: (2060, []), 2209: None}),
    "one step up": (
        who(HIM, goal=goal("80")),
        {2200: (2350, ["step"]), 2350: (2500, []), 2351: None},
    ),
}


@pytest.mark.parametrize(
    ("review", "present", "expected"),
    [
        pytest.param(review, present, expected, id=f"{name}, from {present}")
        for name, (review, cases) in ON_THE_BOUND.items()
        for present, expected in cases.items()
    ],
)
def test_each_limit_on_its_bound_and_one_past_it(
    review: TargetReview, present: int, expected: Kcal
) -> None:
    assert kcal(review, present) == expected


@pytest.mark.parametrize(
    ("review", "present", "after"),
    [
        (HIM, 2405, 2260),  # the step is 2255
        (who(HIM, goal=goal("80")), 2302, 2450),  # 2452
        (who(HIM, tdee="2522"), 1600, 1900),  # 75 % is 1891.5
        (who(HIM, tdee="2522"), 3200, 2900),  # 115 % is 2900.3
        (who(HIM, tdee="2518"), 3200, 2890),  # 2895.7
        (who(LIGHT, tdee="1950.1", goal=goal("54.44")), 1700, 1960),
    ],
    ids=["down", "up", "the floor", "the ceiling", "another ceiling", "the estimate"],
)
def test_a_target_is_rounded_to_ten_toward_the_present_one_and_never_across_a_limit(
    review: TargetReview, present: int, after: int
) -> None:
    found = kcal(who(review, eats="3300"), present)
    assert found is not None
    assert found[0] == after


# ---------------------------------------------------------------- the limits that meet


def wants_more(person: TargetReview) -> TargetReview:
    """10 kg more than now, so the goal asks for more than the estimate and only a present target
    far below meets the floor."""
    kg = person.trend_kg
    return replace(person, goal=WeightGoal(7, kg + 10, None, kg))


ANY = goal("99")
# The highest of the two wins. Each line: the winner, then the other, which is the next highest.
FLOORS = {
    # 650 + 937.5 - 95 - 161; 0.75 x 1650
    "the BMR 1331.5 over 75 %, 1237.5": (woman(2007, 150, "65", "1650", ANY), 1340, "bmr"),
    # 600 + 937.5 - 95 - 161
    "the BMR 1281.5 over 1200 kcal": (woman(2007, 150, "60", "1550", ANY), 1290, "bmr"),
    # 580 + 1062.5 - 95 + 5; 2000 - 8.25 x 58
    "the BMR 1552.5 over 0.75 % a week, 1521.5": (man(2007, 170, "58", "2000", ANY), 1560, "bmr"),
    # 0.75 x 2000; 750 + 937.5 - 95 - 161
    "75 %, 1500, over the BMR 1431.5": (woman(2007, 150, "75", "2000", ANY), 1500, "deficit"),
    # 0.75 x 1700
    "75 %, 1275, over 1200 kcal": (woman(1966, 150, "65", "1700", ANY), 1280, "deficit"),
    # 0.75 x 2050; 2050 - 8.25 x 70
    "75 %, 1537.5, over 0.75 % a week, 1472.5": (
        woman(2007, 150, "70", "2050", ANY),
        1540,
        "deficit",
    ),
    # 450 + 937.5 - 95 - 161
    "1200 kcal over the BMR 1131.5": (woman(2007, 150, "45", "1400", ANY), 1200, "least_intake"),
    # 0.75 x 1500
    "1200 kcal over 75 %, 1125": (woman(1986, 150, "50", "1500", ANY), 1200, "least_intake"),
    # 1700 - 8.25 x 45
    "1500 kcal over 0.75 % a week, 1328.75": (
        man(2007, 150, "45", "1700", ANY),
        1500,
        "least_intake",
    ),
    # 2240 - 8.25 x 65; 650 + 1125 - 95 + 5
    "0.75 % a week, 1703.75, over the BMR 1685": (
        man(2007, 180, "65", "2240", ANY),
        1710,
        "weekly_loss",
    ),
    # 1800 - 8.25 x 45; 0.75 x 1800
    "0.75 % a week, 1428.75, over 75 %, 1350": (
        woman(2007, 150, "45", "1800", ANY),
        1430,
        "weekly_loss",
    ),
    # 1950 - 8.25 x 45
    "0.75 % a week, 1578.75, over 1500 kcal": (
        man(2007, 150, "45", "1950", ANY),
        1580,
        "weekly_loss",
    ),
    # A BMI of 19.5; 500 + 1000 - 95 - 161
    "no deficit, 1500, over the BMR 1244": (
        woman(2007, 160, "50", "1500", ANY),
        1500,
        "no_deficit",
    ),
    # From here on 70 years old and under a BMI of 22: 21.5; 0.75 x 1650
    "no deficit, 1650, over 75 %, 1237.5": (
        woman(1956, 160, "55", "1650", ANY),
        1650,
        "no_deficit",
    ),
    "no deficit, 1300, over 1200 kcal": (woman(1956, 150, "45", "1300", ANY), 1300, "no_deficit"),
    # 1750 - 8.25 x 45
    "no deficit, 1750, over 0.75 % a week, 1378.75": (
        woman(1956, 150, "45", "1750", ANY),
        1750,
        "no_deficit",
    ),
}


@pytest.mark.parametrize(("person", "after", "limit"), FLOORS.values(), ids=FLOORS)
def test_the_highest_floor_holds_at_once_whatever_the_step(
    person: TargetReview, after: int, limit: str
) -> None:
    assert kcal(wants_more(person), 800) == (after, [limit, "step"])


@pytest.mark.parametrize(
    ("review", "present", "expected"),
    [
        # 75 % of the estimate is 1875 and one step from 1600 would be 1750.
        (HIM, 1600, (1880, ["deficit", "step"])),
        # The same where the floor is also all that the date may have.
        (who(HIM, goal=goal("75", IN_FOUR_WEEKS)), 1600, (1880, ["deficit", "weekly_loss"])),
        # 0.25 % of 80 kg a week is 220 kcal, so the goal asks for 2720. One step down is 3050.
        (who(HIM, goal=goal("90", start="80"), eats="3300"), 3200, (2870, ["surplus", "step"])),
        (
            who(HIM, goal=goal("90", IN_FOUR_WEEKS, start="80"), eats="3300"),
            3200,
            (2870, ["surplus"]),
        ),
        # 52.00 kg at 165 cm is a BMI of 19.1: no deficit, and 115 % of 1950 is 2242.5 at most.
        (
            who(LIGHT, weight="52.00", goal=goal("57", IN_FOUR_WEEKS, start="52")),
            2000,
            (2150, ["surplus", "step"]),
        ),
        (  # 115 % of 1960 is 2254
            who(LIGHT, weight="52.00", tdee="1960", goal=goal("57", IN_FOUR_WEEKS, start="52")),
            2104,
            (2250, ["surplus"]),
        ),
        # She wants a BMI under 20: her estimate, at once.
        (replace(LIGHT, goal=goal("54.44")), 1700, (1950, ["no_deficit"])),
    ],
    ids=[
        "the floor beats the step",
        "the floor beats the step, and a date",
        "the ceiling beats the step",
        "the ceiling beats the step, and a date",
        "at a low BMI one step toward the ceiling",
        "at a low BMI the ceiling",
        "no deficit beats the step and the goal",
    ],
)
def test_the_floor_and_the_ceiling_beat_the_step(
    review: TargetReview, present: int, expected: Kcal
) -> None:
    assert kcal(review, present) == expected


@pytest.mark.parametrize(
    ("eats", "expected"),
    [
        ("2350", (2200, ["step"])),
        ("2100", (2060, [])),  # 40 kcal, which is no reason to say nothing: there is no target
        ("1700", (1880, ["deficit", "step"])),  # one step up is 1850
        ("3300", (2870, ["surplus", "step"])),  # one step down is 3150
    ],
)
def test_without_a_target_the_step_starts_at_what_is_eaten(eats: str, expected: Kcal) -> None:
    assert kcal(who(HIM, eats=eats), None) == expected


# ---------------------------------------------------------------- the goal and its pace


@pytest.mark.parametrize(
    ("review", "kcal_a_day"),
    [
        (HIM, "2060.0"),  # 0.5 % of 80 kg a week
        (who(HIM, goal=goal("75", SUNDAY)), "2060.0"),  # the date has passed
        (who(HIM, goal=goal("75", SUNDAY - WEEK)), "2060.0"),
        (who(HIM, goal=goal("75", SUNDAY + timedelta(days=1))), "1840.0"),  # 0.75 % at most
        # 2 kg in 70 days is 0.2 a week
        (who(HIM, goal=goal("78", SUNDAY + timedelta(days=70))), "2280.0"),
        (who(HIM, goal=goal("90", start="80")), "2720.0"),  # 0.25 % of 80 kg a week
        (who(HIM, goal=goal("90", SUNDAY, start="80")), "2720.0"),
        # 4 kg in 140 days is 0.2 a week; with a date nothing lifts 0.1 a week to 150 kcal
        (who(HIM, goal=goal("84", SUNDAY + timedelta(days=140), start="80")), "2720.0"),
        (who(HIM, goal=goal("82", SUNDAY + timedelta(days=140), start="80")), "2610.0"),
        # Within 1 % of 79 kg, 0.79, from either side, or past it
        (who(HIM, goal=goal("79"), weight="79.79"), "2500.0"),
        (who(HIM, goal=goal("79"), weight="79.80"), "2061.1"),  # 5.5 x 79.8 = 438.9
        (who(HIM, goal=goal("79"), weight="78.00"), "2500.0"),
        (who(HIM, goal=goal("79", start="70"), weight="78.21"), "2500.0"),
        (who(HIM, goal=goal("79", start="70"), weight="78.20"), "2715.1"),  # 2.75 x 78.2 = 215.05
        (who(HIM, goal=goal("79", start="70"), weight="80.00"), "2500.0"),
        # Without a weight on the day it was set the direction is the one from today
        (who(HIM, goal=goal("75", start=None)), "2060.0"),
        (who(HIM, goal=goal("90", start=None)), "2720.0"),
    ],
    ids=[
        "a loss",
        "its date is today",
        "its date has passed",
        "its date is tomorrow",
        "a slow loss by a date",
        "a gain",
        "a gain whose date is today",
        "a gain by a date",
        "a slow gain by a date",
        "within 1 % from above",
        "one step of 0.01 kg before that",
        "past it",
        "within 1 % from below",
        "0.01 kg before that",
        "past it upward",
        "no start, a loss",
        "no start, a gain",
    ],
)
def test_what_the_goal_asks_for(review: TargetReview, kcal_a_day: str) -> None:
    # From 1000 kcal there is always something to propose.
    assert aimed(replace(review, kcal_target=1000)) == D(kcal_a_day)


@pytest.mark.parametrize(
    ("kg", "kcal_a_day", "limits"),
    [
        # In four weeks 1.36 kg is 0.34 a week, 374 kcal; 1.37 is 376.75.
        ("81.36", "2874.0", ["step"]),
        ("81.37", "2875.0", ["surplus", "step"]),
        ("90", "2875.0", ["surplus", "step"]),
    ],
)
def test_a_gain_is_never_said_to_ask_for_more_than_the_ceiling(
    kg: str, kcal_a_day: str, limits: list[str]
) -> None:
    """115 % of 2500 is 2875. `surplus` says that the date asked for more, also where the target
    itself stops a step from the present one."""
    him = who(HIM, goal=goal(kg, IN_FOUR_WEEKS, start="80"))
    found = energy(him)
    assert found is not None
    assert found[1].aimed_kcal == D(kcal_a_day)
    assert (found[0].after, list(found[1].limits)) == (2550, limits)


def test_a_goal_that_is_reached_leads_to_the_estimate_a_step_at_a_time() -> None:
    him = who(HIM, goal=goal("80"))
    assert [kcal(him, present) for present in (2060, 2210, 2360)] == [
        (2210, ["step"]),
        (2360, ["step"]),
        None,
    ]


def test_someone_light_who_wants_to_gain_gets_at_least_one_step() -> None:
    """0.25 % of 52 kg a week is 143 kcal, under the 150 that a proposal needs: 1950 + 150. Of
    60.00 kg it is 165."""
    light = who(LIGHT, weight="52.00", goal=goal("57", start="52"))
    assert kcal(light, 1950) == (2100, [])
    heavier = who(LIGHT, weight="60.00", goal=goal("65", start="60"))
    assert kcal(heavier, 1950) == (2100, ["step"])
    assert aimed(replace(heavier, kcal_target=1950)) == D("2115.0")


# ---------------------------------------------------------------- who gets nothing, or no deficit


@pytest.mark.parametrize(
    ("sunday", "born", "age"),
    [
        (SUNDAY, 2008, None),
        (SUNDAY, 2007, 19),
        # The year of the Sunday decides, not the one of the day before, whose numbers are read,
        # nor the one of a run a week later.
        (NEW_YEAR, 2015, 19),
        (NEW_YEAR - WEEK, 2015, None),
    ],
)
def test_nobody_who_may_be_under_18_gets_a_target(sunday: date, born: int, age: int | None) -> None:
    him = who(HIM, review_date=sunday, birth_year=born, protein_target_g=None)
    if age is None:
        assert propose(him) == ()
    else:
        found = energy(him)
        assert (kcal(him, 2400), protein(him)) == ((2250, ["step"]), 130)
        assert found is not None
        assert found[1].bmr_kcal == 1930 - 5 * age  # 800 + 1125 - 5 x age + 5


@pytest.mark.parametrize(
    ("born", "weight", "wants", "present", "expected"),
    [
        # A BMI of 20 at 165 cm is 54.45 kg: 20 x 1.65 x 1.65. The goal, then the trend weight with
        # a goal that is reached.
        (1996, "58.00", "54.45", 1900, (1750, ["step"])),
        (1996, "58.00", "54.44", 1800, (1950, ["no_deficit"])),
        (1996, "54.45", "55.00", 1700, (1850, ["step"])),
        (1996, "54.44", "55.00", 1700, (1950, ["no_deficit"])),
        # One of 22 is 59.895 kg, from a difference of 70 years on.
        (1957, "64.00", "59.89", 1800, (1650, ["step"])),
        (1956, "64.00", "59.90", 1800, (1650, ["step"])),
        (1956, "64.00", "59.89", 1800, (1950, ["no_deficit"])),
        (1956, "59.90", "61.00", 1700, (1850, ["step"])),
        (1956, "59.89", "61.00", 1700, (1950, ["no_deficit"])),
        (1957, "59.89", "61.00", 1700, (1850, ["step"])),
    ],
)
def test_no_target_below_the_estimate_under_the_line_for_a_low_bmi(
    born: int, weight: str, wants: str, present: int, expected: Kcal
) -> None:
    her = who(LIGHT, weight=weight, birth_year=born, goal=goal(wants))
    assert kcal(her, present) == expected


def test_the_line_moves_in_the_year_of_the_sunday() -> None:
    """Born 1964: 70 in 2034, and still 69 on the Saturday and on the Sunday before."""
    her = who(LIGHT, weight="64.00", birth_year=1964, goal=goal("59.89"))
    assert kcal(replace(her, review_date=NEW_YEAR), 1800) == (1950, ["no_deficit"])
    assert kcal(replace(her, review_date=NEW_YEAR - WEEK), 1800) == (1650, ["step"])


# Born, the trend weight and the goal: 0.01 kg under a BMI of 20 at 165 cm, and of 22 from 70 years
# on. A goal above the weight is a goal that is reached, so it asks for the estimate.
UNDER_THE_LINE = {
    "the goal, 20": (1996, "58.00", "54.44"),
    "the weight, 20": (1996, "54.44", "55.00"),
    "the goal, 22": (1956, "64.00", "59.89"),
    "the weight, 22": (1956, "59.89", "61.00"),
}
ON_THE_LINE = {
    "the goal, 20": (1996, "58.00", "54.45"),
    "the weight, 20": (1996, "54.45", "55.00"),
    "the goal, 22": (1956, "64.00", "59.90"),
    "the weight, 22": (1956, "59.90", "61.00"),
}


@pytest.mark.parametrize(
    ("born", "weight", "wants"), UNDER_THE_LINE.values(), ids=UNDER_THE_LINE.keys()
)
def test_under_the_line_only_a_target_that_is_there_is_raised(
    born: int, weight: str, wants: str
) -> None:
    """Her estimate is 1950. Nothing is proposed without a target, not even more than she eats, and
    nothing lower than the one she has. The protein does not depend on it."""
    her = who(
        LIGHT, weight=weight, birth_year=born, goal=goal(wants), eats="2300", protein_target_g=None
    )
    assert kcal(her, None) is None
    assert kcal(who(her, eats="1700"), None) is None
    assert kcal(her, 2200) is None
    assert kcal(her, 1400) == (1950, ["no_deficit"])
    assert protein(replace(her, kcal_target=None)) is not None


@pytest.mark.parametrize(("born", "weight", "wants"), ON_THE_LINE.values(), ids=ON_THE_LINE.keys())
def test_on_the_line_a_first_target_and_a_lower_one_are_proposed(
    born: int, weight: str, wants: str
) -> None:
    her = who(LIGHT, weight=weight, birth_year=born, goal=goal(wants), eats="2300")
    assert kcal(her, None) == (2150, ["step"])
    assert kcal(her, 2200) == (2050, ["step"])


@pytest.mark.parametrize(
    ("tdee", "person", "expected"),
    [
        # BMR 520 + 1000 - 300 + 5 = 1225, and 51.20 kg is a BMI of exactly 20 at 160 cm.
        ("1499.9", man(1966, 160, "52.00", "1", goal("51.20")), None),
        ("1500.0", man(1966, 160, "52.00", "1", goal("51.20")), (1500, ["least_intake"])),
        ("1199.9", SMALL, None),
        ("1200.0", SMALL, (1200, ["least_intake"])),
        ("1754.9", HIM, None),
        ("1755.0", HIM, (1760, ["bmr"])),
    ],
    ids=["1500, under", "1500, on", "1200, under", "1200, on", "the BMR, under", "the BMR, on"],
)
def test_an_estimate_under_the_floor_leaves_nothing_to_propose(
    tdee: str, person: TargetReview, expected: Kcal
) -> None:
    review = who(person, tdee=tdee, kcal_target=1000, protein_target_g=None)
    assert kcal(review, 1000) == expected
    assert (propose(review) == ()) is (expected is None)


@pytest.mark.parametrize(("logged_days", "expected"), [(5, (2250, ["step"])), (4, None)])
def test_fewer_than_five_logged_days_in_the_last_seven_give_nothing(
    logged_days: int, expected: Kcal
) -> None:
    him = who(HIM, logged_days=logged_days, protein_target_g=None)
    assert kcal(him, 2400) == expected
    assert protein(him) == (None if expected is None else 130)


@pytest.mark.parametrize(
    ("present", "eats", "expected"),
    [
        (2400, "2250.1", (2250, ["step"])),
        (2400, "2250.0", None),
        (3200, "2870.1", (2870, ["surplus", "step"])),
        (3200, "2870.0", None),
        (1600, "1500.0", (1880, ["deficit", "step"])),  # a higher target is for everybody
    ],
)
def test_nobody_who_eats_less_already_is_asked_for_less(
    present: int, eats: str, expected: Kcal
) -> None:
    assert kcal(who(HIM, eats=eats), present) == expected


# ---------------------------------------------------------------- after an answer

KCAL: ChangeType = "kcal_target_changed"
PROTEIN: ChangeType = "protein_target_changed"


def answered(change: ChangeType, weeks_ago: int, *, approved: bool) -> tuple[Answer, ...]:
    return (Answer(SUNDAY - weeks_ago * WEEK, change, approved),)


@pytest.mark.parametrize(
    ("weeks_ago", "approved", "lower", "higher"),
    [
        (1, True, None, (2450, ["step"])),
        (2, True, None, (2450, ["step"])),
        (3, True, (2250, ["step"]), (2450, ["step"])),
        (1, False, None, None),
        (2, False, None, None),
        (3, False, (2250, ["step"]), (2450, ["step"])),
    ],
    ids=["yes, 1", "yes, 2", "yes, 3", "no, 1", "no, 2", "no, 3"],
)
def test_the_calories_rest_for_two_reviews(
    weeks_ago: int, approved: bool, lower: Kcal, higher: Kcal
) -> None:
    """A yes holds a lower target back and no higher one, a no holds both. Neither holds the
    protein back."""
    him = who(HIM, answers=answered(KCAL, weeks_ago, approved=approved), protein_target_g=None)
    assert kcal(him, 2400) == lower
    assert kcal(who(him, goal=goal("80")), 2300) == higher
    assert protein(him) == 130


@pytest.mark.parametrize(
    ("weeks_ago", "approved", "grams"),
    [(1, False, None), (2, False, None), (3, False, 130), (1, True, 130)],
)
def test_the_protein_rests_for_two_reviews_after_a_no(
    weeks_ago: int, approved: bool, grams: int | None
) -> None:
    """After a yes a lower target is the user's own, and the question is asked again. The calories
    do not rest with it."""
    him = who(HIM, answers=answered(PROTEIN, weeks_ago, approved=approved), protein_target_g=100)
    assert protein(him) == grams
    assert kcal(him, 2400) == (2250, ["step"])


def test_a_newer_yes_does_not_undo_a_no() -> None:
    answers = answered(KCAL, 2, approved=False) + answered(KCAL, 1, approved=True)
    assert kcal(who(HIM, goal=goal("80"), answers=answers), 2300) is None


# ---------------------------------------------------------------- protein


@pytest.mark.parametrize(
    ("weight", "present", "grams"),
    [
        # 1.6 x 80 = 128 to 2.2 x 80 = 176
        ("80.00", None, 130),
        ("80.00", 120, 130),
        ("80.00", 127, 130),
        ("80.00", 128, None),
        ("80.00", 176, None),
        ("80.00", 200, None),  # above the range: the user's own
        ("81.25", 120, 130),  # exactly 130
        ("81.32", 130, 135),  # 130.1
        # The weight counts up to a BMI of 30, 30 x 1.8 x 1.8 = 97.20 kg: 155.5 to 213.8
        ("97.20", 150, 160),
        ("104.00", 150, 160),
        ("104.00", 155, 160),
        ("104.00", 156, None),
        ("140.00", 160, None),  # 224 of the whole weight
    ],
)
def test_the_protein_target_is_raised_to_the_low_end_of_the_range_and_never_lowered(
    weight: str, present: int | None, grams: int | None
) -> None:
    assert protein(who(HIM, weight=weight, protein_target_g=present)) == grams


def test_the_protein_reason_names_the_weight_that_counts() -> None:
    [(change, reason)] = propose(who(HIM, weight="104.00", kcal_target=1930, protein_target_g=150))
    assert change == ProteinTargetChanged(type="protein_target_changed", before=150, after=160)
    assert reason.model_dump(mode="json") == CAPPED_PROTEIN_REASON_EXAMPLE
