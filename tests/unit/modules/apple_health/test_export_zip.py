"""P9.3, ADR 0050: the zip of an export. The main XML is found by its start and not by its name,
nothing is unpacked and no name is used, the member list is bounded on what `zipfile` really reads,
and a zip that cannot be read has a code that says why."""

import struct
import warnings
import zipfile
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest

from tests.support.health_export import (
    CDA,
    CDA_XML,
    GPX,
    MAIN,
    TRANSLATED,
    MadeUp,
    RawName,
    entries,
    export_members,
    health_xml,
    list_offset,
    record,
    set_flag,
    with_entries,
    with_zip64_end,
    write_export,
    write_zip,
)
from trainsync.modules.apple_health.export_read import ExportBounds, ExportRead, read_export
from trainsync.modules.apple_health.export_zip import (
    LIST_BYTES,
    MAX_CANDIDATES,
    MAX_MEMBERS,
    CountedUpload,
    ExportFaultError,
    is_candidate,
    members_in,
    open_archive,
)
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.apple_health.staging import Staging
from trainsync.modules.body.models import MeasurementKind

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
BOUNDS = ExportBounds(max_xml_bytes=4 << 30, max_ratio=100)
WEIGHING = record(
    "HKQuantityTypeIdentifierBodyMass", "78.4", "kg", "2026-03-14 09:00:00 +0300", meta=1
)
XML = health_xml([WEIGHING])


def read(path: Path, bounds: ExportBounds = BOUNDS) -> ExportRead:
    with Staging(path.with_suffix(".sqlite")) as staging:
        return read_export(path, staging, UTC, NOW, bounds)


def fault_of(path: Path) -> ImportFault | None:
    return read(path).fault


def weighed(found: ExportRead) -> bool:
    """Read to its end, with the one weighing."""
    return found.fault is None and found.samples == {MeasurementKind.WEIGHT: 1}


@pytest.mark.parametrize("name", ["export.xml", *TRANSLATED])
def test_the_main_xml_is_found_by_its_start_whatever_its_name(tmp_path: Path, name: str) -> None:
    path = write_export(tmp_path / "e.zip", XML, name=f"apple_health_export/{name}")
    assert weighed(read(path))


def test_a_name_without_the_zip_s_utf8_flag_is_found(tmp_path: Path) -> None:
    raw = RawName("apple_health_export/\u5bfc\u51fa.xml")
    path = write_zip(tmp_path / "e.zip", [(raw, XML), (CDA, CDA_XML)])
    with zipfile.ZipFile(path) as archive:
        assert not archive.infolist()[0].flag_bits & 0x800
        assert archive.infolist()[0].filename != "apple_health_export/\u5bfc\u51fa.xml"
    assert weighed(read(path))


@pytest.mark.parametrize("name", ["export.xml", "Export.XML", "a/b.xml"])
def test_an_xml_at_most_one_folder_deep_is_looked_into(tmp_path: Path, name: str) -> None:
    assert weighed(read(write_zip(tmp_path / "e.zip", [(name, XML)])))


def test_the_root_element_alone_is_a_health_start(tmp_path: Path) -> None:
    """An export without the DTD."""
    path = write_export(tmp_path / "e.zip", health_xml([WEIGHING], dtd=""))
    assert weighed(read(path))


@pytest.mark.parametrize(
    "name",
    [
        "apple_health_export/deeper/export.xml",
        "__MACOSX/export.xml",
        "../export.xml",
        "/export.xml",
        "apple_health_export/export.txt",
    ],
)
def test_no_other_member_is_a_candidate(tmp_path: Path, name: str) -> None:
    """A Health start in it changes nothing; a name that climbs out or starts at the root is
    never a candidate, though no name is used as a path."""
    assert not is_candidate(name)
    path = write_zip(tmp_path / "e.zip", [(name, XML), (CDA, CDA_XML)])
    assert fault_of(path) is ImportFault.NO_HEALTH_FILE


def test_a_copy_under_macosx_is_not_a_second_export(tmp_path: Path) -> None:
    members = [*export_members(XML), ("__MACOSX/export.xml", XML)]
    assert weighed(read(write_zip(tmp_path / "e.zip", members)))


@pytest.mark.parametrize(
    "members",
    [
        [(CDA, CDA_XML), ("apple_health_export/workout-routes/r.gpx", GPX)],
        [],
        [("apple_health_export/export.xml", b"<?xml version='1.0'?>\n<Other/>\n")],
    ],
    ids=["cda alone", "empty", "another xml"],
)
def test_a_zip_without_a_health_export_is_refused(
    tmp_path: Path, members: list[tuple[str, bytes]]
) -> None:
    assert fault_of(write_zip(tmp_path / "e.zip", members)) is ImportFault.NO_HEALTH_FILE


