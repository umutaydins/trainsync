"""P9.17, acceptance row 1: the routine a program day becomes at Hevy (`modules/hevy/routines.py`,
plan 2.1) and the hash that decides whether it is sent again (plan 2.2)."""

import hashlib
import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from tests.support.hevy import fake_backed_client
from trainsync.core.settings import Settings
from trainsync.modules.hevy.routines import (
    RoutineDay,
    RoutineExercise,
    payload_hash,
    routine_exercise,
    routine_payload,
)
from trainsync.modules.training.math import SetEntry
from trainsync.modules.training.models import Equipment, Muscle
from trainsync.modules.training.models import Progression as ProgressionKind
from trainsync.modules.training.progression import Action, suggest
from trainsync.modules.training.schemas import ExerciseOut
from trainsync.modules.training.workout_schemas import PlannedExercise, SuggestionOut

NOTE = "Managed by trainsync."
FOLDER = 7


def _exercise(
    exercise_id: int,
    template_id: str | None,
    *,
    sets: int = 3,
    reps: tuple[int, int] = (8, 12),
    rest: int = 90,
    kg: str | None = "60",
) -> RoutineExercise:
    return RoutineExercise(
        exercise_id=exercise_id,
        template_id=template_id,
        sets=sets,
        rep_min=reps[0],
        rep_max=reps[1],
        rest_seconds=rest,
        weight_kg=None if kg is None else Decimal(kg),
    )


def _day(*exercises: RoutineExercise) -> RoutineDay:
    return RoutineDay(program_day_id=11, title="Upper A", exercises=exercises)


def _sent(day: RoutineDay) -> dict[str, Any]:
    return routine_payload(day, FOLDER, NOTE).draft.model_dump(mode="json", exclude_none=True)


def test_a_rep_range_and_equal_reps() -> None:
    day = _day(
        _exercise(1, "T-BENCH", sets=3, reps=(8, 12), rest=90, kg="60"),
        _exercise(2, "T-SQUAT", sets=4, reps=(5, 5), rest=180, kg=None),
    )

    payload = routine_payload(day, FOLDER, NOTE)

    assert payload.left_out == ()
    ranged = {"type": "normal", "weight_kg": 60.0, "rep_range": {"start": 8, "end": 12}}
    assert payload.draft.model_dump(mode="json", exclude_none=True) == {
        "title": "Upper A",
        "folder_id": FOLDER,
        "notes": NOTE,
        "exercises": [
            {"exercise_template_id": "T-BENCH", "rest_seconds": 90, "sets": [ranged] * 3},
            {
                "exercise_template_id": "T-SQUAT",
                "rest_seconds": 180,
                "sets": [{"type": "normal", "reps": 5}] * 4,
            },
        ],
    }


def _planned(suggestion: SuggestionOut, start: str | None) -> PlannedExercise:
    exercise = ExerciseOut(
        id=1,
        slug="bench-press",
        name="Bench Press",
        primary_muscle=Muscle.CHEST,
        secondary_muscles=[],
        equipment=Equipment.BARBELL,
        movement_pattern=None,
        is_custom=False,
    )
    return PlannedExercise(
        exercise=exercise,
        sets=3,
        rep_min=8,
        rep_max=12,
        rest_seconds=90,
        start_weight_kg=None if start is None else Decimal(start),
        progression=ProgressionKind.DOUBLE,
        last_performance=None,
        suggestion=suggestion,
    )


def _session(name: str, *reps: int, kg: str = "60") -> list[SetEntry]:
    return [SetEntry(name, 1, r, Decimal(kg)) for r in reps]


@pytest.mark.parametrize(
    ("sessions", "start", "action", "weight"),
    [
        ([_session("a", 12, 12, 12)], "40", Action.INCREASE, 62.5),
        ([_session("a", 10, 9, 8)], "40", Action.HOLD, 60.0),
        ([_session("a", 8, 7, 6), _session("b", 8, 6, 6)], "40", Action.DELOAD, 53.75),
        ([], "40", Action.START, 40.0),
        ([], None, Action.START, None),
    ],
    ids=["increase", "hold", "deload", "start", "none"],
)
def test_the_weight_after_each_action(
    sessions: list[list[SetEntry]], start: str | None, action: Action, weight: float | None
) -> None:
    """The weight `GET …/next-day` suggests (ADR 0018) goes into every set; none: no weight."""
    found = suggest(
        sessions, 8, 12, planned_sets=3, start_weight_kg=None if start is None else Decimal(start)
    )
    assert found.action is action
    planned = _planned(SuggestionOut.from_suggestion(found, from_proposal=False), start)

    sent = _sent(_day(routine_exercise(planned, "T-BENCH")))

    sets = sent["exercises"][0]["sets"]
    assert len(sets) == 3
    for one in sets:
        if weight is None:
            assert "weight_kg" not in one
        else:
            assert one["weight_kg"] == weight


def test_an_exercise_without_a_template_is_left_out_and_named() -> None:
    day = _day(
        _exercise(1, "T-BENCH"), _exercise(5, None), _exercise(2, "T-ROW"), _exercise(6, None)
    )

    payload = routine_payload(day, FOLDER, NOTE)

    assert payload.left_out == (5, 6)
    templates = [e.exercise_template_id for e in payload.draft.exercises]
    assert templates == ["T-BENCH", "T-ROW"]


def _canonical(body: dict[str, Any]) -> bytes:
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).digest()


BASE = _day(_exercise(1, "T-BENCH"), _exercise(2, "T-ROW", kg=None))


@pytest.mark.parametrize(
    ("other", "note"),
    [
        (_day(_exercise(1, "T-BENCH", kg="62.5"), _exercise(2, "T-ROW", kg=None)), NOTE),
        (_day(_exercise(1, "T-BENCH", rest=120), _exercise(2, "T-ROW", kg=None)), NOTE),
        (_day(_exercise(1, "T-OTHER"), _exercise(2, "T-ROW", kg=None)), NOTE),
        (BASE, "Trainsync yönetir."),
    ],
    ids=["weight", "rest", "template", "note"],
)
def test_the_hash_changes_with_what_is_sent(other: RoutineDay, note: str) -> None:
    same = routine_payload(BASE, FOLDER, NOTE).draft
    again = routine_payload(_day(*BASE.exercises), FOLDER, NOTE).draft
    changed = routine_payload(other, FOLDER, note).draft

    assert payload_hash(same) == payload_hash(again)
    assert len(payload_hash(same)) == 32
    assert payload_hash(changed) != payload_hash(same)


async def test_the_hash_is_the_body_as_sent(settings: Settings) -> None:
    """The SHA-256 of the canonical JSON of what `update_routine` sends, without its wrapper; the
    key order of the model does not matter."""
    bodies: list[bytes] = []

    def answer(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        return httpx.Response(200, json={"routine": {"id": "r-1", "title": "Upper A"}})

    draft = routine_payload(BASE, FOLDER, NOTE).draft
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        await fake_backed_client(http, settings).update_routine(SecretStr("k"), "r-1", draft)

    (sent,) = bodies
    routine = json.loads(sent)["routine"]
    assert payload_hash(draft) == _canonical(routine)
    reordered = dict(reversed(list(routine.items())))
    assert _canonical(reordered) == payload_hash(draft)
