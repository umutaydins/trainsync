"""P9.3, ADR 0050, M8: a piece written into the import's file at its offset, as it comes. Whatever
goes wrong (a body that breaks off at any MiB, more bytes than the piece said, a disk that is full
or fails), the file keeps every byte outside the piece's own and is never made shorter; the same
piece sent again is written over what the broken one left. A file that is gone is not made again."""

import asyncio
import errno
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from tests.support.apple_health import BOUND_S
from trainsync.core.settings import MIB
from trainsync.modules.apple_health import upload
from trainsync.modules.apple_health.upload import (
    PieceFault,
    PieceNotStoredError,
    import_dir,
    make_upload,
    remove_upload,
    upload_file,
    write_piece,
)

BEFORE = bytes(range(256)) * 40  # 10,240 bytes already counted
PIECE = 8 * MIB
DATA = os.urandom(PIECE)
CHUNK = 64 * 1024
LEFT = b"left of a piece that broke off"


async def chunks_of(data: bytes, size: int = CHUNK) -> AsyncIterator[bytes]:
    for at in range(0, len(data), size):
        yield data[at : at + size]


async def broken_after(data: bytes, cut: int) -> AsyncIterator[bytes]:
    """The body breaks off after `cut` bytes: the connection went."""
    async for chunk in chunks_of(data[:cut]):
        yield chunk
    raise ConnectionResetError("made up")


def contents(path: Path) -> bytes:
    return path.read_bytes()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    make_upload(tmp_path, 7)
    made = upload_file(tmp_path, 7)
    made.write_bytes(BEFORE + LEFT)
    return made


async def test_a_piece_is_written_at_its_offset_over_what_stood_beyond_it(path: Path) -> None:
    await write_piece(path, len(BEFORE), PIECE, chunks_of(DATA))
    assert contents(path) == BEFORE + DATA


async def test_a_piece_leaves_what_stands_beyond_its_end_to_the_next_one(path: Path) -> None:
    """What a piece that broke off left beyond the count is longer than the new piece: the pieces
    after it are written over the rest."""
    first, second = DATA[:10], DATA[10:100]
    await write_piece(path, len(BEFORE), len(first), chunks_of(first))
    assert contents(path) == BEFORE + first + LEFT[len(first) :]
    await write_piece(path, len(BEFORE) + len(first), len(second), chunks_of(second))
    assert contents(path) == BEFORE + first + second


async def test_a_piece_of_crlf_bytes_is_written_as_they_are(path: Path) -> None:
    data = b"\r\n\n\r" * 1000
    await write_piece(path, len(BEFORE), len(data), chunks_of(data, 7))
    assert contents(path) == BEFORE + data


@pytest.mark.parametrize("mib", range(8))
async def test_a_piece_that_breaks_off_at_any_mib_changes_nothing_before_it(
    path: Path, mib: int
) -> None:
    came = mib * MIB + 1
    with pytest.raises(ConnectionResetError):
        await write_piece(path, len(BEFORE), PIECE, broken_after(DATA, came))
    assert contents(path) == BEFORE + DATA[:came] + LEFT[came:]
    await write_piece(path, len(BEFORE), PIECE, chunks_of(DATA))
    assert contents(path) == BEFORE + DATA


@pytest.mark.parametrize("missing", [1, MIB, PIECE - 1])
async def test_a_body_that_ends_before_its_length_is_no_piece(path: Path, missing: int) -> None:
    came = PIECE - missing
    with pytest.raises(PieceNotStoredError) as raised:
        await write_piece(path, len(BEFORE), PIECE, chunks_of(DATA[:came]))
    assert raised.value.fault is PieceFault.BROKEN
    assert contents(path) == BEFORE + DATA[:came] + LEFT[came:]
    await write_piece(path, len(BEFORE), PIECE, chunks_of(DATA))
    assert contents(path) == BEFORE + DATA


@pytest.mark.parametrize("more", [1, 64 * 1024])
async def test_more_bytes_than_its_length_are_refused(path: Path, more: int) -> None:
    """The chunk that would go past the length is not written, not even its first bytes."""
    length = PIECE - more
    with pytest.raises(PieceNotStoredError) as raised:
        await write_piece(path, len(BEFORE), length, chunks_of(DATA))
    assert raised.value.fault is PieceFault.TOO_LARGE
    assert contents(path) == BEFORE + DATA[: PIECE - CHUNK]
    await write_piece(path, len(BEFORE), length, chunks_of(DATA[:length]))
    assert contents(path) == BEFORE + DATA[:length]


