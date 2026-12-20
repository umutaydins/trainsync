"""P9.3, ADR 0050, and the lead's added criterion: the file of an import is gone when the user
cancels it, when the account is deleted, after the read's success and its failure, when the upload
runs out and at the purge, and the files of other imports stay. Each with the sweep's removal of
directories that belong to no import held off, so that the step itself is what removes it.

The routes of a signed-in user (`/v1/me/apple-health/imports`): the list, one import, a cancel and
a new token, each a user's own. Two users wherever something is read or changed.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import structlog
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import NOW, Clock
from tests.support.accounts import PASSWORD, Account, signed_in
from tests.support.health_export import BODY_MASS, health_xml, record, write_export
from tests.support.health_imports import (
    add_import,
    add_queued,
    files_of,
    import_deps,
    open_through_api,
    put_piece,
)
from trainsync.modules.apple_health import import_sweep
from trainsync.modules.apple_health.import_job import run_read
from trainsync.modules.apple_health.import_schemas import (
    COUNTS_EXAMPLE,
    FAULT_TEXTS,
    IMPORT_ENDED,
    IMPORTS_PATH,
    NOT_UPLOADING,
    UPLOAD_HOURS,
)
from trainsync.modules.apple_health.import_sweep import sweep
from trainsync.modules.apple_health.models import (
    ENDED_STATES,
    HealthImport,
    ImportFault,
    ImportState,
)
from trainsync.modules.apple_health.upload import make_upload
from trainsync.modules.users.lifecycle import purge


def dirs(app: FastAPI) -> list[str]:
    return sorted(path.name for path in files_of(app).iterdir())


async def state_of(sessionmaker: async_sessionmaker[AsyncSession], import_id: int) -> str:
    async with sessionmaker() as session:
        found = await session.scalar(select(HealthImport.state).where(HealthImport.id == import_id))
    assert found is not None
    return found


# ---------------------------------------------------------------- the files


async def test_a_cancel_ends_the_import_and_its_file_and_leaves_the_others(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    alices, alice_token = await open_through_api(app, alice, 1024)
    bobs, _ = await open_through_api(app, bob, 1024)
    await put_piece(app, alice_token, alices, 0, b"PK\x03\x04")
    assert dirs(app) == sorted([str(alices), str(bobs)])
    with structlog.testing.capture_logs() as logs:
        async with signed_in(app, bob) as api:  # Bob cannot cancel Alice's
            assert (await api.delete(f"{IMPORTS_PATH}/{alices}")).status_code == 404
        async with signed_in(app, alice) as api:
            assert (await api.delete(f"{IMPORTS_PATH}/{alices}")).status_code == 204
    assert dirs(app) == [str(bobs)]
    async with sessionmaker() as session:
        row = await session.scalar(select(HealthImport).where(HealthImport.id == alices))
    assert row is not None
    assert (row.state, row.token_hash, row.finished_at) == ("cancelled", None, NOW)
    assert await state_of(sessionmaker, bobs) == "uploading"
    assert (await put_piece(app, alice_token, alices, 4, b"\x14\x00")).status_code == 401
    assert [line for line in logs if line["event"] == "health_import_cancelled"] == [
        {
            "event": "health_import_cancelled",
            "log_level": "info",
            "user_id": alice.id,
            "import_id": alices,
            "by": "user",
        }
    ]


@pytest.mark.parametrize("state", [ImportState.QUEUED, ImportState.READING])
async def test_an_import_waiting_for_or_in_its_read_can_be_cancelled(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    state: ImportState,
) -> None:
    import_id, _ = await open_through_api(app, alice, 1024)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HealthImport)
            .where(HealthImport.id == import_id)
            .values(state=state.value, received_bytes=1024)
        )
    async with signed_in(app, alice) as api:
        assert (await api.delete(f"{IMPORTS_PATH}/{import_id}")).status_code == 204
    assert (await state_of(sessionmaker, import_id), dirs(app)) == ("cancelled", [])


@pytest.mark.parametrize("state", ENDED_STATES)
async def test_an_import_that_has_ended_is_not_cancelled(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    state: ImportState,
) -> None:
    import_id, _ = await add_import(sessionmaker, alice.id, NOW, state)
    async with signed_in(app, alice) as api:
        refused = await api.delete(f"{IMPORTS_PATH}/{import_id}")
    assert (refused.status_code, refused.json()) == (
        409,
        {"code": "import_ended", "detail": IMPORT_ENDED, "state": state.value},
    )
    assert await state_of(sessionmaker, import_id) == state.value


async def test_the_deletion_of_the_account_ends_its_imports_and_their_files(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    """Bob's import and file stay; an import of Alice's that had ended stays as it was."""
    ended, _ = await add_import(sessionmaker, alice.id, NOW - timedelta(days=2), ImportState.DONE)
    alices, alice_token = await open_through_api(app, alice, 1024)
    bobs, _ = await open_through_api(app, bob, 1024)
    with structlog.testing.capture_logs() as logs:
        async with signed_in(app, alice) as api:
            deleted = await api.request("DELETE", "/v1/me", json={"password": PASSWORD})
    assert deleted.status_code == 204
    assert dirs(app) == [str(bobs)]
    states = [await state_of(sessionmaker, i) for i in (ended, alices, bobs)]
    assert states == ["done", "cancelled", "uploading"]
    assert (await put_piece(app, alice_token, alices, 0, b"PK")).status_code == 401
    assert [line for line in logs if line["event"] == "health_import_cancelled"] == [
        {
            "event": "health_import_cancelled",
            "log_level": "info",
            "user_id": alice.id,
            "import_id": alices,
            "by": "account_deleted",
        }
    ]


@pytest.fixture
def no_strays(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sweep's removal of stray directories held off."""

    async def kept(*args: object) -> int:
        return 0

    monkeypatch.setattr(import_sweep, "_remove_strays", kept)


