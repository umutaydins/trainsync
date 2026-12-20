"""Migration 0032 (P9.3, ADR 0050): `health_imports` with its keys, checks and indexes, as the model
has them; the downgrade drops it and keeps every other row; the rows go with their account.

Invented users and values; a token's hash is 32 bytes of one kind.
"""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateIndex, CreateTable

from tests.support.containers import alembic_config
from trainsync.modules.models import Base

USER = (
    "INSERT INTO users (email, password_hash, display_name, role, timezone)"
    " VALUES (:email, '!', 'x', 'user', 'UTC') RETURNING id"
)
COLUMNS_OF_A_ROW = (
    "user_id, state, token_hash, size_bytes, received_bytes, read_bytes, attempts, counts, error,"
    " expires_at, finished_at"
)
VALUES_OF_A_ROW = (
    ":user, :state, :hash, :size, :received, :read, :attempts, CAST(:counts AS jsonb), :error,"
    " :expires, :finished"
)
IMPORT = f"INSERT INTO health_imports ({COLUMNS_OF_A_ROW}) VALUES ({VALUES_OF_A_ROW})"  # noqa: S608
IMPORT_WITH_ID = (
    f"INSERT INTO health_imports (id, {COLUMNS_OF_A_ROW}) VALUES (:id, {VALUES_OF_A_ROW})"  # noqa: S608
)
OPENED = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
SIZE = 10
NO_USER = 999_999
OPEN = ("uploading", "queued", "reading")
ENDED = ("done", "failed", "cancelled", "expired")
STATES = OPEN + ENDED


def row(user: int, state: str, number: int = 1, **other: object) -> dict[str, object]:
    """A row of `state` that every key and check takes; `other` changes it."""
    whole = state in ("queued", "reading", "done")
    values: dict[str, object] = {
        "user": user,
        "state": state,
        "hash": bytes([number]) * 32 if state in OPEN else None,
        "size": SIZE,
        "received": SIZE if whole else 0,
        "read": SIZE if state == "done" else 0,
        "attempts": 1 if state in ("reading", *ENDED) else 0,
        "counts": "{}",
        "error": "damaged" if state == "failed" else None,
        "expires": OPENED + timedelta(hours=24),
        "finished": OPENED + timedelta(minutes=5) if state in ENDED else None,
    }
    return values | other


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


def new_user(url: str, email: str) -> int:
    ((user,),) = run(url, USER, email=email)
    return int(user)


def owners(url: str) -> list[tuple[int, str]]:
    return [
        (int(user), str(state))
        for user, state in run(url, "SELECT user_id, state FROM health_imports ORDER BY id")
    ]


def exists(url: str) -> bool:
    return run(url, "SELECT to_regclass('health_imports') IS NOT NULL") == [(True,)]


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


