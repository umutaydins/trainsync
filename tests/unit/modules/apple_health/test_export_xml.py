"""P9.3, ADR 0050: the XML of an export read as a stream. The DTD is cut away before the parser
sees it, only a `Record` of the seven types straight under `HealthData` is read, the day of a record
is its local day in the account's time zone, and the faults of iOS 16.0 and 16.1 have a code."""

from collections import Counter
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from tests.support.health_export import (
    BODY_FAT,
    BODY_MASS,
    DTD_IOS16,
    ENERGY,
    HEART_RATE,
    HEIGHT,
    LEAN_MASS,
    RESTING_HR,
    STEPS,
    WATCH,
    WORKOUT_IOS16,
    correlation,
    health_xml,
    record,
    workout,
)
from trainsync.modules.apple_health.export_xml import ExportParser, RecordReader
from trainsync.modules.apple_health.export_zip import ExportFaultError
from trainsync.modules.apple_health.import_schemas import LeftOutCode
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.body.models import MeasurementKind, TotalKind

ISTANBUL = ZoneInfo("Europe/Istanbul")
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
KIRITIMATI = ZoneInfo("Pacific/Kiritimati")
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
PLUS3 = timezone(timedelta(hours=3))
MINUS4 = timezone(-timedelta(hours=4))
WEIGHT = MeasurementKind.WEIGHT

type Sample = tuple[MeasurementKind, datetime, Decimal, str | None]
type Total = tuple[TotalKind, int, int, int, Decimal, date]


class Sink:
    def __init__(self) -> None:
        self.samples: list[Sample] = []
        self.records: list[Total] = []

    def add_sample(
        self, kind: MeasurementKind, at: datetime, value: Decimal, source: str | None
    ) -> None:
        self.samples.append((kind, at, value, source))

    def add_record(
        self, kind: TotalKind, source: int, start: int, end: int, value: Decimal, day: int
    ) -> None:
        self.records.append((kind, source, start, end, value, date.fromordinal(day)))


def read(
    xml: bytes, zone: tzinfo = ISTANBUL, *, piece: int = 4096
) -> tuple[Sink, RecordReader, ImportFault | None]:
    """`xml` fed in pieces of `piece` bytes: the sink, the reader, and the fault if any."""
    sink = Sink()
    reader = RecordReader(sink, zone, NOW)
    parser = ExportParser(reader)
    try:
        for at in range(0, len(xml), piece):
            parser.feed(xml[at : at + piece])
        parser.close()
    except ExportFaultError as error:
        return sink, reader, error.fault
    return sink, reader, None


def test_the_seven_types_are_read_and_the_others_count_nowhere() -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    end = start + timedelta(minutes=5)
    sink, reader, fault = read(
        health_xml(
            [
                record(BODY_MASS, "78.4", "kg", start),
                record(BODY_FAT, "0.221", "%", start),
                record(LEAN_MASS, "61.2", "kg", start, meta=2),
                record(HEIGHT, "178", "cm", start),
                record(RESTING_HR, "52", "count/min", start, source=WATCH),
                record(STEPS, "412", "count", start, end, source=WATCH),
                record(ENERGY, "12.5", "Cal", start, end, source=WATCH),
                record(HEART_RATE, "abc", "?", start),  # another type: not even looked at
                record("HKCategoryTypeIdentifierSleepAnalysis", "InBed", None, start),
            ]
        )
    )
    assert fault is None
    at = datetime(2026, 3, 14, 6, tzinfo=UTC)
    assert sink.samples == [
        (WEIGHT, at, Decimal("78.40"), "Made-up Scale"),
        (MeasurementKind.BODY_FAT_PCT, at, Decimal("22.10"), "Made-up Scale"),
        (MeasurementKind.LEAN_MASS_KG, at, Decimal("61.20"), "Made-up Scale"),
        (MeasurementKind.HEIGHT_CM, at, Decimal("178.00"), "Made-up Scale"),
        (MeasurementKind.RESTING_HR, at, Decimal("52.00"), "Apple Watch"),
    ]
    second = int(at.timestamp())
    day = date(2026, 3, 14)
    assert sink.records == [
        (TotalKind.STEPS, 0, second, second + 300, Decimal("412"), day),
        (TotalKind.ACTIVE_KCAL, 0, second, second + 300, Decimal("12.5"), day),
    ]
    assert reader.samples.total() == 5
    assert reader.records == {TotalKind.STEPS: 1, TotalKind.ACTIVE_KCAL: 1}
    assert reader.left_out == {}


