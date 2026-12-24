"""What a nutrition proposal holds: the targets it changes and the reasons for them (P9.6,
ADR 0046).

These are types of their own and no entries of a program's diff (ADR 0043), which the answers on a
program's versions show too. They are stored and answered in the form of a program proposal's
(`proposals/changes.py`): a change with its reason's place and `minor`, which is always false here,
and a reason as a rule's id with the numbers it saw, never a sentence. The calories come before the
protein in both lists.

A reason holds weights to 0.01 kg and calories and grams to 0.1, the values its rule computes with,
so a target can be checked from its reason.
"""

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from trainsync.modules.body.schemas import Number
from trainsync.modules.proposals.changes import Atomic, Minor, ReasonPlace

# One person: male, born 1991, 180 cm, a trend weight of 80.00 kg (the latest weight is lower), a
# goal of 75 kg without a date, the estimate of `TDEE_EXAMPLE` (`nutrition/schemas/tdee.py`).
# BMR          10 x 80 + 6.25 x 180 - 5 x 35 + 5 = 1755.0
# the goal     0.5 % of 80 kg is 0.4 kg a week: 2522.2 - 0.4 x 1100 = 2082.2
# the floor    the highest of 1755, 1500, 0.75 x 2522.2 = 1891.65 and 2522.2 - 0.0075 x 80 x 1100
#              = 1862.2, so 2082.2 stands
# the step     from 2400 at most 150: 2250, which is below the 2290.0 eaten
# it means     (2250 - 2522.2) / 1100 = -0.247 kg a week
KCAL_CHANGE_EXAMPLE: dict[str, Any] = {
    "type": "kcal_target_changed",
    "before": 2400,
    "after": 2250,
}
ENERGY_REASON_EXAMPLE: dict[str, Any] = {
    "rule": "energy_target",
    "atomic": False,
    "goal_id": 7,
    "goal_kg": 75.0,
    "trend_kg": 80.0,
    "weight_kg": 80.0,
    "bmr_kcal": 1755.0,
    "tdee_kcal": 2522.2,
    "mean_intake_kcal": 2290.0,
    "aimed_kcal": 2082.2,
    "planned_kg_per_week": -0.25,
    "limits": ["step"],
}
# The same person: 80 kg lies below the weight of a BMI of 30, 30 x 1.80 x 1.80 = 97.2 kg.
# 1.6 x 80 = 128 and 2.2 x 80 = 176; the target of 120 is below, the next multiple of 5 is 130.
PROTEIN_CHANGE_EXAMPLE: dict[str, Any] = {
    "type": "protein_target_changed",
    "before": 120,
    "after": 130,
}
PROTEIN_REASON_EXAMPLE: dict[str, Any] = {
    "rule": "protein_target",
    "atomic": False,
    "trend_kg": 80.0,
    "weight_kg": 80.0,
    "low_g": 128.0,
    "high_g": 176.0,
}
# Another person of 180 cm, with a trend weight of 104 kg: the range counts 97.2 kg of it.
# 1.6 x 97.2 = 155.52 and 2.2 x 97.2 = 213.84.
CAPPED_PROTEIN_REASON_EXAMPLE: dict[str, Any] = {
    "rule": "protein_target",
    "atomic": False,
    "trend_kg": 104.0,
    "weight_kg": 97.2,
    "low_g": 155.5,
    "high_g": 213.8,
}


def _examples(*examples: dict[str, Any]) -> ConfigDict:
    return ConfigDict(frozen=True, json_schema_extra={"examples": list(examples)})


class KcalTargetChanged(BaseModel):
    """The calorie target of the nutrition profile."""

    model_config = _examples(KCAL_CHANGE_EXAMPLE)

    type: Literal["kcal_target_changed"]
    before: int | None = Field(
        default=None, description="The target it replaces, in kcal a day; null: none was set"
    )
    after: int = Field(description="The target it proposes, in kcal a day")


class ProteinTargetChanged(BaseModel):
    """The protein target of the nutrition profile."""

    model_config = _examples(PROTEIN_CHANGE_EXAMPLE)

    type: Literal["protein_target_changed"]
    before: int | None = Field(
        default=None, description="The target it replaces, in g a day; null: none was set"
    )
    after: int = Field(description="The target it proposes, in g a day")


TargetChange = Annotated[
    KcalTargetChanged | ProteinTargetChanged,
    Field(discriminator="type"),
]
ChangeType = Literal["kcal_target_changed", "protein_target_changed"]

