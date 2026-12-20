"""P9.3, part 3: the locks of the read (`docs/log/P9.3-brief.md`, Plan, Q7 and 3.8).

A batch of the read holds the user's row, then the import's, then writes; the Shortcut's ingest
holds its token's row, then the user's (P9.2's test of it is in `test_health_ingest_at_once.py`).
So an ingest and a batch with the same samples in the opposite order take turns and never
deadlock. A cancel or the deletion of the account during the read stops it at the next heartbeat,
also after one the database refused, and nothing is written after it.

Barriers and bounds instead of sleeps: a hang fails. The short random start of a writer only
chooses which one takes the user's row first; the halves of the writes decide the rest.
"""

import asyncio
import random
import threading
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import structlog
from fastapi import FastAPI
from sqlalchemy import event, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import Clock
from tests.support.accounts import PASSWORD, Account, signed_in
from tests.support.apple_health import BOUND_S, lock_waits, new_token, ok, rows_of, send
from tests.support.health_export import BODY_MASS, MadeUp, health_xml, record, write_export
from tests.support.health_imports import add_queued, files_of, import_deps, import_row
from trainsync.core.settings import Settings
from trainsync.modules.apple_health import import_job, import_repository
from trainsync.modules.apple_health.export_read import read_export
from trainsync.modules.apple_health.import_job import write_batch
from trainsync.modules.apple_health.import_repository import Claim, claim
from trainsync.modules.apple_health.import_schemas import IMPORTS_PATH, ImportCounts
from trainsync.modules.auth.models import User
from trainsync.modules.body.models import MeasurementKind, MeasurementSource, TotalKind
from trainsync.modules.body.repository import BodyMeasurementRepository, SampleValue
from trainsync.modules.body.totals import DayTotal

ROUNDS = 25
SAMPLES = 600
CANARY = "Canary5e1d"


