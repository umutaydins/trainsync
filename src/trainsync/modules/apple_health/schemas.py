"""Bodies, limits and texts of `/v1/me/apple-health` and `POST /v1/health/ingest` (P9.2, ADR 0049).

The texts speak to somebody who reads the Shortcut's answer on a phone, and the guide is to use
the same words. None of them repeats what was sent: with its parts in another order, a line has
the name of a device, which can hold a person's, where the number belongs.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# The path the Shortcut is told to call; the public base comes from `PUBLIC_API_BASE_URL`.
INGEST_PATH = "/v1/health/ingest"

# What one request and one user may send. The bytes stay below the gateway's 1 MB, whose own 413
# has an empty body: up to here the answer is ours.
MAX_LINES = 5_000
MAX_BYTES = 900_000
REQUESTS_PER_HOUR = 60

LINE_FORM = "kind | value | unit | start date | source"
KINDS = (
    "weight, body fat percentage, lean body mass, height, resting heart rate, steps, active energy"
)


# ---------------------------------------------------------------- the errors of the ingest

CREDENTIAL_REFUSED = (
    "This is not a valid trainsync health token. The Authorization header must hold the word "
    "Bearer, one space and the token. If the token was replaced or removed, put in a new one."
)
TOO_MANY_REQUESTS = (
    f"The limit is {REQUESTS_PER_HOUR} requests an hour. A later run sends these samples again, "
    "as long as they are still within its days."
)
TOO_LARGE = (
    f"This is more than one request can hold: at most {MAX_LINES:,} lines and "
    f"{MAX_BYTES // 1000} KB. Let the Find Health Samples blocks look for fewer days."
)
NOT_JSON = (
    "The request body is not JSON. In Get Contents of URL, set Request Body to JSON and add one "
    "Text field named samples."
)
NO_TEXT = (
    "The field samples is missing or holds something that is not text. In Get Contents of URL, "
    "add one Text field named samples that holds the lines."
)
DICTIONARIES = (
    "The field samples holds dictionaries. trainsync reads lines of text, one per sample: "
    + LINE_FORM
)
NOT_STORED = (
    "trainsync could not store the samples just now. A later run sends them again, as long as "
    "they are still within its days."
)


def no_line_used(sent: int, line: int, problem: str) -> str:
    """The `422`: how many lines came, and the first problem with its line."""
    return f"No line could be used ({sent} sent). Line {line}: {problem}"


# ---------------------------------------------------------------- what can be wrong with a line


# Of a line with several faults only the first is named, so that the counts add up to the lines. The
# order: parts, kind, value not a plain number, unit, two readings, range, date. Whether a value has
# two readings or is too high depends on its unit. Several totals of a day are judged last.
class ProblemCode(StrEnum):
    """`unknown_kind` counts as `ignored`, `no_samples` is not about a line, and every other one
    counts as `refused`."""

    PARTS = "parts"
    UNKNOWN_KIND = "unknown_kind"
    VALUE = "value"
    VALUE_TWO_READINGS = "value_two_readings"
    VALUE_RANGE = "value_range"
    UNIT_MISSING = "unit_missing"
    UNIT = "unit"
    START_DATE = "start_date"
    DAY = "day"
    DATE_RANGE = "date_range"
    SEVERAL_TOTALS = "several_totals"
    NO_SAMPLES = "no_samples"


PROBLEM_TEXTS: dict[ProblemCode, str] = {
    ProblemCode.PARTS: (
        f"A line needs at least four parts with a vertical bar between them: {LINE_FORM}"
    ),
    ProblemCode.UNKNOWN_KIND: (
        f"This kind is not known here. Write it in English, as one of these: {KINDS}. No other "
        "kind is taken."
    ),
    ProblemCode.VALUE: "The value is not a plain number such as 78.4 or 78,4.",
    ProblemCode.VALUE_TWO_READINGS: (
        "The value can be read in two ways, as thousands or as decimals, so it was left out. Send "
        "it without a thousands separator. If it has none, round the value to a whole number."
    ),
    ProblemCode.VALUE_RANGE: (
        "The value is 0 after rounding, or too high for this kind. Check the value and its unit."
    ),
    ProblemCode.UNIT_MISSING: "The unit is missing. Add the Unit of the sample to the line.",
    ProblemCode.UNIT: (
        "This unit is not known for this kind. Known are kg, lb and st for a weight and a lean "
        "body mass; cm, m, in and ft for a height; kcal and kJ for energy."
    ),
    ProblemCode.START_DATE: (
        "The start date needs a time and an offset, such as 2026-10-18T07:42:10+03:00. Set the "
        "date format of Start Date to ISO 8601 and include the time."
    ),
    ProblemCode.DAY: (
        "A day's total needs its day, such as 2026-10-18. Set the date format of Start Date to "
        "ISO 8601."
    ),
    ProblemCode.DATE_RANGE: "The start date lies before 1900 or more than a day ahead.",
    ProblemCode.SEVERAL_TOTALS: (
        "There are several values for one day. Turn on Group By Day for steps and active energy, "
        "and choose one source."
    ),
    ProblemCode.NO_SAMPLES: (
        "No sample came with this request. The phone may have been locked, the Shortcut may not "
        "be allowed to read Health, or there was nothing in these days."
    ),
}


# ---------------------------------------------------------------- examples

# Invented values. The first line has a decimal comma, the last one a plain day and no source.
INGEST_BODY_EXAMPLE: dict[str, Any] = {
    "samples": (
        "weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home\n"
        "body fat percentage | 22.1 | % | 2026-10-18T07:42:10+03:00 | Xiaomi Home\n"
        "steps | 8214 | count | 2026-10-18"
    )
}
# 21 lines: 18 that could be used, two of a kind that is not taken and one with a wrong date.
INGEST_EXAMPLE: dict[str, Any] = {
    "inserted": 5,
    "updated": 2,
    "duplicate": 11,
    "ignored": 2,
    "refused": 1,
    "by_kind": {"weight": 6, "body_fat_pct": 6, "steps": 3, "active_kcal": 3},
    "problems": [
        {
            "code": "unknown_kind",
            "line": 4,
            "lines": 2,
            "text": PROBLEM_TEXTS[ProblemCode.UNKNOWN_KIND],
        },
        {
            "code": "start_date",
            "line": 9,
            "lines": 1,
            "text": PROBLEM_TEXTS[ProblemCode.START_DATE],
        },
    ],
}
NO_LINE_USED_EXAMPLE = no_line_used(21, 1, PROBLEM_TEXTS[ProblemCode.UNKNOWN_KIND])
_URL_EXAMPLE = f"https://trainsync.example.ts.net{INGEST_PATH}"
# The phone reached trainsync this morning, without samples; the last ones came a day before.
APPLE_HEALTH_EXAMPLE: dict[str, Any] = {
    "url": _URL_EXAMPLE,
    "token_set": True,
    "token_created_at": "2026-12-17T18:00:00Z",
    "last_request_at": "2026-12-20T05:31:12Z",
    "last_data_at": "2026-12-19T05:28:40Z",
}
# Plainly not a token: the shape of one (43 URL-safe characters) and nothing more.
HEALTH_TOKEN_EXAMPLE: dict[str, Any] = {
    "url": _URL_EXAMPLE,
    "authorization": "Bearer EXAMPLE-not-a-real-health-token-00000000000",
}


# ---------------------------------------------------------------- bodies


class AppleHealthOut(BaseModel):
    """Whether you have a health token and when it was last used; never the token itself."""

    model_config = ConfigDict(json_schema_extra={"examples": [APPLE_HEALTH_EXAMPLE]})

    url: str = Field(
        description=f"Where the Shortcut sends the samples: `<PUBLIC_API_BASE_URL>{INGEST_PATH}`"
    )
    token_set: bool = Field(
        description="Whether you have a token; the token itself is never shown again"
    )
    token_created_at: datetime | None = Field(
        description=(
            "When this token was made; null without one. If that was not you, make a new one"
        )
    )
    last_request_at: datetime | None = Field(
        description=(
            "When a request with this token last arrived, whatever came of it; null if none has. "
            "One over the hourly limit does not count, nor one that failed in trainsync (a 5xx "
            "answer)."
        )
    )
    last_data_at: datetime | None = Field(
        description=(
            "When a request with this token last brought a sample or a total that could be used, "
            "new or known; null if none has. One that failed in trainsync (a 5xx answer) does not "
            "count. A phone that has been locked for a while cannot read Health, so a run on it "
            "changes nothing here."
        )
    )


class HealthTokenOut(BaseModel):
    """What to put into the Shortcut. Shown once: only the token's SHA-256 is stored."""

    model_config = ConfigDict(json_schema_extra={"examples": [HEALTH_TOKEN_EXAMPLE]})

    url: str = Field(
        description=f"Where the Shortcut sends the samples: `<PUBLIC_API_BASE_URL>{INGEST_PATH}`"
    )
    authorization: str = Field(
        description=(
            "The value of the Authorization header: `Bearer ` and the token (43 characters). "
            "Shown once; make a new one if it is lost"
        )
    )


