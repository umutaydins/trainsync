"""P9.3, part 3: the worker's read of an import (`docs/log/P9.3-brief.md`, Plan, section 7).

Acceptance 2: the same export again inserts nothing; the same history exported with another
offset changes nothing; a run stopped halfway and run again writes what one run writes. Beside it:
the day of a record in the account's zone, the faults of a file, the claims, two users, and no
name, value or date of the file in a line or an answer.

Each read runs in this process on the test's clock; the heartbeat never beats here (its tests are
in `test_health_import_locks.py`). Bounds instead of sleeps: a hang fails.
"""

import asyncio
import threading
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import structlog
from arq import Retry
from fastapi import FastAPI
from prometheus_client import REGISTRY
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import Clock
from tests.support.accounts import Account, create_user, signed_in
from tests.support.apple_health import BOUND_S, rows_of
from tests.support.health_export import (
    BODY_MASS,
    ENERGY,
    STEPS,
    MadeUp,
    health_xml,
    record,
    write_export,
)
from tests.support.health_imports import add_queued, files_of, import_deps, import_row
from trainsync.core.settings import Settings
from trainsync.modules.apple_health import import_job
from trainsync.modules.apple_health.export_read import read_export
from trainsync.modules.apple_health.import_job import ImportInterruptedError, run_read
from trainsync.modules.apple_health.import_schemas import IMPORTS_PATH
from trainsync.modules.apple_health.models import MAX_READS, HealthImport, ImportState
from trainsync.modules.apple_health.tasks import HEALTH_IMPORT_CTX_KEY, health_import_read
from trainsync.modules.apple_health.upload import import_dir
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.stats.models import UserDataVersion

MADE_UP = 100_000
ISTANBUL = timezone(timedelta(hours=3))  # no daylight saving since 2016
NEW_YORK_SUMMER = timezone(timedelta(hours=-4))


