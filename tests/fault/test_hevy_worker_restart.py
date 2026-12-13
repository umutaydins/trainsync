"""Failure mode: worker killed mid-import (Hevy, P9.14 spec item 10).

SIGKILL a real arq worker during a user's first Hevy import; once arq's in-progress marker is gone,
a new worker runs the same job again and goes on after the stored page: every workout once, the
rows an uninterrupted import of the same workouts writes, and only the pages after the cursor read
again. fake_hevy runs under uvicorn so both worker processes can reach it. Linux only, as the
Strava test beside it (SIGKILL)."""

import asyncio
import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import TEST_ENV
from tests.fault.helpers import EVENTS
from tests.support.accounts import create_user
from tests.support.fake_server import REPO_ROOT, run_fake_hevy
from tests.support.hevy import Recorder
from tests.support.hevy_connections import KEY_1, connect_hevy, connection_of
from tests.support.hevy_links import job_ctx
from tests.support.hevy_workouts import rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue, create_arq_redis, hevy_backfill_job_id
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.models import HevyConnection
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync_templates
from trainsync.modules.training.models import Workout, WorkoutSource

# Slow pages (13 of them) so the kill lands mid-import.
LATENCY_MS = 600
SEED_WORKOUTS = 120  # and one deleted workout: 121 events, 10 a page
PAGES = 13
ARQ_IN_PROGRESS_PREFIX = "arq:in-progress:"

Rows = dict[str, dict[object, dict[str, object]]]


@pytest.fixture
def fake_hevy_url() -> Iterator[str]:
    with run_fake_hevy(seed_workouts=SEED_WORKOUTS, latency_ms=LATENCY_MS) as url:
        yield url


def _client(http: httpx.AsyncClient, settings: Settings, fake_url: str) -> HevyClient:
    """A client of the test's own, outside the workers' budget."""
    return HevyClient(http, settings.model_copy(update={"hevy_api_base_url": fake_url}), Recorder())