# Each case breaks one key or check and keeps every other one, so that the name PostgreSQL gives
# is the one of the case (it names the first refusing check in the order of the names). Users:
# a holds an upload and one import of each way to end, e and f hold the other two open states,
# b, c and d only try.
def cases(a: int, b: int, c: int, d: int, e: int, f: int) -> list[tuple[str, str, dict[str, Any]]]:
    ck = "ck_health_imports"
    return [
        ("a's upload", "accepted", row(a, "uploading", 1)),
        ("e's whole file, queued", "accepted", row(e, "queued", 2)),
        ("f's file in reading", "accepted", row(f, "reading", 3)),
        *((f"a's import, {s}", "accepted", row(a, s)) for s in ENDED),
        ("a second open import of a", "uq_health_imports_open_user", row(a, "queued", 4)),
        ("a's token for b", "uq_health_imports_token_hash", row(b, "uploading", 1)),
        ("of nobody", "fk_health_imports_user_id_users", row(NO_USER, "uploading", 5)),
        ("an id", "accepted", row(d, "done") | {"id": 1_000_000}),
        ("that id again", "pk_health_imports", row(d, "done") | {"id": 1_000_000}),
        ("a state that is none", f"{ck}_state", row(c, "paused") | {"hash": None}),
        *(
            (f"a hash of {size} bytes", f"{ck}_token_hash", row(c, "uploading", hash=b"x" * size))
            for size in (31, 33, 43)  # 43: the token itself
        ),
        ("a file of 0 bytes", f"{ck}_size_bytes", row(c, "uploading", 6, size=0)),
        ("a file of 1 byte", "accepted", row(d, "cancelled", size=1)),
        ("received below 0", f"{ck}_received_bytes", row(c, "uploading", 7, received=-1)),
        ("received past the size", f"{ck}_received_bytes", row(c, "cancelled", received=11)),
        ("read below 0", f"{ck}_read_bytes", row(c, "reading", 8, read=-1)),
        ("read past the size", f"{ck}_read_bytes", row(c, "done", read=11)),
        ("attempts below 0", f"{ck}_attempts", row(c, "uploading", 9, attempts=-1)),
        ("a fifth attempt", f"{ck}_attempts", row(c, "failed", attempts=5)),
        ("the fourth claim's", "accepted", row(d, "failed", attempts=4, error="stopped_too_often")),
        ("counts that are a list", f"{ck}_counts", row(c, "done", counts="[]")),
        ("counts that are a text", f"{ck}_counts", row(c, "done", counts='"x"')),
        ("counts that are JSON's null", f"{ck}_counts", row(c, "done", counts="null")),
        ("an error that is none", f"{ck}_error", row(c, "failed", error="oops")),
        ("an upload without a token", f"{ck}_open_token", row(c, "uploading", hash=None)),
        ("a done import with a token", f"{ck}_open_token", row(c, "done", hash=bytes([10]) * 32)),
        ("done without its end", f"{ck}_ended", row(c, "done", finished=None)),
        ("an upload with an end", f"{ck}_ended", row(c, "uploading", 11, finished=OPENED)),
        ("failed without an error", f"{ck}_failed", row(c, "failed", error=None)),
        ("done with an error", f"{ck}_failed", row(c, "done", error="damaged")),
        *(
            (f"{s} without the whole file", f"{ck}_whole", row(c, s, 12, received=SIZE - 1))
            for s in ("queued", "reading", "done")
        ),
        ("cancelled without the whole file", "accepted", row(d, "cancelled", received=SIZE - 1)),
    ]


async def _probe(url: str) -> tuple[dict[str, str], dict[str, str]]:
    """What each case gets, and what it is to get, in one transaction that is rolled back."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            users = [
                (await conn.execute(text(USER), {"email": f"{name}@example.com"})).scalar_one()
                for name in "abcdef"
            ]
            found, expected = {}, {}
            for label, outcome, values in cases(*users):
                sql = IMPORT_WITH_ID if "id" in values else IMPORT
                found[label] = await _attempt(conn, sql, values)
                expected[label] = outcome
            await outer.rollback()
    finally:
        await engine.dispose()
    return found, expected


async def test_each_key_and_check_refuses_its_own_fault(pg_url: str) -> None:
    found, expected = await _probe(pg_url)
    assert found == expected


def test_0032_down_and_up_with_rows_of_two_users(pg_url: str) -> None:
    """At 0031 the table and all it refused are gone, the users stay; at 0032 again every case
    gets what it gets at the head."""
    config = alembic_config(pg_url)
    alice, bob = new_user(pg_url, "alice@example.com"), new_user(pg_url, "bob@example.com")
    for number, user in enumerate((alice, bob), start=1):
        run(pg_url, IMPORT, **row(user, "uploading", number))
        run(pg_url, IMPORT, **row(user, "done"))
    before = [(alice, "uploading"), (alice, "done"), (bob, "uploading"), (bob, "done")]
    assert owners(pg_url) == before
    try:
        command.downgrade(config, "0031")
        assert not exists(pg_url)
        left = "SELECT count(*) FROM pg_constraint WHERE conname LIKE '%health_imports%'"
        assert run(pg_url, left) == [(0,)]
        users = "SELECT count(*) FROM users WHERE id IN (:a, :b)"
        assert run(pg_url, users, a=alice, b=bob) == [(2,)]
        at_0031, _ = asyncio.run(_probe(pg_url))
        assert set(at_0031.values()) == {'relation "health_imports" does not exist'}
        command.upgrade(config, "0032")
        assert exists(pg_url)
        assert owners(pg_url) == []
        found, expected = asyncio.run(_probe(pg_url))
        assert found == expected
        run(pg_url, IMPORT, **row(bob, "queued", 3))
        assert owners(pg_url) == [(bob, "queued")]
    finally:
        command.upgrade(config, "head")


def test_an_account_s_imports_go_with_it_in_one_statement(pg_url: str) -> None:
    """The purge's `DELETE FROM users`, over imports of every state: one user for each state that
    has not ended, each with the four ended ones too. Dave's stay."""
    users = [new_user(pg_url, f"{state}@example.com") for state in OPEN]
    dave = new_user(pg_url, "dave@example.com")
    for number, (user, state) in enumerate(zip((*users, dave), (*OPEN, "uploading"), strict=True)):
        run(pg_url, IMPORT, **row(user, state, number + 1))
        for ended in ENDED:
            run(pg_url, IMPORT, **row(user, ended))
    assert {state for _, state in owners(pg_url)} == set(STATES)
    run(pg_url, "DELETE FROM users WHERE id = ANY(:ids)", ids=users)
    assert owners(pg_url) == [(dave, state) for state in ("uploading", *ENDED)]