@pytest.mark.parametrize(("data", "outcome"), [(None, "done"), (b"no zip", "failed")])
async def test_the_read_removes_the_file_when_it_ends(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    tmp_path: Path,
    no_strays: None,
    data: bytes | None,
    outcome: str,
) -> None:
    moment = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
    data = (
        data
        or write_export(
            tmp_path / "e.zip", health_xml([record(BODY_MASS, "70.5", "kg", moment)])
        ).read_bytes()
    )
    alices = await add_queued(sessionmaker, files_of(app), alice.id, data, clock())
    bobs = await add_queued(sessionmaker, files_of(app), bob.id, data, clock())
    assert dirs(app) == sorted([str(alices), str(bobs)])
    deps = import_deps(sessionmaker, app.state.settings, clock)
    assert await run_read(deps, alices) == outcome
    assert dirs(app) == [str(bobs)]


async def test_the_sweep_removes_the_file_of_an_upload_that_ran_out(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    no_strays: None,
) -> None:
    alices, _ = await open_through_api(app, alice, 1024)
    clock.advance(hours=1)
    bobs, _ = await open_through_api(app, bob, 1024)
    clock.advance(hours=UPLOAD_HOURS - 1)
    assert dirs(app) == sorted([str(alices), str(bobs)])
    await sweep(import_deps(sessionmaker, app.state.settings, clock, app.state.job_queue))
    assert dirs(app) == [str(bobs)]
    assert await state_of(sessionmaker, alices) == "expired"


async def test_the_purge_removes_the_files_of_every_import_of_the_user(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    no_strays: None,
) -> None:
    """Also one that the deletion of the account left (its removal failed, or the API stopped
    before it), and one of an import that had ended."""
    alices, _ = await open_through_api(app, alice, 1024)
    ended, _ = await add_import(sessionmaker, alice.id, NOW - timedelta(days=2), ImportState.DONE)
    bobs, _ = await open_through_api(app, bob, 1024)
    async with signed_in(app, alice) as api:
        deleted = await api.request("DELETE", "/v1/me", json={"password": PASSWORD})
    assert deleted.status_code == 204
    for left in (alices, ended):
        make_upload(files_of(app), left)
    assert dirs(app) == sorted([str(alices), str(ended), str(bobs)])

    class Strava:
        async def deauthorize(self, athlete_id: int) -> None:
            raise AssertionError("Alice has no athlete")

    purged = await purge(sessionmaker, Strava(), alice.id, imports_dir=files_of(app))
    assert purged == "purged"
    assert dirs(app) == [str(bobs)]
    assert await state_of(sessionmaker, bobs) == "uploading"


