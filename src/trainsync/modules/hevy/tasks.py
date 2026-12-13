"""Hevy worker jobs and what they need from the worker (ADR 0040).

The worker's `startup` puts a `HevyDeps` under `HEVY_CTX_KEY` in arq's ctx; this module cannot
import `modules/sync`, where the Strava jobs' context lives.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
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
from trainsync.modules.body.repository import HevyDaysWritten
from trainsync.modules.hevy.access import HevyAccess, HevyPausedError
from trainsync.modules.hevy.apply import AppliedEvent
from trainsync.modules.hevy.backfill import (
    BACKFILL,
    FINISHED,
    SKIPPED,
    YIELDED,
    ImportRun,
    run_backfill,
)
from trainsync.modules.hevy.body import BODY, BodyRead, day_values, read_body, store_body
from trainsync.modules.hevy.incremental import (
    IMPORT_PENDING,
    INCREMENTAL,
    run_sync,
    sync_slot,
    syncs_due,
)
from trainsync.modules.hevy.match import STRAVA_MATCH_WINDOW, match_activities
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.reproject import REPROJECT, reproject
from trainsync.modules.hevy.routine_push import (
    OFF,
    ROUTINES,
    PushDeps,
    PushLimitedError,
    PushRun,
    PushStoppedError,
    pushes_due,
    queue_push,
    run_push,
)
from trainsync.modules.hevy.routine_push import (
    SKIPPED as PUSH_SKIPPED,
)
from trainsync.modules.hevy.templates import (
    connections_due,
    has_repairable_skips,
    read_templates,
    store_templates,
)
from trainsync.modules.training.progression import Rules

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
# The incremental sync: a deferral is a try; once they run out, the next slot of the cron queues
# the sync again.
SYNC_MAX_TRIES = 5
# The body read (P9.16): a deferral is a try; once they run out, the next day's run reads again.
BODY_SYNC_MAX_TRIES = 5
# The routine push (P9.17): deferrals, waits for Hevy's per-account limits and runs again after
# a change are tries; once they run out, the next trigger or the daily run queues it again.
ROUTINE_PUSH_MAX_TRIES = 10
# A run that saw the user's data change goes again after this long (Q11 of the P9.17 brief).
RERUN_DEFER = timedelta(seconds=5)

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
    # `HEVY_SYNC_INTERVAL_MINUTES`: every connected user's incremental sync runs this often.
    sync_interval_minutes: int = 15
    # `HEVY_EVENTS_OVERLAP_MINUTES`: the incremental sync reads from its last start less this.
    events_overlap: timedelta = timedelta(minutes=60)
    # `HEVY_SUMMARY_MAX_AGE_MINUTES`: a workout the incremental sync inserts gets its summary
    # only if it ended less than this before the run (P9.15).
    summary_max_age: timedelta = timedelta(minutes=90)
    # `HEVY_STRAVA_MATCH_MINUTES`: a Hevy workout and a Strava strength activity that start at
    # most this far apart are one session (P9.15).
    strava_match: timedelta = STRAVA_MATCH_WINDOW
    # `HEVY_BODY_PAGES`: the pages a body read takes while Hevy's list comes newest first (P9.16).
    body_pages: int = 3
    # The progression's settings, for the weights a routine carries (P9.17).
    progression: Rules = field(default_factory=Rules)
    # The note of a routine in the user's language (`user_settings.lang`; None: `BOT_LANG`): text
    # a user reads, from the message packs, which `hevy` cannot import (A4 of the P9.17 brief).
    routine_note: Callable[[str | None], str] = field(default=lambda _: "")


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
                match_window=deps.strava_match,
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
        if run.outcome == FINISHED:  # once, at the end: the history is in (P9.17, Q9)
            await queue_push(deps.queue, deps.sessionmaker, user_id, "backfill")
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


async def hevy_sync(ctx: dict[str, Any], user_id: int) -> str:
    """The user's incremental sync (P9.14 spec item 5), queued by `schedule_hevy_sync` once per
    `HEVY_SYNC_INTERVAL_MINUTES` and by P9.15's webhook. Job id `hevy-sync:{user_id}`: arq keeps
    one queued, deferred or running.

    Outcome: synced / import_pending (the first import has not finished: it is queued, and
    nothing is read) / paused (no call made, or Hevy refused the key) / skipped (no live
    connection). A rate limit, the open breaker or an outage defers the job through arq's
    `Retry`; nothing read by that run is applied, and the next run reads it again."""
    deps = hevy_deps(ctx)
    with job_log_context(ctx, "hevy_sync", user_id=user_id):
        try:
            run = await run_sync(
                deps.sessionmaker,
                deps.access,
                deps.queue,
                deps.clock,
                user_id,
                overlap=deps.events_overlap,
                summary_max_age=deps.summary_max_age,
                match_window=deps.strava_match,
            )
        except HevyPausedError:
            return _paused(user_id, INCREMENTAL, "paused")
        except (HevyRateLimited, HevyCircuitOpen, HevyUnavailable) as exc:
            raise _deferred(deps, user_id, INCREMENTAL, exc) from None
        except Exception:
            # A page the client cannot read (an `error` line from arq); the next slot tries again.
            HEVY_SYNC.labels(kind=INCREMENTAL, outcome="error").inc()
            raise
        if not run.live:
            return _paused(user_id, INCREMENTAL, run.outcome)
        if run.outcome == IMPORT_PENDING:
            log.info(
                "hevy_sync_import_pending", user_id=user_id, backfill_enqueued=run.backfill_enqueued
            )
        else:
            log.info(
                "hevy_synced",
                user_id=user_id,
                pages=run.pages,
                events=run.events,
                updated=run.applied[AppliedEvent.UPDATED],
                deleted=run.applied[AppliedEvent.DELETED],
                unchanged=run.applied[AppliedEvent.UNCHANGED],
                stale=run.applied[AppliedEvent.STALE],
            )
            if run.applied[AppliedEvent.UPDATED] + run.applied[AppliedEvent.DELETED] > 0:
                # A workout changed: a suggestion may have (P9.17, Q9).
                await queue_push(deps.queue, deps.sessionmaker, user_id, "sync")
        HEVY_SYNC.labels(kind=INCREMENTAL, outcome=run.outcome).inc()
        return run.outcome


# No kept result: arq refuses a job id while its result is kept, and the next slot of the cron or
# P9.15's webhook must be able to queue the sync again at once.
hevy_sync_job = func(hevy_sync, name="hevy_sync", max_tries=SYNC_MAX_TRIES, keep_result=0)


async def schedule_hevy_sync(ctx: dict[str, Any]) -> int:
    """Every minute: queue the incremental sync of the `active` connections in this minute's slot
    (`user_id % HEVY_SYNC_INTERVAL_MINUTES`, against the minutes since the epoch), so each
    connected user is synced once per interval, spread over it (ADR 0037). Nothing while Hevy is
    off. Answers how many jobs were queued; a user whose sync is still queued, deferred or running
    counts as none. Its line only in a minute that has a connection due: it runs every minute."""
    deps = hevy_deps(ctx)
    if not deps.enabled:
        return 0
    with job_log_context(ctx, "schedule_hevy_sync"):
        slot = sync_slot(deps.clock(), deps.sync_interval_minutes)
        due = await syncs_due(deps.sessionmaker, deps.sync_interval_minutes, slot)
        queued = 0
        for user_id in due:
            queued += await deps.queue.enqueue_hevy_sync(user_id)
        if due:
            log.info("hevy_sync_scheduled", slot=slot, users=queued)
        return queued


hevy_sync_cron = cron(
    schedule_hevy_sync, name="schedule_hevy_sync", minute=set(range(60)), run_at_startup=False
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


async def hevy_sync_body(ctx: dict[str, Any], user_id: int) -> str:
    """Read the user's Hevy body measurements into `body_measurements` (P9.16; ADR 0040, "Body
    measurements"). Job id `hevy-body:{user_id}`: arq keeps one queued, deferred or running.

    Outcome: synced / paused (no call made, or Hevy refused the key: nothing is written, and a
    new key queues the read again) / skipped (no live connection, before the read or at the
    write). A rate limit, the open breaker or an outage defers the job through arq's `Retry`;
    nothing read by that run is written, and the next run reads from page 1 again."""
    deps = hevy_deps(ctx)
    with job_log_context(ctx, "hevy_sync_body", user_id=user_id):
        try:
            read = await read_body(deps.sessionmaker, deps.access, user_id, deps.body_pages)
            if read is None:
                return _body_stopped(user_id, SKIPPED)
            found = day_values(read.entries)
            written = await store_body(
                deps.sessionmaker, user_id, found.values, read.removal, deps.clock()
            )
        except HevyPausedError:
            return _body_stopped(user_id, "paused")
        except (HevyRateLimited, HevyCircuitOpen, HevyUnavailable) as exc:
            now = deps.clock()
            defer = _defer(exc, now)
            log.info(
                "hevy_body_deferred",
                user_id=user_id,
                error=type(exc).__name__,
                resume_at=(now + defer).isoformat(),
            )
            HEVY_SYNC.labels(kind=BODY, outcome="deferred").inc()
            raise Retry(defer=defer) from None
        except Exception:
            # A page the client cannot read, or a failed write (an `error` line from arq); the
            # next day's run reads again.
            HEVY_SYNC.labels(kind=BODY, outcome="error").inc()
            raise
        if written is None:
            return _body_stopped(user_id, SKIPPED)
        _log_body(user_id, read, found.entries, found.skipped, written)
        HEVY_SYNC.labels(kind=BODY, outcome="synced").inc()
        return "synced"


def _body_stopped(user_id: int, outcome: str) -> str:
    """The body read stops for this user: Hevy is off, the key is refused or the connection is
    gone. Nothing is written."""
    log.info("hevy_body_paused", user_id=user_id, outcome=outcome)
    HEVY_SYNC.labels(kind=BODY, outcome=outcome).inc()
    return outcome


def _log_body(
    user_id: int, read: BodyRead, entries: int, skipped: int, written: HevyDaysWritten
) -> None:
    """Counts only: no date and no value of an entry (a person's body data)."""
    log.info(
        "hevy_body_synced",
        user_id=user_id,
        read=read.read,
        order="newest_first" if read.newest_first else "other",
        pages=read.pages,
        page_count=read.page_count,
        entries=entries,
        inserted=written.inserted,
        updated=written.updated,
        deleted=written.deleted,
        unchanged=written.unchanged,
        skipped=skipped,
    )


# No kept result: arq refuses a job id while its result is kept, and a connect right after a run,
# or the next day's run, must be able to queue the read again at once.
hevy_sync_body_job = func(
    hevy_sync_body, name="hevy_sync_body", max_tries=BODY_SYNC_MAX_TRIES, keep_result=0
)


async def schedule_hevy_body(ctx: dict[str, Any]) -> int:
    """Hourly at minute 23: queue the body read for the `active` connections of this hour's
    bucket (`user_id % 24`, UTC), so each connected user's body measurements are read once a day,
    spread over the day (P9.16). Nothing while Hevy is off. Answers how many jobs were queued; a
    user whose read is still queued counts as none."""
    deps = hevy_deps(ctx)
    if not deps.enabled:
        return 0
    with job_log_context(ctx, "schedule_hevy_body"):
        hour = deps.clock().astimezone(UTC).hour
        queued = 0
        for user_id in await connections_due(deps.sessionmaker, hour):
            queued += await deps.queue.enqueue_hevy_sync_body(user_id)
        log.info("hevy_body_scheduled", hour=hour, users=queued)
        return queued


# Minute 23 is no multiple of five and not the template sync's 41.
hevy_body_cron = cron(
    schedule_hevy_body, name="schedule_hevy_body", minute={23}, run_at_startup=False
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
        if done.changed > 0:  # its sets changed: a suggestion may have (P9.17, Q9)
            await queue_push(deps.queue, deps.sessionmaker, user_id, "reproject")
        return "reprojected"


# No kept result: every change queues its own job id (`hevy_reproject_job_id`). A try that raises
# is not tried again: arq repeats a job only after a `Retry` or a cancellation (A44 of
# docs/log/P9.14-brief.md); a re-projection twice writes nothing the second time.
hevy_reproject_job = func(hevy_reproject, name="hevy_reproject", max_tries=3, keep_result=0)


async def hevy_match_activities(
    ctx: dict[str, Any], user_id: int, strava_activity_ids: list[int]
) -> str:
    """Link the user's Hevy workouts to these Strava strength activities, which `sync` has just
    upserted and committed (P9.15 spec item 7; ADR 0040, "One session once"); queued by name.

    It calls nothing at Hevy, so it runs also while `HEVY_ENABLED` is false. Outcome: matched /
    skipped (no live connection: a user without Hevy, or one being removed)."""
    deps = hevy_deps(ctx)
    with job_log_context(ctx, "hevy_match_activities", user_id=user_id):
        changed = await match_activities(
            deps.sessionmaker, user_id, strava_activity_ids, deps.strava_match
        )
        return "skipped" if changed is None else "matched"


# No fixed job id and no kept result: each upsert queues its own job, which must run after that
# upsert's commit. A try that raises is not tried again (arq repeats only after `Retry`); the next
# upsert of the activity, or the next apply of the workout, decides the link again.
hevy_match_activities_job = func(
    hevy_match_activities, name="hevy_match_activities", max_tries=3, keep_result=0
)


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


async def hevy_push_routines(ctx: dict[str, Any], user_id: int) -> str:
    """Send the user's active program to Hevy as one folder with one routine per day (P9.17;
    ADR 0040, "Routine push"; `routine_push.py`). Job id `hevy-push:{user_id}`: arq keeps one
    queued, deferred or running, so many triggers make one push.

    Outcome: pushed (a write went out or a create was settled) / unchanged (nothing written at
    Hevy: no call when nothing changed, else only the template list read and template creates
    Hevy refused, which are not sent again until their day changes) / off
    (the switch is off: nothing is sent, rows of days outside the active program are removed) /
    paused (Hevy off, or the key refused) / skipped (no live connection). Deferred through arq's
    `Retry`: a rate limit, the open breaker or an outage (`deferred`), Hevy's per-account limit
    (`limited`), and a change of the user's data during the run (`rerun`)."""
    deps = hevy_deps(ctx)
    with job_log_context(ctx, "hevy_push_routines", user_id=user_id):
        if not deps.enabled:  # before any write: no marker for a create that cannot be sent
            return _push_paused(user_id, "paused")
        push = PushDeps(
            deps.sessionmaker, deps.access, deps.clock, deps.progression, deps.routine_note
        )
        try:
            run = await run_push(push, user_id)
        except HevyPausedError:
            return _push_paused(user_id, "paused")
        except PushStoppedError as stop:
            if stop.outcome == OFF:  # switched off during the run: what it did before the stop
                return _pushed(user_id, PushRun(OFF, stop.counts))
            return _push_paused(user_id, PUSH_SKIPPED)
        except PushLimitedError as limited:
            now = deps.clock()
            log.info(
                "hevy_routines_limited",
                user_id=user_id,
                write=limited.kind.value,
                resume_at=limited.resume_at.isoformat(),
            )
            HEVY_SYNC.labels(kind=ROUTINES, outcome="limited").inc()
            raise Retry(defer=max(limited.resume_at - now, timedelta(0))) from None
        except (HevyRateLimited, HevyCircuitOpen, HevyUnavailable) as exc:
            now = deps.clock()
            defer = _defer(exc, now)
            log.info(
                "hevy_routines_deferred",
                user_id=user_id,
                error=type(exc).__name__,
                resume_at=(now + defer).isoformat(),
            )
            HEVY_SYNC.labels(kind=ROUTINES, outcome="deferred").inc()
            raise Retry(defer=defer) from None
        except Exception:
            # A list the client cannot read, or a failed write (an `error` line from arq); the
            # next trigger or the daily run tries again.
            HEVY_SYNC.labels(kind=ROUTINES, outcome="error").inc()
            raise
        return _pushed(user_id, run)


def _push_paused(user_id: int, outcome: str) -> str:
    log.info("hevy_routines_paused", user_id=user_id, outcome=outcome)
    HEVY_SYNC.labels(kind=ROUTINES, outcome=outcome).inc()
    return outcome


def _pushed(user_id: int, run: PushRun) -> str:
    """The run's line, counts and ids only: no title, name, note or weight. The `off` line holds
    the same counts, so a run switched off midway says what it had removed and made."""
    counts = run.counts
    if run.outcome == OFF:
        log.info("hevy_routines_off", user_id=user_id, **asdict(counts))
    else:
        log.info(
            "hevy_routines_pushed",
            user_id=user_id,
            program_id=run.program_id,
            version=run.version,
            days=run.days,
            folder=counts.folder,
            created=counts.created,
            taken=counts.taken,
            updated=counts.updated,
            unchanged=counts.unchanged,
            removed=counts.removed,
            templates_created=counts.templates_created,
            templates_taken=counts.templates_taken,
            left_out=counts.left_out,
            refused=counts.refused,
            relinked=counts.relinked,
        )
    if run.rerun:
        log.info("hevy_routines_rerun", user_id=user_id)
        HEVY_SYNC.labels(kind=ROUTINES, outcome="rerun").inc()
        raise Retry(defer=RERUN_DEFER)
    HEVY_SYNC.labels(kind=ROUTINES, outcome=run.outcome).inc()
    return run.outcome


# No kept result: arq refuses a job id while its result is kept, and a trigger right after a run
# must be able to queue the push again at once.
hevy_push_routines_job = func(
    hevy_push_routines,
    name="hevy_push_routines",
    max_tries=ROUTINE_PUSH_MAX_TRIES,
    keep_result=0,
)


async def schedule_hevy_routines(ctx: dict[str, Any]) -> int:
    """Hourly at minute 53: queue the routine push of the `active` connections with the push on in
    this hour's bucket (`user_id % 24`, UTC), so each such user's routines are reconciled once a
    day (P9.17). Nothing while Hevy is off. Answers how many jobs were queued; a user whose push
    is still queued counts as none."""
    deps = hevy_deps(ctx)
    if not deps.enabled:
        return 0
    with job_log_context(ctx, "schedule_hevy_routines"):
        hour = deps.clock().astimezone(UTC).hour
        queued = 0
        for user_id in await pushes_due(deps.sessionmaker, hour):
            queued += await deps.queue.enqueue_hevy_push_routines(user_id)
        log.info("hevy_routines_scheduled", hour=hour, users=queued)
        return queued


# Minute 53 is no multiple of five and not the template sync's 41 or the body read's 23.
hevy_routines_cron = cron(
    schedule_hevy_routines, name="schedule_hevy_routines", minute={53}, run_at_startup=False
)
