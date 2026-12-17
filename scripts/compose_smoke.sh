#!/usr/bin/env bash
# Bring the compose stack up, prove it is healthy, that the OAuth flow stores an athlete with
# encrypted tokens and that the commands of the Apple Health guide work, then tear it down again
# (always, even on failure).
#
# Host ports: API_HOST_PORT (8000), WEB_HOST_PORT (3000), FAKE_STRAVA_HOST_PORT (8001),
# FAKE_HEVY_HOST_PORT (8002), WORKER_METRICS_HOST_PORT (9100) and BOT_METRICS_HOST_PORT (9101)
# default to the stack's usual ports; set them to run beside another stack that holds those.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=${COMPOSE_PROJECT_NAME:-trainsync-smoke}
# The smoke test talks to postgres/redis through `docker compose exec`, so their host ports only
# need to be free, not standard.
export POSTGRES_HOST_PORT=${POSTGRES_HOST_PORT:-15432} REDIS_HOST_PORT=${REDIS_HOST_PORT:-16379}
# docker-compose.yml builds the OAuth redirect and the web's public address from these too.
export API_HOST_PORT=${API_HOST_PORT:-8000} WEB_HOST_PORT=${WEB_HOST_PORT:-3000}
export FAKE_STRAVA_HOST_PORT=${FAKE_STRAVA_HOST_PORT:-8001}
export FAKE_HEVY_HOST_PORT=${FAKE_HEVY_HOST_PORT:-8002}
export WORKER_METRICS_HOST_PORT=${WORKER_METRICS_HOST_PORT:-9100}
export BOT_METRICS_HOST_PORT=${BOT_METRICS_HOST_PORT:-9101}
API=${API:-http://localhost:$API_HOST_PORT}
WEB=${WEB:-http://localhost:$WEB_HOST_PORT}
# An empty env file: the run uses the compose dev defaults whatever your .env overrides.
compose() { docker compose --env-file /dev/null -p "$PROJECT" "$@"; }

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "smoke: FAILED, recent logs:" >&2
    compose logs --tail=50 api worker migrate fake-strava fake-hevy web >&2 || true
  fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

fail() { echo "smoke: $*" >&2; exit 1; }
sql() { compose exec -T postgres psql -U trainsync -d trainsync -tAc "$1"; }
# The compose dev defaults (docker-compose.yml): the owner tooling key and the owner's email.
KEY=dev-key-1
OWNER=owner@example.com
# With the two characters that JSON escapes: the guide's login has to send them too.
OWNER_PASSWORD='dev-smoke-"owner"\password'

echo "smoke: starting stack"
compose up -d --build --wait --wait-timeout 180

echo "smoke: readiness"
ready=$(curl -fsS "$API/health/ready") || fail "/health/ready not 200"
echo "  $ready"

echo "smoke: fake hevy"
# From the worker, at its HEVY_API_BASE_URL: the address the Hevy client will call (P9.11).
hevy_status() {
  compose exec -T worker python -c '
import os, sys, urllib.error, urllib.request
url = os.environ["HEVY_API_BASE_URL"] + "/v1/user/info"
request = urllib.request.Request(url, headers={"api-key": sys.argv[1]})
try:
    print(urllib.request.urlopen(request, timeout=5).status)
except urllib.error.HTTPError as exc:
    print(exc.code)
' "$1"
}
code=$(hevy_status fake-hevy-key-1) || fail "fake hevy not reachable from the worker"
[ "$code" = "200" ] || fail "fake hevy with a seeded key: $code"
code=$(hevy_status not-a-hevy-key) || fail "fake hevy not reachable from the worker"
[ "$code" = "401" ] || fail "fake hevy with an unknown key: $code"
echo "  seeded key 200, unknown key 401"

echo "smoke: owner account"
printf '%s\n' "$OWNER_PASSWORD" \
  | compose exec -T api python -m trainsync.entrypoints.cli owner set-password --stdin >/dev/null \
  || fail "owner set-password failed"

echo "smoke: oauth flow"
authorize=$(curl -sS -o /dev/null -w '%{redirect_url}' -H "X-API-Key: $KEY" "$API/auth/strava/login")
case "$authorize" in "http://localhost:$FAKE_STRAVA_HOST_PORT"/oauth/authorize\?*) ;; *) fail "unexpected login redirect: $authorize";; esac
callback=$(curl -sS -o /dev/null -w '%{redirect_url}' "$authorize")
case "$callback" in "$API"/auth/strava/callback\?*) ;; *) fail "unexpected authorize redirect: $callback";; esac
body=$(curl -fsS "$callback") || fail "callback failed"
echo "  $body"
case "$body" in *'"backfill":"queued"'*) ;; *) fail "callback did not queue a backfill";; esac

