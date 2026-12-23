"""P9.3, ADR 0050, and the lead's added criterion: an upload in pieces goes on from where it
stopped, and a piece sent twice changes nothing. A piece is written at the byte where the count
stands and counted after it is stored; every other piece is refused with what to do, and nothing
of it counts. The last piece queues the read (part 3 runs it).

A made-up file of random bytes: nothing reads it here. The tests of a request that is still open
while its piece is sent again (M8) send a made-up export and read it, as the worker would.
"""

import asyncio
import errno
import random
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
import structlog
from fastapi import FastAPI
from prometheus_client import REGISTRY
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import Clock
from tests.support.accounts import Account, client, signed_in
from tests.support.apple_health import BOUND_S
from tests.support.health_export import MadeUp
from tests.support.health_imports import (
    BREAK,
    END,
    HeldPut,
    files_of,
    import_deps,
    open_through_api,
    piece_path,
    put_piece,
    queued_reads,
    raw_put,
    send_all,
    upload_path,
)
from trainsync.modules.apple_health import upload, upload_router
from trainsync.modules.apple_health.import_job import run_read
from trainsync.modules.apple_health.import_schemas import (
    CREDENTIAL_REFUSED,
    FREE_BYTES_KEPT,
    IMPORTS_PATH,
    LENGTH_REQUIRED,
    NO_ROOM,
    NOT_STORED,
    PIECE_BYTES,
    PIECE_TOO_LARGE,
    wrong_offset,
)
from trainsync.modules.apple_health.models import HealthImport

DATA = random.Random(3).randbytes(100_000)
PIECE = 30_000
REFUSED = {"code": "credential_refused", "detail": CREDENTIAL_REFUSED}


async def row_of(sessionmaker: async_sessionmaker[AsyncSession], import_id: int) -> HealthImport:
    async with sessionmaker() as session:
        found = await session.scalar(select(HealthImport).where(HealthImport.id == import_id))
    assert found is not None
    return found


def file_of(app: FastAPI, import_id: int) -> bytes:
    return (files_of(app) / str(import_id) / "upload.zip").read_bytes()


