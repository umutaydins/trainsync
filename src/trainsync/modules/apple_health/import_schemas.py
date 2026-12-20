"""Bodies, codes, limits and texts of an import of an Apple Health export (P9.3, ADR 0050): the
routes of a signed-in user under `/v1/me/apple-health/imports`, and the two under
`/v1/health/imports` that take the import's own token.

The texts are English, as every answer of the API; the web turns each code into words of its own
(P9.20). No text and no answer repeats a name, a value or a date from the file: a source's name can
hold a person's.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from trainsync.core.settings import GIB, MIB, Settings
from trainsync.modules.apple_health.models import (
    MAX_READS,
    ImportFault,
    ImportState,
)
from trainsync.modules.body.models import MeasurementKind, TotalKind

IMPORTS_PATH = "/v1/me/apple-health/imports"
# Where the browser sends the file; the public base comes from `PUBLIC_API_BASE_URL`.
UPLOAD_PATH = "/v1/health/imports"

# The bytes of one piece at most. The gateway's route takes 9 MB, so up to here the refusal is ours.
PIECE_BYTES = 8 * MIB
# An upload, and its token, end this long after the import was opened.
UPLOAD_HOURS = 24
# How many imports a user may open in 24 hours, counted from the rows.
OPENS_PER_DAY = 3
# An import's row stays this long after it ended.
ROW_DAYS = 30
# What a piece or an open must leave free on the disk.
FREE_BYTES_KEPT = 256 * MIB
# The `Retry-After` of a `no_room`.
NO_ROOM_RETRY_S = 3600

_COUNTED = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def size_text(size: int) -> str:
    """`size` in GB, or in MB below one, to one decimal and rounded down: a bound said this way is
    never above the real one (1,073,741,824 is "1 GB", 1.46 GiB is "1.4 GB")."""
    unit, name = (GIB, "GB") if size >= GIB else (MIB, "MB")
    tenths = size * 10 // unit
    whole, tenth = divmod(tenths, 10)
    return f"{whole}.{tenth} {name}" if tenth else f"{whole} {name}"


# ---------------------------------------------------------------- why a route refused


class RefusalCode(StrEnum):
    TOO_LARGE = "too_large"
    IMPORT_OPEN = "import_open"
    TOO_MANY_IMPORTS = "too_many_imports"
    NO_ROOM = "no_room"
    CREDENTIAL_REFUSED = "credential_refused"
    LENGTH_REQUIRED = "length_required"
    WRONG_OFFSET = "wrong_offset"
    NOT_STORED = "not_stored"
    IMPORT_ENDED = "import_ended"
    NOT_UPLOADING = "not_uploading"


def file_too_large(max_bytes: int) -> str:
    """The `413` of an open, with `HEALTH_IMPORT_MAX_BYTES`."""
    return (
        f"trainsync takes an export of up to {size_text(max_bytes)} ({max_bytes:,} bytes). "
        "This file is larger."
    )


def wrong_offset(received: int) -> str:
    """The `409` of a piece, with the byte the upload stands at, as the piece's address takes it."""
    return (
        "This piece does not start where the upload stands. Send the piece that starts at byte "
        f"{received}."
    )


IMPORT_OPEN = (
    "You have an import that has not ended. Go on with its upload, or wait until it has been "
    "read, or cancel it first."
)
TOO_MANY_IMPORTS = (
    f"At most {_COUNTED[OPENS_PER_DAY]} imports can be started in 24 hours. Try again later."
)
NO_ROOM = "The server has no room for this file just now. Try again in an hour."
CREDENTIAL_REFUSED = (
    "This is not a valid token for this upload: none was sent, it is wrong or was replaced by a "
    f"new one, it ran out {UPLOAD_HOURS} hours after the import was opened, or the import has "
    "ended. Ask for a new token, or open a new import."
)
LENGTH_REQUIRED = "Send each piece with a Content-Length header that holds its number of bytes."
PIECE_TOO_LARGE = (
    f"A piece holds at most {PIECE_BYTES:,} bytes and ends at the size the import was opened with."
)
NOT_STORED = "trainsync could not store this piece just now. Send it again."
IMPORT_ENDED = "This import has ended; there is nothing to cancel."
NOT_UPLOADING = "This import takes no more pieces, so it needs no new token."
NOT_FOUND = "import not found"


