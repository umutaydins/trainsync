"""What a program proposal holds: its typed changes and the reasons for them (P9.5, ADR 0045).
A nutrition proposal's are in `nutrition/changes.py`.

A change is an entry of `training/program_diff.py` (ADR 0043). A proposal's list of changes is the
diff between the program and its proposed content, in the diff's order; each names the reason it
belongs to by its place in the list of reasons. A reason is a rule's id, `rule`, with the numbers
the rule saw, never a sentence: clients write the words in the user's language. A draft by the model
(P9.7, ADR 0047) has one reason per place it changes, `llm_draft`.

`proposals.payload` and `proposals.reasons` hold `model_dump(mode="json")` of these models, a
weight as a JSON number. The models set no limit, so one tightened later never makes a stored
proposal unreadable.
"""

from collections.abc import Iterable, Sequence
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from trainsync.modules.training.models import Muscle
from trainsync.modules.training.program_diff import DiffEntry
from trainsync.modules.training.schemas import Kg

SETS_CHANGE_EXAMPLE: dict[str, Any] = {
    "type": "sets_changed",
    "day_index": 0,
    "position": 0,
    "exercise_id": 20,
    "before": 5,
    "after": 4,
}
STALLED_LIFT_EXAMPLE: dict[str, Any] = {
    "rule": "stalled_lift",
    "atomic": False,
    "exercise_id": 20,
    "weight_kg": 80.0,
    "reps": [[5, 5, 5, 5, 5], [5, 5, 5, 5, 5], [5, 5, 5, 5, 4]],
    "action": "reps",
    "to_kg": 72.5,
}
OVERPERFORMANCE_EXAMPLE: dict[str, Any] = {
    "rule": "overperformance",
    "atomic": False,
    "exercise_id": 32,
    "rep_max": 10,
    "reps": [[12, 12, 12], [13, 12, 12]],
    "from_kg": 100.0,
    "to_kg": 105.0,
}
# Barbell row, 3 sets to 4: a back that is planned 12 sets a week gets 13.
LLM_DRAFT_EXAMPLE: dict[str, Any] = {
    "rule": "llm_draft",
    "atomic": True,
    "exercise_id": 32,
    "muscle": "back",
    "weekly_sets_before": 12,
    "weekly_sets_after": 13,
}


def _example(example: dict[str, Any]) -> ConfigDict:
    return ConfigDict(frozen=True, json_schema_extra={"examples": [example]})


Atomic = Annotated[
    bool,
    Field(
        description="Its changes can only be approved together: true for `low_adherence` and "
        "`llm_draft`"
    ),
]
PlannedExercise = Annotated[int, Field(description="The planned exercise it judged")]
ReasonPlace = Annotated[int, Field(description="The reason it belongs to: an index into `reasons`")]
Minor = Annotated[
    bool,
    Field(
        description="A rest, or a weight within 5 % of the working weight. With "
        "`auto_apply_minor` on, the review applies a reason whose changes are all minor. Always "
        "false for `source` `llm`: a draft is applied only by you"
    ),
]
# One session's working sets, in order.
Reps = tuple[int, ...]


class StalledLiftReason(BaseModel):
    """Three sessions with all the planned sets and the same top weight, in which neither the best
    set nor the total reps of the planned sets grew."""

    model_config = _example(STALLED_LIFT_EXAMPLE)

    rule: Literal["stalled_lift"]
    atomic: Atomic
    exercise_id: PlannedExercise
    weight_kg: Kg = Field(description="The top weight of the three sessions")
    reps: tuple[Reps, ...] = Field(
        description="The reps of the working sets of the three sessions, which had all the planned "
        "sets, oldest session first"
    )
    action: Literal["reps", "swap"] = Field(
        description="`reps`: another rep range, with the weight for it; `swap`: another exercise"
    )
    to_kg: Kg | None = Field(
        default=None,
        description="The weight proposed for the new rep range; null for a swap, or when none "
        "above 0 is left",
    )


