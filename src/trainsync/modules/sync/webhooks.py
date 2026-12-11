"""Processing stored webhook events (`process_webhook_event` job).

Activity create/update events fetch the activity's *current* state from Strava and upsert it.
The event payload is only a trigger, so duplicates and out-of-order delivery converge on the
latest state (ADR 0007). A 404 on fetch means the activity is gone: soft delete. An event of
another source (`webhook_events.source`, P9.15) is never read as a Strava event.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any, Protocol

from arq.worker import func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock
from trainsync.core.jobs import enqueue_new_activity_notification
from trainsync.core.logging import get_logger
from trainsync.core.metrics import HEVY_WEBHOOK_ASPECT, WEBHOOK_EVENTS, webhook_aspect
from trainsync.integrations.strava.budget import Priority
from trainsync.integrations.strava.errors import CircuitOpen, RateLimited, StravaNotFound
from trainsync.integrations.strava.models import StravaActivity
from trainsync.modules.activities.repository import ActivityRepository
from trainsync.modules.strava.repository import AthleteRepository
from trainsync.modules.sync.common import SYNC_MAX_TRIES, retry_after, short_error
from trainsync.modules.sync.context import job_log_context, worker_context
from trainsync.modules.sync.deauthorization import deauthorize
from trainsync.modules.sync.models import WebhookSource, WebhookStatus
from trainsync.modules.sync.webhook_repository import WebhookEventRepository

log = get_logger(__name__)


class ActivityFetcher(Protocol):
    async def get_activity(
        self, athlete_id: int, activity_id: int, *, priority: Priority = "low"
    ) -> StravaActivity: ...


@dataclass(frozen=True, slots=True)
class WebhookDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    strava: ActivityFetcher
    clock: Clock
    # Called with the Strava id after an `activity create` was upserted (P5.6: enqueues the
    # new-activity notification). Only live create events: history imports never call it.
    on_new_activity: Callable[[int], Awaitable[object]] | None = None


@dataclass(frozen=True, slots=True)
class WebhookOutcome:
    """`status` is what happened: processed / ignored / skipped / deferred / failed."""

    status: str
    resume_at: datetime | None = None


async def process_event(deps: WebhookDeps, event_id: int) -> WebhookOutcome:
    async with deps.sessionmaker.begin() as session:
        event = await WebhookEventRepository(session).claim(event_id, deps.clock())
    if event is None:
        return WebhookOutcome("skipped")  # already processed, or another worker has it
    if event.source == WebhookSource.STRAVA:
        outcome = await _process(deps, event_id, event.payload, event.attempts)
        aspect = webhook_aspect(event.payload["object_type"], event.payload["aspect_type"])
    else:
        outcome = await _without_handler(deps, event_id, event.source)
        # The one other source, Hevy, sends one kind of event: a workout id (P9.15).
        aspect = HEVY_WEBHOOK_ASPECT
    WEBHOOK_EVENTS.labels(aspect, outcome.status).inc()
    return outcome


async def _without_handler(deps: WebhookDeps, event_id: int, source: str) -> WebhookOutcome:
    """An event of a source this worker has no handler for: processed, outcome `ignored`. The
    source's own sync still brings what the event named (Hevy's incremental sync, ADR 0040)."""
    await _set(deps, event_id, WebhookStatus.PROCESSED, processed_at=deps.clock())
    log.info("webhook_processed", event_id=event_id, outcome="ignored", source=source)
    return WebhookOutcome("ignored")


async def _process(
    deps: WebhookDeps, event_id: int, payload: dict[str, Any], attempts: int
) -> WebhookOutcome:

    try:
        status = await _apply(deps, payload)
    except (RateLimited, CircuitOpen) as exc:
        resume_at = exc.reset_at if isinstance(exc, RateLimited) else exc.retry_at
        await _set(deps, event_id, WebhookStatus.PENDING)
        log.info("webhook_deferred", event_id=event_id, resume_at=resume_at)
        return WebhookOutcome("deferred", resume_at)
    except asyncio.CancelledError:
        await _set(deps, event_id, WebhookStatus.PENDING)  # worker shutdown: try again later
        raise
    except Exception as exc:
        await _set(deps, event_id, WebhookStatus.FAILED)
        log.warning("webhook_failed", event_id=event_id, attempts=attempts, error=short_error(exc))
        return WebhookOutcome("failed")
    await _set(deps, event_id, WebhookStatus.PROCESSED, processed_at=deps.clock())
    log.info("webhook_processed", event_id=event_id, outcome=status)
    return WebhookOutcome(status)


async def _apply(deps: WebhookDeps, payload: dict[str, Any]) -> str:
    object_type = payload["object_type"]
    aspect = payload["aspect_type"]
    async with deps.sessionmaker() as session:
        athlete = await AthleteRepository(session).by_strava_id(int(payload["owner_id"]))
    if athlete is None:
        log.info("webhook_unknown_owner", owner_id=payload["owner_id"])
        return "ignored"

    if object_type == "athlete":
        if aspect == "update" and str(payload.get("updates", {}).get("authorized")) == "false":
            return await _deauthorize(deps, athlete.id)
        return "ignored"
    if not athlete.active:
        return "ignored"  # deauthorized: nothing of theirs is fetched or stored any more

    activity_id = int(payload["object_id"])
    if aspect == "delete":
        return await _soft_delete(deps, activity_id)
    try:
        activity = await deps.strava.get_activity(athlete.id, activity_id, priority="high")
    except StravaNotFound:
        return await _soft_delete(deps, activity_id)
    async with deps.sessionmaker.begin() as session:
        if not await AthleteRepository(session).is_active_locked(athlete.id):
            return "ignored"
        await ActivityRepository(session).upsert_many(athlete.id, [activity])
    if aspect == "create" and deps.on_new_activity is not None:
        await deps.on_new_activity(activity_id)
    return "upserted"


async def _soft_delete(deps: WebhookDeps, activity_id: int) -> str:
    async with deps.sessionmaker.begin() as session:
        await ActivityRepository(session).soft_delete(activity_id)
    return "deleted"


async def _deauthorize(deps: WebhookDeps, athlete_id: int) -> str:
    async with deps.sessionmaker.begin() as session:
        removed = await deauthorize(session, athlete_id)
    log.info("athlete_deauthorized", athlete_id=athlete_id, activities_removed=removed)
    return "deauthorized"


async def _set(
    deps: WebhookDeps,
    event_id: int,
    status: WebhookStatus,
    *,
    processed_at: datetime | None = None,
) -> None:
    async with deps.sessionmaker.begin() as session:
        await WebhookEventRepository(session).set_status(
            event_id, status, processed_at=processed_at
        )


async def process_webhook_event(ctx: dict[str, Any], event_id: int) -> str:
    with job_log_context(ctx, "process_webhook_event", event_id=event_id):
        wc = worker_context(ctx)
        notify = partial(enqueue_new_activity_notification, wc.redis)
        deps = WebhookDeps(wc.sessionmaker, wc.strava, wc.clock, on_new_activity=notify)
        outcome = await process_event(deps, event_id)
        retry = retry_after(outcome.resume_at, wc.clock())
        if retry is not None:
            raise retry
        return outcome.status


process_webhook_event_job = func(
    process_webhook_event, name="process_webhook_event", max_tries=SYNC_MAX_TRIES
)