# The limits of ADR 0046 in the order a reason names them: the floors, the ceiling, the step.
Limit = Literal[
    "bmr",
    "least_intake",
    "deficit",
    "weekly_loss",
    "no_deficit",
    "surplus",
    "step",
]


class EnergyTargetReason(BaseModel):
    """The calorie target toward the active weight goal, within the limits of ADR 0046."""

    model_config = _examples(ENERGY_REASON_EXAMPLE)

    rule: Literal["energy_target"]
    atomic: Atomic
    goal_id: int = Field(description="The active `weight` goal")
    goal_kg: Number = Field(description="The goal's target")
    goal_date: date | None = Field(
        default=None, description="The date to reach it; null when the goal has none"
    )
    trend_kg: Number = Field(
        description="The trend weight on the day before the review, as `GET /v1/nutrition/tdee` "
        "gives it for that day"
    )
    weight_kg: Number = Field(
        description="The weight `bmr_kcal` is computed with: the higher of the trend weight and "
        "the latest weight"
    )
    bmr_kcal: Number = Field(description="The estimated BMR (Mifflin-St Jeor), in kcal a day")
    tdee_kcal: Number = Field(
        description="The estimated daily expenditure, as `GET /v1/nutrition/tdee` gives it for the "
        "day before the review"
    )
    mean_intake_kcal: Number = Field(
        description="The mean intake of the logged days in that estimate's latest window"
    )
    aimed_kcal: Number = Field(
        description="What the goal asks for: the pace its date needs, a loss at most 0.75 % of the "
        "trend weight a week and a gain at most 115 % of `tdee_kcal` (`limits` names `weekly_loss` "
        "or `surplus` when the goal asked for more); without a date, or once it has passed, 0.5 % "
        "a week for a loss and 0.25 % for a gain, which is 150 kcal a day at least; `tdee_kcal` "
        "once the goal is reached"
    )
    planned_kg_per_week: Number = Field(
        description="What the proposed target means for the weight: its distance from `tdee_kcal` "
        "divided by 1100; negative for a loss"
    )
    limits: tuple[Limit, ...] = Field(
        description="Each limit that moved the number between the goal's pace and the proposed "
        "target (ADR 0046); empty when none did. At least: `bmr` (`bmr_kcal`), `least_intake` "
        "(1200 kcal for female, 1500 for male), `deficit` (75 % of `tdee_kcal`), `weekly_loss` (a "
        "loss of 0.75 % of the trend weight a week), `no_deficit` (`tdee_kcal`, while the trend "
        "weight or the goal lies under the line of ADR 0046). At most: `surplus` (115 % of "
        "`tdee_kcal`), `step` (150 kcal from the present target, or from `mean_intake_kcal` "
        "without one)"
    )


class ProteinTargetReason(BaseModel):
    """The protein target lies below 1.6 g per kg, or there is none. A target above the range
    stays as it is."""

    model_config = _examples(PROTEIN_REASON_EXAMPLE, CAPPED_PROTEIN_REASON_EXAMPLE)

    rule: Literal["protein_target"]
    atomic: Atomic
    trend_kg: Number = Field(
        description="The trend weight on the day before the review, as `GET /v1/nutrition/tdee` "
        "gives it for that day"
    )
    weight_kg: Number = Field(
        description="The weight the range is computed with: the trend weight, up to the weight at "
        "a BMI of 30 for the profile's height"
    )
    low_g: Number = Field(
        description="1.6 g per kg of `weight_kg`; the proposed target is this, rounded up to 5 g"
    )
    high_g: Number = Field(description="2.2 g per kg of `weight_kg`")


NutritionReason = Annotated[
    EnergyTargetReason | ProteinTargetReason,
    Field(discriminator="rule"),
]


class ProposedTarget(BaseModel):
    """One change of a target as `proposals.payload` holds it, with its place in the list of
    reasons."""

    model_config = _examples({"change": KCAL_CHANGE_EXAMPLE, "reason": 0, "minor": False})

    change: TargetChange
    reason: ReasonPlace
    minor: Minor


_TARGETS: TypeAdapter[list[ProposedTarget]] = TypeAdapter(list[ProposedTarget])
_REASONS: TypeAdapter[list[NutritionReason]] = TypeAdapter(list[NutritionReason])


def stored_targets(payload: list[dict[str, Any]]) -> list[ProposedTarget]:
    """A nutrition proposal's changes, read back from `proposals.payload`."""
    return _TARGETS.validate_python(payload)


def stored_target_reasons(reasons: list[dict[str, Any]]) -> list[NutritionReason]:
    """Its reasons, read back from `proposals.reasons`."""
    return _REASONS.validate_python(reasons)
