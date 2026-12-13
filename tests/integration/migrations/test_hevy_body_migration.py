"""Migration 0025 (P9.16, ADR 0040): `body_measurements.source` accepts `hevy`,
`hevy_connections.body_synced_at` comes in null, and the downgrade with Hevy rows of two users in
place deletes those rows and nothing else.

Invented users, keys and values only.
"""

import asyncio
import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config

USERS = {"alice": "Europe/Istanbul", "bob": "America/Los_Angeles"}
INSERT = (
    "INSERT INTO body_measurements (user_id, measured_at, kind, value, unit, source, source_name,"
    " dedup_key) SELECT id, :at, :kind, :value, :unit, :source, :source_name, :key FROM users"
    " WHERE display_name = :user"
)
# (user, local noon, kind, value, unit, source, source name, key). Alice and Bob share a Hevy key:
# the key is unique per user only.
OTHER_ROWS = [
    ("alice", "2026-12-01 12:00+03", "weight", "80.10", "kg", "manual", None, "day-a1"),
    ("alice", "2026-12-02 07:30+03", "weight", "80.20", "kg", "checkin", None, "day-a2"),
    ("bob", "2026-12-01 12:00-08", "weight", "90.10", "kg", "manual", None, "day-b1"),
    ("bob", "2026-12-02 06:45-08", "weight", "90.20", "kg", "checkin", None, "day-b2"),
]
HEVY_ROWS = [
    ("alice", "2026-12-01 12:00+03", "weight", "80.50", "kg", "hevy", "Hevy", "hevy-1"),
    ("alice", "2026-12-01 12:00+03", "body_fat_pct", "21.00", "%", "hevy", "Hevy", "hevy-2"),
    ("alice", "2026-12-03 12:00+03", "weight", "80.40", "kg", "hevy", "Hevy", "hevy-3"),
    ("bob", "2026-12-01 12:00-08", "weight", "90.50", "kg", "hevy", "Hevy", "hevy-1"),
]
PROBE = ("alice", "2026-12-04 12:00+03", "weight", "80.30", "kg", "hevy", "Hevy", "probe")


def _params(row: tuple[str, ...]) -> dict[str, Any]:
    user, at, kind, value, unit, source, source_name, key = row
    return {
        "user": user,
        "at": datetime.fromisoformat(at),
        "kind": kind,
        "value": Decimal(value),
        "unit": unit,
        "source": source,
        "source_name": source_name,
        "key": key,
    }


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


def _probe(url: str) -> str:
    """Whether a Hevy row is accepted now, without keeping it."""
    return asyncio.run(_attempt(url, INSERT, _params(PROBE)))


def _rows(url: str) -> list[tuple[Any, ...]]:
    return run(
        url,
        "SELECT m.id, u.display_name, m.measured_at, m.kind, m.value, m.unit, m.source,"
        " m.source_name, m.dedup_key, m.created_at FROM body_measurements m"
        " JOIN users u ON u.id = m.user_id ORDER BY m.id",
    )


def _body_synced_at(url: str) -> dict[str, datetime | None] | None:
    """Each user's `body_synced_at`; None while the column does not exist."""
    exists = run(
        url,
        "SELECT count(*) FROM information_schema.columns"
        " WHERE table_name = 'hevy_connections' AND column_name = 'body_synced_at'",
    )[0][0]
    if not exists:
        return None
    rows = run(
        url,
        "SELECT u.display_name, c.body_synced_at FROM hevy_connections c"
        " JOIN users u ON u.id = c.user_id",
    )
    return dict(rows)


def test_0025_accepts_hevy_and_its_rollback_deletes_only_hevy_rows(pg_url: str) -> None:
    config = alembic_config(pg_url)
    try:
        command.downgrade(config, "0024")
        for number, (name, zone) in enumerate(USERS.items(), start=1):
            run(
                pg_url,
                "INSERT INTO users (email, password_hash, display_name, role, timezone)"
                " VALUES (:e, '!', :n, 'user', :z)",
                e=f"{name}@example.com",
                n=name,
                z=zone,
            )
            run(
                pg_url,
                "INSERT INTO hevy_connections (user_id, hevy_user_id)"
                " SELECT id, :h FROM users WHERE display_name = :n",
                h=f"hevy-user-{number}",
                n=name,
            )
        for row in OTHER_ROWS:
            run(pg_url, INSERT, **_params(row))
        others = _rows(pg_url)
        assert _probe(pg_url) == "ck_body_measurements_source"
        assert _body_synced_at(pg_url) is None

        command.upgrade(config, "0025")
        assert _probe(pg_url) == "accepted"
        assert _body_synced_at(pg_url) == {"alice": None, "bob": None}
        assert _rows(pg_url) == others
        for row in HEVY_ROWS:
            run(pg_url, INSERT, **_params(row))
        run(
            pg_url,
            "UPDATE hevy_connections SET body_synced_at = now()"
            " WHERE user_id = (SELECT id FROM users WHERE display_name = 'alice')",
        )
        assert len(_rows(pg_url)) == len(OTHER_ROWS) + len(HEVY_ROWS)

        command.downgrade(config, "0024")
        # Both users' Hevy rows are gone; every other row is as it was, by id and column.
        assert _rows(pg_url) == others
        assert _body_synced_at(pg_url) is None
        assert _probe(pg_url) == "ck_body_measurements_source"

        command.upgrade(config, "0025")
        # The column comes back null for both, so the next body read takes every page.
        assert _body_synced_at(pg_url) == {"alice": None, "bob": None}
        assert _probe(pg_url) == "accepted"
        assert _rows(pg_url) == others
    finally:
        command.upgrade(config, "head")
