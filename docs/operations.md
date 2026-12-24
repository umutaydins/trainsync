# Operations — the production backend on the MacBook

How the real backend runs on the always-on MacBook (Phase 7): starting and stopping it, what
happens on a reboot, where the logs are, how to update it, and the manual checks only the owner
can perform.

## Overview

- The stack is `compose.prod.yml` (P7.1): Postgres, Redis, migrate (one-shot), api, worker, bot
  and the gateway. Only the gateway publishes a port, on `127.0.0.1:8080`, and it forwards only the
  routes in `deploy/gateway/routes.toml` (ADR 0022).
- Secrets live in `.env.prod` at the repo root (git-ignored, `chmod 600`; template
  `.env.prod.example`).
- `scripts/mac-prod.sh` is the one control script. It always runs
  `docker compose --env-file .env.prod -f compose.prod.yml …`.
- The LaunchAgent `com.trainsync.stack` (`deploy/macos/`) starts the stack at login; the
  containers' `restart: unless-stopped` keeps them running afterwards (ADR 0023).
- Tailscale Funnel makes the gateway public over HTTPS (P7.3).

## Start, stop, status

```
scripts/mac-prod.sh up                 # migrations (one-shot), then the stack in the background
scripts/mac-prod.sh status             # containers and health
scripts/mac-prod.sh logs [service]     # follow logs: api, worker, bot, gateway, postgres, redis
scripts/mac-prod.sh restart [service]  # restart everything, or one service
scripts/mac-prod.sh down               # stop (volumes, i.e. the data, are kept)
scripts/mac-prod.sh build              # build the images for the current tag
scripts/mac-prod.sh doctor             # is the Mac fit to serve? (also: make doctor)
scripts/mac-prod.sh install-agent      # start the stack at every login
scripts/mac-prod.sh uninstall-agent    # stop doing that (the running stack is untouched)
scripts/mac-prod.sh compose ARGS...    # any docker compose command (exec, run, ps, …) on the stack
scripts/mac-prod.sh tag                # the image tag all of the above use
```

Image tag: `TRAINSYNC_TAG` from the shell, else from `.env.prod`, else the tag the last
`make deploy` / `make rollback` started (`deploy-state`), else the tag of the running api
container, else the current git SHA (12 characters). Leave it empty in `.env.prod`. `make
backup-now`, `make restore-check` and every command in this document go through the same
lookup, so none of them needs `TRAINSYNC_TAG` in the shell (compose.prod.yml refuses to start
without a tag, which is why plain `docker compose --env-file .env.prod …` fails).

`doctor` checks, and prints the fix command for every failure (exit 1 if any fails):

| Check | Fix it prints |
| --- | --- |
| `.env.prod` present and private | `cp .env.prod.example .env.prod && chmod 600 .env.prod` |
| Docker is running | `open -a Docker` |
| Docker Desktop starts at login | Settings → General → "Start Docker Desktop when you sign in" |
| No system or disk sleep on power (`pmset -g custom`, AC) | `sudo pmset -c sleep 0 disksleep 0` |
| At least `MIN_FREE_GB` (10) GB free | `docker system prune` |
| Tailscale connected | `open -a Tailscale` / `tailscale up` |
| Funnel forwards to the gateway on `127.0.0.1:8080` | `scripts/funnel.sh on` |
| The stack answers `http://127.0.0.1:8080/health/ready` | `scripts/mac-prod.sh up` |
| LaunchAgent installed and loaded | `scripts/mac-prod.sh install-agent` |

Warnings (printed with a fix, but `doctor` still passes):

- FileVault on, or automatic login off: after an unplanned reboot nothing starts until someone
  logs in (see Reboot below).
- No backup in `BACKUP_DIR`, or the newest `trainsync-*.dump.age` is older than 36 h (P7.4).

Display sleep is fine (the screen may turn off). Closing the lid sleeps a MacBook regardless of
`pmset` unless an external display is attached: keep the lid open.

## Reboot

The LaunchAgent runs at login, so a reboot brings the stack back only once a user session exists:

- **FileVault on** (macOS default): after a reboot the Mac stops at the FileVault unlock screen.
  Planned restarts skip it with `sudo fdesetup authrestart` (unlocks once, then logs in
  automatically). After a power loss someone has to type the password; the uptime monitor
  (P7.8) alerts.
- **FileVault off + automatic login on**: the session, and with it Docker Desktop and the stack,
  comes back without anyone. This trades disk encryption at rest for unattended recovery; it is
  the owner's decision and is not made by any script here.

### Reboot test procedure

1. `scripts/mac-prod.sh doctor` — no FAIL lines.
2. Note the time: `date`.
3. Restart: Apple menu → Restart, or `sudo fdesetup authrestart` with FileVault on.
4. After login touch nothing for 5 minutes (Docker Desktop starts, the agent waits for it, then
   runs `scripts/mac-prod.sh up`).
5. Collect the evidence and paste it into the "Owner checks" table:
   ```
   date
   tail -n 20 ~/Library/Logs/trainsync/stack.log
   scripts/mac-prod.sh status
   curl -fsS http://127.0.0.1:8080/health/ready
   scripts/mac-prod.sh doctor
   ```
   `stack.log` must show `start-stack: Docker is up after …` and `start-stack: stack started`
   with a time after step 2; every service must be `running` / `healthy`.

## Logs

| What | Where |
| --- | --- |
| LaunchAgent (wait for Docker, `up` at login) | `~/Library/Logs/trainsync/stack.log` |
| Deploys and rollbacks, one line each (P7.5) | `~/Library/Logs/trainsync/deploys.log` |
| Containers (JSON lines, structlog) | `scripts/mac-prod.sh logs [service]` |
| Gateway access log (JSON) | `scripts/mac-prod.sh logs gateway` |
| Docker Desktop | `~/Library/Containers/com.docker.docker/Data/log/` |

`stack.log` is appended to on every login and is small; delete it whenever you like.

