"""P9.3: `docs/apple-health-import.md` says what the code does. Its blocks name the API's paths and
the size of a piece, their `sed` lines find what they look for in the API's own answers, and its
tables and numbers are the code's codes, texts and limits. `make compose-smoke` runs the blocks
between its `cut` marks against a made-up export, with a break in the middle."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from trainsync.core.settings import MIB, Settings
from trainsync.modules.apple_health.export_xml import (
    FIRST_DAY,
    MAX_SAMPLES,
    MAX_SOURCES,
    VALUE_CHARS,
)
from trainsync.modules.apple_health.import_schemas import (
    CREDENTIAL_REFUSED,
    IMPORT_ENDED,
    IMPORT_EXAMPLE,
    IMPORT_OPEN,
    IMPORTS_PATH,
    NO_ROOM,
    NO_ROOM_RETRY_S,
    NOT_STORED,
    NOT_UPLOADING,
    OPENED_EXAMPLE,
    OPENS_PER_DAY,
    PIECE_BYTES,
    PIECE_TOO_LARGE,
    ROW_DAYS,
    TOKEN_EXAMPLE,
    TOO_MANY_IMPORTS,
    UPLOAD_HOURS,
    UPLOAD_PATH,
    UPLOAD_STATE_EXAMPLE,
    ImportCounts,
    ImportOpenedOut,
    ImportOut,
    ImportTokenOut,
    LeftOutCode,
    RefusalCode,
    SampleCounts,
    TotalCounts,
    UploadStateOut,
    fault_text,
    file_too_large,
    size_text,
    wrong_offset,
)
from trainsync.modules.apple_health.kinds import EXPORT_TYPES, EXPORT_UNITS
from trainsync.modules.apple_health.models import MAX_READS, ImportFault, ImportState
from trainsync.modules.body.models import MeasurementKind, TotalKind

GUIDE = (Path(__file__).resolve().parents[4] / "docs" / "apple-health-import.md").read_text(
    encoding="utf-8"
)
# The guide's words, with every line break and indentation as one space.
WORDS = " ".join(GUIDE.split())
DEFAULTS = Settings.model_construct()
MAX_BYTES: int = Settings.model_fields["health_import_max_bytes"].default
BLOCKS = ("sign-in", "owner", "open", "send", "state", "sign-out", "new-token", "cancel")
# What the blocks that print an answer with a token take out of it first.
NO_TOKEN = """sed 's/"authorization":"[^"]*",//'"""


def cut(name: str) -> str:
    """The code block between the marks of `name`, as `scripts/compose_smoke.sh` cuts it."""
    [block] = re.findall(
        rf"<!-- cut: {name} -->\n *```\w+\n(.*?)\n *```\n *<!-- /cut -->", GUIDE, re.S
    )
    return str(block)


def table(first_heading: str) -> list[list[str]]:
    """The cells of the rows of the table whose first column has that heading."""
    [rows] = re.findall(
        rf"^\| {re.escape(first_heading)} \|.*\n\| ---.*\n((?:\|.*\n)+)", GUIDE, re.M
    )
    return [[cell.strip() for cell in row.split("|")[1:-1]] for row in rows.splitlines()]


def answer(model: type[BaseModel], example: dict[str, Any]) -> str:
    """`example` as the API writes it: the model's JSON, its fields in order, without spaces."""
    dumped = model.model_validate(example).model_dump(mode="json")
    return json.dumps(dumped, separators=(",", ":"), ensure_ascii=False)


def found_by(block: str, variable: str, text: str, **values: str) -> str | None:
    """What the `sed -n 's/…/\\1/p'` that sets `variable` in `block` takes out of the line
    `text`, or None; `values` stand for the shell's variables in its pattern."""
    command = " ".join(block.split("\n")).split(f"{variable}=$(", 1)[1]
    [pattern] = re.findall(r"""sed -n ['"]s/(.*?)/\\1/p['"]""", command)[:1]
    pattern = pattern.replace('\\"', '"').replace(r"\(", "(").replace(r"\)", ")")
    for name, value in values.items():
        pattern = pattern.replace(f"${name}", value)
    match = re.fullmatch(pattern, text)
    return match[1] if match else None


def printed(name: str, text: str) -> str:
    """`text` as the block `name` prints it: through its `sed` that leaves out the token."""
    [line] = [line for line in cut(name).splitlines() if line.lstrip().startswith("printf '%s\\n'")]
    assert line.endswith(f"| {NO_TOKEN}"), line
    return re.sub(r'"authorization":"[^"]*",', "", text)


# ---------------------------------------------------------------- the blocks


