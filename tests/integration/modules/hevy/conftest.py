"""The API with Hevy on, its Hevy client talking to the in-process fake_hevy, and two users."""

from collections.abc import AsyncIterator

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user
from tests.support.hevy import fake_backed_client
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.dependencies import get_hevy_client


@pytest.fixture
def hevy_settings(integration_settings: Settings) -> Settings:
    # Never the real Hevy: the lifespan's own client points nowhere, tests use the fake.
    return integration_settings.model_copy(
        update={"hevy_enabled": True, "hevy_api_base_url": "http://hevy.invalid"}
    )


@pytest.fixture
def hevy_client(fake_hevy_client: httpx.AsyncClient, hevy_settings: Settings) -> HevyClient:
    return fake_backed_client(fake_hevy_client, hevy_settings)


@pytest.fixture
async def app(hevy_settings: Settings, hevy_client: HevyClient) -> AsyncIterator[FastAPI]:
    app = create_app(hevy_settings)
    app.dependency_overrides[get_hevy_client] = lambda: hevy_client
    async with LifespanManager(app):
        yield app


@pytest.fixture
def cipher(hevy_settings: Settings) -> TokenCipher:
    return TokenCipher.from_settings(hevy_settings)


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com")
