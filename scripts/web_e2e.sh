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
# An empty env file: the run uses the compose dev defaults whatever your .env overrides.
compose() { docker compose --env-file /dev/null -p "$PROJECT" "$@"; }

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "e2e: FAILED, recent logs:" >&2
    compose logs --tail=50 api worker web fake-strava fake-hevy >&2 || true
  fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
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

echo "e2e: running Playwright"
(cd web && pnpm exec playwright test)
echo "e2e: OK"