def test_a_copy_in_a_correlation_and_a_workout_s_sum_are_not_read() -> None:
    """The DTD says a record inside a `Correlation` also stands at the top; a `Workout`'s sums
    repeat the records."""
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    weighing = record(BODY_MASS, "78.4", "kg", start)
    sink, reader, fault = read(health_xml([correlation(weighing, start), workout(start)]))
    assert fault is None
    assert (sink.samples, sink.records, reader.left_out) == ([], [], {})
    sink, _, _ = read(health_xml([weighing, correlation(weighing, start)]))
    assert len(sink.samples) == 1


def test_the_dtd_is_cut_away_so_no_entity_is_ever_expanded() -> None:
    """The made-up DTD declares `&madeup;`: without it, a use of the entity is not well-formed."""
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    line = record(BODY_MASS, "78.4", "kg", start, source="&madeup;")
    sink, _, fault = read(health_xml([line]))
    assert fault is ImportFault.DAMAGED
    assert sink.samples == []


def test_the_broken_dtd_of_ios_16_is_read_past() -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    sink, _, fault = read(health_xml([record(BODY_MASS, "78.4", "kg", start)], dtd=DTD_IOS16))
    assert fault is None
    assert len(sink.samples) == 1


def test_a_doubled_attribute_is_the_fault_of_ios_16_and_keeps_what_came_before() -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    before = [record(BODY_MASS, "78.4", "kg", start), record(STEPS, "10", "count", start)]
    after = [record(BODY_MASS, "79.1", "kg", start + timedelta(days=1))]
    sink, _, fault = read(health_xml([*before, WORKOUT_IOS16, *after]))
    assert fault is ImportFault.DAMAGED_IOS16
    assert [sample[2] for sample in sink.samples] == [Decimal("78.40")]


@pytest.mark.parametrize(
    "damage",
    [
        "\x0b",  # a vertical tab in a text, which iOS has written
        "<Record",  # an element that never closes
        '<!DOCTYPE HealthData [<!ENTITY a "b">]>',  # a second DTD, inside the root
        "&undeclared;",
    ],
)
def test_any_other_fault_is_damaged(damage: str) -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    xml = health_xml([record(BODY_MASS, "78.4", "kg", start), f" <Note>{damage}</Note>\n"])
    sink, _, fault = read(xml)
    assert fault is ImportFault.DAMAGED
    assert len(sink.samples) == 1


def test_a_file_that_ends_inside_the_root_is_damaged() -> None:
    xml = health_xml([])
    _, _, fault = read(xml[: xml.rindex(b"</HealthData>")])
    assert fault is ImportFault.DAMAGED


@pytest.mark.parametrize("piece", [1, 7, 4096, 1 << 20])
def test_the_pieces_the_file_comes_in_change_nothing(piece: int) -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    lines = [record(BODY_MASS, f"{70 + n}.5", "kg", start + timedelta(hours=n)) for n in range(5)]
    sink, _, fault = read(health_xml(lines), piece=piece)
    assert fault is None
    assert [sample[2] for sample in sink.samples] == [Decimal(f"{70 + n}.50") for n in range(5)]


# 23:30 UTC on 2026-03-14 is the 15th in Istanbul and the 14th in Los Angeles; 12:00 UTC is the
# 14th in both.
LATE = datetime(2026, 3, 14, 23, 30, tzinfo=UTC)
NOON = datetime(2026, 3, 14, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("moment", "zone", "day"),
    [
        (LATE, ISTANBUL, date(2026, 3, 15)),
        (LATE, LOS_ANGELES, date(2026, 3, 14)),
        (NOON, ISTANBUL, date(2026, 3, 14)),
        (NOON, LOS_ANGELES, date(2026, 3, 14)),
    ],
)
def test_the_day_of_a_record_is_its_local_day_in_the_account_s_zone(
    moment: datetime, zone: ZoneInfo, day: date
) -> None:
    """Whatever offset the export wrote: it is that of the export, not of the measurement."""
    for offset in (PLUS3, MINUS4, UTC):
        written = moment.astimezone(offset)
        sink, _, _ = read(health_xml([record(STEPS, "10", "count", written)]), zone)
        assert [total[5] for total in sink.records] == [day]


def test_two_offsets_of_one_history_read_the_same() -> None:
    """The same records exported in summer at +0300 and on a journey at -0400, around a local
    midnight of Istanbul (21:00 UTC)."""
    midnight = datetime(2026, 3, 14, 21, tzinfo=UTC)
    moments = [midnight + timedelta(minutes=30 * n - 60) for n in range(5)]

    def export(offset: timezone) -> bytes:
        lines = []
        for n, moment in enumerate(moments):
            begins = moment.astimezone(offset)
            lines.append(record(BODY_MASS, f"7{n}.4", "kg", begins))
            lines.append(record(ENERGY, f"1{n}.5", "Cal", begins, begins + timedelta(minutes=5)))
        return health_xml(lines, offset=f"{begins:%z}")

    first, _, _ = read(export(PLUS3))
    second, _, _ = read(export(MINUS4))
    assert first.samples == second.samples
    assert first.records == second.records
    assert {total[5] for total in first.records} == {date(2026, 3, 14), date(2026, 3, 15)}


