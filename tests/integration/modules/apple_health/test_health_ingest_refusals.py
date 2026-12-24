"""P9.2, ADR 0049: the bodies `POST /v1/health/ingest` refuses, its bounds and its limit, what it
does without its database, and which request moves which of the token's two times. Nothing of a
line gets out of it: no answer, no log line and no error that reaches the log holds any.

Two users who both have a token wherever rows are written. Invented values only.
"""

import asyncio
import json
import traceback
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from fastapi import FastAPI
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import ClientDisconnect

from tests.integration.modules.apple_health.conftest import NOW, Clock
from tests.support.accounts import Account, client, signed_in
from tests.support.apple_health import (
    BOUND_S,
    INGEST,
    MINE,
    REFUSED,
    TOKEN,
    new_token,
    ok,
    rows_of,
    send,
)
from trainsync.core import deps
from trainsync.modules.apple_health import lines as reader
from trainsync.modules.apple_health.schemas import (
    DICTIONARIES,
    MAX_BYTES,
    NO_TEXT,
    NOT_JSON,
    NOT_STORED,
    TOO_LARGE,
    TOO_MANY_REQUESTS,
)
from trainsync.modules.body.models import BodyMeasurement

WEIGHED = datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)
HOME = "Xiaomi Home"
WEIGHT = f"weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | {HOME}"
STEPS = "steps | 8214 | count | 2026-10-18"


def body_of(samples: object) -> bytes:
    return json.dumps({"samples": samples}).encode()


def padded(size: int) -> bytes:
    """A body of exactly `size` bytes with one weight, and a field nobody reads."""
    base = json.dumps({"samples": WEIGHT, "padding": ""}).encode()
    return json.dumps({"samples": WEIGHT, "padding": "x" * (size - len(base))}).encode()


def weights(count: int) -> list[str]:
    """One a minute, the newest first."""
    return [
        f"weight | 78.4 | kg | {(WEIGHED - timedelta(minutes=n)).isoformat()} | {HOME}"
        for n in range(count)
    ]


# ---------------------------------------------------------------- bodies that are refused

A_DICTIONARY = {"type": "Weight", "value": "78.4"}
BAD_BODIES: dict[str, tuple[bytes, int, str]] = {
    "an empty body": (b"", 400, NOT_JSON),
    "no JSON": (WEIGHT.encode(), 400, NOT_JSON),
    "no UTF-8": (b'{"samples": "\xff"}', 400, NOT_JSON),
    "nested without an end": (b"[" * 100_000, 400, NOT_JSON),
    "no field samples": (b"{}", 400, NO_TEXT),
    "no object": (json.dumps([WEIGHT]).encode(), 400, NO_TEXT),
    "null": (body_of(None), 400, NO_TEXT),
    "a number": (body_of(78.4), 400, NO_TEXT),
    "a text beside a number": (body_of([WEIGHT, 78.4]), 400, NO_TEXT),
    "a dictionary": (body_of(A_DICTIONARY), 400, DICTIONARIES),
    "a list of dictionaries": (body_of([A_DICTIONARY]), 400, DICTIONARIES),
    "a text beside a dictionary": (body_of([WEIGHT, A_DICTIONARY]), 400, DICTIONARIES),
    "5,001 lines": (body_of("\n".join(weights(5001))), 413, TOO_LARGE),
    "900,001 bytes": (padded(MAX_BYTES + 1), 413, TOO_LARGE),
    "no usable line": (
        body_of("weight | 78.4"),
        422,
        "No line could be used (1 sent). Line 1: A line needs at least four parts with a vertical "
        "bar between them: kind | value | unit | start date | source",
    ),
}


@pytest.mark.parametrize(("content", "status", "text"), BAD_BODIES.values(), ids=BAD_BODIES)
async def test_a_refused_body_moves_the_time_of_the_last_request_and_nothing_else(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    content: bytes,
    status: int,
    text: str,
) -> None:
    authorization = await new_token(app, alice)
    await new_token(app, bob)
    of_bob = await rows_of(sessionmaker, bob)
    sent_at = clock.advance(minutes=1)
    with structlog.testing.capture_logs() as entries:
        response = await send(app, authorization, content=content)
    assert (response.status_code, response.json()) == (status, {"detail": text})
    rows = await rows_of(sessionmaker, alice)
    assert (rows.samples, rows.totals) == ([], [])
    assert rows.token is not None
    assert rows.token[1:] == (NOW, sent_at, None)
    assert await rows_of(sessionmaker, bob) == of_bob
    assert entries == [
        {
            "event": "health_ingest_refused",
            "log_level": "info",
            "user_id": alice.id,
            "status": status,
        }
    ]