def test_the_blocks_send_to_the_api_s_paths() -> None:
    assert '--data-binary @- "$TS_URL/v1/auth/login"' in cut("sign-in")
    assert f'"$TS_URL{IMPORTS_PATH}"; echo' in cut("sign-in")
    assert f'"$TS_URL{IMPORTS_PATH}"; echo' in cut("owner")
    assert f'"$TS_URL{IMPORTS_PATH}")' in cut("open")
    assert f'"$TS_URL{UPLOAD_PATH}/$TS_ID")' in cut("send")
    assert f'"$TS_URL{UPLOAD_PATH}/$TS_ID/pieces/$TS_RECEIVED")' in cut("send")
    assert f'"$TS_URL{IMPORTS_PATH}/$TS_ID"; echo' in cut("state")
    assert f'-X POST "$TS_URL{IMPORTS_PATH}/$TS_ID/token")' in cut("new-token")
    assert f'-X DELETE "$TS_URL{IMPORTS_PATH}/$TS_ID"' in cut("cancel")
    assert '-X POST "$TS_URL/v1/auth/logout"' in cut("sign-out")


def test_a_piece_is_as_large_as_the_api_takes_and_starts_at_the_server_s_count() -> None:
    send = cut("send")
    assert f"| head -c {PIECE_BYTES} >" in send
    assert 'tail -c +"$((TS_RECEIVED + 1))" "$TS_FILE"' in send
    assert "--data-binary @" in send  # with its Content-Length, so never `length_required`
    assert f"in pieces of {PIECE_BYTES // MIB} MiB" in WORDS


def test_no_block_puts_a_credential_on_a_command_line_or_prints_a_token() -> None:
    """A session, a key and a token go to `curl` on its standard input (`-K -`); the sign-in sends
    the password the same way. The answers that hold a token are printed without it."""
    for name in BLOCKS:
        commands = cut(name).replace("\\\n", " ")
        assert not re.search(r"-H ['\"](Authorization|X-API-Key)", commands), name
        for command in commands.splitlines():
            if "curl" in command and "$TS_URL" in command:
                assert "-K -" in command or "--data-binary @- " in command, command
    opened = answer(ImportOpenedOut, OPENED_EXAMPLE)
    assert str(OPENED_EXAMPLE["authorization"]) not in printed("open", opened)
    token = answer(ImportTokenOut, TOKEN_EXAMPLE)
    assert str(TOKEN_EXAMPLE["authorization"]) not in printed("new-token", token)


def test_the_open_finds_the_id_and_the_token_in_the_api_s_answer() -> None:
    opened = answer(ImportOpenedOut, OPENED_EXAMPLE)
    assert found_by(cut("open"), "TS_ID", opened) == str(OPENED_EXAMPLE["id"])
    assert found_by(cut("open"), "TS_UPLOAD", opened) == OPENED_EXAMPLE["authorization"]
    refused = json.dumps(
        {"code": "import_open", "detail": IMPORT_OPEN, "id": 11}, separators=(",", ":")
    )
    assert found_by(cut("open"), "TS_ID", refused) is None


def test_the_new_token_is_found_in_the_api_s_answer() -> None:
    new = answer(ImportTokenOut, TOKEN_EXAMPLE)
    assert found_by(cut("new-token"), "TS_UPLOAD", new) == TOKEN_EXAMPLE["authorization"]


@pytest.mark.parametrize(
    ("size", "found"),
    [(UPLOAD_STATE_EXAMPLE["size"], str(UPLOAD_STATE_EXAMPLE["received"])), (1234, None)],
)
def test_the_send_goes_on_from_the_server_s_count_only_for_a_file_of_its_size(
    size: int, found: str | None
) -> None:
    """The count is read from the answer only when the import's size is the file's: a piece of
    another file is never sent, and the loop stops."""
    state = answer(UploadStateOut, UPLOAD_STATE_EXAMPLE)
    assert found_by(cut("send"), "TS_RECEIVED", state, TS_SIZE=str(size)) == found


def test_a_refusal_with_a_count_stops_the_send() -> None:
    """A refusal holds no `size`: the loop prints it and ends, also `wrong_offset`, which holds a
    `received`."""
    refusal = {"code": "wrong_offset", "detail": wrong_offset(8), "received": 8}
    text = json.dumps(refusal, separators=(",", ":"))
    assert found_by(cut("send"), "TS_RECEIVED", text, TS_SIZE="16") is None


# ---------------------------------------------------------------- the examples


def test_the_examples_are_the_api_s_answers_as_the_blocks_print_them() -> None:
    assert re.findall(r"^ *(\{.*\})$", GUIDE, re.M) == [
        printed("open", answer(ImportOpenedOut, OPENED_EXAMPLE)),
        answer(UploadStateOut, UPLOAD_STATE_EXAMPLE),
        answer(ImportOut, IMPORT_EXAMPLE),
        printed("new-token", answer(ImportTokenOut, TOKEN_EXAMPLE)),
    ]


# ---------------------------------------------------------------- the tables


def test_the_fields_of_the_answer_are_the_api_s() -> None:
    assert table("In the answer") == [
        [f"`{name}`", field.description]
        for name, field in ImportOut.model_fields.items()
        if field.description
    ]


def test_the_states_are_the_api_s() -> None:
    assert [row[0] for row in table("`state`")] == [f"`{state.value}`" for state in ImportState]