# ---------------------------------------------------------------- why an import failed

_DAMAGED = (
    "This export cannot be read to its end: it is damaged. Export again from the Health app. The "
    "samples read before the fault are stored; the totals of days are not."
)
FAULT_TEXTS: dict[ImportFault, str] = {
    ImportFault.NOT_A_ZIP: (
        "This file is not a zip. Send the file that Export All Health Data made, as it is."
    ),
    ImportFault.ENCRYPTED: (
        "This zip is protected by a password. Send the file as the Health app made it."
    ),
    ImportFault.TOO_MANY_MEMBERS: (
        "This zip holds far more than an export of the Health app does: too many files, or too "
        "long a list of them."
    ),
    ImportFault.NO_HEALTH_FILE: (
        "This zip holds no Health export. Send the file that Export All Health Data made."
    ),
    ImportFault.SEVERAL_HEALTH_FILES: (
        "This zip holds more than one Health export. Send one export as the Health app made it."
    ),
    ImportFault.RATIO: (
        "This zip unpacks to far more than an export of the Health app, so it is not read."
    ),
    # Also a zip packed in a way the Health app does not pack (bzip2, LZMA), or one whose members
    # overlap: no zip the app made.
    ImportFault.DAMAGED_ZIP: (
        "The file did not arrive whole, or the zip is damaged or not packed as the Health app "
        "packs it. Send the file the Health app made, as it is."
    ),
    ImportFault.DAMAGED_IOS16: (
        "This export cannot be read to its end: iOS 16.0 and 16.1 write a damaged file. Update "
        "iOS and export again. The samples read before the fault are stored; the totals of days "
        "are not."
    ),
    ImportFault.DAMAGED: _DAMAGED,
    ImportFault.NO_HEALTH_DATA: _DAMAGED,
    ImportFault.TOKEN_TOO_LONG: _DAMAGED,
    ImportFault.TOO_DEEP: _DAMAGED,
    ImportFault.STOPPED_TOO_OFTEN: (
        f"Reading this file stopped {_COUNTED[MAX_READS]} times, so it is not tried again. Export "
        "again; if the same happens, this file cannot be imported yet."
    ),
    ImportFault.WORKER_STOPPED: (
        "Reading this file stopped on the server and did not go on. Start the import again."
    ),
}


def fault_text(fault: ImportFault, settings: Settings) -> str:
    """What `error` means, for `error_text`. The bound of the XML comes from the setting."""
    if fault is ImportFault.XML_TOO_LARGE:
        return (
            f"This export is larger than {size_text(settings.health_import_max_xml_bytes)} when "
            "unpacked, which trainsync does not read."
        )
    return FAULT_TEXTS[fault]


class LeftOutCode(StrEnum):
    """Why a record of the file was not stored. A record of a type that is not read counts
    nowhere, and neither does a copy inside a correlation."""

    NO_VALUE = "no_value"
    VALUE_FORM = "value_form"
    UNIT = "unit"
    VALUE_RANGE = "value_range"
    DATE_FORM = "date_form"
    DATE_RANGE = "date_range"
    TOTAL_RANGE = "total_range"
    TOO_MANY_SOURCES = "too_many_sources"
    TOO_MANY_SAMPLES = "too_many_samples"


# ---------------------------------------------------------------- examples