class HealthIngestIn(BaseModel):
    """What the Shortcut sends. Other fields are ignored."""

    model_config = ConfigDict(json_schema_extra={"examples": [INGEST_BODY_EXAMPLE]})

    samples: str | list[str] = Field(
        description=f"One line of text per sample, `{LINE_FORM}`, or a list of such texts"
    )


class IngestProblem(BaseModel):
    code: ProblemCode = Field(description="A fixed word for the problem")
    line: int | None = Field(
        description=(
            "The first line with this problem, counted from 1 without the blank ones; null if it "
            "is not about a line"
        )
    )
    lines: int = Field(description="How many lines were left out for it")
    text: str = Field(description="What is wrong and what to change, in English")


class IngestOut(BaseModel):
    """What came of each line. The five counts add up to the lines that are not blank."""

    model_config = ConfigDict(json_schema_extra={"examples": [INGEST_EXAMPLE]})

    inserted: int = Field(description="Samples, and totals of a day, that trainsync did not have")
    updated: int = Field(description="Totals of a day that have grown")
    duplicate: int = Field(
        description=(
            "Lines that brought nothing new: a sample trainsync has, or a day's total that is not "
            "above the stored one"
        )
    )
    ignored: int = Field(
        description="Lines left out: a kind that is not taken here, or a day's total of 0"
    )
    refused: int = Field(
        description=(
            "Lines that could not be used for a reason other than those of `ignored`; `problems` "
            "says why"
        )
    )
    by_kind: dict[str, int] = Field(
        description=(
            "How many lines of each kind could be used. A block of your Shortcut that sent nothing "
            "is missing here"
        )
    )
    problems: list[IngestProblem] = Field(
        description=(
            "What was wrong, one entry for each kind of problem, the first one first. Of a line "
            "with several faults only the first is named"
        )
    )
