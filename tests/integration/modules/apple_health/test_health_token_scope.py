"""P9.2, ADR 0049: nobody reaches a route of Apple Health without a credential, and the ingest
knows one kind of credential alone: a bearer token, never an API key."""

from collections.abc import AsyncIterator

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import API_KEY, client, create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app

# The routes of a signed-in user.
MINE = [
    ("GET", "/v1/me/apple-health"),
    ("POST", "/v1/me/apple-health/token"),
    ("DELETE", "/v1/me/apple-health/token"),
    ("GET", "/v1/body/daily-totals?kind=steps"),
]
INGEST = "/v1/health/ingest"
REFUSED = (
    "This is not a valid trainsync health token. The Authorization header must hold the word "
    "Bearer, one space and the token. If the token was replaced or removed, put in a new one."
)
NO_BEARER_TOKEN: dict[str, dict[str, str]] = {
    "no header": {},
    "an empty header": {"Authorization": ""},
    "the word Bearer alone": {"Authorization": "Bearer"},
    "Bearer and a space": {"Authorization": "Bearer "},
    "another scheme": {"Authorization": "Basic dXNlcjpwYXNz"},
    "a token without Bearer": {"Authorization": "a" * 43},
    "an API key": {"X-API-Key": API_KEY},
}


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    async with LifespanManager(app):
        yield app


@pytest.mark.parametrize(("method", "path"), MINE, ids=[f"{m} {p}" for m, p in MINE])
async def test_a_user_s_routes_refuse_a_caller_who_is_not_signed_in(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    method: str,
    path: str,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    async with client(app) as anonymous:
        response = await anonymous.request(method, path)
    assert (response.status_code, response.json()) == (
        401,
        {"detail": "sign in or send a valid API key"},
    )
    assert response.headers["www-authenticate"] == "Bearer"
    async with signed_in(app, alice) as api:  # it is the credential that was missing
        assert (await api.request(method, path)).status_code != 401


@pytest.mark.parametrize("headers", NO_BEARER_TOKEN.values(), ids=NO_BEARER_TOKEN)
async def test_the_ingest_refuses_a_caller_without_a_bearer_token(
    app: FastAPI, headers: dict[str, str]
) -> None:
    """Before it looks at the body, which is no JSON here."""
    async with client(app, **headers) as caller:
        response = await caller.post(INGEST, content=b"not JSON")
    assert (response.status_code, response.json()) == (401, {"detail": REFUSED})
    assert response.headers["www-authenticate"] == "Bearer"
