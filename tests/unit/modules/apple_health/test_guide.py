"""P9.2: `docs/apple-health-shortcut.md` says what the code does. Its lines are read without a
problem, and its tables hold the code's kinds, units, codes and texts. `make compose-smoke` runs
the commands between its `cut` marks."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trainsync.modules.apple_health.kinds import KIND_NAMES, UNITS, kind_named
from trainsync.modules.apple_health.lines import LinesRead, lines_of, read_lines
from trainsync.modules.apple_health.schemas import (
    CREDENTIAL_REFUSED,
    DICTIONARIES,
    INGEST_BODY_EXAMPLE,
    INGEST_PATH,
    LINE_FORM,
    MAX_BYTES,
    MAX_LINES,
    NO_LINE_USED_EXAMPLE,
    NO_TEXT,
    NOT_JSON,
    NOT_STORED,
    PROBLEM_TEXTS,
    REQUESTS_PER_HOUR,
    TOO_LARGE,
    TOO_MANY_REQUESTS,
    IngestOut,
)
from trainsync.modules.body.models import MeasurementKind

GUIDE = (Path(__file__).resolve().parents[4] / "docs" / "apple-health-shortcut.md").read_text(
    encoding="utf-8"
)
NOW = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
WORDS = {
    "weight",
    "body fat percentage",
    "lean body mass",
    "height",
    "resting heart rate",
    "steps",
    "active energy",
}


def cut(name: str) -> str:
    """The code block between the marks of `name`, as `scripts/compose_smoke.sh` cuts it."""
    [block] = re.findall(
        rf"<!-- cut: {name} -->\n *```\w+\n(.*?)\n *```\n *<!-- /cut -->", GUIDE, re.S
    )
    return str(block)


def table(first_heading: str) -> list[list[str]]:
    """The rows of the table whose first column has that heading."""
    [rows] = re.findall(
        rf"^\| {re.escape(first_heading)} \|.*\n\| ---.*\n((?:\|.*\n)+)", GUIDE, re.M
    )
    return [
        [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", row)[1:-1]]
        for row in rows.splitlines()
    ]


def read(text: str) -> LinesRead:
    return read_lines(lines_of(text), NOW)


def test_the_lines_of_the_guide_are_read_without_a_problem() -> None:
    result = read(cut("lines"))
    assert (result.problems, result.ignored, result.refused) == ([], 0, 0)
    assert list(result.by_kind.values()) == [1] * len(WORDS)


def test_the_json_of_the_guide_is_the_example_of_the_api_document() -> None:
    assert json.loads(cut("json")) == INGEST_BODY_EXAMPLE


def test_the_command_of_the_guide_sends_samples_that_can_be_deleted_again() -> None:
    """No total of a day: no route takes one back."""
    command = cut("send")
    [body] = re.findall(r"-d '(.*)' \\", command)
    result = read(json.loads(body)["samples"])
    assert (len(result.samples), result.totals, result.problems) == (2, [], [])
    assert f'"$TS_URL{INGEST_PATH}"' in command


def test_the_lines_to_build_are_read_once_the_phone_has_filled_them_in() -> None:
    """Each line with a detail in brackets, as a phone fills it in."""
    details = {"[Value]": "62", "[Start Date]": "2026-10-18T00:00:00+03:00", "[Source]": "Scale"}
    lines = re.findall(r"^ *(\w.* \| \[Value\] .*)$", GUIDE, re.M)
    assert [line.split(" |")[0] for line in lines] == ["weight", "steps", "active energy"]
    for line, unit in zip(lines, ("kg", "", "kcal"), strict=True):
        for detail, value in (details | {"[Unit]": unit}).items():
            line = line.replace(detail, value)
        result = read(line)
        assert (result.problems, sum(result.by_kind.values())) == ([], 1), line


def test_the_table_of_kinds_is_the_code_s() -> None:
    """Both names of a kind are taken, and the units are the ones of the kind."""
    rows = table("Type in the Shortcut")
    assert {row[1].strip("`") for row in rows} == WORDS
    assert {kind_named(word) for word in WORDS} == set(KIND_NAMES.values())
    for in_the_shortcut, word, days, units in rows:
        kind = kind_named(word.strip("`"))
        assert kind is not None
        assert kind_named(in_the_shortcut) == kind
        known = {unit.casefold() for unit in units.split(", ")}
        assert known == (set(UNITS[kind]) if kind in UNITS else {"any: it is not read"})
        # A scale can stand unused for days, and a block that finds nothing can stop the Shortcut.
        assert days == ("14" if isinstance(kind, MeasurementKind) else "3")


def test_the_texts_of_the_answers_are_the_api_s() -> None:
    assert table("In the answer") == [
        [f"`{name}`", field.description] for name, field in IngestOut.model_fields.items()
    ]
    assert table("`code`") == [[f"`{code}`", text] for code, text in PROBLEM_TEXTS.items()]
    assert table("Status") == [
        ["`400`", NOT_JSON],
        ["`400`", NO_TEXT],
        ["`400`", DICTIONARIES],
        ["`401`", CREDENTIAL_REFUSED],
        ["`413`", TOO_LARGE],
        ["`422`", NO_LINE_USED_EXAMPLE],
        ["`429`", TOO_MANY_REQUESTS],
        ["`503`", NOT_STORED],
    ]


def test_the_good_answer_adds_up() -> None:
    [answer] = re.findall(r'^ *(\{"inserted".*\})$', GUIDE, re.M)
    out = IngestOut.model_validate_json(answer)
    assert out.inserted == sum(out.by_kind.values()) > 0
    assert (out.updated, out.duplicate, out.ignored, out.refused, out.problems) == (0, 0, 0, 0, [])


@pytest.mark.parametrize(
    "text",
    [
        f"One request holds at most {MAX_LINES:,} lines and {MAX_BYTES // 1000} KB.",
        f"One account sends at most {REQUESTS_PER_HOUR} requests in an hour.",
        f"trainsync takes {REQUESTS_PER_HOUR} in an hour",
        LINE_FORM,
    ],
)
def test_the_limits_and_the_form_are_the_code_s(text: str) -> None:
    assert text in GUIDE.replace("\n", " ")
