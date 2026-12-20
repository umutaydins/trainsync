"""Made-up exports of the Health app for tests (P9.3): nothing here is anybody's data. Sources,
devices and values are invented; the shape follows `docs/research/apple-health-export-file.md`: the
folder `apple_health_export/`, a translated name of the main XML, a DTD of about 200 lines, the
attributes of a `Record` in no fixed order, the offset of the export, `Cal` and `kcal`, body fat as
a share, repeats that differ only in `device`, records inside a `Correlation`, the sums of a
`Workout`, and the records of every type in no order.

`record` and `health_xml` build a file line by line, `write_zip` packs members, and `MadeUp`
writes a large export as a stream (from the P9.3 plan's trial generator).
"""

import random
import struct
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

MAIN = "apple_health_export/export.xml"
CDA = "apple_health_export/export_cda.xml"
# Names of the main XML in other languages (`docs/research/apple-health-export-file.md`, point 1).
TRANSLATED = (
    "eksport.xml",
    "exportar.xml",
    "导出.xml",
    "dati esportati.xml",
    "exportación.xml",
    "Export.xml",
    "Exportieren.xml",
    "輸出.xml",
    "書き出し.xml",
)

BODY_MASS = "HKQuantityTypeIdentifierBodyMass"
BODY_FAT = "HKQuantityTypeIdentifierBodyFatPercentage"
LEAN_MASS = "HKQuantityTypeIdentifierLeanBodyMass"
HEIGHT = "HKQuantityTypeIdentifierHeight"
RESTING_HR = "HKQuantityTypeIdentifierRestingHeartRate"
STEPS = "HKQuantityTypeIdentifierStepCount"
ENERGY = "HKQuantityTypeIdentifierActiveEnergyBurned"
HEART_RATE = "HKQuantityTypeIdentifierHeartRate"

DTD_LINES = [
    "<!-- HealthKit Export Version: 13 -->",
    "<!ELEMENT HealthData (ExportDate,Me,(Record|Correlation|Workout|ActivitySummary)*)>",
    "<!ATTLIST HealthData locale CDATA #REQUIRED>",
    "<!ELEMENT ExportDate EMPTY>",
    "<!ATTLIST ExportDate value CDATA #REQUIRED>",
    "<!ELEMENT Me EMPTY>",
    "<!ATTLIST Me HKCharacteristicTypeIdentifierBiologicalSex CDATA #REQUIRED>",
    "<!ELEMENT Record ((MetadataEntry|HeartRateVariabilityMetadataList)*)>",
    "<!ATTLIST Record",
    "  type CDATA #REQUIRED",
    "  unit CDATA #IMPLIED",
    "  value CDATA #IMPLIED",
    "  sourceName CDATA #REQUIRED",
    "  sourceVersion CDATA #IMPLIED",
    "  device CDATA #IMPLIED",
    "  creationDate CDATA #IMPLIED",
    "  startDate CDATA #REQUIRED",
    "  endDate CDATA #REQUIRED",
    ">",
    "<!ELEMENT MetadataEntry EMPTY>",
    "<!ATTLIST MetadataEntry key CDATA #REQUIRED value CDATA #REQUIRED>",
    "<!ELEMENT Correlation ((MetadataEntry|Record)*)>",
    "<!ELEMENT Workout ((MetadataEntry|WorkoutEvent|WorkoutStatistics|WorkoutRoute)*)>",
    "<!ELEMENT WorkoutStatistics EMPTY>",
    "<!ELEMENT ActivitySummary EMPTY>",
    "<!ENTITY madeup 'an entity that must never be expanded'>",
    *(f"<!ELEMENT Padding{i} EMPTY>" for i in range(170)),
]
DTD = "<!DOCTYPE HealthData [\n" + "\n".join(DTD_LINES) + "\n]>\n"
# The DTD of iOS 16.0 and 16.1, scrambled: `ATTLIST: no name for Attribute`, a syntax error.
DTD_IOS16 = (
    "<!DOCTYPE HealthData [\n<!-- HealthKit Export Version: 12 -->\n"
    "<!ATTLIST Record\n  type CDATA #REQUIRED\n  CDATA #IMPLIED\n  #REQUIRED value\n"
    "<!ELEMENT HealthData (ExportDate,Me,(Record|Correlation|Workout|ActivitySummary)*)\n]>\n"
)
# The doubled `startDate` of a `WorkoutStatistics` of iOS 16.0 and 16.1.
WORKOUT_IOS16 = (
    ' <Workout workoutActivityType="HKWorkoutActivityTypeRunning" sourceName="Made-up Watch"'
    ' startDate="2022-10-01 10:00:00 +0300" endDate="2022-10-01 10:40:00 +0300">\n'
    '  <WorkoutStatistics type="HKQuantityTypeIdentifierActiveEnergyBurned"'
    ' startDate="2022-10-01 10:00:00 +0300" startDate="2022-10-01 10:40:00 +0300" sum="400"'
    ' unit="Cal"/>\n </Workout>\n'
)


