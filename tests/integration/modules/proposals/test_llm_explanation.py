"""P9.7, ADR 0047: `POST /v1/proposals/{id}/explanation` with a scripted model. A program's proposal
is explained by the model, in the user's language, and only with numbers it was sent; a nutrition
proposal by a fixed text, without a call. Nothing of a text is stored or logged.

Two users throughout (ADR 0035): Alice lives in Los Angeles, where it is still Wednesday 16
December; Bob in Tokyo, where it is Thursday.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from structlog.testing import capture_logs

from tests.support.accounts import API_KEY, OWNER_ID, Account, client, signed_in
from tests.support.lifters import BENCH, SQUAT, Lifter, Sessions, add_lifter, add_program, add_rows
from tests.support.llm import MODEL, FakeAnthropic, Slow, Turn, drafts, fails, says
from tests.support.proposals import (
    REASONS,
    add_nutrition_proposal,
    add_proposal,
    protein_target,
    sets_change,
    volume_reason,
)
from tests.support.reviews import ex, program
from trainsync.core.logging import redact_secrets
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.proposals.changes import ProposedChange
from trainsync.modules.proposals.llm import explanation_facts as facts
from trainsync.modules.proposals.llm.prompt import EXPLANATION_PROMPT
from trainsync.modules.proposals.models import Proposal, ProposalKind, ProposalStatus
from trainsync.modules.proposals.nutrition.changes import (
    ENERGY_REASON_EXAMPLE,
    EnergyTargetReason,
    KcalTargetChanged,
)
from trainsync.modules.proposals.nutrition.targets import Target
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.training.models import Equipment, Exercise, Muscle

NOW = datetime(2026, 12, 17, 4, 20, tzinfo=UTC)
LOS_ANGELES, TOKYO = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Tokyo")
PLAN = program([ex(SQUAT, 3, 5, 8, 60)], [ex(BENCH, 4, 6, 10, 60)])


def a_change(kind: str, **fields: Any) -> dict[str, Any]:
    entry = {"type": kind, "day_index": 0, "position": 0, "exercise_id": BENCH, **fields}
    return {"change": entry, "reason": 0, "minor": False}


# Bench press, 5 x 5 at 80 kg three times without a gain: 4 x 8 at 72.5 kg.
CHANGES = [
    a_change("sets_changed", before=5, after=4),
    a_change("weight_changed", before=60.0, after=72.5),
]
STALLED = {
    "rule": "stalled_lift",
    "atomic": False,
    "exercise_id": BENCH,
    "weight_kg": 80.0,
    "reps": [[5, 5, 5, 5, 5], [5, 5, 5, 5, 5], [5, 5, 5, 5, 4]],
    "action": "reps",
    "to_kg": 72.5,
}
TEXT = "Bench Press stayed at 80 kg for 3 sessions. The proposal is 4 sets at 72.5 kg."
TURKISH = "Bench Press 3 seanstır 80 kg'da. Öneri 72,5 kg ile 4 set; 7,5 kg daha hafif."
PROTEIN = (
    "The proposed protein target is 130 g a day. That is the low end of the range the app uses for "
    "80 kg, 128 g to 176 g, rounded up."
)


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
    return await add_lifter(sessionmaker, "bob@example.com", TOKYO, content=PLAN)


def plays(
    app: FastAPI, *turns: Turn, meanwhile: Callable[[], Awaitable[None]] | None = None
) -> FakeAnthropic:
    """The app's model answers with these turns from here on."""
    fake = FakeAnthropic(*turns, meanwhile=meanwhile)
    app.state.llm = fake.model(app.state.settings)
    return fake


def account(who: Lifter, name: str) -> Account:
    return Account(who.id, f"{name}@example.com")


async def stalled(sessionmaker: Sessions, who: Lifter) -> int:
    return await add_proposal(sessionmaker, who.id, who.program, CHANGES, [STALLED])


