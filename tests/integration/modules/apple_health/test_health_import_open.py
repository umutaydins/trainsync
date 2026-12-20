"""P9.3, ADR 0050: opening an import of an Apple Health export. Shown once: where to send the file
and the token to send it with, stored as its SHA-256; the import's directory and its empty file are
made with its row. Refused, in this order: a file above `HEALTH_IMPORT_MAX_BYTES`, a second import
that has not ended, a fourth open in 24 hours, the files of all users above
`HEALTH_IMPORT_TOTAL_BYTES`, a disk that would keep less than 256 MiB free.

Two users wherever something is counted. Invented values only.
"""

import hashlib
import os
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import NOW, PUBLIC_BASE, Clock
from tests.support.accounts import BASE_URL, Account, login, signed_in
from tests.support.health_imports import add_import, files_of, open_through_api
from trainsync.core.settings import MIB, Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.apple_health import import_router
from trainsync.modules.apple_health.import_repository import ImportRepository
from trainsync.modules.apple_health.import_schemas import (
    FREE_BYTES_KEPT,
    IMPORT_OPEN,
    IMPORTS_PATH,
    NO_ROOM,
    PIECE_BYTES,
    TOO_MANY_IMPORTS,
    file_too_large,
)
from trainsync.modules.apple_health.models import (
    ENDED_STATES,
    OPEN_STATES,
    HealthImport,
    ImportState,
)


@pytest.fixture
async def small(integration_settings: Settings, clock: Clock) -> AsyncIterator[FastAPI]:
    """An app whose bounds are a file of 2 MiB and 3 MiB of files together."""
    app = create_app(
        integration_settings.model_copy(
            update={
                "public_api_base_url": PUBLIC_BASE,
                "health_import_max_bytes": 2 * MIB,
                "health_import_total_bytes": 3 * MIB,
            }
        )
    )
    app.state.clock = clock
    async with LifespanManager(app):
        yield app


async def open_import(app: FastAPI, account: Account, size: int) -> httpx.Response:
    async with signed_in(app, account) as api:
        return await api.post(IMPORTS_PATH, json={"size": size})


async def rows(sessionmaker: async_sessionmaker[AsyncSession]) -> list[HealthImport]:
    async with sessionmaker() as session:
        return list(await session.scalars(select(HealthImport).order_by(HealthImport.id)))


async def cancel(app: FastAPI, account: Account, import_id: int) -> None:
    async with signed_in(app, account) as api:
        assert (await api.delete(f"{IMPORTS_PATH}/{import_id}")).status_code == 204


def entries(app: FastAPI) -> list[str]:
    return sorted(path.name for path in files_of(app).iterdir())