@pytest.mark.parametrize(
    ("written", "zone", "kept"),
    [
        ("1899-12-31 23:59:59 +0000", UTC, False),
        ("1900-01-01 00:00:00 +0000", UTC, True),
        ("2026-12-21 23:59:59 +0000", UTC, True),  # the day after the account's today
        ("2026-12-22 00:00:00 +0000", UTC, False),
        # In Los Angeles `NOW` is the 20th as well; the 22nd in UTC is still its 21st until 08:00.
        ("2026-12-22 07:59:59 +0000", LOS_ANGELES, True),
        ("2026-12-22 08:00:00 +0000", LOS_ANGELES, False),
        ("2026-12-21 23:59:59 -0800", UTC, False),
        # In Kiritimati (+14) `NOW` is already the 21st: its day after is the 22nd until 10:00 UTC.
        ("2026-12-22 09:59:59 +0000", KIRITIMATI, True),
        ("2026-12-22 10:00:00 +0000", KIRITIMATI, False),
    ],
)
def test_a_record_s_day_lies_from_1900_to_the_day_after_today(
    written: str, zone: tzinfo, kept: bool
) -> None:
    """Judged in the account's zone."""
    lines = [record(BODY_MASS, "78.4", "kg", written), record(STEPS, "1", "count", written)]
    sink, reader, fault = read(health_xml(lines), zone)
    assert fault is None
    assert (len(sink.samples), len(sink.records)) == ((1, 1) if kept else (0, 0))
    assert reader.left_out == ({} if kept else {LeftOutCode.DATE_RANGE: 2})


def test_a_date_beyond_what_a_moment_holds_is_out_of_range() -> None:
    _, reader, fault = read(
        health_xml([record(BODY_MASS, "78.4", "kg", "0001-01-01 00:00:00 +1400")])
    )
    assert fault is None
    assert reader.left_out == {LeftOutCode.DATE_RANGE: 1}


def test_each_fault_of_a_record_is_counted_by_its_first_code() -> None:
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    sink, reader, fault = read(
        health_xml(
            [
                record(BODY_MASS, None, "kg", start),
                record(BODY_MASS, "78,4", "kg", start),
                record(BODY_MASS, "78.4", "kilo", start),
                record(BODY_MASS, "78.4", "kg", "2026-03-14T09:00:00+0300"),
                record(STEPS, "10", "count", start, "yesterday"),
                record(BODY_MASS, "78.4", "kg", "1899-01-01 00:00:00 +0300"),
                record(BODY_MASS, "0.001", "kg", start),
                record(ENERGY, "1,5", "cal", start),  # the value comes first
                record(BODY_MASS, "78.4", "kg", start),
            ]
        )
    )
    assert fault is None
    assert reader.left_out == Counter(
        {
            LeftOutCode.NO_VALUE: 1,
            LeftOutCode.VALUE_FORM: 2,
            LeftOutCode.UNIT: 1,
            LeftOutCode.DATE_FORM: 2,
            LeftOutCode.DATE_RANGE: 1,
            LeftOutCode.VALUE_RANGE: 1,
        }
    )
    assert len(sink.samples) == 1


def test_a_source_s_name_has_one_form() -> None:
    """A no-break space is a space, as for the Shortcut: one source of totals, one sample key."""
    start = datetime(2026, 3, 14, 9, tzinfo=PLUS3)
    sink, _, _ = read(
        health_xml(
            [
                record(STEPS, "10", "count", start, source=WATCH),
                record(STEPS, "11", "count", start, source="Apple Watch"),
                record(STEPS, "12", "count", start, source="  Apple   Watch "),
                record(STEPS, "13", "count", start, source="Made-up Phone"),
                record(STEPS, "14", "count", start, source=None),
                record(STEPS, "15", "count", start, source=""),
                record(BODY_MASS, "78.4", "kg", start, source="  Made-up\u00a0Scale"),
                record(BODY_MASS, "78.4", "kg", start, source=None),
            ]
        )
    )
    assert [total[1] for total in sink.records] == [0, 0, 0, 1, 2, 2]
    assert [sample[3] for sample in sink.samples] == ["Made-up Scale", None]
