"""P9.3, ADR 0050, the brief's point 5: every bound of a read, counted on what was really read, each
with the case it refuses and the case beside it that passes."""

import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.support.health_export import (
    BODY_MASS,
    CDA,
    CDA_XML,
    MAIN,
    STEPS,
    entries,
    health_xml,
    list_offset,
    record,
    with_entries,
    write_export,
    write_zip,
)
from trainsync.core.settings import MIB
from trainsync.modules.apple_health.export_read import ExportBounds, ExportRead, read_export
from trainsync.modules.apple_health.export_xml import (
    HEADER_BYTES,
    MAX_DEPTH,
    MAX_SAMPLES,
    MAX_SOURCES,
    TOKEN_BYTES,
    VALUE_CHARS,
    ExportParser,
    RecordReader,
)
from trainsync.modules.apple_health.export_zip import (
    HEAD_BYTES,
    LIST_BYTES,
    MAX_CANDIDATES,
    MAX_MEMBERS,
    READ_BYTES,
    ExportFaultError,
    within_bounds,
)
from trainsync.modules.apple_health.import_schemas import LeftOutCode
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.apple_health.staging import Staging
from trainsync.modules.body.models import MeasurementKind, TotalKind

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
BOUNDS = ExportBounds(max_xml_bytes=4 << 30, max_ratio=100)
START = "2026-03-14 09:00:00 +0300"
WEIGHING = record(BODY_MASS, "78.4", "kg", START)
DECLARATION = b'<?xml version="1.0" encoding="UTF-8"?>\n'


def read(path: Path, bounds: ExportBounds = BOUNDS) -> ExportRead:
    with Staging(path.with_suffix(".sqlite")) as staging:
        return read_export(path, staging, UTC, NOW, bounds)


def export_of(tmp_path: Path, xml: bytes, compression: int = zipfile.ZIP_DEFLATED) -> Path:
    return write_export(tmp_path / "e.zip", xml, compression=compression)


def test_the_bounds_are_the_plan_s() -> None:
    """The constants of the brief's point 5 and of the zip (`docs/log/P9.3-brief.md`, Plan)."""
    assert (HEADER_BYTES, TOKEN_BYTES, MAX_DEPTH, VALUE_CHARS) == (MIB, MIB, 32, 40)
    assert (MAX_SOURCES, MAX_SAMPLES) == (1_000, 500_000)
    assert (MAX_MEMBERS, LIST_BYTES, MAX_CANDIDATES, HEAD_BYTES) == (50_000, 8 * MIB, 16, 4096)
    assert READ_BYTES == MIB


# ---------------------------------------------------------------- the XML's bytes and the ratio


@pytest.mark.parametrize(("over", "fault"), [(0, None), (1, ImportFault.XML_TOO_LARGE)])
def test_the_xml_is_read_up_to_its_bound_and_not_a_byte_more(
    tmp_path: Path, over: int, fault: ImportFault | None
) -> None:
    """The bound is a setting: here the size of the file itself, and one byte below it."""
    xml = health_xml([WEIGHING] * 3000)
    found = read(export_of(tmp_path, xml), ExportBounds(len(xml) - over, 100))
    assert found.fault is fault


@pytest.mark.parametrize(("blanks", "fault"), [(9 * MIB, None), (12 * MIB, ImportFault.RATIO)])
def test_a_member_that_unpacks_to_far_more_than_its_bytes_is_refused(
    tmp_path: Path, blanks: int, fault: ImportFault | None
) -> None:
    """Blanks deflate to almost nothing: with a ratio of 10, counted on at least 1 MiB of the zip,
    9 MiB are read and 12 MiB are not."""
    xml = health_xml([WEIGHING, " " * blanks])
    path = export_of(tmp_path, xml)
    assert path.stat().st_size < MIB
    assert read(path, ExportBounds(4 << 30, 10)).fault is fault


@pytest.mark.parametrize(
    ("xml_bytes", "zip_bytes", "fault"),
    [
        (100 * MIB, 1, None),  # the zip's bytes count as at least 1 MiB
        (100 * MIB + 1, MIB, ImportFault.RATIO),
        (200 * MIB, 2 * MIB, None),
        (200 * MIB + 1, 2 * MIB, ImportFault.RATIO),
        (300 * MIB, 3 * MIB, None),
        (300 * MIB + 1, 3 * MIB + 1, None),
        (400 * MIB, 4 * MIB, None),
        (400 * MIB + 1, 100 * MIB, ImportFault.XML_TOO_LARGE),
    ],
)
def test_the_bounds_of_bytes_and_ratio(
    xml_bytes: int, zip_bytes: int, fault: ImportFault | None
) -> None:
    if fault is None:
        within_bounds(xml_bytes, zip_bytes, 400 * MIB, 100)
        return
    with pytest.raises(ExportFaultError) as raised:
        within_bounds(xml_bytes, zip_bytes, 400 * MIB, 100)
    assert raised.value.fault is fault