async def test_the_largest_requests_are_taken(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    authorization = await new_token(app, alice)
    assert len(padded(MAX_BYTES)) == MAX_BYTES == 900_000
    assert (await ok(await send(app, authorization, content=padded(MAX_BYTES))))["inserted"] == 1
    told = await ok(await send(app, authorization, *weights(5000)))
    assert (told["inserted"], told["duplicate"]) == (4999, 1)
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(BodyMeasurement)) == 5000


@pytest.mark.parametrize("length", [None, "10"], ids=["none", "a false one"])
async def test_a_body_is_read_to_the_bound_whatever_its_content_length_says(
    app: FastAPI, alice: Account, length: str | None
) -> None:
    """A stream without an end is answered once it is over the bound, and one at the bound is
    read whole."""
    read = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal read
        while True:
            read += 1
            yield b" " * 100_000

    async def whole() -> AsyncIterator[bytes]:
        content = padded(MAX_BYTES)
        for start in range(0, len(content), 65_536):
            yield content[start : start + 65_536]

    headers = {"Authorization": await new_token(app, alice)}
    if length is not None:
        headers["Content-Length"] = length
    async with client(app, **headers) as phone, asyncio.timeout(BOUND_S):
        refused = await phone.post(INGEST, content=endless())
        taken = await phone.post(INGEST, content=whole())
    assert (refused.status_code, refused.json()) == (413, {"detail": TOO_LARGE})
    assert read == 10  # the bound is nine of them
    assert (await ok(taken))["inserted"] == 1


async def test_no_transaction_is_open_while_the_phone_sends(app: FastAPI, alice: Account) -> None:
    out: list[int] = []

    async def slow() -> AsyncIterator[bytes]:
        for chunk in (b'{"samples": ', json.dumps(WEIGHT).encode(), b"}"):
            out.append(app.state.engine.pool.checkedout())
            yield chunk

    authorization = await new_token(app, alice)
    assert (await ok(await send(app, authorization, content=slow())))["inserted"] == 1
    assert out == [0, 0, 0]


async def broken_off(app: FastAPI, authorization: str, part: bytes) -> None:
    """A request whose connection goes after `part` of its body."""
    messages: list[dict[str, Any]] = [
        {"type": "http.request", "body": part, "more_body": True},
        {"type": "http.disconnect"},
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": INGEST,
        "raw_path": INGEST.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"authorization", authorization.encode())],
        "client": ("127.0.0.1", 1),
        "server": ("api", 80),
    }

    async def receive() -> dict[str, Any]:
        return messages.pop(0)

    async def answered(message: object) -> None:
        pass

    await app(scope, receive, answered)