async def test_an_open_answers_once_where_and_with_what_to_send(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    with structlog.testing.capture_logs() as logs:
        response = await open_import(app, alice, 104_857_600)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    import_id = body["id"]
    scheme, token = body["authorization"].split(" ")
    assert (scheme, len(token)) == ("Bearer", 43)
    assert body == {
        "id": import_id,
        "state": "uploading",
        "size": 104_857_600,
        "received": 0,
        "piece_bytes": PIECE_BYTES,
        "upload_url": f"{PUBLIC_BASE}/v1/health/imports/{import_id}",
        "authorization": f"Bearer {token}",
        "expires_at": "2026-10-19T09:10:20Z",
    }
    [row] = await rows(sessionmaker)
    assert (row.user_id, row.state, row.size_bytes) == (alice.id, "uploading", 104_857_600)
    assert row.token_hash == hashlib.sha256(token.encode()).digest()
    assert (row.created_at, row.expires_at) == (NOW, NOW + timedelta(hours=24))
    async with sessionmaker() as session:
        [stored] = await session.scalars(text("SELECT row_to_json(t)::text FROM health_imports t"))
    assert token not in stored
    assert token.encode().hex() not in stored
    # The import's directory and its empty file, named by the id alone.
    upload = files_of(app) / str(import_id) / "upload.zip"
    assert entries(app) == [str(import_id)]
    assert upload.read_bytes() == b""
    if os.name == "posix":
        assert (upload.parent.stat().st_mode & 0o777, upload.stat().st_mode & 0o777) == (
            0o700,
            0o600,
        )
    assert [line for line in logs if line["event"] == "health_import_opened"] == [
        {
            "event": "health_import_opened",
            "log_level": "info",
            "user_id": alice.id,
            "import_id": import_id,
            "size": 104_857_600,
        }
    ]
    assert token not in repr(logs)


@pytest.mark.parametrize(("size", "status"), [(2 * MIB, 201), (2 * MIB + 1, 413)])
async def test_a_file_is_taken_up_to_its_bound(
    small: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    size: int,
    status: int,
) -> None:
    response = await open_import(small, alice, size)
    assert response.status_code == status
    if status == 413:
        assert response.json() == {"code": "too_large", "detail": file_too_large(2 * MIB)}
        assert (await rows(sessionmaker), entries(small)) == ([], [])


@pytest.mark.parametrize("state", OPEN_STATES)
async def test_a_user_has_one_import_that_has_not_ended(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    state: ImportState,
) -> None:
    """Bob's has nothing to do with Alice's."""
    alices, _ = await add_import(sessionmaker, alice.id, NOW, state)
    await add_import(sessionmaker, bob.id, NOW, state)
    with structlog.testing.capture_logs() as logs:
        response = await open_import(app, alice, 1024)
    assert (response.status_code, response.json()) == (
        409,
        {"code": "import_open", "detail": IMPORT_OPEN, "id": alices},
    )
    refused = {"status": 409, "code": "import_open"}
    assert {"event": "health_import_refused", "log_level": "info", **refused} in logs
    assert len(await rows(sessionmaker)) == 2
    assert entries(app) == []


@pytest.mark.parametrize("state", ENDED_STATES)
async def test_an_import_that_has_ended_does_not_stand_in_the_way(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, state: ImportState
) -> None:
    await add_import(sessionmaker, alice.id, NOW - timedelta(hours=25), state)
    assert (await open_import(app, alice, 1024)).status_code == 201


async def test_at_most_three_opens_in_24_hours(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
) -> None:
    """Counted from the opens of the last 24 hours, however they went on; Bob's are his own."""
    first = clock.now
    for _ in range(3):
        await cancel(app, alice, (await open_through_api(app, alice, 1024))[0])
        clock.advance(hours=1)
    for _ in range(3):
        await cancel(app, bob, (await open_through_api(app, bob, 1024))[0])
    expected = {"code": "too_many_imports", "detail": TOO_MANY_IMPORTS}
    for moment, wait in (
        (first + timedelta(hours=3), 21 * 3600),
        (first + timedelta(hours=24, seconds=-1), 1),
        (first + timedelta(hours=24, microseconds=-1), 1),
    ):
        clock.now = moment
        refused = await open_import(app, alice, 1024)
        assert (refused.status_code, refused.json()) == (429, expected)
        assert refused.headers["retry-after"] == str(wait)
    clock.now = first + timedelta(hours=24)
    assert (await open_import(app, alice, 1024)).status_code == 201
    assert len(await rows(sessionmaker)) == 7


@pytest.mark.parametrize(("alices", "status"), [(MIB, 201), (MIB + 1, 503)])
async def test_the_files_of_every_user_share_a_bound(
    small: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    alices: int,
    status: int,
) -> None:
    """Bob's open file of 2 MiB and Alice's together against 3 MiB; an import that has ended
    holds no file and counts for nothing."""
    bobs, _ = await open_through_api(small, bob, 2 * MIB)
    await add_import(sessionmaker, alice.id, NOW - timedelta(hours=25), ImportState.DONE)
    response = await open_import(small, alice, alices)
    assert response.status_code == status
    if status == 503:
        assert response.json() == {"code": "no_room", "detail": NO_ROOM}
        assert response.headers["retry-after"] == "3600"
        assert entries(small) == [str(bobs)]
        await cancel(small, bob, bobs)
        assert (await open_import(small, alice, alices)).status_code == 201


@pytest.mark.parametrize(("spare", "status"), [(0, 201), (-1, 503)])
async def test_an_open_keeps_256_mib_of_the_disk_free(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
    spare: int,
    status: int,
) -> None:
    seen: list[Path] = []

    def free(root: Path) -> int:
        seen.append(root)
        return 1024 + FREE_BYTES_KEPT + spare

    monkeypatch.setattr(import_router, "free_bytes", free)
    response = await open_import(app, alice, 1024)
    assert response.status_code == status
    assert seen == [files_of(app)]
    if status == 503:
        assert response.json() == {"code": "no_room", "detail": NO_ROOM}
        assert response.headers["retry-after"] == "3600"
        assert (await rows(sessionmaker), entries(app)) == ([], [])


async def test_two_opens_at_once_leave_one(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """The second passed the look for an open import before the first was committed: the
    database's unique index refuses it."""
    first, _ = await open_through_api(app, alice, 1024)

    real = ImportRepository.open_one
    calls: list[int] = []

    async def none_yet(self: ImportRepository) -> HealthImport | None:
        """Nothing at the first look, as for the second of two opens at once."""
        calls.append(1)
        return None if len(calls) == 1 else await real(self)

    monkeypatch.setattr(ImportRepository, "open_one", none_yet)
    response = await open_import(app, alice, 2048)
    assert (response.status_code, response.json()) == (
        409,
        {"code": "import_open", "detail": IMPORT_OPEN, "id": first},
    )
    assert [row.id for row in await rows(sessionmaker)] == [first]
    assert entries(app) == [str(first)]


async def test_an_open_that_fails_leaves_neither_row_nor_directory(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """The directory is made, then the file cannot be: the row goes with the transaction, and the
    directory with it."""

    def half(root: Path, import_id: int) -> None:
        (root / str(import_id)).mkdir()
        raise PermissionError("made up")

    monkeypatch.setattr(import_router, "make_upload", half)
    session_token = (await login(app, alice))["token"]
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"Authorization": f"Bearer {session_token}"}
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL, headers=headers) as api:
        response = await api.post(IMPORTS_PATH, json={"size": 1024})
    assert response.status_code == 500
    assert (await rows(sessionmaker), entries(app)) == ([], [])


async def test_an_import_that_has_not_ended_is_named_before_the_count_of_opens(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """Three opens in the last hours, the last still uploading: what to do is to go on with it,
    not to wait a day."""
    for hours, state in ((3, ImportState.CANCELLED), (2, ImportState.EXPIRED)):
        await add_import(sessionmaker, alice.id, NOW - timedelta(hours=hours), state)
    current, _ = await add_import(sessionmaker, alice.id, NOW - timedelta(hours=1))
    response = await open_import(app, alice, 1024)
    assert (response.status_code, response.json()) == (
        409,
        {"code": "import_open", "detail": IMPORT_OPEN, "id": current},
    )