class DeloadReason(BaseModel):
    """Two sessions that got harder (the e1RM fell at a high RPE), or that both had a working set
    below the planned minimum of reps."""

    model_config = _example(
        {
            "rule": "deload",
            "atomic": False,
            "exercise_id": 1,
            "trigger": "rpe",
            "rep_min": 3,
            "reps": [[5, 5, 5], [4, 4, 4]],
            "e1rm_kg": [116.67, 113.33],
            "average_rpe": 9.5,
            "from_kg": 100.0,
            "to_kg": 90.0,
        }
    )

    rule: Literal["deload"]
    atomic: Atomic
    exercise_id: PlannedExercise
    trigger: Literal["rpe", "missed_rep_min"] = Field(
        description="`rpe`: the e1RM fell while the average RPE was 9 or more; `missed_rep_min`: "
        "both sessions had a working set below the planned minimum of reps"
    )
    rep_min: int = Field(description="The planned minimum of reps")
    reps: tuple[Reps, ...] = Field(
        description="The reps of the working sets of the two sessions, the earlier one first"
    )
    e1rm_kg: tuple[Kg, ...] | None = Field(
        default=None,
        description="The best e1RM of the two sessions, the earlier one first; null when one of "
        "them has none",
    )
    average_rpe: float | None = Field(
        default=None, description="Over the two sessions' sets that carry one; null when none does"
    )
    from_kg: Kg = Field(description="The weight of the later session")
    to_kg: Kg | None = Field(
        default=None, description="The lighter weight proposed; null when none above 0 is left"
    )


class DeloadEndReason(BaseModel):
    """A deload was trained and its sets are still off: they come back."""

    model_config = _example(
        {"rule": "deload_end", "atomic": False, "exercise_id": 1, "proposal_id": 9}
    )

    rule: Literal["deload_end"]
    atomic: Atomic
    exercise_id: PlannedExercise
    proposal_id: int = Field(description="The proposal that held the deload")


class OverperformanceReason(BaseModel):
    """Two sessions in which every working set went at least two reps past the planned maximum."""

    model_config = _example(OVERPERFORMANCE_EXAMPLE)

    rule: Literal["overperformance"]
    atomic: Atomic
    exercise_id: PlannedExercise
    rep_max: int = Field(description="The planned maximum of reps")
    reps: tuple[Reps, ...] = Field(
        description="The reps of the working sets of the two sessions, the earlier one first"
    )
    from_kg: Kg = Field(description="The weight of the later session")
    to_kg: Kg = Field(description="The heavier weight proposed")


class AdherenceWeek(BaseModel):
    """One ISO week of the adherence (ADR 0020), as the review counted it (ADR 0045)."""

    model_config = _example({"week_start": "2026-12-07", "planned": 4, "done": 1})

    week_start: date = Field(description="Its Monday")
    planned: int = Field(description="Planned days, without the sick and injured ones")
    done: int = Field(
        description="Trained days, at most `planned`: days with a check-in `done` or `partial`, "
        "and days without a check-in that have a logged workout"
    )


class LowAdherenceReason(BaseModel):
    """Fewer than 60 % of the planned days trained in each of the last two weeks."""

    model_config = _example(
        {
            "rule": "low_adherence",
            "atomic": True,
            "weeks": [
                {"week_start": "2026-11-30", "planned": 4, "done": 2},
                {"week_start": "2026-12-07", "planned": 4, "done": 1},
            ],
            "action": "fewer_days",
            "days_per_week": 4,
        }
    )

    rule: Literal["low_adherence"]
    atomic: Atomic
    weeks: tuple[AdherenceWeek, ...] = Field(description="The two weeks, the earlier one first")
    action: Literal["fewer_days", "shorter_sessions"] = Field(
        description="`fewer_days`: the program made again with one day less; `shorter_sessions`: "
        "the same days with less to do in them"
    )
    days_per_week: int = Field(description="The program's days per week at the review")


