"""Migration 0020 (P9.12, ADR 0040): the Hevy tables, their checks and their cascades."""

import asyncio

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config

HEVY_TABLES = {"hevy_connections", "hevy_api_keys"}
OWNER_ID = 1  # inserted by `clean_state`


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            return {row[0] for row in rows} & HEVY_TABLES
    finally:
        await engine.dispose()


def test_0020_drops_and_recreates_the_hevy_tables(pg_url: str) -> None:
    config = alembic_config(pg_url)
    try:
        command.downgrade(config, "0019")
        assert asyncio.run(_tables(pg_url)) == set()
        command.upgrade(config, "0020")
        assert asyncio.run(_tables(pg_url)) == HEVY_TABLES
    finally:
        command.upgrade(config, "head")


async def _second_user(conn: AsyncConnection) -> int:
    user_id: int = (
        await conn.execute(
            text(
                "INSERT INTO users (email, password_hash, display_name, role, timezone)"
                " VALUES ('second@example.com', 'x', 'Second', 'user', 'UTC') RETURNING id"
            )
        )
    ).scalar_one()
    return user_id


async def _connect(conn: AsyncConnection, user_id: int, hevy_user_id: str, status: str) -> None:
    await conn.execute(
        text(
            "INSERT INTO hevy_connections (user_id, hevy_user_id, status)"
            " VALUES (:user_id, :hevy_user_id, :status)"
        ),
        {"user_id": user_id, "hevy_user_id": hevy_user_id, "status": status},
    )


async def _key(conn: AsyncConnection, user_id: int, secret_hash: bytes | None = None) -> None:
    await conn.execute(
        text(
            "INSERT INTO hevy_api_keys (user_id, api_key_enc, webhook_secret_hash)"
            " VALUES (:user_id, :key, :hash)"
        ),
        {"user_id": user_id, "key": b"ciphertext", "hash": secret_hash},
    )


async def _count(conn: AsyncConnection, table: str, user_id: int) -> int:
    count: int = (
        await conn.execute(
            text(f"SELECT count(*) FROM {table} WHERE user_id = :user_id"),  # noqa: S608
            {"user_id": user_id},
        )
    ).scalar_one()
    return count


async def test_the_hevy_tables_enforce_status_uniqueness_and_cascades(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        second = await _second_user(conn)
        defaults = (
            await conn.execute(
                text(
                    "INSERT INTO hevy_connections (user_id, hevy_user_id) VALUES (:u, 'h-1')"
                    " RETURNING status, push_routines, connected_at IS NOT NULL"
                ),
                {"u": OWNER_ID},
            )
        ).one()
        assert tuple(defaults) == ("active", False, True)
        await _key(conn, OWNER_ID, b"\x01" * 32)

    refused = [
        lambda conn: _connect(conn, second, "h-2", "paused"),  # not a status
        lambda conn: _connect(conn, second, "h-1", "active"),  # the owner's Hevy account
        lambda conn: _key(conn, second),  # no connection to hang the key on
    ]
    for insert in refused:
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await insert(conn)
    async with engine.begin() as conn:
        await _connect(conn, second, "h-2", "invalid")
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await _key(conn, second, b"\x01" * 32)  # the owner's webhook secret

    async with engine.begin() as conn:
        await _key(conn, second)
        await conn.execute(text("DELETE FROM hevy_connections WHERE user_id = :u"), {"u": second})
        assert await _count(conn, "hevy_api_keys", second) == 0  # the key goes with it
        await conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": OWNER_ID})
        assert await _count(conn, "hevy_connections", OWNER_ID) == 0
        assert await _count(conn, "hevy_api_keys", OWNER_ID) == 0
