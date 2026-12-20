"""ASGI middleware: request id assignment, log correlation, request latency metrics, the
read-only demo guard and the CORS rule of an import's upload."""

import json
import time
import uuid
from urllib.parse import urlsplit

import structlog
from starlette.datastructures import MutableHeaders
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from trainsync.core.metrics import HTTP_REQUEST_DURATION

REQUEST_ID_HEADER = "x-request-id"
_MAX_REQUEST_ID_LEN = 128


class RequestIdMiddleware:
    """Use the incoming `X-Request-ID` (or a new uuid4), bind it to the log context, echo it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            await self.app(scope, receive, send_with_header)


class MetricsMiddleware:
    """`http_request_duration_seconds{route}` labelled with the route *template* (e.g.
    `/v1/activities`), never the raw path, so the label set stays small."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        try:
            await self.app(scope, receive, send)
        finally:
            route = scope.get("route")
            template = getattr(route, "path", None) or "unmatched"
            HTTP_REQUEST_DURATION.labels(template).observe(time.perf_counter() - started)


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope["headers"]:
        if name == REQUEST_ID_HEADER.encode():
            decoded: str = value.decode("latin-1").strip()
            if decoded and len(decoded) <= _MAX_REQUEST_ID_LEN and decoded.isprintable():
                return decoded
    return None


DEMO_DETAIL = "This is a read-only demo."
# Lets a client (the web BFF) tell this 403 from an authorization failure.
DEMO_HEADER = "x-trainsync-demo"
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# GET routes that still write: the OAuth callback stores tokens; login only starts that flow.
WRITE_PATH_PREFIXES = ("/auth/strava/",)
# Writes the demo still allows: signing in to the published demo account and out again (ADR 0034).
# The session rows they write go with the nightly reset.
SESSION_WRITES = frozenset({("POST", "/v1/auth/login"), ("POST", "/v1/auth/logout")})


def is_demo_blocked(method: str, path: str) -> bool:
    """A request the read-only demo refuses: any non-read method except signing in and out, or
    the Strava connect flow."""
    if (method.upper(), path) in SESSION_WRITES:
        return False
    return method.upper() not in READ_METHODS or path.startswith(WRITE_PATH_PREFIXES)


class DemoReadOnlyMiddleware:
    """`DEMO_MODE=true` (P7.9, ADR 0028): answer every write with 403 before any route runs, so a
    new write route is covered without touching it. The demo data is seeded by
    `trainsync.entrypoints.demo` straight into the database, never over HTTP."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_demo_blocked(scope["method"], scope["path"]):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": DEMO_DETAIL}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (DEMO_HEADER.encode(), b"read-only"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


# The two routes of an import's upload (P9.3, ADR 0011's update): `GET {id}` and
# `PUT {id}/pieces/{offset}`. Nothing else of the API starts with it.
UPLOAD_PREFIX = "/v1/health/imports/"
DEFAULT_PORTS = {"http": 80, "https": 443}


def origin_of(url: str) -> str | None:
    """The origin a browser sends from a page under `url`: its scheme, host and port, the port
    left out where it is the scheme's own. `None` for anything that is not an `http` or `https`
    URL with a host, which allows no origin."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:  # a port that is no number, or out of range
        return None
    # `urlsplit` gives the scheme and the host in lower case.
    scheme, host = parts.scheme, parts.hostname
    if scheme not in DEFAULT_PORTS or not host:
        return None
    if ":" in host:  # an IPv6 address
        host = f"[{host}]"
    return (
        f"{scheme}://{host}"
        if port in (None, DEFAULT_PORTS[scheme])
        else f"{scheme}://{host}:{port}"
    )


class ImportUploadCors:
    """CORS for the upload of an import alone (P9.3, ADR 0011's update): a page of the web app's
    own origin may send the file straight to the API, under the import's token and without
    cookies. Every other path goes past untouched, so no other route answers a foreign origin.
    Without an origin nothing is allowed. It stands outside the demo's guard, so that a write the
    demo refuses reaches the page with its `403`."""

    def __init__(self, app: ASGIApp, origin: str | None) -> None:
        self.app = app
        self.cors: ASGIApp | None = None
        if origin is not None:
            self.cors = CORSMiddleware(
                app,
                allow_origins=[origin],
                allow_methods=["GET", "PUT"],
                allow_headers=["Authorization", "Content-Type"],
                allow_credentials=False,
                # The page reads how long to wait after a `503 no_room` (contract check, B2).
                expose_headers=["Retry-After"],
                max_age=600,
            )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            self.cors is not None
            and scope["type"] == "http"
            and scope["path"].startswith(UPLOAD_PREFIX)
        ):
            await self.cors(scope, receive, send)
            return
        await self.app(scope, receive, send)
