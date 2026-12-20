"""P9.3, ADR 0050: one read of an export, from the zip to the staging file. What it counts adds up
to what the file holds, the same history with another offset reads the same, a fault keeps what may
be kept, the read says how far it has come and stops when asked, and nothing of the file comes
back."""

import random
import zipfile
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tests.support.health_export import (
    BODY_FAT,
    BODY_MASS,
    ENERGY,
    HEART_RATE,
    MAIN,
    RESTING_HR,
    STEPS,
    MadeUp,
    correlation,
    health_xml,
    record,
    workout,
    write_export,
)
from trainsync.modules.apple_health.export_read import (
    ExportBounds,
    ExportRead,
    ReadStoppedError,
    read_export,
)
from trainsync.modules.apple_health.export_zip import (
    CountedUpload,
    ExportFaultError,
    open_archive,
    open_member,
    xml_chunks,
)
from trainsync.modules.apple_health.import_schemas import LeftOutCode
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.apple_health.staging import STAGED_ROWS, Staging
from trainsync.modules.body.models import MeasurementKind, TotalKind

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
ISTANBUL = ZoneInfo("Europe/Istanbul")
BOUNDS = ExportBounds(max_xml_bytes=4 << 30, max_ratio=100)
MIB = 1 << 20


def read(path: Path, zone: ZoneInfo = ISTANBUL) -> ExportRead:
    with Staging(path.with_suffix(".sqlite")) as staging:
        return read_export(path, staging, zone, NOW, BOUNDS)


def staged(path: Path, zone: ZoneInfo = ISTANBUL) -> tuple[ExportRead, list[object], list[object]]:
    """The read, and what its staging file holds to be written."""
    with Staging(path.with_suffix(".sqlite")) as staging:
        found = read_export(path, staging, zone, NOW, BOUNDS)
        samples = [sample for batch in staging.samples(1000) for sample in batch]
        totals = [total for batch in staging.totals(1000) for total in batch]
    return found, samples, totals


# What each kind of line of a made-up mixture is to count as: a sample, a record of a total, a code
# it is left out for, or nothing.
SAMPLE = "sample"
TOTAL = "total"
NOWHERE = "nowhere"


def mixture(rng: random.Random) -> tuple[list[str], Counter[str], set[tuple[str, ...]]]:
    """Lines of every kind in no order, what each is to count as, and the records of totals as
    their keys (a repeat has the key of one before)."""
    lines: list[str] = []
    expected: Counter[str] = Counter()
    keys: set[tuple[str, ...]] = set()
    totals: list[str] = []
    base = datetime(2026, 3, 1, tzinfo=timezone(timedelta(hours=3)))
    for _ in range(rng.randrange(20, 60)):
        start = base + timedelta(minutes=rng.randrange(60 * 24 * 30))
        end = start + timedelta(minutes=rng.randrange(1, 10))
        source = rng.choice(["Made-up Watch", "Made-up Phone", "Made-up App"])
        draw = rng.randrange(14)
        if draw == 0:
            lines.append(record(BODY_MASS, f"{rng.uniform(60, 90):.2f}", "kg", start))
            expected[SAMPLE] += 1
        elif draw == 1:
            lines.append(record(BODY_FAT, f"{rng.uniform(0.1, 0.3):.3f}", "%", start))
            expected[SAMPLE] += 1
        elif draw == 2:
            lines.append(record(RESTING_HR, str(rng.randrange(40, 80)), "count/min", start))
            expected[SAMPLE] += 1
        elif draw in (3, 4) or (draw == 5 and not totals):
            kind, unit = rng.choice([(STEPS, "count"), (ENERGY, "Cal"), (ENERGY, "kcal")])
            value = str(rng.randrange(1, 50))
            totals.append(record(kind, value, unit, start, end, source=source))
            lines.append(totals[-1])
            expected[TOTAL] += 1
            keys.add((kind, source, str(start), str(end), value))
        elif draw == 5:
            lines.append(rng.choice(totals).replace("0x1", "0x2"))  # the same, another device
            expected[TOTAL] += 1
        elif draw == 6:
            lines.append(record(BODY_MASS, "78,4", "kg", start))
            expected[LeftOutCode.VALUE_FORM] += 1
        elif draw == 7:
            lines.append(record(ENERGY, "12", "cal", start, end))
            expected[LeftOutCode.UNIT] += 1
        elif draw == 8:
            lines.append(record(STEPS, "12", "count", "2026-03-01", end))
            expected[LeftOutCode.DATE_FORM] += 1
        elif draw == 9:
            lines.append(record(BODY_MASS, "500", "kg", start))
            expected[LeftOutCode.VALUE_RANGE] += 1
        elif draw == 10:
            lines.append(record(BODY_MASS, None, "kg", start))
            expected[LeftOutCode.NO_VALUE] += 1
        elif draw == 11:
            lines.append(record(STEPS, "12", "count", "1850-01-01 00:00:00 +0000", end))
            expected[LeftOutCode.DATE_RANGE] += 1
        elif draw == 12:
            lines.append(correlation(record(BODY_MASS, "70", "kg", start), start))
            expected[NOWHERE] += 1
        else:
            lines.append(rng.choice([workout(start), record(HEART_RATE, "60", "count/min", start)]))
            expected[NOWHERE] += 1
    return lines, expected, keys


