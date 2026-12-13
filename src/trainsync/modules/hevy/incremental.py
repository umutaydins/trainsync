"""The incremental Hevy sync (P9.14 spec item 5; ADR 0040, "Sync by events", "Workout import, in
detail").

One run reads the user's events feed since `events_since` less `HEVY_EVENTS_OVERLAP_MINUTES`,
every page up to `page_count`, at high priority (a first import stops at 80 % of the shared
budget, a sync goes on to 100 %), with no session open while Hevy answers. Then it applies every
event it read oldest first (A16), each workout in its own transaction, so a workout edited and
then deleted ends deleted, also when the two events are on two pages. Then `events_since` becomes
the run's start, never moving back, and `last_synced_at` the time it ended: what Hevy saved while
the run read is read again by the next run. A workout the run inserted that ended less than
`HEVY_SUMMARY_MAX_AGE_MINUTES` before the run's start gets its summary queued (P9.15, R5). The
overlap covers a `since` that Hevy may compare exclusively or against another timestamp
(docs/research/hevy-builtin-template-ids.md, implication 6); an event read twice changes nothing
the second time.

While the first import has not finished, a run reads nothing and queues the import (A15), so an
import whose job was lost goes on from its cursor within one interval.

`syncs_due` and `sync_slot` serve the cron `schedule_hevy_sync` (in `tasks.py`): every connected
user is synced once per `HEVY_SYNC_INTERVAL_MINUTES`, at a minute offset from the user id.
"""

from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock
from trainsync.core.jobs import JobQueue
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.models import WorkoutEvent, WorkoutEventsPage
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.apply import TEMPLATE_SYNC_DEFER, AppliedEvent, apply_events
from trainsync.modules.hevy.models import HevyConnection, HevyStatus
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.summary import SYNC, queue_summary, summary_due

# The `kind` label of `hevy_sync_total` and the outcomes of one run of the job (R16).
INCREMENTAL = "incremental"
SYNCED = "synced"
IMPORT_PENDING = "import_pending"
SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class SyncRun:
    """What one run of the incremental sync did."""

    outcome: str  # SYNCED, IMPORT_PENDING or SKIPPED
    # False when the run found no live connection (none, or being removed): nothing was written
    # from then on.
    live: bool = True
    backfill_enqueued: bool = False  # IMPORT_PENDING: whether this run queued the import
    pages: int = 0  # events pages read
    events: int = 0  # events read, over every page
    applied: Counter[AppliedEvent] = field(default_factory=Counter)


def events_since(
    since: datetime, number: int
) -> Callable[[HevyClient, SecretStr], Awaitable[WorkoutEventsPage]]:
    async def request(hevy: HevyClient, key: SecretStr) -> WorkoutEventsPage:
        return await hevy.workout_events(key, since, number, priority="high")

    return request


async def run_sync(
    sessionmaker: async_sessionmaker[AsyncSession],
    access: HevyAccess,
    queue: JobQueue,
    clock: Clock,
    user_id: int,
    *,
    overlap: timedelta,
    summary_max_age: timedelta,
    match_window: timedelta,
) -> SyncRun:
    """One run of the user's incremental sync.

    Raises `HevyPausedError` (no call made, or Hevy refused the key) and the client's
    `HevyRateLimited`, `HevyCircuitOpen` and `HevyUnavailable`: the job pauses or defers on them,
    and nothing read by this run has been applied."""
    started_at = clock()
    async with sessionmaker() as session:
        connection = await HevyConnectionRepository(session, user_id).get()
    if connection is None or connection.status == HevyStatus.DISCONNECTING:
        return SyncRun(SKIPPED, live=False)
    if connection.backfill_finished_at is None or connection.events_since is None:
        return SyncRun(IMPORT_PENDING, backfill_enqueued=await queue.enqueue_hevy_backfill(user_id))
    since = connection.events_since - overlap
    events: list[WorkoutEvent] = []
    number, page_count = 0, 1
    while number < page_count:
        number += 1
        # No session is open while Hevy answers.
        page = await access.call(user_id, events_since(since, number))
        page_count = page.page_count
        events.extend(page.events)
    # Every page read before anything is applied: oldest first over the whole read (A16).
    applied = await apply_events(sessionmaker, user_id, events, clock(), match_window=match_window)
    if applied is None:
        return SyncRun(SKIPPED, live=False, pages=number, events=len(events))
    for workout in applied.inserted:
        if summary_due(workout, started_at, summary_max_age):
            await queue_summary(queue, user_id, workout, SYNC)
    if applied.unlinked:
        # R10, A19; late, so the events paths queue one per quarter hour at most (A15).
        await queue.enqueue_hevy_sync_templates(user_id, defer=TEMPLATE_SYNC_DEFER)
    async with sessionmaker.begin() as session:
        live = await HevyConnectionRepository(session, user_id).store_sync(started_at, clock())
    outcome = SYNCED if live else SKIPPED
    return SyncRun(outcome, live, pages=number, events=len(events), applied=applied.events)


def sync_slot(now: datetime, interval_minutes: int) -> int:
    """The slot of this minute: the minutes since the epoch, modulo the interval. Unlike the
    minute of the hour, it serves an interval that does not divide an hour, or is longer."""
    return int(now.timestamp()) // 60 % interval_minutes


async def syncs_due(
    sessionmaker: async_sessionmaker[AsyncSession], interval_minutes: int, slot: int
) -> list[int]:
    """The users whose incremental sync falls in this slot: an `active` connection with
    `user_id % interval == slot`. A scheduling read across users, as `connections_due` of the
    template sync."""
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(HevyConnection.user_id)
            .where(
                HevyConnection.status == HevyStatus.ACTIVE.value,
                HevyConnection.user_id % interval_minutes == slot,
            )
            .order_by(HevyConnection.user_id)
        )
        return list(rows)
