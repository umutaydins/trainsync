"""The file of an import on the volume the API and the worker share (P9.3, ADR 0050): one
directory per import, named by its id and by nothing else, which holds `upload.zip` and, while the
file is read, its staging file. No name from the zip is ever a path here.

A piece is written at its offset as it comes, never held whole, and never makes the file shorter:
another request for the same piece can be open beside it (a retry after a break the server has not
noticed), and a cut would take bytes that request stored (M8, ADR 0050). What a piece that broke off
left beyond the count is written over by the next pieces. Only the count in the database says how
much of the file is there.
"""

import asyncio
import contextlib
import errno
import os
import shutil
from collections.abc import AsyncIterator, Iterator
from enum import StrEnum
from pathlib import Path
from typing import Final

# Bytes as they are: Windows would otherwise write a CR before every LF (Linux has no such flag).
_BINARY: Final = getattr(os, "O_BINARY", 0)
UPLOAD_FILE: Final = "upload.zip"
STAGING_FILE: Final = "staging.sqlite"


class PieceFault(StrEnum):
    """Why a piece was not stored."""

    GONE = "gone"  # the import's file is gone: the import has ended
    TOO_LARGE = "too_large"  # more bytes came than the piece said it holds
    BROKEN = "broken"  # fewer came: the body broke off
    NO_ROOM = "no_room"  # the disk is full
    FAILED = "failed"  # another fault of the disk


class PieceNotStoredError(Exception):
    """A piece that was not stored. The part of it that came may stand in its place in the file."""

    def __init__(self, fault: PieceFault, error: str | None = None) -> None:
        super().__init__(fault.value)
        self.fault = fault
        # The type of the error of the disk, if any: nothing else of it, since it can hold a path.
        self.error = error


def import_dir(root: Path, import_id: int) -> Path:
    return root / str(import_id)


def upload_file(root: Path, import_id: int) -> Path:
    return import_dir(root, import_id) / UPLOAD_FILE


def make_upload(root: Path, import_id: int) -> None:
    """The import's directory and its empty file, readable by their owner alone. Raises
    `OSError`, also when they exist already."""
    directory = import_dir(root, import_id)
    directory.mkdir(mode=0o700)
    upload_file(root, import_id).touch(mode=0o600, exist_ok=False)


def remove_upload(root: Path, import_id: int) -> None:
    """The import's directory and all in it, if it is there."""
    shutil.rmtree(import_dir(root, import_id), ignore_errors=True)


def free_bytes(root: Path) -> int:
    return shutil.disk_usage(root).free


async def write_piece(path: Path, offset: int, length: int, chunks: AsyncIterator[bytes]) -> None:
    """Writes the `length` bytes of `chunks` into `path` at `offset`, as they come, and makes the
    disk keep them. The file is never created here: an import whose file is gone has ended. An
    error of the body (the connection went) is passed on as it is. However it ends, no byte before
    `offset` or from `offset + length` on is changed or cut away."""
    try:
        handle = os.open(path, os.O_WRONLY | _BINARY)
    except FileNotFoundError:
        raise PieceNotStoredError(PieceFault.GONE) from None
    try:
        with _disk():
            os.lseek(handle, offset, os.SEEK_SET)
        written = 0
        async for chunk in chunks:
            written += len(chunk)
            if written > length:
                raise PieceNotStoredError(PieceFault.TOO_LARGE)
            with _disk():
                _write_all(handle, chunk)
        if written < length:
            raise PieceNotStoredError(PieceFault.BROKEN)
        with _disk():
            await asyncio.to_thread(os.fsync, handle)
    finally:
        os.close(handle)


@contextlib.contextmanager
def _disk() -> Iterator[None]:
    """A fault of the disk as a piece not stored, with the error's type alone: its text can hold
    a path."""
    try:
        yield
    except OSError as error:
        fault = PieceFault.NO_ROOM if error.errno == errno.ENOSPC else PieceFault.FAILED
        raise PieceNotStoredError(fault, type(error).__name__) from None


def _write_all(handle: int, chunk: bytes) -> None:
    view = memoryview(chunk)
    while view:
        view = view[os.write(handle, view) :]
