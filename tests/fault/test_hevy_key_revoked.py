"""Failure mode: the user's Hevy key is revoked mid-import (P9.14 spec item 10; ADR 0040,
"Connection").

The user makes a new key on Hevy's site while the first import runs; the stored key stops working.
The import stops at the 401 without another request and keeps the pages it applied, the connection
is marked `invalid` (`last_error` `invalid_key`), and every later run calls nothing. Once the user
saves the new key, the import is queued again and goes on after the stored page.

fake_hevy, the API and the jobs share one fake clock; the jobs are called as the worker calls
them."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import EPOCH, FakeHevyState
from fake_strava.clock import FakeClock
from tests.conftest import FAKE_HEVY_BASE_URL
from tests.fault.helpers import EVENTS, hevy_calls, job_outcome
from tests.support.accounts import create_user, signed_in
from tests.support.hevy import fake_backed_client
from tests.support.hevy_connections import KEY_1, connect_hevy, connection_of, queued
from tests.support.hevy_links import job_ctx
from tests.support.hevy_workouts import rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import hevy_backfill_job_id
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.dependencies import get_hevy_client
from trainsync.modules.hevy.models import HevyStatus
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync_templates

PAGES = 5  # fake_hevy's 40 workouts and one deleted workout: 41 events, 10 a page


@pytest.fixture
def sent() -> list[httpx.Request]:
    return []


@pytest.fixture
async def hevy(
    fake_hevy_app: FastAPI,
    hevy_settings: Settings,
    sent: list[httpx.Request],
    fake_clock: FakeClock,
) -> AsyncIterator[HevyClient]:
    """The fake-backed client of the API and the jobs, recording every request it sends."""

    async def record(request: httpx.Request) -> None:
        sent.append(request)

    transport = httpx.ASGITransport(app=fake_hevy_app)
    async with httpx.AsyncClient(
        transport=transport, base_url=FAKE_HEVY_BASE_URL, event_hooks={"request": [record]}
    ) as http:
        yield fake_backed_client(http, hevy_settings, clock=fake_clock.now)


@pytest.fixture
async def app(hevy_settings: Settings, hevy: HevyClient) -> AsyncIterator[FastAPI]:
    app = create_app(hevy_settings)
    app.dependency_overrides[get_hevy_client] = lambda: hevy
    async with LifespanManager(app):
        yield app


class _RevokedBeforeTheThirdCall(HevyAccess):
    """Calls Hevy through `inner`; before the third call the user makes a new key for the
    account on Hevy's site, and the stored key stops working."""

    def __init__(self, inner: HevyAccess, fake: httpx.AsyncClient) -> None:
        self.inner = inner
        self.fake = fake
        self.calls = 0
        self.new_key: str | None = None

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        self.calls += 1
        if self.calls == 3:
            rotated = await self.fake.post("/_control/keys/rotate", json={"account": 1})
            assert rotated.status_code == 200, rotated.text
            self.new_key = rotated.json()["key"]
        return await self.inner.call(user_id, request)


def _event_pages(sent: list[httpx.Request]) -> list[int]:
    return [int(r.url.params["page"]) for r in sent if r.url.path == "/v1/workouts/events"]


async def test_a_key_revoked_mid_import_stops_the_import_and_marks_the_connection(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy: HevyClient,
    sent: list[httpx.Request],
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    account = fake_hevy.account_number(1)
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id=account.id, key=KEY_1)

    def ctx(job: str, **kwargs: Any) -> dict[str, Any]:
        return job_ctx(
            sessionmaker, cipher, hevy, f"{job}:{alice.id}", clock=fake_clock.now, **kwargs
        )

    assert await hevy_sync_templates(ctx("hevy-templates"), alice.id) == "synced"
    sent.clear()

    revoking = _RevokedBeforeTheThirdCall(
        HevyAccess(sessionmaker, cipher, hevy, enabled=True), fake_hevy_client
    )
    with structlog.testing.capture_logs() as entries:
        outcome = await job_outcome(hevy_backfill(ctx("hevy-backfill", access=revoking), alice.id))
    assert outcome == "paused"

    # Hevy refused the stored key at the third page; nothing was asked after it.
    assert _event_pages(sent) == [1, 2, 3]
    assert (hevy_calls(fake_hevy, EVENTS, "200"), hevy_calls(fake_hevy, EVENTS, "401")) == (2, 1)
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert (connection.status, connection.last_error) == (HevyStatus.INVALID, "invalid_key")
    # The two pages applied stay, and the import has not finished.
    assert connection.backfill_cursor == {"page": 2, "page_count": PAGES}
    assert connection.backfill_finished_at is None
    applied = {
        r["hevy_workout_id"] for r in (await rows_of(sessionmaker, alice.id))["hevy_workouts"]
    }
    read = fake_hevy.events(account, EPOCH)[:20]
    assert applied == {event["workout"]["id"] for event in read if event["type"] == "updated"}
    (rejected,) = [e for e in entries if e["event"] == "hevy_key_rejected"]
    assert (rejected["log_level"], rejected["user_id"]) == ("warning", alice.id)
    (paused,) = [e for e in entries if e["event"] == "hevy_workouts_paused"]
    assert (paused["user_id"], paused["kind"]) == (alice.id, "backfill")

    # A later run of the job (the next sync queues it) calls nothing with the refused key.
    assert await job_outcome(hevy_backfill(ctx("hevy-backfill"), alice.id)) == "paused"
    assert len(sent) == 3

    # The user saves the new key: the connection is active again and the import is queued.
    assert revoking.new_key is not None
    async with signed_in(app, alice) as api:
        saved = await api.put("/v1/me/hevy", json={"api_key": revoking.new_key})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["status"], saved.json()["last_error"]) == ("active", None)
    job = ("hevy_backfill", (alice.id,), hevy_backfill_job_id(alice.id))
    assert job in await queued(app)

    # The queued import goes on after the stored page.
    sent.clear()
    assert await job_outcome(hevy_backfill(ctx("hevy-backfill"), alice.id)) == "finished"
    assert _event_pages(sent) == list(range(3, PAGES + 1))
    assert len((await rows_of(sessionmaker, alice.id))["hevy_workouts"]) == len(account.workouts)