def _worker(settings: Settings, fake_url: str, *, burst: bool) -> subprocess.Popen[str]:
    env = {
        **os.environ,
        **TEST_ENV,
        "DATABASE_URL": settings.database_url,
        "REDIS_URL": settings.redis_url,
        "HEVY_ENABLED": "true",
        "HEVY_API_BASE_URL": fake_url,
        # One sync slot a day, so the sync cron seldom takes the user up while the test runs; a
        # sync it queues then is not counted as the import's (`_import_events_requests`).
        "HEVY_SYNC_INTERVAL_MINUTES": "1440",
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


async def _cursor_page(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    connection = await connection_of(sessionmaker, user_id)
    assert connection is not None
    return int((connection.backfill_cursor or {}).get("page", 0))


async def _wait_for_page(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, page: int
) -> None:
    for _ in range(600):
        if await _cursor_page(sessionmaker, user_id) >= page:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"the import did not store page {page}")


def _import_events_requests(output: str) -> int:
    """The events requests the import job of a worker sent: one `hevy_call` line per attempt,
    bound to `hevy_backfill` by `job_log_context`. An incremental sync that the sync cron queues
    in the user's one slot a day reads the same feed; its requests carry `hevy_sync` and are not
    counted, whatever the clock (P9.14 QA finding 5)."""
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    return sum(
        1
        for line in lines
        if line.get("event") == "hevy_call"
        and line.get("endpoint") == EVENTS
        and line.get("job_name") == "hevy_backfill"
    )


def _without(row: dict[str, Any], *keys: str) -> dict[str, object]:
    return {key: value for key, value in row.items() if key not in keys}


async def _imported(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> Rows:
    """The user's Hevy rows without row ids and the time of writing: workouts and sets by client
    id, raw copies by Hevy id. Each key once."""
    rows = await rows_of(sessionmaker, user_id)
    client_ids = {w["id"]: w["client_id"] for w in rows["workouts"]}
    found: Rows = {
        "workouts": {w["client_id"]: _without(w, "id") for w in rows["workouts"]},
        "workout_sets": {
            s["client_id"]: {
                **_without(s, "id", "workout_id"),
                "workout": client_ids[s["workout_id"]],
            }
            for s in rows["workout_sets"]
        },
        "hevy_workouts": {
            r["hevy_workout_id"]: {
                **_without(r, "workout_id", "synced_at"),
                "workout": client_ids[r["workout_id"]],
            }
            for r in rows["hevy_workouts"]
        },
    }
    assert [len(found[table]) for table in found] == [len(rows[table]) for table in found]
    return found


async def test_a_killed_worker_resumes_the_import_from_its_cursor(
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    hevy_settings: Settings,
    cipher: TokenCipher,
    fake_hevy_url: str,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    async with httpx.AsyncClient() as http:
        hevy = _client(http, hevy_settings, fake_hevy_url)
        account = await hevy.user_info(SecretStr(KEY_1))
        count = await hevy.workout_count(SecretStr(KEY_1))
        await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id=account.id, key=KEY_1)
        # Her links first, so the import finds every template it meets.
        links = job_ctx(sessionmaker, cipher, hevy, f"hevy-templates:{alice.id}")
        assert await hevy_sync_templates(links, alice.id) == "synced"
    assert count == SEED_WORKOUTS

    pool = create_arq_redis(hevy_settings)
    try:
        assert await ArqJobQueue(pool).enqueue_hevy_backfill(alice.id)
    finally:
        await pool.aclose()

    first = _worker(hevy_settings, fake_hevy_url, burst=False)
    try:
        await _wait_for_page(sessionmaker, alice.id, 2)
    finally:
        first.send_signal(signal.SIGKILL)
        first_output, _ = first.communicate(timeout=10)
    assert first.returncode == -signal.SIGKILL

    killed = await connection_of(sessionmaker, alice.id)
    assert killed is not None
    assert killed.backfill_finished_at is None  # no chance to finish: a hard kill
    assert killed.backfill_cursor is not None
    page = int(killed.backfill_cursor["page"])
    assert 2 <= page < PAGES == killed.backfill_cursor["page_count"]
    # The stored pages' workouts (one of their events may be the seed's deleted workout), and
    # maybe some of the page in flight.
    stored = len((await rows_of(sessionmaker, alice.id))["hevy_workouts"])
    assert 10 * page - 1 <= stored < SEED_WORKOUTS

    # What time does after a crash: arq's in-progress marker expires (`job_timeout`). A wall-clock
    # wait, so fast-forward it.
    await redis.delete(f"{ARQ_IN_PROGRESS_PREFIX}{hevy_backfill_job_id(alice.id)}")

    second = _worker(hevy_settings, fake_hevy_url, burst=True)
    output, _ = second.communicate(timeout=120)
    assert second.returncode == 0, output
    # No job try failed (A45 of docs/log/P9.14-brief.md): arq tries a job that raised again only
    # after a `Retry`, so a failed try would be a lost job.
    for printed in (first_output, output):
        assert "failed," not in printed, printed
        assert "max retries" not in printed, printed

    resumed = await connection_of(sessionmaker, alice.id)
    assert resumed is not None
    assert resumed.backfill_cursor == {"page": PAGES, "page_count": PAGES}
    assert resumed.backfill_finished_at is not None
    imported = await _imported(sessionmaker, alice.id)
    assert len(imported["hevy_workouts"]) == len(imported["workouts"]) == count
    assert {w["source"] for w in imported["workouts"].values()} == {WorkoutSource.HEVY.value}

    # The same workouts imported once more without a kill, from nothing, give the same rows.
    async with sessionmaker.begin() as session:
        await session.execute(
            delete(Workout).where(
                Workout.user_id == alice.id, Workout.source == WorkoutSource.HEVY.value
            )
        )
        await session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == alice.id)
            .values(
                backfill_started_at=None,
                backfill_cursor=None,
                backfill_finished_at=None,
                events_since=None,
                last_synced_at=None,
            )
        )
    async with httpx.AsyncClient() as http:
        fast = await http.post(f"{fake_hevy_url}/_control/config", json={"latency_ms": 0})
        assert fast.status_code == 200, fast.text
        again = job_ctx(
            sessionmaker, cipher, _client(http, hevy_settings, fake_hevy_url), "hevy-backfill"
        )
        assert await hevy_backfill(again, alice.id) == "finished"
    assert await _imported(sessionmaker, alice.id) == imported

    # Resumed from the cursor: the new worker read only the pages after the stored one, the page
    # that was in flight at the kill once.
    assert _import_events_requests(output) == PAGES - page
