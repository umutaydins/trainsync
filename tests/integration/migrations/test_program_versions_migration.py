"""Migration 0026 (P9.4, ADR 0043): every program gets version 1 of its content as it is, no
workout gets a version, and the downgrade keeps every program, day, planned exercise and workout.

Seeded at 0025 with two invented users: days inserted out of their places, exercises whose
positions do not follow their ids, a start time with a fraction of a second, a null weight, a day
without exercises and a program without days.
"""

import asyncio
from collections.abc import Iterator
from datetime import time
from decimal import Decimal
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
    snapshot_of,
)
from trainsync.modules.training.repository import ProgramRepository

pytestmark = pytest.mark.integration

USERS = ("alice", "bob")
# (user, name, goal, weeks, days per week): the programs at 0025.
PROGRAMS = (
    ("alice", "Upper/Lower", "hypertrophy", 8, 3),
    ("alice", "Empty", "strength", 4, 1),
    ("bob", "Full body", "general", 6, 1),
)
# (program, day_index, name, weekday, start time), in the order of insertion: by id the days run
# 1, 0, 2, against their places.
DAYS = (
    ("Upper/Lower", 1, "Lower", 3, "07:30:15"),
    ("Upper/Lower", 0, "Upper", 0, "06:15:30.5"),
    ("Upper/Lower", 2, "Rest", None, None),
    ("Full body", 0, "Full", None, None),
)
# (program, day_index, exercise slug, position, kg, progression), in the order of insertion: by id
# the exercises of "Upper" run against their positions.
EXERCISES = (
    ("Upper/Lower", 0, "dumbbell-bench-press", 1, "100.00", "none"),
    ("Upper/Lower", 0, "bench-press", 0, "60.25", "double"),
    ("Upper/Lower", 1, "back-squat", 0, None, "double"),
    ("Full body", 0, "deadlift", 1, "82.30", "double"),
    ("Full body", 0, "back-squat", 0, None, "double"),
)


async def _run(url: str, sql: str, **params: object) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: object) -> list[tuple[Any, ...]]:
    return asyncio.run(_run(url, sql, **params))


def _id(url: str, sql: str, **params: object) -> int:
    return int(run(url, sql, **params)[0][0])


def _seed(url: str) -> None:
    for name in USERS:
        run(
            url,
            "INSERT INTO users (email, password_hash, display_name, role, timezone)"
            " VALUES (:e, '!', :n, 'user', 'UTC')",
            e=f"{name}@example.com",
            n=name,
        )
    for user, name, goal, weeks, per_week in PROGRAMS:
        run(
            url,
            "INSERT INTO programs (user_id, name, goal, days_per_week, weeks, created_at)"
            " SELECT id, :name, :goal, :per_week, :weeks, '2026-01-05T10:00:00Z'"
            " FROM users WHERE display_name = :user",
            name=name,
            goal=goal,
            per_week=per_week,
            weeks=weeks,
            user=user,
        )
    for program, index, name, weekday, start in DAYS:
        run(
            url,
            "INSERT INTO program_days (user_id, program_id, day_index, name, weekday, start_time)"
            " SELECT user_id, id, :index, :name, :weekday, :start FROM programs WHERE name = :p",
            index=index,
            name=name,
            weekday=weekday,
            start=None if start is None else time.fromisoformat(start),
            p=program,
        )
    for program, index, slug, position, kg, progression in EXERCISES:
        run(
            url,
            "INSERT INTO program_exercises (user_id, program_day_id, exercise_id, position, sets,"
            " rep_min, rep_max, rest_seconds, start_weight_kg, progression)"
            " SELECT d.user_id, d.id, e.id, :position, 3, 8, 12, 90, :kg, :progression"
            " FROM program_days d JOIN programs p ON p.id = d.program_id, exercises e"
            " WHERE p.name = :p AND d.day_index = :index AND e.slug = :slug"
            " AND e.user_id IS NULL",
            position=position,
            kg=None if kg is None else Decimal(kg),
            progression=progression,
            p=program,
            index=index,
            slug=slug,
        )
    # A workout on a day of each user, and a free one.
    for day in ("Upper", "Full", None):
        run(
            url,
            "INSERT INTO workouts (user_id, client_id, started_at, program_day_id)"
            " SELECT u.id, gen_random_uuid(), '2026-01-06T18:00:00Z', d.id FROM users u"
            " LEFT JOIN program_days d ON d.user_id = u.id AND d.name = :day"
            " WHERE u.display_name = :user",
            day=day,
            user="bob" if day == "Full" else "alice",
        )


@pytest.fixture
def at_0025(pg_url: str) -> Iterator[Config]:
    """Two users' programs and workouts at 0025; back at head afterwards."""
    config = alembic_config(pg_url)
    command.downgrade(config, "0025")
    try:
        _seed(pg_url)
        yield config
    finally:
        command.upgrade(config, "head")


async def _contents(url: str) -> dict[int, ProgramSnapshot]:
    """Every program's content as the application reads its rows, by program id."""
    engine = create_async_engine(url, poolclass=NullPool)
    contents = {}
    try:
        async with async_sessionmaker(engine)() as session:
            rows = (await session.execute(text("SELECT id, user_id FROM programs"))).all()
            for program_id, user_id in rows:
                tree = await ProgramRepository(session, user_id).tree(program_id)
                assert tree is not None
                contents[program_id] = snapshot_of(tree.program, tree.days)
    finally:
        await engine.dispose()
    return contents


