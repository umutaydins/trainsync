"""One request to the Claude Messages API and its answer, for the drafts and the explanations of
proposals (P9.7, ADR 0047): no tools, no conversation, 25 seconds in all.

Whatever goes wrong on the provider's side is an `Outcome` and no exception. Only a whole answer has
a value: what the caller reads out of the text. The text of an exception goes nowhere, because an
error of the SDK holds the request with its headers, the key among them.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

import anthropic
from anthropic.types.beta import BetaMessage, BetaOutputConfigParam, BetaUsage
from anthropic.types.beta.beta_iterations_usage import BetaIterationsUsageItem
from pydantic import ValidationError

from trainsync.core.logging import get_logger
from trainsync.core.settings import Settings

log = get_logger(__name__)

TIMEOUT_S = 25.0
# The SDK's own, after a timeout, a 429 or a 5xx; it counts in the 25 seconds.
MAX_RETRIES = 1
# Thinking counts too.
MAX_TOKENS = 4096


class Outcome(StrEnum):
    ANSWERED = "answered"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"  # not reached, an error status, or an answer that is no message
    REFUSED = "refused"  # by the model, and by the one it falls back to
    CUT_OFF = "cut_off"  # ended before its end, as at `MAX_TOKENS`
    EMPTY = "empty"
    NO_JSON = "no_json"
    OTHER_FORM = "other_form"  # JSON, but not what the caller reads


@dataclass(frozen=True, slots=True)
class Answer[T]:
    outcome: Outcome
    model: str  # the one that answered: the fallback, where it took over
    value: T | None = field(default=None, repr=False)  # with `ANSWERED` alone
    tokens_in: int = 0
    tokens_out: int = 0


class LanguageModel:
    def __init__(
        self, client: anthropic.AsyncAnthropic, model: str, *, timeout_s: float = TIMEOUT_S
    ) -> None:
        self._client = client
        self._model = model
        self._timeout_s = timeout_s

    async def ask[T](
        self,
        *,
        system: str,
        content: str,
        read: Callable[[str], T],
        schema: dict[str, object] | None = None,
    ) -> Answer[T]:
        """Send the instructions and the content, and `read` the answer's text. With a `schema` the
        answer is JSON bound by it, and `read` is a model's `model_validate_json`: a schema does not
        hold for certain, so its form is checked again."""
        config: BetaOutputConfigParam = {"effort": "low"}
        if schema is not None:
            config["format"] = {"type": "json_schema", "schema": schema}
        message: object
        try:
            async with asyncio.timeout(self._timeout_s):
                message = await self._client.beta.messages.create(
                    model=self._model,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    messages=[{"role": "user", "content": content}],
                    output_config=config,
                    # On a safety decline, let the API re-run the request on its own fallback.
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                )
        except (TimeoutError, anthropic.APITimeoutError) as exc:
            return self._failed(Outcome.TIMEOUT, type(exc).__name__)
        # A body that is no JSON, though its type says so, is the decoder's `ValueError`.
        except (anthropic.AnthropicError, ValueError) as exc:
            return self._failed(Outcome.UNAVAILABLE, type(exc).__name__)
        # The SDK gives back what it got: the text of a page, or an object without the fields.
        if not isinstance(message, BetaMessage) or getattr(message, "type", None) != "message":
            return self._failed(Outcome.UNAVAILABLE, "no message")
        outcome, value = _read(message, read)
        tokens_in, tokens_out = _tokens(message.usage)
        return Answer(outcome, message.model, value, tokens_in, tokens_out)

    def _failed[T](self, outcome: Outcome, error: str) -> Answer[T]:
        log.warning("llm_unavailable", outcome=outcome.value, error=error, model=self._model)
        return Answer(outcome, self._model)


def build_client(settings: Settings) -> anthropic.AsyncAnthropic:
    """The SDK's client; who makes it closes it. It calls nothing by itself."""
    return anthropic.AsyncAnthropic(
        api_key=settings.anthropic_api_key.get_secret_value(),
        timeout=TIMEOUT_S,
        max_retries=MAX_RETRIES,
    )


def _read[T](message: BetaMessage, read: Callable[[str], T]) -> tuple[Outcome, T | None]:
    if message.stop_reason == "refusal":
        return Outcome.REFUSED, None
    if message.stop_reason != "end_turn":
        return Outcome.CUT_OFF, None
    text = "".join(block.text for block in message.content if block.type == "text").strip()
    if not text:
        return Outcome.EMPTY, None
    try:
        return Outcome.ANSWERED, read(text)
    except ValidationError as exc:
        no_json = exc.errors(include_input=False)[0]["type"] == "json_invalid"
        return Outcome.NO_JSON if no_json else Outcome.OTHER_FORM, None


def _tokens(usage: BetaUsage) -> tuple[int, int]:
    """In and out, of every attempt: the numbers at the top are those of the model that answered,
    without the one that declined first
    (platform.claude.com/docs/en/build-with-claude/refusals-and-fallback, read on 2026-12-16)."""
    attempts: Sequence[BetaIterationsUsageItem | BetaUsage] = usage.iterations or [usage]
    return sum(a.input_tokens for a in attempts), sum(a.output_tokens for a in attempts)