def date_text(moment: datetime) -> str:
    """As the export writes a date: `yyyy-MM-dd HH:mm:ss Z`."""
    return moment.strftime("%Y-%m-%d %H:%M:%S %z")


def escaped(text: str) -> str:
    """`text` in an attribute: the device of a record holds `<` and `>`."""
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def record(
    type_: str,
    value: str | None,
    unit: str | None,
    start: datetime | str,
    end: datetime | str | None = None,
    *,
    source: str | None = "Made-up Scale",
    device: str = "<<HKDevice: 0x1>, name:Made-up, model:Made-up>",
    meta: int = 0,
) -> str:
    """One `Record` line. A date given as a text is written as it is; `None` leaves an attribute
    out."""
    begins = start if isinstance(start, str) else date_text(start)
    ends = begins if end is None else end if isinstance(end, str) else date_text(end)
    attributes = {
        "type": type_,
        "sourceName": source,
        "sourceVersion": "17.1",
        "device": escaped(device),
        "unit": unit,
        "creationDate": ends,
        "startDate": begins,
        "endDate": ends,
        "value": value,
    }
    head = " <Record" + "".join(f' {k}="{v}"' for k, v in attributes.items() if v is not None)
    if not meta:
        return head + "/>\n"
    entries = "".join(f'  <MetadataEntry key="HKMadeUpKey{i}" value="{i}"/>\n' for i in range(meta))
    return head + ">\n" + entries + " </Record>\n"


def correlation(inner: str, start: datetime) -> str:
    """A `Correlation` holding `inner`: its copy of a record that also stands at the top."""
    return (
        ' <Correlation type="HKCorrelationTypeIdentifierBloodPressure" sourceName="Made-up Cuff"'
        f' startDate="{date_text(start)}" endDate="{date_text(start)}">\n'
        f" {inner} </Correlation>\n"
    )


def workout(start: datetime, energy: str = "400") -> str:
    """A `Workout` with the sum of its active energy, which is no `Record`."""
    end = start + timedelta(minutes=40)
    return (
        ' <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="40"'
        f' sourceName="Made-up Watch" startDate="{date_text(start)}" endDate="{date_text(end)}">\n'
        f'  <WorkoutStatistics type="{ENERGY}" startDate="{date_text(start)}"'
        f' endDate="{date_text(end)}" sum="{energy}" unit="Cal"/>\n </Workout>\n'
    )


def header(offset: str = "+0300", dtd: str = DTD) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f"{dtd}"
        '<HealthData locale="tr_TR">\n'
        f' <ExportDate value="2026-12-01 10:00:00 {offset}"/>\n'
        ' <Me HKCharacteristicTypeIdentifierBiologicalSex="HKBiologicalSexNotSet"/>\n'
    )


def health_xml(lines: Iterable[str], *, offset: str = "+0300", dtd: str = DTD) -> bytes:
    return (header(offset, dtd) + "".join(lines) + "</HealthData>\n").encode()


CDA_XML = (
    b'<?xml version="1.0"?>\n<ClinicalDocument xmlns="urn:hl7-org:v3"><title>made up</title>'
    b"</ClinicalDocument>\n"
)
GPX = b'<?xml version="1.0"?><gpx version="1.1"><trk><name>made up</name></trk></gpx>\n'


def export_members(xml: bytes, name: str = MAIN) -> list[tuple[str, bytes]]:
    """The members of an export: the main XML, the CDA file beside it and two routes."""
    return [
        (name, xml),
        (CDA, CDA_XML),
        ("apple_health_export/workout-routes/route_1.gpx", GPX),
        ("apple_health_export/workout-routes/route_2.gpx", GPX),
    ]


def write_zip(
    path: Path,
    members: Sequence[tuple[str | zipfile.ZipInfo, bytes]],
    *,
    compression: int = zipfile.ZIP_DEFLATED,
) -> Path:
    with zipfile.ZipFile(path, "w", compression=compression) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return path


