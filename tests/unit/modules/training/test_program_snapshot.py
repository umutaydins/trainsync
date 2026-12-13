"""P9.4, ADR 0043: a program's content as one value, format 1 (`program_snapshot.py`)."""

import json
from datetime import time, timedelta, timezone
from decimal import Decimal

from trainsync.modules.training.models import Program, ProgramDay, ProgramExercise
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
    snapshot_of,
)


def planned(
    exercise_id: int, position: int, kg: str | None = None, progression: str = "double"
) -> ProgramExercise:
    return ProgramExercise(
        exercise_id=exercise_id,
        position=position,
        sets=3,
        rep_min=8,
        rep_max=12,
        rest_seconds=90,
        start_weight_kg=None if kg is None else Decimal(kg),
        progression=progression,
    )


def program() -> Program:
    return Program(name="Upper/Lower", goal="hypertrophy", days_per_week=2, weeks=8)


def exercise(exercise_id: int, kg: str | None = None) -> SnapshotExercise:
    return SnapshotExercise(
        exercise_id=exercise_id,
        sets=3,
        rep_min=8,
        rep_max=12,
        rest_seconds=90,
        start_weight_kg=None if kg is None else Decimal(kg),
        progression="double",
    )


def test_days_by_place_and_exercises_by_position() -> None:
    lower = ProgramDay(day_index=1, name="Lower", weekday=3, start_time=None)
    upper = ProgramDay(day_index=0, name="Upper", weekday=None, start_time=time(18, 0))
    # Rows out of order: the second day first, a day's exercises against their positions.
    days = [
        (lower, [planned(1, 1), planned(5, 0)]),
        (upper, [planned(22, 2), planned(20, 0, "60.25"), planned(20, 1)]),
    ]

    snapshot = snapshot_of(program(), days)

    assert snapshot == ProgramSnapshot(
        format=1,
        name="Upper/Lower",
        goal="hypertrophy",
        weeks=8,
        days=(
            SnapshotDay(
                name="Upper",
                weekday=None,
                start_time=time(18, 0),
                exercises=(exercise(20, "60.25"), exercise(20), exercise(22)),
            ),
            SnapshotDay(
                name="Lower", weekday=3, start_time=None, exercises=(exercise(5), exercise(1))
            ),
        ),
    )


def test_the_stored_form() -> None:
    day = ProgramDay(day_index=0, name="Full", weekday=None, start_time=time(7, 30, 15))
    rows = [(day, [planned(20, 0, "100.00"), planned(1, 1, progression="none")])]

    stored = snapshot_of(program(), rows).model_dump(mode="json")

    assert stored == {
        "format": 1,
        "name": "Upper/Lower",
        "goal": "hypertrophy",
        "weeks": 8,
        "days": [
            {
                "name": "Full",
                "weekday": None,
                "start_time": "07:30:15",
                "exercises": [
                    {
                        "exercise_id": 20,
                        "sets": 3,
                        "rep_min": 8,
                        "rep_max": 12,
                        "rest_seconds": 90,
                        "start_weight_kg": 100.0,
                        "progression": "double",
                    },
                    {
                        "exercise_id": 1,
                        "sets": 3,
                        "rep_min": 8,
                        "rep_max": 12,
                        "rest_seconds": 90,
                        "start_weight_kg": None,
                        "progression": "none",
                    },
                ],
            }
        ],
    }
    # A weight's form never makes a difference: 100 equals 100.00.
    assert ProgramSnapshot.model_validate(stored) == snapshot_of(program(), rows)
    assert isinstance(stored["days"][0]["exercises"][0]["start_weight_kg"], float)


def test_a_start_time_keeps_no_offset() -> None:
    """The `time` column drops an offset and keeps the clock time, so a content keeps the time in
    that form: a body sent with an offset compares equal to the rows it wrote (P9.4's QA finding
    1, closed in P9.17), and a version stored with one before reads back without it."""
    plus_3 = timezone(timedelta(hours=3))
    day = SnapshotDay(
        name="Upper A", weekday=0, start_time=time(18, 0, tzinfo=plus_3), exercises=()
    )

    assert day.start_time == time(18, 0)
    assert day.start_time is not None
    assert day.start_time.tzinfo is None
    assert day.model_dump(mode="json")["start_time"] == "18:00:00"
    stored = {"name": "Upper A", "weekday": 0, "start_time": "18:00:00+03:00", "exercises": []}
    assert SnapshotDay.model_validate(stored) == SnapshotDay(
        name="Upper A", weekday=0, start_time=time(18, 0), exercises=()
    )


# The text PostgreSQL gave for version 1 of the program "Upper/Lower" of
# `tests/integration/migrations/test_program_versions_migration.py` (`snapshot::text`, read from a
# run of it on 2026-12-12): its own order of keys, a weight with its scale (`60.25`, `100.00`), a
# time with a fraction cut short (`06:15:30.5`).
MIGRATED = (
    '{"days": [{"name": "Upper", "weekday": 0, "exercises": [{"sets": 3, "rep_max": 12, '
    '"rep_min": 8, "exercise_id": 20, "progression": "double", "rest_seconds": 90, '
    '"start_weight_kg": 60.25}, {"sets": 3, "rep_max": 12, "rep_min": 8, "exercise_id": 22, '
    '"progression": "none", "rest_seconds": 90, "start_weight_kg": 100.00}], "start_time": '
    '"06:15:30.5"}, {"name": "Lower", "weekday": 3, "exercises": [{"sets": 3, "rep_max": 12, '
    '"rep_min": 8, "exercise_id": 1, "progression": "double", "rest_seconds": 90, '
    '"start_weight_kg": null}], "start_time": "07:30:15"}, {"name": "Rest", "weekday": null, '
    '"exercises": [], "start_time": null}], "goal": "hypertrophy", "name": "Upper/Lower", '
    '"weeks": 8, "format": 1}'
)


def test_the_form_the_migration_writes_reads_back() -> None:
    upper = ProgramDay(day_index=0, name="Upper", weekday=0, start_time=time(6, 15, 30, 500000))
    lower = ProgramDay(day_index=1, name="Lower", weekday=3, start_time=time(7, 30, 15))
    rest = ProgramDay(day_index=2, name="Rest", weekday=None, start_time=None)
    rows = [
        (upper, [planned(20, 0, "60.25"), planned(22, 1, "100.00", progression="none")]),
        (lower, [planned(1, 0)]),
        (rest, []),
    ]

    # As the application reads a JSONB column: `json.loads`, so the weights come back as floats.
    assert ProgramSnapshot.model_validate(json.loads(MIGRATED)) == snapshot_of(program(), rows)
