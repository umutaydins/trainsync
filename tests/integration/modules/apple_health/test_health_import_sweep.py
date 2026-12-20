"""P9.3, part 3: the sweep of the imports (`import_sweep.py`; Plan, Q5 and Q12). Each step, and
each of its times moved by one second either way: an upload that ran out, a read whose worker
stopped, an import that waits for its read, a row that ended long ago, a directory that belongs
to no import that has not ended. Then the cron's registration and the gauges.
"""

import os
from datetime import timedelta

import pytest
import structlog
from fastapi import FastAPI
from prometheus_client import REGISTRY
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import Clock
from tests.support.accounts import Account, create_user
from tests.support.health_imports import (
    add_import,
    add_queued,
    files_of,
    import_deps,
    import_row,
    queued_reads,
)
from trainsync.core.jobs import health_import_job_id
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.modules.apple_health import import_sweep
from trainsync.modules.apple_health.import_schemas import ROW_DAYS, UPLOAD_HOURS
from trainsync.modules.apple_health.models import HealthImport, ImportState
from trainsync.modules.apple_health.tasks import (
    HEALTH_IMPORT_CTX_KEY,
    health_import_sweep,
)
from trainsync.modules.apple_health.upload import import_dir, make_upload

SECOND = timedelta(seconds=1)
# The Plan's times, written here and not taken from the module: an edit of one moves no case.
STALE_READ = timedelta(minutes=35)
QUEUED_WAIT = timedelta(minutes=5)
ORPHAN_AGE = timedelta(minutes=10)


def test_the_times_are_the_plan_s() -> None:
    assert (import_sweep.STALE_READ, import_sweep.QUEUED_WAIT, import_sweep.ORPHAN_AGE) == (
        STALE_READ,
        QUEUED_WAIT,
        ORPHAN_AGE,
    )
    assert (ROW_DAYS, UPLOAD_HOURS) == (30, 24)


async def users(sessionmaker: async_sessionmaker[AsyncSession], count: int) -> list[Account]:
    """Users of their own: each may have one import that has not ended."""
    return [
        await create_user(sessionmaker, f"sweep{n}@example.com", timezone="Europe/Istanbul")
        for n in range(count)
    ]


async def _set(
    sessionmaker: async_sessionmaker[AsyncSession], import_id: int, **values: object
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HealthImport).where(HealthImport.id == import_id).values(**values)
        )