def test_two_health_exports_are_refused(tmp_path: Path) -> None:
    members = [*export_members(XML), ("other/export.xml", XML)]
    assert fault_of(write_zip(tmp_path / "e.zip", members)) is ImportFault.SEVERAL_HEALTH_FILES


@pytest.mark.parametrize(
    ("others", "fault"),
    [(MAX_CANDIDATES - 1, None), (MAX_CANDIDATES, ImportFault.TOO_MANY_MEMBERS)],
)
def test_at_most_16_xml_files_are_looked_into(
    tmp_path: Path, others: int, fault: ImportFault | None
) -> None:
    members = [(f"x/{n}.xml", CDA_XML) for n in range(others)] + [(MAIN, XML)]
    assert fault_of(write_zip(tmp_path / "e.zip", members)) is fault


def test_a_member_with_a_password_is_refused(tmp_path: Path) -> None:
    archive = write_export(tmp_path / "plain.zip", XML, compression=zipfile.ZIP_STORED)
    path = tmp_path / "e.zip"
    path.write_bytes(set_flag(archive.read_bytes(), MAIN, 0x1))
    assert fault_of(path) is ImportFault.ENCRYPTED


def test_a_password_on_a_member_that_is_no_candidate_changes_nothing(tmp_path: Path) -> None:
    archive = write_export(tmp_path / "plain.zip", XML, compression=zipfile.ZIP_STORED)
    path = tmp_path / "e.zip"
    path.write_bytes(
        set_flag(archive.read_bytes(), "apple_health_export/workout-routes/route_1.gpx", 0x1)
    )
    assert weighed(read(path))


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_a_way_of_packing_the_health_app_does_not_use_is_refused(
    tmp_path: Path, compression: int
) -> None:
    path = write_export(tmp_path / "e.zip", XML, compression=compression)
    assert fault_of(path) is ImportFault.DAMAGED_ZIP


