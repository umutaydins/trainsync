"""Hevy worker jobs and what they need from the worker (ADR 0040).

The worker's `startup` puts a `HevyDeps` under `HEVY_CTX_KEY` in arq's ctx; this module cannot
import `modules/sync`, where the Strava jobs' context lives.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from arq import Retry, cron
from arq.worker import func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock
from trainsync.core.jobs import JobQueue
from trainsync.core.logging import get_logger, job_log_context
from trainsync.core.metrics import HEVY_SYNC
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited, HevyUnavailable
from trainsync.modules.hevy.access import HevyAccess, HevyPausedError
from trainsync.modules.hevy.apply import AppliedEvent
from trainsync.modules.hevy.backfill import BACKFILL, SKIPPED, YIELDED, ImportRun, run_backfill
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.reproject import REPROJECT, reproject
from trainsync.modules.hevy.templates import (
    connections_due,
    has_repairable_skips,
    read_templates,
    store_templates,
)

log = get_logger(__name__)

HEVY_CTX_KEY = "trainsync_hevy"
# Deferrals count as tries (arq `Retry`); a job that keeps being deferred ends, and the daily run
# tries again.
TEMPLATE_SYNC_MAX_TRIES = 5
# A second after the rate-limit window or the breaker opens again.
RETRY_MARGIN = timedelta(seconds=1)
# Hevy did not answer after the client's retries.
UNAVAILABLE_DEFER = timedelta(seconds=60)
# The first import: its yields and deferrals count as tries (arq `Retry`), as the Strava
# backfill's (`SYNC_MAX_TRIES`); 20 pages a run is 20,000 pages before the tries run out.
BACKFILL_MAX_TRIES = 1000
# A yielding import goes back into the queue for this long, behind the jobs queued meanwhile.
YIELD_DEFER = timedelta(seconds=1)

DeferredError = HevyRateLimited | HevyCircuitOpen | HevyUnavailable


@dataclass(frozen=True, slots=True)
class HevyDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    access: HevyAccess
    clock: Clock
    queue: JobQueue
    enabled: bool
    # `HEVY_BACKFILL_PAGES_PER_JOB`: events pages one run of the first import applies.
    backfill_pages: int = 20


def hevy_deps(ctx: dict[str, Any]) -> HevyDeps:
    deps: HevyDeps = ctx[HEVY_CTX_KEY]
    return deps


async def hevy_sync_templates(ctx: dict[str, Any], user_id: int) -> str:
    """Link the user's Hevy exercise templates (P9.13; ADR 0040, "Exercise links, in detail"),
    queued by `PUT /v1/me/hevy` and by the daily run.

    Outcome: synced / paused (no call made, or Hevy refused the key: nothing is written and the
    next `PUT /v1/me/hevy` queues it again) / skipped (the user disconnected before the write).
    A rate limit, the open breaker or an outage defers the job through arq's `Retry`, bounded by
    `max_tries`, as the Strava syncs do."""
    deps = hevy_deps(ctx)
    with job_log_context(ctx, "hevy_sync_templates", user_id=user_id):
        try:
            found = await read_templates(deps.access, user_id)
        except HevyPausedError:
            log.info("hevy_templates_paused", user_id=user_id)
            return "paused"
        except (HevyRateLimited, HevyCircuitOpen, HevyUnavailable) as exc:
            now = deps.clock()
            defer = _defer(exc, now)
            log.info(
                "hevy_templates_deferred",
                user_id=user_id,
                error=type(exc).__name__,
                resume_at=(now + defer).isoformat(),
            )
            raise Retry(defer=defer) from None
        stored = await store_templates(deps.sessionmaker, user_id, found.templates, deps.clock())
        if stored is None:
            log.info("hevy_templates_skipped", user_id=user_id)
            return "skipped"
        log.info(
            "hevy_templates_synced",
            user_id=user_id,
            pages=found.pages,
            templates=len(found.templates),
            added=stored.added,
            refreshed=stored.refreshed,
            created=stored.created,
            untracked=stored.untracked,
            pending=stored.pending,
        )
        # After the commit, so the re-projection reads the new links (R10, A19).
        if await has_repairable_skips(deps.sessionmaker, user_id):
            enqueued = await deps.queue.enqueue_hevy_reproject(user_id, None, deps.clock())
            log.info("hevy_reproject_queued", user_id=user_id, reproject_enqueued=enqueued)
        return "synced"


def _defer(exc: DeferredError, now: datetime) -> timedelta:
    """Until the window or the breaker opens again, a second later; a fixed wait after an
    outage."""
    if isinstance(exc, HevyRateLimited | HevyCircuitOpen):
        return max(exc.retry_at - now, timedelta(0)) + RETRY_MARGIN
    return UNAVAILABLE_DEFER


def _deferred(deps: HevyDeps, user_id: int, kind: str, exc: DeferredError) -> Retry:
    """The `Retry` of a workout job that Hevy cannot serve now, logged and counted once."""
    now = deps.clock()
    defer = _defer(exc, now)
    log.info(
        "hevy_workouts_deferred",
        user_id=user_id,
        kind=kind,
        error=type(exc).__name__,
        resume_at=(now + defer).isoformat(),
    )
    HEVY_SYNC.labels(kind=kind, outcome="deferred").inc()
    return Retry(defer=defer)


def _paused(user_id: int, kind: str, outcome: str) -> str:
    """A workout job that stops for this user: Hevy is off, the key is refused or the connection
    is gone. Nothing more is written; a new key queues the job again."""
    log.info("hevy_workouts_paused", user_id=user_id, kind=kind)
    HEVY_SYNC.labels(kind=kind, outcome=outcome).inc()
    return outcome


async def hevy_backfill(ctx: dict[str, Any], user_id: int) -> str:
    """The user's first import (P9.14 spec item 4), queued by `PUT /v1/me/hevy` while it has not
    finished. Job id `hevy-backfill:{user_id}`: arq keeps one in the queue, deferred or running.

    Outcome: finished / yielded (`HEVY_BACKFILL_PAGES_PER_JOB` pages applied: the job goes back
    into the queue under its own id) / paused (no call made, or Hevy refused the key) / skipped
    (no live connection, or the import has finished). A rate limit, the open breaker or an
    outage defers the job through arq's `Retry`; the pages applied so far stay."""
    deps = hevy_deps(ctx)
    with job_log_context(ctx, "hevy_backfill", user_id=user_id):
        try:
            run = await run_backfill(
                deps.sessionmaker,
                deps.access,
                deps.queue,
                deps.clock,
                user_id,
                pages_per_job=deps.backfill_pages,
            )
        except HevyPausedError:
            return _paused(user_id, BACKFILL, "paused")
        except (HevyRateLimited, HevyCircuitOpen, HevyUnavailable) as exc:
            raise _deferred(deps, user_id, BACKFILL, exc) from None
        except Exception:
            # A page the client cannot read (an `error` line from arq); the import stays there.
            HEVY_SYNC.labels(kind=BACKFILL, outcome="error").inc()
            raise
        if run.outcome == SKIPPED:
            if not run.live:
                return _paused(user_id, BACKFILL, SKIPPED)
            HEVY_SYNC.labels(kind=BACKFILL, outcome=SKIPPED).inc()
            return SKIPPED
        _log_import(user_id, run)
        HEVY_SYNC.labels(kind=BACKFILL, outcome=run.outcome).inc()
        if run.outcome == YIELDED:
            raise Retry(defer=YIELD_DEFER)
        return run.outcome