async def swept(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> dict[str, int]:
    ctx = {
        HEALTH_IMPORT_CTX_KEY: import_deps(
            sessionmaker, app.state.settings, clock, app.state.job_queue
        )
    }
    return await health_import_sweep(ctx)


def has_dir(app: FastAPI, import_id: int) -> bool:
    return import_dir(files_of(app), import_id).exists()


@pytest.fixture
def no_strays(monkeypatch: pytest.MonkeyPatch) -> None:
    """The removal of stray directories held off: the step itself removes the file."""

    async def kept(*args: object) -> int:
        return 0

    monkeypatch.setattr(import_sweep, "_remove_strays", kept)


async def test_an_upload_ends_when_its_time_runs_out_and_its_file_goes(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, no_strays: None
) -> None:
    ran_out, goes_on = await users(sessionmaker, 2)
    now = clock()
    opened = now - timedelta(hours=UPLOAD_HOURS)
    late, _ = await add_import(sessionmaker, ran_out.id, opened)
    early, _ = await add_import(sessionmaker, goes_on.id, opened + SECOND)
    for import_id in (late, early):
        make_upload(files_of(app), import_id)
    with structlog.testing.capture_logs() as logs:
        assert (await swept(app, sessionmaker, clock))["expired"] == 1
    row = await import_row(sessionmaker, late)
    assert (row.state, row.token_hash, row.finished_at) == ("expired", None, now)
    assert (await import_row(sessionmaker, early)).state == "uploading"
    assert (has_dir(app, late), has_dir(app, early)) == (False, True)
    expired = {"event": "health_import_expired", "log_level": "info"}
    assert expired | {"user_id": ran_out.id, "import_id": late} in logs


async def test_a_read_whose_heartbeat_stopped_fails_and_its_file_goes(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, no_strays: None
) -> None:
    stopped, alive = await users(sessionmaker, 2)
    now = clock()
    reads = {}
    for user, beat in ((stopped, now - STALE_READ - SECOND), (alive, now - STALE_READ)):
        import_id = await add_queued(sessionmaker, files_of(app), user.id, b"PK", now)
        await _set(sessionmaker, import_id, state="reading", attempts=1, heartbeat_at=beat)
        reads[user.id] = import_id
    with structlog.testing.capture_logs() as logs:
        assert (await swept(app, sessionmaker, clock))["failed"] == 1
    row = await import_row(sessionmaker, reads[stopped.id])
    assert (row.state, row.error, row.token_hash, row.finished_at) == (
        "failed",
        "worker_stopped",
        None,
        now,
    )
    assert (await import_row(sessionmaker, reads[alive.id])).state == "reading"
    assert (has_dir(app, reads[stopped.id]), has_dir(app, reads[alive.id])) == (False, True)
    failed = [line for line in logs if line["event"] == "health_import_failed"]
    assert failed == [
        {
            "event": "health_import_failed",
            "log_level": "error",
            "user_id": stopped.id,
            "import_id": reads[stopped.id],
            "code": "worker_stopped",
        }
    ]


async def test_an_import_that_waits_for_its_read_is_queued_again(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> None:
    """Under the read's own job id: nothing happens while that one is queued."""
    waits, just_queued = await users(sessionmaker, 2)
    now = clock()
    waiting = await add_queued(
        sessionmaker, files_of(app), waits.id, b"PK", now - QUEUED_WAIT - SECOND
    )
    fresh = await add_queued(sessionmaker, files_of(app), just_queued.id, b"PK", now - QUEUED_WAIT)
    assert (await swept(app, sessionmaker, clock))["requeued"] == 1
    assert await queued_reads(app) == {health_import_job_id(waiting)}
    assert (await swept(app, sessionmaker, clock))["requeued"] == 0  # queued already
    assert (await import_row(sessionmaker, fresh)).state == "queued"


async def test_a_row_goes_30_days_after_its_import_ended(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    now = clock()
    ended = now - timedelta(days=ROW_DAYS)
    old, _ = await add_import(sessionmaker, alice.id, now - timedelta(days=40), ImportState.DONE)
    kept, _ = await add_import(
        sessionmaker, alice.id, now - timedelta(days=40), ImportState.CANCELLED
    )
    await _set(sessionmaker, old, finished_at=ended)
    await _set(sessionmaker, kept, finished_at=ended + SECOND)
    open_, _ = await add_import(sessionmaker, alice.id, now - timedelta(days=40))
    assert (await swept(app, sessionmaker, clock))["deleted"] == 1
    async with sessionmaker() as session:
        assert await session.get(HealthImport, old) is None
        assert await session.get(HealthImport, kept) is not None
        assert await session.get(HealthImport, open_) is not None


async def test_a_directory_of_no_open_import_is_removed(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    """Of an import that ended, at once; of no import at all once it has stood `ORPHAN_AGE`,
    since an open makes its directory before its row is committed. Nothing else is touched."""
    root = files_of(app)
    now = clock()
    open_, _ = await add_import(sessionmaker, alice.id, now)
    ended, _ = await add_import(sessionmaker, alice.id, now, ImportState.DONE)
    for import_id in (open_, ended, 900_001, 900_002):
        make_upload(root, import_id)
    for import_id, age in ((open_, timedelta(days=2)), (ended, timedelta(0))):
        stamp = (now - age).timestamp()
        os.utime(import_dir(root, import_id), (stamp, stamp))
    old, young = (now - ORPHAN_AGE).timestamp(), (now - ORPHAN_AGE + SECOND).timestamp()
    os.utime(import_dir(root, 900_001), (old, old))
    os.utime(import_dir(root, 900_002), (young, young))
    (root / "not-an-import").mkdir()
    (root / "notes.txt").write_text("x")
    assert (await swept(app, sessionmaker, clock))["removed"] == 2
    assert sorted(path.name for path in root.iterdir()) == sorted(
        [str(open_), "900002", "not-an-import", "notes.txt"]
    )


async def test_the_sweep_measures_the_folder(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    import_id = await add_queued(sessionmaker, files_of(app), alice.id, b"x" * 12_345, clock())
    (import_dir(files_of(app), import_id) / "staging.sqlite").write_bytes(b"y" * 1000)
    await swept(app, sessionmaker, clock)
    assert REGISTRY.get_sample_value("health_import_files_bytes") == 13_345
    assert (REGISTRY.get_sample_value("health_import_disk_free_bytes") or 0) > 0


def test_the_worker_runs_the_sweep_every_ten_minutes() -> None:
    (cron_job,) = [c for c in WorkerSettings.cron_jobs if c.name == "health_import_sweep"]
    assert cron_job.coroutine is health_import_sweep
    assert cron_job.minute == {3, 13, 23, 33, 43, 53}
    assert cron_job.run_at_startup is False


async def test_a_sweep_of_nothing_does_nothing(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> None:
    assert await swept(app, sessionmaker, clock) == dict.fromkeys(
        ("expired", "failed", "requeued", "deleted", "removed"), 0
    )


async def test_a_folder_that_is_missing_is_no_fault(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> None:
    files_of(app).rmdir()
    assert (await swept(app, sessionmaker, clock))["removed"] == 0
