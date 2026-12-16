"""P9.7, ADR 0047: `POST /v1/proposals/draft` with a scripted model. What stands becomes a pending
proposal with the source `llm`, what does not is named with its code, and nothing is written, or
sent, where something is in the way.

Two users throughout (ADR 0035): Alice lives in Los Angeles, where it is still Wednesday 16
December; Bob in Tokyo, where it is Thursday. Whatever Alice asks for leaves his rows as they were.
"""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import delete, select
from structlog.testing import capture_logs

from tests.support.accounts import API_KEY, OWNER_ID, Account, client, signed_in
from tests.support.lifters import (
    BENCH,
    SQUAT,
    WRITTEN,
    Lifter,
    Sessions,
    add_lifter,
    add_program,
    add_rows,
    content_of,
    date_versions,
    train,
)
from tests.support.llm import MODEL, FakeAnthropic, Slow, Turn, drafts, fails, says
from tests.support.proposals import add_proposal, draft_reason, sets_change, volume_reason
from tests.support.reviews import ID, ex, program
from trainsync.core.logging import redact_secrets
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.anthropic.draft_schema import DRAFT_SCHEMA
from trainsync.modules.auth.models import User
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.body.keys import day_entry_values
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.llm.prompt import DRAFT_PROMPT
from trainsync.modules.proposals.models import Proposal, ProposalSource
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.training.models import (
    ChangeSource,
    Equipment,
    Exercise,
    MovementPattern,
    Muscle,
    Program,
    ProgramVersion,
    Workout,
)
from trainsync.modules.training.progression import Rules
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.training.workout_detail import planned_exercises

NOW = datetime(2026, 12, 17, 4, 20, tzinfo=UTC)
LOS_ANGELES, TOKYO = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Tokyo")
WEDNESDAY, THURSDAY = date(2026, 12, 16), date(2026, 12, 17)
DRAFT = "/v1/proposals/draft"
WISH = "More for my back, please, and shorter on Monday."
ROW, CURL, HAMMER = ID["barbell-row"], ID["dumbbell-curl"], ID["hammer-curl"]
PLAN = program(
    [ex(SQUAT, 3, 5, 8, 60), ex(ROW, 4, 8, 12, 50)],
    [ex(BENCH, 4, 6, 10, 60), ex(CURL, 3, 10, 15, 12)],
)
BOBS = program([ex(SQUAT, 5, 5, 8, 70)], [ex(BENCH, 5, 5, 8, 70)])
A_SET_MORE = {"type": "sets", "day": 0, "place": 1, "sets": 5}  # of rows, on Monday


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    """The feature is on, with room for three calls a day."""
    settings = integration_settings.model_copy(
        update={
            "anthropic_api_key": SecretStr("sk-test"),
            "proposals_llm_enabled": True,
            "proposals_llm_daily_limit": 3,
        }
    )
    app = create_app(settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: Sessions) -> Lifter:
    return await add_lifter(sessionmaker, "alice@example.com", LOS_ANGELES, content=PLAN)


@pytest.fixture
async def bob(sessionmaker: Sessions) -> Lifter:
    return await add_lifter(sessionmaker, "bob@example.com", TOKYO, content=BOBS)


def plays(
    app: FastAPI, *turns: Turn, meanwhile: Callable[[], Awaitable[None]] | None = None
) -> FakeAnthropic:
    """The app's model answers with these turns from here on."""
    fake = FakeAnthropic(*turns, meanwhile=meanwhile)
    app.state.llm = fake.model(app.state.settings)
    return fake


def account(who: Lifter, name: str) -> Account:
    return Account(who.id, f"{name}@example.com")


async def ask(app: FastAPI, who: Lifter, name: str = "alice", wish: str = WISH) -> httpx.Response:
    async with signed_in(app, account(who, name)) as api:
        return await api.post(DRAFT, json={"request": wish})


def drafted(response: httpx.Response) -> dict[str, Any]:
    """The answer to a wish that was not refused."""
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def stored(sessionmaker: Sessions, who: Lifter) -> list[Proposal]:
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(Proposal).where(Proposal.user_id == who.id).order_by(Proposal.id)
        )
        return list(rows)


