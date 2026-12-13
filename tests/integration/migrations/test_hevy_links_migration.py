"""Migration 0021 (P9.13, ADR 0040): `hevy_exercise_links`, its checks, its key and what deleting
a connection, an exercise or a user does to it."""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config

OWNER_ID = 1  # inserted by `clean_state`


async def _has_table(url: str) -> bool:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            found = await conn.scalar(text("SELECT to_regclass('public.hevy_exercise_links')"))
            return found is not None
    finally:
        await engine.dispose()


def test_0021_drops_and_recreates_the_links_table(pg_url: str) -> None:
    config = alembic_config(pg_url)
    try:
        command.downgrade(config, "0020")
        assert asyncio.run(_has_table(pg_url)) is False
        command.upgrade(config, "0021")
        assert asyncio.run(_has_table(pg_url)) is True
    finally:
        command.upgrade(config, "head")


async def _user(conn: AsyncConnection, email: str) -> int:
    user_id: int = (
        await conn.execute(
            text(
                "INSERT INTO users (email, password_hash, display_name, role, timezone)"
                " VALUES (:email, 'x', 'Someone', 'user', 'UTC') RETURNING id"
            ),
            {"email": email},
        )
    ).scalar_one()
    await conn.execute(
        text("INSERT INTO hevy_connections (user_id, hevy_user_id) VALUES (:u, :h)"),
        {"u": user_id, "h": f"hevy-{user_id}"},
    )
    return user_id


async def _exercise(conn: AsyncConnection, user_id: int, slug: str) -> int:
    exercise_id: int = (
        await conn.execute(
            text(
                "INSERT INTO exercises (user_id, slug, name, primary_muscle, equipment, is_custom)"
                " VALUES (:u, :slug, 'Made by the sync', 'chest', 'machine', true) RETURNING id"
            ),
            {"u": user_id, "slug": slug},
        )
    ).scalar_one()
    return exercise_id


def _link(
    user_id: int, template_id: str, origin: str, exercise_id: int | None
) -> Callable[[AsyncConnection], Awaitable[object]]:
    async def insert(conn: AsyncConnection) -> object:
        return await conn.execute(
            text(
                "INSERT INTO hevy_exercise_links"
                " (user_id, hevy_template_id, exercise_id, hevy_title, hevy_type, origin)"
                " VALUES (:u, :t, :e, 'A template', 'weight_reps', :o)"
            ),
            {"u": user_id, "t": template_id, "e": exercise_id, "o": origin},
        )

    return insert


async def _refuses(
    engine: AsyncEngine, insert: Callable[[AsyncConnection], Awaitable[object]]
) -> bool:
    try:
        async with engine.begin() as conn:
            await insert(conn)
    except IntegrityError:
        return True
    return False


async def _count(conn: AsyncConnection, sql: str, **params: object) -> int:
    count: int = (await conn.execute(text(sql), params)).scalar_one()
    return count


async def test_the_links_table_enforces_its_rules(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        user = await _user(conn, "linked@example.com")
        own = await _exercise(conn, user, "hevy-0000aaaa")
        defaults = (
            await conn.execute(
                text(
                    "INSERT INTO hevy_exercise_links"
                    " (user_id, hevy_template_id, hevy_title, hevy_type, origin)"
                    " VALUES (:u, 'T-pending', 'A template', 'weight_reps', 'pending')"
                    " RETURNING hevy_secondary_muscles, updated_at IS NOT NULL"
                ),
                {"u": user},
            )
        ).one()
        assert tuple(defaults) == ([], True)

    refused = {
        "origin not one of the five": _link(user, "T-1", "other", None),
        "builtin without an exercise": _link(user, "T-2", "builtin", None),
        "created without an exercise": _link(user, "T-3", "created", None),
        "pending with an exercise": _link(user, "T-4", "pending", own),
        "untracked with an exercise": _link(user, "T-5", "untracked", own),
        "a second row for one user and template": _link(user, "T-pending", "untracked", None),
        "no connection to hang it on": _link(OWNER_ID, "T-6", "untracked", None),
    }
    assert [rule for rule, insert in refused.items() if not await _refuses(engine, insert)] == []

    async with engine.begin() as conn:
        for template_id, exercise_id in (("T-manual", own), ("T-not-tracked", None)):
            await _link(user, template_id, "manual", exercise_id)(conn)
        await _link(user, "T-created", "created", own)(conn)

    # A linked exercise cannot be deleted on its own. The key is checked at commit (A28): the
    # statement passes, the commit is refused, and the exercise is still there.
    exercises = "SELECT count(*) FROM exercises WHERE user_id = :u"
    async with engine.connect() as conn:
        transaction = await conn.begin()
        deleted = await conn.execute(text("DELETE FROM exercises WHERE id = :e"), {"e": own})
        assert deleted.rowcount == 1
        with pytest.raises(IntegrityError, match="fk_hevy_exercise_links_exercise_id_exercises"):
            await transaction.commit()
    async with engine.connect() as conn:
        assert await _count(conn, exercises, u=user) == 1

    links = "SELECT count(*) FROM hevy_exercise_links WHERE user_id = :u"
    async with engine.begin() as conn:
        other = await _user(conn, "other@example.com")
        await _link(other, "T-pending", "pending", None)(conn)
        await conn.execute(text("DELETE FROM hevy_connections WHERE user_id = :u"), {"u": other})
        assert await _count(conn, links, u=other) == 0  # the links go with the connection
        assert await _count(conn, links, u=user) == 4

    # Deleting the user is one statement, as the purge's, and it commits, although a `created`
    # and a `manual` link point at the user's own exercise: the user's exercises go at the first
    # cascade level, the links at the second (through `hevy_connections`), and the key to
    # exercises is checked only at commit.
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": user})
    async with engine.connect() as conn:
        assert await _count(conn, links, u=user) == 0
        assert await _count(conn, exercises, u=user) == 0