def test_what_a_read_counts_adds_up_over_made_up_mixtures(tmp_path: Path) -> None:
    for seed in range(300):
        lines, expected, keys = mixture(random.Random(seed))
        path = write_export(tmp_path / f"e{seed}.zip", health_xml(lines))
        found = read(path)
        assert found.fault is None, seed
        assert sum(found.samples.values()) == expected[SAMPLE], seed
        assert sum(found.records.values()) == expected[TOTAL], seed
        assert found.repeats == expected[TOTAL] - len(keys), seed
        assert found.left_out == {
            code: count for code, count in expected.items() if isinstance(code, LeftOutCode)
        }, seed


def test_the_same_history_at_another_offset_reads_the_same(tmp_path: Path) -> None:
    """Exported in summer at +0300 and on a journey at -0400: the same samples and totals."""
    summer = staged(MadeUp(20_000, offset="+0300").write(tmp_path / "summer.zip"))
    journey = staged(MadeUp(20_000, offset="-0400").write(tmp_path / "journey.zip"))
    assert summer == journey
    found, samples, totals = summer
    assert found.fault is None
    assert len(samples) == sum(found.samples.values()) > 0
    assert len(totals) == sum(found.days.values()) > 0
    assert found.repeats > 0


def test_the_fault_of_ios_16_keeps_the_samples_before_it_and_no_total(tmp_path: Path) -> None:
    found, samples, totals = staged(MadeUp(4000, ios16_fault=True).write(tmp_path / "e.zip"))
    whole, _, _ = staged(MadeUp(4000).write(tmp_path / "whole.zip"))
    assert found.fault is ImportFault.DAMAGED_IOS16
    assert 0 < len(samples) == sum(found.samples.values()) < sum(whole.samples.values())
    assert totals == []
    assert (found.days, found.repeats) == ({}, 0)


def test_a_fault_that_keeps_no_sample_returns_nothing_but_itself(tmp_path: Path) -> None:
    """Read past more samples than are held before a write, then refused for its size: nothing of
    it is kept, neither in the file nor held."""
    path = MadeUp(100_000).write(tmp_path / "e.zip")
    with Staging(tmp_path / "s.sqlite") as staging:
        found = read_export(path, staging, ISTANBUL, NOW, ExportBounds(25 * MIB, 100))
        assert found == ExportRead(ImportFault.XML_TOO_LARGE)
        staging.flush()
        assert list(staging.samples(1000)) == []
        assert list(staging.totals(1000)) == []
    # The samples lie all through the file: what 25 MiB of it hold is well above what is held.
    with zipfile.ZipFile(path) as archive:
        xml_bytes = archive.getinfo(MAIN).file_size
    samples = sum(read(path).samples.values())
    assert samples * 25 * MIB > 1.2 * STAGED_ROWS * xml_bytes