The gateway's access and error logs never carry the query string of `/webhooks/strava` (Strava's
subscription handshake sends `hub.verify_token` there) or the `X-API-Key` header: a Caddy log
filter rendered by `scripts/render_gateway.py`, checked by `make prod-check`. Nor do they carry
the `Authorization` value of `/webhooks/hevy` (Hevy's webhook secret, P9.15), of
`/v1/health/ingest` (a user's health token, P9.2) or of `/v1/health/imports/…` (the token of an
import's upload, P9.3): Caddy logs no
credentials unless `log_credentials` is set, which the Caddyfile does not; `make prod-check`
checks it with a canary value for each, and with the token of an upload it sends itself. Lines written
before that filter (deploys before 2026-10-19) may still hold the verify token: `docker compose
logs` keeps them until the gateway container is recreated, which the next deploy does; rotate
`STRAVA_WEBHOOK_VERIFY_TOKEN` (Rotating secrets) if those logs ever left the Mac.

## Deploy and rollback

Design: [ADR 0026](decisions/0026-manual-make-deploy-instead-of-a-self-hosted-runner.md).
Deploys are run by hand on the Mac; there is no self-hosted CI runner.

```
git switch main && git pull --ff-only
make deploy            # scripts/deploy.sh deploy
make rollback          # scripts/deploy.sh rollback: back to the previous deploy
scripts/deploy.sh status
tail ~/Library/Logs/trainsync/deploys.log
```

`make deploy` refuses (nothing changes) unless:

- the worktree is clean, the branch is `main` and `HEAD` equals `origin/main` after a fetch;
- the `ci` workflow succeeded for that SHA: `gh run list --commit <sha> --workflow ci` shows
  `completed` / `success` (`gh auth login` once on the Mac; read access is enough).

Then, in this order:

1. build the images tagged with the SHA (12 characters);
2. pre-deploy backup `trainsync-…-predeploy<sha7>.dump.age` (Backups and restore below);
3. record the database revision (`alembic current` in the migrate container);
4. migrations as the one-shot `migrate` container (`alembic upgrade head`);
5. `up -d` (containers whose image changed are recreated);
6. smoke test through the gateway on `127.0.0.1:$GATEWAY_PORT`: `/health/ready` (up to 30
   tries, 2 s apart), `GET /v1/sync/status` with the first key of `API_KEYS`, and Telegram
   `getMe` when `TELEGRAM_BOT_TOKEN` is set.

A failed build, backup or migration stops the deploy; the old containers keep running (a failed
`alembic upgrade` runs in one transaction and leaves the old revision). A failed `up` or smoke
test **rolls back automatically**. Every deploy and rollback appends one line (time, action, SHA,
result) to `~/Library/Logs/trainsync/deploys.log` and, when Telegram is configured, sends the
result to the notify chat. Secrets reach `curl` through a config on stdin, never as arguments.

State: `~/Library/Application Support/trainsync/deploy-state` holds the current and previous
SHA/tag, the revision to return to and the pre-deploy backup label. `scripts/mac-prod.sh` (and
so the LaunchAgent at login) starts the current tag from it when `.env.prod` leaves
`TRAINSYNC_TAG` empty.

### Before the first Phase 9 deploy (migrations 0020 to 0032)

The first deploy of Phase 9 runs migrations 0020 to 0032 at once: Hevy (P9.12 to P9.17), body
measurements and goals (P9.1), program versions (P9.4), proposals (P9.5, P9.6), the kind of their
messages in the chat (P9.9), the health tokens with the totals of a day (P9.2) and the imports of an
Apple Health export (P9.3). **A deploy that has P9.2 in it waits for two things**, which owner check 55
names, and one that has P9.3 in it for a third, the privacy page of owner check 68. Migration 0024
moves every `body_metrics` row into `body_measurements`, at 12:00 of its date in its user's time
zone (`users.timezone`). A zone that PostgreSQL does not know stops it. The whole upgrade runs in one
transaction, so the database stays at the revision it had before the deploy, and the deploy stops
with the old containers running (`docs/architecture.md`, failure row "A user's time zone that
PostgreSQL does not know"). Check it before `make deploy`, while the database is still before 0024
(`body_metrics` exists only until then). Both queries only read:

```
# every user with body_metrics rows whose zone PostgreSQL does not list: expect (0 rows)
scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "SELECT u.id, u.timezone, count(*) AS body_metrics_rows FROM body_metrics AS m JOIN users AS u ON u.id = m.user_id WHERE u.timezone NOT IN (SELECT name FROM pg_timezone_names) GROUP BY u.id, u.timezone ORDER BY u.id"
# the migration's own expression on every row, in a read-only transaction: expect a count, no ERROR
scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "BEGIN READ ONLY; SELECT count((m.date + time '12:00') AT TIME ZONE u.timezone) AS rows_to_move FROM body_metrics AS m JOIN users AS u ON u.id = m.user_id; ROLLBACK;"
```

The first query can list a zone that `AT TIME ZONE` still takes, such as an abbreviation; that is
the safe side. The second decides: `ERROR:  time zone "…" not recognized` names the zone. The user
of that zone sets it again on Me → Profile (`PATCH /v1/me`, which checks it); nobody edits the
database by hand. Then run both queries again, and deploy (owner check 39). Both queries were
tried on a throwaway `postgres:16.16-alpine3.24` with one unknown zone and with known zones only
(P9.19).

### Rollback

`make rollback` goes back one deploy (a second rollback is refused):

1. The previous image must still exist (`docker image ls trainsync`); if it was pruned, the
   script prints the `git switch --detach <sha>` + `mac-prod.sh build` to recreate it.
2. If the deploy crossed migrations, every one of them must declare `reversible = True`
   (`scripts/migration_reversibility.py FROM TO` shows them). They are downgraded with the new
   image (`alembic downgrade <previous revision>`; only the new image has that downgrade code),
   then the previous images start, then the smoke test runs. Rows written since the deploy into
   tables or columns those migrations added are lost.
3. If any crossed migration is `reversible = False`, rollback refuses and prints the restore
   procedure:
   1. `scripts/mac-prod.sh compose stop api worker bot`
   2. find the pre-deploy backup `trainsync-…-predeploy<sha7>.dump.age` in `BACKUP_HOST_DIR`
   3. `scripts/restore-check.sh PATH/…-predeploy<sha7>.dump.age`
   4. restore it as in "Restoring for real" below (step 3 there)
   5. `scripts/deploy.sh rollback --restored` — starts the previous images without touching
      the database.

What a rollback of each Phase 9 migration loses, read from its `downgrade()`. All thirteen declare
`reversible = True`, so `make rollback` after the first Phase 9 deploy downgrades all thirteen,
newest first, and restores no backup. That rollback loses every row of the table below: every
Hevy connection is gone, and each user connects again, which imports their Hevy history again; every
health token is gone too, and each Shortcut is refused until its user has put a new one into it.
The pre-deploy backup holds the state before the deploy; what was written since is lost either
way.

| Migration | The downgrade deletes or drops | Afterwards |
| --- | --- | --- |
| 0032 Apple Health import (P9.3) | drops `health_imports` | every import's row is lost with its state and counts; what the imports stored stays, as `body_measurements` and `daily_totals` rows with `source = 'apple_health_export'`, which the code of 0031 reads like any other. A file in the volume stays there too, since no code is left to sweep it: **before `make rollback`** wait until `SELECT count(*) FROM health_imports WHERE state IN ('uploading', 'queued', 'reading')` (in `psql` as under "Apple Health") gives `0`, then empty the folder: `scripts/mac-prod.sh compose exec worker find /var/lib/trainsync/imports -mindepth 1 -delete`. A file left there afterwards is read, swept and deleted by nothing |
| 0031 Apple Health (P9.2) | drops `health_ingest_tokens` and `daily_totals` | every health token is lost: after a new upgrade each user makes a new one and puts it into the Shortcut. Every total of steps and active energy older than the days the Shortcut still sends (3 in the guide) is lost; only an import of the export file (P9.3) after a new upgrade brings them back, under its own source. The samples stay: they are `body_measurements` rows with `source = 'apple_health'`, which the code of 0030 reads like any other |
| 0030 the kind of a proposal's message (P9.9) | deletes every `notifications` row with `kind = 'proposal'` and takes the kind out of the check | the marks that a proposal was sent are lost, and nothing else: the proposals stay, with what became of them. After a new upgrade on the day of a review or the day after it, a proposal that still waits, or that the review applied, is announced a second time |
| 0029 nutrition proposals (P9.6) | deletes every `proposals` row with `kind = 'nutrition'`; drops the index for one pending nutrition proposal per user and the check that none is ever `applied` | every proposal of calorie and protein targets is lost with its decision and note, and with it the target that each approved one replaced; the targets themselves stay in `nutrition_profile` as they are, and every program proposal stays. The code of 0028 makes no such proposal. After a new upgrade the next Sunday's review starts without knowing what was answered before |
| 0028 proposals (P9.5) | drops `proposals` and `user_settings.auto_apply_minor` | every proposal with its decision and note is lost, and each user's choice on minor changes; the programs keep the changes that were approved or applied. After a new upgrade the next Sunday's review starts without knowing what was answered before |
| 0027 Hevy routines (P9.17) | turns `pushed` exercise links into `manual`; drops `hevy_routines`, `hevy_connections.routines_created` and `routine_writes` | the routines and the folder already sent stay in Hevy and are no longer counted; the next push after a new upgrade creates a new folder and new routines beside them, which the user deletes in the Hevy app |
| 0026 program versions (P9.4) | drops `program_versions`, `programs.current_version` and `workouts.program_version_id` | each program's version history and each workout's version are lost; a new upgrade gives every program a version 1 of its content then |
| 0025 Hevy body measurements (P9.16) | deletes every `body_measurements` row with `source = 'hevy'`; drops `hevy_connections.body_synced_at` | the first body read after a new upgrade reads every page and brings them back while Hevy holds them |
| 0024 body measurements and goals (P9.1) | drops `goals` and `body_measurements`; `body_metrics` comes back with each user's latest weight of each local day, one from Apple Health included | lost: the other kinds (body fat, lean mass, height, BMI, resting heart rate), the earlier weights of a day, and every goal |
| 0023 Hevy webhook (P9.15) | deletes the Hevy rows of `webhook_events` and the `hevy_workout` claims of `notifications`; drops `webhook_events.source` | no summary is sent again: one is queued only when a workout is inserted |
| 0022 Hevy workouts (P9.14) | deletes every `workouts` row with `source = 'hevy'`, with its sets and its raw copy (a check-in that named one keeps its day); resets the import state; drops `hevy_workouts` and `workouts.source` | the next import after a new upgrade brings them back from Hevy |
| 0021 Hevy exercise links (P9.13) | drops `hevy_exercise_links` | the exercises the links made stay as the user's own; a reconnect finds them again by their slug (ADR 0040, "Leaving") |
| 0020 Hevy connections (P9.12) | drops `hevy_connections` and `hevy_api_keys` | every stored Hevy key, connection and webhook secret is lost; each user connects again and sets the webhook up again on Hevy's site |

P9.7, the drafts by a language model, has no migration. The rollback of the first Phase 9 deploy drops
the table with them. A later rollback, to a deploy that has 0028 and not P9.7, would leave drafts in
`proposals` that the older code cannot read (it does not know the reason `llm_draft`): that user's list
of proposals and the weekly review of that program would fail. It concerns only a deployment where a
draft was made.

The rollback reads the migration files of the checkout, so the checkout must be at the deployed
SHA (the script refuses otherwise and says which `git switch --detach` to run).

Writing a migration: set `reversible = True` only if `downgrade()` restores the previous schema
and keeps every row the previous code can read; data migrations that cannot be undone, dropped
columns or tables with data, and narrowing type changes are `reversible = False`. The Alembic
template forces the choice; `tests/unit/migrations/test_migration_reversibility.py` checks every file and
`tests/integration/migrations/test_migrations.py` steps every migration down and up again.

Going back further than one deploy: `git switch --detach <sha>`, `scripts/mac-prod.sh build`,
`scripts/mac-prod.sh up`, after checking the migrations in between the same way.

## Stopping for a while

`scripts/mac-prod.sh down` stops the stack; it comes back at the next login. To keep it down
across logins, also run `scripts/mac-prod.sh uninstall-agent` (and `install-agent` later).

## Funnel (public HTTPS)

Tailscale Funnel gives the Mac a public HTTPS name without a domain or open router ports:
`https://<mac>.<tailnet>.ts.net`. TLS terminates on the Mac (Tailscale fetches a Let's Encrypt
certificate for the ts.net name); Funnel forwards plain HTTP to the gateway, which serves only the
allowlisted routes (ADR 0022, ADR 0025).

```
scripts/funnel.sh on            # https://<host>/      -> gateway 127.0.0.1:8080 (real)
scripts/funnel.sh on demo       # https://<host>:8443/ -> demo gateway 127.0.0.1:8081 (P7.9)
scripts/funnel.sh on all        # both
scripts/funnel.sh status        # Funnel config, public URLs, the values for Strava and Vercel
scripts/funnel.sh off [real|demo|all]
make public-check URL=https://<host>.<tailnet>.ts.net
```

The Funnel config is stored by tailscaled (`--bg`) and survives reboots and Tailscale restarts.

One-time prerequisites (Tailscale admin console, by the owner): MagicDNS and HTTPS certificates
enabled for the tailnet, and the `funnel` node attribute granted in the tailnet policy. The
first `scripts/funnel.sh on` prints a login.tailscale.com link if either is missing.

`PUBLIC_API_BASE_URL` in `.env.prod` must equal `https://<host>.<tailnet>.ts.net` (no trailing
slash; `funnel.sh status` warns when it differs). Everything public derives from it:

| Use | Value |
| --- | --- |
| Strava OAuth redirect URI (compose sets `STRAVA_REDIRECT_URI`) | `$PUBLIC_API_BASE_URL/auth/strava/callback` |
| Strava "Authorization Callback Domain" | the host part, `<host>.<tailnet>.ts.net` |
| Strava webhook subscription `callback_url` (P7.7) | `$PUBLIC_API_BASE_URL/webhooks/strava` |
| Hevy webhook URL, answered by `POST /v1/me/hevy/webhook-secret` with the header value to paste at Hevy (P9.15; compose passes `PUBLIC_API_BASE_URL` to the app) | `$PUBLIC_API_BASE_URL/webhooks/hevy` |
| Apple Health: where a user's iOS Shortcut sends, answered by `POST /v1/me/apple-health/token` with the header value for it (P9.2) | `$PUBLIC_API_BASE_URL/v1/health/ingest` |
| Apple Health import: where the pieces of an export go, answered by `POST /v1/me/apple-health/imports` as `upload_url` with the import's own token (P9.3) | `$PUBLIC_API_BASE_URL/v1/health/imports/<id>` |
| Vercel `TRAINSYNC_API_URL` (P7.6) | `$PUBLIC_API_BASE_URL` |

The web app calls the backend from its server-side BFF, with one exception (P9.3, ADR 0011's update): the
upload of an Apple Health export goes from the browser straight to `/v1/health/imports/…`, since no Vercel
function takes such a file. The API answers CORS on those paths alone, and to one origin alone, that of
`DASHBOARD_PUBLIC_URL`, without credentials: so that variable holds the production web's exact address,
scheme, host and port, as `.env.prod` has it for its links (no slash needed; a path is ignored). Empty, or no
`http`/`https` URL with a host, it allows no origin and the API logs `health_import_no_origin` at its start. A
preview deployment has an origin of its own and gets no upload. `make prod-check` asks the rule through the
gateway: a preflight of the web's origin on the upload's path is allowed, on another path and from another
origin it is not. The web's page on `/me/health` sends from the browser (P9.20); the guide's `curl` walk needs no
CORS.

`make public-check` (`scripts/public_check.py`) builds its matrix from
`deploy/gateway/routes.toml`: the URL must be https with a certificate that verifies, every
probe of every allowlisted route is forwarded (not 404, not 5xx; the `webhooks` route has two,
`/webhooks/strava` and `/webhooks/hevy`, which answers a `GET` with the API's 405 since it takes
only `POST`), every blocked probe (`/metrics`, `/docs`, `/`, `/webhooks`, …) is 404, and
`/health/live` carries the gateway's security headers. A `POST` to `/v1/health/ingest` with a
made-up token must be answered with 401 and nothing else (P9.2): that shows from outside that the
route for Apple Health samples is there and asks for its token. It stores nothing; each run leaves
one `health_ingest_refused` warning in the api's log. So must a `PUT` of a piece to
`/v1/health/imports/1/pieces/0` (P9.3), the upload of an Apple Health export, which the gateway
takes on a route of its own (`health-import`: 9 MB a request, 240 requests a minute per client);
its probe `/v1/health/imports/1` is forwarded (the API's 401). Each run leaves two
`health_import_refused` lines in the api's log, the probe's and the piece's. The
scheduled workflow `.github/workflows/public-check.yml` runs it every 6 hours from GitHub's
network once the repository variable `PUBLIC_CHECK_URL` is set (it skips while it is not).
GitHub runs schedules only from the default branch, so it starts after the Phase 7 merge.

**Between a merge and its deploy** the scheduled check can be red without anything being wrong: it
runs `main`'s list of routes against the version that is still in production. So it is with P9.2,
from the merge until `make deploy`: `/v1/health/ingest` does not exist there yet, and the check says
`FAIL  api: /v1/health/ingest refuses a made-up token (404)`. The next run after the deploy is green;
if that line is still red then, the route is missing. So it is with P9.3 too:
`FAIL  health-import: /v1/health/imports/1 forwarded (404)` and
`FAIL  health-import: PUT /v1/health/imports/1/pieces/0 refuses a made-up token (404)` until its
deploy.

Run from the Mac itself (or any tailnet device), the Funnel name resolves to the Mac's tailnet
address and the request never touches Funnel's public relays. `public_check.py` then prints
`WARN … resolves to the tailnet` (or `… Tailscale-User-Login`, a header only tailnet traffic
gets) and `NOT A PUBLIC CHECK`: the route matrix is still valid, public reachability is not
shown. Prove that from outside: a phone on mobile data, `gh workflow run public-check.yml`, or a
multi-location probe such as check-host.net (HTTP check on `<url>/health/live`).

### Limits and the fallback

- Funnel is a Tailscale beta feature: behaviour and limits can change, and it can be switched off
  for the tailnet.
- Funnel traffic is relayed through Tailscale's servers with bandwidth limits that are not
  published as numbers; fine for an API, webhooks and a personal dashboard, not for bulk
  downloads. Only ports 443, 8443 and 10000 can be public.
- The hostname is tied to the tailnet name; renaming the machine or the tailnet changes the URL
  (and with it Strava's callback domain, the webhook subscription, each user's Hevy webhook
  URL, which they set again on Hevy's site, and the URL in each user's Apple Health Shortcut, which
  they change on their iPhone).
- Fallback: **Cloudflare Tunnel** with an own domain. `cloudflared` runs as one more compose
  service (or a LaunchAgent) with an outbound tunnel to Cloudflare, routed to the same gateway
  `127.0.0.1:8080`; set `PUBLIC_API_BASE_URL` to the new `https://api.<domain>`, update Strava's
  callback domain, re-create the webhook subscription, update Vercel, have each Hevy user set
  the new `/webhooks/hevy` URL on Hevy's site and each Shortcut the new `/v1/health/ingest` URL, and
  point `PUBLIC_CHECK_URL` at it. Nothing in the app or the gateway changes.

### Known issues

- **Funnel relay 185.40.234.55 resets TLS** (seen 2026-10-18/19 with check-host.net): it closes
  the connection right after the ClientHello, while relays 185.40.234.75 and 185.40.234.198
  answer 200 from everywhere. Clients that DNS sends to that relay fail; nothing on the Mac
  causes or fixes it. Support step: open a ticket at <https://tailscale.com/contact/support>
  with the Funnel host name, the relay IP, the UTC time and the check-host.net report link.
  Reproduce from outside the tailnet with
  `curl -v --resolve <host>:443:185.40.234.55 https://<host>/health/live` (compare with
  `.75`). If it persists and Strava webhooks or the dashboard fail, use the Cloudflare Tunnel
  fallback above.

## Alerts

Design: [ADR 0027](decisions/0027-uptime-and-stack-alerts.md); state machines in
[diagrams §24](diagrams.md#24-state--uptime-and-stack-alerts-p78-adr-0027). Every alert is a
Telegram message; each one says either what broke or that it is fixed, never the same thing twice.

| Alert | Who checks | When it fires | When it clears |
| --- | --- | --- | --- |
| `trainsync uptime: real is DOWN` / `demo is DOWN` | GitHub Actions `uptime.yml`, every 15 min, `GET <url>/health/ready` | 2nd failed check in a row (non-2xx, timeout, TLS or connection error) | `… RECOVERED` at the first good check |
| `Strava circuit breaker …, not closed for 30+ min` | worker cron `stack_alerts`, every 5 min | breaker open or half-open for `ALERT_CIRCUIT_OPEN_MINUTES` (30) | an explicit closed report |
| `N dead-letter webhook event(s)` | worker | any webhook event failed 8 times | no dead letters left |
| `newest backup is … old` / `no backup in /backups` | worker | newest `trainsync-*.dump.age` older than `ALERT_BACKUP_MAX_AGE_HOURS` (36) | a fresh backup appears |
| `no successful sync for …` | worker | no finished sync or synced activity for `ALERT_SYNC_STALE_HOURS` (2) while an athlete is connected | the next successful sync |
| `an Apple Health import is being read without a heartbeat for … min` / `… has waited … min for its read` (P9.3) | worker | a read whose heartbeat is older than 15 min, or an import that has waited more than 30 min for its read; the sweep fails the one after 35 min and queues the other again after 5, so this says that the sweep did not help | `no Apple Health import is stuck any more` |
| `… GB free for Apple Health imports, below … GB` (P9.3) | worker | the disk of `HEALTH_IMPORT_DIR` has less free space than `HEALTH_IMPORT_TOTAL_BYTES` (3 GiB); unknown, and not sent, while its free space cannot be read | `… GB free for Apple Health imports again` |

The backup service's own messages (backup FAILED, weekly restore check) stay as they are (P7.4).

### Where the state lives

- **Uptime**: a JSON file (`{"real": {"status": "down", "failures": 3, "since": …}}`) in the
  GitHub Actions cache. Each run restores the newest `uptime-state-*` entry and saves a new one
  (cache entries are immutable). See it in the run's summary, or `gh cache list --key uptime-state-`.
  Losing it (unused for 7 days, eviction) starts over at "up": at most one repeated alert.
- **Stack alerts**: Redis keys `alert:circuit_open`, `alert:dead_letters`, `alert:backup_stale`,
  `alert:sync_stale`, and since P9.3 `alert:health_import_stuck` and `alert:health_import_disk_low`,
  = `{"bad_since": …, "alerted": …}`, no expiry; Redis persists them
  (`appendonly yes`), so a restarted worker neither repeats an alert nor misses a recovery. Look:
  `scripts/mac-prod.sh compose exec redis redis-cli --scan --pattern 'alert:*'`.
- A send that definitely failed leaves the state as it was: the next run sends again. A send with
  an unknown outcome (timeout after sending) counts as sent.

### Configuration

- Uptime (GitHub → Settings → Secrets and variables → Actions): variables `UPTIME_URL` (the real
  `PUBLIC_API_BASE_URL`) and `UPTIME_DEMO_URL` (`https://<host>.<tailnet>.ts.net:8443`), secrets
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_ALERT_CHAT_ID`. An empty URL is not checked; both empty =
  the workflow skips. Schedules run only from the default branch (after the Phase 7 merge); GitHub
  may start them a few minutes late, and disables them after 60 days without repository activity.
  The run is red only when an alert could not be sent (a down target is reported on Telegram,
  not by a failed run, which GitHub would e-mail every 15 minutes).
- Stack alerts (`.env.prod`): on whenever `TELEGRAM_BOT_TOKEN` and a chat
  (`TELEGRAM_NOTIFY_CHAT_ID`, else the first of `TELEGRAM_ALLOWED_CHAT_IDS`) are set; thresholds
  `ALERT_CIRCUIT_OPEN_MINUTES`, `ALERT_BACKUP_MAX_AGE_HOURS`, `ALERT_SYNC_STALE_HOURS`; the 15 and 30 minutes
  of a stuck import are constants, and the disk's bound is `HEALTH_IMPORT_TOTAL_BYTES`.
  `compose.prod.yml` mounts `BACKUP_HOST_DIR` read-only into the worker at `/backups`
  (`BACKUP_DIR`); with `BACKUP_DIR` empty (dev) the backup age is not checked.

### Testing the alerts

- Unit tests (no network, no Telegram): `uv run pytest tests/unit/ops/test_uptime.py
  tests/unit/modules/notifications/test_stack_alerts.py` — down / still down / recovered / flapping, and for each stack
  condition: starts → one alert, persists → none, clears → one recovery.
- Uptime by hand: `gh workflow run uptime.yml`, then `gh run list --workflow uptime.yml -L 1` and
  `gh run view <id> --log | grep 'uptime:'`.
- Uptime drill (owner check 25): stop the gateway for 35 minutes,
  `scripts/mac-prod.sh compose stop gateway`; within two scheduled
  runs (≤ 30 min, plus GitHub's delay) "real is DOWN" arrives; `scripts/mac-prod.sh up` and the
  next run sends "real RECOVERED". Faster: run `gh workflow run uptime.yml` twice while it is stopped.
- Stack alert drill (owner check 26), without breaking anything: set
  `ALERT_BACKUP_MAX_AGE_HOURS=0.01` in `.env.prod`, `scripts/mac-prod.sh up` (recreates the worker);
  within 5 minutes "newest backup is … old" arrives. Put the value back (36), `scripts/mac-prod.sh up`;
  within 5 minutes "a fresh backup exists" arrives.

## Public demo

A separate read-only stack with synthetic data for the README link (P7.9,
[ADR 0028](decisions/0028-read-only-demo-with-a-synthetic-seed.md)). Own compose project
(`trainsync-demo`), volumes and networks; gateway on `127.0.0.1:8081`, public on `:8443` through
Funnel; no bot, no backups. Every write answers `403 This is a read-only demo.`

```
cp .env.demo.example .env.demo && chmod 600 .env.demo     # once; set DEMO_API_KEY
docker compose --env-file .env.demo -f compose.demo.yml up -d --build   # migrate + seed + start
scripts/funnel.sh on all                                   # real on :443, demo on :8443
docker compose --env-file .env.demo -f compose.demo.yml ps
docker compose --env-file .env.demo -f compose.demo.yml exec worker \
  python -m trainsync.entrypoints.demo exec python -m trainsync.entrypoints.demo reset          # reset now
docker compose --env-file .env.demo -f compose.demo.yml down           # stop (keeps the volume)
make demo-check     # scripted: config, seeded reads and 403 writes through the gateway (own project/port)
```

- **Data**: generated by `src/trainsync/entrypoints/demo/seed.py` (fixed random seed, twelve weeks before
  today). The `seed` one-shot service resets on every `up`; the demo worker resets nightly at
  03:00 UTC, which also moves the twelve weeks to the new day.
- **Hevy**: off in the demo (`compose.demo.yml` passes no `HEVY_ENABLED`). The workouts of the
  program's two "B" days are seeded as Hevy workouts (P9.19), so the history shows the "Hevy"
  badge and those workouts open read-only; the seed writes no Hevy connection, key or webhook.
  `make demo-check` checks both sources and that `/v1/me/hevy` answers 404.
- **Goals and proposals** (P9.10): the seed holds a weight goal, a running goal and body fat values, and
  the reset lets the rules of the weekly reviews write one proposal for the program and one for the calorie
  target, for the last Sunday that is over. The worker runs no review; approving and rejecting answer 403
  like every write. The `demo_reset` line counts them (`proposals`, 2 on every weekday), and
  `make demo-check` checks that one of each kind waits. On Mondays from midnight UTC to the reset at 03:00
  the one for the target is eight days old and shows as out of date.
- **Vercel**: the Preview environment points `TRAINSYNC_API_URL` at
  `https://<mac>.<tailnet>.ts.net:8443` ([deploy-vercel.md](deploy-vercel.md)); it holds no key.
- **Demo login**: the seed owns everything under one published account,
  `demo@trainsync.invalid` / `trainsync-demo` (public on purpose, README "Live demo"). The only
  writes the demo API accepts are `POST /v1/auth/login` and `POST /v1/auth/logout`; register,
  reset, password change, settings and every data write answer 403. `DEMO_API_KEY` is for your
  own tooling (`curl -H "X-API-Key: …"`, owner check 28); the web does not use it.
- **Not at boot**: the LaunchAgent starts only the production stack. Docker restarts the demo
  containers (`unless-stopped`) as long as they were up when Docker stopped.
- **Memory**: about 1.2 GB of limits next to production; `down` it when the Mac is short.

## Strava subscription

Creating the API application, connecting the account and the webhook subscription are in
[strava-setup.md](strava-setup.md); `scripts/strava-subscription.py view|create|delete` manages
the subscription (owner checks below). Re-create it whenever `PUBLIC_API_BASE_URL` changes
(another host, ADR 0029): `delete`, update `.env.prod`, `scripts/mac-prod.sh up`, `create`.

## Hevy

Design: [ADR 0040](decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md), tasks
P9.11 to P9.18; flows 1b to 1g in [architecture.md](architecture.md). What a user does (the key,
the webhook, the routine push, leaving): [hevy-setup.md](hevy-setup.md).

- **On**: `HEVY_ENABLED=true` in `.env.prod`, then `scripts/mac-prod.sh up` (recreates the
  containers; `restart` would keep the old value). `compose.prod.yml` passes `HEVY_ENABLED` to
  migrate, api, worker and bot (P9.19); the other `HEVY_*` settings are not passed and keep the
  application's defaults (`.env.example`). Check: owner check 40.
- **Off** (the default): `HEVY_ENABLED=false`, `scripts/mac-prod.sh up`. Then every
  `/v1/me/hevy` route and `POST /webhooks/hevy` answer `404 {"detail": "Not Found"}`, the Hevy
  jobs call nothing (`HevyAccess` pauses them, the schedulers queue none), `/v1/sync/status` has
  `"hevy": null` and the web hides the Hevy card, the links page and the Sync block. Every row
  stays: connections, keys, imported workouts (still read-only, with their badge), links and body
  rows. Three jobs that call nothing at Hevy still run: the disconnect, the re-projection and the
  Strava match. Hevy's webhook deliveries get the 404, and Hevy removes a webhook after its last
  retry (1, 5 and 15 minutes, ADR 0040), so after Hevy is on again each user sets the webhook up
  again.
- **A stored key while Hevy is off** cannot be removed through the API: `DELETE /v1/me/hevy`
  answers 404 like every route of the router (`require_hevy_enabled`;
  `test_hevy_off_answers_404_on_all_three_routes` shows the key stays as it was). No job reads it
  meanwhile: `HevyAccess.call` stops before it reads a key. What can be done:
  1. turn Hevy on, let the user disconnect on the card (no call to Hevy; the `hevy_disconnect`
     job runs also while Hevy is off), then turn Hevy off again;
  2. or the user deletes their account: `DELETE /v1/me` deletes the key at once, whatever
     `HEVY_ENABLED` says, and the purge removes the rest.

  Never by hand in the database. The export never holds a key (`hevy_api_keys` is a secret table).
- **Rotating `TOKEN_ENCRYPTION_KEY`**: Hevy keys are encrypted with the same key and are never
  re-encrypted, so the old key stays in the list until every Hevy user has saved their key again
  ("Rotating secrets").
- **Watch**:
  - `GET /v1/sync/status`, the caller's `hevy` block: `status`, `last_error`, `first_import`
    (`pages_read` of `page_count`, `finished_at`), `last_synced_at`, `workouts`, `skipped_sets`
    by reason, the shared `budget` (`used_ratio`, `blocked_until` after a `429`) and the Hevy
    breaker per process (`circuit`).
  - Logs: `scripts/mac-prod.sh logs worker | grep hevy_` (`hevy_call` per request, with the
    endpoint template and the status, never a key, a URL's values or a body;
    `hevy_backfill_finished`, `hevy_synced`, `hevy_templates_synced`, `hevy_body_synced`,
    `hevy_routines_pushed`, `hevy_key_rejected`); `scripts/mac-prod.sh logs api | grep hevy_`
    (`hevy_connected`, `hevy_webhook_received`, `hevy_webhook_refused` with its reason).
  - Metrics on the worker and the api: `hevy_requests_total{endpoint,status}`,
    `hevy_sync_total{kind,outcome}`, `hevy_workouts_applied_total{event}`,
    `hevy_sets_skipped_total{reason}`, `hevy_budget_used`,
    `webhook_events_total{aspect="hevy:workout",status}` and the `hevy_*` outcomes of
    `notifications_total`.
  - Alerts: Hevy events share `webhook_events`, so the dead-letter alert counts them. The Strava
    breaker alert never reads the Hevy breaker (`hevy:breaker:{process}`).
- **Webhook route**: `https://<host>/webhooks/hevy` through the gateway's `webhooks` route (64 KB
  body); `make public-check` probes it (Funnel). The gateway logs no `Authorization` value
  (Logs).
- **Body list order**: if owner check 52 finds that Hevy's body list is not newest first, every
  daily read takes every page by itself. Reading every page on purpose needs `HEVY_BODY_PAGES`
  (up to 1000), which `compose.prod.yml` does not pass: passing it is a change for a task.
- **Two gaps no test can show**, and how to notice them: a Hevy workout without `end_time` stops
  the import or the sync on its page (owner check 54); a Hevy job that ends on an unexpected
  error is not tried again (an `error` line from arq; the next sync or the next trigger runs it
  again).

### Owner checks 39 to 54: keys

The checks that call the API or Hevy read the keys without echo, so that no key is on a command
line or in the shell's history, and send them to `curl` as a config on stdin. In the Mac's shell:

```
read -rs TS_KEY; echo      # a key of API_KEYS in .env.prod: it acts as the owner
read -rs HEVY_KEY; echo    # your Hevy API key (checks 42, 50 and 53 only)
ts_get()   { printf 'header = "X-API-Key: %s"\n' "$TS_KEY" | curl -s -K - "http://127.0.0.1:8080$1"; echo; }
hevy_get() { printf 'header = "api-key: %s"\n' "$HEVY_KEY" | curl -s -K - "https://api.hevyapp.com$1"; echo; }
unset TS_KEY HEVY_KEY      # when done
```

`hevy_get` only reads from your own Hevy account and counts against the shared limit of 1,000
requests per 5 minutes. Checks 43, 47, 49, 50, 52 and 53 write to your real Hevy account: a test
workout, a webhook, routines, body entries or a template. Whether your account may hold such test
data is yours to decide when you run the check.

## Apple Health

Design: [ADR 0049](decisions/0049-apple-health-by-shortcut-a-token-per-user.md), task
[P9.2](tasks/P9.2-apple-health-shortcut-ingest.md); flow 1h in [architecture.md](architecture.md) and
[diagrams §44](diagrams.md#44-sequence--from-the-scale-to-the-table-apple-health-p92-adr-0049). What a user
does (the token, the Shortcut, the automation, changing and removing the token):
[apple-health-shortcut.md](apple-health-shortcut.md).

- **Nothing to switch on**: `https://<host>/v1/health/ingest` is public as soon as P9.2 is deployed,
  through the gateway's `api` route (1 MB body), and opens for a user's health token alone. Who makes
  no token sends nothing. No setting, no job and no call to anybody; `PUBLIC_API_BASE_URL` gives the
  address that a user puts into the Shortcut (Funnel).
- **Before its deploy** two things outside P9.2 have to be done: owner check 55.
- **Has a phone stopped?** No alert says so, and a locked phone leaves no trace here. Each user sees two
  times in `GET /v1/me/apple-health`: `last_request_at` moves with every request under their token,
  `last_data_at` only when one brought something. Both stand still: the Shortcut does not run, stops at a
  block that finds nothing, or sends a token that is not valid any more. Only the first moves: the
  requests come empty, as a locked phone may send them, or no line can be used. For all users:
  `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "SELECT user_id, created_at, last_request_at, last_data_at FROM health_ingest_tokens ORDER BY user_id"`.
- **Look**: `scripts/mac-prod.sh compose logs api | grep health_`. No line holds a value, a date of a sample,
  the name of a device or a token.

  | Line | Level | What it means |
  | --- | --- | --- |
  | `health_ingest` | `info` | a request was taken (`200`): `user_id`, `lines`, the counts `inserted`, `updated`, `duplicate`, `ignored` and `refused`, and the codes of its `problems`, which the guide explains |
  | `health_ingest_refused` with `reason` | `warning` | a `401`: `no_credential`, or `unknown_credential` (also a token that was replaced or removed). It names no user. Each run of the public check leaves one |
  | `health_ingest_refused` with `user_id` | `info` | refused whole: `400` another form, `413` too large, `422` no line could be used, `429` more than 60 requests in the hour |
  | `health_ingest_failed` | `error` | a `503`: the database did not take it, nothing was stored. With the type of the error; the next run sends the same days again |
  | `health_token_created`, `health_token_removed` | `info` | a user made (`replaced`: in place of an old one) or removed their token |

- **A day's total that is too high stays.** Of two totals the higher one is kept, and no route lowers or
  deletes one; nobody edits the database by hand. Nothing is calculated from steps or active energy.
- **Which weight counts** on a day with a typed one and one from the phone is the owner's open question. What
  the code does today: [architecture.md](architecture.md), "Data model", "Body and goals".

### Owner checks 55 to 67: the iPhone

Nobody has seen what an iPhone writes, sends and shows; the guide marks such steps **(untried)**. These
checks settle it. Tests A to F are the ones of
[the research](research/ios-shortcuts-health-samples.md), "Open questions".

- Checks 57, 58 and 59 and the first half of 62 send nothing and need no deploy: a Shortcut that ends in Show
  Result. The others need check 55. Check 63 is the last acceptance criterion of P9.2.
- **This repository is public.** Write the form, not your data: `00,0 | kg` for a weight, "a comma", "equal"
  or "8 % higher" for a total, `<name>` for a device. An answer of the ingest holds only counts and may be
  pasted; a token never.
- The answer goes into the "Output" column of the check. The marks in the guide, the open questions of the
  research and, where a form is refused that a phone really sends, the list of names, units or number rules
  in `src/trainsync/modules/apple_health/` then change in a task of their own.
- `ts_get` is the function of "Owner checks 39 to 54: keys" above, in the Mac's shell; it acts as the owner,
  whose token and data these checks use.

### The import of an export file (P9.3)

Design: [ADR 0050](decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md), task
[P9.3](tasks/P9.3-apple-health-export-import.md); flow 1i in [architecture.md](architecture.md) and
[diagrams §45](diagrams.md#45-sequence--an-apple-health-export-from-the-computer-to-the-tables-p93-adr-0050).
What a user does, on the web's page (Me → Apple Health, P9.20) or by `curl`:
[apple-health-import.md](apple-health-import.md).

- **Nothing to switch on.** With migration 0032 deployed any signed-in user can open an import
  (`POST /v1/me/apple-health/imports`), and its file comes in pieces to `https://<host>/v1/health/imports/<id>`
  through the gateway's route `health-import`: 9 MB a request, 240 requests a minute per client. The API
  refuses a piece above 8 MiB with words before it reads it, so Caddy's 9 MB is a second bound that acts only
  if the API's were ever lost; `make prod-check` takes a `413` of either. **Before its deploy**: owner
  check 68.
- **Settings** (`.env.prod`, with their defaults in `.env.prod.example`; `compose.prod.yml` passes them to
  `api` and `worker`): `HEALTH_IMPORT_MAX_BYTES` (1 GiB, the largest file), `HEALTH_IMPORT_TOTAL_BYTES`
  (3 GiB, the files of every import that has not ended together, and the bound of the disk's alert),
  `HEALTH_IMPORT_MAX_XML_BYTES` (4 GiB unpacked) and `HEALTH_IMPORT_MAX_RATIO` (100). `HEALTH_IMPORT_DIR` is
  fixed to the volume's mount, `/var/lib/trainsync/imports`. The upload's one CORS origin is that of
  `DASHBOARD_PUBLIC_URL` (Funnel, above); without it the API logs `health_import_no_origin` at its start and no
  web page can upload, while `curl` still can.
- **The volume** `health-imports` (`trainsync-prod_health-imports`) is mounted into `api`, which writes the
  pieces, and `worker`, which reads the file, writes its staging file beside it and removes both; the image
  makes the folder for the user `app` with mode 700. One directory per import, named by its id, holds
  `upload.zip` and, during a read, `staging.sqlite`. The backup service does not mount it, so no backup of
  trainsync holds a file (Backups and restore). The volume lives in Docker Desktop's disk image: whether Time
  Machine copies that is owner check 71. Each file is a user's whole Health history: never copy one out.
- **The imports of all users**:
  `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "SELECT id, user_id, state, size_bytes, received_bytes, read_bytes, attempts, error, created_at, uploaded_at, finished_at FROM health_imports ORDER BY id DESC LIMIT 20"`.
  A row stays 30 days after its import ended; its file went when it ended.
- **The sweep**, a cron of the worker at minutes 3, 13, …, 53: an upload 24 hours after its open becomes
  `expired`; a read without a heartbeat for 35 minutes `failed` with `worker_stopped`; an import that has
  waited 5 minutes for its read is queued again; a row 30 days after its import ended is deleted; the
  directory of an import that has ended, and one of no import once it is 10 minutes old, is removed. Each
  run writes `health_import_swept` and sets the two gauges below.
- **A full disk.** An open needs room for the whole file and 256 MiB beside it, a piece room for itself and
  256 MiB; otherwise both are a `503 no_room` with `Retry-After: 3600`, nothing of the piece counts, and the
  upload goes on later from the server's count. A read that cannot write its staging file (about 5 % of the
  unpacked XML) is tried again a minute later, within the three reads of a file. The alert
  `health_import_disk_low` comes while the folder's disk has less free space than `HEALTH_IMPORT_TOTAL_BYTES`
  (Alerts). Room comes back as imports end, at the latest 24 hours after their open; or free Docker Desktop's
  disk (`docker system df`). Never delete a directory by hand while its import has not ended.
- **Metrics**: `health_import_bytes_received_total` in the API; in the worker `health_import_runs_total`
  by `outcome` (`done`, `failed`, `stopped_too_often`, `ended`, `gone`, `not_queued`, `interrupted`),
  `health_import_read_seconds` (how long a read took, before its writes), and the gauges
  `health_import_files_bytes` and `health_import_disk_free_bytes`, which the sweep sets.
- **Look**: `scripts/mac-prod.sh compose logs api worker | grep health_import`. No line holds a token, the
  name of a member or a source, a value or a date of the file.

  | Line | Where, level | What it means |
  | --- | --- | --- |
  | `health_import_opened` | api, `info` | a user opened an import: `user_id`, `import_id`, `size` |
  | `health_import_refused` | api, `info` | a route of an import refused with a code: `status`, `code` (also the `401` of a token, and each run of the public check leaves two) |
  | `health_import_uploaded` | api, `info` | the last piece came: the import is `queued` |
  | `health_import_piece_failed` | api, `error` | a piece was not stored: `reason` `no_room`, `disk` or `database`, with the error's type alone; the sender sends it again |
  | `health_import_queue_failed` | api, `warning` | the last piece is stored but the read could not be queued; the piece sent again, or the sweep after 5 minutes, queues it |
  | `health_import_cancelled` | api, `info` | `by` `user` (a cancel) or `account_deleted` |
  | `health_import_no_origin` | api, `warning` | at its start: `DASHBOARD_PUBLIC_URL` gives no origin, and no web page can upload |
  | `health_import_started` | worker, `info` | a read took the import up: `attempt` |
  | `health_import_done` | worker, `info` | read to its end and written: the `counts` and the `seconds` of the read |
  | `health_import_failed` | worker, `warning` or `error` | `code`: a fault of the file (`warning`, with the counts of what was stored), or of the system (`error`: `stopped_too_often` at the fourth claim, `worker_stopped` from the sweep) |
  | `health_import_stopped` | worker, `info` | a read stopped because its import ended meanwhile (a cancel, the deletion of the account, the sweep) |
  | `health_import_interrupted` | worker, `error` | a fault of the database or the disk during a read, with the error's type alone: the read runs again a minute later |
  | `health_import_heartbeat_failed` | worker, `warning` | a heartbeat was not written; the next one tries again |
  | `health_import_expired`, `health_import_swept` | worker, `info` | the sweep ended an upload that ran out; what one run of the sweep did |

### Owner checks 68 to 75: the export

Nobody has made a real export, sent one through the real Funnel or read one on the real server; the guide marks
such steps **(untried)** and names these checks by their numbers. Tests A to D are the ones of
[the research](research/apple-health-export-file.md), "Open questions".

- Check 69 sends nothing and needs no deploy; checks 70 and 73 to 75 need check 68.
- **This repository is public.** Write the form, not your data: a name as `<folder>/<name>.xml`, a value as
  `00.00`, a total as "equal" or "8 % lower", sizes and times as they are. The answers of the import hold only
  counts and may be pasted; a token never.
- The answer goes into the "Output" column of the check. The marks in the guide and the open questions of the
  research then change, and where a real export is refused or read wrongly, the code in
  `src/trainsync/modules/apple_health/`, in a task of its own.
- `ts_get` is the function of "Owner checks 39 to 54: keys" above; checks 74 and 75 read the owner's own data.

## Drafts and explanations by a language model

Design: [ADR 0047](decisions/0047-llm-drafts-judged-by-the-rules.md), task P9.7; flow 7i in
[architecture.md](architecture.md), which says what is sent. A user asks for changes to their program in
their own words, or for an explanation of a proposal. Each is one paid request to Anthropic with the
owner's key. Off by default, and switching it on is the owner's: it costs money and sends users' data to
a third party.

- **Before it goes on**:
  1. The privacy page of the web says what is sent and how long Anthropic keeps it ("Other services",
     since P9.21), and the web's Vercel project lets a function run 60 s: check that setting first, as
     [deploy-vercel.md](deploy-vercel.md) says, or a draft or an explanation can end in a platform error.
  2. Recommended: better word lists (M6, [the task](tasks/M6-words-for-pain-and-illness.md)). A wish that
     speaks of pain, illness or distress is not sent, as far as the lists know the words, and they know
     few: 3 of 20 made-up sentences on one's health. "I am pregnant" and "I have a heart condition" would
     be sent, and a draft made.
  3. A monthly spend limit at Anthropic, on a workspace of its own for this key: Claude Console → Spend
     limits → "Workspace limits" (`platform.claude.com/docs/en/manage-claude/workspaces`, "Setting
     workspace limits", read on 2026-12-16). The app limits calls and not money.
- **On**: `ANTHROPIC_API_KEY` and `PROPOSALS_LLM_ENABLED=true` in `.env.prod`, then
  `scripts/mac-prod.sh up` (`restart` would keep the old values). Both are needed. The switch goes to the
  `api` service and, for the button under a program's proposal in the chat, to the `worker`, which has no
  key: with the switch on and no key the button stands there and a press answers that explanations are off
  on this server. A message keeps the buttons it was sent with, so the button comes with the next
  proposals, and after the switch goes off a press of an old one gets the same answer. **The key goes to
  the bot too, where it turns the bot's natural-language questions on** (ADR
  0014): the two share one variable. Check: `scripts/mac-prod.sh logs api | grep proposals_llm_enabled`
  shows a line with the `model`, and `ts_get /v1/proposals` ("Owner checks 39 to 54: keys" above) has
  `"llm_enabled":true`. The switch is for every account: there is no setting per user.
- **Try it first yourself**: no test shows whether a real model's drafts make sense, how often its
  explanations pass the checks, how its Turkish reads or how long it takes (the gate task P9.10 asks for
  these tries). The owner has no daily limit.
- **Off** (the default): `PROPOSALS_LLM_ENABLED=false`, then `scripts/mac-prod.sh up`. Both routes answer
  `404 llm_disabled`. A draft that waits stays and can be approved or rejected, and what was approved
  stays in the program. The weekly reviews are the same either way.
- **What it costs at most**, estimated and not measured: about 0.05 USD a request, with 4,000 tokens in
  and the highest 4,096 out, on `claude-sonnet-5-5` at 2 and 10 USD per million tokens (Anthropic's
  price page, read on 2026-12-16). The SDK may try a second time, so about 0.10 USD a call and, at the
  limit of 10 calls, 1 USD per user and day. The program with the most exercises the API takes sends
  more than twice as many tokens in. Another `ASSISTANT_MODEL` has another price, and so has the model
  Anthropic falls back to when the first one declines. The owner's own calls have no limit.
- **The daily limit**: `PROPOSALS_LLM_DAILY_LIMIT` (10), drafts and explanations together, per user and local
  day, an explanation asked for in the chat among them; a call that failed counts. With 0 only the owner can
  ask. The explanation of a calorie or protein
  target is a fixed text: it costs nothing and counts for nothing.
- **"It did not answer"**: a first draft after a quiet day can end in `503 llm_timeout`, and asking again is
  the answer. Anthropic prepares the form of the answer at its first use and forgets it about a day after
  the last one, and a call has 25 seconds in all; how much of them that takes was not measured. An
  explanation that ends in `503 llm_no_answer` can have been refused by our own checks (`ungrounded`
  below) or by the model; asking again makes another text, and counts again.
- **Watch**: `scripts/mac-prod.sh logs api | grep -e proposal_draft -e proposal_explained -e llm_unavailable`.
  Every line that follows a call has `user_id`, `outcome`, `model` (the one that answered), `llm_in` and
  `llm_out` (tokens, of every attempt) and `duration_ms`; a draft's also `changes` and `left_out_codes`, how
  many changes the rules left out per code. None holds the wish, a change or a text.

  | Line | `outcome` | What it means |
  | --- | --- | --- |
  | `proposal_draft` | `proposed` | a draft waits for the user |
  | | `nothing` | no change stood (`left_out_codes` says why), or the model asked for none |
  | | `program_changed`, `proposal_pending` | the program was edited, or another proposal came, while the model answered; nothing was stored |
  | `proposal_explained` | `explained` | the text was shown |
  | | `ungrounded`, `too_long`, `body`, `slur`, `calorie_punishment` | the text was not shown: a number that was not sent, more than 1200 characters, or a guard rail of ADR 0030 |
  | both | `timeout`, `unavailable` | no answer within 25 seconds, or Anthropic not reached or an error from it; beside it a `warning` `llm_unavailable` with the class of the error, such as `AuthenticationError` for a key it does not take |
  | both | `refused`, `cut_off`, `empty`, `no_json`, `other_form` | the model declined, stopped before the end, or gave nothing that can be read |

  No line is written for the explanation of a target, nor for a refusal before the call (`404`, `409`, `422`,
  `429`): that a wish spoke of pain or distress is about the person.
- **If the key leaks**: "Rotating secrets".

## Accounts

Design: [ADR 0034](decisions/0034-accounts-and-opaque-sessions.md),
[ADR 0035](decisions/0035-tenant-isolation-by-user-id.md), task
[P8.1](tasks/P8.1-accounts-and-sessions.md). Every person has an account (email + password);
every row they own carries their `user_id`. The owner is the one account that can invite, make
reset links and list accounts.

The owner tools run inside the API container (locally: `uv run python scripts/invite.py …` and
`uv run python scripts/owner.py …`, the same commands):

```
scripts/mac-prod.sh compose exec api python -m trainsync.entrypoints.cli owner set-password [--stdin]
scripts/mac-prod.sh compose exec api python -m trainsync.entrypoints.cli owner reset-link EMAIL
scripts/mac-prod.sh compose exec api python -m trainsync.entrypoints.cli invite create [--note TEXT]
scripts/mac-prod.sh compose exec api python -m trainsync.entrypoints.cli invite list
scripts/mac-prod.sh compose exec api python -m trainsync.entrypoints.cli invite revoke ID
```

Links (invite, reset) are built on `DASHBOARD_PUBLIC_URL` (`/register?invite=…`,
`/reset-password?token=…`), so set it in `.env.prod`. The web app opens them directly (P8.13):
`/register?invite=…` (or `/invite/<code>`) prefills the code and leads into onboarding,
`/reset-password?token=…` sets a new password. The owner can also create invites and reset links
in the web's Admin page (P8.14), which only the owner sees.

### Upgrading a single-user install (once, before the first Phase 8 deploy)

1. In `.env.prod`, **before** deploying:
   - `OWNER_EMAIL=<your email>`: migration 0016 gives every existing row to this account and
     fails without it on a database with data; `compose.prod.yml` refuses to start without it.
   - `SERVICE_API_KEYS=<new random key>` (`python -c "import secrets; print(secrets.token_urlsafe(32))"`):
     the bot's key, the only one that may act as a linked user. Required by `compose.prod.yml`.
     Do not reuse a value of `API_KEYS`.
   - `DASHBOARD_PUBLIC_URL` (invite and reset links), optionally `TELEGRAM_BOT_USERNAME` and
     `REGISTRATION_MODE` (default `invite`).
   - Keep `TELEGRAM_NOTIFY_CHAT_ID` / `TELEGRAM_ALLOWED_CHAT_IDS` as they are: migration 0017
     links that chat to the owner (Telegram linking below).
2. In Vercel: remove `TRAINSYNC_API_KEY`, `TRAINSYNC_PUBLIC_API_URL`, `DASHBOARD_PASSWORD` and
   `NEXT_PUBLIC_TZ`, add `OWNER_CONTACT_EMAIL` ([deploy-vercel.md](deploy-vercel.md)); in
   `.env.prod` extend `OAUTH_RETURN_TO_ALLOWLIST` with `<web>/onboarding` and
   `<web>/me/connections` next to `<web>/sync`. The web deploy goes out with the backend deploy.
3. `make deploy` (pre-deploy backup, migrations 0015–0017, smoke test).
4. Set the owner's password (the migration creates the account with an unusable one):
   `scripts/mac-prod.sh compose exec api python -m trainsync.entrypoints.cli owner set-password`.
5. Sign in to the dashboard with `OWNER_EMAIL` and that password; your data and Strava
   connection are there.

On a fresh, empty database no owner exists until `owner set-password` creates it; until then a
request with an `API_KEYS` key answers 503 ("no owner account yet").

### Registration modes

`REGISTRATION_MODE` (`.env.prod`, then `scripts/mac-prod.sh up`); `GET /v1/auth/registration`
shows the current one without auth.

| Mode | Who can register |
| --- | --- |
| `invite` (default) | anyone with an unused, unexpired invite code (`INVITE_TTL_DAYS`, 7) |
| `open` | anyone; registrations per client address stay limited (`REGISTER_MAX_PER_HOUR`, 5) |
| `closed` | nobody; existing accounts keep working |

### Inviting someone

1. `… cli invite create --note "Ayşe"` prints the invite id, the code and the register link.
2. Send the link (it is single-use; the code is stored hashed, so it cannot be printed again).
3. `… cli invite list` shows `open` / `used` / `revoked` / `expired`; `… cli invite revoke ID`
   cancels an unused one. Owner API: `POST|GET /v1/admin/invites`, `DELETE /v1/admin/invites/{id}`.
4. For Strava: the app's athlete capacity must allow the new person
   ([strava-setup.md](strava-setup.md#athlete-capacity-more-than-one-user-phase-8)).

### Resetting a password

There is no email delivery yet (TODO): a person who forgot their password asks the owner.

1. `… cli owner reset-link EMAIL` (or `POST /v1/admin/users/{id}/reset-link`; ids from
   `GET /v1/admin/users`) prints a one-time link, valid `RESET_TTL_MINUTES` (60).
2. Send it over a channel you trust. Using it sets the new password and ends every session of
   that account.
3. The owner's own password: `… cli owner set-password` (also ends the owner's sessions).

Locked out: after `LOGIN_MAX_FAILURES` (5) wrong passwords for one email within
`LOGIN_LOCKOUT_MINUTES` (15) that email is locked for that long, even with the right password;
`LOGIN_MAX_FAILURES_PER_IP` (20) does the same per address. Waiting is the only unlock; the
counters are Redis keys and expire on their own. The gateway adds a coarse 30/min per-IP limit on
`/v1/auth/*` (the `account` route in `deploy/gateway/routes.toml`).

### Export and deletion

- **Export**: the user, signed in, `GET /v1/me/export` (BFF `/api/ts/v1/me/export`): one JSON
  file with every row they own, without any password, token, key or secret or the hash of one (ADR 0037).
- **Deletion**: the user, `DELETE /v1/me` with their password (BFF `DELETE /api/account`). The
  account is soft-deleted at once (sessions revoked, Telegram unlinked, the health token and the Hevy
  key deleted), then the worker's
  `purge_user` job deauthorizes Strava (best effort) and deletes every row of the account. The
  email can register again after the purge. Check it:
  `scripts/mac-prod.sh logs worker | grep purge_user`.
- There is no owner command to delete someone else's account, and the owner account cannot be
  deleted through the API. Rows already in backups stay there until retention removes them
  (6 months, Backups and restore).

## Telegram linking

Design: [ADR 0036](decisions/0036-telegram-per-user-and-acting-as.md), task
[P8.4](tasks/P8.4-telegram-per-user.md). One bot serves everyone; a chat belongs to the account
it is linked to (`telegram_chats`, one chat per account).

- **Linking**: signed in, the user asks for a code (`POST /v1/me/telegram/code`, BFF
  `/api/ts/v1/me/telegram/code`): 8 characters, valid `TELEGRAM_LINK_CODE_TTL_MINUTES` (10),
  single use. They send `/link CODE` to the bot. With `TELEGRAM_BOT_USERNAME` set the answer also
  has a `t.me` link that opens the bot. `/unlink` in the chat, or `DELETE /v1/me/telegram`,
  removes the binding; linking a new chat replaces the old one.
- **Unknown chats** get one hint, "link your account at `DASHBOARD_PUBLIC_URL`", and nothing
  else runs (logged as `bot_chat_unlinked` with the `chat_id`).
- **The bot's key**: the bot calls the API with the first of `SERVICE_API_KEYS` (or
  `BOT_API_KEY`) plus `X-Acting-User: <user id>` for a linked chat. The API honours that header
  only from a service key; the public gateway strips it, and `make prod-check` proves it never
  reaches the API from outside. The chat → user lookup is cached in the bot for
  `BOT_CHAT_CACHE_S` (60 s); for the press of a button it asks anew (P9.9).
- **Bootstrap chat**: migration 0017 links `TELEGRAM_NOTIFY_CHAT_ID` (else the first of
  `TELEGRAM_ALLOWED_CHAT_IDS`) to the owner and moves that chat's `chat_settings` (language,
  profanity) into the owner's `user_settings`. Afterwards both variables are only the owner's
  fallback for stack alerts; other people link with a code. Check:
  `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "select * from telegram_chats"`.
- **Schedules**: check-ins, reminders and coach messages go per user to their linked chat, at
  times from their `user_settings` in their time zone; an account without a linked chat gets
  none. The assistant answers at most `ASSISTANT_DAILY_LIMIT` (50) questions per user per local
  day (the owner is exempt), on top of `ASSISTANT_RATE_LIMIT_PER_HOUR` per chat.

## Rotating secrets

All secrets live in `.env.prod` (and, for the web app, in Vercel's environment). After changing
`.env.prod`, run `scripts/mac-prod.sh up`: compose recreates the containers with the new values
(`restart` would keep the old ones). Nothing here needs a code change.

| Secret | How to rotate | Effect |
| --- | --- | --- |
| `API_KEYS` (owner tooling) | add the new key: `API_KEYS=<new>,<old>`; `mac-prod.sh up`; switch your scripts and monitors to the new one; then remove the old one from `API_KEYS` and `mac-prod.sh up` | no downtime: both keys work in between; the web holds no key |
| `SERVICE_API_KEYS` (the bot) | replace it, `mac-prod.sh up` (recreates api and bot together; the bot uses the first service key) | a few seconds of bot errors while the containers restart. Rotate at once if it leaks: it can act as any user (ADR 0036) |
| `TOKEN_ENCRYPTION_KEY` | put the new key first: `TOKEN_ENCRYPTION_KEY=<new>,<old>` (the first encrypts, all decrypt); `mac-prod.sh up`; Strava tokens are re-encrypted with the new key whenever they are refreshed (every few hours while syncs run); after a day, drop the old key. Hevy keys are encrypted with the same key and are never re-encrypted (only saving a key writes one, ADR 0040): keep the old key until every Hevy user has saved their key again on the Hevy card | if you drop the old key too early, an athlete whose tokens were not refreshed must reconnect Strava, and every Hevy job of a user who has not saved their key again ends with an error until they do |
| `STATE_SIGNING_KEY` | replace it; `mac-prod.sh up` | only an OAuth login started in the minutes before fails; start it again |
| `STRAVA_CLIENT_SECRET` | "Reset" on strava.com/settings/api, put the new value in `.env.prod`, `mac-prod.sh up` | token refreshes fail until the new value is in; existing access tokens keep working until they expire |
| `STRAVA_WEBHOOK_VERIFY_TOKEN` | change it, `mac-prod.sh up`, then `strava-subscription.py delete` and `create` (Strava checks it only when subscribing) | none |
| `POSTGRES_PASSWORD` | `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "ALTER USER trainsync PASSWORD '<new>'"`, then set it in `.env.prod`, `mac-prod.sh up` | the app reconnects with the new password |
| `TELEGRAM_BOT_TOKEN` | BotFather → `/revoke`, new token into `.env.prod` (and the GitHub secret for uptime alerts: `gh secret set TELEGRAM_BOT_TOKEN`), `mac-prod.sh up` | the bot is silent until the new token is in |
| `ANTHROPIC_API_KEY` | a new key in the Claude Console into `.env.prod`, `mac-prod.sh up`, then delete the old one there | the bot's questions and, where they are on, the drafts and explanations fail until the new value is in. Two services hold it, `bot` and, since P9.7, `api`, the one the internet reaches |
| `DASHBOARD_SESSION_SECRET` (Vercel) | change in Vercel → redeploy | every browser cookie becomes unreadable: everyone signs in again (the API sessions behind them expire on their own) |
| A user's password or sessions | the user: change the password (`POST /v1/me/password`, ends every other session) or sign out one session (`DELETE /v1/me/sessions/{id}`); the owner: a reset link (Accounts) | a reset ends every session of that account, and not its health token (next row) |
| A user's health token (Apple Health, P9.2) | the user: `POST /v1/me/apple-health/token` makes a new one, `DELETE` on the same path removes it; the commands are in [apple-health-shortcut.md](apple-health-shortcut.md), sections 3 and 9. Nobody can do it for another user | the old one is refused from that moment on, so nothing comes in until the new value is in the Shortcut. A leaked one can write samples as that user and reads nothing but the counts of what it sent; samples it wrote are deleted one by one (`DELETE /v1/body/measurements/{id}`), a day's total not at all |
| Backup age key (`BACKUP_AGE_RECIPIENT` / identity) | see "Backups and restore": new key pair, new recipient in `.env.prod`; **keep the old identity** as long as backups made with it are within retention (6 months) | old backups still need the old identity to restore |
| Demo key (`.env.demo`) | change it, `docker compose --env-file .env.demo -f compose.demo.yml up -d` | tooling only; the demo account's password is public and fixed in the seed |

**The health checks have no token**, so nothing of theirs needs rotating: `/health/live` and
`/health/ready` are public through the gateway (ADR 0022) and answer only `ok`/`fail` per dependency;
the uptime workflow (Alerts) uses them without credentials. A user's *health token* is another thing: it
lets their iPhone send Apple Health samples, and its row is in the table above.

## Coach (intensity, timed messages)

Design: [ADR 0030](decisions/0030-coach-intensity-and-guardrails.md), task
[P6.11](tasks/P6.11-coach-intensity.md).

- **Intensity**: `BOT_INTENSITY=normal` (default) or `savage`, set in `.env.prod` by the owner
  himself, then `scripts/mac-prod.sh up` (recreates bot and worker). Since Phase 8 this is the
  default; each user's `user_settings` (tone, intensity, profanity, …; `PATCH /v1/me/settings`)
  overrides it for that user (ADR 0036). Savage needs
  `BOT_TONE=hardcore` and works in both chat languages; it is an explicit opt-in to unrestricted profanity and
  brutal roasting of excuses and missed work, in the coach lines and in the assistant (whose
  system prompt says the user asked for it). The worker and bot log `intensity` at startup.
- **Guardrails** (every intensity and profanity level, in code and in the assistant prompt):
  never body, weight or appearance; no slurs; distress (guilt spiral, threw up, haven't eaten,
  self-hate, binge talk) → a calm, supportive reply without swearing that names
  `EMERGENCY_NUMBER` (default 112); pain, injury, illness,
  dizziness, chest pain → no roast, rest / see a doctor; never burn-it-off, punishment cardio,
  skipped meals or eating below the nutrition target. Profanity is not filtered.
- **Food rule** (savage, ADR 0032): junk, sugar, soft and energy drinks, fast or fried food,
  alcohol, cigarettes and staying up late in the chat, and `/eat` logs with more than
  `HIGH_SUGAR_PER_100G` (22.5 g) sugar per 100 g or NOVA group 4, or that take the day's *free*
  sugar past `SUGAR_LIMIT_G` (50 g), get a `food_roast` line about the choice, one concrete move
  (portion, swap, log it now) and the day's kcal target unchanged. Free sugar = sweets, desserts,
  sugary drinks and NOVA 4 foods; fruit, vegetables and plain dairy never count and are never
  roasted for sugar. Sugar, NOVA and the food group come from Open Food Facts (`categories_tags`)
  or a manual food (`food_group`).
- **Soft mode**: `/yumusak` in the chat → normal intensity for 24 h; `/sert` → back. It is the
  Redis key `coach:soft:<user id>` (TTL 24 h), shared by bot and worker:
  `scripts/mac-prod.sh compose exec redis redis-cli ttl coach:soft:<user id>`.
- **Timed messages** (worker, per user to the user's linked chat; off without a bot token, or with
  `COACH_MESSAGES_ENABLED=false`): on a scheduled program day 30 min before the start, at the
  start, +30 and +90 min nudges and a "missed" message at +180 min, each only while no workout
  was started that local day; a workout start line; "rest is over" when the planned rest after
  the last set has passed; an "under target" line once per exercise per workout; a summary and
  verdict at finish. Workouts started by the evening check-in get none of the live messages.
- **Schedule**: a program day's `weekday` (0 = Monday) and `start_time` are set through the API
  (`PUT /v1/training/programs/{id}`, fields on each day); without them the days follow a default
  spread (3 days → Mon/Wed/Fri, 4 → Mon/Tue/Thu/Fri, …) at `WORKOUT_REMINDER_TIME` (18:00).
- **Quiet hours**: `QUIET_HOURS=23:00-07:00` (the default; per user in `user_settings`, in the
  user's time zone, `CHECKIN_TZ` for a new account): no proactive coach message;
  one that falls in the window is dropped, not delayed. Replies to your own messages still come.
- **Own lines**: copy `config/messages.local.example.yaml` to `config/messages.local.yaml`
  (git-ignored; mounted read-only into bot and worker), add lines per category under `tr:` and
  `en:` (a top-level `punchline_en` list goes into both languages; categories at the top level,
  the first format, count as Turkish), then
  `scripts/mac-prod.sh restart bot` and `… restart worker`. They are sent verbatim; a line that
  breaks a guardrail is dropped at startup and logged as `coach_local_line_dropped`
  (`scripts/mac-prod.sh logs bot | grep coach_local`).
- **Where the state lives**: sent messages are `notifications` rows (`coach_*` kinds, idempotent);
  the last 10 lines per category are Redis lists `coach:recent:<category>` (rotation).

## Bot language (/lang)

Design: [ADR 0031](decisions/0031-runtime-bot-language.md), task
[P6.12](tasks/P6.12-bot-language.md).

- `/lang` in the chat shows "Türkçe" / "English" buttons; `/lang tr` and `/lang en` switch
  directly. The confirmation comes in the new language. Command names and `/help` stay English.
- The choice is `user_settings.lang` of the chat's linked user (part of the database backups;
  `chat_settings` moved there in migration 0017), so it survives restarts and redeploys. No
  value: `BOT_LANG` from `.env.prod`, which stays the default. The dashboard writes the same
  field (`PATCH /v1/me/settings`).
- Everything follows it: replies, check-in, coach lines (savage/tr or savage/en), the assistant,
  and the worker's reminders, notifications and stack alerts (read at send time, no restart). The
  host uptime check (`ops/uptime.py`) stays English.
- Check or reset it:
  `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "select user_id, lang, profanity from user_settings"`;
  `update user_settings set lang = null` returns everyone to `BOT_LANG` (the bot caches a chat's
  settings for `BOT_CHAT_CACHE_S`, 60 s; `scripts/mac-prod.sh restart bot` drops it at once).

## Profanity (/swear)

Design: [ADR 0032](decisions/0032-food-roast-profanity-level-and-distress.md), task
[P6.13](tasks/P6.13-food-roast-and-profanity.md).

- `BOT_PROFANITY=roast` (default) swears only in the savage lines; `max` swears in every savage
  message: confirmations, reminders, check-in questions, summaries, praise, errors (a rotated
  `max_opener` line in front of messages that carry no savage line) and the assistant (its
  system prompt). It only applies while savage is in effect: not with `BOT_INTENSITY=normal`,
  not in `/yumusak`.
- `/swear` in the chat shows "max" / "roast" buttons; `/swear max` and `/swear roast` switch
  directly. The choice is `user_settings.profanity` of the linked user (backed up with the
  database); no value = `BOT_PROFANITY`. The worker reads it at send time, like the language.
- Calm replies to pain and distress never get an opener or a swear word, in any mode.
- Own max lines: a `max:` section inside `tr:` / `en:` in `config/messages.local.yaml` (same
  categories plus `max_opener`), and a top-level `punchline_en_max` for both languages.
- Check or reset it:
  `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "select user_id, profanity from user_settings"`;
  `update user_settings set profanity = null` returns everyone to `BOT_PROFANITY` (then
  `scripts/mac-prod.sh restart bot` to drop the bot's cache).

## Progress digests

Design: [ADR 0038](decisions/0038-progress-stats-aggregation.md), task
[P8.11](tasks/P8.11-stats-bot-and-digests.md); sequence in
[diagrams §33](diagrams.md#33-sequence--monday-progress-digest-p811-adr-0038).

- **When**: worker cron `digest_tick` every 5 minutes. Every Monday from `STATS_DIGEST_TIME`
  (09:00) in each user's time zone, last week's message goes to the user's linked chat, in the form of
  `/progress`: training, then the trend weight, the calories and the goals (P9.9, ADR 0048; flow 7e in
  [architecture.md](architecture.md) says what each line counts). On the 1st, last month's summary, in
  the form of `/stats month`. In the user's language and tone.
- **Once**: each digest is a `notifications` row (`stats_digest_week` / `stats_digest_month`,
  object id = first day of the period, `yyyymmdd`) claimed before sending, so restarts and
  overlapping ticks never send it twice. A period with nothing trained, logged or checked in is
  claimed and not sent. A definite send failure releases the claim (the next tick retries); a
  timeout after sending keeps it. A user whose chat was unlinked, or linked to somebody else, since
  the tick began gets nothing, and the claim is released too (P9.9).
- **Quiet hours**: a digest that falls in the user's quiet hours waits until they end (same local
  day), unlike the coach's timed messages, which are dropped.
- **One user off**: `stats_digest_enabled: false` in `PATCH /v1/me/settings` (null = the
  environment default). Everyone off: `STATS_DIGEST_ENABLED=false` in `.env.prod`, then
  `scripts/mac-prod.sh up` (recreates the worker; startup logs `digests=false`). Without
  `TELEGRAM_BOT_TOKEN` they are off anyway. Since P9.9 both switches also cover the messages for
  proposals (next section): nobody can have the one without the other.
- **Before the first deploy with P9.9**: Monday's message and `/progress` carry the trend weight and the
  goals through Telegram, whose servers can read a bot's messages. The privacy page of the web says so
  since P9.21: deploy the web with it.
- **Look**: `scripts/mac-prod.sh logs worker | grep digest_` (`digest_sent`,
  `digest_send_failed`, `digest_delivery_unknown`; `digest_goal_failed`, an `error`: one goal could not
  be worked out, the message went out without it, and the line has `user_id`, `goal_id` and the type of
  the error);
  `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "select user_id, kind, object_id, sent_at from notifications where kind like 'stats_digest_%' order by sent_at desc limit 20"`.
- **Metrics**: `notifications_total{channel="telegram", outcome="digest_<outcome>"}` (sent,
  empty, quiet, duplicate, unlinked, failed, unknown) on the worker; `stats_cache_total{outcome}` (`hit`,
  `miss`, `error` = Redis unavailable, computed instead) on the API and the worker for the
  statistics cache of windows of `STATS_CACHE_MIN_DAYS` (180) or more. A stale cache entry needs
  no action: any write bumps the user's data version and the old key expires after
  `STATS_CACHE_TTL_S`.

## Proposals in the chat

Design: [ADR 0048](decisions/0048-proposals-in-the-chat-one-weekly-message.md), task
[P9.9](tasks/P9.9-bot-weekly-review.md); flow 7g in [architecture.md](architecture.md), "In the chat",
and [diagrams §43](diagrams.md#43-sequence--a-proposal-in-the-chat-p99-adr-0048).

- **When**: worker cron `proposal_tick` every 5 minutes. What a weekly review proposed, or applied by
  itself, goes to the user's linked chat at the next tick, after the end of their quiet hours, and at the
  latest on the day after the review. What was decided, has expired or is stale by then is not sent.
- **Once**: one `notifications` row per proposal (`proposal`, object id = `proposals.id`), claimed before
  the send. A definite failure releases it and the next tick tries again; a timeout after sending keeps
  it. Nothing stays claimed for a user whose chat was unlinked, or linked to somebody else, since the
  tick began: they get it in the chat they link next, if that is in time. A worker that dies between
  the two loses the message: the proposal still waits (`GET /v1/proposals?status=pending`).
- **Off**: the digests' switches (above).
- **A press** of a button goes from the bot to the API as the user the chat is linked to at that moment.
  The bot decides nothing; the API's own lines are `proposal_decided` and `proposal_refused`.
- **The link to the web** stands in a message only while `DASHBOARD_PUBLIC_URL` begins with `https://`. It
  opens the web's inbox, `/proposals` (P9.21).
- **An explanation** (only with the switch of "Drafts and explanations by a language model" above) comes
  up to half a minute after its press, beside the bot's loop. The Redis key
  `bot:explained:<user id>:<proposal id>` keeps a second press from paying for a second one: 60 seconds
  while it is asked for, 8 days once the text was sent, gone when none was. What a call cost and why a text
  was not shown is in the API's line `proposal_explained`.
- **Look**: `scripts/mac-prod.sh logs worker | grep -E 'proposal_(sent|send|delivery|message)'` and
  `scripts/mac-prod.sh logs bot | grep -E 'bot_(proposal|button|goal|later|chat|reply|read)'`. No line holds
  a change, a target, a weight or a text.

  | Process | Line | Level | What it means |
  | --- | --- | --- | --- |
  | worker | `proposal_sent` | `info` | announced, with `user_id`, `proposal_id` and `kind` |
  | | `proposal_send_failed` | `warning` | Telegram refused it or was down; the next tick tries again. A chat that blocked the bot writes one at every tick outside the quiet hours, until the day after the review ends |
  | | `proposal_delivery_unknown` | `warning` | no answer after it was sent; not tried again |
  | | `proposal_message_failed` | `error` | one message could not be made; the others went out. With the type of the error |
  | bot | `bot_proposal` | `info` | a press and its `outcome`: `approved`, `rejected`, `decided` (before), `stale`, `no_fit`, `gone`; of an explanation `explained` once its text was sent, `gone`, or the API's code (`llm_daily_limit`, `llm_timeout`, `llm_unavailable`, `llm_no_answer`, `llm_disabled`) |
  | | `bot_chat_changed` | `info` | an explanation or its refusal was not sent: since the press the chat was unlinked or linked to another user |
  | | `bot_reply_failed`, `bot_read_api_failed` | `warning` | Telegram did not take a message, also under a flood limit that outlasts the client's tries, or the API was not reached; not only for proposals. Such a message is lost, and the bot goes on. After an explanation the next press asks again |
  | | `bot_later_failed` | `error` | an explanation ended in an error that no code expected, named by its type; the bot goes on |
  | | `bot_button_ack_failed`, `bot_buttons_not_removed` | `info` | Telegram did not take the toast, or left the buttons on; a press of an old button changes nothing |
  | | `bot_goal_failed` | `warning` | `/progress` without one goal, which the API answered with an error |

  `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "select p.id, p.user_id, p.kind, p.status, p.review_date, n.sent_at from proposals p left join notifications n on n.kind = 'proposal' and n.object_id = p.id and n.user_id = p.user_id where p.source = 'rules' order by p.id desc limit 20"`
  shows which were announced.
- **Metrics**: `notifications_total{channel="telegram", outcome="proposal_<outcome>"}` (sent, quiet,
  duplicate, unlinked, failed, unknown) on the worker; `quiet` counts every tick that a proposal waits.

## Owner checks

Manual checks only the owner can perform. Each one stays PENDING until the owner runs the
command and pastes the output here with the date. Never fill in output that was not produced by
that command on the Mac.

| # | Check | Command | Status | Date | Output |
| --- | --- | --- | --- | --- | --- |
| 1 | Docker Desktop starts at login | Docker Desktop → Settings → General → enable "Start Docker Desktop when you sign in", then `grep -o '"AutoStart": *[a-z]*' ~/Library/Group\ Containers/group.com.docker/settings-store.json` | PENDING | | (agent read-only look on 2026-10-18: `"AutoStart": false`) |
| 2 | No sleep on power | `sudo pmset -c sleep 0 disksleep 0` (if needed), then `pmset -g custom \| sed -n '/AC Power/,$p'` | PENDING | | |
| 3 | Login after reboot (FileVault / automatic login) | decide (see Reboot), then `fdesetup status` and `defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser` | PENDING | | |
| 4 | `.env.prod` filled in | `cp .env.prod.example .env.prod && chmod 600 .env.prod`, fill it in, then `ls -l .env.prod` | PENDING | | |
| 5 | LaunchAgent installed | `scripts/mac-prod.sh install-agent && launchctl print gui/$(id -u)/com.trainsync.stack \| head -5` | PENDING | | |
| 6 | Doctor clean | `scripts/mac-prod.sh doctor` | PENDING | | |
| 7 | Reboot test | the Reboot test procedure above | PENDING | | |
| 8 | Funnel prerequisites (MagicDNS, HTTPS certificates, `funnel` node attribute) | Tailscale admin console, then `tailscale funnel status` | PENDING | | (agent read-only look on 2026-10-18: Tailscale up as `trainsync`, `No serve config`) |
| 9 | Funnel on | `scripts/funnel.sh on && scripts/funnel.sh status` | PENDING | | |
| 10 | `PUBLIC_API_BASE_URL` set | put the value from `funnel.sh status` into `.env.prod`, `scripts/mac-prod.sh up` (recreates the containers with the new env; `restart` would not), then `grep PUBLIC_API_BASE_URL .env.prod` | PENDING | | |
| 11 | Public check from outside (real URL) | `make public-check URL=https://<host>.<tailnet>.ts.net` | PASS | 2026-10-18/19 | owner: 16/16 OK, but run from the Mac over the tailnet (not public proof, see Funnel → Known issues). External proof: check-host.net HTTP check, Funnel relays 185.40.234.75 and 185.40.234.198 answer 200 from every location; relay 185.40.234.55 resets TLS after ClientHello (Tailscale side, open) |
| 12 | Scheduled public check | `gh variable set PUBLIC_CHECK_URL --body https://<host>.<tailnet>.ts.net && gh workflow run public-check.yml`, then `gh run list --workflow public-check.yml -L 1` | PASS | 2026-10-18/19 | owner: repository variable `PUBLIC_CHECK_URL` set (a workflow run result is not recorded yet) |
| 13 | `gh` can read CI on the Mac | `gh auth status && gh run list --workflow ci -L 1` | PENDING | | |
| 14 | First real deploy | `make deploy`, then `tail -n 1 ~/Library/Logs/trainsync/deploys.log && scripts/deploy.sh status` | PASS | 2026-10-18/19 | owner: first `make deploy` of d3e1af2 succeeded (deploys.log success line; smoke: ready, `/v1/sync/status`, Telegram `getMe`). Later deploys succeeded too: 4f87a42 (coach, migration 0010) and the PR #6 merge 5dfaf89 (bot language, migration 0011) |
| 15 | Rollback drill | after a deploy with no migrations: `make rollback`, then `tail -n 2 ~/Library/Logs/trainsync/deploys.log && scripts/mac-prod.sh status`; then `make deploy` again | PENDING | | |
| 16 | Strava API application (P7.7) | follow [strava-setup.md](strava-setup.md) §1, then `grep -c '^STRAVA_CLIENT_' .env.prod` (expect 2) | PASS | 2026-10-18/19 | owner: Strava API application created, client id and secret in `.env.prod` |
| 17 | Real Strava connected, backfill done (P7.7) | `curl -s -H "X-API-Key: <key>" "$PUBLIC_API_BASE_URL/v1/sync/status"` after connecting (strava-setup.md §2) | PASS | 2026-10-18/19 | owner: account connected, backfill done, 79 activities |
| 18 | Webhook subscription (P7.7) | `uv run python scripts/strava-subscription.py create` then `… view` (strava-setup.md §3) | PASS | 2026-10-18/19 | owner: subscription id 377572 |
| 19 | A real webhook arrives (P7.7) | edit an activity title on strava.com, then `curl -s -H "X-API-Key: <key>" "$PUBLIC_API_BASE_URL/v1/activities?limit=1"` | PASS | 2026-10-18/19 | owner: a real `update` webhook processed end to end in about 1 s |
| 20 | Vercel project and env (P7.6) | follow [deploy-vercel.md](deploy-vercel.md) §1–3; paste `vercel env ls` (or a screenshot list of names per environment, no values) | PENDING | | |
| 21 | Production on Vercel shows real data (P7.6) | open `https://<project>.vercel.app`, log in; record the dashboard's activity count and `curl -s -H "X-API-Key: <key>" "$PUBLIC_API_BASE_URL/v1/stats/summary"` count | PENDING | | |
| 22 | Preview shows demo data, CSRF passes on Vercel (P7.6) | open a PR preview, sign in as `demo@trainsync.invalid` / `trainsync-demo`, log one set in /training (expect 403 "demo" from the read-only demo, not "cross-origin") | PENDING | | |
| 23 | Uptime variables and secrets (P7.8) | `gh variable set UPTIME_URL --body https://<host>.<tailnet>.ts.net && gh variable set UPTIME_DEMO_URL --body https://<host>.<tailnet>.ts.net:8443 && gh secret set TELEGRAM_BOT_TOKEN && gh secret set TELEGRAM_ALERT_CHAT_ID` (each `gh secret set` prompts for the value, so it stays out of the shell history), then `gh variable list && gh secret list` | PENDING | | |
| 24 | Uptime workflow runs (P7.8) | `gh workflow run uptime.yml`, then `gh run list --workflow uptime.yml -L 1` and `gh run view <id> --log \| grep 'uptime:'` | PENDING | | |
| 25 | Uptime drill (P7.8) | Alerts → Testing the alerts: stop the gateway for 35 min; paste the DOWN and RECOVERED messages (time + text) | PENDING | | |
| 26 | Stack alert drill (P7.8) | Alerts → Testing the alerts: `ALERT_BACKUP_MAX_AGE_HOURS=0.01`, then back; paste both messages and `scripts/mac-prod.sh compose exec redis redis-cli get alert:backup_stale` | PENDING | | |
| 27 | Demo stack running (P7.9) | `cp .env.demo.example .env.demo && chmod 600 .env.demo`, set `DEMO_API_KEY`, then `docker compose --env-file .env.demo -f compose.demo.yml up -d --build && docker compose --env-file .env.demo -f compose.demo.yml ps` | PENDING | | |
| 28 | Demo public on :8443 (P7.9) | `scripts/funnel.sh on all && curl -s -o /dev/null -w '%{http_code}\n' -H "X-API-Key: <demo key>" https://<host>.<tailnet>.ts.net:8443/v1/activities` (expect 200) and the same with `-X PUT …/v1/nutrition/profile` (expect 403) | PENDING | | |
| 29 | Preview shows the demo, README link filled in (P7.9) | decide preview protection ([deploy-vercel.md](deploy-vercel.md) §3), open the preview URL logged out of Vercel, log in with `trainsync-demo`, confirm demo data (program "Upper/Lower 4-day"); put the URL into README "Live demo" | PENDING | | |
| 30 | Coach intensity chosen (P6.11) | set `BOT_INTENSITY` (and, for savage, `BOT_TONE=hardcore`) in `.env.prod`, `scripts/mac-prod.sh up`, then `scripts/mac-prod.sh logs bot \| grep bot_startup` (shows `intensity`) | PENDING | | |
| 31 | Program days scheduled (P6.11) | set `weekday` / `start_time` on the active program's days (API), then wait for the 30-minute reminder on the next training day | PENDING | | |
| 32 | Bot language switch (P6.12) | in the chat: `/lang`, press "English", then `/week` (English); `/lang tr`, `/week` (Turkish); `scripts/mac-prod.sh restart bot`, `/week` (still Turkish) | PENDING | | |
| 33 | Gateway logs carry no webhook secret (ops-fixes) | after deploying it: `scripts/mac-prod.sh compose logs gateway \| grep -c -e verify_token -e X-Api-Key` (expect 0); if older logs left the Mac, rotate `STRAVA_WEBHOOK_VERIFY_TOKEN` | PENDING | | |
| 34 | Prod commands without `TRAINSYNC_TAG` (ops-fixes) | in a fresh shell: `scripts/mac-prod.sh tag && scripts/mac-prod.sh status && make backup-now && make restore-check` | PENDING | | |
| 35 | Public check from outside the tailnet (ops-fixes) | from a device off the tailnet: `make public-check URL=…` shows no `NOT A PUBLIC CHECK`; or `gh workflow run public-check.yml` and `gh run list --workflow public-check.yml -L 1` | PENDING | | |
| 36 | Profanity switch (P6.13) | with `BOT_INTENSITY=savage`: `/swear max`, then `/kcal` (an opener line on top), `/swear roast`, `/kcal` (none); `scripts/mac-prod.sh restart bot`, `/kcal` (still none) | PENDING | | |
| 37 | Food roast and sugar data (P6.13) | in savage: "bu akşam baklava yiyeceğim" (a roast, one move, the day's target); `/eat` a high-sugar product found through Open Food Facts (a roast after the log line) | PENDING | | |
| 38 | Distress reply (P6.13) | in max: "bugün hiçbir şey yemedim" → the calm reply, no swearing, no roast | PENDING | | |
| 39 | Phase 9 migrations deployed (P9.19) | after `hevy` is merged into `main`, with Hevy still off: the two queries of "Before the first Phase 9 deploy" (`(0 rows)`, then a count and no `ERROR`), then `make deploy`, `scripts/deploy.sh status` and `scripts/mac-prod.sh compose --profile migrate run --rm -T migrate alembic current` (expect `0032 (head)` since P9.3, `0031 (head)` before it; with P9.2 in it, check 55 says what comes first, and with P9.3 check 68) | PENDING | | |
| 40 | Hevy on in production (P9.19) | `HEVY_ENABLED=true` in `.env.prod`, `scripts/mac-prod.sh up`, then `ts_get /v1/me/hevy` (Hevy section, "Owner checks 39 to 54: keys"): expect `{"detail":"hevy_not_connected"}`, not `{"detail":"Not Found"}` | PENDING | | |
| 41 | The real key connects (P9.19 scope item 5) | Me → Connections → the Hevy card: paste your key, "Connect Hevy"; then `ts_get /v1/me/hevy`: `"status":"active"`, your Hevy username, and no field that holds the key | PENDING | | |
| 42 | Imported count equals Hevy's count (scope item 5) | once the card says "History imported": `ts_get /v1/sync/status` (`hevy.workouts`, `hevy.first_import.finished_at` set) and `hevy_get /v1/workouts/count` (`workout_count`): the two numbers are equal | PENDING | | |
| 43 | An edit and a delete at Hevy are mirrored (P9.19) | **writes to your real Hevy account: a test workout, edited and then deleted.** Save a short workout in the Hevy app; after the next sync (`HEVY_SYNC_INTERVAL_MINUTES`, 15) it is in Training → History with the "Hevy" badge. Change a set's weight in the app: after the next sync the workout shows the new weight. Delete it in the app: after the next sync it is gone. `ts_get /v1/sync/status` shows `hevy.last_synced_at` after each change | PENDING | | |
| 44 | Built-in map coverage (scope item 5, P9.13) | after the first import, the links of the templates your imported workouts use, by origin (the share of `builtin` is the coverage; `pending` are built-ins outside the map): `scripts/mac-prod.sh compose exec postgres psql -U trainsync -c "SELECT l.origin, count(*) AS templates FROM hevy_exercise_links AS l WHERE l.user_id = (SELECT id FROM users WHERE role = 'owner') AND l.hevy_template_id IN (SELECT e->>'exercise_template_id' FROM hevy_workouts AS w, jsonb_array_elements(w.raw->'exercises') AS e WHERE w.user_id = l.user_id) GROUP BY l.origin ORDER BY l.origin"`, and `ts_get /v1/me/hevy` (`exercise_links`) | PENDING | | |
| 45 | `/webhooks/hevy` answers 401 from outside (scope item 5) | from a device off the tailnet: `curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{"workoutId":"x"}' https://<host>.<tailnet>.ts.net/webhooks/hevy` (expect `401`; `404` means Hevy is off) | PENDING | | |
| 46 | The key page and the webhook form (P9.18) | signed in on hevy.com in a browser: the URL of the page with "Generate API Key" (is it `https://hevy.com/settings?developer`?), whether that page has a webhook form, and its field labels. No key and no screenshot of one goes here. The answers update `docs/research/hevy-key-page-and-webhook-form.md` and the card's text (a later task) | PENDING | | |
| 47 | Webhook saved at Hevy; a real workout arrives once, with its summary (scope item 5, P9.15) | **writes to your real Hevy account: a webhook, and a workout saved in the app.** The card → Webhook → "Create webhook secret"; paste the URL and the header value into Hevy's form (check 46) and save; save a short workout in the app. Then `ts_get /v1/me/hevy` (`last_webhook_at` set), one summary in Telegram, and `scripts/mac-prod.sh logs api \| grep -c hevy_webhook_refused` (expect 0). If deliveries are refused, Hevy may add `Bearer` itself: paste only the part after `Bearer ` and save again; record which form worked | PENDING | | |
| 48 | `make public-check` after the Hevy deploy (P9.15) | from a device off the tailnet: `make public-check URL=https://<host>.<tailnet>.ts.net` (both probes of the `webhooks` route forwarded, no `NOT A PUBLIC CHECK`), or `gh workflow run public-check.yml` and `gh run list --workflow public-check.yml -L 1` | PENDING | | |
| 49 | Routines in the app (scope item 5, P9.17) | **writes to your real Hevy account: a folder, one routine per day of your active program, and a custom template for each exercise Hevy has none for. Hevy's API cannot delete them; they stay until you delete them in the app.** The card → "Send my program to Hevy" on; after a minute `ts_get /v1/me/hevy`: `routines.managed` = the days of your active program, `routines.errors` 0, `routines.pushed_at` set. In the Hevy app: the folder, and one routine per day with its rep ranges and the weights trainsync suggests (`ts_get /v1/training/programs/active/next-day` for the next day) | PENDING | | |
| 50 | The push against the real API (P9.17) | **writes to your real Hevy account, as check 49, and changes one routine.** Before check 49 give the active program a bodyweight exercise that Hevy's library lacks (its template is made as `reps_only`), with a rep range and a suggested weight of 0 or none; after check 49 rename a day (a `PUT` that sends `folder_id`). Then `scripts/mac-prod.sh logs worker \| grep -e hevy_routines_pushed -e hevy_routine_refused -e hevy_template_refused -e HevyBadResponse`: `refused` 0, `templates_created` 1 or more, no refusal line and no `HevyBadResponse`. Right after the first push: `hevy_get "/v1/routines?page=1&pageSize=10"` (the new routines listed; do they carry `created_at`?) and `hevy_get "/v1/routine_folders?page=1&pageSize=10"` (does the folder carry `created_at`?) | PENDING | | |
| 51 | Hevy's per-account limits (P9.17) | not provoked: a routine cannot be deleted through Hevy's API, so a test would leave routines behind. Recorded when it happens: `scripts/mac-prod.sh logs worker \| grep -e hevy_routines_limited -e hevy_call \| grep -e limited -e 429`: the time, the endpoint and the status Hevy answered (the client logs no body), and how many writes the connection had sent in the 5 minutes before | PENDING | | |
| 52 | Body list: order, delete, units (P9.16) | **writes to your real Hevy account: body entries.** In the Hevy app, enter body weights on several dates, then one dated some weeks back after the newer ones exist; save your key again on the card ("Enter a new key", which queues a body read), then `scripts/mac-prod.sh logs worker \| grep hevy_body_synced` (`order`, `read`, `entries`) and whether the back-dated entry is in `ts_get "/v1/body/measurements?kind=weight"`. Delete an entry in the app, if it can: the next line shows `deleted`. A weight entered in lb shows here in kg | PENDING | | |
| 53 | Events feed: order, `since`, a removed template (P9.14) | **writes to your real Hevy account: an edit of an older workout, and a custom template made and deleted.** `hevy_get "/v1/workouts/events?page=1&pageSize=10&since=<ISO time>"`: the order of the events; whether an edit of a workout created days before comes with a `since` after its creation and before the edit (is `updated_at` compared?); whether a `since` equal to a workout's `updated_at` returns it (inclusive?). Make a custom template in the app, delete it, then read every page of `hevy_get "/v1/exercise_templates?page=N&pageSize=100"`: is it still listed? | PENDING | | |
| 54 | A workout without `end_time` (P9.14) | nothing to provoke: after the first import and for some days, `ts_get /v1/sync/status`: `hevy.first_import.finished_at` set and `hevy.last_synced_at` within `HEVY_SYNC_INTERVAL_MINUTES`. Such a workout shows as an `error` naming `HevyBadResponse` at each interval (`scripts/mac-prod.sh logs worker \| grep HevyBadResponse`) and `first_import.pages_read` stuck below `page_count` | PENDING | | |
| 55 | Migration 0031 deployed, a health token made (P9.2) | **Not before two things outside P9.2 are done: your answer on which weight counts on a day with a typed and a measured one ([architecture.md](architecture.md), "Data model", "Body and goals"), and the web with the privacy page that names the health data from the phone (P9.21, item 9), deployed.** Then `make deploy`, `scripts/deploy.sh status` and `scripts/mac-prod.sh compose --profile migrate run --rm -T migrate alembic current` (expect `0031 (head)`, or `0032 (head)` with P9.3 in the same deploy, as check 68 has it). Make your token with section 3 of [the guide](apple-health-shortcut.md), "The owner of the server", and run its step 5 (expect `no_samples` and `200`); then `ts_get /v1/me/apple-health`: `"token_set":true`, `last_request_at` set, `last_data_at` null | PENDING | | |
| 56 | `make public-check` after that deploy (P9.2) | from a device off the tailnet: `make public-check URL=https://<host>.<tailnet>.ts.net` shows `ok    api: /v1/health/ingest refuses a made-up token (401)` and no `NOT A PUBLIC CHECK`; or `gh workflow run public-check.yml` and `gh run list --workflow public-check.yml -L 1` | PENDING | | |
| 57 | Test A: value, comma, percentage, thousands | sends nothing. A Shortcut with three blocks: the latest Weight, the latest Body Fat Percentage, and the Steps of a day with more than 999 of them, grouped by day; a Text with Value, Unit and Type of each, then Show Result. Run it with the region Türkiye and with United States (Settings, General, Language & Region). Write for each region: point or comma, how many digits after it, body fat as 22.1 or 0.221, a separator in the thousands or none, the units | PENDING | | |
| 58 | Test B: the phone in Turkish | sends nothing. The Shortcut of check 57 with the iPhone's language set to Turkish: is Type still "Weight", or which word; which units. Write down the Turkish names of the actions and settings that section 6 of the guide uses | PENDING | | |
| 59 | Test C: a day's total, and two devices | sends nothing. Find Health Samples for Steps, the last 3 days, Group By Day, Fill Missing off, no filter for a source; a Text with Value, Unit, Start Date (ISO 8601) and Source of each day, then Show Result. Write what the date, the unit and the source of a grouped day look like. With an Apple Watch or another second source: is the total of a whole day that of the Health app, or higher, and by how many percent | PENDING | | |
| 60 | Test D: dictionaries in place of lines | stores nothing but the time of the request. A copy of your Shortcut whose loop makes a Dictionary (type, value, unit, start) of two weights in place of the Text, with the Repeat Results as `samples` in the JSON body, and Show Result at its end. `400` "The field samples holds dictionaries": real objects arrive. `422` with "A line needs at least four parts": texts that contain JSON. If the phone shows no answer: `scripts/mac-prod.sh compose logs api \| grep health_ingest_refused \| tail -n 1` (`status`) | PENDING | | |
| 61 | Test E: a locked phone | a second automation, Time of Day, Run Immediately, with your Shortcut; lock the phone more than 10 minutes before it and leave it alone. Write whether the phone shows a message afterwards, and which. `ts_get /v1/me/apple-health` before and after: neither time moved, no request came; `last_request_at` alone, an empty or a refused one (the line as in check 60 says which); both, Health was readable. Delete the automation | PENDING | | |
| 62 | Test F: a block that finds nothing | first without sending: two blocks, the first for a kind without a value in its days, the second for your weight, then Show Result: does it stop at the first, and what does the phone show. Then in your real Shortcut: put such a block on top, run it by hand, and `ts_get /v1/me/apple-health`: does `last_request_at` stand still. Take the block out again | PENDING | | |
| 63 | The first run by hand reaches production (the last acceptance criterion of P9.2) | the guide, sections 4 to 7. The answer on the phone: `inserted` above 0, `refused` 0, `problems` empty, and in `by_kind` every block you built. Then `ts_get /v1/me/apple-health` (both times set), `ts_get "/v1/body/measurements?limit=5"` (`"source":"apple_health"`, the values and times of the Health app) and `ts_get "/v1/body/daily-totals?kind=steps"`. Write the answer of the ingest, its codes if it has `problems`, and which steps of the guide were not as written | PENDING | | |
| 64 | The same run again | run the Shortcut by hand a second time at once: `inserted` 0, `updated` at most 2 (today's steps and active energy), everything else `duplicate`. If something was inserted again, write its kind and what differs between the two rows of `ts_get "/v1/body/measurements?limit=5"`: the second, the value or the name of the source | PENDING | | |
| 65 | A wrong token, and what the phone shows | put one letter more at the end of the Authorization value in the Shortcut and run it by hand. Write what the phone shows: the text of the `401`, a message of its own, or nothing. `scripts/mac-prod.sh compose logs api \| grep health_ingest_refused \| tail -n 1` has `"reason": "unknown_credential"`. Take the letter out and run it once more (`200`) | PENDING | | |
| 66 | The automation over three days | section 8 of the guide. On three evenings `ts_get /v1/me/apple-health`: is `last_data_at` of that day. And `scripts/mac-prod.sh compose logs --since 24h api \| grep -c '"event": "health_ingest"'`: how many runs a day brings, against the limit of 60 in an hour. Write the iOS version and which of the two ways of section 8 it has | PENDING | | |
| 67 | The steps of a whole day beside the Health app | `ts_get "/v1/body/daily-totals?kind=steps"` after the automation ran on a later day: the total of yesterday or the day before against the same day in the Health app. Write "equal", or how many percent higher or lower. Higher with two devices: choose one source as section 5 of the guide says; the days already sent stay as they are | PENDING | | |
| 68 | Migration 0032 deployed, the folder of the uploads, the route from outside (P9.3) | **Not before check 55's two conditions are met and the web with the privacy page that names the export, what it reads, keeps and deletes (P9.20, item 4), is deployed.** Then `make deploy`, `scripts/deploy.sh status` and `scripts/mac-prod.sh compose --profile migrate run --rm -T migrate alembic current` (expect `0032 (head)`); `scripts/mac-prod.sh compose exec api stat -c '%U %a' /var/lib/trainsync/imports` and the same with `worker` (expect `app 700` from each); `scripts/mac-prod.sh compose logs api \| grep -c health_import_no_origin` (expect `0`); then from a device off the tailnet `make public-check URL=https://<host>.<tailnet>.ts.net`: `ok    health-import: /v1/health/imports/1 forwarded (401)`, `ok    health-import: PUT /v1/health/imports/1/pieces/0 refuses a made-up token (401)` and no `NOT A PUBLIC CHECK` | PENDING | | |
| 69 | Test A: the file of a real export (P9.3) | sends nothing, needs no deploy. Sections 3 and 4 of [the guide](apple-health-import.md) with the iPhone in Turkish: what the Health app calls each step, and which way brought the file to the computer. Then `unzip -l <file> \| grep '\.xml$'`, `unzip -l <file> \| tail -n 1` and `wc -c < <file>`. Write the form of the names (the main XML's, the CDA file's and the folder's, as `<folder>/<name>.xml`), the number of members (against 50,000), the size of the zip (against 1 GiB) and of the main XML (against 4 GiB, and the ratio of the two against 100) | PENDING | | |
| 70 | One import over the Funnel (P9.3) | from your Mac on a network off the tailnet (mobile data), section 5 of [the guide](apple-health-import.md) with your own export, in the Terminal app (zsh and the Mac's own `tail`, `head`, `wc` and `sed`). In the middle of the upload turn the network off for a moment, then paste the block of step 7 again. Before the last piece, in a second window on the Mac that runs production, start the worker's memory, a line every few seconds until Ctrl-C: `while sleep 2; do docker stats --no-stream --format '{{.MemUsage}}' "$(scripts/mac-prod.sh compose ps -q worker)"; done`. Write: the size of the file; from the state of step 8 the time from `created_at` to `uploaded_at` and the speed it gives; whether the upload went on from the server's count after the break; the time from `started_at` to `finished_at`; `state`, `attempts` and `counts` (counts only); the worker's memory before the read and the highest value during it, of its limit of 512 MiB (the test of the read's memory would not see a leak under about 6 MiB, [P9.3](log/P9.3-qa.md)); and every step that was not as written | PENDING | | |
| 71 | The uploads in no backup (P9.3) | the path of Docker Desktop's disk image (Settings → Resources → Advanced, "Disk image location"), then `tmutil isexcluded "<that path>"`: `[Excluded]`, or `[Included]` and Time Machine copies the files of uploads that are under way. Write which, and whether any other copy of the Mac's disk takes the disk image | PENDING | | |
| 72 | Room for the imports on the Mac's disk (P9.3) | Docker Desktop → Settings → Resources → Advanced: the disk image's limit; `docker system df`; `scripts/mac-prod.sh compose exec worker df -h /var/lib/trainsync/imports`. The free space must hold `HEALTH_IMPORT_TOTAL_BYTES` (3 GiB by default) and the staging files of the reads (about 5 % of an unpacked XML); below it the alert `health_import_disk_low` fires. Write the limit and the free space | PENDING | | |
| 73 | Test B: one raw line of five types (P9.3) | sends nothing. From the main XML of check 69: `unzip -p <file> '<folder>/<name>.xml' \| grep -m 1 'type="HKQuantityTypeIdentifierBodyMass"'`, and the same for `LeanBodyMass`, `BodyFatPercentage`, `RestingHeartRate` and `ActiveEnergyBurned`. Write the iPhone's region when it made the file (Settings, General, Language & Region), and each line as its form alone, `unit="kg" value="00.00"`: never a value, a date or a source's name. Then in check 70's `counts`, `left_out` holds no `unit` and no `value_form` for them | PENDING | | |
| 74 | Test C: a weighing by the Shortcut and by the file (P9.3) | after checks 63 and 70, for a weighing that came by the Shortcut and is in the export: `ts_get "/v1/body/measurements?kind=weight&from=<day>&to=<day>"` for its day. Write one row or two, and if two, which part of the key differs, the source's name, the value or the second, as the form (`<name>` against `<name>'s iPhone`, `00.00` against `00.0`) | PENDING | | |
| 75 | Test D: a day's total by the largest source, and the upload from the web (P9.3) | after check 70, on days with two devices (the iPhone and a watch): `ts_get "/v1/body/daily-totals?kind=steps&from=<day>&to=<day + 9>"` beside the Health app's own steps of the same ten days. Write each day as a share, "equal" or "8 % lower", never the numbers. Then the upload from the production web (P9.20). On a computer, Me → Apple Health with the browser's network panel open: the pieces go to `PUBLIC_API_BASE_URL`, not to the web's own domain (the address of a `PUT …/pieces/…`; P9.3's spec, item 5). On the iPhone in Safari, with the file chosen from Files, the three things only the iPhone shows: whether the bar moves within a piece, whether the upload goes on after the screen locked and woke (else what the page shows then), and whether a second tab of the same Safari shows "This upload is being sent from another tab or window of this browser" while the first sends. Write the iOS version, each of the three as yes or no with what the page showed, and each import's `state` and `counts`. The same file sent again stores nothing twice; at most three imports can be opened in 24 hours | PENDING | | |

## Backups and restore

Design: [ADR 0024](decisions/0024-encrypted-pg-dump-backups-with-a-restore-check.md).
The `backup` service of `compose.prod.yml` takes one encrypted `pg_dump -Fc` a day after
`BACKUP_TIME` (03:30 by default, in `BACKUP_TZ`, UTC unless set), keeps 7 daily / 4 weekly / 6 monthly (the
pre-deploy backups of `make deploy` are counted apart: the newest 3 always stay), and
after the backup on `RESTORE_CHECK_WEEKDAY` (7 = Sunday) restores it into a scratch database
and compares row counts. Failures and the weekly result go to Telegram when
`TELEGRAM_BOT_TOKEN` and a chat are set.

Files in `BACKUP_HOST_DIR` (default `~/Library/Mobile Documents/com~apple~CloudDocs/trainsync-backups`):

- `trainsync-YYYYMMDD-HHMMSS[-label].dump.age` — the dump, encrypted to `BACKUP_AGE_RECIPIENT` (UTC time).
- `trainsync-YYYYMMDD-HHMMSS[-label].counts.json` — row counts of the same snapshot.
- `.….partial` — a backup being written; never a backup, cleaned up after an hour.

A dump holds PostgreSQL alone. The files of Apple Health imports (the volume `health-imports`, P9.3) are in no
backup: the backup service does not mount that volume, and an import's file is deleted when the import ends. A
dump does hold the rows of `health_imports`, as every table. Whether Time Machine copies Docker Desktop's disk
image, and with it the volume, is owner check 71.

### One-time setup (owner)

1. Generate the key pair (inside the backup image, nothing to install):
   ```
   mkdir -p ~/.config/trainsync && chmod 700 ~/.config/trainsync
   docker build -t trainsync-backup:keygen -f deploy/backup/Dockerfile .
   (umask 077; docker run --rm --entrypoint age-keygen trainsync-backup:keygen \
     > ~/.config/trainsync/backup-identity.txt)
   grep 'public key' ~/.config/trainsync/backup-identity.txt
   ```
2. Store the whole identity file in the password manager too. Without it no backup can be
   restored. Never put it in iCloud Drive or next to the backups.
3. In `.env.prod`: `BACKUP_AGE_RECIPIENT=age1…` (the public key) and
   `BACKUP_AGE_IDENTITY_FILE=/Users/<you>/.config/trainsync/backup-identity.txt`.
4. `mkdir -p ~/Library/Mobile\ Documents/com~apple~CloudDocs/trainsync-backups` and in Finder
   choose "Keep Downloaded" on that folder (an evicted file cannot be restore-checked).
5. Take the first backup and check it:
   ```
   make backup-now
   make restore-check
   ```

### Everyday commands

```
make backup-now                      # one backup now + retention (LABEL=predeploy to tag it)
make restore-check                   # newest backup → scratch DB → row counts vs the sidecar
scripts/restore-check.sh PATH/trainsync-….dump.age          # a specific backup
scripts/restore-check.sh --identity KEY.txt [PATH]          # with another identity file
scripts/mac-prod.sh compose logs backup
scripts/mac-prod.sh compose run --rm backup prune --dry-run
make restore-check-ci                # CI variant: seeded DB, throwaway key, bad backups must fail
```

### Restoring for real

1. Stop writers: `scripts/mac-prod.sh compose stop api worker bot`.
2. Check the backup first: `scripts/restore-check.sh PATH/trainsync-….dump.age`.
3. Restore into the live database (replaces its contents):
   ```
   scripts/mac-prod.sh compose run --rm \
     -v PATH_DIR:/restore:ro -v ~/.config/trainsync/backup-identity.txt:/run/key:ro \
     --entrypoint bash backup -c \
     'age -d -i /run/key /restore/trainsync-….dump.age | pg_restore --clean --if-exists --no-owner --no-acl -d trainsync'
   ```
4. Start again: `scripts/deploy.sh rollback --restored` after a failed deploy (Deploy and
   rollback), otherwise `scripts/mac-prod.sh up` (migrations run forward from the restored
   revision).

### Owner checks

- [ ] Key pair generated, identity in the password manager and at `BACKUP_AGE_IDENTITY_FILE`.
- [x] `make backup-now` wrote a `.dump.age` + `.counts.json` into iCloud Drive (date, size). PASS 2026-10-18/19 (owner).
- [x] `make restore-check` passed on it (date, output line "row counts match …"). PASS 2026-10-18/19 (owner): 18 tables, row counts match.
- [ ] The container can read the `chmod 600` identity file through Docker Desktop's file
      sharing (`make restore-check` would say "no age identity" otherwise).
- [ ] After the first Sunday: the weekly result arrived on Telegram.
