"""P9.2, ADR 0049: a user's health token. Shown once and stored as its SHA-256; a new one replaces
the one before and starts its times anew; a removed one opens nothing, and what it brought stays;
each user has one and changes only their own.

Two users who both have a token wherever something is read, made or removed. Invented values only.
"""

import structlog
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import NOW, PUBLIC_BASE, Clock
from tests.support.accounts import Account, signed_in
from tests.support.apple_health import (
    INGEST,
    MINE,
    REFUSED,
    TOKEN,
    hash_of,
    new_token,
    ok,
    rows_of,
    send,
)

URL = f"{PUBLIC_BASE}{INGEST}"
WEIGHT = "weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home"
STEPS = "steps | 8214 | count | 2026-10-18"
NONE_SET = {
    "url": URL,
    "token_set": False,
    "token_created_at": None,
    "last_request_at": None,
    "last_data_at": None,
}


async def test_a_token_is_shown_once_and_stored_as_its_sha_256(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    async with signed_in(app, alice) as api:
        before = await ok(await api.get(MINE))
        made = await api.post(TOKEN)
        after = await api.get(MINE)
    assert before == NONE_SET
    assert made.status_code == 201, made.text
    assert set(made.json()) == {"url", "authorization"}
    assert made.json()["url"] == URL
    assert made.headers["cache-control"] == "no-store"
    authorization = made.json()["authorization"]
    scheme, token = authorization.split(" ")
    assert (scheme, len(token)) == ("Bearer", 43)

    assert await ok(after) == {
        **NONE_SET,
        "token_set": True,
        "token_created_at": "2026-10-18T09:10:20Z",
    }
    assert token not in after.text
    stored = (await rows_of(sessionmaker, alice)).token
    assert stored is not None
    assert stored.token_hash == hash_of(authorization)
    async with sessionmaker() as session:
        [row] = await session.scalars(
            text("SELECT row_to_json(t)::text FROM health_ingest_tokens t")
        )
    # A `bytea` shows as hex: neither the token nor its bytes are in any column.
    assert token not in row
    assert token.encode().hex() not in row
    # The value the answer gave is the one the ingest takes.
    assert (await ok(await send(app, authorization, WEIGHT)))["inserted"] == 1


async def test_a_new_token_stops_the_one_before_and_starts_the_times_anew(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    first = await new_token(app, alice)
    sent_at = clock.advance(minutes=1)
    await ok(await send(app, first, WEIGHT))
    used = (await rows_of(sessionmaker, alice)).token
    assert used is not None
    assert used[1:] == (NOW, sent_at, sent_at)

    made_at = clock.advance(minutes=1)
    second = await new_token(app, alice)

    replaced = await rows_of(sessionmaker, alice)
    assert replaced.token == (hash_of(second), made_at, None, None)
    assert len(replaced.samples) == 1  # what the first one brought stays
    old = await send(app, first, WEIGHT.replace("78,4", "77"))
    assert (old.status_code, old.content) == (401, REFUSED)
    assert await rows_of(sessionmaker, alice) == replaced
    assert (await ok(await send(app, second, WEIGHT)))["duplicate"] == 1


async def test_a_removed_token_opens_nothing_and_what_it_brought_stays(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    authorization = await new_token(app, alice)
    await ok(await send(app, authorization, WEIGHT, STEPS))
    async with signed_in(app, alice) as api:
        first = await api.delete(TOKEN)
        again = await api.delete(TOKEN)  # none is set: the same answer
        state = await ok(await api.get(MINE))
    assert (first.status_code, first.content) == (204, b"")
    assert (again.status_code, again.content) == (204, b"")
    assert state == NONE_SET
    refused = await send(app, authorization, WEIGHT)
    assert (refused.status_code, refused.content) == (401, REFUSED)
    rows = await rows_of(sessionmaker, alice)
    assert (rows.token, len(rows.samples), len(rows.totals)) == (None, 1, 1)


async def test_each_user_reads_replaces_and_removes_only_their_own(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
) -> None:
    alices = await new_token(app, alice)
    clock.advance(minutes=1)
    bobs = await new_token(app, bob)
    clock.advance(minutes=1)
    for authorization in (alices, bobs):  # the same lines
        assert (await ok(await send(app, authorization, WEIGHT, STEPS)))["inserted"] == 2
    of_bob = await rows_of(sessionmaker, bob)
    clock.advance(minutes=1)
    await ok(await send(app, alices, ""))  # no sample: one of her two times
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        hers, his = await ok(await as_alice.get(MINE)), await ok(await as_bob.get(MINE))
        assert (hers["token_created_at"], hers["last_request_at"], hers["last_data_at"]) == (
            "2026-10-18T09:10:20Z",
            "2026-10-18T09:13:20Z",
            "2026-10-18T09:12:20Z",
        )
        assert (his["token_created_at"], his["last_request_at"], his["last_data_at"]) == (
            "2026-10-18T09:11:20Z",
            "2026-10-18T09:12:20Z",
            "2026-10-18T09:12:20Z",
        )
        assert (await as_alice.post(TOKEN)).status_code == 201
        assert await rows_of(sessionmaker, bob) == of_bob
        assert (await as_alice.delete(TOKEN)).status_code == 204
        assert await rows_of(sessionmaker, bob) == of_bob
        assert await ok(await as_bob.get(MINE)) == his
        assert await ok(await as_alice.get(MINE)) == NONE_SET
    assert len((await rows_of(sessionmaker, alice)).samples) == 1
    assert (await ok(await send(app, bobs, WEIGHT)))["duplicate"] == 1


async def test_what_making_and_removing_write_into_the_log(app: FastAPI, alice: Account) -> None:
    with structlog.testing.capture_logs() as entries:
        async with signed_in(app, alice) as api:
            for method in ("POST", "POST", "DELETE", "DELETE"):
                assert (await api.request(method, TOKEN)).status_code in (201, 204)
    made = {"event": "health_token_created", "log_level": "info", "user_id": alice.id}
    removed = {"event": "health_token_removed", "log_level": "info", "user_id": alice.id}
    assert [e for e in entries if e["event"].startswith("health")] == [
        {**made, "replaced": False},
        {**made, "replaced": True},
        {**removed, "removed": True},
        {**removed, "removed": False},
    ]
