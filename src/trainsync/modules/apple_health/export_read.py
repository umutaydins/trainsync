"""One read of an Apple Health export (P9.3, ADR 0050): the zip, its main XML, and the staging
file, with every bound of the brief's point 5. Pure: no database and no route. It runs in a thread
of the worker, looks at its stop flag after every MiB and says how far it has come.

Afterwards the staging file holds exactly what is to be written: the samples, unless the file
cannot be trusted, and the totals of days, only when the file was read to its end. Nothing that it
returns holds a name, a value or a date from the file.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Final

from trainsync.modules.apple_health.export_xml import MAX_SAMPLES, ExportParser, RecordReader
from trainsync.modules.apple_health.export_zip import (
    CountedUpload,
    ExportFaultError,
    health_member,
    is_zip,
    open_archive,
    open_member,
    xml_chunks,
)
from trainsync.modules.apple_health.import_schemas import LeftOutCode
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.apple_health.staging import Staging
from trainsync.modules.body.models import MeasurementKind, TotalKind

# The faults after which the samples read before them are stored: the XML could not be read to its
# end. The CRC-32 is known at the member's end alone, so it need not have confirmed those bytes,
# and after two requests with different bytes for one place of the upload they need not be the
# file's own (ADR 0050, "Update (M8, 2026-12-23)"). After any other fault the bytes cannot be
# trusted, or nothing was read.
KEEPS_SAMPLES: Final = frozenset(
    {
        ImportFault.DAMAGED,
        ImportFault.DAMAGED_IOS16,
        ImportFault.NO_HEALTH_DATA,
        ImportFault.TOKEN_TOO_LONG,
        ImportFault.TOO_DEEP,
    }
)


@dataclass(frozen=True, slots=True)
class ExportBounds:
    """What one read may read: `HEALTH_IMPORT_MAX_XML_BYTES`, `HEALTH_IMPORT_MAX_RATIO`, and the
    samples of one import."""

    max_xml_bytes: int
    max_ratio: int
    max_samples: int = MAX_SAMPLES


@dataclass(frozen=True, slots=True)
class ExportRead:
    """What a read found. `samples` and `days` are what the staging file holds to be written,
    `records` the records of totals read, their repeats among them, and `repeats` those repeats,
    once days were summed. After a fault that keeps no sample, nothing but the fault."""

    fault: ImportFault | None
    samples: dict[MeasurementKind, int] = field(default_factory=dict)
    records: dict[TotalKind, int] = field(default_factory=dict)
    days: dict[TotalKind, int] = field(default_factory=dict)
    repeats: int = 0
    left_out: dict[LeftOutCode, int] = field(default_factory=dict)


class ReadStoppedError(Exception):
    """The stop flag was set: the worker stops, or the import was cancelled."""


def read_export(
    upload: Path,
    staging: Staging,
    zone: tzinfo,
    now: datetime,
    bounds: ExportBounds,
    *,
    stop: Callable[[], bool] = lambda: False,
    progress: Callable[[int], None] = lambda position: None,
) -> ExportRead:
    """Reads `upload` into `staging`. The day of a record is its local day in `zone`, judged at
    `now`. `progress` gets the bytes of the upload gone through after every MiB of XML. Raises
    `ReadStoppedError` when `stop()` says so, and `OSError` for a fault of the disk."""
    records = RecordReader(staging, zone, now, bounds.max_samples)
    try:
        _read(upload, records, bounds, stop, progress)
    except ExportFaultError as error:
        if error.fault not in KEEPS_SAMPLES:
            staging.drop_samples()
            return ExportRead(error.fault)
        staging.flush()
        return ExportRead(
            error.fault,
            samples=dict(records.samples),
            records=dict(records.records),
            left_out=dict(records.left_out),
        )
    staging.flush()
    sums = staging.sum_days()
    if sums.out_of_range:
        records.left_out[LeftOutCode.TOTAL_RANGE] += sums.out_of_range
    return ExportRead(
        None,
        samples=dict(records.samples),
        records=dict(records.records),
        days=sums.days,
        repeats=staging.repeats,
        left_out=dict(records.left_out),
    )


def _read(
    upload: Path,
    records: RecordReader,
    bounds: ExportBounds,
    stop: Callable[[], bool],
    progress: Callable[[int], None],
) -> None:
    with upload.open("rb") as file:
        if not is_zip(file):
            raise ExportFaultError(ImportFault.NOT_A_ZIP)
        counted = CountedUpload(file)
        with open_archive(counted) as archive:
            info = health_member(archive)
            parser = ExportParser(records)
            with open_member(archive, info) as member:
                for chunk in xml_chunks(member, counted, bounds.max_xml_bytes, bounds.max_ratio):
                    parser.feed(chunk)
                    if stop():
                        raise ReadStoppedError
                    progress(counted.tell())
            parser.close()
