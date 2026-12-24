"""P9.2, ADR 0049: one user's ingests take turns on the row of their token, and so does what
changes that row: a new token, its removal and the deletion of the account. A request that is still
arriving then writes nothing, and one that is being stored is waited for (A8 of the brief).

Barriers and bounds instead of sleeps: a hang fails, and no test waits for a time to pass.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import NOW, Clock
from tests.support.accounts import PASSWORD, Account, signed_in
from tests.support.apple_health import (
    BOUND_S,
    REFUSED,
    TOKEN,
    hash_of,
    lock_waits,
    new_token,
    ok,
    rows_of,
    send,
    waits_for_a_lock,
)
from trainsync.modules.body.models import MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository, SampleValue

WEIGHED = datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)
WEIGHT = f"weight | 78,4 | kg | {WEIGHED.isoformat()} | Xiaomi Home"
STEPS = "steps | 8214 | count | 2026-10-18"
ROUNDS = 3

# What ends a token, and the status it answers.
CHANGES = {"replaced": 201, "removed": 204, "the account deleted": 204}


async def change(api: httpx.AsyncClient, what: str) -> httpx.Response:
    if what == "replaced":
        return await api.post(TOKEN)
    if what == "removed":
        return await api.delete(TOKEN)
    return await api.request("DELETE", "/v1/me", json={"password": PASSWORD})


# ---------------------------------------------------------------- two sends of one user


async def test_the_same_lines_in_opposite_order_neither_deadlock_nor_double(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first one has written half of its samples when it waits for the other one: until that
    waits for a lock, or has written its own half, which is the rows the first one needs next. So
    without turns every round ends in a deadlock. Bob has sent the same lines before."""
    hers, his = await new_token(app, alice), await new_token(app, bob)
    put_samples = BodyMeasurementRepository.put_samples
    halves = 0

    async def in_halves(
        self: BodyMeasurementRepository, samples: Sequence[SampleValue], source: MeasurementSource
    ) -> int:
        nonlocal halves
        half = len(samples) // 2
        inserted = await put_samples(self, samples[:half], source)
        halves += 1
        for _ in range(1000):  # a bound only so that a hang fails
            if halves % 2 == 0 or await lock_waits(engine):
                return inserted + await put_samples(self, samples[half:], source)
            await asyncio.sleep(0.01)
        pytest.fail("the other request neither wrote nor waited")

    for number in range(ROUNDS):
        day = WEIGHED - timedelta(days=number)
        lines = [
            f"weight | 78.4 | kg | {(day - timedelta(minutes=n)).isoformat()} | Scale"
            for n in range(60)
        ]
        lines += [
            f"steps | {1200 + number} | count | {day.date()}",
            f"active energy | 400 | kcal | {day.date()}",
        ]
        assert (await ok(await send(app, his, *lines)))["inserted"] == 62
        with monkeypatch.context() as patch:
            patch.setattr(BodyMeasurementRepository, "put_samples", in_halves)
            async with asyncio.timeout(BOUND_S):
                both = await asyncio.gather(
                    send(app, hers, *lines), send(app, hers, *reversed(lines))
                )
        told = [await ok(answer) for answer in both]
        assert sorted(t["inserted"] for t in told) == [0, 62]
        assert sorted(t["duplicate"] for t in told) == [0, 62]
        for user in (alice, bob):
            rows = await rows_of(sessionmaker, user)
            assert len(rows.samples) == 60 * (number + 1)
            assert len(rows.totals) == 2 * (number + 1)