async def versions(sessionmaker: Sessions, who: Lifter) -> list[tuple[int, str, str | None]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(ProgramVersion.version, ProgramVersion.change_source, ProgramVersion.reason)
            .where(ProgramVersion.program_id == who.program)
            .order_by(ProgramVersion.version)
        )
        return [(number, source, reason) for number, source, reason in rows]


async def counted(app: FastAPI) -> dict[str, int]:
    """Every daily count there is, by its key."""
    redis = app.state.redis
    keys = [key async for key in redis.scan_iter("*daily*")]
    return {key.decode(): int(await redis.get(key)) for key in keys}


def line_of(logs: list[Any]) -> dict[str, Any]:
    [line] = [dict(entry) for entry in logs if entry["event"] == "proposal_draft"]
    return line


# ---------------------------------------------------------------- from a wish to a version


async def test_what_stands_is_a_pending_proposal_and_its_approval_a_version(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """80 kg x 10 is an e1RM of 106.67: 76.19 for 12 reps, of which plates make 75. The squat may
    not lose a set (3 a week, under 6), a rest of 45 s is none, and there is no third day."""
    trained = datetime(2026, 12, 14, 19, tzinfo=LOS_ANGELES)
    await train(sessionmaker, alice, trained, BENCH, 80, 10, 9, 8, 8, day_id=alice.days[1])
    fake = plays(
        app,
        drafts(
            A_SET_MORE,
            {"type": "reps", "day": 1, "place": 0, "rep_min": 8, "rep_max": 12},
            {"type": "sets", "day": 0, "place": 0, "sets": 2},
            {"type": "rest", "day": 0, "place": 0, "rest_seconds": 45},
            {"type": "swap", "day": 1, "place": 1, "exercise_id": HAMMER},
            {"type": "sets", "day": 2, "place": 0, "sets": 2},
            {"type": "weight", "day": 1, "place": 0, "start_weight_kg": 200},
            tokens=(2900, 210),
        ),
    )
    with capture_logs() as logs:
        response = await ask(app, alice)
    answer = drafted(response)
    assert len(fake.requests) == 1

    made = answer["proposal"]
    assert [
        (c["change"]["type"], c["change"]["day_index"], c["reason"]) for c in made["changes"]
    ] == [
        ("sets_changed", 0, 0),
        ("exercise_swapped", 1, 2),
        ("reps_changed", 1, 1),
        ("weight_changed", 1, 1),
    ]
    assert made["changes"][3]["change"]["after"] == 75
    assert [(r["rule"], r["exercise_id"], r.get("from_kg")) for r in made["reasons"]] == [
        ("llm_draft", ROW, None),
        ("llm_draft", BENCH, 80),
        ("llm_draft", CURL, None),
    ]
    assert (made["source"], made["status"], made["stale"]) == ("llm", "pending", False)
    assert (made["program_id"], made["base_version"]) == (alice.program, 1)
    assert made["review_date"] == "2026-12-16"  # Alice's day; in UTC it is Thursday
    assert {e["id"] for e in made["exercises"]} == {ROW, BENCH, CURL, HAMMER}
    assert answer["left_out"] == [
        {
            "type": "sets",
            "day_index": 0,
            "position": 0,
            "exercise_name": "Back Squat",
            "code": "weekly_sets_below",
        },
        {
            "type": "rest",
            "day_index": 0,
            "position": 0,
            "exercise_name": "Back Squat",
            "code": "rest_out_of_range",
        },
        {
            "type": "sets",
            "day_index": None,
            "position": None,
            "exercise_name": None,
            "code": "unknown_place",
        },
        {
            "type": None,
            "day_index": None,
            "position": None,
            "exercise_name": None,
            "code": "unreadable",
        },
    ]
    line = line_of(logs)
    assert isinstance(line.pop("duration_ms"), float)
    assert line == {
        "event": "proposal_draft",
        "log_level": "info",
        "user_id": alice.id,
        "program_id": alice.program,
        "proposal_id": made["id"],
        "outcome": "proposed",
        "changes": 4,
        "left_out_codes": {
            "weekly_sets_below": 1,
            "rest_out_of_range": 1,
            "unknown_place": 1,
            "unreadable": 1,
        },
        "model": MODEL,
        "llm_in": 2900,
        "llm_out": 210,
    }
    # As production writes it: no name here is one the redaction hides.
    assert redact_secrets(None, "info", dict(line)) == line
    assert not any(WISH in str(entry) for entry in logs)

    # Nothing is changed yet, and nothing of Bob's ever is.
    assert await content_of(sessionmaker, alice) == (1, PLAN)
    [row] = await stored(sessionmaker, alice)
    assert (row.id, row.source, row.status, row.review_date) == (
        made["id"],
        "llm",
        "pending",
        WEDNESDAY,
    )
    assert [c["minor"] for c in row.payload] == [False] * 4
    async with signed_in(app, account(alice, "alice")) as api:
        assert (await api.get(f"/v1/proposals/{row.id}")).json() == made
        approved = await api.post(f"/v1/proposals/{row.id}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert await versions(sessionmaker, alice) == [(1, "user", None), (2, "llm", "llm_draft")]
    _, content = await content_of(sessionmaker, alice)
    assert content == program(
        [ex(SQUAT, 3, 5, 8, 60), ex(ROW, 5, 8, 12, 50)],
        [ex(BENCH, 4, 8, 12, 75), ex(HAMMER, 3, 10, 15)],
    )
    assert await stored(sessionmaker, bob) == []
    assert await content_of(sessionmaker, bob) == (1, BOBS)

    # The weight of a draft is the next session's, as an engine's is (ADR 0045).
    await date_versions(sessionmaker, alice.program, WRITTEN, NOW)
    async with sessionmaker() as session:
        planned = await planned_exercises(
            session, alice.id, Workout(program_day_id=alice.days[1]), Rules()
        )
    suggestion = planned[0].suggestion
    assert (suggestion.weight_kg, suggestion.from_proposal) == (Decimal(75), True)


async def test_a_part_of_a_draft_can_be_approved_but_not_a_range_without_its_weight(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    trained = datetime(2026, 12, 14, 19, tzinfo=LOS_ANGELES)
    await train(sessionmaker, alice, trained, BENCH, 80, 10, 9, 8, 8, day_id=alice.days[1])
    higher = {"type": "reps", "day": 1, "place": 0, "rep_min": 8, "rep_max": 12}
    plays(app, drafts(A_SET_MORE, higher))
    made = drafted(await ask(app, alice))["proposal"]
    async with signed_in(app, account(alice, "alice")) as api:
        approve = f"/v1/proposals/{made['id']}/approve"
        refused = await api.post(approve, json={"changes": [0, 1]})
        assert (refused.status_code, refused.json()["detail"]) == (422, "incomplete_group")
        taken = await api.post(approve, json={"changes": [1, 2]})
        assert taken.status_code == 200, taken.text
    _, content = await content_of(sessionmaker, alice)
    assert content.days[0] == PLAN.days[0]
    assert content.days[1].exercises[0] == ex(BENCH, 4, 8, 12, 75)


@pytest.mark.parametrize(
    ("changes", "left_out"),
    [
        ([], []),
        ([{"type": "sets", "day": 0, "place": 1, "sets": 9}], ["sets_out_of_range"]),
        ([{**A_SET_MORE, "sets": 4}, "a set more"], ["no_change", "unreadable"]),
    ],
    ids=["no change asked", "one that does not stand", "two"],
)
async def test_where_nothing_stands_nothing_is_stored(
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Lifter,
    changes: list[object],
    left_out: list[str],
) -> None:
    plays(app, drafts(*changes))
    with capture_logs() as logs:
        response = await ask(app, alice)
    answer = drafted(response)
    assert answer["proposal"] is None
    assert [change["code"] for change in answer["left_out"]] == left_out
    assert await stored(sessionmaker, alice) == []
    line = line_of(logs)
    assert (line["outcome"], line["proposal_id"], line["changes"]) == ("nothing", None, 0)
    assert line["left_out_codes"] == dict.fromkeys(left_out, 1)


# ---------------------------------------------------------------- what leaves


async def test_what_leaves_is_the_caller_s_program_and_wish(
    app: FastAPI, sessionmaker: Sessions, bob: Lifter
) -> None:
    """Every byte of the request and its headers, for a user with a name in everything and a row in
    every table that says something about their body. `test_llm_facts.py` has the message field by
    field; this is the whole request as it would leave the process."""
    own = Exercise(
        slug="deniz-press",
        name="Deniz press",
        primary_muscle=Muscle.CHEST.value,
        equipment=Equipment.BARBELL.value,
        movement_pattern=MovementPattern.HORIZONTAL_PUSH,
        is_custom=True,
    )
    alice = await add_lifter(sessionmaker, "alice@example.com", LOS_ANGELES)
    own.user_id = alice.id
    await add_rows(sessionmaker, own)
    plan = program([ex(own.id, 4, 5, 8, 61.75), ex(BENCH, 3, 5, 8, 62.25)])
    plan = plan.model_copy(
        update={
            "name": "Back after Deniz",
            "days": (plan.days[0].model_copy(update={"name": "Moda evening", "weekday": 3}),),
        }
    )
    async with sessionmaker.begin() as session:
        await ProgramRepository(session, alice.id).change(
            alice.program, plan, source=ChangeSource.USER
        )
    await train(sessionmaker, alice, datetime(2026, 12, 14, 19, tzinfo=UTC), BENCH, 93.25, 8, 8)
    await add_rows(
        sessionmaker,
        BodyMeasurement(
            **day_entry_values(
                alice.id,
                MeasurementKind.WEIGHT,
                date(2026, 12, 15),
                Decimal("78.4"),
                MeasurementSource.MANUAL,
                LOS_ANGELES,
            )
        ),
        Goal(user_id=alice.id, kind=GoalKind.WEIGHT.value, target=Decimal("71.6"), active=True),
        NutritionProfile(
            user_id=alice.id,
            sex="female",
            birth_year=1987,
            height_cm=Decimal("168.5"),
            activity_baseline="light",
            kcal_target=2345,
        ),
    )
    fake = plays(app, drafts())
    assert (await ask(app, alice)).status_code == 200

    [request] = fake.requests
    [body] = fake.bodies
    assert body == {
        "model": MODEL,
        "max_tokens": 4096,
        "system": DRAFT_PROMPT,
        "messages": [{"role": "user", "content": body["messages"][0]["content"]}],
        "output_config": {
            "effort": "low",
            "format": {"type": "json_schema", "schema": DRAFT_SCHEMA},
        },
        "fallbacks": "default",
    }
    message = json.loads(body["messages"][0]["content"])
    assert set(message) == {"goal", "weekly_sets", "days", "swaps", "wish"}
    assert message["wish"] == WISH
    assert message["weekly_sets"] == {"chest": 7}
    [day] = message["days"]
    assert set(day) == {"day", "weekday", "exercises"}
    assert [(e["exercise"], e["sets"]) for e in day["exercises"]] == [
        ("custom exercise", 4),
        ("Bench Press", 3),
    ]
    sent = (request.content + repr(request.headers).encode()).decode()
    for private in (
        "Deniz",
        "deniz",
        "Moda",
        "Back after",
        "alice",
        "example.com",
        "61.75",
        "62.25",
        "93.25",
        "78.4",
        "71.6",
        "168.5",
        "1987",
        "2345",
        "2026-12",
        "Los_Angeles",
    ):
        assert private not in sent, private


async def test_no_connection_is_out_while_the_model_answers(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    out: list[int] = []

    async def look() -> None:
        out.append(app.state.engine.pool.checkedout())

    plays(app, drafts(A_SET_MORE), meanwhile=look)
    assert (await ask(app, alice)).status_code == 200
    assert out == [0]


# ---------------------------------------------------------------- refused before the call


async def _without_a_program(sessionmaker: Sessions, who: Lifter) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(delete(Program).where(Program.id == who.program))


async def _a_rule_proposal_waits(sessionmaker: Sessions, who: Lifter) -> None:
    await add_proposal(
        sessionmaker, who.id, who.program, [sets_change(SQUAT, 3, 4)], [volume_reason()]
    )


async def _a_draft_waits(sessionmaker: Sessions, who: Lifter) -> None:
    await add_proposal(
        sessionmaker,
        who.id,
        who.program,
        [sets_change(SQUAT, 3, 4)],
        [draft_reason(SQUAT)],
        source=ProposalSource.LLM,
    )


@pytest.mark.parametrize(
    ("before", "wish", "status", "detail"),
    [
        pytest.param(_without_a_program, WISH, 404, "no active program", id="no active program"),
        pytest.param(_a_rule_proposal_waits, WISH, 409, "proposal_pending", id="a rule's waits"),
        pytest.param(_a_draft_waits, WISH, 409, "proposal_pending", id="a draft waits"),
        pytest.param(None, "Swap the bench, it hurts.", 422, "mentions_pain", id="pain"),
        pytest.param(None, "Less, I feel so guilty.", 422, "mentions_distress", id="distress"),
        # Both at once: the calmer answer.
        pytest.param(None, "It hurts and I hate myself", 422, "mentions_distress", id="both"),
    ],
)
async def test_a_refusal_before_the_call_sends_and_counts_nothing(
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Lifter,
    bob: Lifter,
    before: Callable[[Sessions, Lifter], Awaitable[None]] | None,
    wish: str,
    status: int,
    detail: str,
) -> None:
    if before is not None:
        await before(sessionmaker, alice)
    rows = len(await stored(sessionmaker, alice))
    fake = plays(app, drafts(A_SET_MORE))
    with capture_logs() as logs:
        response = await ask(app, alice, wish=wish)
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert fake.requests == []
    assert await counted(app) == {}
    assert len(await stored(sessionmaker, alice)) == rows
    # No line says that a wish spoke of pain or of distress: that is about the person.
    assert [entry for entry in logs if entry["event"].startswith(("proposal", "llm"))] == []
    # Bob, who has a program and nothing that waits, gets his draft.
    plays(app, drafts({"type": "rest", "day": 0, "place": 0, "rest_seconds": 120}))
    assert drafted(await ask(app, bob, "bob"))["proposal"] is not None


async def test_what_waits_for_another_program_is_in_nobody_s_way(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    async with sessionmaker() as session:
        older = await session.scalar(
            select(Program.id).where(Program.user_id == alice.id, ~Program.active)
        )
    assert older is not None
    other = [sets_change(SQUAT, 1, 2)], [volume_reason()]
    await add_proposal(sessionmaker, alice.id, older, *other)
    await _a_rule_proposal_waits(sessionmaker, bob)
    plays(app, drafts(A_SET_MORE))
    assert drafted(await ask(app, alice))["proposal"]["program_id"] == alice.program
    assert [(p.program_id, p.status) for p in await stored(sessionmaker, alice)] == [
        (older, "pending"),
        (alice.program, "pending"),
    ]


# ---------------------------------------------------------------- the model gives nothing


@pytest.mark.parametrize(
    ("turn", "detail", "outcome"),
    [
        (Slow(drafts(A_SET_MORE)), "llm_timeout", "timeout"),
        (fails(500, "api_error"), "llm_unavailable", "unavailable"),
        (says("", stop_reason="refusal"), "llm_no_answer", "refused"),
        (drafts(A_SET_MORE, stop_reason="max_tokens"), "llm_no_answer", "cut_off"),
        (says(""), "llm_no_answer", "empty"),
        (says("Here is a set more."), "llm_no_answer", "no_json"),
        (says('{"edits": []}'), "llm_no_answer", "other_form"),
    ],
    ids=["slow", "an error", "refused", "cut off", "empty", "no JSON", "another form"],
)
async def test_a_model_that_gives_nothing_to_use_is_a_503_and_writes_nothing(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, turn: Turn, detail: str, outcome: str
) -> None:
    """The call counts all the same: it may have cost something. A limit of 0 seconds stands for
    the 25, so that nothing waits."""
    fake = FakeAnthropic(turn)
    limit = {"timeout_s": 0.0} if isinstance(turn, Slow) else {}
    app.state.llm = fake.model(app.state.settings, **limit)
    with capture_logs() as logs:
        response = await ask(app, alice)
    assert (response.status_code, response.json()) == (503, {"detail": detail})
    assert await stored(sessionmaker, alice) == []
    assert await counted(app) == {f"proposals_llm:daily:{alice.id}:20261216": 1}
    line = line_of(logs)
    assert (line["log_level"], line["outcome"], line["proposal_id"]) == ("info", outcome, None)
    assert (line["changes"], line["left_out_codes"]) == (0, {})


# ---------------------------------------------------------------- the limit of the day


async def test_the_daily_limit_is_each_user_s_and_the_call_s(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Three here. Bob has his own, on his own day, and the bot's questions have theirs."""
    await app.state.redis.set(f"assistant:daily:{alice.id}:20261216", 50)
    fake = plays(app, drafts())
    assert [(await ask(app, alice)).status_code for _ in range(3)] == [200] * 3
    over = await ask(app, alice)
    assert (over.status_code, over.json()) == (429, {"detail": "llm_daily_limit"})
    assert len(fake.requests) == 3
    assert (await ask(app, bob, "bob")).status_code == 200
    assert await counted(app) == {
        f"assistant:daily:{alice.id}:20261216": 50,
        f"proposals_llm:daily:{alice.id}:20261216": 4,
        f"proposals_llm:daily:{bob.id}:20261217": 1,
    }


async def test_the_owner_has_no_daily_limit_and_every_other_bound(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    async with sessionmaker.begin() as session:
        mine, _ = await add_program(session, OWNER_ID, PLAN)
    app.state.settings = app.state.settings.model_copy(update={"proposals_llm_daily_limit": 0})
    fake = plays(app, drafts({**A_SET_MORE, "sets": 6}), drafts(A_SET_MORE))
    assert (await ask(app, alice)).status_code == 429
    assert fake.requests == []
    async with client(app, **{"X-API-Key": API_KEY}) as api:
        first = drafted(await api.post(DRAFT, json={"request": WISH}))
        assert [c["code"] for c in first["left_out"]] == ["sets_out_of_range"]
        second = drafted(await api.post(DRAFT, json={"request": WISH}))
        assert second["proposal"]["program_id"] == mine
        assert (await api.post(DRAFT, json={"request": WISH})).status_code == 409
    assert len(fake.requests) == 2


# ---------------------------------------------------------------- what happens during the call


async def _edited(sessionmaker: Sessions, who: Lifter) -> None:
    content = program([ex(SQUAT, 4, 5, 8, 60)], [ex(BENCH, 4, 6, 10, 60)])
    async with sessionmaker.begin() as session:
        await ProgramRepository(session, who.id).change(
            who.program, content, source=ChangeSource.USER
        )


async def _switched(sessionmaker: Sessions, who: Lifter) -> None:
    async with sessionmaker.begin() as session:
        older = await session.scalar(
            select(Program.id).where(Program.user_id == who.id, ~Program.active)
        )
        assert older is not None
        await ProgramRepository(session, who.id).activate(older)


async def _account_deleted(sessionmaker: Sessions, who: Lifter) -> None:
    async with sessionmaker.begin() as session:
        await UserRepository(session).mark_deleted(who.id, NOW)


async def _account_purged(sessionmaker: Sessions, who: Lifter) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(delete(User).where(User.id == who.id))


@pytest.mark.parametrize(
    ("move", "detail", "rows"),
    [
        pytest.param(_edited, "program_changed", 0, id="edited"),
        pytest.param(_without_a_program, "program_changed", 0, id="deleted"),
        pytest.param(_switched, "program_changed", 0, id="another one activated"),
        pytest.param(_account_deleted, "program_changed", 0, id="the account deleted"),
        pytest.param(_account_purged, "program_changed", 0, id="the account purged"),
        pytest.param(_a_rule_proposal_waits, "proposal_pending", 1, id="a review proposed"),
        pytest.param(_a_draft_waits, "proposal_pending", 1, id="a second draft"),
    ],
)
async def test_what_moves_during_the_call_is_never_written_over(
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Lifter,
    bob: Lifter,
    move: Callable[[Sessions, Lifter], Awaitable[None]],
    detail: str,
    rows: int,
) -> None:
    async def meanwhile() -> None:
        await move(sessionmaker, alice)

    plays(app, drafts(A_SET_MORE, "nonsense"), meanwhile=meanwhile)
    with capture_logs() as logs:
        response = await ask(app, alice)
    assert (response.status_code, response.json()) == (409, {"detail": detail})
    assert len(await stored(sessionmaker, alice)) == rows
    line = line_of(logs)
    assert (line["outcome"], line["proposal_id"], line["changes"]) == (detail, None, 0)
    assert line["left_out_codes"] == {"unreadable": 1}
    assert await content_of(sessionmaker, bob) == (1, BOBS)


async def test_what_happens_to_bob_during_the_call_is_not_alice_s(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    async def meanwhile() -> None:
        await _edited(sessionmaker, bob)
        await _a_rule_proposal_waits(sessionmaker, bob)

    plays(app, drafts(A_SET_MORE), meanwhile=meanwhile)
    assert drafted(await ask(app, alice))["proposal"]["status"] == "pending"


# ---------------------------------------------------------------- what a draft is judged against


async def test_a_draft_on_monday_sees_what_sunday_took(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Sunday's deload took a set of rows. Bob had no such Sunday: he gets the set he asks for."""
    taken = {**sets_change(ROW, 4, 3), "reason": 0}
    taken["change"]["position"] = 1
    deload = {
        "rule": "deload",
        "atomic": False,
        "exercise_id": ROW,
        "trigger": "missed_rep_min",
        "rep_min": 8,
        "reps": [[7, 7, 6], [7, 6, 6]],
        "from_kg": 60,
        "to_kg": 53.75,
    }
    proposal = await add_proposal(sessionmaker, alice.id, alice.program, [taken], [deload])
    async with signed_in(app, account(alice, "alice")) as api:
        approved = await api.post(f"/v1/proposals/{proposal}/approve", json={})
        assert approved.status_code == 200, approved.text
    await date_versions(sessionmaker, alice.program, WRITTEN, NOW - timedelta(days=3))
    plays(app, drafts({**A_SET_MORE, "sets": 4}))
    answer = drafted(await ask(app, alice))
    assert answer["proposal"] is None
    assert [change["code"] for change in answer["left_out"]] == ["held_back"]


# ---------------------------------------------------------------- below the route


async def test_every_statement_for_a_draft_is_the_user_s_own(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """The route never asks for another user's program; the repository would not answer if it did. A
    draft of another program of the same user stays where it is, too."""
    await _a_draft_waits(sessionmaker, alice)
    await _a_draft_waits(sessionmaker, bob)
    async with sessionmaker.begin() as session:
        his = ProposalRepository(session, bob.id)
        assert (await his.waits(alice.program), await his.waits(bob.program)) == (False, True)
        assert await his.expire_draft(alice.program, NOW) == 0
        hers = ProposalRepository(session, alice.id)
        assert await hers.expire_draft(alice.program + 999, NOW) == 0
    assert [p.status for p in await stored(sessionmaker, alice)] == ["pending"]
    async with sessionmaker.begin() as session:
        assert await ProposalRepository(session, alice.id).expire_draft(alice.program, NOW) == 1
        assert await ProposalRepository(session, alice.id).expire_draft(alice.program, NOW) == 0
    assert [(p.status, p.decided_at) for p in await stored(sessionmaker, alice)] == [
        ("expired", NOW)
    ]
    assert [p.status for p in await stored(sessionmaker, bob)] == ["pending"]


async def test_a_rule_s_proposal_is_no_draft_to_expire(
    sessionmaker: Sessions, alice: Lifter
) -> None:
    await _a_rule_proposal_waits(sessionmaker, alice)
    async with sessionmaker.begin() as session:
        assert await ProposalRepository(session, alice.id).expire_draft(alice.program, NOW) == 0
    assert [p.status for p in await stored(sessionmaker, alice)] == ["pending"]
