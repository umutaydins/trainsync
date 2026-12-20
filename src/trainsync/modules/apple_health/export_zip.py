"""The zip of an Apple Health export (P9.3, ADR 0050): its member list bounded on what `zipfile`
really reads, the one main XML found by its start, and that member read as a stream with its bytes
and their ratio to the zip's counted.

Nothing is unpacked to disk, and no name from the zip is used as a path, logged or answered: the
member is chosen by what it holds and read by its `ZipInfo`. An error of `zipfile` can hold a name
from the zip, so it is never passed on: it becomes the code of `ExportFaultError` alone.
"""

import struct
import zipfile
import zlib
from collections import Counter
from collections.abc import Iterator
from typing import IO, BinaryIO, Final

from trainsync.core.settings import MIB
from trainsync.modules.apple_health.models import ImportFault

# How a zip starts: a member, a zip without members, or a zip in several parts.
ZIP_STARTS: Final = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
# What `zipfile` reads of the member list at once, and the members it may hold: a real export has a
# few thousand (`docs/research/apple-health-export-file.md`); `zipfile` keeps about 1.2 KB a member.
LIST_BYTES: Final = 8 * MIB
MAX_MEMBERS: Final = 50_000
# The XML files at most one folder deep that are looked into, and how much of the start of each.
MAX_CANDIDATES: Final = 16
HEAD_BYTES: Final = 4096
HEALTH_STARTS: Final = (b"<!DOCTYPE HealthData", b"<HealthData")
# A read of the main member, after which every bound is looked at.
READ_BYTES: Final = MIB

# An entry of the member list (`zipfile`'s `structCentralDir`), and where its three lengths stand.
_ENTRY_MAGIC: Final = b"PK\x01\x02"
_ENTRY_BYTES: Final = 46
_LENGTHS: Final = struct.Struct("<3H")
_LENGTHS_AT: Final = 28
_ENCRYPTED: Final = 0x1
_READ_METHODS: Final = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
# What `zipfile` raises for a zip it cannot read; each can hold a name from the zip.
_ZIP_ERRORS: Final = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    NotImplementedError,
    UnicodeDecodeError,
    OverflowError,
)


class ExportFaultError(Exception):
    """The file cannot be read on, and why. Holds the code and nothing of the file."""

    def __init__(self, fault: ImportFault) -> None:
        super().__init__(fault.value)
        self.fault = fault


def members_in(listing: bytes, limit: int = MAX_MEMBERS) -> int:
    """The members of a member list, walked as `zipfile` walks it: up to its end, or to where
    `zipfile` refuses it. Raises `too_many_members` at the first one above `limit`."""
    count = at = 0
    while at + _ENTRY_BYTES <= len(listing) and listing[at : at + 4] == _ENTRY_MAGIC:
        name, extra, comment = _LENGTHS.unpack_from(listing, at + _LENGTHS_AT)
        at += _ENTRY_BYTES + name + extra + comment
        count += 1
        if count > limit:
            raise ExportFaultError(ImportFault.TOO_MANY_MEMBERS)
    return count


class CountedUpload:
    """The upload on disk as `zipfile` reads it: counts the bytes read. While the member list is
    read (`listing`), no read may be larger than `LIST_BYTES`, and what a read brings may hold no
    more than `MAX_MEMBERS` members: `zipfile` reads the list in one read and makes an object of
    every member in it, whatever the zip's end record says."""

    def __init__(self, file: BinaryIO) -> None:
        self._file = file
        self.read_bytes = 0
        self.listing = True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._file.tell()

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._file.seek(offset, whence)

    def read(self, size: int = -1) -> bytes:
        if self.listing and not 0 <= size <= LIST_BYTES:
            raise ExportFaultError(ImportFault.TOO_MANY_MEMBERS)
        data = self._file.read(size)
        self.read_bytes += len(data)
        if self.listing:
            members_in(data)
        return data