def test_the_counts_are_the_api_s() -> None:
    assert table("In `counts`") == [
        [f"`{name}`", field.description] for name, field in ImportCounts.model_fields.items()
    ]
    sample, total = SampleCounts.model_fields, TotalCounts.model_fields
    assert list(sample) == ["inserted", "known"]
    assert list(total) == ["days", "inserted", "updated"]
    assert table("Per kind") == [
        ["`inserted` (sample)", sample["inserted"].description],
        ["`known`", sample["known"].description],
        ["`days`", total["days"].description],
        ["`inserted` (total)", total["inserted"].description],
        ["`updated`", total["updated"].description],
    ]


def test_the_kinds_are_the_seven_the_file_is_read_for() -> None:
    [names] = re.findall(r"The kinds have trainsync's own names: (.*?)\.", WORDS)
    assert re.findall(r"`(\w+)`", names) == [kind.value for kind in EXPORT_TYPES.values()]
    assert len(EXPORT_TYPES) == 7


def _and(words: list[str]) -> str:
    return ", ".join(words[:-1]) + " and " + words[-1] if len(words) > 1 else words[0]


def test_why_records_are_left_out_is_the_reader_s() -> None:
    rows = dict(table("`left_out`"))
    assert list(rows) == [f"`{code.value}`" for code in LeftOutCode]
    units = {kind: list(found) for kind, found in EXPORT_UNITS.items()}
    assert units[MeasurementKind.WEIGHT] == units[MeasurementKind.LEAN_MASS_KG]
    assert rows["`unit`"].endswith(
        f": {_and(units[MeasurementKind.WEIGHT])} for a weight and a lean body mass; "
        f"{_and(units[MeasurementKind.HEIGHT_CM])} for a height; "
        f"{_and(units[MeasurementKind.BODY_FAT_PCT])} for body fat; "
        f"{_and(units[MeasurementKind.RESTING_HR])} for a resting heart rate; "
        f"{_and(units[TotalKind.STEPS])} for steps; "
        f"{_and(units[TotalKind.ACTIVE_KCAL])} for active energy"
    )
    assert f"longer than {VALUE_CHARS} characters" in rows["`value_form`"]
    assert f"before {FIRST_DAY.year}, or after tomorrow" in rows["`date_range`"]
    assert f"more than {MAX_SOURCES:,} sources" in rows["`too_many_sources`"]
    assert f"after the first {MAX_SOURCES:,}" in rows["`too_many_sources`"]
    assert f"after the first {MAX_SAMPLES:,} of a file" in rows["`too_many_samples`"]


def test_why_an_import_failed_is_the_api_s() -> None:
    assert table("`error`") == [
        [f"`{fault.value}`", fault_text(fault, DEFAULTS)] for fault in ImportFault
    ]


def test_the_refusals_are_the_api_s() -> None:
    """Every code a reader of the blocks can meet; `length_required` is not one (above)."""
    assert table("`code`") == [
        ["`too_large`", "`413`", file_too_large(MAX_BYTES)],
        ["`import_open`", "`409`", IMPORT_OPEN],
        ["`too_many_imports`", "`429`", TOO_MANY_IMPORTS],
        ["`no_room`", "`503`", NO_ROOM],
        ["`credential_refused`", "`401`", CREDENTIAL_REFUSED],
        ["`wrong_offset`", "`409`", wrong_offset(UPLOAD_STATE_EXAMPLE["received"])],
        ["`too_large`", "`413`", PIECE_TOO_LARGE],
        ["`not_stored`", "`503`", NOT_STORED],
        ["`import_ended`", "`409`", IMPORT_ENDED],
        ["`not_uploading`", "`409`", NOT_UPLOADING],
    ]
    named = {row[0].strip("`") for row in table("`code`")}
    assert named == set(RefusalCode) - {RefusalCode.LENGTH_REQUIRED}


# ---------------------------------------------------------------- the numbers


@pytest.mark.parametrize(
    "text",
    [
        f"A file of up to {size_text(MAX_BYTES)} ({MAX_BYTES:,} bytes).",
        "at most three started in 24 hours",
        f"an upload that did not end within {UPLOAD_HOURS} hours of its start",
        f"ran out {UPLOAD_HOURS} hours after the open",
        f"the {UPLOAD_HOURS} hours since its open",
        f"the import's counts for {ROW_DAYS} days",
        f"stays for {ROW_DAYS} days after it ended",
        "an open is refused for an hour",
        "and you paste it again an hour later",
        "After five wrong passwords you get this answer for the right one too, for up to 15"
        " minutes.",
    ],
)
def test_the_limits_and_the_times_are_the_code_s(text: str) -> None:
    assert text in WORDS


def test_the_numbers_in_words_are_the_code_s() -> None:
    """The guide says these in words: "three", "an hour", "five", "15 minutes"."""
    assert (OPENS_PER_DAY, MAX_READS, NO_ROOM_RETRY_S) == (3, 3, 3600)
    assert "at most three times" in str(ImportOut.model_fields["attempts"].description)
    assert Settings.model_fields["login_max_failures"].default == 5
    assert Settings.model_fields["login_lockout_minutes"].default == 15
