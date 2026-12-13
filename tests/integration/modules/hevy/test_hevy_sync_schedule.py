"""P9.14 spec item 5 ("cron every `HEVY_SYNC_INTERVAL_MINUTES` at a minute offset derived from the
user id"): a cron that runs every minute queues the incremental sync of the `active` connections in
that minute's slot, `user_id % interval` against the minutes since the epoch, so each connected
user is synced once per interval, spread over it (ADR 0037)."""

from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import FastAPI
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.hevy_connections import connect_hevy, queued
from tests.support.hevy_links import job_ctx
from trainsync.core.crypto import TokenCipher
from trainsync.core.security import UNUSABLE_HASH
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.auth.models import User
from trainsync.modules.hevy.models import HevyStatus
from trainsync.modules.hevy.tasks import schedule_hevy_sync

# user id -> status. With the default interval of 15 minutes, 100, 115, 130, 145 and 160 fall in
# slot 10 and 101 in slot 11; with an interval of 90 minutes, 160 falls in slot 70 and 100 in 10.
CONNECTIONS = {
    100: HevyStatus.ACTIVE,
    115: HevyStatus.ACTIVE,
    130: HevyStatus.INVALID,
    145: HevyStatus.DISCONNECTING,
    160: HevyStatus.ACTIVE,
    101: HevyStatus.ACTIVE,
}


async def _users_with_connections(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher
) -> None:
    async with sessionmaker.begin() as session:
        for user_id in CONNECTIONS:
            await session.execute(
                insert(User).values(
                    id=user_id,
                    email=f"user-{user_id}@example.com",
                    password_hash=UNUSABLE_HASH,
                    display_name=f"user {user_id}",
                    timezone="UTC",
                )
            )
    for user_id, status in CONNECTIONS.items():
        await connect_hevy(
            sessionmaker, cipher, user_id, hevy_user_id=f"h-{user_id}", key="k", status=status
        )


def _at(minute: int) -> datetime:
    """A minute of 2026-12-10 after 04:00 UTC. 04:10 is slot 10 of an interval of 15 minutes and
    slot 70 of an interval of 90, counted in minutes since the epoch."""
    return datetime(2026, 12, 10, 4, minute, tzinfo=UTC)


def _sync(user_id: int) -> tuple[str, tuple[object, ...], str]:
    return ("hevy_sync", (user_id,), f"hevy-sync:{user_id}")


async def test_each_active_connection_is_queued_once_per_interval(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
) -> None:
    await _users_with_connections(sessionmaker, cipher)

    def ctx(minute: int, *, enabled: bool = True) -> dict[str, Any]:
        return job_ctx(
            sessionmaker,
            cipher,
            hevy_client,
            "cron:schedule_hevy_sync",
            queue=app.state.job_queue,
            clock=lambda: _at(minute),
            enabled=enabled,
        )

    assert await schedule_hevy_sync(ctx(10, enabled=False)) == 0
    assert await queued(app) == []

    with structlog.testing.capture_logs() as entries:
        assert await schedule_hevy_sync(ctx(10)) == 3
    # Not the `invalid` connection, nor the one being removed, nor the next slot's.
    assert sorted(await queued(app)) == [_sync(100), _sync(115), _sync(160)]
    (line,) = [e for e in entries if e["event"] == "hevy_sync_scheduled"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "slot": 10,
        "users": 3,
    }
    # Again in the same minute: their syncs are still queued, so nothing new.
    assert await schedule_hevy_sync(ctx(10)) == 0

    assert await schedule_hevy_sync(ctx(11)) == 1
    assert sorted(await queued(app)) == [_sync(100), _sync(101), _sync(115), _sync(160)]

    # A minute with no connection due: nothing, and no line, since the cron runs every minute.
    with structlog.testing.capture_logs() as entries:
        assert await schedule_hevy_sync(ctx(12)) == 0
    assert [e for e in entries if e["event"] == "hevy_sync_scheduled"] == []


async def test_the_slot_counts_minutes_since_the_epoch(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
) -> None:
    """An interval that does not divide an hour still syncs every user once per interval: the
    minute of the hour would never reach slot 70 of 90."""
    await _users_with_connections(sessionmaker, cipher)
    ctx = job_ctx(
        sessionmaker,
        cipher,
        hevy_client,
        "cron:schedule_hevy_sync",
        queue=app.state.job_queue,
        clock=lambda: _at(10),
        sync_interval_minutes=90,
    )

    assert await schedule_hevy_sync(ctx) == 1
    assert await queued(app) == [_sync(160)]


def test_the_worker_runs_the_cron_every_minute() -> None:
    (cron_job,) = [c for c in WorkerSettings.cron_jobs if c.name == "schedule_hevy_sync"]
    assert cron_job.coroutine is schedule_hevy_sync
    assert cron_job.minute == set(range(60))
    assert cron_job.run_at_startup is False