async def test_a_new_row_has_its_defaults(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        outer = await conn.begin()
        user = (await conn.execute(text(USER), {"email": "a@example.com"})).scalar_one()
        await conn.execute(
            text(
                "INSERT INTO health_imports (user_id, token_hash, size_bytes, expires_at)"
                " VALUES (:user, :hash, 10, :expires)"
            ),
            {"user": user, "hash": bytes(32), "expires": OPENED},
        )
        found = await conn.execute(
            text(
                "SELECT state, received_bytes, read_bytes, attempts, counts::text, error,"
                " created_at = now(), uploaded_at, started_at, heartbeat_at, finished_at"
                " FROM health_imports"
            )
        )
        assert tuple(found.one()) == (
            "uploading",
            0,
            0,
            0,
            "{}",
            None,
            True,
            None,
            None,
            None,
            None,
        )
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
    "SELECT relname, pg_get_indexdef(indexrelid) FROM pg_index JOIN pg_class ON oid = indexrelid"
    " WHERE indrelid = CAST(:table AS regclass) ORDER BY relname"
)
SCHEMAS = re.compile(r"\b(?:as_the_models|public)\.")


def _plain(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """Without the schema's name, which the id's sequence and an index's definition carry."""
    return [tuple(SCHEMAS.sub("", v) if isinstance(v, str) else v for v in r) for r in rows]


async def test_the_model_makes_the_table_of_the_migration(engine: AsyncEngine) -> None:
    """The checks, the defaults and the partial index too, which `test_models_match_migrations`
    does not compare: the model's table, made in a schema of its own, reads like the
    migration's."""
    table = Base.metadata.tables["health_imports"]
    async with engine.connect() as conn:
        outer = await conn.begin()
        await conn.execute(text("CREATE SCHEMA as_the_models"))
        await conn.execute(text("SET LOCAL search_path TO as_the_models, public"))
        await conn.execute(CreateTable(table))
        for index in table.indexes:
            await conn.execute(CreateIndex(index))
        for query in (COLUMNS, CONSTRAINTS, INDEXES):
            model, migration = [
                _plain([tuple(r) for r in await conn.execute(query, {"table": table_of})])
                for table_of in ("as_the_models.health_imports", "public.health_imports")
            ]
            assert model == migration
            assert model
        constraints = await conn.execute(CONSTRAINTS, {"table": "public.health_imports"})
        names = [name for name, _ in constraints]
        await outer.rollback()
    # Twelve checks, the key, the key to `users` and the token's uniqueness.
    assert len(names) == 15