async def explain(
    app: FastAPI, who: Lifter, proposal_id: int, name: str = "alice"
) -> httpx.Response:
    async with signed_in(app, account(who, name)) as api:
        return await api.post(f"/v1/proposals/{proposal_id}/explanation")


def explained(response: httpx.Response) -> dict[str, Any]:
    """The answer, of a request that was not refused."""
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def choose(app: FastAPI, who: Lifter, name: str = "alice", **settings: str) -> None:
    async with signed_in(app, account(who, name)) as api:
        response = await api.patch("/v1/me/settings", json=settings)
        assert response.status_code == 200, response.text


async def counted(app: FastAPI) -> dict[str, int]:
    """Every daily count there is, by its key."""
    redis = app.state.redis
    keys = [key async for key in redis.scan_iter("*daily*")]
    return {key.decode(): int(await redis.get(key)) for key in keys}


async def stored(sessionmaker: Sessions) -> list[dict[str, Any]]:
    """Every proposal, column by column."""
    async with sessionmaker() as session:
        rows = await session.scalars(select(Proposal).order_by(Proposal.id))
        return [{c.name: getattr(row, c.name) for c in Proposal.__table__.columns} for row in rows]


def line_of(logs: list[Any]) -> dict[str, Any]:
    [line] = [dict(entry) for entry in logs if entry["event"] == "proposal_explained"]
    return line


def of_the_feature(logs: list[Any]) -> list[Any]:
    return [entry for entry in logs if entry["event"].startswith(("proposal", "llm"))]


# ---------------------------------------------------------------- the model's text