async def test_a_request_that_breaks_off_writes_nothing(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """Also when what came is a whole body already: there was more to come."""
    authorization = await new_token(app, alice)
    before = await rows_of(sessionmaker, alice)
    with pytest.raises(ClientDisconnect):
        await broken_off(app, authorization, body_of(WEIGHT))
    assert await rows_of(sessionmaker, alice) == before


# ---------------------------------------------------------------- the limit


async def test_60_requests_a_clock_hour_and_user(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    clock: Clock,
    alice: Account,
    bob: Account,
) -> None:
    """Counted by the user: a new token gives no fresh hour, another user has their own, and a
    refused credential counts for nobody."""
    clock.advance(hours=1)
    hers, his = await new_token(app, alice), await new_token(app, bob)
    for _ in range(3):
        assert (await send(app, f"{hers}x", WEIGHT)).status_code == 401
    for n in range(60):  # a refused body is a request too
        content = b"not JSON" if n % 2 else None
        status = (await send(app, hers, WEIGHT, content=content)).status_code
        assert status == (400 if n % 2 else 200), n

    clock.advance(minutes=1)  # it is 10:11:20
    before = await rows_of(sessionmaker, alice)
    with structlog.testing.capture_logs() as entries:
        over = await send(app, hers, STEPS)
    assert (over.status_code, over.json()) == (429, {"detail": TOO_MANY_REQUESTS})
    assert over.headers["retry-after"] == str(48 * 60 + 40)
    assert await rows_of(sessionmaker, alice) == before
    assert entries == [
        {
            "event": "health_ingest_refused",
            "log_level": "info",
            "user_id": alice.id,
            "status": 429,
        }
    ]
    assert (await ok(await send(app, his, WEIGHT)))["inserted"] == 1
    another = await new_token(app, alice)
    assert (await send(app, another, WEIGHT)).status_code == 429

    clock.advance(minutes=48, seconds=39)
    assert (await send(app, another, WEIGHT)).headers["retry-after"] == "1"
    clock.advance(seconds=1)
    assert (await ok(await send(app, another, WEIGHT)))["duplicate"] == 1
    counters = await redis.keys("health:ingest:*")
    assert len(counters) == 3  # two hours of hers, one of his; none outlives its hour for long
    assert all([0 < await redis.ttl(key) <= 3600 for key in counters])


async def test_without_redis_a_request_fails_and_writes_nothing(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """As a login does: nobody gets past a limit because it cannot be counted."""
    authorization = await new_token(app, alice)
    before = await rows_of(sessionmaker, alice)
    nowhere = Redis.from_url("redis://127.0.0.1:1/0")
    app.dependency_overrides[deps.get_redis] = lambda: nowhere
    with pytest.raises(RedisError):
        await send(app, authorization, WEIGHT)
    assert await rows_of(sessionmaker, alice) == before


# ---------------------------------------------------------------- the two times


async def test_which_request_moves_which_time(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    """And they are what `GET /v1/me/apple-health` shows."""
    authorization = await new_token(app, alice)
    brought: datetime | None = None
    for content, status, data in (
        (b"not JSON", 400, False),
        (body_of(WEIGHT), 200, True),
        (body_of(""), 200, False),
        (body_of(WEIGHT), 200, True),  # nothing new: the Shortcut works
        (body_of("weight | 78.4"), 422, False),
        (body_of(STEPS), 200, True),
        (body_of("steps | 0 | count | 2026-10-17"), 200, False),
    ):
        sent_at = clock.advance(minutes=1)
        brought = sent_at if data else brought
        assert (await send(app, authorization, content=content)).status_code == status
        token = (await rows_of(sessionmaker, alice)).token
        assert token is not None
        assert token[1:] == (NOW, sent_at, brought), content
    async with signed_in(app, alice) as api:
        shown = await ok(await api.get(MINE))
    assert shown["last_request_at"] == "2026-10-18T09:17:20Z"
    assert shown["last_data_at"] == "2026-10-18T09:16:20Z"


async def test_a_request_that_took_longer_does_not_set_the_times_back(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    """It arrived first, and another one comes and is stored while its body is on the way."""
    authorization = await new_token(app, alice)
    later: datetime | None = None

    async def slow() -> AsyncIterator[bytes]:
        nonlocal later
        later = clock.advance(minutes=1)
        await ok(await send(app, authorization, WEIGHT))
        yield body_of(STEPS)

    assert (await ok(await send(app, authorization, content=slow())))["inserted"] == 1
    token = (await rows_of(sessionmaker, alice)).token
    assert token is not None
    assert token[1:] == (NOW, later, later)


# ---------------------------------------------------------------- the database does not take it


async def test_an_error_of_the_database_is_503_and_stores_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A name longer than its column, which the reader cuts otherwise: the second statement fails,
    after the first one has written 1,000 samples."""
    authorization = await new_token(app, alice)
    before = await rows_of(sessionmaker, alice)
    clock.advance(minutes=1)
    monkeypatch.setattr(reader, "SOURCE_NAME_CHARS", 200)
    with structlog.testing.capture_logs() as entries:
        response = await send(app, authorization, *weights(1000), f"{WEIGHT}{'x' * 100}")
    assert (response.status_code, response.json()) == (503, {"detail": NOT_STORED})
    assert await rows_of(sessionmaker, alice) == before
    assert entries == [
        {
            "event": "health_ingest_failed",
            "log_level": "error",
            "user_id": alice.id,
            "error": "DBAPIError",
        }
    ]


async def test_a_database_that_goes_away_while_the_body_arrives_is_503_too(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """No connection can be made then, which is an error of another family."""
    authorization = await new_token(app, alice)
    before = await rows_of(sessionmaker, alice)
    gone = async_sessionmaker(create_async_engine("postgresql+asyncpg://nobody@127.0.0.1:1/none"))

    class Vanishing:
        """The first transaction finds its database, the one that writes does not."""

        begin = gone.begin

        def __call__(self) -> AsyncSession:
            return sessionmaker()

    app.dependency_overrides[deps.get_sessionmaker] = Vanishing
    with structlog.testing.capture_logs() as entries:
        response = await send(app, authorization, WEIGHT)
    assert (response.status_code, response.json()) == (503, {"detail": NOT_STORED})
    [entry] = entries
    assert (entry["event"], entry["log_level"]) == ("health_ingest_failed", "error")
    assert await rows_of(sessionmaker, alice) == before


# ---------------------------------------------------------------- nothing of a line gets out

CANARY = "Canary"


async def test_no_answer_and_no_log_line_holds_anything_of_a_line_or_a_token(
    app: FastAPI,
    alice: Account,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Through every outcome, with a name, a value and a date that stand nowhere else, each also
    where another part of the line belongs. An error nobody caught reaches the log as well."""
    at = "2026-10-17T03:33:33+03:00"
    value = "77.31"
    good = f"weight | {value} | kg | {at} | {CANARY}"
    mixed = [
        good,
        f"{CANARY} | {value} | kg | {at} | {CANARY}",
        f"weight | {CANARY} | kg | {at} | {CANARY}",
        f"weight | {value} | {CANARY} | {at} | {CANARY}",
        f"weight | {value} | kg | {CANARY} | {value}",
        f"steps | {value} | {CANARY} | {at} | {CANARY}",
        CANARY,
    ]
    bodies: list[tuple[bytes, int]] = [
        (body_of(mixed), 200),
        (body_of(mixed[1:5]), 422),
        (good.encode(), 400),
        (body_of([{CANARY: value}]), 400),
        (body_of({CANARY: at}), 400),
        (body_of([good, 77.31]), 400),
        (body_of([good] * 5001), 413),
        (body_of(good * 20_000), 413),
    ]
    authorization = await new_token(app, alice)
    answers: list[httpx.Response] = []
    with structlog.testing.capture_logs() as entries:
        for content, status in bodies:
            answers.append(await send(app, authorization, content=content))
            assert answers[-1].status_code == status
        with monkeypatch.context() as patch:  # a database error, whose own text holds it all
            patch.setattr(reader, "SOURCE_NAME_CHARS", 200)
            answers.append(await send(app, authorization, f"{good}{'x' * 100}"))
        assert answers[-1].status_code == 503
        with pytest.raises(ClientDisconnect) as broken:
            await broken_off(app, authorization, good.encode())
        for _ in range(60 - len(bodies) - 2):
            await send(app, authorization, good)
        answers.append(await send(app, authorization, good))
        assert answers[-1].status_code == 429
        with monkeypatch.context() as patch:
            nowhere = Redis.from_url("redis://127.0.0.1:1/0")
            patch.setitem(app.dependency_overrides, deps.get_redis, lambda: nowhere)
            with pytest.raises(RedisError) as uncounted:
                await send(app, authorization, good)
        async with signed_in(app, alice) as api:
            answers.append(await api.get(MINE))
            assert (await api.delete(TOKEN)).status_code == 204
        answers.append(await send(app, authorization, good))
        assert (answers[-1].status_code, answers[-1].content) == (401, REFUSED)

    logged = [json.dumps(entry, default=repr) for entry in entries]
    assert len(logged) >= 60
    logged += [record.getMessage() for record in caplog.records]
    # What the server writes into its log for an error nobody caught.
    logged += ["".join(traceback.format_exception(e.value)) for e in (broken, uncounted)]
    said = [a.text + repr(a.headers) for a in answers]
    secret = authorization.removeprefix("Bearer ")
    for text in (*logged, *said):
        for part in (CANARY, value, "2026-10-17", "03:33:33", "00:33:33", secret):
            assert part not in text, text[:300]
