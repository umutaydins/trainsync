"""P9.6, ADR 0046 (row B of docs/log/P9.6-brief.md): every limit holds on every proposal, over
20,000 random people from a fixed seed.

The bounds are written out here from ADR 0046 and take nothing from the rule: what it calls its
floor, its BMR or its step is what this test doubts.
"""

import json
import random
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from typing import cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.nutrition.models import NutritionProfile, Sex
from trainsync.modules.proposals.nutrition.approval import is_stale
from trainsync.modules.proposals.nutrition.changes import (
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
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.stats.models import Goal

D = Decimal
PEOPLE = 20_000
KCAL: ChangeType = "kcal_target_changed"
PROTEIN: ChangeType = "protein_target_changed"


def _bmr(review: TargetReview, weight: Decimal) -> Decimal:
    age = review.review_date.year - review.birth_year
    by_sex = 5 if review.sex is Sex.MALE else -161
    return 10 * weight + D("6.25") * review.height_cm - 5 * age + by_sex


def _person(r: random.Random) -> TargetReview:
    """Weights to 0.01 kg and an estimate to 0.1 kcal between 1.2 and 2.5 times the BMR, as they are
    read. The present target and the goal lie near enough for the limits to meet."""
    sunday = date(2026, 12, 13) + timedelta(weeks=r.randint(0, 400))
    height = D(r.randint(1400, 2050)) / 10
    bmi = D(r.randint(160, 420)) / 10
    trend = (bmi * height * height / 10_000).quantize(D("0.01"))
    sex = r.choice(list(Sex))
    born = sunday.year - r.randint(16, 85)
    latest = trend + D(r.randint(-300, 300)) / 100
    target = trend + D(r.randint(-1500, 800)) / 100
    start = None if r.random() < 0.1 else trend + D(r.randint(-600, 600)) / 100
    by = None if r.random() < 0.4 else sunday + timedelta(days=r.randint(-20, 300))
    base = TargetReview(
        review_date=sunday,
        sex=sex,
        birth_year=born,
        height_cm=height,
        kcal_target=None,
        protein_target_g=None if r.random() < 0.2 else r.randint(40, 260),
        goal=WeightGoal(id=r.randint(1, 99), target_kg=target, target_date=by, start_kg=start),
        trend_kg=trend,
        latest_kg=latest,
        tdee_kcal=D(0),
        mean_intake_kcal=D(0),
        logged_days=r.choice((3, 4, 5, 6, 7, 7, 7, 7)),
        answers=tuple(
            Answer(
                sunday - timedelta(weeks=r.randint(1, 4)),
                r.choice((KCAL, PROTEIN)),
                r.random() < 0.5,
            )
            for _ in range(r.choice((0, 0, 0, 1, 2)))
        ),
    )
    tdee = (_bmr(base, trend) * r.randint(1200, 2500) / 1000).quantize(D("0.1"))
    return TargetReview(
        **{
            **{name: getattr(base, name) for name in TargetReview.__slots__},
            "tdee_kcal": tdee,
            "mean_intake_kcal": max(D(500), tdee + D(r.randint(-9000, 6000)) / 10),
            "kcal_target": None
            if r.random() < 0.15
            else max(1, int(tdee) + r.randint(-1500, 1200)),
        }
    )


def _rests(review: TargetReview, change: ChangeType, *, approved: bool) -> bool:
    """An answer of one of the two Sundays before."""
    sundays = {review.review_date - timedelta(days=7), review.review_date - timedelta(days=14)}
    return any(
        a.change == change and a.approved is approved and a.review_date in sundays
        for a in review.answers
    )


def _check_person(review: TargetReview) -> None:
    """Who may get a proposal at all."""
    assert review.review_date.year - review.birth_year > 18
    assert review.logged_days >= 5


def _check_calories(
    review: TargetReview, change: KcalTargetChanged, reason: EnergyTargetReason
) -> None:
    after, tdee, trend = D(change.after), review.tdee_kcal, review.trend_kg
    # A loss of 1 kg a week is 1100 kcal a day.
    floors = {
        "bmr": max(_bmr(review, trend), _bmr(review, review.latest_kg)),
        "least_intake": D(1500 if review.sex is Sex.MALE else 1200),
        "deficit": tdee * 75 / 100,
        "weekly_loss": tdee - trend * 75 / 10_000 * 1100,
    }
    metres = review.height_cm / 100
    older = review.review_date.year - review.birth_year >= 70
    if min(trend, review.goal.target_kg) / (metres * metres) < (22 if older else 20):
        floors["no_deficit"] = tdee
        # Under the line only a target that is there is raised: no first one, no lower one.
        assert review.kcal_target is not None
        assert after > review.kcal_target
    for name, kcal in floors.items():
        # The BMR counts to 0.1 kcal, as it is shown.
        assert after >= kcal - (D("0.05") if name == "bmr" else 0), name
    floor, ceiling = max(floors.values()), tdee * 115 / 100
    assert after <= ceiling
    assert change.after % 10 == 0

    # One step, unless the present target lies outside the floor and the ceiling: then the first
    # multiple of ten inside.
    present = review.mean_intake_kcal if review.kcal_target is None else D(review.kcal_target)
    if after - present > 150:
        assert after - 10 < floor
    if present - after > 150:
        assert after + 10 > ceiling
    if review.kcal_target is not None:  # 150 kcal apart, before the rounding to ten
        assert abs(after - present) > 140
    # Not for less while less is eaten, nor after a yes; after a no nothing.
    if after < present:
        assert review.mean_intake_kcal > after
        assert not _rests(review, KCAL, approved=True)
    assert not _rests(review, KCAL, approved=False)

    # The reason tells the same.
    assert abs(reason.planned_kg_per_week - (after - tdee) / 1100) <= D("0.005")
    assert tdee - reason.aimed_kcal <= trend * 75 / 10_000 * 1100 + D("0.05")
    assert reason.aimed_kcal <= ceiling + D("0.05")
    assert set(reason.limits) <= {*floors, "surplus", "step"}
    if "step" in reason.limits:
        assert abs(after - present) >= 140


def _check_protein(review: TargetReview, change: ProteinTargetChanged) -> None:
    metres = review.height_cm / 100
    weight = min(review.trend_kg, 30 * metres * metres)
    low, high = weight * 16 / 10, weight * 22 / 10
    tolerance = D("0.07")  # the weight to 0.01 kg and the grams to 0.1
    assert low - tolerance <= change.after <= high + tolerance
    assert change.after < low + 5 + tolerance
    assert change.after % 5 == 0
    if review.protein_target_g is not None:  # only ever raised
        assert review.protein_target_g < low + tolerance
        assert change.after > review.protein_target_g
    assert not _rests(review, PROTEIN, approved=False)


@pytest.fixture(scope="module")
def people() -> list[TargetReview]:
    r = random.Random(20261213)
    return [_person(r) for _ in range(PEOPLE)]


def test_every_limit_holds_on_every_proposal(people: list[TargetReview]) -> None:
    limits: Counter[str] = Counter()
    for review in people:
        targets = propose(review)
        if targets:
            _check_person(review)
        for change, reason in targets:
            if isinstance(change, KcalTargetChanged):
                assert isinstance(reason, EnergyTargetReason)
                _check_calories(review, change, reason)
                limits.update(reason.limits)
                limits["calories"] += 1
            else:
                assert isinstance(reason, ProteinTargetReason)
                _check_protein(review, change)
                limits["protein"] += 1
    # The run says something only if it met every limit, and often.
    assert limits["calories"] > 4000
    assert limits["protein"] > 2000
    names = "bmr", "least_intake", "deficit", "weekly_loss", "no_deficit", "surplus", "step"
    assert min(limits[name] for name in names) > 150, limits


class _Session:
    """Takes the row that `add_nutrition` writes."""

    def add(self, row: object) -> None:
        pass

    async def flush(self) -> None:
        pass


async def test_a_proposal_is_not_stale_as_it_is_made(people: list[TargetReview]) -> None:
    """Stored as JSON and read back, its reasons give the numbers that the profile and the goal it
    was made from give (A19, B4)."""
    proposals = ProposalRepository(cast(AsyncSession, _Session()), 1)
    made = 0
    for review in people:
        if not (targets := propose(review)):
            continue
        row = await proposals.add_nutrition(review.review_date, targets)
        row.payload, row.reasons = json.loads(json.dumps([row.payload, row.reasons]))
        profile = NutritionProfile(
            sex=review.sex.value,
            birth_year=review.birth_year,
            height_cm=review.height_cm,
            kcal_target=review.kcal_target,
            protein_target_g=review.protein_target_g,
        )
        goal = review.goal
        as_set = Goal(id=goal.id, target=goal.target_kg, target_date=goal.target_date)
        assert not is_stale(row, profile, as_set, review.review_date), review
        made += 1
    assert made > 6000