def test_a_stored_member_is_never_refused_for_its_ratio(tmp_path: Path) -> None:
    xml = health_xml([WEIGHING, " " * (12 * MIB)])
    path = export_of(tmp_path, xml, zipfile.ZIP_STORED)
    assert read(path, ExportBounds(4 << 30, 10)).fault is None


def test_the_ratio_counts_the_zip_s_bytes_read_for_the_member_alone(tmp_path: Path) -> None:
    """A member list of 3 MiB read before the member gives the member no room: 15 MiB of blanks
    are still refused at a ratio of 10."""
    xml = health_xml([WEIGHING, " " * (15 * MIB)])
    plain = write_zip(tmp_path / "plain.zip", [(MAIN, xml), (CDA, CDA_XML)])
    data = plain.read_bytes()
    padded = with_entries(data, entries(3 * 1024, b"p" * (1024 - 46), list_offset(data)))
    path = tmp_path / "e.zip"
    path.write_bytes(padded)
    assert path.stat().st_size > 3 * MIB
    assert read(path, ExportBounds(4 << 30, 10)).fault is ImportFault.RATIO


# ---------------------------------------------------------------- the header


@pytest.mark.parametrize(
    ("at", "fault"), [(HEADER_BYTES, None), (HEADER_BYTES + 1, ImportFault.NO_HEALTH_DATA)]
)
def test_the_root_element_starts_within_the_first_mib(
    tmp_path: Path, at: int, fault: ImportFault | None
) -> None:
    """The member is a candidate by its `<!DOCTYPE HealthData`; the root has to follow."""
    doctype = b"<!DOCTYPE HealthData [\n<!-- made up -->\n]>\n"
    body = health_xml([WEIGHING], dtd="")
    body = body[body.index(b"<HealthData") :]
    padding = b" " * (at - len(DECLARATION) - len(doctype))
    xml = DECLARATION + doctype + padding + body
    assert xml.index(b"<HealthData") == at
    found = read(export_of(tmp_path, xml))
    assert found.fault is fault
    assert found.samples == ({MeasurementKind.WEIGHT: 1} if fault is None else {})


@pytest.mark.parametrize(
    ("blanks", "refused"), [(HEADER_BYTES + 10, False), (HEADER_BYTES + 11, True)]
)
def test_a_header_without_the_root_is_held_no_longer_than_1_mib(blanks: int, refused: bool) -> None:
    """Refused as soon as the root can no longer start within the first MiB, not at the file's
    end: the bytes before it are held."""
    parser = ExportParser(RecordReader(Sink(), UTC, NOW))
    if refused:
        with pytest.raises(ExportFaultError) as raised:
            parser.feed(b" " * blanks)
        assert raised.value.fault is ImportFault.NO_HEALTH_DATA
    else:
        parser.feed(b" " * blanks)


def test_a_file_without_the_root_element_is_refused(tmp_path: Path) -> None:
    xml = DECLARATION + b"<!DOCTYPE HealthData [\n]>\n<!-- nothing -->\n"
    assert read(export_of(tmp_path, xml)).fault is ImportFault.NO_HEALTH_DATA


# ---------------------------------------------------------------- one token


def parser_after_root() -> ExportParser:
    parser = ExportParser(RecordReader(Sink(), UTC, NOW))
    parser.feed(DECLARATION + b"<HealthData>\n")
    return parser


class Sink:
    def add_sample(self, *args: object) -> None:
        pass

    def add_record(self, *args: object) -> None:
        pass


@pytest.mark.parametrize(("held", "refused"), [(TOKEN_BYTES, False), (TOKEN_BYTES + 1, True)])
def test_the_parser_holds_at_most_1_mib_it_has_not_reported(held: int, refused: bool) -> None:
    """Measured by the parser's own byte index after each piece it is fed."""
    parser = parser_after_root()
    piece = b'<Record type="' + b"x" * (held - 14)
    assert len(piece) == held
    if refused:
        with pytest.raises(ExportFaultError) as raised:
            parser.feed(piece)
        assert raised.value.fault is ImportFault.TOKEN_TOO_LONG
    else:
        parser.feed(piece)


