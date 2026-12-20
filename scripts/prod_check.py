"""`make prod-check` (P7.1): prove compose.prod.yml is safe to expose, with dummy secrets.

1. The committed gateway Caddyfile matches deploy/gateway/routes.toml.
2. The rendered compose config: Postgres and Redis publish nothing and sit on an internal network;
   only the gateway publishes a port, on 127.0.0.1; every long-running service restarts and has a
   memory limit.
3. A missing secret stops compose before anything starts, and the app itself exits with a message
   that names the variable.
4. The stack starts (own project name and port), then a curl matrix built from routes.toml: every
   probe of every allowlisted route is forwarded, every path a route refuses answers its method
   with a made-up token with 401, everything else is 404; body limit, auth rate limit and
   security headers hold, and the gateway strips X-Acting-User.
5. The upload of an Apple Health export (P9.3) through the gateway: CORS answers the web's origin
   on the upload's paths alone; a made-up export goes up in pieces, one of which breaks off
   halfway and is sent again, one is sent twice, one at a wrong offset and one of 10 MB; the
   worker reads the file the API wrote to `done`, so both see the one volume, owned by `app` with
   mode 700, and the file is gone afterwards.
6. The gateway's logs (access and error) never show the webhook query string (Strava's
   hub.verify_token), an X-API-Key value, the Authorization value of Hevy's webhook, a token
   sent to the ingest of health samples or the token of an import's upload.

    uv run python scripts/prod_check.py [--keep]
"""

import argparse
import base64
import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from render_gateway import CADDYFILE, Gateway, load, render
from tests.support.health_export import MadeUp

ROOT = Path(__file__).resolve().parents[1]
DUMMY_ENV = ROOT / "deploy" / "prod-check.env"
# A labelled dummy Fernet key, built here so no key-shaped string sits in the repo.
DUMMY_FERNET_KEY = base64.urlsafe_b64encode(b"dev-only-fernet-key-not-for-use!").decode()


def _env_file() -> Path:
    # The backup service bind-mounts an existing directory; never the real iCloud folder here.
    backups = Path(tempfile.mkdtemp(prefix="prodcheck-backups-"))
    backups.chmod(0o777)  # written by the backup image's postgres user on Linux
    text = DUMMY_ENV.read_text(encoding="utf-8") + f"TOKEN_ENCRYPTION_KEY={DUMMY_FERNET_KEY}\n"
    text += f"BACKUP_HOST_DIR={backups}\n"
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as handle:
        handle.write(text)
    return Path(handle.name)


ENV_FILE = _env_file()
PROJECT = "trainsync-prodcheck"
# The uploads of Apple Health exports (P9.3): the one mount of the worker it writes.
IMPORTS_FOLDER = "/var/lib/trainsync/imports"
BASE = "http://127.0.0.1:18080"
LONG_RUNNING = ("postgres", "redis", "api", "worker", "bot", "gateway", "backup")
# Sent as Hevy sends its webhook secret (P9.15): `Authorization: Bearer <secret>`.
HEVY_LOG_CANARY = "prodcheck-hevy-log-canary"
# Sent to the paths a route refuses, as a Shortcut sends its health token (P9.2).
HEALTH_LOG_CANARY = "prodcheck-health-log-canary"
# The upload of an import (P9.3): a made-up export, in pieces far below the API's 8 MiB so that
# it needs several; the owner signs in with a labelled check-only password.
IMPORTS = "/v1/me/apple-health/imports"
IMPORT_PIECE = 48 * 1024
OWNER_PASSWORD = "prodcheck-owner-password"  # noqa: S105  (labelled, check-only, 127.0.0.1)
TOO_LARGE_PIECE = 10_000_000
# The tokens of the check's own upload: no log may hold them either.
UPLOAD_TOKENS: list[str] = []


def fail(message: str) -> None:
    print(f"prod-check: FAILED: {message}", file=sys.stderr)
    raise SystemExit(1)


