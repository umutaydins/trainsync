"""Migration 0027 (P9.17, ADR 0040, "Routine push"): `hevy_routines` with its keys, checks and
cascades, the connection's `routines_created` and `routine_writes`, `pushed` in both link checks;
the downgrade turns a `pushed` link into `manual` and drops the rest, every other row kept.

Invented users, keys and ids only.
"""

import asyncio
import re
from typing import Any

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config

LINK = (
    "INSERT INTO hevy_exercise_links (user_id, hevy_template_id, exercise_id, hevy_title,"
    " hevy_type, hevy_secondary_muscles, origin) VALUES (:user, :template, :exercise, 'Custom',"
    " 'weight_reps', ARRAY[]::text[], :origin)"
)
ROUTINE = (
    "INSERT INTO hevy_routines (user_id, program_day_id, hevy_routine_id, program_version,"
    " payload_hash) VALUES (:user, :day, :routine, :version, :hash)"
)
HASH = bytes(32)


async def _run(url: str, sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    return asyncio.run(_run(url, sql, params))


async def _attempt(url: str, sql: str, params: dict[str, Any]) -> str:
    """The name of the constraint that refused the statement, or "accepted"; rolled back."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            try:
                await conn.execute(text(sql), params)
                found = "accepted"
            except IntegrityError as exc:
                match = re.search(r'constraint "(\w+)"', str(exc.orig))
                found = match.group(1) if match else str(exc.orig)
            await outer.rollback()
            return found
    finally:
        await engine.dispose()


def attempt(url: str, sql: str, **params: Any) -> str:
    return asyncio.run(_attempt(url, sql, params))


def _user(url: str, name: str, hevy_user_id: str) -> tuple[int, list[int]]:
    """A user with a connection and a program of two days; (user id, day ids)."""
    (user_id,) = run(
        url,
        "INSERT INTO users (email, password_hash, display_name, role, timezone)"
        " VALUES (:e, '!', :n, 'user', 'UTC') RETURNING id",
        e=f"{name}@example.com",
        n=name,
    )[0]
    run(
        url,
        "INSERT INTO hevy_connections (user_id, hevy_user_id) VALUES (:u, :h)",
        u=user_id,
        h=hevy_user_id,
    )
    (program_id,) = run(
        url,
        "INSERT INTO programs (user_id, name, goal, days_per_week, weeks, current_version)"
        " VALUES (:u, 'Upper/Lower', 'strength', 2, 8, 1) RETURNING id",
        u=user_id,
    )[0]
    days = [
        run(
            url,
            "INSERT INTO program_days (user_id, program_id, day_index, name)"
            " VALUES (:u, :p, :i, :n) RETURNING id",
            u=user_id,
            p=program_id,
            i=index,
            n=f"Day {index + 1}",
        )[0][0]
        for index in range(2)
    ]
    return user_id, days


def _exercise(url: str) -> int:
    exercise_id: int = run(url, "SELECT min(id) FROM exercises")[0][0]
    return exercise_id


def _routines(url: str) -> list[tuple[Any, ...]]:
    return run(
        url, "SELECT user_id, program_day_id, hevy_routine_id FROM hevy_routines ORDER BY 1, 2"
    )


def _columns(url: str) -> list[tuple[Any, ...]]:
    return run(
        url,
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'hevy_connections'"
        " AND column_name IN ('routines_created', 'routine_writes') ORDER BY 1",
    )


def _table(url: str) -> bool:
    found: bool = run(url, "SELECT to_regclass('hevy_routines') IS NOT NULL")[0][0]
    return found


def test_0027_adds_the_mapping_and_its_checks(pg_url: str) -> None:
    config = alembic_config(pg_url)
    try:
        command.downgrade(config, "0026")
        alice, (a1, a2) = _user(pg_url, "alice", "hevy-user-1")
        bob, (b1, _) = _user(pg_url, "bob", "hevy-user-2")
        exercise = _exercise(pg_url)
        pushed = {"user": alice, "template": "T-1", "exercise": exercise, "origin": "pushed"}
        # Without an exercise, so 0026's exercise check holds and only the origin check refuses.
        refused = pushed | {"exercise": None}
        assert attempt(pg_url, LINK, **refused) == "ck_hevy_exercise_links_origin"

        command.upgrade(config, "0027")
        assert run(
            pg_url,
            "SELECT user_id, routines_created, routine_writes FROM hevy_connections ORDER BY 1",
        ) == [(alice, 0, {}), (bob, 0, {})]
        # Each check refuses by name; every probe meets every other check.
        row = {"user": alice, "day": a1, "routine": "r-1", "version": 1, "hash": HASH}
        assert attempt(pg_url, ROUTINE, **row) == "accepted"
        assert (
            attempt(pg_url, ROUTINE, **(row | {"version": 0})) == "ck_hevy_routines_program_version"
        )
        assert (
            attempt(pg_url, ROUTINE, **(row | {"hash": bytes(31)}))
            == "ck_hevy_routines_payload_hash"
        )
        assert attempt(pg_url, ROUTINE, **(row | {"hash": None})) == "accepted"
        update = "UPDATE hevy_connections SET {} WHERE user_id = :user"
        writes = update.format("routine_writes = '[]'::jsonb")
        assert attempt(pg_url, writes, user=alice) == "ck_hevy_connections_routine_writes"
        made = update.format("routines_created = -1")
        assert attempt(pg_url, made, user=alice) == "ck_hevy_connections_routines_created"
        assert (
            attempt(pg_url, LINK, **(pushed | {"exercise": None}))
            == "ck_hevy_exercise_links_exercise"
        )
        assert attempt(pg_url, LINK, **pushed) == "accepted"

        run(pg_url, ROUTINE, **row)
        twice = row | {"day": a2}
        assert attempt(pg_url, ROUTINE, **twice) == "uq_hevy_routines_user_id"
        assert attempt(pg_url, ROUTINE, **(twice | {"routine": None})) == "accepted"
        bobs = {"user": bob, "day": b1, "routine": "r-1", "version": 1, "hash": None}
        assert attempt(pg_url, ROUTINE, **bobs) == "accepted"  # another user's same id

        # The cascades: a removed day, a deleted program, a removed connection; each its own.
        run(pg_url, ROUTINE, **(twice | {"routine": "r-2"}))
        run(pg_url, ROUTINE, **bobs)
        run(pg_url, "DELETE FROM program_days WHERE id = :d", d=a1)
        assert _routines(pg_url) == [(alice, a2, "r-2"), (bob, b1, "r-1")]
        run(pg_url, "DELETE FROM programs WHERE user_id = :u", u=alice)
        assert _routines(pg_url) == [(bob, b1, "r-1")]
        run(pg_url, "DELETE FROM hevy_connections WHERE user_id = :u", u=bob)
        assert _routines(pg_url) == []
    finally:
        command.upgrade(config, "head")


def test_0027_steps_down_with_pushed_links_as_manual(pg_url: str) -> None:
    config = alembic_config(pg_url)
    try:
        command.downgrade(config, "0026")
        alice, (a1, a2) = _user(pg_url, "alice", "hevy-user-1")
        bob, (b1, _) = _user(pg_url, "bob", "hevy-user-2")
        exercise = _exercise(pg_url)
        command.upgrade(config, "0027")
        run(pg_url, LINK, user=alice, template="T-P", exercise=exercise, origin="pushed")
        run(pg_url, LINK, user=alice, template="T-B", exercise=exercise, origin="builtin")
        run(pg_url, LINK, user=bob, template="T-U", exercise=None, origin="untracked")
        for user, day, routine in ((alice, a1, "r-a1"), (alice, a2, "r-a2"), (bob, b1, "r-b1")):
            run(pg_url, ROUTINE, user=user, day=day, routine=routine, version=1, hash=HASH)
        run(pg_url, "UPDATE hevy_connections SET routines_created = 3")
        links = (
            "SELECT user_id, hevy_template_id, exercise_id, origin FROM hevy_exercise_links"
            " ORDER BY 1, 2"
        )
        days = "SELECT id, user_id FROM program_days ORDER BY id"
        days_before = run(pg_url, days)

        command.downgrade(config, "0026")
        assert run(pg_url, links) == [
            (alice, "T-B", exercise, "builtin"),
            (alice, "T-P", exercise, "manual"),
            (bob, "T-U", None, "untracked"),
        ]
        assert not _table(pg_url)
        assert _columns(pg_url) == []
        assert run(pg_url, days) == days_before
        assert attempt(pg_url, LINK, user=bob, template="T-2", exercise=None, origin="pushed") == (
            "ck_hevy_exercise_links_origin"
        )

        command.upgrade(config, "0027")
        assert _routines(pg_url) == []
        assert _columns(pg_url) == [("routine_writes",), ("routines_created",)]
        assert run(
            pg_url, "SELECT DISTINCT routines_created, routine_writes FROM hevy_connections"
        ) == [(0, {})]
        assert ("T-P", "manual") in [(t, o) for _, t, _, o in run(pg_url, links)]
    finally:
        command.upgrade(config, "head")
