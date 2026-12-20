"""P7.1: the public-route allowlist (deploy/gateway/routes.toml) and its rendered Caddyfile."""

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

from trainsync.core.settings import Settings
from trainsync.modules.apple_health.import_schemas import PIECE_BYTES, UPLOAD_PATH

ROOT = Path(__file__).resolve().parents[3]


def _render_module() -> ModuleType:
    path = ROOT / "scripts" / "render_gateway.py"
    spec = importlib.util.spec_from_file_location("render_gateway", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["render_gateway"] = module
    spec.loader.exec_module(module)
    return module


gateway = _render_module()


def test_committed_caddyfile_is_rendered_from_routes() -> None:
    assert gateway.CADDYFILE.read_text(encoding="utf-8") == gateway.render(), (
        "run: uv run python scripts/render_gateway.py"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/webhooks/strava",
        "/webhooks/strava/",
        "/webhooks/hevy",
        "/auth/strava/login",
        "/auth/strava/callback",
        "/v1/activities",
        "/v1/training/workouts/42/sets/abc",
        "/health/live",
        "/health/ready",
    ],
)
def test_public_routes_are_forwarded(path: str) -> None:
    assert gateway.is_routed(path)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/metrics",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/v1",
        "/v2/activities",
        "/webhooks",
        "/webhooks/other",
        "/webhooks/hevy/",
        "/webhooks/hevy/x",
        "/webhooks/hevyx",
        "/auth/other/login",
        "/healthz",
        "/_control/stats",
    ],
)
def test_everything_else_is_not(path: str) -> None:
    assert not gateway.is_routed(path)


def test_docs_only_with_expose_docs() -> None:
    assert gateway.is_routed("/docs", {"EXPOSE_DOCS": "true"})
    assert gateway.is_routed("/openapi.json", {"EXPOSE_DOCS": "true"})
    assert not gateway.is_routed("/openapi.json", {"EXPOSE_DOCS": "yes"})


def test_every_route_has_a_body_limit_matching_probes_and_auth_is_rate_limited() -> None:
    routes = gateway.load().routes
    for route in routes:
        assert route.max_body, route.name
        assert route.probes, route.name
        for probe in route.probes:
            assert route.matches(probe), (route.name, probe)
    assert {r.name for r in routes if r.rate_limit} == {"auth", "account", "health-import"}
    for probe in gateway.load().blocked_probes:
        assert not gateway.is_routed(probe), probe


def test_every_path_a_route_refuses_is_served_by_that_route_first() -> None:
    """A refusal asked of another route would prove nothing about its own."""
    routes = gateway.load().routes
    for route in routes:
        for _, path in route.refusals():
            assert next(r for r in routes if r.matches(path)) == route, path


def test_the_hevy_webhook_is_in_the_webhooks_route_with_a_probe_of_its_own() -> None:
    """P9.15 spec item 5 (A7): `/webhooks/hevy` shares the webhooks route and its body limit and
    has its own probe beside Strava's; `/webhooks` alone stays blocked."""
    (webhooks,) = [route for route in gateway.load().routes if route.name == "webhooks"]
    assert webhooks.paths == ["/webhooks/strava", "/webhooks/strava/*", "/webhooks/hevy"]
    assert webhooks.probes == ["/webhooks/strava", "/webhooks/hevy"]
    assert (webhooks.max_body, webhooks.rate_limit, webhooks.when_env) == ("64KB", None, None)
    assert "/webhooks" in gateway.load().blocked_probes
    matcher = "\t@webhooks {\n\t\tpath /webhooks/strava /webhooks/strava/* /webhooks/hevy\n"
    assert matcher in gateway.render()


def test_the_paths_with_a_credential_of_their_own_must_refuse() -> None:
    """P9.2 and P9.3: the ingest of health samples and the pieces of an import each take a token of
    their own, so both checks ask each for a 401, with its method. The ingest goes through the
    API's route with its body limit, and what a route refuses changes nothing in the Caddyfile."""
    routes = gateway.load().routes
    assert {route.name: route.refuses for route in routes if route.refuses} == {
        "health-import": ["PUT /v1/health/imports/1/pieces/0"],
        "api": ["/v1/health/ingest"],
    }
    assert {route.name: route.refusals() for route in routes if route.refuses} == {
        "health-import": [("PUT", "/v1/health/imports/1/pieces/0")],
        "api": [("POST", "/v1/health/ingest")],
    }
    (api,) = [route for route in routes if route.name == "api"]
    assert (api.max_body, api.rate_limit, api.when_env) == ("1MB", None, None)
    first = next(route for route in routes if route.matches("/v1/health/ingest"))
    assert first == api
    assert "/v1/health/ingest" not in gateway.render()
    assert "pieces" not in gateway.render()


