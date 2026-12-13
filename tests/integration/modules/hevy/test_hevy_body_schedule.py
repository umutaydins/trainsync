"""P9.16 spec item 2 ("a daily cron"): an hourly cron queues the body read for the `active`
connections of that hour's bucket (`user_id % 24`), so each user's body measurements are read
once a day (plan 1.4)."""

from datetime import UTC, datetime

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
from trainsync.modules.hevy.tasks import schedule_hevy_body

# user id -> status; 100, 124, 148 and 172 fall in hour 4, 101 in hour 5, 112 in hour 16 (and in
# hour 4 of a 12-hour bucket).
CONNECTIONS = {
    100: HevyStatus.ACTIVE,
    124: HevyStatus.INVALID,
    148: HevyStatus.DISCONNECTING,
    172: HevyStatus.ACTIVE,
    101: HevyStatus.ACTIVE,
    112: HevyStatus.ACTIVE,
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


def _at(hour: int) -> datetime:
    return datetime(2026, 12, 10, hour, 23, tzinfo=UTC)


def _body(user_id: int) -> tuple[str, tuple[object, ...], str]:
    return ("hevy_sync_body", (user_id,), f"hevy-body:{user_id}")


async def test_each_active_connection_is_queued_once_a_day(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
) -> None:
    await _users_with_connections(sessionmaker, cipher)
    queue = app.state.job_queue

    def ctx(hour: int, *, enabled: bool = True) -> dict[str, object]:
        return job_ctx(
            sessionmaker,
            cipher,
            hevy_client,
            "cron:schedule_hevy_body",
            queue=queue,
            clock=lambda: _at(hour),
            enabled=enabled,
        )

    assert await schedule_hevy_body(ctx(4, enabled=False)) == 0
    assert await queued(app) == []

    with structlog.testing.capture_logs() as entries:
        assert await schedule_hevy_body(ctx(4)) == 2
    assert sorted(await queued(app)) == [_body(100), _body(172)]
    (line,) = [e for e in entries if e["event"] == "hevy_body_scheduled"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "hour": 4,
        "users": 2,
    }
    assert await schedule_hevy_body(ctx(4)) == 0  # again within the hour: nothing new

    assert await schedule_hevy_body(ctx(5)) == 1
    assert await schedule_hevy_body(ctx(16)) == 1
    assert sorted(await queued(app)) == [_body(100), _body(101), _body(112), _body(172)]


def test_the_worker_runs_the_cron_hourly_at_minute_23() -> None:
    (cron_job,) = [c for c in WorkerSettings.cron_jobs if c.name == "schedule_hevy_body"]
    assert cron_job.coroutine is schedule_hevy_body
    assert cron_job.minute == {23}
    assert cron_job.run_at_startup is False
