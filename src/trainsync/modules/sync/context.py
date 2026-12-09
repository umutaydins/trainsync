"""Typed access to the per-worker resources that `trainsync.entrypoints.worker.settings.startup`
puts into arq's ctx."""

from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, Protocol

from arq.connections import ArqRedis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock, Sleep

# Moved to `core.logging` for jobs outside this module (P9.12); still importable from here.
from trainsync.core.logging import job_log_context as job_log_context
from trainsync.core.settings import Settings
from trainsync.integrations.strava.budget import Budget, Priority
from trainsync.integrations.strava.client import StravaClient
from trainsync.integrations.strava.models import StravaActivity
from trainsync.modules.strava.tokens import TokenManager

CTX_KEY = "trainsync"


class ActivitySource(Protocol):
    async def list_activities(
        self,
        athlete_id: int,
        *,
        before: int | None = None,
        after: int | None = None,
        page: int = 1,
        per_page: int = 200,
        priority: Priority = "low",
    ) -> list[StravaActivity]: ...


@dataclass(frozen=True, slots=True)
class SyncDeps:
    """What a sync job needs; jobs get it from the worker, tests build it from stubs."""

    sessionmaker: async_sessionmaker[AsyncSession]
    strava: ActivitySource
    budget: Budget
    clock: Clock
    # Fair sync (ADR 0037): a backfill yields after this many pages; None = never yields.
    backfill_pages_per_job: int | None = None


@dataclass(frozen=True, slots=True)
class WorkerContext:
    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    redis: ArqRedis
    strava: StravaClient
    tokens: TokenManager
    budget: Budget
    clock: Clock
    sleep: Sleep
    exit_stack: AsyncExitStack

    def sync_deps(self) -> SyncDeps:
        return SyncDeps(
            self.sessionmaker,
            self.strava,
            self.budget,
            self.clock,
            self.settings.backfill_pages_per_job,
        )


def worker_context(ctx: dict[str, Any]) -> WorkerContext:
    context: WorkerContext = ctx[CTX_KEY]
    return context
