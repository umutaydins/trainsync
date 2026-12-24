"""The read of an import of an Apple Health export, in the worker (P9.3, part 3; ADR 0050).

One run: the claim (an import that is queued, or that a stopped or killed worker was reading, is
`reading` again with one more attempt; the claim after the third fails it), the read of the file
in a thread with its stop flag, while the event loop writes a heartbeat every `HEARTBEAT_S`
seconds; then the samples and the totals of days from the staging file into PostgreSQL in batches,
each behind the user's row and then the import's; then the end (`done`, or `failed` with the
file's fault) and the removal of the import's directory.

Nothing is written to PostgreSQL before the read has ended, so a worker that stops or is killed
during the read leaves the tables as they were, and the next run reads the file again from its
start. Every write can be repeated: a sample is inserted or nothing, and of two totals of a day the
larger stays.

A cancel, the deletion of the account or the sweep ends the import meanwhile: the next heartbeat
finds it ended and sets the stop flag, which the read looks at after every MiB; a batch finds it
under the import's row, or the account deleted under the user's row, and writes nothing more.

No line and no count holds a name, a value or a date of the file.
"""

import asyncio
import sqlite3
import threading
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock, Sleep, real_sleep
from trainsync.core.jobs import JobQueue
from trainsync.core.logging import get_logger
from trainsync.core.metrics import HEALTH_IMPORT_READ_SECONDS
from trainsync.core.settings import Settings
from trainsync.modules.apple_health import import_repository as imports
from trainsync.modules.apple_health.export_read import (
    ExportBounds,
    ExportRead,
    ReadStoppedError,
    read_export,
)
from trainsync.modules.apple_health.import_repository import Claim
from trainsync.modules.apple_health.import_schemas import ImportCounts, SampleCounts, TotalCounts
from trainsync.modules.apple_health.models import ImportFault, ImportState
from trainsync.modules.apple_health.repository import hold_user
from trainsync.modules.apple_health.staging import Staging
from trainsync.modules.apple_health.upload import (
    STAGING_FILE,
    import_dir,
    remove_upload,
    upload_file,
)
from trainsync.modules.body.models import MeasurementKind, MeasurementSource, TotalKind, TotalSource
from trainsync.modules.body.repository import UPSERT_ROWS, BodyMeasurementRepository, SampleValue
from trainsync.modules.body.totals import DailyTotalRepository, DayTotal

log = get_logger(__name__)

# How often the job says that the read is alive and how far it has come, and looks whether the
# import has ended meanwhile.
HEARTBEAT_S: Final = 2.0
# Rows of one batch: one transaction, as many as one statement of the ingest.
BATCH_ROWS: Final = UPSERT_ROWS


@dataclass(frozen=True, slots=True)
class HealthImportDeps:
    """What the read and the sweep need; the worker's `startup` builds it, tests build their own."""

    sessionmaker: async_sessionmaker[AsyncSession]
    settings: Settings
    clock: Clock
    queue: JobQueue
    sleep: Sleep = real_sleep


class ImportInterruptedError(Exception):
    """A fault of the system during a run (the database, the disk): the run is tried again, and
    the claim counts it. `error` is the error's type alone: its text can hold a value or a path."""

    def __init__(self, error: str, user_id: int | None = None, attempt: int | None = None) -> None:
        super().__init__(error)
        self.error = error
        self.user_id = user_id
        self.attempt = attempt


class _Progress:
    """The bytes of the upload the read has gone through, set by the reading thread."""

    def __init__(self) -> None:
        self.position = 0

    def at(self, position: int) -> None:
        self.position = position


async def run_read(deps: HealthImportDeps, import_id: int) -> str:
    """One run of the read of `import_id`. Outcome: done / failed (a fault of the file; the import
    says which) / stopped_too_often (the claim after the third failed it) / ended (cancelled,
    expired or the account deleted, before or during the run: nothing more was written) / gone
    (no such import) / not_queued (its upload has not ended). Raises `ImportInterruptedError` for a
    fault of the database or the disk while the import is still being read."""
    root = Path(deps.settings.health_import_dir)
    now = deps.clock()
    try:
        async with deps.sessionmaker.begin() as session:
            read = await imports.claim(session, import_id, now)
    except SQLAlchemyError as error:
        raise ImportInterruptedError(type(error).__name__) from None
    if read.outcome is not None:
        return _not_read(root, read)
    log.info(
        "health_import_started", user_id=read.user_id, import_id=import_id, attempt=read.attempt
    )
    try:
        return await _read_and_write(deps, root, read, now)
    except (SQLAlchemyError, OSError, sqlite3.Error) as error:
        if await _ended(deps, root, import_id):
            return "ended"
        raise ImportInterruptedError(type(error).__name__, read.user_id, read.attempt) from None