async def test_the_model_s_text_is_answered_and_kept_nowhere(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    proposal = await stalled(sessionmaker, alice)
    before = await stored(sessionmaker)
    fake = plays(app, says(f" {TEXT}\n", tokens=(900, 60)))
    with capture_logs() as logs:
        response = await explain(app, alice, proposal)
    assert explained(response) == {"text": TEXT, "lang": "en", "source": "llm"}
    assert len(fake.requests) == 1

    line = line_of(logs)
    assert isinstance(line.pop("duration_ms"), float)
    assert line == {
        "event": "proposal_explained",
        "log_level": "info",
        "user_id": alice.id,
        "proposal_id": proposal,
        "outcome": "explained",
        "lang": "en",
        "model": MODEL,
        "llm_in": 900,
        "llm_out": 60,
    }
    # As production writes it: no name here is one the redaction hides.
    assert redact_secrets(None, "info", dict(line)) == line
    assert not any("Bench" in str(entry) or "72.5" in str(entry) for entry in logs)
    assert await stored(sessionmaker) == before
    assert await counted(app) == {f"proposals_llm:daily:{alice.id}:20261216": 1}


async def test_the_language_is_the_caller_s_and_no_tone_changes_the_request(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Alice has the harshest coach there is, in Turkish; Bob has chosen nothing."""
    hers, his = await stalled(sessionmaker, alice), await stalled(sessionmaker, bob)
    await choose(app, alice, lang="tr", tone="hardcore", intensity="savage", profanity="max")
    fake = plays(app, says(TURKISH), says(TEXT))
    assert explained(await explain(app, alice, hers)) == {
        "text": TURKISH,
        "lang": "tr",
        "source": "llm",
    }
    assert explained(await explain(app, bob, his, "bob"))["lang"] == "en"
    turkish, english = fake.bodies
    assert turkish["system"] == english["system"] == EXPLANATION_PROMPT
    sent_to_her, sent_to_him = (
        json.loads(body["messages"][0]["content"]) for body in (turkish, english)
    )
    assert (sent_to_her.pop("language"), sent_to_him.pop("language")) == ("Turkish", "English")
    assert sent_to_her == sent_to_him


async def test_every_call_asks_anew(app: FastAPI, sessionmaker: Sessions, alice: Lifter) -> None:
    proposal = await stalled(sessionmaker, alice)
    fake = plays(app, says(TEXT), says("It is 7.5 kg lighter."))
    texts = [explained(await explain(app, alice, proposal))["text"] for _ in range(2)]
    assert texts == [TEXT, "It is 7.5 kg lighter."]
    assert len(fake.requests) == 2


async def _approved(app: FastAPI, sessionmaker: Sessions, who: Lifter, proposal: int) -> None:
    async with signed_in(app, account(who, "alice")) as api:
        response = await api.post(f"/v1/proposals/{proposal}/approve", json={"changes": [0]})
        assert response.status_code == 200, response.text


async def _rejected(app: FastAPI, sessionmaker: Sessions, who: Lifter, proposal: int) -> None:
    async with signed_in(app, account(who, "alice")) as api:
        response = await api.post(f"/v1/proposals/{proposal}/reject", json={"note": "Not now"})
        assert response.status_code == 200, response.text


async def _expired(app: FastAPI, sessionmaker: Sessions, who: Lifter, proposal: int) -> None:
    async with sessionmaker.begin() as session:
        expired = await ProposalRepository(session, who.id).expire(
            ProposalKind.PROGRAM, date(2027, 1, 1), NOW
        )
        assert expired == 1


@pytest.mark.parametrize(
    ("move", "status"),
    [(_approved, "approved"), (_rejected, "rejected"), (_expired, "expired")],
    ids=["approved", "rejected", "expired"],
)
async def test_a_decided_proposal_is_explained_too(
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Lifter,
    move: Callable[[FastAPI, Sessions, Lifter, int], Awaitable[None]],
    status: str,
) -> None:
    proposal = await add_proposal(
        sessionmaker, alice.id, alice.program, [sets_change(SQUAT, 3, 4)], [volume_reason()]
    )
    await move(app, sessionmaker, alice, proposal)
    plays(app, says("It goes from 3 to 4 sets."))
    assert explained(await explain(app, alice, proposal))["source"] == "llm"
    assert [row["status"] for row in await stored(sessionmaker)] == [status]


async def test_what_the_review_applied_by_itself_is_explained_too(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    async with sessionmaker.begin() as session:
        row = await ProposalRepository(session, alice.id).add_applied(
            alice.program,
            1,
            date(2026, 12, 13),
            [ProposedChange.model_validate(sets_change(SQUAT, 3, 4))],
            REASONS.validate_python([volume_reason()]),
            version=2,
            now=NOW,
        )
        assert row.status == ProposalStatus.APPLIED
        proposal = row.id
    plays(app, says("It went from 3 to 4 sets."))
    assert explained(await explain(app, alice, proposal))["source"] == "llm"


# ---------------------------------------------------------------- what leaves


async def test_what_leaves_is_the_exercises_and_the_numbers(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    """Every byte of the request and its headers, for a proposal that names everything a user can
    name and knows their weight. `test_llm_explanation_facts.py` has the reasons one by one."""
    own = Exercise(
        user_id=alice.id,
        slug="deniz-press",
        name="Deniz press",
        primary_muscle=Muscle.CHEST.value,
        equipment=Equipment.BARBELL.value,
        is_custom=True,
    )
    await add_rows(sessionmaker, own)
    private_day = {
        "name": "Moda evening",
        "weekday": 3,
        "start_time": "18:05:00",
        "exercises": [
            {
                "exercise_id": own.id,
                "sets": 3,
                "rep_min": 8,
                "rep_max": 12,
                "rest_seconds": 90,
                "start_weight_kg": 61.75,
                "progression": "double",
            }
        ],
    }
    renamed = {"type": "program_renamed", "before": "Back after Deniz", "after": "Deniz II"}
    proposal = await add_proposal(
        sessionmaker,
        alice.id,
        alice.program,
        [
            {"change": renamed, "reason": 0, "minor": False},
            a_change("sets_changed", exercise_id=own.id, before=4, after=3),
            {**a_change("weight_changed", before=62.25, after=85.0), "reason": 1},
            a_change("day_removed", day=private_day, day_index=41),
        ],
        [
            {
                "rule": "goal_volume_cut",
                "atomic": False,
                "goal_id": 4711,
                "trend_kg": 78.4,
                "target_kg": 71.6,
                "strength_change_pct": -5.9,
            },
            {
                "rule": "overperformance",
                "atomic": False,
                "exercise_id": BENCH,
                "rep_max": 10,
                "reps": [[12, 12], [13, 12]],
                "from_kg": 80.0,
                "to_kg": 85.0,
            },
        ],
    )
    fake = plays(app, says("It is a small change."))
    explained(await explain(app, alice, proposal))

    [request], [body] = fake.requests, fake.bodies
    assert body == {
        "model": MODEL,
        "max_tokens": 4096,
        "system": EXPLANATION_PROMPT,
        "messages": [{"role": "user", "content": body["messages"][0]["content"]}],
        "output_config": {"effort": "low"},
        "fallbacks": "default",
    }
    assert json.loads(body["messages"][0]["content"]) == {
        "language": "English",
        "reasons": [
            {
                "why": facts.WHY_VOLUME_CUT,
                "strength_change_percent": -5.9,
                "changes": [
                    {"change": "program_renamed"},
                    {
                        "change": "sets_changed",
                        "exercise": "custom exercise",
                        "before": 4,
                        "after": 3,
                        "difference": 1,
                    },
                    {"change": "day_removed"},
                ],
            },
            {
                "why": facts.WHY_OVERPERFORMANCE,
                "exercise": "Bench Press",
                "last_session_top_weight_kg": 80.0,
                "sessions": 2,
                "reps_by_session": [{"sets": 2, "reps": [12, 12]}, {"sets": 2, "reps": [13, 12]}],
                "planned_rep_max": 10,
                "changes": [
                    {
                        "change": "weight_changed",
                        "exercise": "Bench Press",
                        "before": 80.0,
                        "after": 85.0,
                        "difference": 5.0,
                    }
                ],
            },
        ],
    }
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
        "78.4",
        "71.6",
        "4711",
        "2026-12",
        "18:05",
        "Los_Angeles",
    ):
        assert private not in sent, private


async def test_no_connection_is_out_while_the_model_answers(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    proposal = await stalled(sessionmaker, alice)
    out: list[int] = []

    async def look() -> None:
        out.append(app.state.engine.pool.checkedout())

    plays(app, says(TEXT), meanwhile=look)
    explained(await explain(app, alice, proposal))
    assert out == [0]


# ---------------------------------------------------------------- a text that is not shown


@pytest.mark.parametrize(
    ("lang", "text", "outcome"),
    [
        ("en", "Bench Press stayed at 82.5 kg.", "ungrounded"),
        ("en", "Bench Press stayed at 82,5 kg.", "ungrounded"),
        ("en", "Bench Press stayed at fifty kg.", "ungrounded"),
        ("tr", "Bench Press elli kg'da kaldı.", "ungrounded"),
        ("tr", "Bench Press 82,5 kg'da kaldı.", "ungrounded"),
        ("en", "Lose the belly with 4 sets.", "body"),
        ("en", "4 sets, you cripple.", "slur"),
        ("en", "4 sets to burn it off.", "calorie_punishment"),
        ("en", "4 sets at 72.5 kg.".ljust(1200, ".") + ".", "too_long"),
    ],
    ids=[
        "a point",
        "a comma",
        "a word",
        "a Turkish word",
        "a Turkish text",
        "the body",
        "a slur",
        "food as a punishment",
        "1201 characters",
    ],
)
async def test_a_text_that_breaks_a_check_is_not_shown(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, lang: str, text: str, outcome: str
) -> None:
    """Asked once and counted once. The line names the check and nothing of the text."""
    proposal = await stalled(sessionmaker, alice)
    await choose(app, alice, lang=lang)
    fake = plays(app, says(text), says(TEXT))
    with capture_logs() as logs:
        response = await explain(app, alice, proposal)
    assert (response.status_code, response.json()) == (503, {"detail": "llm_no_answer"})
    assert len(fake.requests) == 1
    assert await counted(app) == {f"proposals_llm:daily:{alice.id}:20261216": 1}
    line = line_of(logs)
    assert (line["log_level"], line["outcome"], line["lang"]) == ("info", outcome, lang)
    assert (line["llm_in"], line["llm_out"]) == (3000, 120)  # it was paid for
    assert not any(text[:20] in str(entry) for entry in logs)


@pytest.mark.parametrize(
    "text",
    [
        "4 sets at 72.5 kg.".ljust(1200, "."),
        "At 80.0 kg, then 73 kg.",  # 72.5 to a whole
    ],
    ids=["1200 characters", "rounded"],
)
async def test_a_text_on_the_edge_of_the_checks_is_shown(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, text: str
) -> None:
    proposal = await stalled(sessionmaker, alice)
    plays(app, says(text))
    assert explained(await explain(app, alice, proposal))["text"] == text


@pytest.mark.parametrize(
    ("turn", "detail", "outcome"),
    [
        (Slow(says(TEXT)), "llm_timeout", "timeout"),
        (fails(500, "api_error"), "llm_unavailable", "unavailable"),
        (says("", stop_reason="refusal"), "llm_no_answer", "refused"),
        (says(TEXT, stop_reason="max_tokens"), "llm_no_answer", "cut_off"),
        (says(" \n"), "llm_no_answer", "empty"),
    ],
    ids=["slow", "an error", "refused", "cut off", "empty"],
)
async def test_a_model_that_gives_no_text_is_a_503(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, turn: Turn, detail: str, outcome: str
) -> None:
    """A limit of 0 seconds stands for the 25, so that nothing waits."""
    proposal = await stalled(sessionmaker, alice)
    fake = FakeAnthropic(turn)
    limit = {"timeout_s": 0.0} if isinstance(turn, Slow) else {}
    app.state.llm = fake.model(app.state.settings, **limit)
    with capture_logs() as logs:
        response = await explain(app, alice, proposal)
    assert (response.status_code, response.json()) == (503, {"detail": detail})
    assert await counted(app) == {f"proposals_llm:daily:{alice.id}:20261216": 1}
    assert (line_of(logs)["outcome"], line_of(logs)["proposal_id"]) == (outcome, proposal)


# ---------------------------------------------------------------- a target's text is fixed


def a_kcal_target() -> Target:
    """The example of ADR 0046: one step from 2400 kcal."""
    return Target(
        KcalTargetChanged(type="kcal_target_changed", before=2400, after=2250),
        EnergyTargetReason.model_validate(ENERGY_REASON_EXAMPLE),
    )


async def test_a_nutrition_proposal_gets_a_fixed_text_without_a_call_or_a_count(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Also with the day's calls used up, and in the caller's language whatever their tone."""
    hers = await add_nutrition_proposal(
        sessionmaker, alice.id, [a_kcal_target(), protein_target(120)]
    )
    his = await add_nutrition_proposal(sessionmaker, bob.id, [protein_target(None)])
    await choose(app, alice, lang="tr", tone="hardcore", intensity="savage", profanity="max")
    app.state.settings = app.state.settings.model_copy(update={"proposals_llm_daily_limit": 0})
    fake = plays(app, says(TEXT))
    with capture_logs() as logs:
        turkish = explained(await explain(app, alice, hers))
        english = explained(await explain(app, bob, his, "bob"))
    calories, protein = turkish.pop("text").split("\n\n")
    assert turkish == {"lang": "tr", "source": "rules"}
    assert calories == (
        "Kaloriler yiyecek kaydından, tartı ölçümlerinden ve tartı için koyduğun hedeften "
        "hesaplanır. Günde tahminen 2522 kcal yakıyorsun. Önerilen hedef günde 2250 kcal: bu "
        "tahminin 272 kcal altında. Bir hedef tek seferde en fazla 150 kcal değişir; önceki hedef "
        "2400 kcal idi. Kayıtta eksik yiyecek varsa tahmin olduğundan düşük çıkar, hedef de öyle."
    )
    assert protein.startswith("Önerilen protein hedefi günde 130 g.")
    assert english == {"text": PROTEIN, "lang": "en", "source": "rules"}
    assert fake.requests == []
    assert await counted(app) == {}
    assert of_the_feature(logs) == []
    assert not any("2522" in str(entry) for entry in logs)


# ---------------------------------------------------------------- whose it is, and how often


async def test_another_user_s_proposal_is_one_that_does_not_exist(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Of either kind. Nothing is sent or counted for it, and no line is written."""
    program_s = await stalled(sessionmaker, alice)
    target_s = await add_nutrition_proposal(sessionmaker, alice.id, [protein_target(None)])
    fake = plays(app, says(TEXT))
    with capture_logs() as logs:
        for proposal in (program_s, target_s, target_s + 999):
            response = await explain(app, bob, proposal, "bob")
            assert (response.status_code, response.json()) == (
                404,
                {"detail": "proposal not found"},
            )
    assert fake.requests == []
    assert await counted(app) == {}
    assert of_the_feature(logs) == []
    for proposal in (program_s, target_s):
        explained(await explain(app, alice, proposal))


async def test_drafts_and_explanations_have_one_count_and_the_day_is_the_user_s(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Three here. Bob has his own, on his own day, and the bot's questions have theirs."""
    hers = await add_proposal(
        sessionmaker, alice.id, alice.program, CHANGES, [STALLED], review_date=date(2026, 12, 6)
    )
    his = await stalled(sessionmaker, bob)
    async with sessionmaker.begin() as session:  # so that nothing stands in a draft's way
        await ProposalRepository(session, alice.id).expire(
            ProposalKind.PROGRAM, date(2026, 12, 13), NOW
        )
    await app.state.redis.set(f"assistant:daily:{alice.id}:20261216", 50)
    fake = plays(app, drafts(), says(TEXT))
    async with signed_in(app, account(alice, "alice")) as api:
        draft = {"request": "Shorter, please."}
        assert (await api.post("/v1/proposals/draft", json=draft)).status_code == 200
        explanation = f"/v1/proposals/{hers}/explanation"
        assert [(await api.post(explanation)).status_code for _ in range(2)] == [200, 200]
        for over in (
            await api.post(explanation),
            await api.post("/v1/proposals/draft", json=draft),
        ):
            assert (over.status_code, over.json()) == (429, {"detail": "llm_daily_limit"})
    assert len(fake.requests) == 3
    explained(await explain(app, bob, his, "bob"))
    assert await counted(app) == {
        f"assistant:daily:{alice.id}:20261216": 50,
        f"proposals_llm:daily:{alice.id}:20261216": 5,
        f"proposals_llm:daily:{bob.id}:20261217": 1,
    }


async def test_the_owner_has_no_daily_limit_and_the_same_checks(
    app: FastAPI, sessionmaker: Sessions, alice: Lifter
) -> None:
    async with sessionmaker.begin() as session:
        mine, _ = await add_program(session, OWNER_ID, PLAN)
    proposal = await add_proposal(sessionmaker, OWNER_ID, mine, CHANGES, [STALLED])
    hers = await stalled(sessionmaker, alice)
    app.state.settings = app.state.settings.model_copy(update={"proposals_llm_daily_limit": 0})
    fake = plays(app, says("It is 70 kg."), says(TEXT))
    assert (await explain(app, alice, hers)).status_code == 429
    assert fake.requests == []
    async with client(app, **{"X-API-Key": API_KEY}) as api:
        path = f"/v1/proposals/{proposal}/explanation"
        assert (await api.post(path)).status_code == 503
        assert explained(await api.post(path))["text"] == TEXT
        assert (await api.post(f"/v1/proposals/{hers}/explanation")).status_code == 404
