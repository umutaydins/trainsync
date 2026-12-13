"""Typed access to the per-worker resources that `trainsync.entrypoints.worker.settings.startup`
puts into arq's ctx."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any, Protocol

from arq.connections import ArqRedis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock, Sleep
from trainsync.core.jobs import enqueue_hevy_activity_match

# Moved to `core.logging` for jobs outside this module (P9.12); still importable from here.
from trainsync.core.logging import job_log_context as job_log_context
from trainsync.core.settings import Settings
from trainsync.integrations.strava.budget import Budget, Priority
from trainsync.integrations.strava.client import StravaClient
from trainsync.integrations.strava.models import StravaActivity
from trainsync.modules.strava.tokens import TokenManager

CTX_KEY = "trainsync"

# Called with the user and the Strava ids of the strength activities (`STRENGTH_SPORT_TYPES`) of
# an upsert, after its commit: the worker queues `hevy_match_activities` by name (P9.15 spec item
# 7), so `sync` imports nothing of `hevy`.
StrengthUpserted = Callable[[int, Sequence[int]], Awaitable[object]]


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


class SourceHandler(Protocol):
    """Processes a stored webhook event of a source other than Strava (P9.15; ADR 0040,
    "Webhook"), in plain types, so that `sync` imports no module of that source: in, the event's
    payload and when the intake stored it; out, the outcome and, for `deferred`, when to try
    again. An exception fails the event, and the retry cron of ADR 0008 tries it again. The
    worker's composition root puts one per source into `WorkerContext.webhook_handlers`."""

    async def __call__(
        self, payload: Mapping[str, object], received_at: datetime
    ) -> tuple[str, datetime | None]: ...


@dataclass(frozen=True, slots=True)
class SyncDeps:
    """What a sync job needs; jobs get it from the worker, tests build it from stubs."""

    sessionmaker: async_sessionmaker[AsyncSession]
    strava: ActivitySource
    budget: Budget
    clock: Clock
    # Fair sync (ADR 0037): a backfill yields after this many pages; None = never yields.
    backfill_pages_per_job: int | None = None
    on_strength_upserted: StrengthUpserted | None = None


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
    # By `webhook_events.source`: the handler of each source other than Strava (P9.15).
    webhook_handlers: Mapping[str, SourceHandler] = field(default_factory=dict)

    def sync_deps(self) -> SyncDeps:
        return SyncDeps(
            self.sessionmaker,
            self.strava,
            self.budget,
            self.clock,
            self.settings.backfill_pages_per_job,
            on_strength_upserted=partial(enqueue_hevy_activity_match, self.redis),
        )


def worker_context(ctx: dict[str, Any]) -> WorkerContext:
    context: WorkerContext = ctx[CTX_KEY]
    return context
