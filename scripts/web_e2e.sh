#!/usr/bin/env bash
# Start the compose stack (with `web`), run the Playwright e2e suite in web/e2e against it, and tear
# the stack down again (always, even on failure). Screenshots land in docs/img/.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=${COMPOSE_PROJECT_NAME:-trainsync-e2e}
export POSTGRES_HOST_PORT=${POSTGRES_HOST_PORT:-15432} REDIS_HOST_PORT=${REDIS_HOST_PORT:-16379}
# The e2e logs manually created foods only: no Open Food Facts calls from the stack.
export OPENFOODFACTS_ENABLED=false
# The Hevy spec (P9.18) connects to fake-hevy, the stack's Hevy: nothing reaches the real Hevy.
export HEVY_ENABLED=true
# P9.20: the browser sends an import's pieces straight to the API, whose CORS answers the web's
# origin alone. It is the compose default (localhost:3000) in CI; a stack on other host ports moves it
# with the web, as WEB_PUBLIC_URL does.
export DASHBOARD_PUBLIC_URL=${DASHBOARD_PUBLIC_URL:-http://localhost:${WEB_HOST_PORT:-3000}}
# An empty env file: the run uses the compose dev defaults whatever your .env overrides.
compose() { docker compose --env-file /dev/null -p "$PROJECT" "$@"; }

# The made-up Health export of the import's specs (P9.20), removed with the stack.
export_dir=""
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "e2e: FAILED, recent logs:" >&2
    compose logs --tail=50 api worker web fake-strava fake-hevy >&2 || true
  fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  if [ -n "$export_dir" ]; then rm -rf "$export_dir"; fi
  exit "$status"
}
trap cleanup EXIT

echo "e2e: installing web dependencies and the Playwright browser"
# PLAYWRIGHT_INSTALL_ARGS is zero or more flags (CI: --with-deps), so it is split on purpose.
# shellcheck disable=SC2086
(cd web && pnpm install --frozen-lockfile && pnpm exec playwright install ${PLAYWRIGHT_INSTALL_ARGS:-} chromium)

echo "e2e: starting stack"
compose up -d --build --wait --wait-timeout 300

echo "e2e: owner account"
# The compose dev defaults: OWNER_EMAIL=owner@example.com; the tests sign in with this password.
export E2E_EMAIL=owner@example.com E2E_PASSWORD=dev-e2e-owner-password
printf '%s\n' "$E2E_PASSWORD" \
  | compose exec -T api python -m trainsync.entrypoints.cli owner set-password --stdin >/dev/null

echo "e2e: two made-up users, each with a proposal of the weekly review"
# P9.21: the weekly review runs from its cron on Sunday evenings alone, so the e2e queues it. Each
# user (the proposals spec's, the screenshot test's) gets, through the API, one active program of one
# day with three accessories of three muscles at two sets each; the review of the last Sunday proposes
# one set more for each muscle (`volume_rebalance`): three changes, none of them atomic.
export E2E_REVIEW_EMAIL=e2e-review@example.com E2E_REVIEW_SHOTS_EMAIL=e2e-review-shots@example.com \
  E2E_REVIEW_PASSWORD=dev-e2e-review-password
compose exec -T -e "E2E_REVIEW_EMAIL=$E2E_REVIEW_EMAIL" -e "E2E_REVIEW_SHOTS_EMAIL=$E2E_REVIEW_SHOTS_EMAIL" \
  -e "E2E_REVIEW_PASSWORD=$E2E_REVIEW_PASSWORD" worker python - <<'PY'
# seed: weekly review
import asyncio
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from arq import create_pool
from arq.connections import RedisSettings

from trainsync.core.jobs import ArqJobQueue

ZONE = "Europe/Berlin"
PASSWORD = os.environ["E2E_REVIEW_PASSWORD"]
EMAILS = (os.environ["E2E_REVIEW_EMAIL"], os.environ["E2E_REVIEW_SHOTS_EMAIL"])
OWNER_KEY = {"X-API-Key": os.environ.get("API_KEYS", "dev-key-1").split(",")[0]}
# Shoulders, biceps, triceps: exercises without a compound movement pattern (`Role.ACCESSORY`).
ACCESSORIES = ("lateral-raise", "dumbbell-curl", "triceps-pushdown")


