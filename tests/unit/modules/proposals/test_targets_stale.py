"""P9.6, ADR 0046: when a proposal of targets is stale (`nutrition/approval.py`), over plain rows.

One person, whose numbers are all different: male, born 1991, 180 cm, a trend weight of 80.00 kg and
a latest weight of 81.30. The BMR of the reason is the one of 81.30 in the year of the review:
813 + 1125 - 5 x 35 + 5 = 1768. The protein counts 80.00 kg, below the 97.2 kg of a BMI of 30. The
goal of 75 kg has a date.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.nutrition.approval import is_stale
from trainsync.modules.stats.models import Goal

D = Decimal
BY = date(2027, 6, 1)
KCAL: dict[str, Any] = {"type": "kcal_target_changed", "before": 2400, "after": 2250}
PROTEIN: dict[str, Any] = {"type": "protein_target_changed", "before": 120, "after": 130}
ENERGY_REASON: dict[str, Any] = {
    "rule": "energy_target",
    "atomic": False,
    "goal_id": 7,
    "goal_kg": 75.0,
    "goal_date": "2027-06-01",
    "trend_kg": 80.0,
    "weight_kg": 81.3,
    "bmr_kcal": 1768.0,
    "tdee_kcal": 2522.2,
    "mean_intake_kcal": 2400.0,
    "aimed_kcal": 2296.0,
    "planned_kg_per_week": -0.25,
    "limits": [],
}
PROTEIN_REASON: dict[str, Any] = {
    "rule": "protein_target",
    "atomic": False,
    "trend_kg": 80.0,
    "weight_kg": 80.0,
    "low_g": 128.0,
    "high_g": 176.0,
}


def _proposal(
    *pairs: tuple[dict[str, Any], dict[str, Any]], sunday: date = date(2026, 12, 13)
) -> Proposal:
    return Proposal(
        kind="nutrition",
        status="pending",
        review_date=sunday,
        payload=[
            {"change": change, "reason": place, "minor": False}
            for place, (change, _) in enumerate(pairs)
        ],
        reasons=[reason for _, reason in pairs],
    )


def _profile(**changed: Any) -> NutritionProfile:
    values: dict[str, Any] = {
        "sex": "male",
        "birth_year": 1991,
        "height_cm": D("180.0"),
        "activity_baseline": "light",
        "kcal_target": 2400,
        "protein_target_g": 120,
        "updated_at": datetime(2026, 12, 1, tzinfo=UTC),
    }
    return NutritionProfile(**{**values, **changed})


def _goal(**changed: Any) -> Goal:
    return Goal(**{"id": 7, "kind": "weight", "target": D("75.00"), "target_date": BY, **changed})


CALORIES, GRAMS = (KCAL, ENERGY_REASON), (PROTEIN, PROTEIN_REASON)


def _stale(
    proposal: Proposal, profile: NutritionProfile | None, goal: Goal | None, after: int = 1
) -> bool:
    """On the day after its Sunday, or so many days after it."""
    return is_stale(proposal, profile, goal, proposal.review_date + timedelta(after))


@pytest.mark.parametrize(
    ("profile", "goal", "calories", "protein"),
    [
        pytest.param(_profile(), _goal(), False, False, id="nothing"),
        pytest.param(
            _profile(activity_baseline="moderate", updated_at=datetime(2026, 12, 14, tzinfo=UTC)),
            _goal(updated_at=datetime(2026, 12, 14, tzinfo=UTC)),
            False,
            False,
            id="saved again, with another activity",
        ),
        pytest.param(None, _goal(), True, True, id="no profile any more"),
        pytest.param(_profile(kcal_target=2410), _goal(), True, False, id="the calories"),
        pytest.param(_profile(kcal_target=None), _goal(), True, False, id="no calorie target"),
        pytest.param(_profile(protein_target_g=121), _goal(), False, True, id="the protein"),
        pytest.param(_profile(protein_target_g=None), _goal(), False, True, id="no protein target"),
        pytest.param(_profile(), _goal(target=D("74.99")), True, False, id="the goal's target"),
        pytest.param(_profile(), _goal(target_date=date(2027, 6, 2)), True, False, id="its date"),
        pytest.param(_profile(), _goal(target_date=None), True, False, id="its date cleared"),
        pytest.param(_profile(), _goal(id=8), True, False, id="another goal, the same numbers"),
        pytest.param(_profile(), None, True, True, id="no active weight goal"),
        pytest.param(_profile(sex="female"), _goal(), True, False, id="the sex"),
        pytest.param(_profile(birth_year=1990), _goal(), True, False, id="the birth year"),
        # 80 kg stays under a BMI of 30 at 180.1 cm, so the protein is the same.
        pytest.param(_profile(height_cm=D("180.1")), _goal(), True, False, id="the height"),
    ],
)
def test_what_makes_a_proposal_stale(
    profile: NutritionProfile | None, goal: Goal | None, calories: bool, protein: bool
) -> None:
    """Without a profile or a weight goal the user could get no proposal any more, so neither
    change stands (A39). Else each of the two goes by its own reason, and one that is stale makes
    the whole proposal stale, in either order."""
    assert _stale(_proposal(CALORIES), profile, goal) is calories
    assert _stale(_proposal(GRAMS), profile, goal) is protein
    assert _stale(_proposal(CALORIES, GRAMS), profile, goal) is (calories or protein)
    assert _stale(_proposal(GRAMS, CALORIES), profile, goal) is (calories or protein)


@pytest.mark.parametrize(
    ("height", "stale"),
    [
        pytest.param("180.0", False, id="the same"),
        # 30 x 1.79 x 1.79 = 96.12
        pytest.param("179.0", True, id="lower: less counts"),
        pytest.param("181.0", True, id="higher: more counts"),  # 98.28
    ],
)
def test_a_height_that_moves_the_protein_s_weight(height: str, stale: bool) -> None:
    """104 kg at 180 cm counts 97.2 kg (A19)."""
    counted = {**PROTEIN_REASON, "trend_kg": 104.0, "weight_kg": 97.2, "low_g": 155.5}
    proposal = _proposal(({**PROTEIN, "after": 160}, {**counted, "high_g": 213.8}))
    assert _stale(proposal, _profile(height_cm=D(height)), _goal()) is stale


@pytest.mark.parametrize(
    ("after", "stale"),
    [
        pytest.param(0, False, id="its Sunday"),
        pytest.param(7, False, id="the next Sunday, whose review expires it"),
        pytest.param(8, True, id="the Monday after that"),
        pytest.param(36, True, id="five weeks on"),
    ],
)
def test_nothing_stands_from_the_eighth_day_on(after: int, stale: bool) -> None:
    """Also where no review ran since (A38). Nothing else changed; the protein alone included."""
    for changes in ((CALORIES,), (GRAMS,), (CALORIES, GRAMS)):
        assert _stale(_proposal(*changes), _profile(), _goal(), after) is stale


def test_a_goal_without_a_date_is_the_same_goal() -> None:
    proposal = _proposal((KCAL, {**ENERGY_REASON, "goal_date": None}))
    assert not _stale(proposal, _profile(), _goal(target_date=None))
    assert _stale(proposal, _profile(), _goal())


@pytest.mark.parametrize(
    ("birth_year", "bmr", "sunday", "stale"),
    [
        # 813 + 1125 - 5 x 18 + 5 = 1853 and 813 + 1125 - 5 x 19 + 5 = 1848
        pytest.param(2008, 1853.0, date(2026, 12, 13), True, id="18 in that year, so maybe 17"),
        pytest.param(2007, 1848.0, date(2026, 12, 13), False, id="19 in that year"),
        pytest.param(2008, 1848.0, date(2027, 1, 3), False, id="19 in the year after"),
        # Answered on the 2nd of January, when he is 19 by the year.
        pytest.param(2008, 1853.0, date(2026, 12, 27), True, id="18 in the review's year"),
    ],
)
def test_nothing_stands_for_a_user_who_may_be_under_18(
    birth_year: int, bmr: float, sunday: date, stale: bool
) -> None:
    """By a birth year corrected since the review, the protein alone included (A39). The BMR of the
    reason is the one of the new year here, so that the age alone decides."""
    profile = _profile(birth_year=birth_year)
    calories = (KCAL, {**ENERGY_REASON, "bmr_kcal": bmr})
    assert _stale(_proposal(calories, sunday=sunday), profile, _goal(), after=6) is stale
    assert _stale(_proposal(GRAMS, sunday=sunday), profile, _goal(), after=6) is stale


def test_the_age_is_the_one_of_the_review_s_year() -> None:
    """The review of 27 December 2020, approved in January: 813 + 1125 - 5 x 29 + 5 = 1798 (B4)."""
    reason = {**ENERGY_REASON, "bmr_kcal": 1798.0}
    proposal = _proposal((KCAL, reason), sunday=date(2020, 12, 27))
    assert not _stale(proposal, _profile(), _goal(), after=7)
