"""P9.11, acceptance 4: the API key is in no log line and no exception text.

Each failure path runs with a distinctive key under the JSON logging of production, and the caught
error is logged the way a job will log it. The key must not be in a captured line, in `str()` or
`repr()` of the error or of any error on its cause and context chain, or in the `repr()` of a local
of any frame that a rendered traceback shows (pytest prints the arguments of a frame, structlog's
console renderer every local of it)."""

from collections.abc import AsyncIterator, Iterator
from types import FrameType

import httpx
import pytest
import respx
from pydantic import SecretStr

from tests.support.hevy import API, make_client
from trainsync.core.logging import configure_logging, get_logger
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.errors import (
    HevyBadResponse,
    HevyError,
    HevyRateLimited,
    HevyUnauthorized,
    HevyUnavailable,
)

# Only module constants hold the plain key; no local of a test function does.
KEY_TEXT = "hevy-hygiene-key-3f9c1a"
OTHER_KEY_TEXT = "hevy-hygiene-key-7d2e4b"
USER_INFO = f"{API}/v1/user/info"

FAILURES: dict[str, tuple[dict[str, object], type[HevyError]]] = {
    "401": ({"return_value": httpx.Response(401)}, HevyUnauthorized),
    "5xx-given-up": ({"return_value": httpx.Response(503)}, HevyUnavailable),
    "429": ({"return_value": httpx.Response(429)}, HevyRateLimited),
    "network-error": ({"side_effect": httpx.ConnectError("connection refused")}, HevyUnavailable),
    "unreadable-body": ({"return_value": httpx.Response(200, content=b"<html>")}, HevyBadResponse),
}


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def chain(error: BaseException) -> Iterator[BaseException]:
    """The error, then every error on its cause and context chain, suppressed or not."""
    seen: set[int] = set()
    todo: list[BaseException] = [error]
    while todo:
        current = todo.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        todo.extend(e for e in (current.__cause__, current.__context__) if e is not None)


def rendered(error: BaseException) -> Iterator[BaseException]:
    """The errors a traceback shows: the cause, else the context unless it is suppressed."""
    current: BaseException | None = error
    while current is not None:
        yield current
        if current.__cause__ is not None:
            current = current.__cause__
        elif current.__suppress_context__:
            current = None
        else:
            current = current.__context__


def frames(error: BaseException) -> Iterator[FrameType]:
    for shown in rendered(error):
        tb = shown.__traceback__
        while tb is not None:
            yield tb.tb_frame
            tb = tb.tb_next


@pytest.mark.parametrize("path", list(FAILURES))
@respx.mock
async def test_api_key_is_in_no_log_line_and_no_error_text(
    path: str,
    http: httpx.AsyncClient,
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock, expected = FAILURES[path]
    respx.get(USER_INFO).mock(**mock)  # type: ignore[arg-type]
    configure_logging(settings)  # JSON lines, as with ENV=test and in production
    client = make_client(http, settings)

    with pytest.raises(expected) as exc_info:
        await client.user_info(SecretStr(KEY_TEXT))
    get_logger("job").warning("hevy_job_failed", exc_info=exc_info.value)

    captured = capsys.readouterr()
    assert "hevy_call" in captured.out
    assert "hevy_job_failed" in captured.out
    assert KEY_TEXT not in captured.out + captured.err
    for error in chain(exc_info.value):
        assert KEY_TEXT not in str(error), type(error)
        assert KEY_TEXT not in repr(error), type(error)
    for frame in frames(exc_info.value):
        for name, value in frame.f_locals.items():
            assert KEY_TEXT not in repr(value), (frame.f_code.co_name, name)


@respx.mock
async def test_each_call_sends_its_own_key_in_the_api_key_header(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(USER_INFO).mock(
        return_value=httpx.Response(200, json={"data": {"id": "u-1"}})
    )
    client = make_client(http, settings)
    await client.user_info(SecretStr(KEY_TEXT))
    await client.user_info(SecretStr(OTHER_KEY_TEXT))

    sent = [call.request for call in route.calls]
    assert [request.headers["api-key"] for request in sent] == [KEY_TEXT, OTHER_KEY_TEXT]
    for request in sent:
        others = [v for k, v in request.headers.items() if k != "api-key"]
        assert not any(KEY_TEXT in v or OTHER_KEY_TEXT in v for v in others)
        assert KEY_TEXT not in str(request.url)
        assert OTHER_KEY_TEXT not in str(request.url)