@pytest.fixture(scope="module")
def made_up(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    return MadeUp(MADE_UP).write(tmp_path_factory.mktemp("exports") / "export.zip").read_bytes()


def deps(app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> Any:
    settings: Settings = app.state.settings
    return import_deps(sessionmaker, settings, clock)


async def data_version(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(UserDataVersion.version).where(UserDataVersion.user_id == user_id)
        )
    return int(found or 0)


def stored(counts: dict[str, Any]) -> dict[str, int]:
    """Per kind of sample, what the read handed to the database: inserted and known."""
    return {kind: c["inserted"] + c["known"] for kind, c in counts["samples"].items()}


# ---------------------------------------------------------------- acceptance 2


async def test_the_same_export_again_inserts_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    made_up: bytes,
) -> None:
    root = files_of(app)
    first = await add_queued(sessionmaker, root, alice.id, made_up, clock())
    assert await run_read(deps(app, sessionmaker, clock), first) == "done"
    once = await rows_of(sessionmaker, alice)
    version = await data_version(sessionmaker, alice.id)
    counts = (await import_row(sessionmaker, first)).counts
    assert set(counts["samples"]) == {
        "weight",
        "body_fat_pct",
        "lean_mass_kg",
        "height_cm",
        "resting_hr",
    }
    assert all(c["inserted"] > 0 for c in counts["samples"].values())
    assert sum(c["inserted"] for c in counts["samples"].values()) == len(once.samples)
    assert set(counts["totals"]) == {"steps", "active_kcal"}
    assert all(c["inserted"] == c["days"] > 0 for c in counts["totals"].values())
    assert sum(c["days"] for c in counts["totals"].values()) == len(once.totals)
    assert counts["repeats"] > 0

    clock.advance(hours=1)
    second = await add_queued(sessionmaker, root, alice.id, made_up, clock())
    assert await run_read(deps(app, sessionmaker, clock), second) == "done"
    again = (await import_row(sessionmaker, second)).counts
    assert {k: c["inserted"] for k, c in again["samples"].items()} == dict.fromkeys(
        counts["samples"], 0
    )
    assert stored(again) == stored(counts)
    assert again["totals"] == {
        kind: {"days": c["days"], "inserted": 0, "updated": 0}
        for kind, c in counts["totals"].items()
    }
    assert (again["repeats"], again["left_out"]) == (counts["repeats"], counts["left_out"])
    assert await rows_of(sessionmaker, alice) == once
    assert await data_version(sessionmaker, alice.id) == version


def _near_midnight(offset: timezone) -> bytes:
    """Alice's local midnight of 2026-10-01 in Istanbul is 21:00 UTC: a weight and the records of
    steps and energy 30 minutes before it and 30 minutes after it, written at `offset`."""
    before = datetime(2026, 9, 30, 20, 30, tzinfo=UTC).astimezone(offset)
    after = datetime(2026, 9, 30, 21, 30, tzinfo=UTC).astimezone(offset)
    lines = []
    for moment, weight, steps, energy in (
        (before, "80.10", "1000", "100"),
        (after, "80.20", "2000", "250"),
    ):
        end = moment + timedelta(minutes=10)
        lines += [
            record(BODY_MASS, weight, "kg", moment),
            record(STEPS, steps, "count", moment, end, source="Telefon"),
            record(ENERGY, energy, "Cal", moment, end, source="Telefon"),
        ]
    return health_xml(lines, offset=offset.tzname(None).replace("UTC", "").replace(":", ""))


async def test_the_same_history_at_another_offset_changes_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    tmp_path: Path,
) -> None:
    """The offset of the export places a moment, and the account's zone gives its day: the dates
    written at -0400 put both moments on 30 September, Istanbul does not."""
    root = files_of(app)
    days = {}
    for number, offset in enumerate((ISTANBUL, NEW_YORK_SUMMER)):
        data = write_export(tmp_path / f"{number}.zip", _near_midnight(offset)).read_bytes()
        import_id = await add_queued(sessionmaker, root, alice.id, data, clock())
        assert await run_read(deps(app, sessionmaker, clock), import_id) == "done"
        days[number] = (await import_row(sessionmaker, import_id)).counts
        clock.advance(minutes=1)
    assert days[0]["samples"] == {"weight": {"inserted": 2, "known": 0}}
    assert days[1]["samples"] == {"weight": {"inserted": 0, "known": 2}}
    assert days[0]["totals"] == {
        kind: {"days": 2, "inserted": 2, "updated": 0} for kind in ("steps", "active_kcal")
    }
    assert days[1]["totals"] == {
        kind: {"days": 2, "inserted": 0, "updated": 0} for kind in ("steps", "active_kcal")
    }
    rows = await rows_of(sessionmaker, alice)
    assert [(t.kind, t.day, t.value, t.source) for t in rows.totals] == [
        ("active_kcal", date(2026, 9, 30), Decimal("100.00"), "apple_health_export"),
        ("active_kcal", date(2026, 10, 1), Decimal("250.00"), "apple_health_export"),
        ("steps", date(2026, 9, 30), Decimal("1000.00"), "apple_health_export"),
        ("steps", date(2026, 10, 1), Decimal("2000.00"), "apple_health_export"),
    ]
    assert [(s.measured_at, s.value, s.source) for s in rows.samples] == [
        (datetime(2026, 9, 30, 20, 30, tzinfo=UTC), Decimal("80.10"), "apple_health_export"),
        (datetime(2026, 9, 30, 21, 30, tzinfo=UTC), Decimal("80.20"), "apple_health_export"),
    ]


