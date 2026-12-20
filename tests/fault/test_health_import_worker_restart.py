"""Failure mode: worker killed during the read of an Apple Health export (P9.3, acceptance 2).

SIGKILL a real arq worker while its thread reads a made-up export of 500,000 records; once arq's
in-progress marker is gone (what its expiry does after a crash, fast-forwarded), a new worker
runs the same job again: the claim takes it up as the second attempt, reads the file again from
its start, and writes exactly the rows that one run of the same file writes for another user in
the same zone. Nothing was written before the kill: the read writes only after it has ended.
Linux only, as the other tests of a killed worker (SIGKILL).
"""

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import TEST_ENV
from tests.support.accounts import create_user
from tests.support.apple_health import rows_of
from tests.support.fake_server import REPO_ROOT
from tests.support.health_export import MadeUp
from tests.support.health_imports import add_queued, import_deps, import_row
from trainsync.core.clock import utc_now
from trainsync.core.jobs import ArqJobQueue, create_arq_redis, health_import_job_id
from trainsync.core.settings import Settings
from trainsync.modules.apple_health.import_job import run_read

# About 200 MB of XML: a read of several seconds, longer than a heartbeat.
RECORDS = 500_000
ARQ_IN_PROGRESS_PREFIX = "arq:in-progress:"


def _worker(settings: Settings, *, burst: bool) -> subprocess.Popen[str]:
    env = {
        **os.environ,
        **TEST_ENV,
        "DATABASE_URL": settings.database_url,
        "REDIS_URL": settings.redis_url,
        "HEALTH_IMPORT_DIR": settings.health_import_dir,
        # Never the real Strava: the test has no athlete, and these point nowhere.
        "STRAVA_API_BASE_URL": "http://strava.invalid/api/v3",
        "STRAVA_OAUTH_BASE_URL": "http://strava.invalid/oauth",
    }
    return subprocess.Popen(  # noqa: S603  (fixed args, our own interpreter)
        [
            sys.executable,
            "-m",
            "arq",
            "trainsync.entrypoints.worker.settings.WorkerSettings",
            *(["--burst"] * burst),
        ],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


async def _wait_for_a_heartbeat(
    sessionmaker: async_sessionmaker[AsyncSession], import_id: int
) -> None:
    """Until the read has said how far it came: it is past its first heartbeat and still reads."""
    for _ in range(2400):
        row = await import_row(sessionmaker, import_id)
        if row.state != "queued" and row.state != "reading":
            pytest.fail(f"the read ended before the kill ({row.state}): give it a larger file")
        if row.read_bytes > 0:
            return
        await asyncio.sleep(0.05)
    pytest.fail("the read did not start")


async def test_a_killed_worker_reads_the_file_again_and_writes_what_one_run_writes(
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    integration_settings: Settings,
    tmp_path: Path,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    carol = await create_user(sessionmaker, "carol@example.com", timezone="Europe/Istanbul")
    data = MadeUp(RECORDS).write(tmp_path / "export.zip").read_bytes()
    root = Path(integration_settings.health_import_dir)
    import_id = await add_queued(sessionmaker, root, alice.id, data, utc_now())
    pool = create_arq_redis(integration_settings)
    try:
        assert await ArqJobQueue(pool).enqueue_health_import_read(import_id)
    finally:
        await pool.aclose()

    first = _worker(integration_settings, burst=False)
    try:
        await _wait_for_a_heartbeat(sessionmaker, import_id)
    finally:
        first.send_signal(signal.SIGKILL)
        first_output, _ = first.communicate(timeout=30)
    assert first.returncode == -signal.SIGKILL

    killed = await import_row(sessionmaker, import_id)
    assert (killed.state, killed.attempts, killed.counts) == ("reading", 1, {})
    assert 0 < killed.read_bytes < killed.size_bytes
    nothing = await rows_of(sessionmaker, alice)
    assert (nothing.samples, nothing.totals) == ([], [])
    assert (root / str(import_id) / "upload.zip").exists()

    # What time does after a crash: arq's in-progress marker expires (`job_timeout` + 10 s). A
    # wall-clock wait, so fast-forward it.
    assert await redis.delete(f"{ARQ_IN_PROGRESS_PREFIX}{health_import_job_id(import_id)}") == 1

    second = _worker(integration_settings, burst=True)
    output, _ = second.communicate(timeout=600)
    assert second.returncode == 0, output
    # No job try failed: arq tries a job that raised again only after a `Retry`.
    for printed in (first_output, output):
        assert "failed," not in printed, printed
        assert "max retries" not in printed, printed

    again = await import_row(sessionmaker, import_id)
    assert (again.state, again.attempts, again.error) == ("done", 2, None)
    assert not (root / str(import_id)).exists()

    # The same file read once, without a kill, for Carol in the same zone.
    once = await add_queued(sessionmaker, root, carol.id, data, utc_now())
    assert await run_read(import_deps(sessionmaker, integration_settings, utc_now), once) == "done"
    assert again.counts == (await import_row(sessionmaker, once)).counts
    hers, theirs = await rows_of(sessionmaker, alice), await rows_of(sessionmaker, carol)
    assert len(hers.samples) > 10_000
    assert len(hers.totals) > 5_000
    assert (hers.samples, hers.totals) == (theirs.samples, theirs.totals)