class Counting(Staging):
    """A staging file that counts the samples a read puts into it."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.added = 0

    def add_sample(
        self, kind: MeasurementKind, at: datetime, value: Decimal, source: str | None
    ) -> None:
        self.added += 1
        super().add_sample(kind, at, value, source)


def weighings_and_steps(pairs: int) -> list[str]:
    """A weighing and a record of steps every six hours from 2018 on: about 610 bytes a pair."""
    start = datetime(2018, 1, 1, 8, tzinfo=timezone(timedelta(hours=3)))
    lines: list[str] = []
    for n in range(pairs):
        moment = start + timedelta(hours=6 * n)
        lines.append(record(BODY_MASS, f"{70 + n % 100 / 10:.1f}", "kg", moment))
        lines.append(
            record(STEPS, str(100 + n % 900), "count", moment, moment + timedelta(minutes=5))
        )
    return lines


def to_its_fault(path: Path, bounds: ExportBounds) -> tuple[ExportRead, int, list[object]]:
    """A read that ends in a fault: what it returned, the samples it put into the staging file
    before the fault, and everything the file holds to be written afterwards, held rows too."""
    with Counting(path.with_suffix(".sqlite")) as staging:
        found = read_export(path, staging, ISTANBUL, NOW, bounds)
        staging.flush()
        kept = [row for batch in staging.samples(1000) for row in batch]
        kept += [row for batch in staging.totals(1000) for row in batch]
    return found, staging.added, kept


def test_a_crc_that_fails_at_the_member_s_end_keeps_none_of_the_samples_read_before(
    tmp_path: Path,
) -> None:
    """C1: a member's CRC-32 is known at its end alone, so what was read before cannot be trusted.
    The member is several reads long: thousands of samples went into the staging file before the
    fault, more than are held before a write, and none of them is kept."""
    xml = health_xml(weighings_and_steps(10_000))
    path = write_export(tmp_path / "e.zip", xml, compression=zipfile.ZIP_STORED)
    data = path.read_bytes()
    last = data.rindex(b'sourceVersion="17.1"')
    path.write_bytes(data[:last] + b'sourceVersion="17.2"' + data[last + 20 :])
    assert len(xml) > 5 * MIB
    found, added, kept = to_its_fault(path, BOUNDS)
    assert found.fault is ImportFault.DAMAGED_ZIP
    assert added > 2 * STAGED_ROWS
    assert found == ExportRead(ImportFault.DAMAGED_ZIP)
    assert kept == []


def test_a_member_refused_for_its_ratio_keeps_none_of_the_samples_read_before(
    tmp_path: Path,
) -> None:
    """C1: the history is whole and read, then blanks follow that deflate to almost nothing; at a
    ratio of 10 the member is refused once more than 10 MiB were read, and none of the samples
    read before is kept."""
    xml = health_xml([*weighings_and_steps(5_000), " " * (12 * MIB)])
    path = write_export(tmp_path / "e.zip", xml)
    assert path.stat().st_size < MIB
    found, added, kept = to_its_fault(path, ExportBounds(4 << 30, 10))
    assert found.fault is ImportFault.RATIO
    assert added == 5_000
    assert found == ExportRead(ImportFault.RATIO)
    assert kept == []


def test_a_day_whose_total_is_out_of_range_is_left_out_by_its_records(tmp_path: Path) -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=timezone(timedelta(hours=3)))
    lines = [
        record(STEPS, "0", "count", start),
        record(STEPS, "0", "count", start + timedelta(minutes=1)),
        record(STEPS, "12", "count", start + timedelta(days=1)),
    ]
    found, _, totals = staged(write_export(tmp_path / "e.zip", health_xml(lines)))
    assert found.left_out == {LeftOutCode.TOTAL_RANGE: 2}
    assert found.days == {TotalKind.STEPS: 1}
    assert len(totals) == 1


def test_the_read_says_how_far_it_has_come(tmp_path: Path) -> None:
    path = MadeUp(30_000).write(tmp_path / "e.zip")
    positions: list[int] = []
    with Staging(tmp_path / "s.sqlite") as staging:
        found = read_export(path, staging, ISTANBUL, NOW, BOUNDS, progress=positions.append)
    assert found.fault is None
    assert len(positions) > 3
    assert positions == sorted(positions)
    assert positions[0] > 0
    assert positions[-1] <= path.stat().st_size


def test_the_read_stops_when_asked(tmp_path: Path) -> None:
    path = MadeUp(30_000).write(tmp_path / "e.zip")
    asked: list[int] = []

    def stop() -> bool:
        asked.append(1)
        return len(asked) >= 2

    with Staging(tmp_path / "s.sqlite") as staging, pytest.raises(ReadStoppedError):
        read_export(path, staging, ISTANBUL, NOW, BOUNDS, stop=stop)
    assert len(asked) == 2


CANARY = "Canary\u00a0Person\u2019s Phone 4711"


def test_nothing_of_the_file_is_in_what_a_read_returns(tmp_path: Path) -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=timezone(timedelta(hours=3)))
    lines = [
        record(BODY_MASS, "47.11", "kg", start, source=CANARY),
        record(BODY_MASS, "47,11", "kg", start, source=CANARY),
        record(STEPS, "4711", "count", start, source=CANARY),
    ]
    name = "apple_health_export/Canary 4711.xml"
    for compression in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED):
        path = write_export(tmp_path / f"e{compression}.zip", health_xml(lines), name=name)
        for found in (read(path), _broken(path)):
            assert "4711" not in repr(found)
            assert "Canary" not in repr(found)


def _broken(path: Path) -> ExportRead:
    data = path.read_bytes()
    broken = path.with_name("broken-" + path.name)
    broken.write_bytes(data.replace(b"</HealthData>", b"</HealthDatb>"))
    return read(broken)


def test_an_error_of_zipfile_never_carries_a_name_on(tmp_path: Path) -> None:
    """`zipfile` names the member in "Bad CRC-32 for file …": the error goes, its code stays."""
    name = "apple_health_export/Canary 4711.xml"
    path = write_export(tmp_path / "e.zip", health_xml([]), name=name, compression=0)
    path.write_bytes(path.read_bytes().replace(b'locale="tr_TR"', b'locale="tr_TX"', 1))
    with path.open("rb") as file:
        upload = CountedUpload(file)
        with open_archive(upload) as archive:
            info = archive.getinfo(name)
            with open_member(archive, info) as member, pytest.raises(ExportFaultError) as raised:
                list(xml_chunks(member, upload, 4 << 30, 100))
    error = raised.value
    assert error.fault is ImportFault.DAMAGED_ZIP
    assert "Canary" not in str(error)
    assert error.__cause__ is None
    assert error.__suppress_context__


def test_an_export_without_records_is_read_to_its_end(tmp_path: Path) -> None:
    found, samples, totals = staged(write_export(tmp_path / "e.zip", health_xml([])))
    assert found == ExportRead(None)
    assert (samples, totals) == ([], [])
