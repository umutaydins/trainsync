"""Processing stored webhook events (`process_webhook_event` job).

Activity create/update events fetch the activity's *current* state from Strava and upsert it.
The event payload is only a trigger, so duplicates and out-of-order delivery converge on the
latest state (ADR 0007). A 404 on fetch means the activity is gone: soft delete. An event of
another source (`webhook_events.source`, P9.15) is never read as a Strava event: it goes to the
handler the worker injects for its source (ADR 0040, "Webhook"), and an event of a source
without one is `ignored`. Either way the claim, the status, the metric, the log lines and the
retries of ADR 0008 stay here.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any, Protocol

from arq.worker import func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock
from trainsync.core.jobs import enqueue_hevy_activity_match, enqueue_new_activity_notification
from trainsync.core.logging import get_logger
from trainsync.core.metrics import HEVY_WEBHOOK_ASPECT, WEBHOOK_EVENTS, webhook_aspect
from trainsync.integrations.strava.budget import Priority
from trainsync.integrations.strava.errors import CircuitOpen, RateLimited, StravaNotFound
from trainsync.integrations.strava.models import StravaActivity
from trainsync.modules.activities.models import STRENGTH_SPORT_TYPES
from trainsync.modules.activities.repository import ActivityRepository
from trainsync.modules.strava.repository import AthleteRepository
from trainsync.modules.sync.common import SYNC_MAX_TRIES, retry_after
from trainsync.modules.sync.context import (
    SourceHandler,
    StrengthUpserted,
    job_log_context,
    worker_context,
)
from trainsync.modules.sync.deauthorization import deauthorize
from trainsync.modules.sync.models import WebhookSource, WebhookStatus
from trainsync.modules.sync.webhook_repository import WebhookEventRepository

log = get_logger(__name__)

# The outcome of a step that Strava or a source's handler cannot serve now: the event goes back
# to `pending`, and arq tries the job again at the time the step gave.
DEFERRED = "deferred"
# What a step answers: the outcome, and for `DEFERRED` when to try again.
Step = Callable[[], Awaitable[tuple[str, datetime | None]]]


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
    # Called after an upsert of a strength activity, create or update (P9.15).
    on_strength_upserted: StrengthUpserted | None = None
    # By `webhook_events.source`: the handler of each source other than Strava (P9.15).
    handlers: Mapping[str, SourceHandler] = field(default_factory=dict)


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
        step: Step = partial(_strava, deps, event.payload)
        aspect = webhook_aspect(event.payload["object_type"], event.payload["aspect_type"])
    else:
        step = partial(_handled, deps.handlers.get(event.source), event.payload, event.received_at)
        # The one other source, Hevy, sends one kind of event: a workout id (P9.15).
        aspect = HEVY_WEBHOOK_ASPECT
    outcome = await _process(deps, event_id, event.source, event.attempts, step)
    WEBHOOK_EVENTS.labels(aspect, outcome.status).inc()
    return outcome


async def _process(
    deps: WebhookDeps, event_id: int, source: str, attempts: int, step: Step
) -> WebhookOutcome:
    try:
        status, resume_at = await step()
    except asyncio.CancelledError:
        await _set(deps, event_id, WebhookStatus.PENDING)  # worker shutdown: try again later
        raise
    except Exception as exc:
        await _set(deps, event_id, WebhookStatus.FAILED)
        # A database error's text holds the statement's parameters (an activity's name, a
        # workout's notes): the line names the error's type only (design rules, "Logs"; A31).
        error = type(exc).__name__
        log.warning(
            "webhook_failed", event_id=event_id, source=source, attempts=attempts, error=error
        )
        return WebhookOutcome("failed")
    if status == DEFERRED:
        await _set(deps, event_id, WebhookStatus.PENDING)
        log.info("webhook_deferred", event_id=event_id, source=source, resume_at=resume_at)
        return WebhookOutcome(DEFERRED, resume_at)
    await _set(deps, event_id, WebhookStatus.PROCESSED, processed_at=deps.clock())
    log.info("webhook_processed", event_id=event_id, outcome=status, source=source)
    return WebhookOutcome(status)


async def _handled(
    handler: SourceHandler | None, payload: dict[str, Any], received_at: datetime
) -> tuple[str, datetime | None]:
    """An event of a source other than Strava, through its handler. Without one, `ignored`:
    the source's own sync still brings what the event named (Hevy's incremental sync, ADR
    0040)."""
    if handler is None:
        return "ignored", None
    return await handler(payload, received_at)


async def _strava(deps: WebhookDeps, payload: dict[str, Any]) -> tuple[str, datetime | None]:
    try:
        return await _apply(deps, payload), None
    except RateLimited as exc:
        return DEFERRED, exc.reset_at
    except CircuitOpen as exc:
        return DEFERRED, exc.retry_at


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
    if activity.sport_type in STRENGTH_SPORT_TYPES and deps.on_strength_upserted is not None:
        await deps.on_strength_upserted(athlete.user_id, [activity_id])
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
        deps = WebhookDeps(
            wc.sessionmaker,
            wc.strava,
            wc.clock,
            on_new_activity=notify,
            on_strength_upserted=partial(enqueue_hevy_activity_match, wc.redis),
            handlers=wc.webhook_handlers,
        )
        outcome = await process_event(deps, event_id)
        retry = retry_after(outcome.resume_at, wc.clock())
        if retry is not None:
            raise retry
        return outcome.status


process_webhook_event_job = func(
    process_webhook_event, name="process_webhook_event", max_tries=SYNC_MAX_TRIES
)
