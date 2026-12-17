"""Apple Health for tests (P9.2): a token made through the API, requests sent as a Shortcut sends
them, and what the tables then hold."""

import asyncio
import hashlib
from collections.abc import AsyncIterable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, NamedTuple

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import Account, client, signed_in
from trainsync.modules.apple_health.models import HealthIngestToken
from trainsync.modules.body.models import BodyMeasurement, DailyTotal

MINE = "/v1/me/apple-health"
TOKEN = f"{MINE}/token"
INGEST = "/v1/health/ingest"
# The one answer to every refused credential, byte for byte.
REFUSED = (
    b'{"detail":"This is not a valid trainsync health token. The Authorization header must hold '
    b"the word Bearer, one space and the token. If the token was replaced or removed, put in a "
    b'new one."}'
)
# Plainly not a token of anyone: the shape of one.
UNKNOWN = "Bearer fake-health-token-nobody-was-given-00000000"
# A bound of everything that waits for another task, so that a hang fails.
BOUND_S = 30

Body = bytes | AsyncIterable[bytes]


class TokenRow(NamedTuple):
    token_hash: bytes
    created_at: datetime
    last_request_at: datetime | None
    last_data_at: datetime | None


class SampleRow(NamedTuple):
    kind: str
    measured_at: datetime
    value: Decimal
    source: str
    source_name: str | None


class TotalRow(NamedTuple):
    kind: str
    day: date
    value: Decimal
    source: str


class Rows(NamedTuple):
    """Everything an ingest writes of one user."""

    token: TokenRow | None
    samples: list[SampleRow]
    totals: list[TotalRow]


async def new_token(app: FastAPI, account: Account) -> str:
    """A new token through `POST /v1/me/apple-health/token`: the header value to send."""
    async with signed_in(app, account) as api:
        response = await api.post(TOKEN)
    assert response.status_code == 201, response.text
    authorization: str = response.json()["authorization"]
    return authorization


def hash_of(authorization: str) -> bytes:
    """The SHA-256 of the token in a header value the API answered."""
    scheme, token = authorization.split(" ")
    assert scheme == "Bearer"
    return hashlib.sha256(token.encode()).digest()


async def send(
    app: FastAPI, authorization: str | None, *lines: str, content: Body | None = None
) -> httpx.Response:
    """What a Shortcut sends: the token and one text of lines. `content` sends bytes as they are,
    or as a stream, which has no Content-Length."""
    headers = {} if authorization is None else {"Authorization": authorization}
    async with client(app, **headers) as phone:
        if content is not None:
            return await phone.post(INGEST, content=content)
        return await phone.post(INGEST, json={"samples": "\n".join(lines)})


async def ok(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def rows_of(sessionmaker: async_sessionmaker[AsyncSession], user: Account) -> Rows:
    t, m, d = HealthIngestToken, BodyMeasurement, DailyTotal
    async with sessionmaker() as session:
        token = (
            await session.execute(
                select(t.token_hash, t.created_at, t.last_request_at, t.last_data_at).where(
                    t.user_id == user.id
                )
            )
        ).one_or_none()
        samples = await session.execute(
            select(m.kind, m.measured_at, m.value, m.source, m.source_name)
            .where(m.user_id == user.id)
            .order_by(m.measured_at, m.kind, m.value)
        )
        totals = await session.execute(
            select(d.kind, d.date, d.value, d.source)
            .where(d.user_id == user.id)
            .order_by(d.kind, d.date)
        )
        return Rows(
            None if token is None else TokenRow(*token),
            [SampleRow(*row) for row in samples],
            [TotalRow(*row) for row in totals],
        )


async def lock_waits(engine: AsyncEngine) -> list[str]:
    """The statements of this database that wait for a lock, seen on a connection of its own."""
    async with engine.connect() as connection:
        rows = await connection.scalars(
            text(
                "SELECT query FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        )
        return list(rows)


async def waits_for_a_lock(engine: AsyncEngine, task: asyncio.Task[httpx.Response]) -> str:
    """Polls until a statement waits for a lock, and gives it: a wait for a condition, with a
    bound only so that a hang fails. Fails when `task` ends without one."""
    async with asyncio.timeout(BOUND_S):
        while not (waiting := await lock_waits(engine)):
            if task.done():
                pytest.fail(f"it did not wait: {task.result().status_code}")
            await asyncio.sleep(0.01)
    [statement] = waiting
    return statement
