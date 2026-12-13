"""Hevy connections written straight into the tables, a user's Hevy rows, the jobs in the queue
and the requests fake_hevy has answered."""

import httpx
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue
from trainsync.modules.hevy.models import HevyApiKey, HevyConnection, HevyStatus

# The seeded keys of fake_hevy's first two accounts.
KEY_1 = "fake-hevy-key-1"
KEY_2 = "fake-hevy-key-2"


async def queued(app: FastAPI) -> list[tuple[str, tuple[object, ...], str]]:
    """(function, args, job id) of every queued job."""
    queue: ArqJobQueue = app.state.job_queue
    return [(j.function, tuple(j.args), j.job_id or "") for j in await queue.pool.queued_jobs()]


async def hevy_requests(fake_hevy_client: httpx.AsyncClient) -> int:
    """Every `/v1` request fake_hevy has answered."""
    total: int = (await fake_hevy_client.get("/_control/stats")).json()["total"]
    return total


async def connect_hevy(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    user_id: int,
    *,
    hevy_user_id: str,
    key: str,
    status: HevyStatus = HevyStatus.ACTIVE,
) -> bytes:
    """A connection and its encrypted key (none while `disconnecting`); returns the ciphertext."""
    ciphertext = cipher.encrypt(key)
    async with sessionmaker.begin() as session:
        session.add(
            HevyConnection(
                user_id=user_id,
                hevy_user_id=hevy_user_id,
                username=f"lifter_{user_id}",
                status=status.value,
            )
        )
        # The models have no relationship, so the flush would not order the two inserts by
        # their foreign key: the connection goes in first.
        await session.flush()
        if status is not HevyStatus.DISCONNECTING:
            session.add(HevyApiKey(user_id=user_id, api_key_enc=ciphertext))
    return ciphertext


async def hevy_rows(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> tuple[int, int]:
    """(connections, keys) of the user."""
    async with sessionmaker() as session:
        connections = await session.scalar(
            select(func.count())
            .select_from(HevyConnection)
            .where(HevyConnection.user_id == user_id)
        )
        keys = await session.scalar(
            select(func.count()).select_from(HevyApiKey).where(HevyApiKey.user_id == user_id)
        )
    return int(connections or 0), int(keys or 0)


async def connection_of(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> HevyConnection | None:
    async with sessionmaker() as session:
        found: HevyConnection | None = await session.get(HevyConnection, user_id)
        return found


async def key_of(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> bytes | None:
    async with sessionmaker() as session:
        found: bytes | None = await session.scalar(
            select(HevyApiKey.api_key_enc).where(HevyApiKey.user_id == user_id)
        )
        return found