def deps(app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> Any:
    settings: Settings = app.state.settings
    return import_deps(sessionmaker, settings, clock)


async def claimed(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, user: Account
) -> Claim:
    """An import of `user`'s taken up for its read, as the job's claim leaves it."""
    import_id = await add_queued(sessionmaker, files_of(app), user.id, b"PK\x03\x04", clock())
    async with sessionmaker.begin() as session:
        read = await claim(session, import_id, clock())
    assert read.outcome is None
    return read


def recorded(engine: AsyncEngine) -> tuple[list[str], Any]:
    statements: list[str] = []

    def record(conn: object, cursor: object, statement: str, *_: object) -> None:
        statements.append(" ".join(statement.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    return statements, record


# ---------------------------------------------------------------- the order of the locks


async def test_a_batch_takes_the_user_s_row_then_the_import_s_then_writes(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
) -> None:
    read = await claimed(app, sessionmaker, clock, alice)
    counts = ImportCounts()
    sample = SampleValue(MeasurementKind.WEIGHT, clock(), Decimal("70.10"), "Scale")
    total = DayTotal(TotalKind.STEPS, clock().date(), Decimal(8000))
    statements, record = recorded(engine)
    try:
        assert await write_batch(deps(app, sessionmaker, clock), read, counts, samples=[sample])
        samples = statements.copy()
        statements.clear()
        assert await write_batch(deps(app, sessionmaker, clock), read, counts, totals=[total])
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    for written, table in ((samples, "body_measurements"), (statements, "daily_totals")):
        user, held, *rest = [s for s in written if not s.startswith(("BEGIN", "COMMIT"))]
        assert user.startswith("SELECT users.id FROM users WHERE users.id = ")
        assert user.endswith(" FOR NO KEY UPDATE")
        assert held.startswith("SELECT health_imports.")
        assert held.endswith(" FOR NO KEY UPDATE")
        assert [" ".join(s.split()[:3]) for s in rest] == [
            f"INSERT INTO {table}",
            "UPDATE health_imports SET",
        ]
    assert counts.samples[MeasurementKind.WEIGHT].inserted == 1
    assert counts.totals[TotalKind.STEPS].inserted == 1


async def test_a_batch_of_an_account_marked_deleted_writes_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
) -> None:
    """The user's row decides alone here: the import is still being read. (The deletion of the
    account cancels it in the same transaction, a second guard; this account is marked without.)"""
    read = await claimed(app, sessionmaker, clock, alice)
    async with sessionmaker.begin() as session:
        await session.execute(update(User).where(User.id == alice.id).values(deleted_at=clock()))
    counts = ImportCounts()
    sample = SampleValue(MeasurementKind.WEIGHT, clock(), Decimal("70.10"), "Scale")
    assert not await write_batch(deps(app, sessionmaker, clock), read, counts, samples=[sample])
    assert counts == ImportCounts()
    assert (await rows_of(sessionmaker, alice)).samples == []
    row = await import_row(sessionmaker, read.import_id)
    assert (row.state, row.counts) == ("reading", {})


# ---------------------------------------------------------------- the ingest beside a batch


def _weights(round_: int) -> list[SampleValue]:
    start = datetime(2026, 10, 1, 6, 0, tzinfo=UTC) - timedelta(days=round_)
    return [
        SampleValue(MeasurementKind.WEIGHT, start + timedelta(minutes=n), Decimal("70.40"), "Scale")
        for n in range(SAMPLES)
    ]


def _lines(samples: Sequence[SampleValue]) -> list[str]:
    return [f"weight | 70.4 | kg | {s.measured_at.isoformat()} | Scale" for s in samples]


async def test_an_ingest_and_a_batch_with_the_same_samples_take_turns(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The phone sends the samples the import writes, in the opposite order. The first writer
    has written half of its samples when it waits for the other one: until that waits for a lock,
    or has written its own half, which holds the rows the first one needs next. So without turns
    on one row every round ends in a deadlock."""
    authorization = await new_token(app, alice)
    read = await claimed(app, sessionmaker, clock, alice)
    put_samples = BodyMeasurementRepository.put_samples
    halves = 0
    first: list[MeasurementSource] = []

    async def in_halves(
        self: BodyMeasurementRepository, samples: Sequence[SampleValue], source: MeasurementSource
    ) -> int:
        nonlocal halves
        if halves % 2 == 0:
            first.append(source)
        half = len(samples) // 2
        inserted = await put_samples(self, samples[:half], source)
        halves += 1
        for _ in range(1000):  # a bound only so that a hang fails
            if halves % 2 == 0 or await lock_waits(engine):
                return inserted + await put_samples(self, samples[half:], source)
            await asyncio.sleep(0.01)
        pytest.fail("the other writer neither wrote nor waited")

    async def ingest(samples: list[SampleValue]) -> httpx.Response:
        await asyncio.sleep(random.uniform(0, 0.05))
        return await send(app, authorization, *_lines(samples))

    async def batch(samples: list[SampleValue], counts: ImportCounts) -> bool:
        await asyncio.sleep(random.uniform(0, 0.05))
        return await write_batch(deps(app, sessionmaker, clock), read, counts, samples=samples)

    monkeypatch.setattr(BodyMeasurementRepository, "put_samples", in_halves)
    for number in range(ROUNDS):
        samples = _weights(number)
        counts = ImportCounts()
        async with asyncio.timeout(BOUND_S):
            sent, written = await asyncio.gather(
                ingest(samples), batch(list(reversed(samples)), counts)
            )
        told = await ok(sent)
        assert written
        batched = counts.samples[MeasurementKind.WEIGHT]
        assert sorted([told["inserted"], batched.inserted]) == [0, SAMPLES]
        assert told["inserted"] + told["duplicate"] == batched.inserted + batched.known == SAMPLES
        assert len((await rows_of(sessionmaker, alice)).samples) == SAMPLES * (number + 1)
    # The random start chose both orders (a probe that always starts one first proves half).
    assert set(first) == {MeasurementSource.APPLE_HEALTH, MeasurementSource.APPLE_HEALTH_EXPORT}, (
        first
    )


# ---------------------------------------------------------------- the end of an import meanwhile


class Beats:
    """The heartbeat's sleep: the first `passing` ones end when the test lets them, every later
    one never."""

    def __init__(self, passing: int = 1) -> None:
        self.calls = 0
        self.passing = passing
        self.gate = asyncio.Event()

    async def __call__(self, seconds: float) -> None:
        self.calls += 1
        if self.calls <= self.passing:
            await self.gate.wait()
        else:
            await asyncio.Event().wait()


async def _cancel(app: FastAPI, user: Account, import_id: int) -> None:
    async with signed_in(app, user) as api:
        assert (await api.delete(f"{IMPORTS_PATH}/{import_id}")).status_code == 204


async def _delete_account(app: FastAPI, user: Account, import_id: int) -> None:
    async with signed_in(app, user) as api:
        response = await api.request("DELETE", "/v1/me", json={"password": PASSWORD})
        assert response.status_code == 204


ENDINGS = {"a cancel": _cancel, "the deletion of the account": _delete_account}


@pytest.mark.parametrize("ending", ENDINGS)
async def test_an_import_ended_during_the_read_stops_it_at_the_next_heartbeat(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
) -> None:
    """The thread has read its first MiB when the import ends. The heartbeat after it finds the
    import ended and sets the stop flag; the thread stops at its next MiB, and no batch is
    written. Bob's import of the same file is read whole beside it."""
    data = MadeUp(20_000).write(tmp_path / "export.zip").read_bytes()
    root = files_of(app)
    import_id = await add_queued(sessionmaker, root, alice.id, data, clock())
    bobs = await add_queued(sessionmaker, root, bob.id, data, clock())
    loop = asyncio.get_running_loop()
    reading, release = asyncio.Event(), threading.Event()
    beats, beaten = Beats(), asyncio.Event()
    alive: list[bool] = []
    batches: list[int] = []

    def held(*args: Any, progress: Any, **kwargs: Any) -> Any:
        def at(position: int) -> None:
            progress(position)
            if not release.is_set():
                loop.call_soon_threadsafe(reading.set)
                release.wait(BOUND_S)

        return read_export(*args, progress=at, **kwargs)

    beat = import_repository.beat

    async def counted_beat(*args: Any, **kwargs: Any) -> bool:
        found = await beat(*args, **kwargs)
        alive.append(found)
        beaten.set()
        return found

    async def counted_batch(*args: Any, **kwargs: Any) -> bool:
        batches.append(1)
        return await write_batch(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(import_job, "read_export", held)
        patch.setattr(import_repository, "beat", counted_beat)
        patch.setattr(import_job, "write_batch", counted_batch)
        job = import_deps(sessionmaker, app.state.settings, clock, sleep=beats)
        running = asyncio.create_task(import_job.run_read(job, import_id))
        try:
            async with asyncio.timeout(BOUND_S):
                await reading.wait()
                await ENDINGS[ending](app, alice, import_id)
                beats.gate.set()
                await beaten.wait()
        finally:
            release.set()
        async with asyncio.timeout(BOUND_S):
            assert await running == "ended"
    assert (alive, beats.calls, batches) == ([False], 1, [])
    rows = await rows_of(sessionmaker, alice)
    assert (rows.samples, rows.totals) == ([], [])
    assert not (root / str(import_id)).exists()
    assert (await import_row(sessionmaker, import_id)).state == "cancelled"

    assert await import_job.run_read(deps(app, sessionmaker, clock), bobs) == "done"
    assert (await rows_of(sessionmaker, bob)).samples


async def test_a_heartbeat_that_fails_is_logged_and_the_next_one_beats(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The import is cancelled while the thread reads, and the database refuses the heartbeat
    after it: a line with the error's type alone, and the heartbeat goes on. The next one finds
    the import ended and stops the read before any batch."""
    data = MadeUp(20_000).write(tmp_path / "export.zip").read_bytes()
    import_id = await add_queued(sessionmaker, files_of(app), alice.id, data, clock())
    loop = asyncio.get_running_loop()
    reading, release = asyncio.Event(), threading.Event()
    beats, beaten = Beats(passing=2), asyncio.Event()
    tried: list[int] = []
    alive: list[bool] = []
    batches: list[int] = []

    def held(*args: Any, progress: Any, **kwargs: Any) -> Any:
        def at(position: int) -> None:
            progress(position)
            if not release.is_set():
                loop.call_soon_threadsafe(reading.set)
                release.wait(BOUND_S)

        return read_export(*args, progress=at, **kwargs)

    beat = import_repository.beat

    async def refused_once(*args: Any, **kwargs: Any) -> bool:
        tried.append(1)
        if len(tried) == 1:
            raise DBAPIError(f"UPDATE {CANARY}", {"value": CANARY}, Exception(CANARY))
        found = await beat(*args, **kwargs)
        alive.append(found)
        beaten.set()
        return found

    async def counted_batch(*args: Any, **kwargs: Any) -> bool:
        batches.append(1)
        return await write_batch(*args, **kwargs)

    with structlog.testing.capture_logs() as logs, monkeypatch.context() as patch:
        patch.setattr(import_job, "read_export", held)
        patch.setattr(import_repository, "beat", refused_once)
        patch.setattr(import_job, "write_batch", counted_batch)
        job = import_deps(sessionmaker, app.state.settings, clock, sleep=beats)
        running = asyncio.create_task(import_job.run_read(job, import_id))
        try:
            async with asyncio.timeout(BOUND_S):
                await reading.wait()
                await _cancel(app, alice, import_id)
                beats.gate.set()
                await beaten.wait()
        finally:
            release.set()
        async with asyncio.timeout(BOUND_S):
            assert await running == "ended"
    assert (len(tried), alive, beats.calls, batches) == (2, [False], 2, [])
    failed = [line for line in logs if line["event"] == "health_import_heartbeat_failed"]
    assert failed == [
        {
            "event": "health_import_heartbeat_failed",
            "log_level": "warning",
            "import_id": import_id,
            "error": "DBAPIError",
        }
    ]
    assert CANARY not in repr(logs)
    assert (await rows_of(sessionmaker, alice)).samples == []


@pytest.mark.parametrize("ending", ENDINGS)
async def test_nothing_is_written_after_an_import_ends_between_two_batches(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
) -> None:
    """The read has ended and the first batch is written; then the import is cancelled or the
    account deleted. The next batch finds the import ended under its row, or the user's row
    gone, and writes nothing; the counts stay those of the first batch."""
    start = datetime(2026, 9, 1, 6, 0, tzinfo=UTC)
    lines = [
        record(BODY_MASS, "70.5", "kg", start + timedelta(minutes=n))
        for n in range(import_job.BATCH_ROWS + 500)
    ]
    data = write_export(tmp_path / "e.zip", health_xml(lines)).read_bytes()
    import_id = await add_queued(sessionmaker, files_of(app), alice.id, data, clock())
    results: list[bool] = []

    async def then_ended(*args: Any, **kwargs: Any) -> bool:
        written = await write_batch(*args, **kwargs)
        results.append(written)
        if len(results) == 1:
            await ENDINGS[ending](app, alice, import_id)
        return written

    monkeypatch.setattr(import_job, "write_batch", then_ended)
    assert await import_job.run_read(deps(app, sessionmaker, clock), import_id) == "ended"
    assert results == [True, False]
    assert len((await rows_of(sessionmaker, alice)).samples) == import_job.BATCH_ROWS
    row = await import_row(sessionmaker, import_id)
    assert row.state == "cancelled"
    assert row.counts["samples"] == {"weight": {"inserted": import_job.BATCH_ROWS, "known": 0}}