async def test_a_run_stopped_halfway_and_run_again_writes_what_one_run_writes(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    made_up: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The worker stops while the thread has read half the file: the job is cancelled, the thread
    sees the stop flag and nothing is written. The next run reads it again from its start and
    writes what one run of the same file writes for Carol, in Alice's zone."""
    carol = await create_user(sessionmaker, "carol@example.com", timezone="Europe/Istanbul")
    root = files_of(app)
    import_id = await add_queued(sessionmaker, root, alice.id, made_up, clock())
    loop = asyncio.get_running_loop()
    halfway, release = asyncio.Event(), threading.Event()

    def halting(*args: Any, progress: Any, **kwargs: Any) -> Any:
        def at(position: int) -> None:
            progress(position)
            if position >= len(made_up) // 2 and not release.is_set():
                loop.call_soon_threadsafe(halfway.set)
                release.wait(BOUND_S)

        return read_export(*args, progress=at, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(import_job, "read_export", halting)
        running = asyncio.create_task(run_read(deps(app, sessionmaker, clock), import_id))
        try:
            async with asyncio.timeout(BOUND_S):
                await halfway.wait()
            running.cancel()
        finally:
            release.set()
        async with asyncio.timeout(BOUND_S):
            with pytest.raises(asyncio.CancelledError):
                await running
    stopped = await import_row(sessionmaker, import_id)
    assert (stopped.state, stopped.attempts, stopped.counts) == ("reading", 1, {})
    nothing = await rows_of(sessionmaker, alice)
    assert (nothing.samples, nothing.totals) == ([], [])

    clock.advance(minutes=30)
    assert await run_read(deps(app, sessionmaker, clock), import_id) == "done"
    again = await import_row(sessionmaker, import_id)
    assert (again.state, again.attempts, again.started_at) == ("done", 2, clock())

    once = await add_queued(sessionmaker, root, carol.id, made_up, clock())
    assert await run_read(deps(app, sessionmaker, clock), once) == "done"
    assert again.counts == (await import_row(sessionmaker, once)).counts
    assert await rows_of(sessionmaker, alice) == await rows_of(sessionmaker, carol)
    assert not import_dir(root, import_id).exists()


def _steps(path: Path, *values: str) -> bytes:
    """The records of steps of one source on 1 October in Istanbul, an hour apart."""
    start = datetime(2026, 10, 1, 9, 0, tzinfo=ISTANBUL)
    lines = [
        record(STEPS, value, "count", moment, moment + timedelta(minutes=5), source="Telefon")
        for n, value in enumerate(values)
        for moment in [start + timedelta(hours=n)]
    ]
    return write_export(path, health_xml(lines)).read_bytes()


async def test_of_two_totals_of_a_day_from_exports_the_larger_stays(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    tmp_path: Path,
) -> None:
    """A later export that counts more steps that day takes the place of the stored total
    (`updated`); one that counts fewer, or as many, changes nothing (Fixed by the lead, point
    10)."""
    root = files_of(app)
    found = []
    for number, values in enumerate((("1000",), ("1000", "500"), ("1200",), ("1500",))):
        data = _steps(tmp_path / f"{number}.zip", *values)
        import_id = await add_queued(sessionmaker, root, alice.id, data, clock())
        assert await run_read(deps(app, sessionmaker, clock), import_id) == "done"
        found.append((await import_row(sessionmaker, import_id)).counts["totals"])
        clock.advance(minutes=1)
    assert found == [
        {"steps": {"days": 1, "inserted": 1, "updated": 0}},
        {"steps": {"days": 1, "inserted": 0, "updated": 1}},
        {"steps": {"days": 1, "inserted": 0, "updated": 0}},
        {"steps": {"days": 1, "inserted": 0, "updated": 0}},
    ]
    rows = await rows_of(sessionmaker, alice)
    assert [(t.day, t.value) for t in rows.totals] == [(date(2026, 10, 1), Decimal("1500.00"))]


# ---------------------------------------------------------------- the day, two users


async def test_the_day_of_a_record_is_its_local_day_in_each_account_s_zone(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    tmp_path: Path,
) -> None:
    """Alice in Istanbul, Bob in Los Angeles, the same file: 23:30 UTC is the next day for her and
    the same day for him; noon UTC is the same day for both."""
    late = datetime(2026, 10, 17, 23, 30, tzinfo=UTC)
    noon = datetime(2026, 10, 17, 12, 0, tzinfo=UTC)
    lines = [
        record(STEPS, "500", "count", late, late + timedelta(minutes=5), source="Telefon"),
        record(STEPS, "300", "count", noon, noon + timedelta(minutes=5), source="Telefon"),
        record(BODY_MASS, "70.5", "kg", late),
    ]
    data = write_export(tmp_path / "export.zip", health_xml(lines, offset="+0000")).read_bytes()
    root = files_of(app)
    for user in (alice, bob):
        import_id = await add_queued(sessionmaker, root, user.id, data, clock())
        assert await run_read(deps(app, sessionmaker, clock), import_id) == "done"
    hers, his = await rows_of(sessionmaker, alice), await rows_of(sessionmaker, bob)
    assert [(t.day, t.value) for t in hers.totals] == [
        (date(2026, 10, 17), Decimal("300.00")),
        (date(2026, 10, 18), Decimal("500.00")),
    ]
    assert [(t.day, t.value) for t in his.totals] == [(date(2026, 10, 17), Decimal("800.00"))]
    assert hers.samples == his.samples  # a sample keeps its moment: two rows, one of each user


async def test_two_users_with_the_same_export_have_rows_of_their_own(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    tmp_path: Path,
) -> None:
    """Carol, in Alice's zone, imports the same file first: Alice's import inserts every row all
    the same, and Carol's rows stay as they were."""
    carol = await create_user(sessionmaker, "carol@example.com", timezone="Europe/Istanbul")
    data = write_export(tmp_path / "e.zip", _near_midnight(ISTANBUL)).read_bytes()
    root = files_of(app)
    theirs = await add_queued(sessionmaker, root, carol.id, data, clock())
    assert await run_read(deps(app, sessionmaker, clock), theirs) == "done"
    before = await rows_of(sessionmaker, carol)
    hers = await add_queued(sessionmaker, root, alice.id, data, clock())
    assert await run_read(deps(app, sessionmaker, clock), hers) == "done"
    counts = (await import_row(sessionmaker, hers)).counts
    assert counts["samples"] == {"weight": {"inserted": 2, "known": 0}}
    assert {c["inserted"] for c in counts["totals"].values()} == {2}
    assert await rows_of(sessionmaker, alice) == before == await rows_of(sessionmaker, carol)


# ---------------------------------------------------------------- faults of the file


async def test_a_damaged_file_stores_the_samples_before_its_fault_and_no_total(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    tmp_path: Path,
) -> None:
    data = MadeUp(20_000, ios16_fault=True).write(tmp_path / "ios16.zip").read_bytes()
    root = files_of(app)
    import_id = await add_queued(sessionmaker, root, alice.id, data, clock())
    clock.advance(minutes=1)
    assert await run_read(deps(app, sessionmaker, clock), import_id) == "failed"
    row = await import_row(sessionmaker, import_id)
    assert (row.state, row.error, row.token_hash, row.finished_at) == (
        "failed",
        "damaged_ios16",
        None,
        clock(),
    )
    assert 0 < row.read_bytes < row.size_bytes
    rows = await rows_of(sessionmaker, alice)
    assert rows.totals == []
    assert 0 < len(rows.samples) == sum(c["inserted"] for c in row.counts["samples"].values())
    assert row.counts["totals"] == {}
    assert not import_dir(root, import_id).exists()


async def test_a_file_that_is_no_zip_fails_and_stores_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
) -> None:
    import_id = await add_queued(
        sessionmaker, files_of(app), alice.id, b"not a zip, " * 1000, clock()
    )
    assert await run_read(deps(app, sessionmaker, clock), import_id) == "failed"
    row = await import_row(sessionmaker, import_id)
    assert (row.state, row.error, row.counts) == (
        "failed",
        "not_a_zip",
        {"samples": {}, "totals": {}, "repeats": 0, "left_out": {}},
    )
    rows = await rows_of(sessionmaker, alice)
    assert (rows.samples, rows.totals) == ([], [])


# ---------------------------------------------------------------- the claim


async def _set(
    sessionmaker: async_sessionmaker[AsyncSession], import_id: int, **values: object
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HealthImport).where(HealthImport.id == import_id).values(**values)
        )


