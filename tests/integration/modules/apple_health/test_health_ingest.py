"""P9.2, ADR 0049: `POST /v1/health/ingest`. What a phone sends is stored once each as its user's;
a line that cannot be used is left out and named; a request that holds nothing usable is refused
in words that say what to change; each answer writes what it says and no more.

Two users who both have a token wherever rows are written, with the same lines. Invented values.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import NOW, Clock
from tests.support.accounts import Account, signed_in
from tests.support.apple_health import SampleRow, TotalRow, new_token, ok, rows_of, send
from trainsync.modules.apple_health.schemas import PROBLEM_TEXTS, ProblemCode

AT = "2026-10-18T07:42:10+03:00"
WEIGHED = datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)
HOME = "Xiaomi Home"
WEIGHT = f"weight | 78,4 | kg | {AT} | {HOME}"
STEPS = "steps | 8214 | count | 2026-10-18 | Saat"
MORNING = [
    WEIGHT,
    f"body fat percentage | 0,221 | % | {AT} | {HOME}",
    f"lean body mass | 61.2 | kg | {AT} | {HOME}",
    f"height | 1.78 | m | {AT}",
    f"resting heart rate | 52 | count/min | {AT} | Saat",
    STEPS,
    "active energy | 1725.222 | kJ | 2026-10-18T00:00:00+03:00",
]
KINDS = ["weight", "body_fat_pct", "lean_mass_kg", "height_cm", "resting_hr"]
NO_SAMPLES = {
    "code": "no_samples",
    "line": None,
    "lines": 0,
    "text": PROBLEM_TEXTS[ProblemCode.NO_SAMPLES],
}


def steps(value: int | str, day: str) -> str:
    return f"steps | {value} | count | {day}"


def weight(value: str, at: datetime) -> str:
    return f"weight | {value} | kg | {at.isoformat()} | {HOME}"


def answer(**counts: object) -> dict[str, Any]:
    """An answer of the `200`, the counts that are not named 0."""
    empty: dict[str, Any] = dict.fromkeys(
        ("inserted", "updated", "duplicate", "ignored", "refused"), 0
    )
    return {**empty, "by_kind": {}, "problems": [], **counts}


# ---------------------------------------------------------------- what is stored


async def test_a_morning_of_every_kind_is_stored_once_as_its_user_s(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
) -> None:
    """The same lines of two users are two sets of rows; sent twice, nothing is stored again."""
    tokens = [await new_token(app, user) for user in (alice, bob)]
    every_kind = dict.fromkeys([*KINDS, "steps", "active_kcal"], 1)
    sent_at = clock.advance(minutes=1)

    assert await ok(await send(app, tokens[0], *MORNING)) == answer(inserted=7, by_kind=every_kind)
    of_bob = await rows_of(sessionmaker, bob)
    assert (of_bob.samples, of_bob.totals) == ([], [])
    assert await ok(await send(app, tokens[1], *MORNING)) == answer(inserted=7, by_kind=every_kind)

    stored = [await rows_of(sessionmaker, user) for user in (alice, bob)]
    for rows in stored:
        assert rows.samples == [
            SampleRow("body_fat_pct", WEIGHED, Decimal("22.10"), "apple_health", HOME),
            SampleRow("height_cm", WEIGHED, Decimal("178.00"), "apple_health", None),
            SampleRow("lean_mass_kg", WEIGHED, Decimal("61.20"), "apple_health", HOME),
            SampleRow("resting_hr", WEIGHED, Decimal("52.00"), "apple_health", "Saat"),
            SampleRow("weight", WEIGHED, Decimal("78.40"), "apple_health", HOME),
        ]
        assert rows.totals == [
            TotalRow("active_kcal", date(2026, 10, 18), Decimal("412.34"), "apple_health"),
            TotalRow("steps", date(2026, 10, 18), Decimal("8214.00"), "apple_health"),
        ]
        assert rows.token is not None
        assert rows.token[2:] == (sent_at, sent_at)

    for authorization in tokens:
        again = await ok(await send(app, authorization, *reversed(MORNING)))
        assert again == answer(duplicate=7, by_kind=every_kind)
    assert [await rows_of(sessionmaker, user) for user in (alice, bob)] == stored


async def test_a_window_of_three_days_that_moves_by_one(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
) -> None:
    """Today's total has grown since, and the oldest day comes cut in half."""
    hers, his = await new_token(app, alice), await new_token(app, bob)
    days = [WEIGHED + timedelta(days=n) for n in range(-2, 2)]
    weights = [weight(f"78.{n}", day) for n, day in enumerate(days)]
    await ok(await send(app, his, steps(5000, "2026-10-17")))
    first = [steps(9100, "2026-10-16"), steps(9800, "2026-10-17"), steps(1200, "2026-10-18")]
    assert await ok(await send(app, hers, *weights[:3], *first)) == answer(
        inserted=6, by_kind={"weight": 3, "steps": 3}
    )

    clock.advance(days=1)
    second = [steps(4300, "2026-10-17"), steps(7600, "2026-10-18"), steps(300, "2026-10-19")]
    assert await ok(await send(app, hers, *weights[1:], *second)) == answer(
        inserted=2, updated=1, duplicate=3, by_kind={"weight": 3, "steps": 3}
    )

    rows = await rows_of(sessionmaker, alice)
    assert [(s.measured_at, s.value) for s in rows.samples] == [
        (day, Decimal(f"78.{n}")) for n, day in enumerate(days)
    ]
    assert [(t.day.day, t.value) for t in rows.totals] == [
        (16, 9100),
        (17, 9800),
        (18, 7600),
        (19, 300),
    ]
    of_bob = await rows_of(sessionmaker, bob)
    assert [(t.day.day, t.value) for t in of_bob.totals] == [(17, 5000)]


