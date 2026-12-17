"""The app on a clock the tests set, and two users: every test of a write has both (ADR 0035)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app

# Unlike the test client's own base (`http://api`): the address must come from the setting.
PUBLIC_BASE = "https://public.example.test"
NOW = datetime(2026, 10, 18, 9, 10, 20, tzinfo=UTC)


@dataclass
class Clock:
    now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **by: float) -> datetime:
        self.now += timedelta(**by)
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def app(integration_settings: Settings, clock: Clock) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings.model_copy(update={"public_api_base_url": PUBLIC_BASE}))
    app.state.clock = clock
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
