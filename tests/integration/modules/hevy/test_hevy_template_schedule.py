"""P9.13 spec, item 2 ("once a day"), Q9: an hourly cron queues the template sync for the `active`
connections of that hour's bucket (`user_id % 24`), so each user is synced once a day."""

from datetime import UTC, datetime

from fastapi import FastAPI
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.hevy_connections import connect_hevy, queued
from tests.support.hevy_links import job_ctx
from trainsync.core.crypto import TokenCipher
from trainsync.core.security import UNUSABLE_HASH
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.auth.models import User
from trainsync.modules.hevy.models import HevyStatus
from trainsync.modules.hevy.tasks import schedule_hevy_templates

# user id -> status; 100, 124, 148 and 172 fall in hour 4, 101 in hour 5.
CONNECTIONS = {
    100: HevyStatus.ACTIVE,
    124: HevyStatus.INVALID,
    148: HevyStatus.DISCONNECTING,
    172: HevyStatus.ACTIVE,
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


def _at(hour: int) -> datetime:
    return datetime(2026, 12, 10, hour, 41, tzinfo=UTC)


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
            "cron:schedule_hevy_templates",
            queue=queue,
            clock=lambda: _at(hour),
            enabled=enabled,
        )

    assert await schedule_hevy_templates(ctx(4, enabled=False)) == 0
    assert await queued(app) == []

    assert await schedule_hevy_templates(ctx(4)) == 2
    assert sorted(await queued(app)) == [
        ("hevy_sync_templates", (100,), "hevy-templates:100"),
        ("hevy_sync_templates", (172,), "hevy-templates:172"),
    ]
    assert await schedule_hevy_templates(ctx(4)) == 0  # again within the hour: nothing new

    assert await schedule_hevy_templates(ctx(5)) == 1
    assert ("hevy_sync_templates", (101,), "hevy-templates:101") in await queued(app)
    assert len(await queued(app)) == 3
