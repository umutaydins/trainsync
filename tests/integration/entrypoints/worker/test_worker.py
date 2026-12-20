import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from arq import create_pool
from arq.worker import Worker
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import TEST_ENV
from tests.support.accounts import create_user
from tests.support.health_export import BODY_MASS, health_xml, record, write_export
from tests.support.health_imports import add_queued, import_row
from trainsync.core.clock import utc_now
from trainsync.core.jobs import ArqJobQueue, redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.modules.apple_health.models import MAX_READS
from trainsync.modules.apple_health.tasks import health_import_read
from trainsync.modules.sync.context import worker_context

REPO_ROOT = Path(__file__).resolve().parents[4]


async def test_worker_lifecycle_creates_and_closes_resources(
    integration_settings: Settings,
) -> None:
    worker = Worker(
        functions=WorkerSettings.functions,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=redis_settings(integration_settings),
        ctx={"settings": integration_settings},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    pool = await create_pool(redis_settings(integration_settings))
    await pool.enqueue_job("ping")
    await pool.aclose()
    try:
        await worker.async_run()
        context = worker_context(worker.ctx)
        assert worker.jobs_complete == 1
        assert context.strava is not None
    finally:
        await worker.close()
    assert context.engine.pool.checkedout() == 0
    http = context.strava._http
    assert http.is_closed


def test_arq_cli_starts_and_exits_cleanly(integration_settings: Settings) -> None:
    env = {
        **os.environ,
        **TEST_ENV,
        "DATABASE_URL": integration_settings.database_url,
        "REDIS_URL": integration_settings.redis_url,
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "arq",
            "trainsync.entrypoints.worker.settings.WorkerSettings",
            "--burst",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "worker_startup" in output
    assert "worker_shutdown" in output


# ---------------------------------------------------------------- the read of an import (P9.3)


def test_the_read_of_an_import_is_registered_with_its_own_bounds() -> None:
    """Its own timeout, more tries than the claims that fail an import, and no kept result, so
    that the sweep can queue it again under the same id."""
    (job,) = [f for f in WorkerSettings.functions if getattr(f, "name", "") == "health_import_read"]
    assert job.coroutine is health_import_read
    assert (job.timeout_s, job.max_tries, job.keep_result_s) == (1800, 5, 0)
    assert job.max_tries > MAX_READS + 1


async def test_the_worker_reads_a_queued_import(
    integration_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. What `startup` gives the read: the
    folder of the settings, the database and the clock. No job try may fail."""
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    moment = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
    data = write_export(
        tmp_path / "e.zip", health_xml([record(BODY_MASS, "70.5", "kg", moment)])
    ).read_bytes()
    root = Path(integration_settings.health_import_dir)
    import_id = await add_queued(sessionmaker, root, alice.id, data, utc_now())
    pool = await create_pool(redis_settings(integration_settings))
    try:
        assert await ArqJobQueue(pool).enqueue_health_import_read(import_id)
    finally:
        await pool.aclose()
    worker = Worker(
        functions=WorkerSettings.functions,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=redis_settings(integration_settings),
        ctx={"settings": integration_settings},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    try:
        await worker.async_run()
    finally:
        await worker.close()
    assert (worker.jobs_complete, worker.jobs_failed) == (1, 0)
    row = await import_row(sessionmaker, import_id)
    assert (row.state, row.counts["samples"]) == ("done", {"weight": {"inserted": 1, "known": 0}})
    assert not (root / str(import_id)).exists()
