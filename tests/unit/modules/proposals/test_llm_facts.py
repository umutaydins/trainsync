"""P9.7, ADR 0047: what is sent to the provider for a draft, field by field against a list written
by hand from the brief's Q5, and the bounds the constant instructions state. Pure; the program is
asked about on Sunday 13 December 2026.
"""

import json
from dataclasses import replace
from datetime import time
from decimal import Decimal

from tests.support.reviews import (
    ID,
    LIBRARY,
    custom,
    dec,
    ex,
    program,
    review,
    session,
    sets,
)
from trainsync.modules.checkin.models import CheckinStatus
from trainsync.modules.proposals.llm.facts import draft_facts
from trainsync.modules.proposals.llm.prompt import DRAFT_PROMPT
from trainsync.modules.proposals.rules.values import Review, StrengthGoal, WeightGoal
from trainsync.modules.training.models import Equipment, MovementPattern, Muscle, ProgramGoal
from trainsync.modules.training.program_snapshot import ProgramSnapshot, SnapshotExercise

BENCH, CURL = ID["bench-press"], ID["dumbbell-curl"]
MINE, MY_PRESS, MY_FLY = 900, 901, 902
LIFTS = {
    **LIBRARY,
    MINE: replace(custom(MINE, Muscle.CHEST), name="Ayşe press", slug="ayse-press"),
    MY_PRESS: replace(
        custom(MY_PRESS, Muscle.CHEST, Equipment.BARBELL, MovementPattern.HORIZONTAL_PUSH),
        name="Zeynep's bench",
    ),
    # Not in the program: one of the user's own is never offered.
    MY_FLY: custom(MY_FLY, Muscle.CHEST, Equipment.DUMBBELL, MovementPattern.HORIZONTAL_PUSH),
}
WISH = "Perşembe daha az set olsun."


def named(content: ProgramSnapshot, *names: tuple[str, int | None]) -> ProgramSnapshot:
    days = tuple(
        day.model_copy(update={"name": name, "weekday": weekday, "start_time": time(18, 5)})
        for day, (name, weekday) in zip(content.days, names, strict=True)
    )
    return content.model_copy(update={"name": "Ayşe's comeback", "days": days})


def private() -> Review:
    """A program with private names, lifted weights, a weight goal and everything else that a review
    knows of its user."""
    plan = program(
        [ex(BENCH, 4, 5, 8, 82.25, rest=150), ex(CURL, 3, 10, 15, 14, rest=60)],
        [ex(MINE, 3, 8, 12, 31.5), ex(MY_PRESS, 2, 6, 10, 61.5, rest=120)],
        goal=ProgramGoal.STRENGTH,
    )
    return review(
        named(plan, ("Upper A", None), ("Moda with Deniz", 5)),
        [session(dec(11), sets(BENCH, 97.5, 8, 7, 7, rpe=[9.5]))],
        program_id=4711,
        base_version=83,
        lifts=LIFTS,
        checkins={dec(10): CheckinStatus.SKIPPED},
        weight_goal=WeightGoal(86, Decimal("71.3")),
        trend_kg=Decimal("76.4"),
        strength_goal=StrengthGoal(87, BENCH),
    )


