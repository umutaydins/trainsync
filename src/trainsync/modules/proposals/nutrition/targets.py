"""The calorie and protein targets a weekly review asks a user about, and the limits that hold them
(P9.6, ADR 0046). Pure: `inputs.py` reads the values, nothing here does.

The order is ADR 0046's, safety first:

1. Who gets no proposal at all (`propose`).
2. The floor and the ceiling hold every proposed target, whatever the goal and the step say.
3. The pace the goal asks for (`_pace`).
4. One step from the present target. A target outside the floor and the ceiling comes to them at
   once: the step gives way.
5. Under the line for a low BMI only a calorie target that is there is raised: no first one, no
   lower one. A log that leaves food out makes the estimate too low, and a floor cannot tell.

Then the rhythm: nothing for less than a step, no lower target for who eats less already, and a rest
after an answer (`_rests`). Why nothing was proposed is not told: it can be an age or a weight.

1 kg a week is `WEEKLY_KG` kcal a day. Weights are to 0.01 kg, calories and grams to 0.1: the form
in which the reasons store them, so a target can be worked out again from its reason.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import NamedTuple, get_args

from trainsync.modules.body.keys import round_value
from trainsync.modules.nutrition.energy import age_on, bmr_mifflin_st_jeor, tenth
from trainsync.modules.nutrition.expenditure import KCAL_PER_KG
from trainsync.modules.nutrition.models import Sex
from trainsync.modules.proposals.nutrition.changes import (
    ChangeType,
    EnergyTargetReason,
    KcalTargetChanged,
    Limit,
    NutritionReason,
    ProteinTargetChanged,
    ProteinTargetReason,
    TargetChange,
)

WEEKLY_KG = KCAL_PER_KG / 7

# Who gets nothing. Only the birth year is known: at a difference of 18 a user may still be 17
# (`docs/research/energy-deficit-limits.md`, 3).
MAYBE_UNDER_18 = 18
# Of the last seven days; what `expenditure.py` counts as a logged day. Seventeen full days and then
# four silent ones still give an estimate.
MIN_LOGGED_DAYS = 5

# The floor. The least intake beside the BMR: the lower end of what the US guideline of 2013 has
# prescribed (`docs/research/energy-deficit-limits.md`, 2).
LEAST_INTAKE: Mapping[Sex, Decimal] = {Sex.FEMALE: Decimal(1200), Sex.MALE: Decimal(1500)}
# GLIM's lines for a low BMI (`docs/research/energy-deficit-limits.md`, 1). While the trend weight
# or the goal lies under its line a calorie target is only ever raised, to the estimate at least.
LOW_BMI, LOW_BMI_OLDER, OLDER = Decimal(20), Decimal(22), 70
# A deficit of 25 % at most (the task's spec).
LEAST_OF_TDEE = Decimal("0.75")
# A loss of 0.75 % of the trend weight a week at most
# (`docs/research/weight-change-rate-and-protein.md`, 1).
MAX_LOSS = Decimal("0.0075")
# The ceiling, a surplus of 15 % at most (the task's spec).
MOST_OF_TDEE = Decimal("1.15")

# The pace without a date, as a share of the trend weight a week
# (`docs/research/weight-change-rate-and-protein.md`, 1 and 2). A gain is at least one step: under
# 54.5 kg 0.25 % is less, and nothing would ever be proposed.
LOSS, GAIN = Decimal("0.005"), Decimal("0.0025")
# A goal counts as reached from 1 % of it on.
REACHED = Decimal("0.01")

# kcal from the present target, at most; and what a change is worth asking for.
STEP = Decimal(150)
# After an answer, as reviews: this one and the one before it.
REST = timedelta(weeks=2)

# g of protein per kg, and the BMI up to whose weight a kg counts: the need does not grow with body
# fat (`docs/research/weight-change-rate-and-protein.md`, 3 and 4).
LEAST_PROTEIN, MOST_PROTEIN = Decimal("1.6"), Decimal("2.2")
PROTEIN_BMI = Decimal(30)


@dataclass(frozen=True, slots=True)
class WeightGoal:
    """The user's active `weight` goal."""

    id: int
    target_kg: Decimal
    target_date: date | None
    start_kg: Decimal | None  # the trend weight on the day it was set; None: no weight up to then


