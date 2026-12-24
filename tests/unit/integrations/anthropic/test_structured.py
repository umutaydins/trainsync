"""P9.7: one request to the model and what comes back of it (ADR 0047). The SDK's own client runs
against a scripted endpoint (`tests/support/llm.py`); nothing reaches Anthropic."""

import json

import anyio
import httpx2
import pytest
import structlog

from tests.conftest import make_settings
from tests.support.llm import MODEL, FakeAnthropic, Slow, Turn, drafts, fails, says
from trainsync.core.logging import configure_logging
from trainsync.core.settings import Settings
from trainsync.integrations.anthropic.draft_schema import DRAFT_SCHEMA, DraftAnswer
from trainsync.integrations.anthropic.structured import (
    MAX_RETRIES,
    TIMEOUT_S,
    Answer,
    LanguageModel,
    Outcome,
    build_client,
)

KEY = "llm-hygiene-key-4b1f7c"
SETS = {"type": "sets", "day": 0, "place": 1, "sets": 4}


@pytest.fixture
def on() -> Settings:
    return make_settings(proposals_llm_enabled=True, anthropic_api_key=KEY)


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The SDK's waits before a second try, not waited."""
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(anyio, "sleep", sleep)
    return waited


async def ask_draft(model: LanguageModel) -> Answer[DraftAnswer]:
    return await model.ask(
        system="rules",
        content='{"wish": "shorter"}',
        read=DraftAnswer.model_validate_json,
        schema=DRAFT_SCHEMA,
    )


async def test_the_request_is_these_fields_and_no_others(on: Settings) -> None:
    fake = FakeAnthropic(drafts(SETS))
    await ask_draft(fake.model(on))
    [request] = fake.requests
    assert (request.method, request.url.path) == ("POST", "/v1/messages")
    assert request.headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert fake.bodies == [
        {
            "model": MODEL,
            "max_tokens": 4096,
            "system": "rules",
            "messages": [{"role": "user", "content": '{"wish": "shorter"}'}],
            "output_config": {
                "effort": "low",
                "format": {"type": "json_schema", "schema": DRAFT_SCHEMA},
            },
            "fallbacks": "default",
        }
    ]


async def test_a_question_for_a_text_binds_no_form(on: Settings) -> None:
    fake = FakeAnthropic(says("  Four sets of 8.\n"))
    answer = await fake.model(on).ask(system="rules", content="{}", read=str)
    assert fake.bodies[0]["output_config"] == {"effort": "low"}
    assert (answer.outcome, answer.value) == (Outcome.ANSWERED, "Four sets of 8.")


async def test_an_answer_has_its_changes_and_its_token_numbers(on: Settings) -> None:
    odd = {"type": "sets", "day": "one"}
    answer = await ask_draft(FakeAnthropic(drafts(SETS, odd, tokens=(812, 64))).model(on))
    assert answer.outcome is Outcome.ANSWERED
    assert answer.value is not None
    assert answer.value.changes == [SETS, odd]  # each is the caller's to judge
    assert (answer.model, answer.tokens_in, answer.tokens_out) == (MODEL, 812, 64)


async def test_the_tokens_of_an_attempt_that_was_declined_count_too(on: Settings) -> None:
    attempts = [
        {"type": "message", "model": MODEL, "input_tokens": 535, "output_tokens": 7},
        {
            "type": "fallback_message",
            "model": "claude-sonnet-5",
            "input_tokens": 412,
            "output_tokens": 264,
        },
    ]
    served = drafts(SETS, model="claude-sonnet-5", tokens=(412, 264), iterations=attempts)
    answer = await ask_draft(FakeAnthropic(served).model(on))
    assert (answer.model, answer.tokens_in, answer.tokens_out) == ("claude-sonnet-5", 947, 271)


@pytest.mark.parametrize(
    ("turn", "outcome"),
    [
        (says("", stop_reason="refusal"), Outcome.REFUSED),
        (drafts(SETS, stop_reason="refusal"), Outcome.REFUSED),
        (says('{"changes": [{"type": "se', stop_reason="max_tokens"), Outcome.CUT_OFF),
        (drafts(SETS, stop_reason="model_context_window_exceeded"), Outcome.CUT_OFF),
        (drafts(SETS, stop_reason="a_reason_of_next_year"), Outcome.CUT_OFF),
        (says(""), Outcome.EMPTY),
        (says(" \n"), Outcome.EMPTY),
        (says("Here are three changes."), Outcome.NO_JSON),
        (says('{"changes": ['), Outcome.NO_JSON),
        (says("[" * 100_000), Outcome.NO_JSON),
        (says("[]"), Outcome.OTHER_FORM),
        (says("null"), Outcome.OTHER_FORM),
        (says("{}"), Outcome.OTHER_FORM),
        (says('{"changes": {"0": {}}}'), Outcome.OTHER_FORM),
        (says('{"changes": [], "note": "x"}'), Outcome.OTHER_FORM),
    ],
    ids=[
        "refused",
        "refused after a part",
        "cut off",
        "context full",
        "a stop nobody knows",
        "no block",
        "only spaces",
        "a sentence",
        "half a list",
        "nested without end",
        "a list",
        "null",
        "no changes",
        "changes that are no list",
        "a key too many",
    ],
)
async def test_an_answer_without_use_says_which_and_still_costs(
    on: Settings, turn: Turn, outcome: Outcome
) -> None:
    fake = FakeAnthropic(turn)
    with structlog.testing.capture_logs() as entries:
        answer = await ask_draft(fake.model(on))
    assert (answer.outcome, answer.value) == (outcome, None)
    assert (answer.tokens_in, answer.tokens_out) == (3000, 120)
    assert len(fake.requests) == 1  # asked once: no second try for a better answer
    assert entries == []  # the provider answered: the caller's line has the outcome