def ok(response: httpx.Response) -> dict:
    if response.is_error:
        raise SystemExit(f"{response.request.method} {response.request.url.path} -> {response.status_code}")
    return response.json() if response.content else {}


def seed(http: httpx.Client, email: str) -> tuple[int, str]:
    invite = ok(http.post("/v1/admin/invites", json={"note": "e2e review"}, headers=OWNER_KEY))
    registered = {"email": email, "password": PASSWORD, "invite_code": invite["code"], "timezone": ZONE}
    ok(http.post("/v1/auth/register", json=registered))
    session = ok(http.post("/v1/auth/login", json={"email": email, "password": PASSWORD}))
    auth = {"Authorization": f"Bearer {session['token']}"}
    library = {e["slug"]: e["id"] for e in ok(http.get("/v1/training/exercises", headers=auth))["items"]}
    planned = [
        {"exercise_id": library[slug], "sets": 2, "rep_min": 10, "rep_max": 15, "rest_seconds": 60,
         "progression": "double", "start_weight_kg": None}
        for slug in ACCESSORIES
    ]
    program = {"name": "Review Accessories", "goal": "hypertrophy", "weeks": 8,
               "days": [{"name": "Arms and shoulders", "exercises": planned}]}
    created = ok(http.post("/v1/training/programs", json=program, headers=auth))
    ok(http.post(f"/v1/training/programs/{created['id']}/activate", headers=auth))
    return session["user"]["id"], session["token"]


async def queue(user_ids: list[int], sunday) -> None:
    pool = await create_pool(RedisSettings.from_dsn(os.environ["REDIS_URL"]))
    try:
        for user_id in user_ids:
            if not await ArqJobQueue(pool).enqueue_program_review(user_id, sunday):
                raise SystemExit(f"the review of user {user_id} was not queued")
    finally:
        await pool.aclose()


with httpx.Client(base_url="http://api:8000", timeout=30) as http:
    users = [seed(http, email) for email in EMAILS]
    today = datetime.now(ZoneInfo(ZONE)).date()
    asyncio.run(queue([user_id for user_id, _ in users], today - timedelta(days=(today.weekday() + 1) % 7)))
    deadline = time.monotonic() + 60
    for _, token in users:
        while True:
            waiting = ok(http.get("/v1/proposals", params={"status": "pending"},
                                  headers={"Authorization": f"Bearer {token}"}))["items"]
            if len(waiting) == 1 and len(waiting[0]["changes"]) == 3:
                break
            if time.monotonic() > deadline:
                raise SystemExit(f"no proposal with three changes after 60 s: {waiting}")
            time.sleep(1)
print("seeded")
PY

echo "e2e: a made-up Health export of three pieces"
# P9.20: the import's specs send it from the browser in pieces of 8,388,608 bytes (the API's
# PIECE_BYTES): three of them, so that a piece in the middle can break off. The api container makes
# it from tests/support/health_export.py, as scripts/compose_smoke.sh does: nobody's real export.
export_dir=$(mktemp -d)
export E2E_HEALTH_EXPORT="$export_dir/export.zip"
{
  cat tests/support/health_export.py
  printf '%s\n' 'import sys, tempfile' 'with tempfile.TemporaryDirectory() as folder:' \
    '    sys.stdout.buffer.write(MadeUp(600_000).write(Path(folder) / "export.zip").read_bytes())'
} | compose exec -T api python - >"$E2E_HEALTH_EXPORT"
size=$(wc -c <"$E2E_HEALTH_EXPORT" | tr -d ' ')
if [ "$size" -le 16777216 ] || [ "$size" -gt 25165824 ]; then
  echo "e2e: the made-up export is not three pieces: $size bytes" >&2
  exit 1
fi

echo "e2e: running Playwright"
(cd web && pnpm exec playwright test)
echo "e2e: OK"