def _log_import(user_id: int, run: ImportRun) -> None:
    log.info(
        "hevy_backfill_yielded" if run.outcome == YIELDED else "hevy_backfill_finished",
        user_id=user_id,
        page=run.page,
        page_count=run.page_count,
        pages=run.pages,
        updated=run.events[AppliedEvent.UPDATED],
        deleted=run.events[AppliedEvent.DELETED],
        unchanged=run.events[AppliedEvent.UNCHANGED],
        stale=run.events[AppliedEvent.STALE],
    )


# No kept result: arq refuses a job id while its result is kept, and a new key must be able to
# queue the import again at once.
hevy_backfill_job = func(
    hevy_backfill, name="hevy_backfill", max_tries=BACKFILL_MAX_TRIES, keep_result=0
)


async def schedule_hevy_templates(ctx: dict[str, Any]) -> int:
    """Hourly at minute 41: queue the template sync for the `active` connections of this hour's
    bucket (`user_id % 24`, UTC), so each connected user is synced once a day, spread over the
    day (P9.13, Q9). Nothing while Hevy is off. Answers how many jobs were queued; a user whose
    job is still queued counts as none."""
    deps = hevy_deps(ctx)
    if not deps.enabled:
        return 0
    with job_log_context(ctx, "schedule_hevy_templates"):
        hour = deps.clock().astimezone(UTC).hour
        queued = 0
        for user_id in await connections_due(deps.sessionmaker, hour):
            queued += await deps.queue.enqueue_hevy_sync_templates(user_id)
        log.info("hevy_templates_scheduled", hour=hour, users=queued)
        return queued


# No kept result: arq refuses a job id while its result is kept, and a new key or the next day's
# run must be able to queue the sync again at once.
hevy_sync_templates_job = func(
    hevy_sync_templates,
    name="hevy_sync_templates",
    max_tries=TEMPLATE_SYNC_MAX_TRIES,
    keep_result=0,
)
# Minute 41 is no multiple of five, so it never fires with the five-minute crons.
hevy_templates_cron = cron(
    schedule_hevy_templates, name="schedule_hevy_templates", minute={41}, run_at_startup=False
)


async def hevy_reproject(ctx: dict[str, Any], user_id: int, template_id: str | None) -> str:
    """Rebuild the user's Hevy workouts that use `template_id` (all of them with `None`) from
    their raw copies (P9.14 spec item 6), queued by a re-link and by the template sync (A19).

    It calls nothing at Hevy, so it runs also while `HEVY_ENABLED` is false. Outcome:
    reprojected / skipped (the connection is gone or being removed: nothing more is written)."""
    deps = hevy_deps(ctx)
    with job_log_context(ctx, "hevy_reproject", user_id=user_id):
        done = await reproject(deps.sessionmaker, user_id, template_id, deps.clock())
        if done is None:
            log.info("hevy_workouts_paused", user_id=user_id, kind=REPROJECT)
            HEVY_SYNC.labels(kind=REPROJECT, outcome="skipped").inc()
            return "skipped"
        log.info(
            "hevy_reprojected",
            user_id=user_id,
            hevy_template_id=template_id,
            workouts=done.workouts,
            changed=done.changed,
        )
        HEVY_SYNC.labels(kind=REPROJECT, outcome="reprojected").inc()
        return "reprojected"


# No kept result: every change queues its own job id (`hevy_reproject_job_id`), and a job that
# fails is tried again; a re-projection twice writes nothing the second time.
hevy_reproject_job = func(hevy_reproject, name="hevy_reproject", max_tries=3, keep_result=0)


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