PAGE = httpx2.Response(200, headers={"content-type": "text/html"}, text="<html>maintenance</html>")
BROKEN = httpx2.Response(200, headers={"content-type": "application/json"}, text="<html>")


@pytest.mark.parametrize(
    ("turn", "outcome", "error", "tries"),
    [
        (httpx2.ConnectError("refused"), Outcome.UNAVAILABLE, "APIConnectionError", 2),
        (httpx2.ReadTimeout("slow"), Outcome.TIMEOUT, "APITimeoutError", 2),
        (fails(401, "authentication_error"), Outcome.UNAVAILABLE, "AuthenticationError", 1),
        (fails(400, "invalid_request_error"), Outcome.UNAVAILABLE, "BadRequestError", 1),
        (fails(429, "rate_limit_error"), Outcome.UNAVAILABLE, "RateLimitError", 2),
        (fails(500, "api_error"), Outcome.UNAVAILABLE, "InternalServerError", 2),
        (fails(529, "overloaded_error"), Outcome.UNAVAILABLE, "OverloadedError", 2),
        (PAGE, Outcome.UNAVAILABLE, "no message", 1),
        (httpx2.Response(200, json={}), Outcome.UNAVAILABLE, "no message", 1),
        (fails(200, "api_error"), Outcome.UNAVAILABLE, "no message", 1),
        (BROKEN, Outcome.UNAVAILABLE, "JSONDecodeError", 1),
    ],
    ids=[
        "unreachable",
        "read timeout",
        "401",
        "400",
        "429",
        "500",
        "529",
        "a web page",
        "an empty object",
        "an error as 200",
        "no JSON as JSON",
    ],
)
async def test_a_provider_that_fails_is_an_outcome_and_a_line(
    on: Settings, turn: Turn, outcome: Outcome, error: str, tries: int
) -> None:
    fake = FakeAnthropic(turn)
    with structlog.testing.capture_logs() as entries:
        answer = await ask_draft(fake.model(on))
    assert answer == Answer(outcome, MODEL)
    assert len(fake.requests) == tries
    assert entries == [
        {
            "event": "llm_unavailable",
            "log_level": "warning",
            "outcome": outcome.value,
            "error": error,
            "model": MODEL,
        }
    ]


async def test_a_second_try_can_answer(on: Settings, waits: list[float]) -> None:
    fake = FakeAnthropic(httpx2.ConnectError("refused"), drafts(SETS))
    answer = await ask_draft(fake.model(on))
    assert answer.outcome is Outcome.ANSWERED
    assert fake.bodies[0] == fake.bodies[1]
    assert len(waits) == 1


async def test_a_slow_answer_ends_at_the_limit_and_not_at_the_sdk_s(on: Settings) -> None:
    """The whole question has one limit, whatever the SDK still waits for: 0 seconds here, so that
    nothing waits."""
    with structlog.testing.capture_logs() as entries:
        answer = await ask_draft(FakeAnthropic(Slow(drafts(SETS))).model(on, timeout_s=0))
    assert answer == Answer(Outcome.TIMEOUT, MODEL)
    assert [(e["event"], e["error"]) for e in entries] == [("llm_unavailable", "TimeoutError")]


def test_the_client_has_the_limit_one_second_try_and_the_key(on: Settings) -> None:
    client = build_client(on)
    assert (client.timeout, client.max_retries, client.api_key) == (25.0, 1, KEY)
    assert (TIMEOUT_S, MAX_RETRIES) == (25.0, 1)


LEAKS: dict[str, Turn] = {
    "the key is refused": fails(401, "authentication_error", f"invalid x-api-key: {KEY}"),
    "the error names the header": httpx2.ConnectError(f"headers: x-api-key={KEY}"),
    "the timeout names the header": httpx2.ReadTimeout(f"headers: x-api-key={KEY}"),
    "the page names the header": httpx2.Response(200, text=f"x-api-key: {KEY}"),
    "the answer names the header": says(f"x-api-key: {KEY}"),
}


@pytest.mark.parametrize("turn", LEAKS.values(), ids=LEAKS)
async def test_the_key_is_in_no_line_and_no_answer(
    on: Settings, turn: Turn, capsys: pytest.CaptureFixture[str]
) -> None:
    """A9: the error of the SDK holds the request with its headers, and here the text names the key
    as well. The line is the one production writes, through the redaction."""
    fake = FakeAnthropic(turn)
    configure_logging(on)
    answer = await ask_draft(fake.model(on))
    assert fake.requests[-1].headers["x-api-key"] == KEY  # it was there to be found
    written = capsys.readouterr()
    assert KEY not in written.out + written.err
    assert KEY not in repr(answer) + str(answer)
    if answer.outcome is not Outcome.NO_JSON:
        line = json.loads(written.out)
        assert set(line) == {"event", "level", "timestamp", "outcome", "error", "model"}