def _not_read(root: Path, read: Claim) -> str:
    outcome = read.outcome or "gone"
    if outcome == "not_queued":  # its upload goes on: its file stays
        return outcome
    remove_upload(root, read.import_id)
    if outcome == "stopped_too_often":
        log.error(
            "health_import_failed",
            user_id=read.user_id,
            import_id=read.import_id,
            attempt=read.attempt,
            code=ImportFault.STOPPED_TOO_OFTEN.value,
        )
    return outcome


async def _ended(deps: HealthImportDeps, root: Path, import_id: int) -> bool:
    """Whether the import has ended or is gone, its directory removed if so. Another attempt's
    directory is never touched."""
    try:
        async with deps.sessionmaker() as session:
            ended = await imports.has_ended(session, import_id)
    except SQLAlchemyError:
        return False
    if ended:
        remove_upload(root, import_id)
    return ended


@dataclass(frozen=True, slots=True)
class _Done:
    outcome: str
    fault: ImportFault | None
    counts: ImportCounts
    seconds: float


async def _read_and_write(deps: HealthImportDeps, root: Path, read: Claim, now: datetime) -> str:
    # Made anew: a staging file of an earlier attempt is replaced.
    staging = Staging(import_dir(root, read.import_id) / STAGING_FILE)
    try:
        done = await _run(deps, read, upload_file(root, read.import_id), staging, now)
    finally:
        staging.close()
    if done is None:
        await _ended(deps, root, read.import_id)
        log.info("health_import_stopped", user_id=read.user_id, import_id=read.import_id)
        return "ended"
    remove_upload(root, read.import_id)
    fields = {
        "user_id": read.user_id,
        "import_id": read.import_id,
        "attempt": read.attempt,
        "seconds": done.seconds,
        "counts": done.counts.model_dump(mode="json"),
    }
    if done.fault is not None:
        log.warning("health_import_failed", code=done.fault.value, **fields)
    else:
        log.info("health_import_done", **fields)
    return done.outcome


async def _run(
    deps: HealthImportDeps, read: Claim, upload: Path, staging: Staging, now: datetime
) -> _Done | None:
    """The read, the writes and the end: `None` when the import ended meanwhile."""
    progress = _Progress()
    started = time.perf_counter()
    try:
        found = await _read(deps, read, upload, staging, now, progress)
    except ReadStoppedError:
        return None
    seconds = round(time.perf_counter() - started, 1)
    HEALTH_IMPORT_READ_SECONDS.observe(seconds)
    counts = _counts(found)
    if not await _write(deps, read, staging, found, counts):
        return None
    outcome = await _end(deps, read, found, counts, progress)
    return None if outcome is None else _Done(outcome, found.fault, counts, seconds)


async def _read(
    deps: HealthImportDeps,
    read: Claim,
    upload: Path,
    staging: Staging,
    now: datetime,
    progress: _Progress,
) -> ExportRead:
    """The read in a thread of the worker, so that the loop runs on, with the heartbeat beside it.
    A cancelled job (the worker stops, or the job ran out of time) sets the stop flag and waits
    for the thread, which ends within a MiB: the staging file is closed after it."""
    stop = threading.Event()
    bounds = ExportBounds(
        deps.settings.health_import_max_xml_bytes, deps.settings.health_import_max_ratio
    )
    beating = asyncio.create_task(_heartbeat(deps, read, progress, stop))
    work = asyncio.ensure_future(
        asyncio.to_thread(
            read_export,
            upload,
            staging,
            ZoneInfo(read.timezone),
            now,
            bounds,
            stop=stop.is_set,
            progress=progress.at,
        )
    )
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        stop.set()
        await asyncio.wait([work])
        if not work.cancelled():
            work.exception()  # a read that was stopped is no failure of its own
        raise
    finally:
        stop.set()
        beating.cancel()
        await asyncio.wait([beating])


