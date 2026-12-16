"""Migration 0030 (P9.9, ADR 0048): the claim kind `proposal`, and the downgrade with claims of
every kind of two users in place."""

import asyncio
import re

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.accounts import OWNER_ID
from tests.support.containers import alembic_config
from trainsync.modules.notifications.models import NotificationKind

KINDS = [kind.value for kind in NotificationKind]


async def _claim(conn: AsyncConnection, user_id: int, kind: str, object_id: int) -> None:
    await conn.execute(
        text("INSERT INTO notifications (user_id, kind, object_id) VALUES (:u, :k, :o)"),
        {"u": user_id, "k": kind, "o": object_id},
    )


async def _seed(url: str) -> int:
    """One claim of every kind for the owner and for a second user, whose id it returns."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            other: int = (
                await conn.execute(
                    text(
                        "INSERT INTO users (email, password_hash, display_name, role, timezone)"
                        " VALUES ('other@example.com', 'x', 'Other', 'user', 'UTC') RETURNING id"
                    )
                )
            ).scalar_one()
            for object_id, kind in enumerate(KINDS, start=1):
                await _claim(conn, OWNER_ID, kind, object_id)
                await _claim(conn, other, kind, 100 + object_id)
            return other
    finally:
        await engine.dispose()


async def _kinds_of_the_check(url: str) -> list[str]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            definition = await conn.scalar(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                    " WHERE conname = 'ck_notifications_kind'"
                )
            )
    finally:
        await engine.dispose()
    return re.findall(r"'(\w+)'", str(definition))


async def _claims(url: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text("SELECT id, user_id, kind, object_id, sent_at FROM notifications ORDER BY id")
            )
            return [tuple(row) for row in rows]
    finally:
        await engine.dispose()


async def _refused_by(url: str, kind: str) -> str | None:
    """The name of the constraint that refused a claim of the kind; None when it passed."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await _claim(conn, OWNER_ID, kind, 999)
    except IntegrityError as exc:
        found = re.search(r'constraint "(\w+)"', str(exc.orig))
        return found.group(1) if found else str(exc.orig)
    finally:
        await engine.dispose()
    return None


def test_the_check_takes_the_kinds_of_the_model_and_no_other(pg_url: str) -> None:
    assert asyncio.run(_kinds_of_the_check(pg_url)) == KINDS
    assert asyncio.run(_refused_by(pg_url, "x")) == "ck_notifications_kind"
    assert asyncio.run(_refused_by(pg_url, "proposal")) is None


def test_0030_down_and_up_with_claims_of_every_kind(pg_url: str) -> None:
    config = alembic_config(pg_url)
    other = asyncio.run(_seed(pg_url))
    before = asyncio.run(_claims(pg_url))
    assert [row[1:4] for row in before if row[2] == "proposal"] == [
        (OWNER_ID, "proposal", KINDS.index("proposal") + 1),
        (other, "proposal", KINDS.index("proposal") + 101),
    ]
    kept = [row for row in before if row[2] != "proposal"]
    assert len(kept) == 2 * (len(KINDS) - 1)
    try:
        command.downgrade(config, "0029")
        # The claims of the new kind are gone, of both users; every other row stays as it was.
        assert asyncio.run(_claims(pg_url)) == kept
        old_kinds = [kind for kind in KINDS if kind != "proposal"]
        assert asyncio.run(_kinds_of_the_check(pg_url)) == old_kinds
        assert asyncio.run(_refused_by(pg_url, "proposal")) == "ck_notifications_kind"
        command.upgrade(config, "0030")
        assert asyncio.run(_claims(pg_url)) == kept
        assert asyncio.run(_refused_by(pg_url, "proposal")) is None
    finally:
        command.upgrade(config, "head")