def write_export(
    path: Path, xml: bytes, *, name: str = MAIN, compression: int = zipfile.ZIP_DEFLATED
) -> Path:
    return write_zip(path, export_members(xml, name), compression=compression)


class RawName(zipfile.ZipInfo):
    """A member whose name is written as UTF-8 bytes without the zip's UTF-8 flag, as some tools
    write a translated name: a reader decodes it as cp437."""

    def _encodeFilenameFlags(self) -> tuple[bytes, int]:  # noqa: N802  (zipfile's name)
        return self.filename.encode(), self.flag_bits & ~0x800


# Where the flags, the length of the name and the name stand in a member's local header and in its
# entry of the member list.
_HEADERS = ((b"PK\x03\x04", 6, 26, 30), (b"PK\x01\x02", 8, 28, 46))


def set_flag(archive: bytes, name: str, flag: int) -> bytes:
    """`archive` with `flag` set in the member `name`'s local header and its entry in the list:
    the way to write a member that says it is encrypted, which `zipfile` cannot."""
    data = bytearray(archive)
    encoded = name.encode()
    for magic, flags_at, length_at, name_at in _HEADERS:
        at = data.find(magic)
        while at >= 0:
            (length,) = struct.unpack_from("<H", data, at + length_at)
            if data[at + name_at : at + name_at + length] == encoded:
                (flags,) = struct.unpack_from("<H", data, at + flags_at)
                struct.pack_into("<H", data, at + flags_at, flags | flag)
            at = data.find(magic, at + 4)
    return bytes(data)


def with_zip64_end(archive: bytes) -> bytes:
    """`archive` with its end written as a zip64 end: the zip64 record and its locator before an
    end record whose counts and offsets say "see zip64"."""
    end = archive.rindex(b"PK\x05\x06")
    entries, size, offset = struct.unpack_from("<HII", archive, end + 10)
    record64 = struct.pack(
        "<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, entries, entries, size, offset
    )
    locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, end, 1)
    classic = struct.pack(
        "<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0
    )
    return archive[:end] + record64 + locator + classic


def entries(count: int, name: bytes = b"a", offset: int = 0) -> bytes:
    """A member list of `count` entries built by hand, the smallest each can be, each saying its
    member starts at `offset`."""
    fixed = (20, 0, 20, 0, 0, 0, 0, 0, 0, 0, 0)  # versions, flags, method, time, date, CRC, sizes
    after = (0, 0, 0, 0, 0, offset)  # extra, comment, disk, attributes, the member's offset
    entry = struct.pack("<4s4B4HL2L5H2L", b"PK\x01\x02", *fixed, len(name), *after) + name
    return entry * count


def with_entries(archive: bytes, listing: bytes) -> bytes:
    """`archive` with the entries of `listing` added to its member list, before its end record:
    members that `zipfile` lists and no read opens. Give them the list's own offset
    (`list_offset`), or they overlap a member."""
    end = archive.rindex(b"PK\x05\x06")
    this, total, size, offset = struct.unpack_from("<HHII", archive, end + 8)
    count = members_in_listing(listing)
    record = struct.pack(
        "<4s4H2LH", b"PK\x05\x06", 0, 0, this + count, total + count, size + len(listing), offset, 0
    )
    return archive[:end] + listing + record


def list_offset(archive: bytes) -> int:
    """Where the member list of `archive` starts."""
    end = archive.rindex(b"PK\x05\x06")
    return int(struct.unpack_from("<I", archive, end + 16)[0])


def members_in_listing(listing: bytes) -> int:
    count = at = 0
    while listing[at : at + 4] == b"PK\x01\x02":
        name, extra, comment = struct.unpack_from("<3H", listing, at + 28)
        at += 46 + name + extra + comment
        count += 1
    return count


# ---------------------------------------------------------------- a large made-up export

# The default name of a Watch has a no-break space (research file, point 6).
WATCH = "Apple\u00a0Watch"
SOURCES_STEPS = ("Telefon", WATCH, "Made\u2019s Pedometer App")
SOURCES_ENERGY = (WATCH, "Telefon", "Some Fitness App")
SOURCES_BODY = ("Made-up Scale", "Gesundheit", "Telefon")