def _planned(url: str, slug: str, kg: str | None, progression: str) -> SnapshotExercise:
    exercise_id = _id(url, "SELECT id FROM exercises WHERE slug = :s AND user_id IS NULL", s=slug)
    weight = None if kg is None else Decimal(kg)
    return SnapshotExercise(
        exercise_id=exercise_id,
        sets=3,
        rep_min=8,
        rep_max=12,
        rest_seconds=90,
        start_weight_kg=weight,
        progression=progression,
    )


def test_0026_gives_every_program_its_first_version(pg_url: str, at_0025: Config) -> None:
    before = run(pg_url, "SELECT now()")[0][0]
    command.upgrade(at_0025, "0026")

    versions = run(
        pg_url,
        "SELECT p.id, p.name, u.display_name, v.user_id = p.user_id, v.version,"
        " v.change_source, v.reason, v.restored_version, v.created_at >= :before, v.snapshot"
        " FROM program_versions v JOIN programs p ON p.id = v.program_id"
        " JOIN users u ON u.id = v.user_id ORDER BY p.id",
        before=before,
    )
    assert [row[1:9] for row in versions] == [
        ("Upper/Lower", "alice", True, 1, "user", None, None, True),
        ("Empty", "alice", True, 1, "user", None, None, True),
        ("Full body", "bob", True, 1, "user", None, None, True),
    ]
    stored = {row[0]: ProgramSnapshot.model_validate(row[9]) for row in versions}
    # As the application reads each program's rows now (A16: as models, not as text).
    assert stored == asyncio.run(_contents(pg_url))
    # And as written out by hand: days by place, exercises by position.
    upper_lower, empty, full_body = (stored[row[0]] for row in versions)
    assert upper_lower == ProgramSnapshot(
        format=1,
        name="Upper/Lower",
        goal="hypertrophy",
        weeks=8,
        days=(
            SnapshotDay(
                name="Upper",
                weekday=0,
                start_time=time(6, 15, 30, 500000),
                exercises=(
                    _planned(pg_url, "bench-press", "60.25", "double"),
                    _planned(pg_url, "dumbbell-bench-press", "100", "none"),
                ),
            ),
            SnapshotDay(
                name="Lower",
                weekday=3,
                start_time=time(7, 30, 15),
                exercises=(_planned(pg_url, "back-squat", None, "double"),),
            ),
            SnapshotDay(name="Rest", weekday=None, start_time=None, exercises=()),
        ),
    )
    assert empty == ProgramSnapshot(format=1, name="Empty", goal="strength", weeks=4, days=())
    assert [e.start_weight_kg for e in full_body.days[0].exercises] == [None, Decimal("82.3")]
    assert run(pg_url, "SELECT DISTINCT current_version FROM programs") == [(1,)]
    assert run(
        pg_url, "SELECT count(*), count(program_version_id), count(program_day_id) FROM workouts"
    ) == [(3, 0, 2)]


def _rows(url: str) -> dict[str, list[tuple[Any, ...]]]:
    return {
        table: run(url, f"SELECT * FROM {table} ORDER BY id")  # noqa: S608  (test constants)
        for table in ("programs", "program_days", "program_exercises", "workouts")
    }


def _columns(url: str) -> set[tuple[str, str]]:
    rows = run(
        url,
        "SELECT table_name, column_name FROM information_schema.columns"
        " WHERE table_name IN ('programs', 'workouts')",
    )
    return {(t, c) for t, c in rows}


def test_0026_steps_down_without_losing_a_program(pg_url: str, at_0025: Config) -> None:
    rows, columns = _rows(pg_url), _columns(pg_url)
    command.upgrade(at_0025, "0026")
    # A second version of Bob's program, and workouts that started under a version.
    full_body = _id(pg_url, "SELECT id FROM programs WHERE name = 'Full body'")
    run(
        pg_url,
        "INSERT INTO program_versions (user_id, program_id, version, snapshot, change_source)"
        " SELECT user_id, program_id, 2, snapshot, 'user' FROM program_versions"
        " WHERE program_id = :p",
        p=full_body,
    )
    run(pg_url, "UPDATE programs SET current_version = 2 WHERE id = :p", p=full_body)
    run(
        pg_url,
        "UPDATE workouts w SET program_version_id = v.id FROM program_days d, program_versions v"
        " WHERE d.id = w.program_day_id AND v.program_id = d.program_id AND v.version = 1",
    )
    assert run(pg_url, "SELECT count(program_version_id) FROM workouts") == [(2,)]

    command.downgrade(at_0025, "0025")

    assert run(pg_url, "SELECT to_regclass('program_versions')") == [(None,)]
    assert _columns(pg_url) == columns
    assert _rows(pg_url) == rows
    # The upgrade again gives every program its version 1, of its content then.
    command.upgrade(at_0025, "0026")
    assert run(pg_url, "SELECT program_id, version FROM program_versions ORDER BY program_id") == [
        (program_id, 1) for (program_id, *_) in rows["programs"]
    ]
    assert run(pg_url, "SELECT DISTINCT current_version FROM programs") == [(1,)]
