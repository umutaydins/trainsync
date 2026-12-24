"""The sweep of the imports of Apple Health exports, a cron of the worker every ten minutes (P9.3,
part 3; ADR 0050). Each step commits on its own, in this order:

- an upload whose 24 hours ran out is `expired`, and its file goes;
- a read whose last heartbeat is more than `STALE_READ` old is `failed` (`worker_stopped`): its
  worker stopped and no worker took it up again (arq gave it up, or Redis lost it); its file goes;
- an import that has waited more than `QUEUED_WAIT` for its read is queued again (the same job id:
  nothing happens while one is queued or running);
- a row `ROW_DAYS` after its import ended is deleted;
- a directory in the folder of imports that belongs to no import that has not ended is removed:
  of an import that has ended at once, of no import at all once it is `ORPHAN_AGE` old, since an
  open makes its directory before its row is committed.

Then it measures the folder: the bytes of its files and the free bytes of its disk.
"""

import asyncio
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from trainsync.core.logging import get_logger
from trainsync.core.metrics import HEALTH_IMPORT_DISK_FREE_BYTES, HEALTH_IMPORT_FILES_BYTES
from trainsync.modules.apple_health import import_repository as imports
from trainsync.modules.apple_health.import_job import HealthImportDeps
from trainsync.modules.apple_health.import_schemas import ROW_DAYS
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.apple_health.upload import remove_upload

log = get_logger(__name__)

STALE_READ: Final = timedelta(minutes=35)
QUEUED_WAIT: Final = timedelta(minutes=5)
ORPHAN_AGE: Final = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class Swept:
    """What one sweep did."""

    expired: int = 0
    failed: int = 0
    requeued: int = 0
    deleted: int = 0
    removed: int = 0


async def sweep(deps: HealthImportDeps) -> Swept:
    now = deps.clock()
    root = Path(deps.settings.health_import_dir)
    async with deps.sessionmaker.begin() as session:
        expired = await imports.expire_uploads(session, now)
    for ended in expired:
        remove_upload(root, ended.import_id)
        log.info("health_import_expired", user_id=ended.user_id, import_id=ended.import_id)
    async with deps.sessionmaker.begin() as session:
        failed = await imports.fail_stale_reads(session, now - STALE_READ, now)
    for ended in failed:
        remove_upload(root, ended.import_id)
        log.error(
            "health_import_failed",
            user_id=ended.user_id,
            import_id=ended.import_id,
            code=ImportFault.WORKER_STOPPED.value,
        )
    async with deps.sessionmaker() as session:
        waiting = await imports.queued_before(session, now - QUEUED_WAIT)
    requeued = 0
    for import_id in waiting:
        requeued += await deps.queue.enqueue_health_import_read(import_id)
    async with deps.sessionmaker.begin() as session:
        deleted = await imports.delete_ended(session, now - timedelta(days=ROW_DAYS))
    removed = await _remove_strays(deps, root, now)
    await asyncio.to_thread(_measure, root)
    swept = Swept(len(expired), len(failed), requeued, deleted, removed)
    log.info(
        "health_import_swept",
        expired=swept.expired,
        failed=swept.failed,
        requeued=swept.requeued,
        deleted=swept.deleted,
        removed=swept.removed,
    )
    return swept


async def _remove_strays(deps: HealthImportDeps, root: Path, now: datetime) -> int:
    """Removes the directories of imports that have ended, and of none once `ORPHAN_AGE` old.
    Only directories named by an id are looked at: nothing else is ever made there."""
    found = await asyncio.to_thread(_directories, root)
    if not found:
        return 0
    async with deps.sessionmaker() as session:
        known = await imports.known_ids(session, list(found))
    removed = 0
    for import_id, changed_at in found.items():
        is_open = known.get(import_id)
        if is_open:
            continue
        if is_open is None and now - changed_at < ORPHAN_AGE:
            continue  # perhaps an open whose row is not committed yet
        remove_upload(root, import_id)
        removed += 1
    return removed


def _directories(root: Path) -> dict[int, datetime]:
    """The directories of `root` named by an id, with when each last changed."""
    found: dict[int, datetime] = {}
    try:
        entries = list(root.iterdir())
    except OSError:
        return found
    for entry in entries:
        name = entry.name
        if not (name.isascii() and name.isdigit() and entry.is_dir()):
            continue
        try:
            found[int(name)] = datetime.fromtimestamp(entry.stat().st_mtime, UTC)
        except OSError:
            continue
    return found


def _measure(root: Path) -> None:
    """The bytes of the files under `root` and the free bytes of its disk, as gauges."""
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        return
    HEALTH_IMPORT_DISK_FREE_BYTES.set(free)
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    HEALTH_IMPORT_FILES_BYTES.set(total)
