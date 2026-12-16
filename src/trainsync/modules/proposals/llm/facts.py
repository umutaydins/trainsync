"""What the provider is sent for a draft, beside the constant instructions of `prompt.py` (P9.7,
ADR 0047): the fields of these models and nothing else.

They hold no id of the user, no date, no weight and nothing about the body or food, though the
`Review` they are made from knows some of it. The names the user gave stay here: the program's is no
field, a day's is sent only when it is one of the generator's, and an exercise of their own is a
"custom exercise". The wish is the one text of theirs that leaves.
"""

from pydantic import BaseModel

from trainsync.modules.coach.schedule import PlannedDay, weekday_of
from trainsync.modules.proposals.llm.bounds import offered
from trainsync.modules.proposals.rules.values import Lift, Planned, Review
from trainsync.modules.proposals.rules.volume import weekly_sets
from trainsync.modules.training.generator import Role
from trainsync.modules.training.generator_templates import TEMPLATES
from trainsync.modules.training.models import Equipment, Muscle, ProgramGoal
from trainsync.modules.training.program_snapshot import SnapshotDay

OWN_EXERCISE = "custom exercise"
GENERATED_NAMES = frozenset(name for days in TEMPLATES.values() for name, _ in days)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class PlaceFacts(BaseModel):
    """A planned exercise."""

    place: int
    exercise: str
    muscle: Muscle
    equipment: Equipment
    role: Role | None
    sets: int
    rep_min: int
    rep_max: int
    rest_seconds: int


class DayFacts(BaseModel):
    day: int
    weekday: str
    name: str | None
    exercises: list[PlaceFacts]


class SwapFacts(BaseModel):
    """An exercise that can take the place of a planned one."""

    exercise_id: int
    exercise: str
    muscle: Muscle
    equipment: Equipment
    role: Role | None


class DraftFacts(BaseModel):
    goal: ProgramGoal
    weekly_sets: dict[Muscle, int]
    days: list[DayFacts]
    swaps: list[SwapFacts]
    wish: str


def draft_facts(review: Review, wish: str) -> str:
    """The message to the model, as one JSON object; a field without a value is left out."""
    places: dict[int, list[Planned]] = {}
    for planned in review.planned:
        places.setdefault(planned.address.day_index, []).append(planned)
    swaps = {lift.id: lift for planned in review.planned for lift in offered(review, planned)}
    facts = DraftFacts(
        goal=review.content.goal,
        weekly_sets=dict(weekly_sets(review.content, review.lifts)),
        days=[
            DayFacts(
                day=index,
                weekday=_weekday(day, index, len(review.content.days)),
                name=day.name if day.name in GENERATED_NAMES else None,
                exercises=[_place(review, planned) for planned in places.get(index, [])],
            )
            for index, day in enumerate(review.content.days)
        ],
        swaps=[_swap(swaps[exercise_id]) for exercise_id in sorted(swaps)],
        wish=wish,
    )
    return facts.model_dump_json(exclude_none=True)


def _weekday(day: SnapshotDay, index: int, days_per_week: int) -> str:
    """The day's own, or the one of the default spread on which the app expects it."""
    planned = PlannedDay(index, index, day.name, day.weekday, day.start_time)
    return WEEKDAYS[weekday_of(planned, days_per_week)]


def _place(review: Review, planned: Planned) -> PlaceFacts:
    lift, exercise = review.lifts[planned.exercise.exercise_id], planned.exercise
    return PlaceFacts(
        place=planned.address.position,
        exercise=OWN_EXERCISE if lift.is_custom else lift.name,
        muscle=lift.primary_muscle,
        equipment=lift.equipment,
        role=lift.role,
        sets=exercise.sets,
        rep_min=exercise.rep_min,
        rep_max=exercise.rep_max,
        rest_seconds=exercise.rest_seconds,
    )


def _swap(lift: Lift) -> SwapFacts:
    return SwapFacts(
        exercise_id=lift.id,
        exercise=lift.name,
        muscle=lift.primary_muscle,
        equipment=lift.equipment,
        role=lift.role,
    )