def compose(
    *args: str, env_file: Path = ENV_FILE, check: bool = True, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    command = ["docker", "compose", "--env-file", str(env_file), "-p", PROJECT]
    command += ["-f", str(ROOT / "compose.prod.yml"), *args]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, input=stdin)
    if check and result.returncode != 0:
        fail(f"{' '.join(args)}: {result.stderr.strip()[-2000:]}")
    return result


def request(
    path: str,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str]]:
    req = urllib.request.Request(  # noqa: S310  (local URL)
        BASE + path, method=method, data=body, headers=headers or {}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:  # noqa: S310  (local URL)
            return response.status, dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def check_config() -> None:
    if CADDYFILE.read_text(encoding="utf-8") != render():
        fail("deploy/gateway/Caddyfile is stale: uv run python scripts/render_gateway.py")
    config = json.loads(compose("config", "--format", "json").stdout)
    services = config["services"]
    for name in ("postgres", "redis"):
        if services[name].get("ports"):
            fail(f"{name} publishes a port")
        if set(services[name]["networks"]) != {"backend"}:
            fail(f"{name} must only be on the internal backend network")
    if not config["networks"]["backend"].get("internal"):
        fail("the backend network must be internal")
    published = {name: s["ports"] for name, s in services.items() if s.get("ports")}
    if set(published) != {"gateway"}:
        fail(f"only the gateway may publish a port, got {sorted(published)}")
    if any(p.get("host_ip") != "127.0.0.1" for p in published["gateway"]):
        fail("the gateway must only listen on 127.0.0.1")
    for name in LONG_RUNNING:
        if services[name].get("restart") != "unless-stopped":
            fail(f"{name} must restart unless-stopped")
        if not services[name].get("mem_limit"):
            fail(f"{name} has no memory limit")
    worker_mounts = services["worker"].get("volumes", [])
    read_only = [v for v in worker_mounts if v.get("target") != IMPORTS_FOLDER]
    if not any(v.get("target") == "/backups" for v in read_only) or not all(
        v.get("read_only") for v in read_only
    ):
        fail("the worker must see the backup folder at /backups, read-only (P7.8 alerts)")
    print(
        "  config: private Postgres/Redis, gateway on 127.0.0.1 only, restarts, memory limits,"
        " read-only backup folder in the worker"
    )


def check_missing_secret() -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as handle:
        handle.write(
            "\n".join(line for line in lines if not line.startswith("TOKEN_ENCRYPTION_KEY"))
        )
    result = compose("config", env_file=Path(handle.name), check=False)
    Path(handle.name).unlink()
    if result.returncode == 0 or "set TOKEN_ENCRYPTION_KEY in .env.prod" not in result.stderr:
        fail(f"compose started without TOKEN_ENCRYPTION_KEY: {result.stderr.strip()}")
    script = (
        "unset TOKEN_ENCRYPTION_KEY; "
        "exec uvicorn trainsync.entrypoints.api.app:create_app --factory"
    )
    result = compose("run", "--rm", "--no-deps", "api", "sh", "-c", script, check=False)
    output = result.stdout + result.stderr
    if result.returncode == 0 or "TOKEN_ENCRYPTION_KEY (missing)" not in output:
        fail(f"the api did not exit with a clear message: {output.strip()[-1500:]}")
    print("  missing secret: compose refuses, the app exits naming TOKEN_ENCRYPTION_KEY")


def wait_ready() -> None:
    for _ in range(60):
        try:
            if request("/health/ready")[0] == 200:
                return
        except OSError:
            pass
        time.sleep(2)
    fail("the gateway never answered /health/ready")


def check_routes() -> None:
    gateway = load()
    forwarded, probes = 0, 0
    for route in gateway.routes:
        if route.when_env:
            continue  # off unless set; its probes are in the blocked list
        forwarded += 1
        for probe in route.probes:
            status, _ = request(probe)
            if status == 404:
                fail(f"{route.name}: {probe} is not forwarded")
            probes += 1
    refused = check_refusals(gateway)
    for path in gateway.blocked_probes:
        status, _ = request(path)
        if status != 404:
            fail(f"{path} must be 404 through the gateway, got {status}")
    print(
        f"  routes: {forwarded} forwarded ({probes} probes),"
        f" {refused} asked with a made-up token (401),"
        f" {len(gateway.blocked_probes)} blocked (404)"
    )

    status, headers = request("/health/live")
    lowered = {k.lower(): v for k, v in headers.items()}
    if status != 200 or lowered.get("x-content-type-options") != "nosniff" or "server" in lowered:
        fail(f"security headers missing on /health/live: {headers}")
    status, _ = request("/webhooks/strava", "POST", b"x" * 100_000)
    if status != 413:
        fail(f"a 100 KB webhook body must be 413, got {status}")
    opener = urllib.request.build_opener(NoRedirect)
    statuses = []
    for _ in range(25):
        try:
            statuses.append(opener.open(BASE + "/auth/strava/login", timeout=10).status)
        except urllib.error.HTTPError as exc:
            statuses.append(exc.code)
    if 429 not in statuses:
        fail(f"25 quick /auth requests were never rate limited: {sorted(set(statuses))}")
    print("  headers, 64 KB webhook body limit and the /auth rate limit hold")
    check_acting_user_stripped()


def check_refusals(gateway: Gateway) -> int:
    """How many paths were asked; each must answer its method with a made-up token with 401 and
    nothing else."""
    asked = [
        (entry, refusal)
        for route in gateway.routes
        if not route.when_env
        for entry, refusal in zip(route.refuses, route.refusals(), strict=True)
    ]
    for entry, (method, path) in asked:
        status, _ = request(path, method, b"{}", _bearer(HEALTH_LOG_CANARY))
        if status != 401:
            fail(f"{entry} must answer a made-up token with 401, got {status}")
    return len(asked)


def check_import_cors() -> None:
    """P9.3, ADR 0011's update: a preflight of the web's origin is allowed on the upload's paths;
    one of another origin, or to another path, gets no `Access-Control-Allow-Origin`."""
    origin = _dummy("DASHBOARD_PUBLIC_URL")
    piece = "/v1/health/imports/1/pieces/0"
    asked = (
        (piece, origin, origin),
        (piece, "https://evil.example", None),
        ("/v1/sync/status", origin, None),
    )
    for path, sender, allowed in asked:
        headers = {
            "Origin": sender,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "authorization,content-type",
        }
        _, answer = request(path, "OPTIONS", headers=headers)
        found = {k.lower(): v for k, v in answer.items()}.get("access-control-allow-origin")
        if found != allowed:
            fail(f"a preflight of {sender} to {path} allowed {found!r}, expected {allowed!r}")
    print("  CORS: the web's origin on the upload's paths alone")


def check_import_upload() -> None:
    """P9.3 through the gateway, as a browser sends it: the open with the owner's key, the pieces
    with the import's token alone. The worker reads what the API wrote: one volume for both."""
    for service in ("api", "worker"):
        found = compose("exec", "-T", service, "stat", "-c", "%U %a", IMPORTS_FOLDER).stdout
        if found.strip() != "app 700":
            fail(f"{IMPORTS_FOLDER} in {service} must be app 700, got {found.strip()!r}")
    cli = ("python", "-m", "trainsync.entrypoints.cli", "owner", "set-password", "--stdin")
    compose("exec", "-T", "api", *cli, stdin=OWNER_PASSWORD + "\n")
    with tempfile.TemporaryDirectory(prefix="prodcheck-export-") as folder:
        export = MadeUp(3_000).write(Path(folder) / "export.zip").read_bytes()
    key = {"X-API-Key": _dummy("API_KEYS")}
    with httpx.Client(base_url=BASE, timeout=60) as client:
        opened = _json(client.post(IMPORTS, headers=key, json={"size": len(export)}), 201)
        UPLOAD_TOKENS.append(opened["authorization"].removeprefix("Bearer "))
        upload = urlsplit(opened["upload_url"]).path
        sender = _Upload(client, upload, opened["authorization"], opened["id"])
        _send_with_faults(sender, export)
        state = _read_to_end(client, f"{IMPORTS}/{opened['id']}", key)
    samples = sum(kind["inserted"] for kind in state["counts"]["samples"].values())
    days = sum(kind["days"] for kind in state["counts"]["totals"].values())
    if (state["read"], state["error"]) != (len(export), None) or not samples or not days:
        fail(f"the import read no whole file: {state}")
    left = compose("exec", "-T", "api", "ls", "-A", IMPORTS_FOLDER).stdout.split()
    if left:
        fail(f"{len(left)} entries left in {IMPORTS_FOLDER} after the import ended")
    print(
        f"  upload: {len(export):,} bytes in pieces through the gateway, one broken off and sent"
        f" again, one twice, one at a wrong offset, 10 MB refused; read by the worker"
        f" ({samples} samples, {days} days), the file gone; {IMPORTS_FOLDER} app 700 in both"
    )


class _Upload:
    """The pieces of one import, sent as the web's page sends them."""

    def __init__(self, client: httpx.Client, path: str, authorization: str, import_id: int):
        self.client, self.path, self.import_id = client, path, import_id
        self.headers = {"Authorization": authorization, "Content-Type": "application/octet-stream"}

    def put(self, offset: int, piece: bytes) -> httpx.Response:
        return self.client.put(f"{self.path}/pieces/{offset}", content=piece, headers=self.headers)

    def received(self) -> int:
        return int(_json(self.client.get(self.path, headers=self.headers), 200)["received"])

    def size_on_disk(self) -> int:
        file = f"{IMPORTS_FOLDER}/{self.import_id}/upload.zip"
        return int(compose("exec", "-T", "api", "stat", "-c", "%s", file).stdout)

    def break_off(self, offset: int, piece: bytes) -> None:
        """The head of a piece and half its body, then the connection closes, as a browser's
        when the network drops: the half reaches the API's file, is not counted and is cut away."""
        address = urlsplit(BASE)
        host, port = address.hostname or "127.0.0.1", address.port or 80
        head = (
            f"PUT {self.path}/pieces/{offset} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            f"Authorization: {self.headers['Authorization']}\r\n"
            f"Content-Length: {len(piece)}\r\n\r\n"
        )
        half = len(piece) // 2
        with socket.create_connection((host, port), timeout=10) as connection:
            connection.sendall(head.encode() + piece[:half])
            _until(lambda: self.size_on_disk() == offset + half, "the half piece on the disk")
        _until(lambda: self.size_on_disk() == offset, "the half piece cut away")


def _send_with_faults(upload: _Upload, export: bytes) -> None:
    def piece(at: int) -> bytes:
        return export[at : at + IMPORT_PIECE]

    first, second, third = 0, IMPORT_PIECE, 2 * IMPORT_PIECE
    _expect(upload.put(first, piece(first)), 200, second)
    upload.break_off(second, piece(second))
    if upload.received() != second:
        fail("a piece that broke off was counted")
    _expect(upload.put(second, piece(second)), 200, third)  # the same piece again, whole
    _expect(upload.put(second, piece(second)), 200, third)  # and twice: nothing changes
    wrong = upload.put(third + 1, piece(third + 1))
    if wrong.status_code != 409 or wrong.json().get("received") != third:
        fail(f"a piece at a wrong offset: {wrong.status_code} {wrong.text[:300]}")
    large = upload.put(third, b"\0" * TOO_LARGE_PIECE)
    if large.status_code != 413 or upload.received() != third:
        fail(f"10 MB in one piece: {large.status_code} {large.text[:300]}")
    at, answer = third, {}
    while at < len(export):
        answer = _expect(upload.put(at, piece(at)), 200, min(at + IMPORT_PIECE, len(export)))
        at += IMPORT_PIECE
    if answer.get("state") != "queued":
        fail(f"the last piece did not queue the read: {answer}")


def _read_to_end(client: httpx.Client, path: str, key: dict[str, str]) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for _ in range(90):
        state = _json(client.get(path, headers=key), 200)
        if state["state"] in ("done", "failed"):
            return state
        time.sleep(2)
    fail(f"the worker did not read the upload: {state}")
    return state


def _expect(response: httpx.Response, status: int, received: int) -> dict[str, Any]:
    answer = _json(response, status)
    if answer.get("received") != received:
        fail(f"{response.request.url.path}: received {answer.get('received')}, not {received}")
    return answer


def _json(response: httpx.Response, status: int) -> dict[str, Any]:
    if response.status_code != status:
        fail(
            f"{response.request.method} {response.request.url.path}: {response.status_code}"
            f" {response.text[:300]}"
        )
    answer: dict[str, Any] = response.json()
    return answer


def _until(condition: Any, what: str) -> None:
    for _ in range(50):
        if condition():
            return
        time.sleep(0.2)
    fail(f"never saw {what}")


def check_acting_user_stripped() -> None:
    """A tooling key (not a service key) with X-Acting-User is a 403 at the API (ADR 0036). Through
    the gateway the header is gone, so the same call is anything but that 403."""
    headers = {"X-API-Key": _dummy("API_KEYS"), "X-Acting-User": "1"}
    status, _ = request("/v1/sync/status", headers=headers)
    if status == 403:
        fail("X-Acting-User reached the API through the gateway")
    print(f"  X-Acting-User is stripped by the gateway ({status} without it)")


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _dummy(key: str) -> str:
    for line in DUMMY_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    fail(f"{key} missing from {DUMMY_ENV.name}")
    return ""


def check_logs() -> None:
    token = _dummy("STRAVA_WEBHOOK_VERIFY_TOKEN")
    api_key = "prodcheck-log-canary-key"
    query = f"hub.mode=subscribe&hub.verify_token={token}&hub.challenge=prodcheck-challenge"
    status, _ = request(f"/webhooks/strava?{query}")
    if status != 200:
        fail(f"the webhook handshake through the gateway must be 200, got {status}")
    request("/v1/sync/status", headers={"X-API-Key": api_key})  # 401: only the log matters
    # Hevy's webhook secret travels in `Authorization` (P9.15). The API answers 404 here (Hevy is
    # off in deploy/prod-check.env); the gateway has logged the request by then.
    hevy = _bearer(HEVY_LOG_CANARY)
    request("/webhooks/hevy", "POST", b'{"workoutId": "prodcheck"}', hevy)
    # A health token and an import's token travel the same way (P9.2, P9.3): `check_refusals`
    # has sent the canary to both, and `check_import_upload` the upload's own token.
    time.sleep(1)
    logs = compose("logs", "--no-color", "gateway").stdout
    for path in (
        "/webhooks/strava",
        "/webhooks/hevy",
        "/v1/health/ingest",
        "/v1/health/imports/1/pieces/0",
    ):
        if f'"uri":"{path}"' not in logs:
            fail(f"no access log line for {path}: is the gateway logging?")
    canaries = (api_key, HEVY_LOG_CANARY, HEALTH_LOG_CANARY, *UPLOAD_TOKENS)
    for secret in (token, "hub.verify_token", "prodcheck-challenge", *canaries):
        if secret in logs:
            fail(f"the gateway log contains {secret!r}")
    print(
        "  gateway logs: no webhook query string, no API key, no Hevy secret, no health token,"
        " no token of an upload"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="leave the stack running")
    args = parser.parse_args()
    print("prod-check: config")
    check_config()
    try:
        print("prod-check: build")
        compose("build")
        check_missing_secret()
        print("prod-check: start")
        compose("--profile", "migrate", "run", "--rm", "migrate")
        compose("up", "-d")
        wait_ready()
        check_routes()
        check_import_cors()
        check_import_upload()
        check_logs()
    finally:
        if not args.keep:
            compose("--profile", "migrate", "down", "-v", "--remove-orphans", check=False)
    print("prod-check: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
