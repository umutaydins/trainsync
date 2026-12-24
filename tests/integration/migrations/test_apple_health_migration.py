"""Migration 0031 (P9.2, ADR 0049): `health_ingest_tokens` and `daily_totals` with their keys and
checks, as the models have them; the downgrade drops both and keeps the samples.

Invented users and values; a token's hash is 32 bytes of one kind.
"""

import asyncio
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateTable

from tests.support.containers import alembic_config
from trainsync.modules.models import Base

USER = (
    "INSERT INTO users (email, password_hash, display_name, role, timezone)"
    " VALUES (:email, '!', 'x', 'user', 'UTC') RETURNING id"
)
TOKEN = "INSERT INTO health_ingest_tokens (user_id, token_hash) VALUES (:user, :hash)"
TOTAL = (
    "INSERT INTO daily_totals (user_id, kind, date, source, value)"
    " VALUES (:user, :kind, :day, :source, :value)"
)
SAMPLE = (
    "INSERT INTO body_measurements (user_id, measured_at, kind, value, unit, source, dedup_key)"
    " VALUES (:user, :at, 'weight', 78.4, 'kg', 'apple_health', 'k')"
)
TABLES = ("health_ingest_tokens", "daily_totals")
NO_USER = 999_999


def total(user: int, kind: str, value: str, **other: object) -> dict[str, object]:
    row = {"day": date(2026, 10, 18), "source": "apple_health"}
    return {"user": user, "kind": kind, "value": Decimal(value), **row, **other}


async def _run(url: str, sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: object) -> list[tuple[Any, ...]]:
    return asyncio.run(_run(url, sql, params))


async def _attempt(conn: AsyncConnection, sql: str, params: dict[str, object]) -> str:
    """The name of the constraint that refused the row, "accepted" (the row stays), or the words
    of another error."""
    nested = await conn.begin_nested()
    try:
        await conn.execute(text(sql), params)
    except IntegrityError as exc:
        await nested.rollback()
        match = re.search(r'constraint "(\w+)"', str(exc.orig))
        return match.group(1) if match else str(exc.orig)
    except DBAPIError as exc:
        await nested.rollback()
        return str(exc.orig).rsplit(": ", 1)[-1].splitlines()[0]
    await nested.commit()
    return "accepted"


def _two_users_with_rows(url: str) -> tuple[int, int]:
    """Each with a token, a total of each kind and a sample."""
    ids = []
    for number, email in enumerate(("alice@example.com", "bob@example.com"), start=1):
        ((user,),) = run(url, USER, email=email)
        run(url, TOKEN, user=user, hash=bytes([number]) * 32)
        run(url, TOTAL, **total(user, "steps", f"{8000 + number}"))
        run(url, TOTAL, **total(user, "active_kcal", f"{400 + number}"))
        run(url, SAMPLE, user=user, at=datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC))
        ids.append(user)
    return ids[0], ids[1]


def _owners(url: str, table: str) -> list[int]:
    return [user for (user,) in run(url, f"SELECT user_id FROM {table} ORDER BY user_id")]  # noqa: S608


def _existing(url: str) -> list[str]:
    return [t for t in TABLES if run(url, "SELECT to_regclass(:t) IS NOT NULL", t=t) == [(True,)]]


def test_0031_down_and_up_with_rows_of_two_users(pg_url: str) -> None:
    config = alembic_config(pg_url)
    alice, bob = _two_users_with_rows(pg_url)
    assert _owners(pg_url, "health_ingest_tokens") == [alice, bob]
    assert _owners(pg_url, "daily_totals") == [alice, alice, bob, bob]
    try:
        command.downgrade(config, "0030")
        assert _existing(pg_url) == []
        assert _owners(pg_url, "body_measurements") == [alice, bob]
        command.upgrade(config, "0031")
        assert _existing(pg_url) == list(TABLES)
        # Empty, and they take a row of each again.
        assert [_owners(pg_url, table) for table in TABLES] == [[], []]
        run(pg_url, TOKEN, user=alice, hash=bytes(32))
        run(pg_url, TOTAL, **total(bob, "steps", "1"))
        assert [_owners(pg_url, table) for table in TABLES] == [[alice], [bob]]
        assert _owners(pg_url, "body_measurements") == [alice, bob]
    finally:
        command.upgrade(config, "head")


def test_a_user_s_rows_go_with_the_user_in_one_statement(pg_url: str) -> None:
    alice, bob = _two_users_with_rows(pg_url)
    run(pg_url, "DELETE FROM users WHERE id = :user", user=alice)
    assert _owners(pg_url, "health_ingest_tokens") == [bob]
    assert _owners(pg_url, "daily_totals") == [bob, bob]


