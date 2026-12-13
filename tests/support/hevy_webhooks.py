"""Hevy webhook secrets and deliveries for tests (P9.15): secrets made through the API, deliveries
sent as Hevy sends them, and what the tables then hold."""

import hashlib

import httpx
from fastapi import FastAPI
from prometheus_client import REGISTRY
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import client
from trainsync.core.metrics import HEVY_WEBHOOK_ASPECT
from trainsync.modules.hevy.models import HevyApiKey
from trainsync.modules.sync.models import WebhookEvent

WEBHOOK_PATH = "/webhooks/hevy"
SECRET_PATH = "/v1/me/hevy/webhook-secret"
# An id of the shape Hevy uses (a UUID), made up; the same for every user where a test says so.
WORKOUT_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
BODY = {"workoutId": WORKOUT_ID}
# The one answer to every refused secret, byte for byte.
REFUSED = b'{"detail":"unauthorized"}'
INVALID = b'{"detail":"invalid_webhook"}'


async def new_secret(api: httpx.AsyncClient) -> str:
    """A new secret through `POST /v1/me/hevy/webhook-secret`: the header value to send."""
    response = await api.post(SECRET_PATH)
    assert response.status_code == 201, response.text
    authorization: str = response.json()["authorization"]
    return authorization


def token_of(authorization: str) -> str:
    """The secret in a header value the API answered."""
    scheme, token = authorization.split(" ")
    assert scheme == "Bearer"
    return token


async def deliver(
    app: FastAPI,
    authorization: str | None,
    body: object = None,
    *,
    content: bytes | None = None,
) -> httpx.Response:
    """A delivery as Hevy makes it: no session, the `Authorization` value and a JSON body
    (`content` sends bytes as they are)."""
    headers = {} if authorization is None else {"Authorization": authorization}
    async with client(app, **headers) as anonymous:
        if content is not None:
            return await anonymous.post(
                WEBHOOK_PATH, content=content, headers={"Content-Type": "application/json"}
            )
        return await anonymous.post(WEBHOOK_PATH, json=BODY if body is None else body)


async def stored_hash(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> bytes | None:
    async with sessionmaker() as session:
        found: bytes | None = await session.scalar(
            select(HevyApiKey.webhook_secret_hash).where(HevyApiKey.user_id == user_id)
        )
        return found


async def store_secret(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, token: str
) -> None:
    """The user's secret written straight into the table (where a test cannot use the API)."""
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyApiKey)
            .where(HevyApiKey.user_id == user_id)
            .values(webhook_secret_hash=hashlib.sha256(token.encode()).digest())
        )


async def webhook_events(sessionmaker: async_sessionmaker[AsyncSession]) -> list[WebhookEvent]:
    async with sessionmaker() as session:
        return list((await session.scalars(select(WebhookEvent).order_by(WebhookEvent.id))).all())


def dedup_key(user_id: int, workout_id: str) -> str:
    return hashlib.sha256(f"hevy:{user_id}:{workout_id}".encode()).hexdigest()


def intake_count(status: str) -> float:
    """`webhook_events_total` of the Hevy aspect with this status, so far in the process."""
    labels = {"aspect": HEVY_WEBHOOK_ASPECT, "status": status}
    return REGISTRY.get_sample_value("webhook_events_total", labels) or 0.0
