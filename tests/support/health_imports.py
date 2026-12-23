"""Imports of an Apple Health export for tests (P9.3): a row written straight into the table, with
the token of its upload, an import opened and sent through the API, a piece whose request stays open
(M8), and one queued for the worker's read with what the read needs."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, client, signed_in
from tests.support.apple_health import BOUND_S
from trainsync.core.security import new_token, token_hash
from trainsync.core.settings import Settings
from trainsync.modules.apple_health.import_job import HealthImportDeps
from trainsync.modules.apple_health.import_schemas import IMPORTS_PATH, UPLOAD_HOURS, UPLOAD_PATH
from trainsync.modules.apple_health.models import (
    ENDED_STATES,
    OPEN_STATES,
    HealthImport,
    ImportFault,
    ImportState,
)
from trainsync.modules.apple_health.upload import make_upload, upload_file

SIZE = 3 * 1024 * 1024


async def add_import(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    opened_at: datetime,
    state: ImportState = ImportState.UPLOADING,
) -> tuple[int, str]:
    """An import of `user_id`'s, opened at `opened_at`, as its state allows it to be: its id, and
    the header value of its token (made and never stored where its import has ended)."""
    token = new_token()
    whole = state in (ImportState.QUEUED, ImportState.READING, ImportState.DONE)
    row = HealthImport(
        user_id=user_id,
        state=state.value,
        token_hash=token_hash(token) if state in OPEN_STATES else None,
        size_bytes=SIZE,
        received_bytes=SIZE if whole else 0,
        created_at=opened_at,
        expires_at=opened_at + timedelta(hours=UPLOAD_HOURS),
        finished_at=opened_at + timedelta(minutes=5) if state in ENDED_STATES else None,
        error=ImportFault.DAMAGED.value if state is ImportState.FAILED else None,
    )
    async with sessionmaker.begin() as session:
        session.add(row)
        await session.flush()
        import_id = row.id
    return import_id, f"Bearer {token}"


def upload_path(import_id: int) -> str:
    return f"{UPLOAD_PATH}/{import_id}"


def piece_path(import_id: int, offset: int = 0) -> str:
    return f"{UPLOAD_PATH}/{import_id}/pieces/{offset}"


# ---------------------------------------------------------------- through the API (P9.3, part 2)


async def open_through_api(app: FastAPI, account: Account, size: int) -> tuple[int, str]:
    """An import opened by `account` through its route: its id and the header value of its
    token."""
    async with signed_in(app, account) as api:
        response = await api.post(IMPORTS_PATH, json={"size": size})
    assert response.status_code == 201, response.text
    body = response.json()
    return int(body["id"]), str(body["authorization"])


async def put_piece(
    app: FastAPI, authorization: str, import_id: int, offset: int, data: bytes
) -> httpx.Response:
    async with client(app, Authorization=authorization) as browser:
        return await browser.put(piece_path(import_id, offset), content=data)


async def send_all(
    app: FastAPI, authorization: str, import_id: int, data: bytes, piece: int
) -> list[httpx.Response]:
    """The whole file, `piece` bytes at a time, from the start."""
    return [
        await put_piece(app, authorization, import_id, offset, data[offset : offset + piece])
        for offset in range(0, len(data), piece)
    ]


async def raw_put(
    app: FastAPI,
    authorization: str,
    path: str,
    messages: list[dict[str, Any]],
    length: int,
) -> int:
    """A `PUT` whose body comes as `messages` (a part, a break, an end) with a `Content-Length` of
    `length`: the status it was answered with."""
    answered: list[int] = []
    waiting = list(messages)

    async def receive() -> dict[str, Any]:
        return waiting.pop(0) if waiting else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            answered.append(int(message["status"]))

    await app(_put_scope(authorization, path, length), receive, send)
    return answered[0]


def _put_scope(authorization: str, path: str, length: int) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"authorization", authorization.encode()),
            (b"content-length", str(length).encode()),
        ],
        "client": ("127.0.0.1", 1),
        "server": ("api", 80),
    }


# What ends the body of a `HeldPut`: the connection goes, or the body stops where it is.
BREAK: dict[str, Any] = {"type": "http.disconnect"}
END: dict[str, Any] = {"type": "http.request", "body": b"", "more_body": False}


class HeldPut:
    """A `PUT` of `length` bytes that stays open while other requests are answered (M8): its body
    comes when the test hands it over. Every wait has a bound, so that a hang fails."""

    def __init__(self, app: FastAPI, authorization: str, path: str, length: int) -> None:
        self._messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._asked = asyncio.Event()
        self._answered: list[int] = []
        scope = _put_scope(authorization, path, length)
        self._request = asyncio.ensure_future(app(scope, self._receive, self._send))

    async def _receive(self) -> dict[str, Any]:
        self._asked.set()
        return await self._messages.get()

    async def _send(self, message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            self._answered.append(int(message["status"]))

    async def part(self, data: bytes) -> None:
        """Hands over a part of the body. It is written when this returns: the route asks for the
        next message only then."""
        async with asyncio.timeout(BOUND_S):
            await self._asked.wait()
            self._asked.clear()
            self._messages.put_nowait({"type": "http.request", "body": data, "more_body": True})
            await self._asked.wait()

    async def end(self, *messages: dict[str, Any]) -> int:
        """Hands over the rest of the body, up to its end or its break: the status of the
        answer."""
        for message in messages:
            self._messages.put_nowait(message)
        async with asyncio.timeout(BOUND_S):
            await self._request
        return self._answered[0]


def files_of(app: FastAPI) -> Path:
    """The folder of the imports' files of `app`."""
    return Path(app.state.settings.health_import_dir)


async def queued_reads(app: FastAPI) -> set[str]:
    """The ids of the reads in the queue."""
    jobs = await app.state.job_queue.pool.queued_jobs()
    return {job.job_id for job in jobs if job.function == "health_import_read"}


# ---------------------------------------------------------------- the worker's read (P9.3, part 3)


async def add_queued(
    sessionmaker: async_sessionmaker[AsyncSession],
    root: Path,
    user_id: int,
    data: bytes,
    uploaded_at: datetime,
) -> int:
    """An import of `user_id`'s whose whole file `data` lies in `root`, queued for its read at
    `uploaded_at`, as its last piece leaves it: its id."""
    row = HealthImport(
        user_id=user_id,
        state=ImportState.QUEUED.value,
        token_hash=token_hash(new_token()),
        size_bytes=len(data),
        received_bytes=len(data),
        created_at=uploaded_at - timedelta(minutes=10),
        expires_at=uploaded_at - timedelta(minutes=10) + timedelta(hours=UPLOAD_HOURS),
        uploaded_at=uploaded_at,
    )
    async with sessionmaker.begin() as session:
        session.add(row)
        await session.flush()
        import_id = row.id
    make_upload(root, import_id)
    upload_file(root, import_id).write_bytes(data)
    return import_id


async def import_row(
    sessionmaker: async_sessionmaker[AsyncSession], import_id: int
) -> HealthImport:
    async with sessionmaker() as session:
        row = await session.get(HealthImport, import_id)
    assert row is not None
    return row


async def idle(seconds: float) -> None:
    """A sleep that never ends: no heartbeat beats while the read runs."""
    await asyncio.Event().wait()


def import_deps(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    clock: Callable[[], datetime],
    queue: Any = None,
    sleep: Callable[[float], Awaitable[None]] = idle,
) -> HealthImportDeps:
    return HealthImportDeps(sessionmaker, settings, clock, queue, sleep)