@dataclass(frozen=True, slots=True)
class MadeUp:
    """A large export, written as a stream into a zip: `records` records of the seven types and
    others, in no order, over ten years before 2026-12-01, with exact repeats of `repeats` of
    them (another `device`). The same `seed` gives the same history at any `offset`: the moments
    are equal, the written offsets differ."""

    records: int
    seed: int = 1
    offset: str = "+0300"
    repeats: float = 0.02
    name: str = MAIN
    ios16_fault: bool = False
    level: int = 6

    def write(self, path: Path) -> Path:
        maker = _Maker(self)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=self.level) as archive:
            with archive.open(self.name, "w", force_zip64=True) as member:
                parts = [header(self.offset)]
                for number in range(self.records):
                    if self.ios16_fault and number == self.records // 2:
                        parts.append(WORKOUT_IOS16)
                    parts.append(maker.next())
                    if len(parts) >= 2000:
                        member.write("".join(parts).encode())
                        parts = []
                parts.append("</HealthData>\n")
                member.write("".join(parts).encode())
            archive.writestr(CDA, CDA_XML)
            for number in range(3):
                archive.writestr(f"apple_health_export/workout-routes/route_{number}.gpx", GPX)
        return path


class _Maker:
    def __init__(self, made_up: MadeUp) -> None:
        self._rng = random.Random(made_up.seed)
        sign = -1 if made_up.offset.startswith("-") else 1
        hours, minutes = int(made_up.offset[1:3]), int(made_up.offset[3:5])
        self._zone = timezone(sign * timedelta(hours=hours, minutes=minutes))
        self._end = datetime(2026, 12, 1, tzinfo=UTC)
        self._repeats = made_up.repeats
        self._kept: list[str] = []

    def next(self) -> str:
        if self._kept and self._rng.random() < self._repeats:
            line = self._rng.choice(self._kept)
            cut = line.index(' device="')
            close = line.index('"', cut + 9)
            return line[:cut] + f' device="{escaped(self._device())}"' + line[close + 1 :]
        line = self._one()
        if line.endswith("/>\n") and line.startswith(" <Record"):
            if len(self._kept) < 5000:
                self._kept.append(line)
            else:
                self._kept[self._rng.randrange(5000)] = line
        return line

    def _moment(self) -> datetime:
        seconds = self._rng.randrange(3650 * 86400)
        return (self._end - timedelta(seconds=seconds)).astimezone(self._zone)

    def _device(self) -> str:
        return f"<<HKDevice: 0x{self._rng.getrandbits(40):x}>, name:Made-up>"

    def _record(
        self, type_: str, unit: str, value: str, source: str, start: datetime, end: datetime
    ) -> str:
        return record(type_, value, unit, start, end, source=source, device=self._device())

    def _one(self) -> str:
        rng = self._rng
        draw = rng.random()
        start = self._moment()
        if draw < 0.40:
            end = start + timedelta(minutes=rng.randrange(1, 15))
            source = rng.choice(SOURCES_STEPS)
            return self._record(STEPS, "count", str(rng.randrange(1, 900)), source, start, end)
        if draw < 0.80:
            end = start + timedelta(minutes=rng.randrange(1, 10))
            unit = "Cal" if rng.random() < 0.7 else "kcal"
            value = f"{rng.uniform(0.01, 30):.3f}"
            return self._record(ENERGY, unit, value, rng.choice(SOURCES_ENERGY), start, end)
        if draw < 0.95:
            value = str(rng.randrange(50, 180))
            return self._record(HEART_RATE, "count/min", value, WATCH, start, start)
        if draw < 0.965:
            unit, value = (
                ("kg", f"{rng.uniform(60, 95):.2f}")
                if rng.random() < 0.8
                else ("lb", f"{rng.uniform(130, 210):.1f}")
            )
            return self._record(BODY_MASS, unit, value, rng.choice(SOURCES_BODY), start, start)
        if draw < 0.975:
            value = f"{rng.uniform(0.12, 0.32):.4f}"
            return self._record(BODY_FAT, "%", value, rng.choice(SOURCES_BODY), start, start)
        if draw < 0.98:
            value = f"{rng.uniform(50, 70):.2f}"
            return self._record(LEAN_MASS, "kg", value, "Made-up Scale", start, start)
        if draw < 0.982:
            return self._record(HEIGHT, "cm", "178", "Telefon", start, start)
        if draw < 0.99:
            value = str(rng.randrange(45, 70))
            return self._record(RESTING_HR, "count/min", value, WATCH, start, start)
        if draw < 0.995:
            inner = record("HKQuantityTypeIdentifierBloodPressureSystolic", "120", "mmHg", start)
            return correlation(inner, start)
        return workout(start)