async def test_the_token_s_row_is_taken_before_any_other(app: FastAPI, alice: Account) -> None:
    """By the request that writes and by the deletion of the account, so that neither holds a row
    the other waits for. The request then holds the user's row, which an import of an export
    holds before its batches write the same samples (P9.3, Plan, Q7)."""
    authorization = await new_token(app, alice)
    statements: list[str] = []

    def record(conn: object, cursor: object, statement: str, *_: object) -> None:
        statements.append(" ".join(statement.split()))

    engine = app.state.engine.sync_engine
    async with signed_in(app, alice) as api:
        event.listen(engine, "before_cursor_execute", record)
        try:
            await ok(await send(app, authorization, WEIGHT, STEPS))
            sent = statements.copy()
            statements.clear()
            assert (await change(api, "the account deleted")).status_code == 204
        finally:
            event.remove(engine, "before_cursor_execute", record)
    found, locked, user, *written = sent
    assert found.startswith("SELECT health_ingest_tokens.user_id")
    assert " FOR " not in found
    assert locked.startswith("SELECT health_ingest_tokens.user_id")
    assert locked.endswith(" FOR NO KEY UPDATE OF health_ingest_tokens")
    assert user.startswith("SELECT users.id FROM users WHERE users.id = ")
    assert user.endswith(" FOR NO KEY UPDATE")
    assert [" ".join(s.split()[:3]) for s in written] == [
        "INSERT INTO body_measurements",
        "INSERT INTO daily_totals",
        "UPDATE health_ingest_tokens SET",
    ]
    marked = next(n for n, s in enumerate(statements) if s.startswith("UPDATE users SET deleted"))
    assert statements[marked - 1].startswith("DELETE FROM health_ingest_tokens")


# ---------------------------------------------------------------- a token that ends meanwhile


@pytest.mark.parametrize("what", CHANGES)
async def test_a_request_still_arriving_when_its_token_ends_writes_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    what: str,
) -> None:
    """Its token was good when it began. Nothing of it is stored once the change has answered:
    no sample, no total, and no time under the new token."""
    authorization = await new_token(app, alice)
    bobs = await new_token(app, bob)
    ended: list[httpx.Response] = []

    async with signed_in(app, alice) as api:

        async def body() -> AsyncIterator[bytes]:
            yield b'{"samples": '
            clock.advance(minutes=1)
            ended.append(await change(api, what))
            yield json.dumps(f"{WEIGHT}\n{STEPS}").encode() + b"}"

        async with asyncio.timeout(BOUND_S):
            response = await send(app, authorization, content=body())

    [changed] = ended
    assert changed.status_code == CHANGES[what]
    assert (response.status_code, response.content) == (401, REFUSED)
    rows = await rows_of(sessionmaker, alice)
    assert (rows.samples, rows.totals) == ([], [])
    if what == "replaced":
        second = hash_of(changed.json()["authorization"])
        assert rows.token == (second, NOW + timedelta(minutes=1), None, None)
    else:
        assert rows.token is None
    assert (await ok(await send(app, bobs, WEIGHT)))["inserted"] == 1


@pytest.mark.parametrize("what", CHANGES)
async def test_a_change_of_the_token_waits_for_the_request_that_is_being_stored(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    what: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """So whatever the old token wrote was there before the new one was handed out. Another
    user's request with the same lines waits for nothing."""
    authorization, bobs = await new_token(app, alice), await new_token(app, bob)
    storing, go_on = asyncio.Event(), asyncio.Event()
    put_samples = BodyMeasurementRepository.put_samples

    async def held(
        self: BodyMeasurementRepository, samples: Sequence[SampleValue], source: MeasurementSource
    ) -> int:
        if not storing.is_set():  # hers, the first one
            storing.set()
            await go_on.wait()
        return await put_samples(self, samples, source)

    monkeypatch.setattr(BodyMeasurementRepository, "put_samples", held)
    async with signed_in(app, alice) as api, asyncio.timeout(BOUND_S):
        sending = asyncio.create_task(send(app, authorization, WEIGHT, STEPS))
        try:
            await storing.wait()
            assert (await ok(await send(app, bobs, WEIGHT, STEPS)))["inserted"] == 2
            changing = asyncio.create_task(change(api, what))
            assert "health_ingest_tokens" in await waits_for_a_lock(engine, changing)
            assert not changing.done()
        finally:
            go_on.set()
        assert (await ok(await sending))["inserted"] == 2
        changed = await changing
    assert changed.status_code == CHANGES[what]
    rows = await rows_of(sessionmaker, alice)
    assert (len(rows.samples), len(rows.totals)) == (1, 1)
    if what == "replaced":  # the time of the old one's request is not the new one's
        assert rows.token is not None
        assert rows.token[2:] == (None, None)
    else:
        assert rows.token is None