@dataclass(frozen=True, slots=True)
class Answer:
    """What the user said to one change of an earlier proposal."""

    review_date: date  # the Sunday of that proposal
    change: ChangeType
    approved: bool  # False also for a change that an approval left out


@dataclass(frozen=True, slots=True)
class TargetReview:
    """One user as of a Sunday. The numbers of the estimate are those of the day before it."""

    review_date: date
    sex: Sex
    birth_year: int
    height_cm: Decimal
    kcal_target: int | None
    protein_target_g: int | None
    goal: WeightGoal
    trend_kg: Decimal
    latest_kg: Decimal  # the latest daily weight, the Sunday's included
    tdee_kcal: Decimal
    mean_intake_kcal: Decimal  # of the logged days in the estimate's latest window
    logged_days: int  # of the seven days before the Sunday
    answers: tuple[Answer, ...]  # at least those of the two reviews before this one

    @property
    def age(self) -> int:
        return age_on(self.birth_year, self.review_date)

    @property
    def bmr_weight(self) -> Decimal:
        """The higher one, so the floor is never below the BMR that the profile shows."""
        return max(self.trend_kg, self.latest_kg)

    @property
    def bmr(self) -> Decimal:
        return bmr_mifflin_st_jeor(self.sex, self.bmr_weight, self.height_cm, self.age)


def weight_at(bmi: Decimal, height_cm: Decimal) -> Decimal:
    return bmi * height_cm * height_cm / 10_000


def protein_weight(trend_kg: Decimal, height_cm: Decimal) -> Decimal:
    """The weight the protein's range is computed with: the trend weight, up to a BMI of 30."""
    return min(trend_kg, round_value(weight_at(PROTEIN_BMI, height_cm)))


class Target(NamedTuple):
    """A target to ask the user about, and why."""

    change: TargetChange
    reason: NutritionReason


def propose(review: TargetReview) -> tuple[Target, ...]:
    """The calories, then the protein; empty when there is nothing to ask. Without an estimate or a
    weight goal there is no `TargetReview` at all."""
    floors = _floors(review)
    if (
        review.age <= MAYBE_UNDER_18
        or review.logged_days < MIN_LOGGED_DAYS
        or max(floors.values()) > review.tdee_kcal  # the BMR or the least intake: no room is left
    ):
        return ()
    found = (_calories(review, floors), _protein(review))
    return tuple(target for target in found if target is not None)


def _floors(review: TargetReview) -> dict[Limit, Decimal]:
    """What no proposed target lies below, by the name of the limit: the highest one holds."""
    tdee = review.tdee_kcal
    floors: dict[Limit, Decimal] = {
        "bmr": review.bmr,
        "least_intake": LEAST_INTAKE[review.sex],
        "deficit": LEAST_OF_TDEE * tdee,
        "weekly_loss": tdee - MAX_LOSS * review.trend_kg * WEEKLY_KG,
    }
    low = weight_at(LOW_BMI_OLDER if review.age >= OLDER else LOW_BMI, review.height_cm)
    if min(review.trend_kg, review.goal.target_kg) < low:
        floors["no_deficit"] = tdee
    return floors


def _pace(review: TargetReview) -> Decimal:
    """The kcal a day that the goal asks for beside the estimate, negative for a loss; a near date
    can ask for more than `MAX_LOSS`. The direction is the one from the day the goal was set, as in
    `stats/projection.py`, so a user who went past the goal has reached it."""
    goal, trend = review.goal, review.trend_kg
    down = goal.target_kg < (trend if goal.start_kg is None else goal.start_kg)
    left = trend - goal.target_kg if down else goal.target_kg - trend
    if left <= REACHED * goal.target_kg:
        return Decimal(0)
    days = 0 if goal.target_date is None else (goal.target_date - review.review_date).days
    if days > 0:
        kcal = left * KCAL_PER_KG / days
    elif down:
        kcal = LOSS * trend * WEEKLY_KG
    else:
        kcal = max(GAIN * trend * WEEKLY_KG, STEP)
    return -kcal if down else kcal


