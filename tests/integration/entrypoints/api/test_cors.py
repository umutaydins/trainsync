"""P9.3, ADR 0011's update: the API answers CORS for the two routes of an import's upload alone, and
for one origin, that of `DASHBOARD_PUBLIC_URL`, without credentials. No other route answers a
foreign origin, and no other origin is answered there; without an origin, none is.

Every path and method of the API document, and `/metrics`, `/docs` and `/openapi.json`, gets a
preflight and a plain request with an `Origin`.
"""

import re
from collections.abc import AsyncIterator

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from tests.support.accounts import BASE_URL
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.entrypoints.api.middleware import DEMO_DETAIL, origin_of

WEB = "https://web.example.test"
UPLOADS = {
    ("GET", "/v1/health/imports/{import_id}"),
    ("PUT", "/v1/health/imports/{import_id}/pieces/{offset}"),
}
UNDOCUMENTED = [("GET", "/metrics"), ("GET", "/docs"), ("GET", "/openapi.json")]
# Origins a browser can send that are not the web's: another site, a page without one, another
# port, plain http, and forms no browser sends (a path, the default port written out).
OTHERS = [
    "https://evil.example",
    "null",
    "https://web.example.test:8443",
    "http://web.example.test",
    "https://web.example.test/",
    "https://web.example.test:443",
    "https://sub.web.example.test",
]
ALLOW_ORIGIN = "access-control-allow-origin"


def _app(settings: Settings, web: str, **other: object) -> FastAPI:
    return create_app(settings.model_copy(update={"dashboard_public_url": web, **other}))


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = _app(integration_settings, f"{WEB}/sign-in?x=1")
    async with LifespanManager(app):
        yield app


