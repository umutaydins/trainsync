"""P9.15, ADR 0040 "Webhook": `POST` and `DELETE /v1/me/hevy/webhook-secret`. A new secret is
answered once, with the URL built from `PUBLIC_API_BASE_URL`; only its SHA-256 is stored; a new
one replaces the one before at once; a removed one stops working; each user changes only their
own; and `/v1/me/hevy` says whether one is set, never what it is."""

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, client, signed_in
from tests.support.hevy_connections import KEY_1, connect_hevy
from tests.support.hevy_webhooks import (
    BODY,
    REFUSED,
    SECRET_PATH,
    deliver,
    new_secret,
    store_secret,
    stored_hash,
    token_of,
)
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.dependencies import get_hevy_client
from trainsync.modules.hevy.models import HevyStatus

PATH = "/v1/me/hevy"
# Unlike the test client's own base (`http://api`): the URL must come from the setting.
PUBLIC_BASE = "https://public.example.test"
# Plainly not a secret of anyone: stored straight into the table where a test needs one in place.
STORED_TOKEN = "fake-webhook-secret-stored-by-the-test-0000"


@pytest.fixture
def hevy_settings(integration_settings: Settings) -> Settings:
    return integration_settings.model_copy(
        update={
            "hevy_enabled": True,
            "hevy_api_base_url": "http://hevy.invalid",
            "public_api_base_url": PUBLIC_BASE,
        }
    )


async def _connect(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    account: Account,
    status: HevyStatus = HevyStatus.ACTIVE,
) -> None:
    await connect_hevy(
        sessionmaker,
        cipher,
        account.id,
        hevy_user_id=f"hevy-{account.id}",
        key=KEY_1,
        status=status,
    )


async def test_post_answers_the_url_and_the_header_once_and_stores_its_hash(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, alice)
    async with signed_in(app, alice) as api:
        before = await api.get(PATH)
        response = await api.post(SECRET_PATH)
        after = await api.get(PATH)
    assert before.json()["webhook_secret_set"] is False
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"url", "authorization"}
    assert body["url"] == f"{PUBLIC_BASE}/webhooks/hevy"
    token = token_of(body["authorization"])
    assert len(token) == 43
    assert response.headers["cache-control"] == "no-store"
    assert await stored_hash(sessionmaker, alice.id) == hashlib.sha256(token.encode()).digest()
    assert after.status_code == 200
    assert after.json()["webhook_secret_set"] is True
    assert token not in after.text
    # The value the answer gave is the one the intake takes.
    delivered = await deliver(app, body["authorization"], BODY)
    assert (delivered.status_code, delivered.json()) == (200, {"status": "queued"})


async def test_delete_removes_it_and_its_value_stops_working(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, alice)
    async with signed_in(app, alice) as api:
        authorization = await new_secret(api)
        first = await api.delete(SECRET_PATH)
        again = await api.delete(SECRET_PATH)  # none set: the same answer
        state = await api.get(PATH)
    assert (first.status_code, first.content) == (204, b"")
    assert (again.status_code, again.content) == (204, b"")
    assert state.json()["webhook_secret_set"] is False
    assert await stored_hash(sessionmaker, alice.id) is None
    refused = await deliver(app, authorization, BODY)
    assert (refused.status_code, refused.content) == (401, REFUSED)


async def test_each_user_changes_only_their_own_secret(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    await _connect(sessionmaker, cipher, alice)
    await _connect(sessionmaker, cipher, bob)
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        bobs = await new_secret(as_bob)
        bobs_hash = await stored_hash(sessionmaker, bob.id)
        alices_first = await new_secret(as_alice)
        alices_second = await new_secret(as_alice)  # a rotation
        assert await stored_hash(sessionmaker, bob.id) == bobs_hash
        assert (await as_alice.delete(SECRET_PATH)).status_code == 204
        assert await stored_hash(sessionmaker, bob.id) == bobs_hash
        assert (await as_bob.get(PATH)).json()["webhook_secret_set"] is True
        assert (await as_alice.get(PATH)).json()["webhook_secret_set"] is False
    assert (await deliver(app, bobs, BODY)).status_code == 200
    for value in (alices_first, alices_second):
        refused = await deliver(app, value, BODY)
        assert (refused.status_code, refused.content) == (401, REFUSED)


async def test_a_new_key_keeps_the_secret_and_the_put_answer_says_so(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    async with signed_in(app, alice) as api:
        assert (await api.put(PATH, json={"api_key": KEY_1})).json()["webhook_secret_set"] is False
        authorization = await new_secret(api)
        again = await api.put(PATH, json={"api_key": KEY_1})
    assert again.status_code == 200, again.text
    assert again.json()["webhook_secret_set"] is True
    assert (await deliver(app, authorization, BODY)).status_code == 200


# ---------------------------------------------------------------- what the routes refuse


@dataclass(frozen=True)
class Refusal:
    """One method in one situation: the answer it must give."""

    method: str
    situation: str
    status: int
    body: dict[str, str] | None


REFUSALS = [
    Refusal("POST", "not_signed_in", 401, None),
    Refusal("DELETE", "not_signed_in", 401, None),
    Refusal("POST", "hevy_off", 404, {"detail": "Not Found"}),
    Refusal("DELETE", "hevy_off", 404, {"detail": "Not Found"}),
    Refusal("POST", "not_connected", 404, {"detail": "hevy_not_connected"}),
    Refusal("DELETE", "not_connected", 404, {"detail": "hevy_not_connected"}),
    # The key row, and with it the secret, went when the disconnect started.
    Refusal("POST", "disconnecting", 409, {"detail": "hevy_disconnecting"}),
    Refusal("DELETE", "disconnecting", 204, None),
]

Send = Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]


def _send(method: str) -> Send:
    async def send(api: httpx.AsyncClient) -> httpx.Response:
        return await api.request(method, SECRET_PATH)

    return send


@pytest.mark.parametrize("refusal", REFUSALS, ids=lambda r: f"{r.method}-{r.situation}")
async def test_the_routes_refuse(
    refusal: Refusal,
    app: FastAPI,
    integration_settings: Settings,
    hevy_client: HevyClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    send = _send(refusal.method)
    connected = refusal.situation != "not_connected"
    disconnecting = refusal.situation == "disconnecting"
    if connected:
        status = HevyStatus.DISCONNECTING if disconnecting else HevyStatus.ACTIVE
        await _connect(sessionmaker, cipher, alice, status)
    if connected and not disconnecting:
        # A secret in place, which the refused request must leave alone.
        await store_secret(sessionmaker, alice.id, STORED_TOKEN)
    before = await stored_hash(sessionmaker, alice.id)

    if refusal.situation == "not_signed_in":
        async with client(app) as anonymous:
            response = await send(anonymous)
    elif refusal.situation == "hevy_off":
        assert integration_settings.hevy_enabled is False
        off = create_app(integration_settings)
        off.dependency_overrides[get_hevy_client] = lambda: hevy_client
        async with LifespanManager(off), signed_in(off, alice) as api:
            response = await send(api)
    else:
        async with signed_in(app, alice) as api:
            response = await send(api)

    assert response.status_code == refusal.status, response.text
    if refusal.body is not None:
        assert response.json() == refusal.body
    if refusal.status == 204:
        assert response.content == b""
    # Nothing was written: the stored secret, or its absence, is as it was.
    assert await stored_hash(sessionmaker, alice.id) == before
