"""Anthropic's Messages endpoint, scripted (P9.7, ADR 0047). It stands where the network would: the
SDK's own client sends to it, so a test reads each request as it would have left the process."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx2

from trainsync.core.settings import Settings
from trainsync.integrations.anthropic.structured import TIMEOUT_S, LanguageModel, build_client

MODEL = "claude-sonnet-5-5"


@dataclass(frozen=True)
class Slow:
    """An answer that comes, but only after a thousand rounds of the event loop: past a limit of 0
    seconds, and without a wait where no limit is kept."""

    answer: httpx2.Response


Turn = httpx2.Response | Exception | Slow


def says(
    text: str,
    *,
    stop_reason: str = "end_turn",
    model: str = MODEL,
    tokens: tuple[int, int] = (3000, 120),
    iterations: Sequence[dict[str, Any]] | None = None,
) -> httpx2.Response:
    """A message with that text; none at all for an empty one."""
    usage: dict[str, Any] = {"input_tokens": tokens[0], "output_tokens": tokens[1]}
    if iterations is not None:
        usage["iterations"] = list(iterations)
    return httpx2.Response(
        200,
        json={
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": text}] if text else [],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": usage,
        },
    )


def drafts(*changes: object, **fields: Any) -> httpx2.Response:
    """A message whose text is the JSON of a draft with these changes."""
    return says(json.dumps({"changes": changes}), **fields)


def fails(status: int, kind: str, message: str = "no") -> httpx2.Response:
    """An error status with Anthropic's error body. Its header makes the SDK's wait before a second
    try as short as it can be."""
    return httpx2.Response(
        status,
        headers={"retry-after-ms": "0.001"},
        json={"type": "error", "error": {"type": kind, "message": message}},
    )


class FakeAnthropic:
    """Plays one turn per request, the last one for every later one too, and keeps the requests.
    `meanwhile` runs while a request is under way: what else happens as the model thinks."""

    def __init__(
        self, *turns: Turn, meanwhile: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        self._turns = list(turns)
        self._meanwhile = meanwhile
        self.requests: list[httpx2.Request] = []

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]

    async def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self._meanwhile is not None:
            await self._meanwhile()
        turn = self._turns.pop(0) if len(self._turns) > 1 else self._turns[0]
        if isinstance(turn, Exception):
            raise turn
        if isinstance(turn, Slow):
            for _ in range(1000):
                await asyncio.sleep(0)
            turn = turn.answer
        return httpx2.Response(turn.status_code, headers=turn.headers, content=turn.content)

    def client(self, settings: Settings) -> anthropic.AsyncAnthropic:
        """The process's own client, with this in place of the network."""
        return build_client(settings).with_options(
            http_client=anthropic.DefaultAsyncHttpxClient(
                transport=httpx2.MockTransport(self._answer)
            )
        )

    def model(self, settings: Settings, *, timeout_s: float = TIMEOUT_S) -> LanguageModel:
        return LanguageModel(self.client(settings), settings.assistant_model, timeout_s=timeout_s)