# ---------------------------------------------------------------- the routes of a signed-in user


async def test_the_list_holds_the_user_s_imports_newest_first_for_30_days(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
) -> None:
    old, _ = await add_import(sessionmaker, alice.id, NOW - timedelta(days=40), ImportState.DONE)
    recent, _ = await add_import(
        sessionmaker, alice.id, NOW - timedelta(days=2), ImportState.FAILED
    )
    await add_import(sessionmaker, bob.id, NOW, ImportState.DONE)
    current, _ = await open_through_api(app, alice, 1024)
    async with sessionmaker.begin() as session:  # one ended 30 days ago to the microsecond
        await session.execute(
            update(HealthImport)
            .where(HealthImport.id == old)
            .values(finished_at=NOW - timedelta(days=30, microseconds=-1))
        )
    async with signed_in(app, alice) as api:
        listed = (await api.get(IMPORTS_PATH)).json()["imports"]
        clock.advance(microseconds=1)
        later = (await api.get(IMPORTS_PATH)).json()["imports"]
    assert [i["id"] for i in listed] == [current, recent, old]
    assert [i["id"] for i in later] == [current, recent]
    failed = listed[1]
    assert (failed["state"], failed["error"]) == ("failed", "damaged")
    assert failed["error_text"] == FAULT_TEXTS[ImportFault.DAMAGED]
    assert listed[0]["error"] is None
    assert listed[0]["error_text"] is None


async def test_one_import_is_the_user_s_own(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    import_id, _ = await open_through_api(app, alice, 1024)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HealthImport).where(HealthImport.id == import_id).values(counts=COUNTS_EXAMPLE)
        )
    async with signed_in(app, alice) as api:
        mine = await api.get(f"{IMPORTS_PATH}/{import_id}")
    async with signed_in(app, bob) as api:
        his = await api.get(f"{IMPORTS_PATH}/{import_id}")
        missing = await api.get(f"{IMPORTS_PATH}/{import_id + 1000}")
    assert mine.status_code == 200
    assert mine.json() == {
        "id": import_id,
        "state": "uploading",
        "size": 1024,
        "received": 0,
        "read": 0,
        "attempts": 0,
        "created_at": "2026-10-18T09:10:20Z",
        "expires_at": "2026-10-19T09:10:20Z",
        "uploaded_at": None,
        "started_at": None,
        "finished_at": None,
        "counts": COUNTS_EXAMPLE,
        "error": None,
        "error_text": None,
    }
    assert [(r.status_code, r.json()) for r in (his, missing)] == [
        (404, {"detail": "import not found"})
    ] * 2


@pytest.mark.parametrize(
    "case", ["queued", "reading", "done", "cancelled", "run out", "run out, not yet swept"]
)
async def test_a_new_token_is_only_for_an_upload_that_goes_on(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    case: str,
) -> None:
    states = {"run out": ImportState.EXPIRED, "run out, not yet swept": ImportState.UPLOADING}
    import_id, _ = await add_import(
        sessionmaker, alice.id, NOW, states.get(case) or ImportState(case)
    )
    if case.startswith("run out"):
        clock.advance(hours=24)
    async with signed_in(app, alice) as api:
        refused = await api.post(f"{IMPORTS_PATH}/{import_id}/token")
    assert (refused.status_code, refused.json()) == (
        409,
        {"code": "not_uploading", "detail": NOT_UPLOADING},
    )


async def test_a_new_token_is_the_user_s_own(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
) -> None:
    import_id, token = await open_through_api(app, alice, 1024)
    async with signed_in(app, bob) as api:
        his = await api.post(f"{IMPORTS_PATH}/{import_id}/token")
    assert (his.status_code, his.json()) == (404, {"detail": "import not found"})
    clock.advance(hours=24, microseconds=-1)
    async with signed_in(app, alice) as api:
        mine = await api.post(f"{IMPORTS_PATH}/{import_id}/token")
    assert mine.status_code == 201
    assert (await put_piece(app, token, import_id, 0, b"PK")).status_code == 401
    assert (
        await put_piece(app, mine.json()["authorization"], import_id, 0, b"PK")
    ).status_code == 200