@pytest.mark.parametrize(
    "endless",
    [
        b'<Record type="' + b"x" * (2 * MIB + 1) + b'"/>',
        b"<!-- " + b"<x" * (MIB + 1) + b" -->",
        b"<?pi " + b"x" * (2 * MIB + 1) + b"?>",
    ],
    ids=["attribute", "comment", "instruction"],
)
def test_one_endless_token_is_refused(tmp_path: Path, endless: bytes) -> None:
    xml = health_xml([WEIGHING]).replace(b"</HealthData>", endless + b"</HealthData>")
    found = read(export_of(tmp_path, xml))
    assert found.fault is ImportFault.TOKEN_TOO_LONG
    assert found.samples == {MeasurementKind.WEIGHT: 1}


def test_a_long_attribute_below_the_bound_is_read(tmp_path: Path) -> None:
    long = record(BODY_MASS, "78.4", "kg", START, source="s" * (MIB - 1024))
    found = read(export_of(tmp_path, health_xml([long])))
    assert found.fault is None
    assert found.samples == {MeasurementKind.WEIGHT: 1}


def test_a_long_text_is_read_past(tmp_path: Path) -> None:
    """The parser hands text over as it comes, and the reader keeps none."""
    xml = health_xml([" <Note>" + "t" * (3 * MIB) + "</Note>\n", WEIGHING])
    assert read(export_of(tmp_path, xml)).fault is None


# ---------------------------------------------------------------- depth


@pytest.mark.parametrize(("depth", "fault"), [(32, None), (33, ImportFault.TOO_DEEP)])
def test_elements_are_nested_at_most_32_deep(
    tmp_path: Path, depth: int, fault: ImportFault | None
) -> None:
    """`HealthData` is the first."""
    nested = "<a>" * (depth - 1) + "</a>" * (depth - 1)
    found = read(export_of(tmp_path, health_xml([WEIGHING, nested])))
    assert found.fault is fault


# ---------------------------------------------------------------- sources and samples


@pytest.mark.parametrize(("sources", "left_out"), [(MAX_SOURCES, 0), (MAX_SOURCES + 1, 1)])
def test_steps_and_energy_come_from_at_most_1000_sources(
    tmp_path: Path, sources: int, left_out: int
) -> None:
    lines = [record(STEPS, "10", "count", START, source=f"Made-up App {n}") for n in range(sources)]
    lines.append(record(STEPS, "10", "count", START, source="Made-up App 0"))  # a known one
    found = read(export_of(tmp_path, health_xml(lines)))
    assert found.fault is None
    assert found.records == {TotalKind.STEPS: sources + 1 - left_out}
    assert found.left_out == ({LeftOutCode.TOO_MANY_SOURCES: 1} if left_out else {})


def test_an_import_holds_at_most_500000_samples(tmp_path: Path) -> None:
    """The bound is a parameter with the constant as its default: here 5."""
    assert ExportBounds(1, 10).max_samples == MAX_SAMPLES == 500_000
    lines = [record(BODY_MASS, f"7{n}.4", "kg", START) for n in range(7)]
    lines.append(record(STEPS, "10", "count", START))
    found = read(export_of(tmp_path, health_xml(lines)), ExportBounds(4 << 30, 100, 5))
    assert found.fault is None
    assert found.samples == {MeasurementKind.WEIGHT: 5}
    assert found.left_out == {LeftOutCode.TOO_MANY_SAMPLES: 2}
    assert found.records == {TotalKind.STEPS: 1}


@pytest.mark.parametrize(("samples", "left_out"), [(5, {}), (6, {LeftOutCode.TOO_MANY_SAMPLES: 1})])
def test_the_sample_bound_moved_by_one(
    tmp_path: Path, samples: int, left_out: dict[LeftOutCode, int]
) -> None:
    lines = [record(BODY_MASS, f"7{n}.4", "kg", START) for n in range(samples)]
    found = read(export_of(tmp_path, health_xml(lines)), ExportBounds(4 << 30, 100, 5))
    assert found.left_out == left_out


def test_the_bounds_hold_for_a_zip_of_one_member_too(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "e.zip", [(MAIN, health_xml([WEIGHING]))])
    assert read(path).samples == {MeasurementKind.WEIGHT: 1}