async def test_the_claim_after_the_third_fails_the_import(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    made_up: bytes,
) -> None:
    """A file that stopped the read three times is not read a fourth time; the third claim
    still reads it."""
    root = files_of(app)
    import_id = await add_queued(sessionmaker, root, alice.id, made_up, clock())
    await _set(sessionmaker, import_id, state="reading", attempts=MAX_READS, heartbeat_at=clock())
    assert await run_read(deps(app, sessionmaker, clock), import_id) == "stopped_too_often"
    row = await import_row(sessionmaker, import_id)
    assert (row.state, row.error, row.attempts, row.token_hash, row.finished_at) == (
        "failed",
        "stopped_too_often",
        MAX_READS + 1,
        None,
        clock(),
    )
    assert not import_dir(root, import_id).exists()
    assert await rows_of(sessionmaker, alice) == ((None, [], []))

    third = await add_queued(sessionmaker, root, alice.id, made_up, clock())
    await _set(sessionmaker, third, state="reading", attempts=MAX_READS - 1, heartbeat_at=clock())
    assert await run_read(deps(app, sessionmaker, clock), third) == "done"
    assert (await import_row(sessionmaker, third)).attempts == MAX_READS


@pytest.mark.parametrize(
    ("state", "outcome", "kept"),
    [
        (ImportState.UPLOADING, "not_queued", True),
        (ImportState.CANCELLED, "ended", False),
        (ImportState.DONE, "ended", False),
    ],
)
async def test_an_import_that_is_not_queued_is_not_read(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    state: ImportState,
    outcome: str,
    kept: bool,
) -> None:
    """An upload that goes on keeps its file; an import that ended loses what is left of it."""
    root = files_of(app)
    import_id = await add_queued(sessionmaker, root, alice.id, b"PK\x03\x04", clock())
    ended = state is not ImportState.UPLOADING
    await _set(
        sessionmaker,
        import_id,
        state=state.value,
        token_hash=None if ended else b"\x01" * 32,
        finished_at=clock() if ended else None,
        received_bytes=4 if state is ImportState.DONE else 0,
    )
    assert await run_read(deps(app, sessionmaker, clock), import_id) == outcome
    row = await import_row(sessionmaker, import_id)
    assert (row.state, row.attempts) == (state.value, 0)
    assert import_dir(root, import_id).exists() is kept


