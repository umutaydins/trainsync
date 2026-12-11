"""Migration 0023 (P9.15, ADR 0040): `webhook_events.source` with its default and its check, the
claim kind `hevy_workout`, and the downgrade with Hevy events and Hevy claims in place."""

import asyncio
import re
from collections.abc import Awaitable, Callable

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config
from trainsync.modules.notifications.models import NotificationKind

OWNER_ID = 1  # inserted by `clean_state`

Insert = Callable[[AsyncConnection], Awaitable[object]]


def _event(dedup_key: str, source: str | None) -> Insert:
    """A webhook event; `source` None leaves the column to its default."""

    async def insert(conn: AsyncConnection) -> object:
        if source is None:
            sql = (
                "INSERT INTO webhook_events (dedup_key, payload)"
                ' VALUES (:k, CAST(\'{"object_type": "activity"}\' AS jsonb)) RETURNING id'
            )
        else:
            sql = (
                "INSERT INTO webhook_events (dedup_key, payload, source)"
                ' VALUES (:k, CAST(\'{"user_id": 1, "workout_id": "w"}\' AS jsonb), :s)'
                " RETURNING id"
            )
        return (await conn.execute(text(sql), {"k": dedup_key, "s": source})).scalar_one()

    return insert


def _claim(kind: str, object_id: int) -> Insert:
    async def insert(conn: AsyncConnection) -> object:
        return await conn.execute(
            text("INSERT INTO notifications (user_id, kind, object_id) VALUES (:u, :k, :o)"),
            {"u": OWNER_ID, "k": kind, "o": object_id},
        )

    return insert


async def _refused_by(engine: AsyncEngine, insert: Insert) -> str | None:
    """The name of the constraint that refused the insert; None when it passed."""
    try:
        async with engine.begin() as conn:
            await insert(conn)
    except IntegrityError as exc:
        found = re.search(r'constraint "(\w+)"', str(exc.orig))
        return found.group(1) if found else str(exc.orig)
    return None


async def test_the_source_has_a_default_and_both_checks_hold(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        strava = await _event("strava-1", None)(conn)
        hevy = await _event("hevy-1", "hevy")(conn)
        sources = dict(
            (await conn.execute(text("SELECT id, source FROM webhook_events"))).tuples().all()
        )
        # Every kind of the model, the Hevy summary's among them, is one the check takes.
        for object_id, kind in enumerate(NotificationKind, start=1):
            await _claim(kind.value, object_id)(conn)
    assert sources == {strava: "strava", hevy: "hevy"}
    assert "hevy_workout" in {kind.value for kind in NotificationKind}

    refused = {
        "a source other than strava and hevy": (_event("x-1", "x"), "ck_webhook_events_source"),
        "a kind outside the list": (_claim("x", 1), "ck_notifications_kind"),
    }
    found = {rule: await _refused_by(engine, insert) for rule, (insert, _) in refused.items()}
    assert found == {rule: name for rule, (_, name) in refused.items()}


async def _seed(url: str) -> None:
    """Two Strava events (one by the column's default, one named), a Hevy event, a new-activity
    claim and a Hevy summary claim."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await _event("strava-default", None)(conn)
            await _event("strava-named", "strava")(conn)
            await _event("hevy-1", "hevy")(conn)
            await _claim("new_activity", 11)(conn)
            await _claim("hevy_workout", 12)(conn)
    finally:
        await engine.dispose()


async def _state(url: str) -> dict[str, object]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            column = await conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns"
                    " WHERE table_name = 'webhook_events' AND column_name = 'source'"
                )
            )
            checks = (
                await conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint"
                        " WHERE conname IN ('ck_webhook_events_source', 'ck_notifications_kind')"
                        " ORDER BY conname"
                    )
                )
            ).scalars()
            events = (
                await conn.execute(text("SELECT dedup_key FROM webhook_events ORDER BY id"))
            ).scalars()
            claims = (
                await conn.execute(text("SELECT kind, object_id FROM notifications ORDER BY id"))
            ).tuples()
            return {
                "source column": column == 1,
                "checks": list(checks),
                "events": list(events),
                "claims": list(claims),
            }
    finally:
        await engine.dispose()


async def _sources(url: str) -> list[str]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(text("SELECT source FROM webhook_events ORDER BY id"))
            return list(rows.scalars())
    finally:
        await engine.dispose()


async def _hevy_claim_refused_by(url: str) -> str | None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        return await _refused_by(engine, _claim("hevy_workout", 99))
    finally:
        await engine.dispose()


def test_0023_down_and_up_with_hevy_rows_in_place(pg_url: str) -> None:
    config = alembic_config(pg_url)
    asyncio.run(_seed(pg_url))
    before = asyncio.run(_state(pg_url))
    assert before == {
        "source column": True,
        "checks": ["ck_notifications_kind", "ck_webhook_events_source"],
        "events": ["strava-default", "strava-named", "hevy-1"],
        "claims": [("new_activity", 11), ("hevy_workout", 12)],
    }
    try:
        command.downgrade(config, "0022")
        down = asyncio.run(_state(pg_url))
        # The Hevy event and the Hevy claim are gone; every Strava event and other claim stays.
        assert down == {
            "source column": False,
            "checks": ["ck_notifications_kind"],
            "events": ["strava-default", "strava-named"],
            "claims": [("new_activity", 11)],
        }
        assert asyncio.run(_hevy_claim_refused_by(pg_url)) == "ck_notifications_kind"
        command.upgrade(config, "0023")
        up = asyncio.run(_state(pg_url))
        assert up == {**down, "source column": True, "checks": before["checks"]}
        assert asyncio.run(_sources(pg_url)) == ["strava", "strava"]
        assert asyncio.run(_hevy_claim_refused_by(pg_url)) is None
    finally:
        command.upgrade(config, "head")
