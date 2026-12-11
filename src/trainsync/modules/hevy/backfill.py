"""The first Hevy import (P9.14 spec item 4; ADR 0040, "Sync by events", "Workout import, in
detail").

One run reads the user's events feed since the epoch, page by page, at low priority and with no
session open while Hevy answers (docs/research/hevy-builtin-template-ids.md, implication 6: `since`
on every call, the epoch included; paging stops on `page_count`, never on an empty page alone).
Each page's events are applied oldest first (A16), each workout in its own transaction, and then
the page is stored in `backfill_cursor` (`{"page": n, "page_count": m}`), which only moves
forward. A run that has applied `pages_per_job` pages yields, so other users' jobs get a turn
(ADR 0037), and the next run goes on after the stored page. A worker killed mid-page reads that
page again; its applies change nothing the second time.

`backfill_started_at` is stored once, before the first page is read. When the page read is the
last one (`page >= page_count`) the import is finished: `backfill_finished_at`, and
`events_since = backfill_started_at`, from which the incremental sync reads, so anything that moved
between the pages while they were read is read again there.
"""

from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock
from trainsync.core.jobs import JobQueue
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.models import WorkoutEventsPage
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.apply import TEMPLATE_SYNC_DEFER, AppliedEvent, apply_events
from trainsync.modules.hevy.repository import HevyConnectionRepository

# `since` of every events call of the import: the whole history.
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# The `kind` label of `hevy_sync_total` and the outcomes of one run of the job (R16).
BACKFILL = "backfill"
FINISHED = "finished"
YIELDED = "yielded"
SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class ImportRun:
    """What one run of the import did."""

    outcome: str  # FINISHED, YIELDED or SKIPPED
    # False when the run found no live connection (none, or being removed): nothing was written
    # from then on. A run that found the import finished already is SKIPPED and live.
    live: bool = True
    page: int = 0  # the last page applied, from 1
    page_count: int | None = None  # Hevy's `page_count` on that page
    pages: int = 0  # pages applied by this run
    events: Counter[AppliedEvent] = field(default_factory=Counter)


def events_page(number: int) -> Callable[[HevyClient, SecretStr], Awaitable[WorkoutEventsPage]]:
    async def request(hevy: HevyClient, key: SecretStr) -> WorkoutEventsPage:
        return await hevy.workout_events(key, EPOCH, number, priority="low")

    return request


async def run_backfill(
    sessionmaker: async_sessionmaker[AsyncSession],
    access: HevyAccess,
    queue: JobQueue,
    clock: Clock,
    user_id: int,
    *,
    pages_per_job: int,
    match_window: timedelta,
) -> ImportRun:
    """One run of the user's first import, up to `pages_per_job` pages.

    Raises `HevyPausedError` (no call made, or Hevy refused the key) and the client's
    `HevyRateLimited`, `HevyCircuitOpen` and `HevyUnavailable`: the job pauses or defers on them,
    and the pages applied so far stay applied and stored."""
    async with sessionmaker.begin() as session:
        connection = await HevyConnectionRepository(session, user_id).start_import(clock())
    if connection is None:
        return ImportRun(SKIPPED, live=False)
    if connection.backfill_finished_at is not None:
        return ImportRun(SKIPPED)
    page = int((connection.backfill_cursor or {}).get("page", 0))
    events: Counter[AppliedEvent] = Counter()
    pages = 0
    while True:
        # No session is open while Hevy answers.
        answer = await access.call(user_id, events_page(page + 1))
        now = clock()
        applied = await apply_events(
            sessionmaker, user_id, answer.events, now, match_window=match_window
        )
        if applied is None:
            return ImportRun(SKIPPED, live=False, page=page, pages=pages, events=events)
        if applied.unlinked:
            # Before the cursor moves: a page read again queues it again (R10, A19).
            await queue.enqueue_hevy_sync_templates(user_id, defer=TEMPLATE_SYNC_DEFER)
        page += 1
        async with sessionmaker.begin() as session:
            await HevyConnectionRepository(session, user_id).store_import_page(
                page, answer.page_count, now
            )
        pages += 1
        events.update(applied.events)
        if page >= answer.page_count:
            return ImportRun(FINISHED, True, page, answer.page_count, pages, events)
        if pages >= pages_per_job:
            return ImportRun(YIELDED, True, page, answer.page_count, pages, events)
