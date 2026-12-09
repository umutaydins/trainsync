"""P9.12, ADR 0040: `HevyAccess`, the one way a job calls Hevy for a user. A key Hevy refuses
marks that user's connection `invalid` and pauses only that user; a new key resumes it."""

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, signed_in
from tests.support.hevy_connections import (
    KEY_1,
    KEY_2,
    connect_hevy,
    connection_of,
    hevy_requests,
)
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyUnauthorized
from trainsync.integrations.hevy.models import UserInfo
from trainsync.modules.hevy.access import HevyAccess, HevyPausedError
from trainsync.modules.hevy.models import HevyApiKey, HevyStatus

PATH = "/v1/me/hevy"


@pytest.fixture
def access(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, hevy_client: HevyClient
) -> HevyAccess:
    return HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)


async def _who(hevy: HevyClient, key: SecretStr) -> UserInfo:
    return await hevy.user_info(key)


async def _rotate(fake_hevy_client: httpx.AsyncClient, account: int) -> str:
    response = await fake_hevy_client.post("/_control/keys/rotate", json={"account": account})
    assert response.status_code == 200, response.text
    key: str = response.json()["key"]
    return key


async def _connect_both(app: FastAPI, alice: Account, bob: Account) -> None:
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        assert (await as_alice.put(PATH, json={"api_key": KEY_1})).status_code == 201
        assert (await as_bob.put(PATH, json={"api_key": KEY_2})).status_code == 201


async def test_a_revoked_key_marks_the_connection_invalid(
    app: FastAPI,
    access: HevyAccess,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    await _connect_both(app, alice, bob)
    await _rotate(fake_hevy_client, 1)  # alice's user revokes the key on Hevy's site
    with pytest.raises(HevyPausedError):
        await access.call(alice.id, _who)
    mine = await connection_of(sessionmaker, alice.id)
    theirs = await connection_of(sessionmaker, bob.id)
    assert mine is not None
    assert theirs is not None
    assert (mine.status, mine.last_error) == ("invalid", "invalid_key")
    assert (theirs.status, theirs.last_error) == ("active", None)


async def test_an_invalid_connection_makes_no_request_and_other_users_go_on(
    app: FastAPI,
    access: HevyAccess,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    await _connect_both(app, alice, bob)
    await _rotate(fake_hevy_client, 1)
    with pytest.raises(HevyPausedError):
        await access.call(alice.id, _who)
    before = await hevy_requests(fake_hevy_client)
    with pytest.raises(HevyPausedError):
        await access.call(alice.id, _who)
    assert await hevy_requests(fake_hevy_client) == before
    theirs = await access.call(bob.id, _who)
    assert theirs.id == fake_hevy.account_number(2).id


async def test_saving_a_new_key_makes_the_connection_active_again(
    app: FastAPI,
    access: HevyAccess,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    await _connect_both(app, alice, bob)
    new_key = await _rotate(fake_hevy_client, 1)
    with pytest.raises(HevyPausedError):
        await access.call(alice.id, _who)
    async with signed_in(app, alice) as api:
        saved = await api.put(PATH, json={"api_key": new_key})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["status"], saved.json()["last_error"]) == ("active", None)
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert (connection.status, connection.last_error) == ("active", None)
    mine = await access.call(alice.id, _who)
    assert mine.id == fake_hevy.account_number(1).id


@pytest.mark.parametrize("state", ["no connection", "disconnecting", "invalid"])
async def test_no_call_without_an_active_connection(
    state: str,
    access: HevyAccess,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    if state != "no connection":
        # The key is one Hevy still takes: only the status may stop the call.
        await connect_hevy(
            sessionmaker,
            cipher,
            alice.id,
            hevy_user_id=fake_hevy.account_number(1).id,
            key=KEY_1,
            status=HevyStatus(state),
        )
    with pytest.raises(HevyPausedError):
        await access.call(alice.id, _who)
    assert await hevy_requests(fake_hevy_client) == 0


async def test_a_key_saved_during_the_failing_call_stays_active(
    access: HevyAccess,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )

    async def refused_after_a_new_key_was_saved(hevy: HevyClient, key: SecretStr) -> None:
        async with sessionmaker.begin() as session:
            await session.execute(
                update(HevyApiKey)
                .where(HevyApiKey.user_id == alice.id)
                .values(api_key_enc=cipher.encrypt(KEY_1))
            )
        raise HevyUnauthorized("GET /v1/user/info: hevy refused the api key")

    with pytest.raises(HevyPausedError):
        await access.call(alice.id, refused_after_a_new_key_was_saved)
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert (connection.status, connection.last_error) == ("active", None)


async def test_no_call_while_hevy_is_off(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    off = HevyAccess(sessionmaker, cipher, hevy_client, enabled=False)
    with pytest.raises(HevyPausedError):
        await off.call(alice.id, _who)
    assert await hevy_requests(fake_hevy_client) == 0
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.status == "active"