echo "smoke: database"
athletes=$(sql "select count(*) from athletes a join users u on u.id = a.user_id where a.active and u.role = 'owner'")
[ "$athletes" = "1" ] || fail "expected 1 active athlete of the owner, got $athletes"
# Fernet tokens are url-safe base64 starting with version byte 0x80 -> 'gAAAAA'.
encrypted=$(sql "select count(*) from oauth_tokens where convert_from(access_token_enc, 'UTF8') like 'gAAAAA%' and convert_from(refresh_token_enc, 'UTF8') like 'gAAAAA%'")
[ "$encrypted" = "1" ] || fail "tokens are not stored as Fernet ciphertext"

echo "smoke: web dashboard"
web_dir=$(mktemp -d)
jar="$web_dir/cookies"
code=$(curl -sS -o /dev/null -w '%{http_code} %{redirect_url}' "$WEB/")
case "$code" in "307 $WEB/login"*) ;; *) fail "web / without a session: $code";; esac
code=$(curl -sS -o /dev/null -w '%{http_code}' "$WEB/api/ts/v1/sync/status")
[ "$code" = "401" ] || fail "BFF without a session: $code"
code=$(curl -sS -o /dev/null -w '%{http_code}' -d email=$OWNER -d password=wrong "$WEB/api/auth/login")
[ "$code" = "401" ] || fail "wrong password: $code"
code=$(curl -sS -o /dev/null -w '%{http_code}' -c "$jar" -d email=$OWNER -d "password=$OWNER_PASSWORD" "$WEB/api/auth/login")
[ "$code" = "303" ] || fail "right password: $code"
summary=$(curl -fsS -b "$jar" "$WEB/api/ts/v1/stats/summary") || fail "BFF summary failed"
case "$summary" in *'"totals"'*) ;; *) fail "unexpected BFF summary: $summary";; esac
case "$summary" in *dev-key-1*) fail "BFF response contains the API key";; esac
grep -q "^#HttpOnly_.*ts_session" "$jar" || fail "the session cookie must be httpOnly"
code=$(curl -sS -o /dev/null -w '%{http_code}' -b "$jar" -X POST "$WEB/api/ts/v1/sync/status")
[ "$code" = "405" ] || fail "BFF POST: $code"
# Writes: the login sets a readable ts_csrf cookie; without it, or from another origin, 403.
csrf=$(awk '$6 == "ts_csrf" { print $7 }' "$jar")
[ -n "$csrf" ] || fail "login did not set a ts_csrf cookie"
grep -q '^#HttpOnly_.*ts_csrf' "$jar" && fail "ts_csrf must be readable by the page (not httpOnly)"
write() {
  curl -sS -o /dev/null -w '%{http_code}' -b "$jar" -X POST -d '{}' "$@" \
    "$WEB/api/ts/v1/training/workouts"
}
json='Content-Type: application/json'
code=$(write -H "$json" -H "Origin: $WEB")
[ "$code" = "403" ] || fail "BFF write without a CSRF token: $code"
code=$(write -H "$json" -H "Origin: http://evil.example" -H "X-CSRF-Token: $csrf")
[ "$code" = "403" ] || fail "BFF write from another origin: $code"
code=$(write -H 'Content-Type: text/plain' -H "Origin: $WEB" -H "X-CSRF-Token: $csrf")
[ "$code" = "415" ] || fail "BFF write with a non-JSON body: $code"
rm -rf "$web_dir"
echo "  login gate, BFF, CSRF and session isolation OK"