async def _heartbeat(
    deps: HealthImportDeps, read: Claim, progress: _Progress, stop: threading.Event
) -> None:
    """Every `HEARTBEAT_S` seconds: how far the read has come, and whether the import is still
    being read by this attempt. When it is not, the read stops."""
    while not stop.is_set():
        await deps.sleep(HEARTBEAT_S)
        try:
            async with deps.sessionmaker.begin() as session:
                alive = await imports.beat(
                    session,
                    read.import_id,
                    read.attempt,
                    min(progress.position, read.size),
                    deps.clock(),
                )
        except (SQLAlchemyError, OSError) as error:
            log.warning(
                "health_import_heartbeat_failed",
                import_id=read.import_id,
                error=type(error).__name__,
            )
            continue
        if not alive:
            stop.set()


def _counts(found: ExportRead) -> ImportCounts:
    """What the read found, before anything is written: the counts of what is stored come with
    the batches."""
    return ImportCounts(
        samples={kind: SampleCounts() for kind in found.samples},
        totals={kind: TotalCounts(days=days) for kind, days in found.days.items()},
        repeats=found.repeats,
        left_out=dict(found.left_out),
    )


async def _write(
    deps: HealthImportDeps,
    read: Claim,
    staging: Staging,
    found: ExportRead,
    counts: ImportCounts,
) -> bool:
    """The samples, then the totals of a file read to its end, `BATCH_ROWS` at a time. `False`
    when a batch found the import ended or the account deleted: nothing more is written."""
    for samples in staging.samples(BATCH_ROWS):
        if not await write_batch(deps, read, counts, samples=samples):
            return False
    if found.fault is None:
        for totals in staging.totals(BATCH_ROWS):
            if not await write_batch(deps, read, counts, totals=totals):
                return False
    return True


async def write_batch(
    deps: HealthImportDeps,
    read: Claim,
    counts: ImportCounts,
    *,
    samples: Sequence[SampleValue] = (),
    totals: Sequence[DayTotal] = (),
) -> bool:
    """One transaction: the user's row, then the import's, then the rows, then the counts. The
    ingest of the Shortcut takes the user's row too, so the two take turns and never meet in the
    rows they both write. `False`, with nothing written, when the account was deleted or the
    import ended or was taken up by another attempt."""
    now = deps.clock()
    async with deps.sessionmaker.begin() as session:
        if not await hold_user(session, read.user_id):
            return False
        row = await imports.held_for_read(session, read)
        if row is None:
            return False
        await _put_samples(session, read.user_id, samples, counts)
        await _put_totals(session, read.user_id, totals, counts, now)
        row.counts = counts.model_dump(mode="json")
        row.heartbeat_at = now
    return True


async def _put_samples(
    session: AsyncSession, user_id: int, samples: Sequence[SampleValue], counts: ImportCounts
) -> None:
    of_kind: dict[MeasurementKind, list[SampleValue]] = defaultdict(list)
    for sample in samples:
        of_kind[sample.kind].append(sample)
    measurements = BodyMeasurementRepository(session, user_id)
    for kind, kept in of_kind.items():
        inserted = await measurements.put_samples(kept, MeasurementSource.APPLE_HEALTH_EXPORT)
        counted = counts.samples.setdefault(kind, SampleCounts())
        counted.inserted += inserted
        counted.known += len(kept) - inserted


async def _put_totals(
    session: AsyncSession,
    user_id: int,
    totals: Sequence[DayTotal],
    counts: ImportCounts,
    now: datetime,
) -> None:
    of_kind: dict[TotalKind, list[DayTotal]] = defaultdict(list)
    for total in totals:
        of_kind[total.kind].append(total)
    days = DailyTotalRepository(session, user_id)
    for kind, kept in of_kind.items():
        written = await days.put(kept, TotalSource.APPLE_HEALTH_EXPORT, now)
        counted = counts.totals.setdefault(kind, TotalCounts())
        counted.inserted += written.inserted
        counted.updated += written.updated


async def _end(
    deps: HealthImportDeps,
    read: Claim,
    found: ExportRead,
    counts: ImportCounts,
    progress: _Progress,
) -> str | None:
    """`done`, or `failed` with the file's fault, under the import's row: `None` when it ended
    meanwhile."""
    now = deps.clock()
    async with deps.sessionmaker.begin() as session:
        row = await imports.held_for_read(session, read)
        if row is None:
            return None
        if found.fault is None:
            row.state = ImportState.DONE.value
            row.token_hash = None
            row.finished_at = now
            row.read_bytes = row.size_bytes
        else:
            imports.fail(row, found.fault, now)
            row.read_bytes = min(progress.position, row.size_bytes)
        row.counts = counts.model_dump(mode="json")
    return "done" if found.fault is None else "failed"