@pytest.fixture(scope="module")
def export(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """A made-up export, which the read takes to its end only if no byte of it is wrong."""
    return MadeUp(600).write(tmp_path_factory.mktemp("exports") / "export.zip").read_bytes()


def received_metric() -> float:
    return REGISTRY.get_sample_value("health_import_bytes_received_total") or 0.0


async def test_a_file_sent_in_pieces_arrives_byte_for_byte(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    import_id, token = await open_through_api(app, alice, len(DATA))
    before = received_metric()
    clock.advance(minutes=5)
    with structlog.testing.capture_logs() as logs:
        answers = await send_all(app, token, import_id, DATA, PIECE)
    assert [a.status_code for a in answers] == [200] * 4
    assert [a.json()["received"] for a in answers] == [30_000, 60_000, 90_000, 100_000]
    assert [a.json()["state"] for a in answers] == ["uploading"] * 3 + ["queued"]
    assert answers[-1].json() == {
        "id": import_id,
        "state": "queued",
        "size": len(DATA),
        "received": len(DATA),
        "piece_bytes": PIECE_BYTES,
        "expires_at": "2026-10-19T09:10:20Z",
    }
    assert file_of(app, import_id) == DATA
    row = await row_of(sessionmaker, import_id)
    assert (row.state, row.received_bytes, row.uploaded_at) == ("queued", len(DATA), clock.now)
    assert await queued_reads(app) == {f"health_import:{import_id}"}
    assert received_metric() - before == len(DATA)
    assert [line for line in logs if line["event"] == "health_import_uploaded"] == [
        {
            "event": "health_import_uploaded",
            "log_level": "info",
            "user_id": alice.id,
            "import_id": import_id,
        }
    ]
    async with client(app, Authorization=token) as browser:
        state = await browser.get(upload_path(import_id))
    assert state.json() == answers[-1].json()


async def test_the_upload_says_how_much_is_there(app: FastAPI, alice: Account) -> None:
    import_id, token = await open_through_api(app, alice, len(DATA))
    async with client(app, Authorization=token) as browser:
        empty = (await browser.get(upload_path(import_id))).json()
        await browser.put(piece_path(import_id, 0), content=DATA[:PIECE])
        some = (await browser.get(upload_path(import_id))).json()
    assert (empty["received"], empty["state"]) == (0, "uploading")
    assert (some["received"], some["state"]) == (PIECE, "uploading")


@pytest.mark.parametrize(
    ("offset", "length"), [(0, PIECE), (PIECE, PIECE), (0, 2 * PIECE), (10, 100), (2 * PIECE, 0)]
)
async def test_a_piece_sent_again_changes_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    offset: int,
    length: int,
) -> None:
    """Whatever lies wholly before the count, and a piece of no bytes at it."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    await send_all(app, token, import_id, DATA[: 2 * PIECE], PIECE)
    before = received_metric()
    again = await put_piece(app, token, import_id, offset, b"x" * length)
    assert (again.status_code, again.json()["received"]) == (200, 2 * PIECE)
    assert file_of(app, import_id) == DATA[: 2 * PIECE]
    assert (await row_of(sessionmaker, import_id)).received_bytes == 2 * PIECE
    assert received_metric() == before


async def test_the_last_piece_sent_again_queues_the_read_again(
    app: FastAPI, alice: Account
) -> None:
    """If the queue could not be reached at the last piece, sending it again queues the read."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    await send_all(app, token, import_id, DATA, PIECE)
    await app.state.job_queue.pool.delete(f"arq:job:health_import:{import_id}")
    await app.state.job_queue.pool.zrem("arq:queue", f"health_import:{import_id}")
    assert await queued_reads(app) == set()
    again = await put_piece(app, token, import_id, 90_000, DATA[90_000:])
    assert (again.status_code, again.json()["state"]) == (200, "queued")
    assert await queued_reads(app) == {f"health_import:{import_id}"}


async def test_a_queue_that_cannot_be_reached_does_not_refuse_the_last_piece(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    import_id, token = await open_through_api(app, alice, len(DATA))

    async def down(import_id: int) -> bool:
        raise ConnectionError("made up")

    monkeypatch.setattr(app.state.job_queue, "enqueue_health_import_read", down)
    with structlog.testing.capture_logs() as logs:
        answers = await send_all(app, token, import_id, DATA, PIECE)
    assert [a.status_code for a in answers] == [200] * 4
    assert (await row_of(sessionmaker, import_id)).state == "queued"
    assert {
        "event": "health_import_queue_failed",
        "log_level": "warning",
        "import_id": import_id,
        "error": "ConnectionError",
    } in logs


@pytest.mark.parametrize(("offset", "data"), [(PIECE + 1, DATA[:10]), (PIECE - 1, DATA[:10])])
async def test_a_piece_at_another_byte_is_told_where_the_upload_stands(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    offset: int,
    data: bytes,
) -> None:
    """Past the count, or begun before it and ending after it."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    await put_piece(app, token, import_id, 0, DATA[:PIECE])
    refused = await put_piece(app, token, import_id, offset, data)
    assert (refused.status_code, refused.json()) == (
        409,
        {"code": "wrong_offset", "detail": wrong_offset(PIECE), "received": PIECE},
    )
    assert file_of(app, import_id) == DATA[:PIECE]
    assert (await row_of(sessionmaker, import_id)).received_bytes == PIECE


async def test_a_piece_too_large_or_past_the_size_is_refused(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    import_id, token = await open_through_api(app, alice, 3 * PIECE_BYTES)
    whole = await put_piece(app, token, import_id, 0, bytes(PIECE_BYTES))
    larger = await put_piece(app, token, import_id, PIECE_BYTES, bytes(PIECE_BYTES + 1))
    assert whole.json()["received"] == PIECE_BYTES
    assert (larger.status_code, larger.json()) == (
        413,
        {"code": "too_large", "detail": PIECE_TOO_LARGE},
    )
    assert (await row_of(sessionmaker, import_id)).received_bytes == PIECE_BYTES
    assert len(file_of(app, import_id)) == PIECE_BYTES


@pytest.mark.parametrize(("length", "status"), [(len(DATA), 200), (len(DATA) + 1, 413)])
async def test_a_piece_ends_at_the_size_the_import_was_opened_with(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    length: int,
    status: int,
) -> None:
    import_id, token = await open_through_api(app, alice, len(DATA))
    sent = await put_piece(app, token, import_id, 0, (DATA + b"!")[:length])
    assert sent.status_code == status
    expected = len(DATA) if status == 200 else 0
    assert (await row_of(sessionmaker, import_id)).received_bytes == expected
    assert len(file_of(app, import_id)) == expected


async def test_a_piece_without_its_length_is_refused(app: FastAPI, alice: Account) -> None:
    """A stream without a `Content-Length` (sent in chunks)."""
    import_id, token = await open_through_api(app, alice, len(DATA))

    async def chunks() -> AsyncIterator[bytes]:
        yield DATA[:PIECE]

    async with client(app, Authorization=token) as browser:
        refused = await browser.put(piece_path(import_id, 0), content=chunks())
    assert (refused.status_code, refused.json()) == (
        411,
        {"code": "length_required", "detail": LENGTH_REQUIRED},
    )
    assert file_of(app, import_id) == b""


@pytest.mark.parametrize("cut", [1, 10_000, PIECE - 1])
@pytest.mark.parametrize("how", ["disconnect", "short"])
async def test_a_piece_that_breaks_off_counts_nothing_and_the_upload_goes_on(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    cut: int,
    how: str,
) -> None:
    """The connection goes after `cut` bytes, or the body ends there: the bytes that came stay
    beyond the count, and the same piece sent whole is written over them."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    await put_piece(app, token, import_id, 0, DATA[:PIECE])
    end = (
        [{"type": "http.disconnect"}]
        if how == "disconnect"
        else [{"type": "http.request", "body": b"", "more_body": False}]
    )
    part = {"type": "http.request", "body": DATA[PIECE : PIECE + cut], "more_body": True}
    status = await raw_put(app, token, piece_path(import_id, PIECE), [part, *end], PIECE)
    assert status == 503
    assert file_of(app, import_id) == DATA[: PIECE + cut]
    assert (await row_of(sessionmaker, import_id)).received_bytes == PIECE
    answers = await send_all(app, token, import_id, DATA, PIECE)
    assert [a.status_code for a in answers] == [200] * 4
    assert file_of(app, import_id) == DATA


async def test_a_body_longer_than_its_length_is_refused(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    import_id, token = await open_through_api(app, alice, len(DATA))
    body = {"type": "http.request", "body": DATA[: PIECE + 1], "more_body": False}
    assert await raw_put(app, token, piece_path(import_id, 0), [body], PIECE) == 413
    assert file_of(app, import_id) == b""
    assert (await row_of(sessionmaker, import_id)).received_bytes == 0


@pytest.mark.parametrize(("spare", "status"), [(0, 200), (-1, 503)])
async def test_a_piece_keeps_256_mib_of_the_disk_free(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
    spare: int,
    status: int,
) -> None:
    import_id, token = await open_through_api(app, alice, len(DATA))
    monkeypatch.setattr(upload_router, "free_bytes", lambda root: PIECE + FREE_BYTES_KEPT + spare)
    sent = await put_piece(app, token, import_id, 0, DATA[:PIECE])
    assert sent.status_code == status
    if status == 503:
        assert sent.json() == {"code": "no_room", "detail": NO_ROOM}
        assert sent.headers["retry-after"] == "3600"
        assert file_of(app, import_id) == b""
        assert (await row_of(sessionmaker, import_id)).received_bytes == 0


@pytest.mark.parametrize(
    ("code", "status", "answer"),
    [
        (errno.ENOSPC, 503, {"code": "no_room", "detail": NO_ROOM}),
        (errno.EIO, 503, {"code": "not_stored", "detail": NOT_STORED}),
    ],
)
async def test_a_write_that_fails_counts_nothing_and_the_upload_goes_on(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
    code: int,
    status: int,
    answer: dict[str, str],
) -> None:
    """The disk fills, or fails, after the first part of a piece; later it takes the piece."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    await put_piece(app, token, import_id, 0, DATA[:PIECE])
    real = upload._write_all
    written: list[int] = []

    def failing(handle: int, chunk: bytes) -> None:
        if written:
            raise OSError(code, "made up")
        written.append(len(chunk))
        real(handle, chunk)

    monkeypatch.setattr(upload, "_write_all", failing)

    async def chunks() -> AsyncIterator[bytes]:
        for at in range(PIECE, 2 * PIECE, 1000):
            yield DATA[at : at + 1000]

    with structlog.testing.capture_logs() as logs:
        async with client(app, Authorization=token) as browser:
            failed = await browser.put(
                piece_path(import_id, PIECE),
                content=chunks(),
                headers={"Content-Length": str(PIECE)},
            )
    assert (failed.status_code, failed.json()) == (status, answer)
    assert file_of(app, import_id) == DATA[: PIECE + 1000]
    assert (await row_of(sessionmaker, import_id)).received_bytes == PIECE
    reason = "no_room" if code == errno.ENOSPC else "disk"
    assert {
        "event": "health_import_piece_failed",
        "log_level": "error",
        "import_id": import_id,
        "reason": reason,
        "error": "OSError",
    } in logs
    monkeypatch.setattr(upload, "_write_all", real)
    rest = [
        await put_piece(app, token, import_id, at, DATA[at : at + PIECE])
        for at in range(PIECE, len(DATA), PIECE)
    ]
    assert rest[-1].json()["state"] == "queued"
    assert file_of(app, import_id) == DATA


async def test_a_count_that_fails_leaves_bytes_the_next_pieces_write_over(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """The piece is on the disk but the database did not count it: the next pieces are written
    over what stands beyond the count, also when the first of them is shorter. The bytes that were
    not counted are other bytes than the file's, so that one left behind shows."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    real = upload_router.count_piece

    async def failing(*args: object) -> object:
        raise OperationalError("UPDATE", {}, Exception("made up"))

    monkeypatch.setattr(upload_router, "count_piece", failing)
    with structlog.testing.capture_logs() as logs:
        failed = await put_piece(app, token, import_id, 0, b"x" * PIECE)
    assert (failed.status_code, failed.json()) == (
        503,
        {"code": "not_stored", "detail": NOT_STORED},
    )
    assert file_of(app, import_id) == b"x" * PIECE  # beyond the count
    assert (await row_of(sessionmaker, import_id)).received_bytes == 0
    assert {
        "event": "health_import_piece_failed",
        "log_level": "error",
        "import_id": import_id,
        "reason": "database",
        "error": "OperationalError",
    } in logs
    monkeypatch.setattr(upload_router, "count_piece", real)
    shorter = await put_piece(app, token, import_id, 0, DATA[:1000])
    assert shorter.json()["received"] == 1000
    assert file_of(app, import_id) == DATA[:1000] + b"x" * (PIECE - 1000)
    rest = [
        await put_piece(app, token, import_id, at, DATA[at : at + PIECE])
        for at in range(1000, len(DATA), PIECE)
    ]
    assert rest[-1].json()["state"] == "queued"
    assert file_of(app, import_id) == DATA


async def test_a_piece_of_an_import_that_ends_while_it_is_written_is_refused(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """B3: the user cancels between the token's check and the count; the piece is answered as
    an import that has ended, and nothing of it stays."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    await put_piece(app, token, import_id, 0, DATA[:PIECE])
    real = upload_router.write_piece

    async def then_cancelled(path: Path, offset: int, length: int, chunks: object) -> None:
        await real(path, offset, length, chunks)  # type: ignore[arg-type]
        async with signed_in(app, alice) as api:
            assert (await api.delete(f"{IMPORTS_PATH}/{import_id}")).status_code == 204

    monkeypatch.setattr(upload_router, "write_piece", then_cancelled)
    before = received_metric()
    late = await put_piece(app, token, import_id, PIECE, DATA[PIECE : 2 * PIECE])
    assert (late.status_code, late.json()) == (401, REFUSED)
    assert late.headers["www-authenticate"] == "Bearer"
    row = await row_of(sessionmaker, import_id)
    assert (row.state, row.received_bytes) == ("cancelled", PIECE)
    assert not (files_of(app) / str(import_id)).exists()
    assert received_metric() == before


async def test_a_piece_of_an_import_whose_file_is_gone_is_refused(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """The file is never made again by a piece."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    (files_of(app) / str(import_id) / "upload.zip").unlink()
    late = await put_piece(app, token, import_id, 0, DATA[:PIECE])
    assert (late.status_code, late.json()) == (401, REFUSED)
    assert not (files_of(app) / str(import_id) / "upload.zip").exists()
    assert (await row_of(sessionmaker, import_id)).received_bytes == 0


async def test_a_new_token_stops_the_one_before_at_once(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, alice: Account
) -> None:
    """For a page that was reloaded: the upload goes on from the count, with the new token."""
    import_id, first = await open_through_api(app, alice, len(DATA))
    await put_piece(app, first, import_id, 0, DATA[:PIECE])
    clock.advance(hours=1)
    async with signed_in(app, alice) as api:
        made = await api.post(f"{IMPORTS_PATH}/{import_id}/token")
    assert made.status_code == 201
    assert made.headers["cache-control"] == "no-store"
    body = made.json()
    assert set(body) == {"authorization", "expires_at", "received"}
    assert (body["expires_at"], body["received"]) == ("2026-10-19T09:10:20Z", PIECE)
    second = body["authorization"]
    assert second != first
    old = await put_piece(app, first, import_id, PIECE, DATA[PIECE : 2 * PIECE])
    assert (old.status_code, old.json()) == (401, REFUSED)
    answers = await send_all(app, second, import_id, DATA, PIECE)
    assert answers[-1].json()["state"] == "queued"
    assert file_of(app, import_id) == DATA
    row = await row_of(sessionmaker, import_id)
    assert row.expires_at == row.created_at + timedelta(hours=24)


async def test_pieces_of_two_users_go_into_their_own_files(
    app: FastAPI, alice: Account, bob: Account
) -> None:
    alices, alice_token = await open_through_api(app, alice, len(DATA))
    bobs, bob_token = await open_through_api(app, bob, len(DATA))
    await send_all(app, alice_token, alices, DATA, PIECE)
    await put_piece(app, bob_token, bobs, 0, DATA[:10])
    assert (file_of(app, alices), file_of(app, bobs)) == (DATA, DATA[:10])
    crossed = await put_piece(app, bob_token, alices, len(DATA), b"")
    assert crossed.status_code == 401


async def test_a_piece_counted_meanwhile_is_told_where_the_upload_stands(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """Two pieces at one byte (a page open twice): the first to be counted counts, the other is
    told where the upload stands. Held between its write and its count, the first comes second."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    real = upload_router.write_piece
    held: list[int] = []

    async def overtaken(path: Path, offset: int, length: int, chunks: object) -> None:
        await real(path, offset, length, chunks)  # type: ignore[arg-type]
        if not held:
            held.append(offset)
            other = await put_piece(app, token, import_id, 0, DATA[:PIECE])
            assert other.json()["received"] == PIECE

    monkeypatch.setattr(upload_router, "write_piece", overtaken)
    late = await put_piece(app, token, import_id, 0, DATA[:PIECE])
    assert (late.status_code, late.json()) == (
        409,
        {"code": "wrong_offset", "detail": wrong_offset(PIECE), "received": PIECE},
    )
    assert (await row_of(sessionmaker, import_id)).received_bytes == PIECE
    assert file_of(app, import_id) == DATA[:PIECE]


async def test_a_piece_is_counted_under_the_import_s_row_and_nothing_else(
    app: FastAPI, alice: Account
) -> None:
    """The look-up holds nothing while the piece is written; the count takes the import's row
    alone (`docs/log/P9.3-brief.md`, Plan, 3.8)."""
    import_id, token = await open_through_api(app, alice, len(DATA))
    statements: list[str] = []

    def record(conn: object, cursor: object, statement: str, *_: object) -> None:
        statements.append(" ".join(statement.split()))

    engine = app.state.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert (await put_piece(app, token, import_id, 0, DATA[:PIECE])).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    selects = [s for s in statements if s.startswith("SELECT health_imports.")]
    assert len(selects) == 2
    looked_up, counted = selects
    assert " FOR " not in looked_up
    assert counted.endswith(" FOR NO KEY UPDATE OF health_imports")
    assert [s.split()[0] for s in statements if " FOR " in s] == ["SELECT"]


@pytest.mark.parametrize(
    ("how", "status"), [("disconnect", 503), ("short", 503), ("longer", 413), ("whole", 409)]
)
async def test_a_request_that_ends_after_its_piece_was_sent_again_takes_nothing_away(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    export: bytes,
    how: str,
    status: int,
) -> None:
    """M8: the network drops in the middle of the second piece and the server does not notice. The
    page sends the piece again and goes on to the last one; only then the first request ends,
    however it ends."""
    piece = -(-len(export) // 3)
    half = piece + piece // 2
    import_id, token = await open_through_api(app, alice, len(export))
    await put_piece(app, token, import_id, 0, export[:piece])
    late = HeldPut(app, token, piece_path(import_id, piece), piece)
    await late.part(export[piece:half])
    async with asyncio.timeout(BOUND_S):  # neither waits for the request that is still open
        again = await put_piece(app, token, import_id, piece, export[piece : 2 * piece])
        assert (again.status_code, again.json()["received"]) == (200, 2 * piece)
        last = await put_piece(app, token, import_id, 2 * piece, export[2 * piece :])
        assert (last.status_code, last.json()["state"]) == (200, "queued")
    rest = {"type": "http.request", "body": export[half : 2 * piece], "more_body": True}
    more = {"type": "http.request", "body": b"more", "more_body": False}
    ends = {"disconnect": [BREAK], "short": [END], "longer": [rest, more], "whole": [rest, END]}
    assert await late.end(*ends[how]) == status
    assert file_of(app, import_id) == export
    assert (await row_of(sessionmaker, import_id)).received_bytes == len(export)
    deps = import_deps(sessionmaker, app.state.settings, clock)
    assert await run_read(deps, import_id) == "done"
    assert (await row_of(sessionmaker, import_id)).state == "done"


async def test_a_piece_counted_while_it_is_sent_again_stays_whole(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    export: bytes,
) -> None:
    """M8, the other way round: the piece is being sent again when the first request arrives whole
    after all and is counted. Neither the start of the second request nor its end takes a byte of
    what the first one stored."""
    piece = -(-len(export) // 3)
    half, quarter = piece + piece // 2, piece + piece // 4
    import_id, token = await open_through_api(app, alice, len(export))
    await put_piece(app, token, import_id, 0, export[:piece])
    first = HeldPut(app, token, piece_path(import_id, piece), piece)
    await first.part(export[piece:half])
    again = HeldPut(app, token, piece_path(import_id, piece), piece)
    await again.part(export[piece:quarter])
    rest = {"type": "http.request", "body": export[half : 2 * piece], "more_body": False}
    assert await first.end(rest) == 200
    assert (await row_of(sessionmaker, import_id)).received_bytes == 2 * piece
    assert file_of(app, import_id) == export[: 2 * piece]
    async with asyncio.timeout(BOUND_S):  # it does not wait for the request that is still open
        last = await put_piece(app, token, import_id, 2 * piece, export[2 * piece :])
    assert (last.status_code, last.json()["state"]) == (200, "queued")
    assert file_of(app, import_id) == export  # the read may start now
    assert await again.end(BREAK) == 503
    assert file_of(app, import_id) == export
    deps = import_deps(sessionmaker, app.state.settings, clock)
    assert await run_read(deps, import_id) == "done"
    assert (await row_of(sessionmaker, import_id)).state == "done"