echo "smoke: apple health guide"
# The commands of docs/apple-health-shortcut.md (P9.2), cut out of it and run as a reader pastes
# them, so that the guide cannot drift from what works.
guide_block() {
  local block
  block=$(sed -n "/<!-- cut: $1 -->/,/<!-- \/cut -->/p" docs/apple-health-shortcut.md \
    | sed -e '/<!--/d' -e '/```/d')
  [ -n "$block" ] || fail "the guide has no block $1"
  printf '%s\n' "$block"
}
# guide BLOCK [NAME=value ...]: the variables are what the guide has the reader type before.
guide() {
  local block
  block=$(guide_block "$1")
  shift
  env TS_URL="$API" "$@" bash -c "$block"
}
# The header value in the answer to a new token. No token is printed, also not in a failure.
made() {
  local value
  case "$1" in "{\"url\":\"$API/v1/health/ingest\","*) ;; *) fail "the guide made no health token";; esac
  value=$(sed -n 's/.*"authorization":"\(Bearer [^"]*\)".*/\1/p' <<<"$1")
  [ -n "$value" ] || fail "the answer holds no header value"
  printf '%s' "$value"
}
# expect WHAT ANSWER STATUS [TEXT]: the answer ends with the status and holds the text.
expect() {
  case "$2" in *"${4:-}"*$'\n'"$3") ;; *) fail "$1: $2";; esac
}
answer=$(guide login-token TS_EMAIL="$OWNER" TS_PASSWORD="$OWNER_PASSWORD")
replaced=$(made "$answer")
answer=$(guide owner-token TS_KEY="$KEY")
health=$(made "$answer")
expect "a replaced health token" "$(guide check-token TS_HEALTH="$replaced")" 401
expect "the check of a token" "$(guide check-token TS_HEALTH="$health")" 200 '"code":"no_samples"'
expect "the example" "$(guide send TS_HEALTH="$health")" 200 '"inserted":2,"updated":0,"duplicate":0,'
expect "the example again" "$(guide send TS_HEALTH="$health")" 200 '"inserted":0,"updated":0,"duplicate":2,'
expect "a made-up health token" "$(guide send TS_HEALTH="Bearer smoke-not-a-health-token")" 401
samples=$(sql "select count(*) from body_measurements m join users u on u.id = m.user_id where m.source = 'apple_health' and u.role = 'owner'")
[ "$samples" = "2" ] || fail "expected the 2 samples of the guide's example, got $samples"
# The JSON example holds the same two samples and a total of steps.
json_example=$(guide_block json)
answer=$(curl -sS -w '\n%{http_code}' -H "Authorization: $health" -H 'Content-Type: application/json' \
  -d "$json_example" "$API/v1/health/ingest")
expect "the JSON example" "$answer" 200 '"inserted":1,"updated":0,"duplicate":2,'
steps=$(sql "select value from daily_totals where kind = 'steps' and date = '2026-10-18'")
[ "$steps" = "8214.00" ] || fail "expected 8214 steps of the JSON example, got $steps"
# Removing the token, as the guide says: the same command with DELETE.
remove=$(guide_block owner-token)
env TS_URL="$API" TS_KEY="$KEY" bash -c "${remove/-X POST/-X DELETE}" >/dev/null
tokens=$(sql "select count(*) from health_ingest_tokens")
[ "$tokens" = "0" ] || fail "expected no health token after its removal, got $tokens"
echo "  token by login and by key, the example twice, a made-up and a replaced token refused, the token removed"

echo "smoke: dev-default warning"
# The stack runs with ENV=prod on the DEV-ONLY defaults, so every process must say so.
# Logs are read in full first: `grep -q` would stop early and break the pipe under pipefail.
for service in api worker bot; do
  logs=$(compose logs "$service")
  grep -q dev_default_secrets_in_prod <<<"$logs" \
    || fail "$service did not warn about dev-default secrets"
done
logs=$(compose logs web)
grep -q "DEV-ONLY docker-compose defaults" <<<"$logs" || fail "web did not warn about dev-default secrets"
echo "  api, worker, bot and web warn"

echo "smoke: OK"
