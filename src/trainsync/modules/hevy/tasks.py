"""Hevy worker jobs and what they need from the worker (ADR 0040).

The worker's `startup` puts a `HevyDeps` under `HEVY_CTX_KEY` in arq's ctx; this module cannot
import `modules/sync`, where the Strava jobs' context lives.
"""

from dataclasses import dataclass
from typing import Any

from arq.worker import func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.logging import get_logger, job_log_context
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.repository import HevyConnectionRepository

log = get_logger(__name__)

HEVY_CTX_KEY = "trainsync_hevy"


@dataclass(frozen=True, slots=True)
class HevyDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    access: HevyAccess


def hevy_deps(ctx: dict[str, Any]) -> HevyDeps:
    deps: HevyDeps = ctx[HEVY_CTX_KEY]
    return deps


async def hevy_disconnect(ctx: dict[str, Any], user_id: int) -> str:
    """Delete the user's Hevy rows and the connection after `DELETE /v1/me/hevy` (ADR 0040,
    "Leaving").

    It calls nothing at Hevy, so it runs also while `HEVY_ENABLED` is false. Outcome: removed /
    nothing_to_do (no connection that is `disconnecting`: done already, or connected again)."""
    with job_log_context(ctx, "hevy_disconnect", user_id=user_id):
        async with hevy_deps(ctx).sessionmaker.begin() as session:
            removed = await HevyConnectionRepository(session, user_id).finish_disconnect()
        log.info("hevy_disconnected", user_id=user_id, removed=removed)
        return "removed" if removed else "nothing_to_do"


# No kept result: arq refuses a job id while its result is kept, and a user who connects and
# disconnects again within the hour needs this job again.
hevy_disconnect_job = func(hevy_disconnect, name="hevy_disconnect", max_tries=3, keep_result=0)