# Invented values: an import of a file of 100 MiB opened at nine, read and done a few minutes later.
_ID = 12
_SIZE = 104_857_600
_OPENED = "2026-12-20T09:00:00Z"
_EXPIRES = "2026-12-21T09:00:00Z"
_UPLOAD_URL = f"https://trainsync.example.ts.net{UPLOAD_PATH}/{_ID}"
# Plainly not a token: the shape of one (43 URL-safe characters) and nothing more.
_AUTHORIZATION = "Bearer EXAMPLE-not-a-real-import-token-00000000000"
COUNTS_EXAMPLE: dict[str, Any] = {
    "samples": {
        "weight": {"inserted": 1460, "known": 12},
        "body_fat_pct": {"inserted": 1452, "known": 12},
        "lean_mass_kg": {"inserted": 1452, "known": 0},
        "height_cm": {"inserted": 3, "known": 1},
        "resting_hr": {"inserted": 2810, "known": 0},
    },
    "totals": {
        "steps": {"days": 3650, "inserted": 3610, "updated": 6},
        "active_kcal": {"days": 3020, "inserted": 2990, "updated": 4},
    },
    "repeats": 41230,
    "left_out": {"unit": 2, "date_range": 1},
}
IMPORT_EXAMPLE: dict[str, Any] = {
    "id": _ID,
    "state": "done",
    "size": _SIZE,
    "received": _SIZE,
    "read": _SIZE,
    "attempts": 1,
    "created_at": _OPENED,
    "expires_at": _EXPIRES,
    "uploaded_at": "2026-12-20T09:06:41Z",
    "started_at": "2026-12-20T09:06:42Z",
    "finished_at": "2026-12-20T09:07:19Z",
    "counts": COUNTS_EXAMPLE,
}
# Failed on the fault of iOS 16.0 and 16.1, after the samples of the first part of the file.
FAILED_EXAMPLE: dict[str, Any] = {
    **IMPORT_EXAMPLE,
    "id": _ID - 1,
    "state": "failed",
    "read": 31_457_280,
    "counts": {
        "samples": {"weight": {"inserted": 410, "known": 0}},
        "totals": {},
        "repeats": 0,
        "left_out": {},
    },
    "error": "damaged_ios16",
    "error_text": FAULT_TEXTS[ImportFault.DAMAGED_IOS16],
}
OPENED_EXAMPLE: dict[str, Any] = {
    "id": _ID,
    "state": "uploading",
    "size": _SIZE,
    "received": 0,
    "piece_bytes": PIECE_BYTES,
    "upload_url": _UPLOAD_URL,
    "authorization": _AUTHORIZATION,
    "expires_at": _EXPIRES,
}
TOKEN_EXAMPLE: dict[str, Any] = {
    "authorization": _AUTHORIZATION,
    "expires_at": _EXPIRES,
    "received": 3 * PIECE_BYTES,
}
UPLOAD_STATE_EXAMPLE: dict[str, Any] = {
    "id": _ID,
    "state": "uploading",
    "size": _SIZE,
    "received": 3 * PIECE_BYTES,
    "piece_bytes": PIECE_BYTES,
    "expires_at": _EXPIRES,
}
REFUSAL_EXAMPLE: dict[str, Any] = {
    "code": "wrong_offset",
    "detail": wrong_offset(3 * PIECE_BYTES),
    "received": 3 * PIECE_BYTES,
}


# ---------------------------------------------------------------- bodies