@pytest.mark.parametrize("compression", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_a_stored_and_a_deflated_export_are_read(tmp_path: Path, compression: int) -> None:
    assert weighed(read(write_export(tmp_path / "e.zip", XML, compression=compression)))


def test_a_zip64_export_is_read(tmp_path: Path) -> None:
    """The member with zip64 sizes, and the end of the zip as a zip64 record."""
    made = MadeUp(200).write(tmp_path / "made.zip")
    path = tmp_path / "e.zip"
    path.write_bytes(with_zip64_end(made.read_bytes()))
    with zipfile.ZipFile(path) as archive:
        assert len(archive.infolist()) == 5
    found = read(path)
    assert found.fault is None
    assert found.samples


def test_a_member_whose_crc_does_not_match_is_damaged(tmp_path: Path) -> None:
    """Known at the member's end alone. This member is one read long, so nothing was read before
    the fault; that nothing read before it is kept is held on a member of several reads
    (`test_export_read.py`)."""
    path = write_export(tmp_path / "e.zip", XML, compression=zipfile.ZIP_STORED)
    data = path.read_bytes()
    path.write_bytes(data.replace(b'value="78.4"', b'value="79.4"', 1))
    found = read(path)
    assert found == ExportRead(ImportFault.DAMAGED_ZIP)


def test_a_deflated_member_that_is_broken_is_damaged(tmp_path: Path) -> None:
    path = MadeUp(2000).write(tmp_path / "e.zip")
    data = bytearray(path.read_bytes())
    middle = len(data) // 3
    data[middle : middle + 64] = bytes(64)
    path.write_bytes(bytes(data))
    assert fault_of(path) in (ImportFault.DAMAGED_ZIP, ImportFault.DAMAGED)


@pytest.mark.parametrize(
    "start",
    [b"", b"export", b"\x89PNG\r\n\x1a\n", b"PK\x01\x02", b'<?xml version="1.0"?>'],
    ids=["empty", "text", "png", "a list entry", "xml"],
)
def test_a_file_that_does_not_start_as_a_zip_is_no_zip(tmp_path: Path, start: bytes) -> None:
    path = tmp_path / "e.zip"
    path.write_bytes(start + XML)
    assert fault_of(path) is ImportFault.NOT_A_ZIP


def test_a_zip_that_did_not_arrive_whole_is_damaged(tmp_path: Path) -> None:
    path = write_export(tmp_path / "e.zip", XML)
    path.write_bytes(path.read_bytes()[:-30])
    assert fault_of(path) is ImportFault.DAMAGED_ZIP


def test_a_member_that_overlaps_another_is_damaged_and_named_nowhere(tmp_path: Path) -> None:
    """The main XML listed twice at one offset: `zipfile` would warn with the member's name, so the
    file is refused before it is opened."""
    data = write_export(tmp_path / "plain.zip", XML).read_bytes()
    start = list_offset(data)
    first = data[start : data.index(b"PK\x01\x02", start + 4)]
    path = tmp_path / "e.zip"
    path.write_bytes(with_entries(data, first))
    with zipfile.ZipFile(path) as archive:
        assert [info.filename for info in archive.infolist()].count(MAIN) == 2
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert fault_of(path) is ImportFault.DAMAGED_ZIP


# ---------------------------------------------------------------- the member list


def test_members_are_counted_as_zipfile_walks_them() -> None:
    listing = entries(3) + entries(1, b"longer-name") + b"PK\x01\x02" + bytes(10)
    assert members_in(listing) == 4
    assert members_in(b"PK\x05\x06" + entries(5)) == 0


@pytest.mark.parametrize(("count", "refused"), [(MAX_MEMBERS, False), (MAX_MEMBERS + 1, True)])
def test_a_member_list_holds_at_most_50000_members(count: int, refused: bool) -> None:
    listing = entries(count)
    if refused:
        with pytest.raises(ExportFaultError) as raised:
            members_in(listing)
        assert raised.value.fault is ImportFault.TOO_MANY_MEMBERS
    else:
        assert members_in(listing) == MAX_MEMBERS


@pytest.mark.parametrize(
    ("size", "refused"), [(LIST_BYTES, False), (LIST_BYTES + 1, True), (-1, True)]
)
def test_zipfile_reads_at_most_8_mib_while_it_reads_the_list(size: int, refused: bool) -> None:
    upload = CountedUpload(BytesIO(bytes(LIST_BYTES + 10)))
    if refused:
        with pytest.raises(ExportFaultError) as raised:
            upload.read(size)
        assert raised.value.fault is ImportFault.TOO_MANY_MEMBERS
    else:
        assert len(upload.read(size)) == LIST_BYTES
        assert upload.read_bytes == LIST_BYTES


def test_the_bound_on_a_read_ends_with_the_list(tmp_path: Path) -> None:
    path = write_export(tmp_path / "e.zip", XML)
    with path.open("rb") as file:
        upload = CountedUpload(file)
        assert upload.listing
        with open_archive(upload) as archive:
            assert len(archive.infolist()) == 4
        assert not upload.listing


def test_a_member_is_read_in_any_size_once_the_list_is_read() -> None:
    upload = CountedUpload(BytesIO(bytes(LIST_BYTES + 10)))
    upload.listing = False
    assert len(upload.read(LIST_BYTES + 1)) == LIST_BYTES + 1


def by_hand(listing: bytes, declared_size: int | None = None) -> bytes:
    """A zip of a member list alone: a local header of no member before it, and the end record."""
    start = b"PK\x03\x04" + bytes(26)
    count = members_in(listing, limit=1 << 30)
    size = len(listing) if declared_size is None else declared_size
    end = struct.pack(
        "<4s4H2LH", b"PK\x05\x06", 0, 0, count & 0xFFFF, count & 0xFFFF, size, len(start), 0
    )
    return start + listing + end


@pytest.mark.parametrize(
    ("count", "fault"),
    [(MAX_MEMBERS, ImportFault.NO_HEALTH_FILE), (MAX_MEMBERS + 1, ImportFault.TOO_MANY_MEMBERS)],
)
def test_a_zip_of_too_many_members_is_refused_before_zipfile_lists_them(
    tmp_path: Path, count: int, fault: ImportFault
) -> None:
    path = tmp_path / "e.zip"
    path.write_bytes(by_hand(entries(count)))
    assert fault_of(path) is fault


@pytest.mark.parametrize(
    ("extra", "fault"),
    [(0, ImportFault.NO_HEALTH_FILE), (1, ImportFault.TOO_MANY_MEMBERS)],
)
def test_a_member_list_of_more_than_8_mib_is_refused(
    tmp_path: Path, extra: int, fault: ImportFault
) -> None:
    """8,192 entries of 1,024 bytes are 8 MiB: listed. One byte more is refused before it is
    read, whatever the end record says the members are."""
    listing = entries(LIST_BYTES // 1024, b"n" * (1024 - 46))
    assert len(listing) == LIST_BYTES
    path = tmp_path / "e.zip"
    path.write_bytes(by_hand(listing, declared_size=len(listing) + extra))
    assert fault_of(path) is fault