def client(app: FastAPI, **headers: str) -> httpx.AsyncClient:
    """A route that fails answers 500 here and the walk goes on: only the headers count."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url=BASE_URL, headers=headers)


def _routes(app: FastAPI) -> list[tuple[str, str, str]]:
    """Method, template and a path of every route of the API document, and of three more."""
    routes = [
        (method.upper(), template, re.sub(r"\{\w+\}", "1", template))
        for template, operations in app.openapi()["paths"].items()
        for method in operations
    ]
    return routes + [(method, path, path) for method, path in UNDOCUMENTED]


async def _preflight(api: httpx.AsyncClient, method: str, path: str, origin: str) -> httpx.Response:
    return await api.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )


async def _allowed(app: FastAPI, origin: str) -> set[tuple[str, str]]:
    """The routes whose preflight or plain answer allows `origin`."""
    allowed = set()
    async with client(app) as api:
        for method, template, path in _routes(app):
            preflight = await _preflight(api, method, path, origin)
            plain = await api.request(method, path, headers={"Origin": origin})
            for response in (preflight, plain):
                if ALLOW_ORIGIN in response.headers:
                    assert response.headers[ALLOW_ORIGIN] == origin
                    allowed.add((method, template))
    return allowed


async def test_the_web_s_origin_is_allowed_on_the_two_upload_routes_alone(app: FastAPI) -> None:
    routes = _routes(app)
    assert len(routes) > 100  # the walk really covers the API
    assert await _allowed(app, WEB) == UPLOADS


@pytest.mark.parametrize("origin", OTHERS)
async def test_no_other_origin_is_allowed_anywhere(app: FastAPI, origin: str) -> None:
    assert await _allowed(app, origin) == set()


@pytest.mark.parametrize(
    ("method", "path"), [("GET", "/v1/health/imports/1"), ("PUT", "/v1/health/imports/1/pieces/0")]
)
async def test_the_preflight_allows_the_token_and_no_cookie(
    app: FastAPI, method: str, path: str
) -> None:
    async with client(app) as api:
        response = await _preflight(api, method, path, WEB)
        other = await _preflight(api, "DELETE", path, WEB)
        foreign = await _preflight(api, method, path, OTHERS[0])
    assert response.status_code == 200
    headers = response.headers
    assert headers[ALLOW_ORIGIN] == WEB
    assert headers["access-control-allow-methods"] == "GET, PUT"
    assert (
        headers["access-control-allow-headers"]
        == "Accept, Accept-Language, Authorization, Content-Language, Content-Type"
    )
    assert headers["access-control-max-age"] == "600"
    assert "access-control-allow-credentials" not in headers
    assert "access-control-allow-private-network" not in headers
    assert "Origin" in [name.strip() for name in headers["vary"].split(",")]
    # Another method, or another origin: refused.
    assert other.status_code == 400
    assert (foreign.status_code, ALLOW_ORIGIN in foreign.headers) == (400, False)


async def test_retry_after_is_readable_by_the_web_s_page_on_the_upload_routes_alone(
    app: FastAPI,
) -> None:
    """B2: a `503 no_room` says how long to wait, and the page may read it; no other route
    exposes a header to it."""
    exposed = set()
    async with client(app) as api:
        for method, template, path in _routes(app):
            plain = await api.request(method, path, headers={"Origin": WEB})
            if "access-control-expose-headers" in plain.headers:
                assert plain.headers["access-control-expose-headers"] == "Retry-After"
                exposed.add((method, template))
        foreign = await api.get("/v1/health/imports/1", headers={"Origin": OTHERS[0]})
    assert exposed == UPLOADS
    # Starlette names it to every origin there; without an allowed origin it opens nothing.
    assert ALLOW_ORIGIN not in foreign.headers


async def test_a_refusal_of_the_upload_reaches_the_web_s_page(app: FastAPI) -> None:
    """The answer to a request from the web is readable by its page, a `401` too."""
    async with client(app, Origin=WEB) as api:
        response = await api.put("/v1/health/imports/1/pieces/0", content=b"x")
    assert (response.status_code, response.headers[ALLOW_ORIGIN]) == (401, WEB)
    assert "access-control-allow-credentials" not in response.headers


async def test_without_an_origin_none_is_allowed_and_the_api_says_so(
    integration_settings: Settings,
) -> None:
    for web in ("", "web.example.test", "ftp://web.example.test", "https://", "https://w:x"):
        app = _app(integration_settings, web)
        with structlog.testing.capture_logs() as entries:
            async with LifespanManager(app):
                assert await _allowed(app, WEB) == set()
        assert {"event": "health_import_no_origin", "log_level": "warning"} in entries, web


async def test_with_an_origin_the_api_says_nothing_of_it(integration_settings: Settings) -> None:
    app = _app(integration_settings, WEB)
    with structlog.testing.capture_logs() as entries:
        async with LifespanManager(app):
            pass
    events = [entry["event"] for entry in entries]
    assert "app_startup" in events
    assert "health_import_no_origin" not in events


async def test_a_write_the_demo_refuses_reaches_the_web_s_page(
    integration_settings: Settings,
) -> None:
    """The rule stands outside the demo's guard."""
    app = _app(integration_settings, WEB, demo_mode=True)
    async with LifespanManager(app), client(app, Origin=WEB) as api:
        response = await api.put("/v1/health/imports/1/pieces/0", content=b"x")
    assert response.status_code == 403
    assert response.json() == {"detail": DEMO_DETAIL}
    assert response.headers[ALLOW_ORIGIN] == WEB


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://web.example.test", "https://web.example.test"),
        ("https://Web.Example.TEST/sign-in?x=1#y", "https://web.example.test"),
        ("HTTPS://web.example.test:443/", "https://web.example.test"),
        ("http://localhost:3000", "http://localhost:3000"),
        ("http://localhost:80", "http://localhost"),
        ("https://web.example.test:8443", "https://web.example.test:8443"),
        ("http://[::1]:3000/", "http://[::1]:3000"),
        ("https://user:secret@web.example.test", "https://web.example.test"),
        ("", None),
        ("web.example.test", None),
        ("//web.example.test", None),
        ("ftp://web.example.test", None),
        ("https://", None),
        ("https://web.example.test:x", None),
        ("https://web.example.test:70000", None),
        # A browser's parser drops the blank too.
        (" https://web.example.test", "https://web.example.test"),
    ],
)
def test_the_origin_of_the_setting(url: str, origin: str | None) -> None:
    assert origin_of(url) == origin