def test_the_upload_of_an_import_has_a_route_of_its_own_before_the_api_s() -> None:
    """P9.3, Q11: a piece of 8 MiB passes the gateway, so up to 9 MB the refusal is the API's, with
    words. The limit per client lets the pieces of the largest file through within one window."""
    routes = gateway.load().routes
    (upload,) = [route for route in routes if route.name == "health-import"]
    assert upload.paths == [f"{UPLOAD_PATH}/*"]
    assert (upload.max_body, upload.rate_limit, upload.when_env) == ("9MB", "240/1m", None)
    assert upload.probes == [f"{UPLOAD_PATH}/1"]
    assert PIECE_BYTES < 9_000_000 < PIECE_BYTES + 1024 * 1024
    events = int(upload.rate_limit.split("/")[0])
    assert -(-Settings.model_fields["health_import_max_bytes"].default // PIECE_BYTES) < events
    for path in (f"{UPLOAD_PATH}/1", f"{UPLOAD_PATH}/1/pieces/0"):
        assert next(route for route in routes if route.matches(path)) == upload, path
    names = [route.name for route in routes]
    assert names.index("health-import") < names.index("api")
    caddyfile = gateway.render()
    assert caddyfile.index("handle @health-import") < caddyfile.index("handle @api")
    block = (
        "\t@health-import {\n\t\tpath /v1/health/imports/*\n\t}\n"
        "\thandle @health-import {\n\t\trate_limit {\n\t\t\tzone health-import {\n"
        "\t\t\t\tkey {client_ip}\n\t\t\t\tevents 240\n\t\t\t\twindow 1m\n\t\t\t}\n\t\t}\n"
        "\t\trequest_body {\n\t\t\tmax_size 9MB\n\t\t}\n\t\treverse_proxy api:8000\n\t}\n"
    )
    assert block in caddyfile


@pytest.mark.parametrize(
    ("entry", "refusal"),
    [
        ("/v1/health/ingest", ("POST", "/v1/health/ingest")),
        ("POST /v1/health/ingest", ("POST", "/v1/health/ingest")),
        ("PUT /v1/health/imports/1/pieces/0", ("PUT", "/v1/health/imports/1/pieces/0")),
    ],
)
def test_an_entry_of_refuses_is_a_path_or_a_method_and_a_path(
    entry: str, refusal: tuple[str, str]
) -> None:
    assert gateway.refusal(entry) == refusal


@pytest.mark.parametrize(
    "entry",
    [
        "put /v1/health/imports/1/pieces/0",
        "PUT  /v1/health/imports/1/pieces/0",
        "GET /v1/health/imports/1",
        "DELETE /v1/health/imports/1",
        "PUT",
        "PUT v1/health/imports/1/pieces/0",
        "v1/health/ingest",
        "/v1/health/ingest x",
        "",
    ],
)
def test_an_entry_the_checks_cannot_read_fails_when_the_routes_are_loaded(
    entry: str, tmp_path: Path
) -> None:
    routes = tmp_path / "routes.toml"
    routes.write_text(
        "[[route]]\n"
        'name = "x"\npaths = ["/v1/*"]\nmax_body = "1KB"\nprobes = ["/v1/x"]\n'
        f"refuses = [{entry!r}]\n".replace("'", '"'),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="refuses: "):
        gateway.load(routes)


def test_sign_in_is_rate_limited_before_the_general_api_route_matches() -> None:
    names = [route.name for route in gateway.load().routes]
    assert names.index("account") < names.index("api")
    caddyfile = gateway.render()
    assert caddyfile.index("handle @account") < caddyfile.index("handle @api")


def test_the_acting_user_header_is_stripped_from_every_public_request() -> None:
    """ADR 0036: only the bot inside the compose network may send X-Acting-User."""
    caddyfile = gateway.render()
    site = caddyfile[caddyfile.index(":8080 {") :]
    assert site.index("request_header -X-Acting-User") < site.index("handle @")


def test_unknown_paths_fall_through_to_404_in_the_caddyfile() -> None:
    caddyfile = gateway.render()
    assert caddyfile.rstrip().endswith("handle {\n\t\trespond 404\n\t}\n}")
    assert "admin off" in caddyfile
    assert "metrics" not in caddyfile


@pytest.mark.parametrize(
    ("uri", "logged"),
    [
        (
            "/webhooks/strava?hub.mode=subscribe&hub.verify_token=s3cret&hub.challenge=x",
            "/webhooks/strava",
        ),
        ("/webhooks/strava/?hub.verify_token=s3cret", "/webhooks/strava/"),
        ("/webhooks/strava", "/webhooks/strava"),
        ("/v1/activities?limit=1", "/v1/activities?limit=1"),
    ],
)
def test_the_access_log_drops_the_webhook_query_string(uri: str, logged: str) -> None:
    """The same substitution Caddy's regexp log filter makes (RE2 and `re` agree on it)."""
    assert re.sub(gateway.WEBHOOK_QUERY_RE, r"\1", uri) == logged


def test_both_loggers_filter_the_query_and_the_api_key() -> None:
    caddyfile = gateway.render()
    assert caddyfile.count(f"request>uri regexp {gateway.WEBHOOK_QUERY_RE} $1") == 2
    assert caddyfile.count("request>headers>X-Api-Key delete") == 2
    assert "log default {" in caddyfile