async def test_each_key_and_check_refuses_its_own_fault(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        outer = await conn.begin()
        a, b, c = [
            (await conn.execute(text(USER), {"email": f"{name}@example.com"})).scalar_one()
            for name in "abc"
        ]
        hash_a = bytes([1]) * 32
        check, pk = "ck_daily_totals", "pk_daily_totals"
        steps = total(a, "steps", "8214")
        cases: list[tuple[str, str, dict[str, object], str]] = [
            ("a's token", TOKEN, {"user": a, "hash": hash_a}, "accepted"),
            (
                "a second token of a",
                TOKEN,
                {"user": a, "hash": bytes([2]) * 32},
                "pk_health_ingest_tokens",
            ),
            (
                "a's hash for b",
                TOKEN,
                {"user": b, "hash": hash_a},
                "uq_health_ingest_tokens_token_hash",
            ),
            *(
                (
                    f"a hash of {size} bytes",
                    TOKEN,
                    {"user": b, "hash": b"x" * size},
                    "ck_health_ingest_tokens_token_hash",
                )
                for size in (31, 33, 43)  # 43: the token itself
            ),
            (
                "a token of nobody",
                TOKEN,
                {"user": NO_USER, "hash": bytes([3]) * 32},
                "fk_health_ingest_tokens_user_id_users",
            ),
            ("a's steps", TOTAL, steps, "accepted"),
            ("a's steps of the day again", TOTAL, steps | {"value": Decimal(1)}, pk),
            ("from the export", TOTAL, steps | {"source": "apple_health_export"}, "accepted"),
            ("of the next day", TOTAL, steps | {"day": date(2026, 10, 19)}, "accepted"),
            ("b's of that day", TOTAL, steps | {"user": b}, "accepted"),
            ("a's energy of that day", TOTAL, steps | {"kind": "active_kcal"}, "accepted"),
            ("of nobody", TOTAL, steps | {"user": NO_USER}, "fk_daily_totals_user_id_users"),
            ("a kind with samples", TOTAL, total(c, "resting_hr", "52"), f"{check}_kind"),
            ("a typed total", TOTAL, total(c, "steps", "9", source="manual"), f"{check}_source"),
            ("0 steps", TOTAL, total(c, "steps", "0"), f"{check}_value"),
            ("0 kcal", TOTAL, total(c, "active_kcal", "0"), f"{check}_value"),
            ("20,000 kcal", TOTAL, total(c, "active_kcal", "20000"), f"{check}_value"),
            # numeric(8,2) ends where the check's bound for steps is, so the type refuses first.
            ("1,000,000 steps", TOTAL, total(c, "steps", "1000000"), "numeric field overflow"),
            ("just below, kcal", TOTAL, total(c, "active_kcal", "19999.99"), "accepted"),
            ("just below, steps", TOTAL, total(c, "steps", "999999.99"), "accepted"),
        ]
        found = {label: await _attempt(conn, sql, row) for label, sql, row, _ in cases}
        await outer.rollback()
    assert found == {label: expected for label, _, _, expected in cases}


async def test_a_new_row_has_its_times(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        outer = await conn.begin()
        user = (await conn.execute(text(USER), {"email": "a@example.com"})).scalar_one()
        await conn.execute(text(TOKEN), {"user": user, "hash": bytes(32)})
        await conn.execute(text(TOTAL), total(user, "steps", "8214"))
        token = await conn.execute(
            text(
                "SELECT created_at = now(), last_request_at, last_data_at FROM health_ingest_tokens"
            )
        )
        day = await conn.execute(text("SELECT updated_at = now() FROM daily_totals"))
        assert (tuple(token.one()), tuple(day.one())) == ((True, None, None), (True,))
        await outer.rollback()


CONSTRAINTS = text(
    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
    " WHERE conrelid = CAST(:table AS regclass) ORDER BY conname"
)
COLUMNS = text(
    "SELECT attname, format_type(atttypid, atttypmod), attnotnull, pg_get_expr(adbin, adrelid)"
    " FROM pg_attribute LEFT JOIN pg_attrdef ON adrelid = attrelid AND adnum = attnum"
    " WHERE attrelid = CAST(:table AS regclass) AND attnum > 0 ORDER BY attnum"
)
INDEXES = text(
    "SELECT relname FROM pg_index JOIN pg_class ON oid = indexrelid"
    " WHERE indrelid = CAST(:table AS regclass) ORDER BY relname"
)


async def test_the_models_make_the_tables_of_the_migration(engine: AsyncEngine) -> None:
    """The checks and the defaults too, which `test_models_match_migrations` does not compare: the
    models' tables, made in a schema of their own, read like the migration's."""
    async with engine.connect() as conn:
        outer = await conn.begin()
        await conn.execute(text("CREATE SCHEMA as_the_models"))
        await conn.execute(text("SET LOCAL search_path TO as_the_models, public"))
        for table in TABLES:
            await conn.execute(CreateTable(Base.metadata.tables[table]))
            for query in (COLUMNS, CONSTRAINTS, INDEXES):
                model, migration = [
                    [tuple(r) for r in await conn.execute(query, {"table": f"{schema}.{table}"})]
                    for schema in ("as_the_models", "public")
                ]
                assert model == migration
                assert model
        await outer.rollback()