def _calories(review: TargetReview, floors: Mapping[Limit, Decimal]) -> Target | None:
    """The goal's pace, held between the floor and the ceiling, then one step toward it."""
    tdee, present = review.tdee_kcal, review.kcal_target
    floor, ceiling = max(floors.values()), MOST_OF_TDEE * tdee
    pace, most = _pace(review), MAX_LOSS * review.trend_kg * WEEKLY_KG
    asked = tenth(tdee + max(pace, -most))
    within = _between(asked, floor, ceiling)
    if present is not None and abs(within - present) < STEP:
        return None
    base = review.mean_intake_kcal if present is None else Decimal(present)
    stepped = _between(within, base - STEP, base + STEP)
    rounded = _multiple(stepped, 10, up=stepped < base)
    after = rounded
    if rounded < floor:
        after = _multiple(floor, 10, up=True)
    elif rounded > ceiling:
        after = _multiple(ceiling, 10, up=False)
    lower = after < base
    if (
        ("no_deficit" in floors and (present is None or lower))
        or (lower and review.mean_intake_kcal <= after)
        or _rests(review, "kcal_target_changed", lower=lower)
    ):
        return None

    # Each limit that moved the number on its way from the goal's pace.
    moved: set[Limit] = set()
    if -pace > most:
        moved.add("weekly_loss")
    if min(asked, rounded) < floor:
        moved.update(name for name, kcal in floors.items() if kcal == floor)
    if max(asked, rounded) > ceiling:
        moved.add("surplus")
    if _between(stepped, floor, ceiling) != within:
        moved.add("step")
    return Target(
        KcalTargetChanged(type="kcal_target_changed", before=present, after=int(after)),
        # What the goal asks for is not shown above the ceiling: nobody may be given it.
        _energy_reason(review, min(asked, tenth(ceiling)), after, moved),
    )


def _energy_reason(
    review: TargetReview, aimed: Decimal, after: Decimal, moved: set[Limit]
) -> EnergyTargetReason:
    goal, tdee = review.goal, review.tdee_kcal
    return EnergyTargetReason(
        rule="energy_target",
        atomic=False,
        goal_id=goal.id,
        goal_kg=goal.target_kg,
        goal_date=goal.target_date,
        trend_kg=review.trend_kg,
        weight_kg=review.bmr_weight,
        bmr_kcal=review.bmr,
        tdee_kcal=tdee,
        mean_intake_kcal=review.mean_intake_kcal,
        aimed_kcal=aimed,
        # `+ 0`: a zero is never stored as -0.0
        planned_kg_per_week=round_value((after - tdee) / WEEKLY_KG) + 0,
        limits=tuple(name for name in get_args(Limit) if name in moved),
    )


def _protein(review: TargetReview) -> Target | None:
    """Only ever raised: a target above the range is the user's own."""
    present = review.protein_target_g
    weight = protein_weight(review.trend_kg, review.height_cm)
    low = tenth(LEAST_PROTEIN * weight)
    if (present is not None and present >= low) or _rests(
        review, "protein_target_changed", lower=False
    ):
        return None
    return Target(
        ProteinTargetChanged(
            type="protein_target_changed", before=present, after=int(_multiple(low, 5, up=True))
        ),
        ProteinTargetReason(
            rule="protein_target",
            atomic=False,
            trend_kg=review.trend_kg,
            weight_kg=weight,
            low_g=low,
            high_g=tenth(MOST_PROTEIN * weight),
        ),
    )


def _rests(review: TargetReview, change: ChangeType, *, lower: bool) -> bool:
    """The question rests for two reviews after a no, and after a yes if it is for less."""
    return any(
        answer.change == change
        and answer.review_date >= review.review_date - REST
        and (lower or not answer.approved)
        for answer in review.answers
    )


def _between(value: Decimal, low: Decimal, high: Decimal) -> Decimal:
    return min(max(value, low), high)


def _multiple(value: Decimal, of: int, *, up: bool) -> Decimal:
    return (value / of).to_integral_value(ROUND_CEILING if up else ROUND_FLOOR) * of