async def test_a_body_fat_in_both_scales_is_one_sample(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """A share and a percentage of one weighing, as two phones would write it."""
    authorization = await new_token(app, alice)
    both = [f"body fat percentage | {value} | % | {AT} | {HOME}" for value in ("22.1", "0.221")]
    assert await ok(await send(app, authorization, *both)) == answer(
        inserted=1, duplicate=1, by_kind={"body_fat_pct": 2}
    )
    assert [s.value for s in (await rows_of(sessionmaker, alice)).samples] == [Decimal("22.10")]


async def test_the_day_of_a_total_is_the_phone_s_in_every_account_s_zone(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    """Midnight of the 18th in Istanbul is the 17th in UTC and in Los Angeles, where Bob's account
    is; noon of the 16th in UTC is the 16th in all of them."""
    lines = [steps(8214, "2026-10-18T00:00:00+03:00"), steps(6100, "2026-10-16T12:00:00Z")]
    for user in (alice, bob):
        await ok(await send(app, await new_token(app, user), *lines))
        assert [(t.day, t.value) for t in (await rows_of(sessionmaker, user)).totals] == [
            (date(2026, 10, 16), 6100),
            (date(2026, 10, 18), 8214),
        ]


async def test_a_list_of_texts_and_another_field_beside_it(app: FastAPI, alice: Account) -> None:
    """Each text holds any number of lines; blank ones count nowhere."""
    body = {"samples": [f"\n{MORNING[0]}\r\n\n{MORNING[1]}", "", MORNING[5]], "device": {"os": 26}}
    sent = await send(app, await new_token(app, alice), content=json.dumps(body).encode())
    assert await ok(sent) == answer(
        inserted=3, by_kind={"weight": 1, "body_fat_pct": 1, "steps": 1}
    )


async def test_a_name_that_cannot_be_stored_whole_stops_no_line(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """Half of an emoji and a NUL, as JSON writes them: PostgreSQL takes neither."""
    line = WEIGHT.replace(HOME, r"a\ud83d b\u0000")
    content = f'{{"samples": "{line}\\n{STEPS}"}}'.encode()
    told = await ok(await send(app, await new_token(app, alice), content=content))
    assert (told["inserted"], told["refused"]) == (2, 0)
    [sample] = (await rows_of(sessionmaker, alice)).samples
    assert sample.source_name == "a b"


async def test_a_sample_deleted_in_trainsync_is_stored_again_while_the_phone_sends_it(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """As `DELETE /v1/body/measurements/{id}` says."""
    authorization = await new_token(app, alice)
    await ok(await send(app, authorization, WEIGHT))
    async with signed_in(app, alice) as api:
        [row] = (await ok(await api.get("/v1/body/measurements")))["items"]
        assert (await api.delete(f"/v1/body/measurements/{row['id']}")).status_code == 204
    assert (await rows_of(sessionmaker, alice)).samples == []
    assert (await ok(await send(app, authorization, WEIGHT)))["inserted"] == 1


# ---------------------------------------------------------------- what is left out


async def test_the_answer_counts_every_line_and_names_each_problem_once(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """Eleven lines that are not blank, in every count; and the line the log has for them."""
    authorization = await new_token(app, alice)
    await ok(await send(app, authorization, WEIGHT, steps(1200, "2026-10-18")))
    with structlog.testing.capture_logs() as entries:
        sent = await send(
            app,
            authorization,
            WEIGHT,  # 1: duplicate
            "",
            steps(8214, "2026-10-18"),  # 2: updated
            f"Kilo | 78,4 | kg | {AT}",  # 3: ignored
            "weight | 78.1 | kg | 17.10.2026",  # 4: refused
            steps(0, "2026-10-15"),  # 5: ignored, without a problem
            steps(4100, "2026-10-14"),  # 6 and 9: refused, two values of a day
            weight("78.2", WEIGHED - timedelta(days=1)),  # 7: inserted
            "weight | 78.3 | kg | Oct 16",  # 8: refused
            steps(9100, "2026-10-14"),
            steps(7700, "2026-10-13"),  # 10 and 11: inserted once, and a duplicate
            steps(7700, "2026-10-13"),
        )
    assert await ok(sent) == answer(
        inserted=2,
        updated=1,
        duplicate=2,
        ignored=2,
        refused=4,
        by_kind={"weight": 2, "steps": 3},
        problems=[
            {"code": code, "line": line, "lines": count, "text": PROBLEM_TEXTS[ProblemCode(code)]}
            for code, line, count in (
                ("unknown_kind", 3, 1),
                ("start_date", 4, 2),
                ("several_totals", 6, 2),
            )
        ],
    )
    assert entries == [
        {
            "event": "health_ingest",
            "log_level": "info",
            "user_id": alice.id,
            "status": 200,
            "lines": 11,
            "inserted": 2,
            "updated": 1,
            "duplicate": 2,
            "ignored": 2,
            "refused": 4,
            "problems": ["unknown_kind", "start_date", "several_totals"],
        }
    ]
    rows = await rows_of(sessionmaker, alice)
    assert (len(rows.samples), [t.value for t in rows.totals]) == (2, [7700, 8214])


async def test_one_line_without_a_unit_among_200_leaves_the_other_199(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    lines = [weight(f"78.{n % 100:02d}", WEIGHED - timedelta(hours=n)) for n in range(200)]
    lines[41] = lines[41].replace("| kg |", "| |")
    told = await ok(await send(app, await new_token(app, alice), *lines))
    assert (told["inserted"], told["refused"]) == (199, 1)
    assert [(p["code"], p["line"]) for p in told["problems"]] == [("unit_missing", 42)]
    assert len((await rows_of(sessionmaker, alice)).samples) == 199


NOTHING_USABLE = {
    "every line refused": (
        ["weight | 78.4 | | 2026-10-18", WEIGHT.replace("kg", "g")],
        "No line could be used (2 sent). Line 1: " + PROBLEM_TEXTS[ProblemCode.UNIT_MISSING],
    ),
    "a phone in Turkish": (
        [f"Kilo | 78,4 | kg | {AT}", f"Boy | 1,78 | m | {AT}"],
        "No line could be used (2 sent). Line 1: " + PROBLEM_TEXTS[ProblemCode.UNKNOWN_KIND],
    ),
    "a total of 0 before an unknown kind": (
        [steps(0, "2026-10-18"), f"Kilo | 78,4 | kg | {AT}"],
        "No line could be used (2 sent). Line 2: " + PROBLEM_TEXTS[ProblemCode.UNKNOWN_KIND],
    ),
    "two values of one day": (
        [steps(1200, "2026-10-18"), steps(8214, "2026-10-18")],
        "No line could be used (2 sent). Line 1: " + PROBLEM_TEXTS[ProblemCode.SEVERAL_TOTALS],
    ),
}


@pytest.mark.parametrize(("lines", "text"), NOTHING_USABLE.values(), ids=NOTHING_USABLE)
async def test_lines_of_which_none_could_be_used_are_422_with_the_first_problem(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    lines: list[str],
    text: str,
) -> None:
    response = await send(app, await new_token(app, alice), *lines)
    assert (response.status_code, response.json()) == (422, {"detail": text})
    rows = await rows_of(sessionmaker, alice)
    assert (rows.samples, rows.totals) == ([], [])


NOTHING_TO_USE: dict[str, tuple[bytes, int, list[dict[str, object]]]] = {
    "an empty text": (b'{"samples": ""}', 0, [NO_SAMPLES]),
    "blank lines": (b'{"samples": " \\n\\n"}', 0, [NO_SAMPLES]),
    "an empty list": (b'{"samples": []}', 0, [NO_SAMPLES]),
    "totals of 0 alone": (
        json.dumps({"samples": [steps(0, "2026-10-17"), steps(0, "2026-10-18")]}).encode(),
        2,
        [],
    ),
}


@pytest.mark.parametrize(
    ("content", "ignored", "problems"), NOTHING_TO_USE.values(), ids=NOTHING_TO_USE
)
async def test_a_request_without_samples_is_200_and_brings_no_data(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    content: bytes,
    ignored: int,
    problems: list[dict[str, object]],
) -> None:
    """A locked phone, or a day without steps: no fault of the Shortcut's."""
    authorization = await new_token(app, alice)
    sent_at = clock.advance(minutes=1)
    told = await ok(await send(app, authorization, content=content))
    assert told == answer(ignored=ignored, problems=problems)
    token = (await rows_of(sessionmaker, alice)).token
    assert token is not None
    assert token[1:] == (NOW, sent_at, None)
