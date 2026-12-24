"""P9.2, ADR 0049: the health token opens `POST /v1/health/ingest` and no other route, and nothing
else opens that one. Every refused credential gets one and the same answer, before the body is
looked at, and nothing is written for it."""

import re
from collections.abc import AsyncIterator

import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import NOW, Clock
from tests.support.accounts import API_KEY, Account, client, login, signed_in
from tests.support.apple_health import (
    INGEST,
    REFUSED,
    TOKEN,
    UNKNOWN,
    new_token,
    ok,
    rows_of,
    send,
)
from tests.support.health_imports import open_through_api
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.auth.models import User

# The routes of a signed-in user.
MINE = [
    ("GET", "/v1/me/apple-health"),
    ("POST", "/v1/me/apple-health/token"),
    ("DELETE", "/v1/me/apple-health/token"),
    ("GET", "/v1/body/daily-totals?kind=steps"),
]
# What anybody can call. Every other route but the ingest wants a credential the token is not.
PUBLIC = {
    "GET /health/live",
    "GET /health/ready",
    "GET /auth/strava/callback",
    "GET /webhooks/strava",
    "POST /webhooks/strava",
    "GET /v1/auth/registration",
    "POST /v1/auth/register",
    "POST /v1/auth/login",
    "POST /v1/auth/reset",
}
WEIGHT = "weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home"


# ---------------------------------------------------------------- the token opens one route


@pytest.fixture
async def everything_on(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    """Hevy and the drafts are on: switched off, their routes answer 404 to everybody."""
    app = create_app(
        integration_settings.model_copy(
            update={
                "hevy_enabled": True,
                "hevy_api_base_url": "http://hevy.invalid",
                "proposals_llm_enabled": True,
                "anthropic_api_key": SecretStr("sk-test"),
            }
        )
    )
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


async def test_a_health_token_opens_the_ingest_and_no_other_route(
    everything_on: FastAPI, alice: Account
) -> None:
    """Over every route of the API document, with the token of somebody who has one."""
    app = everything_on
    authorization = await new_token(app, alice)
    open_to_it = set()
    walked = 0
    async with client(app, Authorization=authorization) as phone:
        for template, operations in app.openapi()["paths"].items():
            path = re.sub(r"\{\w+\}", "1", template)
            for method in operations:
                walked += 1
                response = await phone.request(method, path, json={})
                if response.status_code != 401:
                    open_to_it.add(f"{method.upper()} {template}")
    assert walked > 100
    assert open_to_it == PUBLIC | {f"POST {INGEST}"}
    # It was a real one: the route it is for takes it.
    assert (await ok(await send(app, authorization, WEIGHT)))["inserted"] == 1


@pytest.mark.parametrize(("method", "path"), MINE, ids=[f"{m} {p}" for m, p in MINE])
async def test_a_user_s_routes_refuse_a_caller_who_is_not_signed_in(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    method: str,
    path: str,
) -> None:
    await new_token(app, alice)
    before = await rows_of(sessionmaker, alice)
    async with client(app) as anonymous:
        response = await anonymous.request(method, path)
    assert response.status_code == 401
    assert response.json() == {"detail": "sign in or send a valid API key"}
    assert response.headers["www-authenticate"] == "Bearer"
    assert await rows_of(sessionmaker, alice) == before
    async with signed_in(app, alice) as api:  # it is the credential that was missing
        assert (await api.request(method, path)).status_code in (200, 201, 204)


# ---------------------------------------------------------------- nothing else opens the ingest

# A value of the header, or what is done to the real token first.
CASES = {
    "no header": "no_credential",
    "an empty header": "no_credential",
    "the word Bearer alone": "no_credential",
    "Bearer and a space": "no_credential",
    "another scheme": "no_credential",
    "a token without Bearer": "no_credential",
    "an API key": "no_credential",
    "an API key after Bearer": "unknown_credential",
    "a session token": "unknown_credential",
    "an import's token": "unknown_credential",  # P9.3: it opens its upload and nothing else
    "unknown": "unknown_credential",
    "replaced": "unknown_credential",
    "removed": "unknown_credential",
    "an account marked deleted": "unknown_credential",
}


@pytest.mark.parametrize(("case", "reason"), CASES.items(), ids=CASES)
async def test_the_ingest_refuses_every_other_credential_with_one_answer(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    case: str,
    reason: str,
) -> None:
    """Before it looks at the body, which is no JSON. Bob's token is there and opens it."""
    bobs = await new_token(app, bob)
    real = await new_token(app, alice)
    token = real.removeprefix("Bearer ")
    headers: dict[str, dict[str, str]] = {
        "no header": {},
        "an empty header": {"Authorization": ""},
        "the word Bearer alone": {"Authorization": "Bearer"},
        "Bearer and a space": {"Authorization": "Bearer "},
        "another scheme": {"Authorization": f"Basic {token}"},
        "a token without Bearer": {"Authorization": token},
        "an API key": {"X-API-Key": API_KEY},
        "an API key after Bearer": {"Authorization": f"Bearer {API_KEY}"},
        "a session token": {"Authorization": f"Bearer {(await login(app, alice))['token']}"},
        "unknown": {"Authorization": UNKNOWN},
    }
    if case == "an import's token":
        headers[case] = {"Authorization": (await open_through_api(app, alice, 1024))[1]}
    if case == "replaced":
        await new_token(app, alice)
    if case == "removed":
        async with signed_in(app, alice) as api:
            assert (await api.delete(TOKEN)).status_code == 204
    if case == "an account marked deleted":  # and the row of its token still there
        async with sessionmaker.begin() as session:
            await session.execute(update(User).where(User.id == alice.id).values(deleted_at=NOW))
    before = [await rows_of(sessionmaker, user) for user in (alice, bob)]
    clock.advance(minutes=1)

    with structlog.testing.capture_logs() as entries:
        async with client(app, **headers.get(case, {"Authorization": real})) as caller:
            response = await caller.post(INGEST, content=b"not JSON")

    assert (response.status_code, response.content) == (401, REFUSED)
    assert response.headers["www-authenticate"] == "Bearer"
    assert [await rows_of(sessionmaker, user) for user in (alice, bob)] == before
    assert entries == [
        {
            "event": "health_ingest_refused",
            "log_level": "warning",
            "reason": reason,
            "status": 401,
        }
    ]
    assert (await ok(await send(app, bobs, WEIGHT)))["inserted"] == 1