async def test_an_import_that_is_gone_leaves_no_directory(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    root = files_of(app)
    import_id = await add_queued(sessionmaker, root, alice.id, b"PK\x03\x04", clock())
    async with sessionmaker.begin() as session:
        await session.delete(await session.get(HealthImport, import_id))
    assert await run_read(deps(app, sessionmaker, clock), import_id) == "gone"
    assert not import_dir(root, import_id).exists()


# ---------------------------------------------------------------- the job, its metric, its lines

CANARY = "Canary7f3a"


VALUE = "71.7171"


def _canary_export(path: Path, *, damaged: bool = False) -> bytes:
    """A source's name, the main XML's name and a value that hold the canary; `damaged` ends it
    with a record that is not well-formed."""
    moment = datetime(2026, 10, 1, 8, 0, tzinfo=ISTANBUL)
    lines = [
        record(BODY_MASS, VALUE, "kg", moment, source=f"{CANARY} Scale"),
        record(STEPS, "7171", "count", moment, moment + timedelta(minutes=3), source=CANARY),
    ]
    if damaged:
        lines.append(record(BODY_MASS, "70\x0b", "kg", moment, source=CANARY))
    name = f"apple_health_export/{CANARY}.xml"
    return write_export(path, health_xml(lines), name=name).read_bytes()


def _runs(outcome: str) -> float:
    return REGISTRY.get_sample_value("health_import_runs_total", {"outcome": outcome}) or 0.0


def _reads() -> float:
    return REGISTRY.get_sample_value("health_import_read_seconds_count") or 0.0


async def test_the_job_counts_its_outcome_and_no_line_or_answer_holds_the_file(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Done, failed, and a fault of the database whose text holds the canary: the job tries
    again by arq's `Retry`, and the next attempt reads the file again. Each of the three reads
    ended before its writes, so each is timed."""
    root = files_of(app)
    ctx = {HEALTH_IMPORT_CTX_KEY: deps(app, sessionmaker, clock), "job_id": "health_import:1"}
    data = _canary_export(tmp_path / "canary.zip")
    damaged = _canary_export(tmp_path / "damaged.zip", damaged=True)
    done, interrupted, reads = _runs("done"), _runs("interrupted"), _reads()
    import_id = await add_queued(sessionmaker, root, alice.id, data, clock())

    async def broken(*args: object, **kwargs: object) -> int:
        raise DBAPIError(f"INSERT {CANARY}", {"value": CANARY}, Exception(CANARY))

    with structlog.testing.capture_logs() as logs:
        with monkeypatch.context() as patch:
            patch.setattr(BodyMeasurementRepository, "put_samples", broken)
            with pytest.raises(Retry):
                await health_import_read(ctx, import_id)
        assert _runs("interrupted") == interrupted + 1
        assert (await import_row(sessionmaker, import_id)).attempts == 1
        assert await health_import_read(ctx, import_id) == "done"
        assert _runs("done") == done + 1
        assert (await import_row(sessionmaker, import_id)).attempts == 2
        failing = await add_queued(sessionmaker, root, alice.id, damaged, clock())
        assert await health_import_read(ctx, failing) == "failed"
    assert _reads() == reads + 3
    events = [line["event"] for line in logs]
    assert events == [
        "health_import_started",
        "health_import_interrupted",
        "health_import_started",
        "health_import_done",
        "health_import_started",
        "health_import_failed",
    ]
    assert logs[1]["error"] == "DBAPIError"
    assert logs[5]["code"] == "damaged"
    for line in logs:
        assert CANARY not in repr(line), line
        assert VALUE not in repr(line), line
    async with signed_in(app, alice) as api:
        for answer in (await api.get(IMPORTS_PATH), await api.get(f"{IMPORTS_PATH}/{failing}")):
            assert answer.status_code == 200
            assert CANARY not in answer.text
            assert VALUE not in answer.text


async def test_a_fault_of_the_disk_while_the_import_is_being_read_is_tried_again(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    made_up: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The file is gone while the import is still `reading`: no fault of the file, so the read
    is tried again. One that was cancelled meanwhile is not, and its directory goes."""
    root = files_of(app)
    import_id = await add_queued(sessionmaker, root, alice.id, made_up, clock())
    import_dir(root, import_id).joinpath("upload.zip").unlink()
    with pytest.raises(ImportInterruptedError) as raised:
        await run_read(deps(app, sessionmaker, clock), import_id)
    assert raised.value.error == "FileNotFoundError"
    assert (await import_row(sessionmaker, import_id)).state == "reading"
    assert import_dir(root, import_id).exists()

    loop = asyncio.get_running_loop()
    cancel = _set(sessionmaker, import_id, state="cancelled", token_hash=None, finished_at=clock())

    def cancelled_meanwhile(*args: object, **kwargs: object) -> None:
        asyncio.run_coroutine_threadsafe(cancel, loop).result(BOUND_S)
        raise FileNotFoundError

    monkeypatch.setattr(import_job, "read_export", cancelled_meanwhile)
    assert await run_read(deps(app, sessionmaker, clock), import_id) == "ended"
    assert not import_dir(root, import_id).exists()