class GoalVolumeCutReason(BaseModel):
    """Strength fell fast while the user's goal is a lower weight."""

    model_config = _example(
        {
            "rule": "goal_volume_cut",
            "atomic": False,
            "goal_id": 7,
            "trend_kg": 80.0,
            "target_kg": 75.0,
            "strength_change_pct": -5.9,
        }
    )

    rule: Literal["goal_volume_cut"]
    atomic: Atomic
    goal_id: int = Field(description="The active `weight` goal")
    trend_kg: Kg = Field(description="The trend weight on the day of the review")
    target_kg: Kg = Field(description="The goal's target")
    strength_change_pct: float = Field(
        description="The median change of the compound lifts' best e1RM from the first two of the "
        "last four weeks to the other two, in percent"
    )


class TemplateSwitchReason(BaseModel):
    """A strength goal on a hypertrophy program."""

    model_config = _example(
        {"rule": "template_switch", "atomic": False, "goal_id": 8, "exercise_id": 1}
    )

    rule: Literal["template_switch"]
    atomic: Atomic
    goal_id: int = Field(description="The active `e1rm` goal")
    exercise_id: int = Field(description="The goal's exercise")


class VolumeRebalanceReason(BaseModel):
    """A muscle's planned weekly sets lie outside the bounds."""

    model_config = _example(
        {
            "rule": "volume_rebalance",
            "atomic": False,
            "muscle": "chest",
            "weekly_sets": 5,
            "bound": 6,
        }
    )

    rule: Literal["volume_rebalance"]
    atomic: Atomic
    muscle: Muscle
    weekly_sets: int = Field(description="The planned sets per week with it as primary muscle")
    bound: int = Field(description="The bound it is beyond: 6 sets (below) or 24 (above)")


class LlmDraftReason(BaseModel):
    """A place of the program that a draft you asked for changes (`source` `llm`, ADR 0047). It
    holds no words of the model."""

    model_config = _example(LLM_DRAFT_EXAMPLE)

    rule: Literal["llm_draft"]
    atomic: Atomic
    exercise_id: int = Field(
        description="The exercise planned there, also when the draft puts another one in its place"
    )
    muscle: Muscle = Field(description="Its primary muscle")
    weekly_sets_before: int = Field(
        description="The planned sets per week with it as primary muscle when the draft was made"
    )
    weekly_sets_after: int = Field(description="The same with every change of the draft")
    from_kg: Kg | None = Field(
        default=None,
        description="The weight last lifted there, when the draft brings a new start weight for a "
        "higher rep range; null otherwise",
    )


Reason = Annotated[
    StalledLiftReason
    | DeloadReason
    | DeloadEndReason
    | OverperformanceReason
    | LowAdherenceReason
    | GoalVolumeCutReason
    | TemplateSwitchReason
    | VolumeRebalanceReason
    | LlmDraftReason,
    Field(discriminator="rule"),
]


class ProposedChange(BaseModel):
    """One change of the program, with its place in the list of reasons."""

    model_config = _example({"change": SETS_CHANGE_EXAMPLE, "reason": 0, "minor": False})

    change: DiffEntry = Field(description="In the form of a program's diff (ADR 0043)")
    reason: ReasonPlace
    minor: Minor


_CHANGES: TypeAdapter[list[ProposedChange]] = TypeAdapter(list[ProposedChange])
_REASONS: TypeAdapter[list[Reason]] = TypeAdapter(list[Reason])


def stored_changes(payload: list[dict[str, Any]]) -> list[ProposedChange]:
    """A program proposal's changes, read back from `proposals.payload`."""
    return _CHANGES.validate_python(payload)


def stored_reasons(reasons: list[dict[str, Any]]) -> list[Reason]:
    """A program proposal's reasons, read back from `proposals.reasons`."""
    return _REASONS.validate_python(reasons)


def version_reason(reasons: Iterable[Reason]) -> str:
    """The reason of the version that applies these firings (ADR 0045): their rules, each once, in
    order."""
    return ", ".join(dict.fromkeys(reason.rule for reason in reasons))


def exercises_of_reasons(reasons: Sequence[Reason]) -> set[int]:
    """The exercises the reasons name; a week, a goal's weight or a muscle names none."""
    return {
        reason.exercise_id
        for reason in reasons
        if not isinstance(reason, LowAdherenceReason | GoalVolumeCutReason | VolumeRebalanceReason)
    }