class ImportOpenIn(BaseModel):
    """The file that is to come."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"size": _SIZE}]})

    size: int = Field(
        gt=0,
        strict=True,
        description="The bytes of the file, as the browser's `File.size` gives them",
    )


class ImportOpenedOut(BaseModel):
    """Where to send the file, and the credential to send it with. Shown once: only the token's
    SHA-256 is stored."""

    model_config = ConfigDict(json_schema_extra={"examples": [OPENED_EXAMPLE]})

    id: int
    state: ImportState = Field(description="`uploading`")
    size: int = Field(description="The bytes of the file, as opened")
    received: int = Field(description="The bytes the server has: 0")
    piece_bytes: int = Field(description="The bytes of one piece at most")
    upload_url: str = Field(
        description=(
            f"`<PUBLIC_API_BASE_URL>{UPLOAD_PATH}/<id>`: `GET` it for how much has arrived, and "
            "send each piece to `PUT <upload_url>/pieces/<offset>`"
        )
    )
    authorization: str = Field(
        description=(
            "The value of the Authorization header for those two routes: `Bearer ` and the token "
            "(43 characters). Shown once; `POST "
            f"{IMPORTS_PATH}/<id>/token` makes a new one"
        )
    )
    expires_at: datetime = Field(
        description=f"When the upload and its token end: {UPLOAD_HOURS} hours after the open"
    )


class ImportTokenOut(BaseModel):
    """A new token for the same upload. Shown once; the token before it no longer works."""

    model_config = ConfigDict(json_schema_extra={"examples": [TOKEN_EXAMPLE]})

    authorization: str = Field(
        description="The value of the Authorization header: `Bearer ` and the token"
    )
    expires_at: datetime = Field(
        description="When the upload and its token end: as before, it does not move"
    )
    received: int = Field(description="The bytes the server has: send the piece from there")


class UploadStateOut(BaseModel):
    """How far the upload has come."""

    model_config = ConfigDict(json_schema_extra={"examples": [UPLOAD_STATE_EXAMPLE]})

    id: int
    state: ImportState
    size: int = Field(description="The bytes of the file, as opened")
    received: int = Field(
        description="The bytes the server has, from the start: the next piece starts here"
    )
    piece_bytes: int = Field(description="The bytes of one piece at most")
    expires_at: datetime = Field(description="When the upload and its token end")


class SampleCounts(BaseModel):
    inserted: int = Field(default=0, description="Samples trainsync did not have")
    known: int = Field(default=0, description="Samples trainsync had already")


class TotalCounts(BaseModel):
    days: int = Field(default=0, description="Days the file gave a total for")
    inserted: int = Field(
        default=0, description="Days trainsync had no total of this kind from an export for"
    )
    updated: int = Field(
        default=0, description="Days whose total from an earlier export the file's was above"
    )


class ImportCounts(BaseModel):
    """What a read stored and left out; never a name, a value or a date from the file. Each field
    has a default: a field added later breaks no reader."""

    samples: dict[MeasurementKind, SampleCounts] = Field(
        default_factory=dict,
        description=(
            "Per kind of sample: weight, body fat, lean body mass, height and resting heart rate"
        ),
    )
    totals: dict[TotalKind, TotalCounts] = Field(
        default_factory=dict, description="Per kind of a day's total: steps and active energy"
    )
    repeats: int = Field(
        default=0,
        description=(
            "Records of steps and active energy that repeated another one exactly, apart from the "
            "device, and were counted once"
        ),
    )
    left_out: dict[LeftOutCode, int] = Field(
        default_factory=dict, description="Records that were not stored, by why"
    )


class ImportOut(BaseModel):
    """One import: where it stands, and what it stored."""

    model_config = ConfigDict(json_schema_extra={"examples": [IMPORT_EXAMPLE, FAILED_EXAMPLE]})

    id: int
    state: ImportState
    size: int = Field(description="The bytes of the file, as opened")
    received: int = Field(description="The bytes the server has received, from the start")
    read: int = Field(description="The bytes of the file the read has gone through")
    attempts: int = Field(
        description=(
            "How often the server took up the read: again when one stopped before its end, at "
            f"most {_COUNTED[MAX_READS]} times; the next time fails the import "
            "(`stopped_too_often`)"
        )
    )
    created_at: datetime = Field(description="When the import was opened")
    expires_at: datetime = Field(
        description=(
            f"The end of the upload: {UPLOAD_HOURS} hours after the open, unless its last piece "
            "came before"
        )
    )
    uploaded_at: datetime | None = Field(default=None, description="When the last piece came")
    started_at: datetime | None = Field(default=None, description="When the last read started")
    finished_at: datetime | None = Field(default=None, description="When the import ended")
    counts: ImportCounts = Field(default_factory=ImportCounts)
    error: ImportFault | None = Field(
        default=None, description="Why it failed; null unless `state` is `failed`"
    )
    error_text: str | None = Field(default=None, description="What `error` means, in English")


class ImportListOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"imports": [IMPORT_EXAMPLE]}]})

    imports: list[ImportOut] = Field(description="Newest first")


class ImportRefusalOut(BaseModel):
    """Why a route of an import refused: a fixed code, its text in English, and what the code
    needs beside it."""

    model_config = ConfigDict(json_schema_extra={"examples": [REFUSAL_EXAMPLE]})

    code: RefusalCode
    detail: str = Field(description="What is wrong and what to do, in English")
    id: int | None = Field(default=None, description="`import_open`: the import that has not ended")
    received: int | None = Field(
        default=None, description="`wrong_offset`: the byte the next piece starts at"
    )
    state: ImportState | None = Field(default=None, description="`import_ended`: how it ended")


def refusal_example(code: RefusalCode, detail: str, **beside: object) -> dict[str, Any]:
    """An answer of a refusal, as the API document shows it."""
    return {"value": {"code": code.value, "detail": detail, **beside}}