def is_zip(file: BinaryIO) -> bool:
    """Whether the file starts as a zip does. Leaves it at its start."""
    start = file.read(4)
    file.seek(0)
    return start in ZIP_STARTS


def open_archive(upload: CountedUpload) -> zipfile.ZipFile:
    """The zip's member list, bounded (`CountedUpload`)."""
    try:
        archive = zipfile.ZipFile(upload)
    except _ZIP_ERRORS:
        raise ExportFaultError(ImportFault.DAMAGED_ZIP) from None
    upload.listing = False
    return archive


def is_candidate(name: str) -> bool:
    """An XML file at most one folder deep, not under `__MACOSX/`. A name that would climb out of
    a folder or starts at the root is none, though no name is ever used as a path."""
    parts = name.split("/")
    return (
        len(parts) <= 2
        and parts[-1].lower().endswith(".xml")
        and parts[0] != "__MACOSX"
        and ".." not in parts
        and not name.startswith("/")
    )


def health_member(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    """The one member that starts as a Health export (`<!DOCTYPE HealthData` or `<HealthData` in
    its first 4 KiB), whatever its name: the name is translated with the phone's language."""
    found: list[zipfile.ZipInfo] = []
    candidates = 0
    # Two members at one offset overlap: `zipfile` warns of it, with the member's name in a text
    # that goes to the process's stderr. Such a zip is refused before it can warn.
    offsets = Counter(info.header_offset for info in archive.infolist())
    for info in archive.infolist():
        if info.is_dir() or not is_candidate(info.filename):
            continue
        candidates += 1
        if candidates > MAX_CANDIDATES:
            raise ExportFaultError(ImportFault.TOO_MANY_MEMBERS)
        if offsets[info.header_offset] > 1:
            raise ExportFaultError(ImportFault.DAMAGED_ZIP)
        with open_member(archive, info) as member:
            head = _read(member, HEAD_BYTES)
        if any(start in head for start in HEALTH_STARTS):
            found.append(info)
    if not found:
        raise ExportFaultError(ImportFault.NO_HEALTH_FILE)
    if len(found) > 1:
        raise ExportFaultError(ImportFault.SEVERAL_HEALTH_FILES)
    return found[0]


def open_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> IO[bytes]:
    """A member as a stream. A password, or a way of packing that the Health app does not use
    (it stores or deflates), is refused before anything is read."""
    if info.flag_bits & _ENCRYPTED:
        raise ExportFaultError(ImportFault.ENCRYPTED)
    if info.compress_type not in _READ_METHODS:
        raise ExportFaultError(ImportFault.DAMAGED_ZIP)
    try:
        return archive.open(info)
    except _ZIP_ERRORS:
        raise ExportFaultError(ImportFault.DAMAGED_ZIP) from None


def within_bounds(xml_bytes: int, zip_bytes: int, max_xml_bytes: int, max_ratio: int) -> None:
    """Raises if the XML read so far is larger than its bound, or than `max_ratio` times the zip's
    bytes read for it, counted as at least 1 MiB."""
    if xml_bytes > max_xml_bytes:
        raise ExportFaultError(ImportFault.XML_TOO_LARGE)
    if xml_bytes > max_ratio * max(zip_bytes, MIB):
        raise ExportFaultError(ImportFault.RATIO)


def xml_chunks(
    member: IO[bytes], upload: CountedUpload, max_xml_bytes: int, max_ratio: int
) -> Iterator[bytes]:
    """The member's bytes, `READ_BYTES` at a time, each bound looked at after every read. The
    member is checked against its CRC-32 when it has been read to its end."""
    start = upload.read_bytes
    xml_bytes = 0
    while chunk := _read(member, READ_BYTES):
        xml_bytes += len(chunk)
        within_bounds(xml_bytes, upload.read_bytes - start, max_xml_bytes, max_ratio)
        yield chunk


def _read(member: IO[bytes], size: int) -> bytes:
    try:
        return member.read(size)
    except _ZIP_ERRORS:
        raise ExportFaultError(ImportFault.DAMAGED_ZIP) from None