def test_the_message_is_these_fields_and_no_others() -> None:
    """Not here: the program's name, the second day's, which is the user's own, the names of the two
    exercises of their own, a start time, a weight, the progression, a date, an id but the offered
    exercises'. The first day has no weekday: of two days a week the first is on Monday."""
    message = draft_facts(private(), WISH)
    assert json.loads(message) == {
        "goal": "strength",
        "weekly_sets": {"chest": 9, "biceps": 3},
        "days": [
            {
                "day": 0,
                "weekday": "monday",
                "name": "Upper A",
                "exercises": [
                    {
                        "place": 0,
                        "exercise": "Bench Press",
                        "muscle": "chest",
                        "equipment": "barbell",
                        "role": "compound",
                        "sets": 4,
                        "rep_min": 5,
                        "rep_max": 8,
                        "rest_seconds": 150,
                    },
                    {
                        "place": 1,
                        "exercise": "Dumbbell Curl",
                        "muscle": "biceps",
                        "equipment": "dumbbell",
                        "role": "accessory",
                        "sets": 3,
                        "rep_min": 10,
                        "rep_max": 15,
                        "rest_seconds": 60,
                    },
                ],
            },
            {
                "day": 1,
                "weekday": "saturday",
                "exercises": [
                    {
                        "place": 0,
                        "exercise": "custom exercise",
                        "muscle": "chest",
                        "equipment": "dumbbell",
                        "sets": 3,
                        "rep_min": 8,
                        "rep_max": 12,
                        "rest_seconds": 90,
                    },
                    {
                        "place": 1,
                        "exercise": "custom exercise",
                        "muscle": "chest",
                        "equipment": "barbell",
                        "role": "compound",
                        "sets": 2,
                        "rep_min": 6,
                        "rep_max": 10,
                        "rest_seconds": 120,
                    },
                ],
            },
        ],
        "swaps": [
            {
                "exercise_id": ID[slug],
                "exercise": name,
                "muscle": muscle,
                "equipment": equipment,
                "role": role,
            }
            for slug, name, muscle, equipment, role in (
                ("incline-bench-press", "Incline Bench Press", "chest", "barbell", "compound"),
                ("dumbbell-bench-press", "Dumbbell Bench Press", "chest", "dumbbell", "compound"),
                (
                    "incline-dumbbell-press",
                    "Incline Dumbbell Press",
                    "chest",
                    "dumbbell",
                    "compound",
                ),
                ("push-up", "Push-Up", "chest", "bodyweight", "compound"),
                ("dip", "Dip", "chest", "bodyweight", "compound"),
                ("barbell-curl", "Barbell Curl", "biceps", "barbell", "accessory"),
                ("hammer-curl", "Hammer Curl", "biceps", "dumbbell", "accessory"),
            )
        ],
        "wish": WISH,
    }
    assert WISH in message  # as it was written, not as `\u015f` and the like


def test_nothing_that_was_lifted_or_weighed_changes_the_message() -> None:
    made = private()
    heavier: list[SnapshotExercise] = [
        e.model_copy(update={"start_weight_kg": Decimal(200), "progression": "none"})
        for e in made.content.days[0].exercises
    ]
    first = made.content.days[0].model_copy(update={"exercises": tuple(heavier)})
    content = made.content.model_copy(update={"days": (first, made.content.days[1]), "weeks": 52})
    other = replace(
        made, content=content, sessions=(), checkins={}, trend_kg=None, weight_goal=None
    )
    assert draft_facts(other, WISH) == draft_facts(made, WISH)


def test_a_program_without_exercises_is_a_message_too() -> None:
    message = json.loads(draft_facts(review(program([], [])), WISH))
    assert message == {
        "goal": "general",
        "weekly_sets": {},
        "days": [
            {"day": 0, "weekday": "monday", "exercises": []},
            {"day": 1, "weekday": "thursday", "exercises": []},
        ],
        "swaps": [],
        "wish": WISH,
    }


def test_the_instructions_state_the_bounds_the_rules_hold() -> None:
    """Written out from ADR 0047 and the table of the brief, section 4.3: a bound that moves has to
    move here too, and a sentence that no longer fits it has to be read again."""
    for bound in (
        "At most 8 places change.",
        "An exercise has 1 to 5 sets.",
        "no more than 24 sets a week, and no cut takes it under 6.",
        "at most 2 sets a week more than the program planned seven days ago.",
        "`rep_min` is 3 or more, and `rep_max` is 3 to 5 above it.",
        "`strength` 9 for a compound and 13 for an accessory;",
        "`hypertrophy` 15 for a compound and 15 for an accessory;",
        "`general` 15 for a compound and 15 for an accessory.",
        "A rest is 60 to 180 seconds, in steps of 15.",
        'A "custom exercise" stays where it is.',
        "the app sets a lower weight by itself where a recent session gives it one.",
    ):
        assert bound in DRAFT_PROMPT, bound
    assert "{" not in DRAFT_PROMPT