@pytest.mark.parametrize(
    ("code", "fault"), [(errno.ENOSPC, PieceFault.NO_ROOM), (errno.EIO, PieceFault.FAILED)]
)
async def test_a_disk_that_fills_or_fails_changes_nothing_before_the_piece(
    path: Path, monkeypatch: pytest.MonkeyPatch, code: int, fault: PieceFault
) -> None:
    real = os.write
    calls: list[int] = []

    def full(handle: int, data: bytes | memoryview) -> int:
        calls.append(len(data))
        if len(calls) > 3:
            raise OSError(code, "made up /var/lib/trainsync/imports/7/upload.zip")
        return real(handle, data)

    monkeypatch.setattr(upload.os, "write", full)
    with pytest.raises(PieceNotStoredError) as raised:
        await write_piece(path, len(BEFORE), PIECE, chunks_of(DATA))
    assert (raised.value.fault, raised.value.error) == (fault, "OSError")
    assert "imports" not in str(raised.value)
    assert raised.value.__cause__ is None
    assert contents(path) == BEFORE + DATA[: 3 * CHUNK]
    monkeypatch.setattr(upload.os, "write", real)
    await write_piece(path, len(BEFORE), PIECE, chunks_of(DATA))
    assert contents(path) == BEFORE + DATA


@pytest.mark.parametrize(
    ("how", "raised"),
    [
        ("whole", None),
        ("breaks off", ConnectionResetError),
        ("short", PieceNotStoredError),
        ("longer", PieceNotStoredError),
        ("disk", PieceNotStoredError),
        ("cancelled", asyncio.CancelledError),
    ],
)
async def test_a_piece_changes_nothing_outside_its_own_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str, raised: type[BaseException] | None
) -> None:
    """The piece was sent again on another connection meanwhile, and stored, and so was what comes
    after it. Whichever way this request goes, it takes nothing of that away."""
    piece, after = DATA[: 4 * CHUNK], DATA[-1000:]
    make_upload(tmp_path, 7)
    path = upload_file(tmp_path, 7)
    path.write_bytes(BEFORE + piece + after)
    halfway = asyncio.Event()

    async def body() -> AsyncIterator[bytes]:
        yield piece[:CHUNK]
        yield piece[CHUNK : 2 * CHUNK]
        halfway.set()
        if how == "breaks off":
            raise ConnectionResetError("made up")
        if how == "cancelled":
            await asyncio.Event().wait()
        if how != "short":
            yield piece[2 * CHUNK :]
        if how == "longer":
            yield b"more"

    if how == "disk":
        real = os.write

        def full(handle: int, data: bytes | memoryview) -> int:
            if halfway.is_set():
                raise OSError(errno.ENOSPC, "made up")
            return real(handle, data)

        monkeypatch.setattr(upload.os, "write", full)
    writing = asyncio.create_task(write_piece(path, len(BEFORE), len(piece), body()))
    async with asyncio.timeout(BOUND_S):
        await halfway.wait()
        if how == "cancelled":
            writing.cancel()
        if raised is None:
            await writing
        else:
            with pytest.raises(raised):
                await writing
    assert contents(path) == BEFORE + piece + after


async def test_a_short_write_goes_on_until_the_chunk_is_written(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.write

    def short(handle: int, data: bytes | memoryview) -> int:
        return real(handle, bytes(data[:1000]))

    monkeypatch.setattr(upload.os, "write", short)
    await write_piece(path, len(BEFORE), 100_000, chunks_of(DATA[:100_000]))
    assert contents(path) == BEFORE + DATA[:100_000]


@pytest.mark.parametrize("gone", ["directory", "file"])
async def test_a_file_that_is_gone_is_not_made_again(tmp_path: Path, gone: str) -> None:
    make_upload(tmp_path, 8)
    if gone == "directory":
        remove_upload(tmp_path, 8)
    else:
        upload_file(tmp_path, 8).unlink()
    with pytest.raises(PieceNotStoredError) as raised:
        await write_piece(upload_file(tmp_path, 8), 0, 3, chunks_of(b"abc"))
    assert raised.value.fault is PieceFault.GONE
    assert not upload_file(tmp_path, 8).exists()


def test_an_import_s_directory_is_made_once_and_removed_with_all_in_it(tmp_path: Path) -> None:
    make_upload(tmp_path, 9)
    assert upload_file(tmp_path, 9).read_bytes() == b""
    if os.name == "posix":
        assert import_dir(tmp_path, 9).stat().st_mode & 0o777 == 0o700
        assert upload_file(tmp_path, 9).stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        make_upload(tmp_path, 9)
    (import_dir(tmp_path, 9) / "staging.sqlite").write_bytes(b"x")
    remove_upload(tmp_path, 9)
    remove_upload(tmp_path, 9)  # once more: nothing to remove
    assert list(tmp_path.iterdir()) == []
