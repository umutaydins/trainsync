# trainsync

[![ci](https://github.com/umutaydins/trainsync/actions/workflows/ci.yml/badge.svg)](https://github.com/umutaydins/trainsync/actions/workflows/ci.yml)

A self-hosted training app built around my Strava data. A backend keeps a complete,
always-fresh copy of every account's Strava activities in PostgreSQL and serves it through a typed
API; on top of it sit gym training (programs, a phone-first workout screen), food logging and
progress statistics, a mobile-first web app in Turkish and English, and a Telegram coach.
It is multi-user and invite-only: every account has its own data, Strava connection, Telegram
chat and coach settings.

I wanted to run my own analyses on my training history (weekly volume, trends by sport) without
depending on Strava's UI, its availability, or its rate limits every time I query my data, and to
log the gym and the food next to it in one place.

## What it does
- Connects a Strava account via OAuth and backfills the full activity history
- Receives Strava webhooks and applies changes asynchronously (create / update / delete / deauthorize)
- Runs incremental syncs as a safety net for missed webhooks
- Serves activities, weekly stats and progress statistics (periods in your time zone compared with
  the period before) through a typed HTTP API
- A mobile-first web app (Next.js 16, installable PWA, Turkish and English, dark and light):
  Today, Workout, Food, Progress and Me tabs, activities, sync status, onboarding and the owner's
  admin ([Web app](#web-app))
- A Telegram bot that answers `/week`, `/last`, `/stats`, `/progress`, `/status` (and, optionally,
  plain questions through Claude), announces each new activity exactly once, and brings the proposals
  of the weekly reviews with buttons to approve or reject them
- Strength training next to the runs: an exercise library, rule-based program generator,
  double progression with suggested weights, a phone-first workout screen (rest timer, plate
  calculator, installable PWA), progress charts and personal records
- A weekly review of your active program (Phase 9, in the API, the Telegram chat and the web's inbox):
  fixed rules, no LLM, propose changes with the numbers behind them, and nothing in
  the program changes until you approve, except minor changes if you turn that on
- An estimate of what you burn, from your food log and your weight, and once a week a question
  whether your calorie or protein target should move toward your own weight goal (Phase 9: the estimate
  in the API and on the web's Food page, the question in the Telegram chat and the web's inbox). No target
  changes without you, and it is no medical advice
  ([what the limits do not see](#training-and-nutrition-phase-6))
- Changes to your program in your own words, drafted by Claude and judged by the rules, and an
  explanation of any proposal (Phase 9, off by default, in the API and the web's inbox; a program's
  proposal in the Telegram chat has a button for its explanation). It can
  change nothing without you ([what is sent, and what is not](#training-and-nutrition-phase-6))
- Food logging (own foods plus an optional Open Food Facts lookup) with daily and weekly
  summaries and a clearly labelled energy-balance estimate
- An evening check-in in Telegram ("did you train?") that stores the workout or the reason, with
  streaks and adherence on the web
- Invite-only accounts (Phase 8): email + password, per-user data, Strava connection, Telegram
  chat and coach settings; nobody can read another user's rows
- Hevy per user (Phase 9, off unless `HEVY_ENABLED`): connect with your own Hevy API key, and
  your Hevy workouts (read-only here, with a "Hevy" badge) and body measurements come in through
  the events feed and Hevy's webhook; your active program can go back to Hevy as routines with the
  suggested weights ([docs/hevy-setup.md](docs/hevy-setup.md))
- Apple Health by an iOS Shortcut that you build yourself (Phase 9): your weight, body fat, steps and so
  on arrive whenever you open an app you chose, without a native app. No one has tried the guide on a real
  iPhone yet ([Apple Health](#apple-health-phase-9))
- Your Apple Health history from the Health app's export file (Phase 9): sent once from the web app's
  Apple Health page, or from a terminal, in pieces straight to the API that go on after a break or a
  reload, read by the worker and deleted from the server when the import ends. No one has tried it with
  a real iPhone or against the real server yet ([Apple Health](#apple-health-phase-9))

## Screenshots
From the Playwright run (`make web-e2e`) against the compose stack with fake Strava data.

![Progress, all time: period switcher, volume chart, endurance per sport, consistency heatmap](docs/img/dashboard.png)

| Progress on a phone | Progress, dark theme |
|---|---|
| ![Progress at 390 px with the bottom tab bar](docs/img/dashboard-mobile.png) | ![Progress in the dark theme](docs/img/dashboard-dark.png) |

| Workout (plate sheet) | Food | Lifts | Programs |
|---|---|---|---|
| ![Workout screen with the plate calculator over the rest timer](docs/img/workout.png) | ![Food day: kcal and macros](docs/img/nutrition.png) | ![Lifts: e1RM per exercise, weekly volume per muscle, records](docs/img/progress.png) | ![Program builder preview](docs/img/programs.png) |

| Activities | Activity detail | Sync |
|---|---|---|
| ![Activity list with filters and Load more](docs/img/activities.png) | ![Activity detail](docs/img/activity.png) | ![Sync status: backfill run and the Strava rate budget](docs/img/sync.png) |

Hevy on a phone (375 px), from the screenshot test "Hevy screens" (`SCREENSHOTS_DIR` set,
`web/e2e/screenshots.spec.ts`) against the compose stack with `fake-hevy`'s seeded account
`fake-hevy-key-2`: only fake data. In a full-page phone shot the fixed tab bar lies over the middle
of the page.

| Hevy card | Exercise links | A Hevy workout |
|---|---|---|
| ![Me → Connections: the Hevy card, connected, with the import, the links, the routine push switch and the webhook block](docs/img/hevy-connection-light.png) | ![Hevy exercise links: the filter and one link set to not tracked](docs/img/hevy-exercises-light.png) | ![A Hevy workout: the badge, the read-only note and the sets that were not imported](docs/img/hevy-workout-light.png) |
| ![The Hevy card in the dark theme](docs/img/hevy-connection-dark.png) | ![Hevy exercise links in the dark theme](docs/img/hevy-exercises-dark.png) | ![A Hevy workout in the dark theme](docs/img/hevy-workout-dark.png) |

The progress hub on a phone (375 px), from the screenshot test "progress hub screens" (`SCREENSHOTS_DIR`
set, `web/e2e/screenshots.spec.ts`; the files keep the names the test writes) for a made-up
`e2e-…@example.com` account: weigh-ins, a body fat, two workouts, a weight goal and a program with three
versions. Progress is shown over the last three months.

| Progress | Goals | A program's versions |
|---|---|---|
| ![Progress: the goal's bar, and in the Body block the weigh-ins as dots against the trend weight as a line, the dashed goal line, body fat](docs/img/hub-progress-375-light.png) | ![Goals: a weight goal with its bar, its projected date and Change, End, Delete](docs/img/hub-goals-375-light.png) | ![Version history: version 3 back to version 1, version 2, and the way back to a version](docs/img/hub-history-375-light.png) |
| ![Progress in the dark theme](docs/img/hub-progress-375-dark.png) | ![Goals in the dark theme](docs/img/hub-goals-375-dark.png) | ![Version history in the dark theme](docs/img/hub-history-375-dark.png) |

The weekly review, the targets and Apple Health on a phone (375 px), from the screenshot test "weekly review,
targets and Apple Health screens" (`SCREENSHOTS_DIR` set; the files keep the names the test writes) for the
made-up `e2e-review-shots@example.com` account that `scripts/web_e2e.sh` gives a proposal: three accessories
at two sets, one set more proposed for each; the token made through the API, so none is on screen. In a
full-page phone shot the fixed tab bar stands over the page where the screen ended.

| Inbox, waiting | Inbox, two of three approved | Food: the targets card |
|---|---|---|
| ![Proposals: a weekly review's proposal with its reason, a checkbox per change, Approve all, Approve selected and Reject](docs/img/review-inbox-375-light.png) | ![Proposals: nothing waits; the decided proposal, Approved, with the change that was left out and the link to version 2](docs/img/review-decided-375-light.png) | ![Food: the calorie and protein targets card, no estimate yet and what it needs, what a target does not know, a link to the proposals](docs/img/review-targets-375-light.png) |
| ![The inbox in the dark theme](docs/img/review-inbox-375-dark.png) | ![The decided proposal in the dark theme](docs/img/review-decided-375-dark.png) | ![The targets card in the dark theme](docs/img/review-targets-375-dark.png) |

| Me → Apple Health | Me → Coach & reminders |
|---|---|
| ![Apple Health: the Shortcut with the guide's link, the health token with when it was made, Make a new token, Remove token, and the card of the Health history with the guide's link and the file field](docs/img/review-health-375-light.png) | ![Coach & reminders: the Weekly review card with the switch for small program changes, and the digests' switch that covers proposals](docs/img/review-coach-375-light.png) |
| ![Apple Health in the dark theme](docs/img/review-health-375-dark.png) | ![Coach & reminders in the dark theme](docs/img/review-coach-375-dark.png) |

The import of a Health export on a phone (375 px), from the screenshot test "Apple Health import screens"
(`SCREENSHOTS_DIR` set; the files keep the names the test writes) for three made-up `e2e-…@example.com`
accounts, whose imports were made through the API: two with the made-up export of `scripts/web_e2e.sh`, one
with a file that is no zip.

| An upload to go on | Read to its end | A file that is no zip |
|---|---|---|
| ![Your Health history: an upload under way, how much has arrived and until when it can go on, the bar, the file field, Go on and Cancel the import](docs/img/health-import-resume-375-light.png) | ![Your Health history: read to its end, what came in per kind, what a day's total can get wrong, the repeats, Import another file](docs/img/health-import-done-375-light.png) | ![Your Health history: the file could not be read to its end, why, and that nothing of it was stored; Import another file](docs/img/health-import-failed-375-light.png) |
| ![An upload to go on in the dark theme](docs/img/health-import-resume-375-dark.png) | ![Read to its end in the dark theme](docs/img/health-import-done-375-dark.png) | ![A file that is no zip in the dark theme](docs/img/health-import-failed-375-dark.png) |

## Live demo
`https://<project>-git-…vercel.app` (placeholder until the owner fills in the Vercel preview
URL) — sign in as **`demo@trainsync.invalid`** with the password **`trainsync-demo`**.

The demo is a separate, read-only backend with synthetic data: twelve weeks of runs, rides and
a four-day upper/lower gym program, check-ins, food logs, body weight and body fat, a weight and a
running goal, all owned by the demo account and generated by code
([src/trainsync/entrypoints/demo/seed.py](src/trainsync/entrypoints/demo/seed.py), a fixed random seed) and reset every
night. No personal data is in it. The gym days "Upper B" and "Lower B" stand for sessions
logged in Hevy, so those workouts carry the "Hevy" badge and open read-only; the demo has no Hevy
connection or key, and Hevy is off there. The two proposals that wait on `/proposals`, one for the
program and one for the calorie target, are not written by hand: the app's own rules make them from this
data at each reset, and nobody can approve or reject them there. Every write except signing in and out answers
`403 This is a read-only demo.`, so the
buttons that log a set or a meal show that message instead of saving. Design:
[ADR 0028](docs/decisions/0028-read-only-demo-with-a-synthetic-seed.md); running it:
[docs/operations.md](docs/operations.md#public-demo).

## How it stays reliable
- Rate-limit-aware Strava client: reads `X-RateLimit-*` headers, two-priority budget, waits for window reset on 429
- Retries with exponential backoff and jitter, circuit breaker, proactive token refresh with a distributed lock
- Idempotent upserts, resumable backfill checkpoints, deduplicated webhook events, dead-letter retries

See [docs/architecture.md](docs/architecture.md) for flows and the
[failure-modes table](docs/architecture.md#failure-modes-this-design-handles) (each row linked to
the fault test that proves it), and [docs/diagrams.md](docs/diagrams.md) for component,
deployment, ER, class, sequence and state diagrams.

## Architecture
```mermaid
flowchart LR
    strava[("Strava API")]
    you(["API client"])
    browser(["Browser"])
    tg[("Telegram")]
    subgraph web["Web process (Next.js)"]
        pages["Today · Workout · Food · Progress · Me<br/>email login · BFF /api/ts/v1/*"]
    end
    subgraph bot["Bot process"]
        cmds["long polling · /link chats to accounts<br/>/week /last /stats /status · questions"]
    end
    subgraph api["API process (FastAPI)"]
        hooks["POST /webhooks/strava<br/>validate · dedup insert · enqueue"]
        read["/v1/activities · /v1/stats/weekly · /v1/sync/status"]
        auth["/auth/strava/* · /v1/auth/* · /v1/me"]
    end
    subgraph worker["Worker process (arq)"]
        jobs["backfill · incremental_sync (cron)<br/>process_webhook_event · retry_webhooks (cron)<br/>notify_new_activity"]
    end
    client["StravaClient<br/>retries · rate budget · circuit breaker · token refresh"]
    pg[("PostgreSQL")]
    redis[("Redis<br/>jobs · locks · budget")]
    strava -- "webhooks" --> hooks
    hooks --> pg
    hooks --> redis
    redis --> jobs
    jobs --> client
    auth --> client
    client -- "HTTPS" --> strava
    jobs --> pg
    you -- "Bearer session · X-API-Key" --> read
    read --> pg
    browser -- "session cookie" --> pages
    pages -- "Bearer session token (server-side)" --> read
    cmds -- "getUpdates · sendMessage" --> tg
    cmds -- "service key + X-Acting-User" --> read
    jobs -- "new activity" --> tg
```
The webhook handler never calls Strava: it stores the event and answers in milliseconds. The
worker fetches the activity's current state and upserts it, so duplicate and out-of-order events
end up in the correct final state.

The web app and the bot are plain clients of the read API: they never touch the database. The web
holds no API key: each browser signs in and its API session token travels sealed in an httpOnly
cookie. The bot acts as the user a chat is linked to (ADR 0034, ADR 0036).

## Stack
Python 3.12 · FastAPI · httpx · PostgreSQL · SQLAlchemy 2 · Alembic · Redis · arq · Prometheus ·
pytest · testcontainers · Docker Compose · GitHub Actions

Web: Next.js 16 (App Router) · React 19 · TypeScript · Tailwind CSS v4 (design tokens) ·
Radix primitives (shadcn-style) · vaul · motion · Recharts · next-intl (tr/en) · PWA · Vitest ·
Playwright + axe.
Bot: Telegram Bot API over plain httpx.
Anthropic SDK (optional): questions in the bot, drafts and explanations of proposals in the API.

## Run locally
The compose stack runs postgres, redis, fake_strava (a Strava imitation), fake_hevy (a Hevy
imitation), a one-shot `migrate` service, the API, the worker, the Telegram bot and the web
dashboard. It needs no Strava account and no Telegram token (without one the bot only serves its
metrics on :9101).
```
docker compose up -d --build --wait
docker compose exec api python -m trainsync.entrypoints.cli owner set-password
open http://localhost:3000                     # dashboard: owner@example.com + that password
                                               # then Sync → Connect Strava (fake athlete)
curl -si -H 'X-API-Key: dev-key-1' http://localhost:8000/auth/strava/login   # or from the API (as the owner)
make compose-smoke                             # or: scripted end-to-end check, then tear down
```
If ports 5432/6379 are taken on your machine, set `POSTGRES_HOST_PORT` / `REDIS_HOST_PORT`.
`make compose-smoke` and the stack also take `API_HOST_PORT`, `WEB_HOST_PORT`,
`FAKE_STRAVA_HOST_PORT`, `FAKE_HEVY_HOST_PORT`, `WORKER_METRICS_HOST_PORT` and
`BOT_METRICS_HOST_PORT` (8000, 3000, 8001, 8002, 9100, 9101 by default), to run beside another
stack that holds those ports.

Every secret in `docker-compose.yml` is `${VAR:-dev-only default}`: `TOKEN_ENCRYPTION_KEY`,
`STATE_SIGNING_KEY`, `API_KEYS`, `SERVICE_API_KEYS`, `STRAVA_CLIENT_SECRET`,
`STRAVA_WEBHOOK_VERIFY_TOKEN` and `DASHBOARD_SESSION_SECRET` take your own values from
`.env` or the shell, and fall back to clearly labelled DEV-ONLY dummies. The compose stack runs with
`ENV=prod`, so the API, worker and bot (and the web server in production) log a
`dev_default_secrets_in_prod` warning naming every variable still on a dummy. `make compose-smoke`,
`make web-e2e` and `make loadtest` ignore `.env` and always use the dummies.

For development against a real Strava app, copy `.env.example` to `.env`, fill it in and run
`uv run alembic upgrade head` and `uv run uvicorn trainsync.entrypoints.api.app:create_app --factory --reload`.
The bot runs with `uv run python -m trainsync.entrypoints.bot`, the dashboard with `cd web && pnpm install &&
pnpm dev` (it reads the web variables below from its environment).

## Deploy (Phase 7)
Production runs the backend on an always-on MacBook and the dashboard on Vercel, with a separate
read-only demo; it moves to a VPS / Oracle Always Free without code changes
([ADR 0029](docs/decisions/0029-backend-on-a-personal-mac-and-how-to-move-it.md)).

- `compose.prod.yml` + `.env.prod` (template `.env.prod.example`): Postgres and Redis private, a
  Caddy gateway on `127.0.0.1:8080` that forwards only `deploy/gateway/routes.toml`;
  `make prod-check` proves it with dummy secrets (also in CI).
- Tailscale Funnel gives it public HTTPS (`scripts/funnel.sh`); `scripts/mac-prod.sh` starts,
  stops and checks the Mac (`doctor`); a LaunchAgent starts it at login.
- `make deploy` / `make rollback`: green CI required, pre-deploy backup, migrations as a
  one-shot step, smoke test, automatic rollback.
- Nightly encrypted backups to iCloud Drive with a weekly restore check; uptime checked from
  GitHub Actions and stack alerts on Telegram.
- Dashboard on Vercel ([docs/deploy-vercel.md](docs/deploy-vercel.md)); real Strava app and
  webhooks ([docs/strava-setup.md](docs/strava-setup.md)).

Runbook: [docs/operations.md](docs/operations.md), including the owner checks that still have to
be done on the Mac.

## Web app
A mobile-first app in `web/` (P8.12–P8.17,
[ADR 0039](docs/decisions/0039-web-ui-stack.md)), built for one-handed use in the gym and a
sidebar layout on the desktop.

- **Screens**: Today (this week, today's workout, the food ring, the latest activity), Workout
  (program builder, a gym screen with 64 px steppers, one-tap "set done", a full-screen rest
  timer with a ring and a plate sheet, history, lifts, check-ins), Food (local day, kcal ring and
  macros, add-food sheet), Progress (period switcher in the URL, stat cards with ▲▼ changes,
  volume / weight / kcal / sport / muscle / e1RM charts with accessible data tables, a keyboard
  year heatmap, PRs; since P9.8 the goals with their bars and a goals page to set, change, end and
  delete them, the weigh-ins as dots against the trend weight as a line, body fat and lean mass,
  relative strength, running and lifting week by week, steps and resting heart rate, each active
  goal as a dashed line on its chart), a program's version history (who changed what and why, and
  the way back to a version), the weekly review's inbox (`/proposals`, reached from the "Weekly review"
  card on Progress and, on a desktop, the sidebar: each proposal's reasons in the bot's words with the
  numbers the rule saw, and its changes, to approve all or some of them or to reject them with a note; the
  version an approval made; for targets, why each is proposed with its limits, who should talk to a doctor
  first, and the way back to the target before by one tap), the targets card on Food (the estimate of what
  you burn or what it still needs, and what a target does not know), the workout screen's note on a
  suggested weight that comes from a proposal, Me (profile, security and sessions, coach and reminders with the
  switch for small program changes, Strava, Hevy and Telegram connections, Apple Health with its token and
  the import of a Health export, the data export and account deletion), Activities and Sync, plus the
  owner-only Admin (invites, accounts, reset links), which is not-found for everyone else.
- **Hevy** (P9.18; the card, the links page and the Sync block only while the API has
  `HEVY_ENABLED`): a card on Me → Connections to connect with your Hevy API key (the field is
  emptied as soon as you press Connect), the first import's pages, the workouts and the sets that
  were not imported by reason, the exercise links' counts, the "Send my program to Hevy" switch with
  its routine counts, the webhook block (the URL and the header value shown once, each with a copy
  button; Rotate, Remove) and Disconnect behind a sheet that says what is deleted here and what
  stays at Hevy; `/me/connections/hevy/exercises` to change which trainsync exercise a Hevy exercise
  stands for, or set it to not tracked; a "Hevy" badge on imported workouts in the history, which
  open read-only; the `hevy` block on the Sync page; and the Hevy section of `/privacy`.
- **Getting in**: sign-in, registration for the API's mode (invite / open / closed; `/invite/<code>`
  and `/register?invite=` prefill the code), owner reset links, a "forgot password" page that
  explains them, and a skippable onboarding (time zone, language, coach voice with a live
  preview line, the official "Connect with Strava" button, a Telegram code, the nutrition
  profile). `/privacy` and `/terms` are public.
- **Design system**: Tailwind CSS v4 with every colour, radius, spacing, type size, shadow and
  motion duration as a token in `web/src/styles/tokens.css` (dark-first with a full light theme,
  one volt accent); shadcn-style primitives on Radix and vaul in `web/src/components/ui/`;
  `motion` for transitions and count-ups (all respect `prefers-reduced-motion`); Recharts themed
  through the tokens; Geist Sans / Mono self-hosted; `lucide-react` icons.
- **Language and time zone**: next-intl without locale routes. The user's `lang` setting and time
  zone are cached by the BFF in `lang` / `tz` cookies, so every page renders and formats dates and
  numbers in the user's language and zone (else the browser's `Accept-Language`, else English and
  UTC). Messages live in `web/src/i18n/messages/{en,tr}/<namespace>.json`, one file per feature; a
  test keeps the two languages' keys equal. The theme (`system` / `dark` / `light`) is a `theme`
  cookie, so the server renders it without a flash.
- **PWA**: manifest and icons, plus a service worker that caches only the app shell and an offline
  page (versioned per build); API responses and pages with data are never cached.

**Access and the BFF.** Every page and every BFF call needs a session cookie: the user signs in
with email + password (`/api/auth/login` → `POST /v1/auth/login`), and the API session token is
sealed in the httpOnly cookie with AES-256-GCM (`DASHBOARD_SESSION_SECRET`). Pages are server
components that read the API with that token as `Authorization: Bearer`; client-side calls go to
the BFF route `/api/ts/v1/*`, which forwards only allowlisted method + path pairs (reads, the
account under `/v1/me`, owner-only `/v1/admin`, plus CSRF-checked JSON writes for training,
nutrition, check-ins and the account)
([ADR 0011](docs/decisions/0011-server-side-bff.md), [ADR 0034](docs/decisions/0034-accounts-and-opaque-sessions.md)).
One exception (P9.20, ADR 0011's update): the pieces of an Apple Health export, and the reads of
how far its upload stands, go from the browser straight to the API's `/v1/health/imports/…`, under a
token of that one import and without a cookie; the BFF forwards nothing of that path.
Own route handlers: `/api/auth/{login,logout,register,registration,reset}`, `/api/strava/connect`,
`/api/account` (delete) and `/api/account/export`. A 401 from the API clears the cookie and sends
the browser to `/login`.

**Environment** (server-side only, nothing is exposed to the browser; `web/src/lib/env.ts`):

| Variable | Default | Purpose |
|---|---|---|
| `TRAINSYNC_API_URL` | `http://localhost:8000` | Where the web server reaches the API (in compose: `http://api:8000`) |
| `WEB_PUBLIC_URL` | `http://localhost:3000` | Browser-facing URL of the app: the base of the OAuth `return_to` (`/sync`, `/onboarding`, `/me/connections`) and the only Origin the BFF accepts for writes (plus the deployment's own Vercel URLs) |
| `DASHBOARD_SESSION_SECRET` | required | Encrypts the session cookie that carries the API session token (AES-256-GCM); at least 32 characters |
| `DASHBOARD_COOKIE_SECURE` | `true` in production | Cookie `Secure` flag; set `false` only for plain-HTTP setups other than localhost |
| `OWNER_CONTACT_EMAIL` | `owner@example.com` (a placeholder) | Contact address on `/privacy` and `/terms` |
| `UPSTREAM_TIMEOUT_MS` | `8000` | Timeout of the server-side calls to the API (`web/src/lib/upstream.ts`); a draft or an explanation of the language model waits 30 s, or this value if it is longer |

On the API side, `OAUTH_RETURN_TO_ALLOWLIST` must list `<WEB_PUBLIC_URL>/sync`,
`<WEB_PUBLIC_URL>/onboarding` and `<WEB_PUBLIC_URL>/me/connections`, else "Connect with Strava"
ends on the API's JSON answer instead of the app.

**Run and test it**:
```
docker compose up -d --build --wait            # the whole stack, web on http://localhost:3000
cd web && pnpm install && pnpm dev             # or the web alone against a running API
make web-verify                                # eslint (boundaries) + tsc + Vitest + build + bundle secret scan
make web-e2e                                   # compose stack + Playwright, then tear down
SCREENSHOTS_DIR=~/trainsync-screens make web-e2e   # also every page at 375/1280 px, light and dark
```
The Playwright specs in `web/e2e/`: `accounts` (invite → register → onboarding → Today → a
workout → sign out → sign in), `dashboard` (Connect Strava, backfill, Today and Progress equal the
API, activities, sync), `training` (program → workout with the rest timer → history; foods →
today's kcal), `progress` (W → M → Y → All moves every block and the URL), `settings` (language,
theme, coach voice, signing out another device), `hevy` (connect with a `fake-hevy` key → the
import finishes → read-only Hevy workouts → a re-link lowers the tonnage → disconnect removes
them), `progress-hub` (a fresh user's weigh-ins and body fat on Progress, a weight goal set on the
goals page reached from Progress and drawn on the weight chart, a program's history reached from
Programs, its change and a revert), `proposals` (a seeded proposal of the weekly review reached from
Progress, two of its three changes approved, the program's one new version with exactly those; a health
token made on the Apple Health page reached from Me, accepted by the ingest and gone after Done and a
reload), `health-import` (a made-up Health export of three pieces sent from the Apple Health page reached
from Me straight to the API, a piece broken off and one whose answer was lost going on from the server's
count, the read to its end with the API's counts; a reload going on with a new token; a second tab of the
browser sending nothing; a file that is no zip; trying again, broken off and cancelled; the import's token
nowhere after its end), `isolation` (another user's ids give the not-found page; Admin only for the owner), `a11y` (axe and no sideways scroll on every page,
dark and light) and `screenshots` (only with `SCREENSHOTS_DIR`). `dashboard` and `training` also
write the README images in `docs/img/`. Lighthouse (mobile) on Today, Workout, Food and Progress
measured 91–98 performance and 100 accessibility (ADR 0039).

## Training and nutrition (Phase 6)
Gym training and food logging next to the Strava data (per user since Phase 8), in the API (`/v1/training`,
`/v1/nutrition`, `/v1/checkins`), the dashboard and the bot.

- **Programs**: `/training/programs` generates a full-body, upper/lower or push/pull/legs program
  from days per week, goal, equipment and session length, deterministically and without an LLM
  ([ADR 0018](docs/decisions/0018-rule-based-programs.md)); edit, save, activate. Since P9.4
  every change of a program's content is a numbered version: two versions compare as a typed
  diff, and a revert brings an earlier one back as a new version. A day is its place in the
  program, so an edit keeps the workouts of every day it keeps; a removed day's workouts lose the
  link ([ADR 0043](docs/decisions/0043-program-versions-snapshots-days-by-place-revert.md)). On the web
  (P9.8) each program's History link opens its versions, newest first: who made each one and why (the
  weekly review's rules in words), what changed against the version before, and "Go back to this
  version", which brings it back as a new version after you confirm.
- **Weekly proposals** (P9.5): on your Sunday evening, from 20:00 in your time zone, the worker
  reviews the active program against the last 28 days of training (app and Hevy workouts),
  check-ins and goals. Eight fixed rules look for a lift that stalled, two sessions that got
  harder or fell short of the rep range, a lift far past it, a deload that is over, low
  adherence, strength falling on the way to a lower weight, a strength goal on a hypertrophy
  program, and a muscle with too few or too many weekly sets. What they find is one proposal: a
  typed list of changes, each with its reason and the numbers behind it. You approve all of it or
  a selection, which becomes one new version of the program (a revert takes it back), or reject it
  with a note; in the Telegram chat you approve or reject a whole one with a button
  ([Telegram bot](#telegram-bot)). One left unanswered expires at the next review. A weight you approved
  is the next session's weight there, once, before the progression goes on. With `auto_apply_minor` in your
  settings (off by default) the review applies minor changes without asking: a rest, or a weight
  within 5 % of the working weight
  ([ADR 0045](docs/decisions/0045-weekly-proposals-from-fixed-rules.md)). In the API, the chat and the
  web's inbox (`/proposals`, linked from the "Weekly review" card on Progress); the switch for minor
  changes is on Me → Coach & reminders.
- **Calorie and protein targets** (P9.6): `GET /v1/nutrition/tdee` estimates what you burn in a day
  from what you ate on your logged days and the slope of your weight, over windows of two to three
  weeks; where the log or the weights do not suffice, it names what is missing instead of a number.
  With a nutrition profile and a weight goal, the same Sunday evening may bring a proposal: a calorie
  target moved a step toward the pace your goal asks for, a protein target if yours is missing or
  below the range, or both, each with its numbers. You approve one, both or none; unlike a program's
  minor changes, a target is never changed without you, and the proposal keeps the old one. Floors
  (your estimated BMR among them) and a ceiling come before the goal; nobody who may be under 18 gets
  a proposal, and nobody under the line for a low BMI a first or a lower calorie target
  ([ADR 0046](docs/decisions/0046-calorie-targets-with-hard-limits.md)). **These limits hold for the
  estimate, not for you**: food missing from the log makes the target too low, a lasting change in
  activity takes weeks to show, and the app does not know about a pregnancy, an eating disorder or
  an illness. If one of these is yours, ask a doctor or a dietitian first; the message in the chat says
  so above its buttons. The estimate is in the API and on the web's Food page, with these limits beside
  it; a target proposal waits in the web's inbox too, where an approved target goes back to the one
  before with one tap.
- **Drafts and explanations by a language model** (P9.7, off unless the owner switches it on): write
  what you want changed in your active program ("Thursday has to be shorter, and more for my back").
  Claude answers with changes to sets, rep ranges, rests or exercises, fixed rules judge each one, and
  what stands waits as a proposal that you approve or reject. You can also have a proposal explained.
  Both happen only when you ask, and each is one paid request to Anthropic. A draft sends your text as
  you wrote it and the program's plan: its goal and weekdays, and each exercise with its muscle,
  equipment, sets, reps and rest. An explanation sends the exercises and the numbers of the proposal,
  the weights you lifted among them; a calorie or protein target is explained by a fixed text, without
  a request. Your body weight, your food, dates and the names you gave are not sent. **Read the
  proposal's own reasons beside an explanation**: its numbers are checked, but about half of the wrong
  small counts in made-up texts passed. And write nothing about your health in the request: one that
  speaks of pain or illness is meant to stay here, but the app knows few of those words
  ([ADR 0047](docs/decisions/0047-llm-drafts-judged-by-the-rules.md)). While it is on, the web's inbox has
  a field for a draft and an Explain button under each proposal, and a program's proposal in the chat has
  that button ([Telegram bot](#telegram-bot)).
- **Workout screen** (`/training/workout/<id>`, phone-first): planned sets with last time's
  numbers and the suggested weight (double progression: +2.5 kg, +5 kg for lower body, −10 %
  after two missed sessions), ✓ to log, workout and rest timers that stay right when the screen
  locks, plate calculator, screen wake lock. Each set carries a client-generated id, so a double
  tap or a retry over bad gym Wi-Fi stores one set
  ([ADR 0017](docs/decisions/0017-client-generated-ids-for-set-logging.md),
  [ADR 0021](docs/decisions/0021-web-workout-screen-and-pwa.md)). Installable as a PWA.
- **History and progress**: workouts with volume and records, e1RM and best-set charts per
  exercise, weekly sets and kg per muscle, a PR board, body-weight trend if entered.
- **Nutrition** (`/nutrition`): meals, add food by search or barcode, live kcal and macros,
  targets, weekly averages. The energy balance (Mifflin–St Jeor BMR × activity baseline + calories
  of synced activities) is labelled as an estimate and says "unknown" when Strava has no calorie
  number, never a guess ([ADR 0019](docs/decisions/0019-energy-balance-estimates-and-open-food-facts.md)).
  Neutral wording only.
- **Check-ins** (`/training/checkins`): calendar of daily reports from the bot, streak and
  adherence ([ADR 0020](docs/decisions/0020-daily-check-in.md)).

Screenshots of these screens: [Screenshots](#screenshots). Since P8.16 they run on the new web
UI ([Web app](#web-app)).

## Apple Health (Phase 9)
Apple Health has no server that could be asked, so your iPhone sends. You build an iOS Shortcut once, by
hand, after [docs/apple-health-shortcut.md](docs/apple-health-shortcut.md). It reads your last days from
Health and posts them each time you open an app you chose (P9.2,
[ADR 0049](docs/decisions/0049-apple-health-by-shortcut-a-token-per-user.md)).

- **What comes in**: weight, body fat, lean body mass, height and resting heart rate as single
  measurements, steps and active energy as one total per day. A weight from the phone is one like any
  other, for the nutrition page, the statistics, the trend and the bot. The web's Progress page shows
  the steps and the resting heart rate (P9.8); active energy can be read through the API only. No
  calculation uses steps or active energy.
- **Sent again, stored once**: every run sends the last days anew. A line that cannot be used is left out
  and named in the answer, and the others are stored. Of two totals of a day the higher one stays, so a
  total that was too high, for example from a phone and a watch added up, stays too.
- **A token of your own** opens that one route and no other, is shown once and is stored as a hash. You make,
  replace and remove it in the web app (Me → Apple Health, `/me/health`) or with a command from the guide.
- **What it cannot do**: a locked phone cannot read Health, and trainsync does not tell you when a Shortcut has
  stopped (the web's Apple Health page shows when your phone last sent and last brought data). The guide has not been walked
  through on a real iPhone yet; it marks every step that nobody is known to have tried, and the owner
  checks that settle them are in [docs/operations.md](docs/operations.md#owner-checks).

**The history from the export file** (P9.3, [ADR 0050](docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md), guide
[docs/apple-health-import.md](docs/apple-health-import.md)). The Health app's "Export All Health Data" writes
everything it holds into one zip, and trainsync reads it once, beside the last days that the Shortcut sends.
You send it from the web app (Me → Apple Health, `/me/health`; P9.20), on the iPhone itself or on a computer,
or with `curl` by the guide.

- **The upload**: a signed-in user opens an import and gets, once, a token of that import alone. The file goes
  in pieces of up to 8 MiB straight to the API, never through the web's server, and after a break the sender
  asks how much is there and goes on from it; a piece sent twice changes nothing. A file of up to 1 GB, one
  import at a time and at most three opened in 24 hours. The web's page sends one piece after another, from
  one tab of a browser at a time (a browser that cannot keep its tabs apart does not send), tries again by
  itself after a break, goes on after a reload with a new token when you choose the same file, and holds the
  token in memory alone, never in the address, the browser's storage or a cookie.
- **What comes in**: the same seven kinds, under a source of their own (`apple_health_export`). Each sample
  once: the same file again, or a newer export of the same history, stores nothing twice. A day's total is
  the source with the largest sum that day, never a sum over sources, so it can differ from the Health app;
  its day is the local day in the account's time zone, and of two totals of a day the larger stays. The page
  says in English or Turkish what came in per kind, what was left out and why, and what a day's total can get
  wrong.
- **The file** is read by the worker as a stream, with a bound on everything it reads, and is deleted from
  the server as soon as the import ends, however it ends; it is in none of trainsync's backups. A damaged
  file fails with a code and words that say what to do; after a fault in the Health data the samples before it
  stay.
- **Not tried yet**: the export of a real iPhone, an upload through the real server, and the web's page in
  any browser but Chromium, Safari on an iPhone among them; the e2e runs it against the compose stack. The
  guide marks each such step with the owner check that settles it (68 to 75). The web's privacy page names
  the import, what it reads, keeps and deletes (P9.20); the web with it is deployed before the import, owner
  check 68.

The Shortcut needs no setting; the import's bounds are settings with defaults
([below](#configuration-added-for-the-apple-health-import-phase-9)). Running both:
[docs/operations.md](docs/operations.md#apple-health).

## Telegram bot
A separate process (`python -m trainsync.entrypoints.bot`, compose service `bot`) that long-polls Telegram
([ADR 0012](docs/decisions/0012-telegram-first-behind-a-notifier.md),
[ADR 0013](docs/decisions/0013-plain-httpx-for-the-telegram-bot.md)). A chat is linked to an
account with a one-time code from the dashboard (`/link CODE`, `/unlink`); a chat that is not
linked only gets a "link your account" hint, and every reply uses the linked user's data and
settings ([ADR 0036](docs/decisions/0036-telegram-per-user-and-acting-as.md)).

| Command | Reply |
|---|---|
| `/start`, `/help` | the command list |
| `/link CODE`, `/unlink` | link this chat to your account with the dashboard's code, or unlink it |
| `/week` | this ISO week so far (totals and by sport) vs the whole previous week, with the distance difference |
| `/last` | the latest activity: distance, time, pace or speed, elevation, average heart rate |
| `/stats [week\|month\|3m\|6m\|year\|all]` | progress summary (default `week`): endurance, strength, consistency and food, each with the change against the previous period, and a verdict line (praise or roast in savage; calm when the period had sick or injured check-ins; never body weight) |
| `/progress` | this ISO week up to today, as Monday's digest has the last one: training with the running distance and your program's plan, then, the same in every tone, your trend weight, the calories and up to five of your active goals |
| `/stats [4w\|12w\|52w] [sport]` | totals and best week for the period, e.g. `/stats 12w run` |
| `/status` | sync health in one line: last sync, webhooks pending / failed / dead, Strava circuit state, rate-limit usage |
| `/today` | today's planned program day with suggested weights (or what is logged so far) |
| `/plates 102.5` | plates per side for a target weight |
| `/log bench 80x5x3` | log sets into today's workout (starts one if needed); also `80x5,5,4` and `bw x12x3` |
| `/done` | finish the workout: volume, duration, records |
| `/eat <food> <grams>` | log a food from your list (numbered choices when ambiguous) |
| `/kcal` | today's intake vs target, macros |
| `/weight 78.4` | today's body weight |
| `/report` (or "rapor") | start the daily check-in now |
| `/yumusak`, `/sert` | coach soft mode for 24 hours, and back ([ADR 0030](docs/decisions/0030-coach-intensity-and-guardrails.md)) |
| `/lang` (or `/lang tr`, `/lang en`) | the chat's language, stored and kept across restarts; help stays English ([ADR 0031](docs/decisions/0031-runtime-bot-language.md)) |
| `/swear` (or `/swear max`, `/swear roast`) | savage profanity for this chat: `max` swears in every savage message, `roast` only in the roasts; stored like `/lang` ([ADR 0032](docs/decisions/0032-food-roast-profanity-level-and-distress.md)) |

**Daily check-in**: at your check-in time (default `CHECKIN_TIME`, in your account's time zone)
the worker asks once whether you
trained, unless today's check-in exists, and reminds once after `CHECKIN_REMINDER_MINUTES`. With
buttons you walk the planned exercises (as planned, ±2.5 kg, skip, or type `80x5x3`), give a
reason when you skipped, and optionally body weight, sleep and energy. Telegram retries and
double taps never store anything twice. Nutrition and body-weight messages are neutral in every
`BOT_TONE`; rest and sick days are never pushed.

**Coach**: with `BOT_INTENSITY=savage` (and `BOT_TONE=hardcore`) the coach is
deliberately brutal: unrestricted swearing in Turkish or English, excuses and missed work roasted, then one
concrete action for today. Unhealthy choices (junk food, sugar, alcohol, cigarettes, staying up
late, high-sugar or ultra-processed `/eat` logs) get a roast of the choice, one concrete move and
the day's target unchanged. `BOT_PROFANITY=max` (or `/swear max` in the chat) makes every savage
message swear, not only the roasts. The worker also speaks up on its own: before and at a scheduled
workout, nudges when it does not start, "rest is over", and a verdict at the end (any
intensity; quiet hours 23:00–07:00). Hard guardrails hold in every intensity and profanity level:
never body, weight or appearance, no slurs, no push through pain or illness, never skipping meals
or eating below the target, and distress (guilt, purging, not eating, self-hate, bingeing) gets a
calm reply without swearing ([ADR 0030](docs/decisions/0030-coach-intensity-and-guardrails.md),
[ADR 0032](docs/decisions/0032-food-roast-profanity-level-and-distress.md)).

**Progress digests**: at `STATS_DIGEST_TIME` in your time zone the worker sends last week every
Monday, in the form of `/progress`, and last month on the 1st, in the form of `/stats month`; once per
period. The plan, the calorie target, the trend weight and the goals are those of the day it is sent.
Quiet hours hold it, an empty period is not sent, and `stats_digest_enabled` in your settings switches
it off, together with the proposals below
([ADR 0038](docs/decisions/0038-progress-stats-aggregation.md),
[ADR 0048](docs/decisions/0048-proposals-in-the-chat-one-weekly-message.md)).

**Proposals of the weekly reviews** (Phase 9, P9.9): what a review proposes for your program, and what
it proposes for your calorie and protein targets, each comes as one message on Sunday evening, or on
Monday once your quiet hours end, and never later: why, what would change, and buttons to approve all
of it or reject it. Nothing changes until you press one, and a second press only tells you what is true by then. Minor
changes that a review applied for you are told without those buttons. With a `DASHBOARD_PUBLIC_URL` that
begins with `https://` there is also a link to the web's inbox (`/proposals`). In a group
everybody can press, as everybody can `/log` there.
Where `PROPOSALS_LLM_ENABLED` is on, a program's proposal also has a button that asks Claude for an
explanation; the message says before the press what goes to Anthropic: the reasons and the numbers, with the
exercises the proposal names and the loads you lifted, where there are any, and not your scale readings or
your goal for the scale. The text, or why there is none, follows within half a minute, while the bot goes
on answering everybody else. One press asks at most once, and a second one asks for nothing while a text
is under way or was sent.

**Natural-language questions** (optional): with `ANTHROPIC_API_KEY` set, any plain text such as
"how far did I run in September?" goes to Claude with four tools that map 1:1 to read endpoints
(summary, weekly, activity list, sync status). Every number in the answer comes from the API, never
from the model ([ADR 0014](docs/decisions/0014-llm-as-a-planner-over-the-read-api.md)). At most 5
tool calls and 20 s per question, and `ASSISTANT_RATE_LIMIT_PER_HOUR` questions per chat (20 by
default). `ASSISTANT_MODEL` defaults to `claude-sonnet-5-5`; set it to another Claude model id
to trade cost against answer quality. Without a key, plain text gets the command list.

**New-activity notifications**: when a Strava webhook announces a new activity, the worker sends
one message to the chat linked to the athlete's account, linking to
`DASHBOARD_PUBLIC_URL/activities/<id>`. A webhook delivered twice still sends one message; a
backfill of old history sends none, and neither does an activity that a Hevy workout already
stands for (its summary is that session's message, see
[Configuration added for Hevy](#configuration-added-for-hevy-phase-9)). Delivery goes through a
`Notifier` interface, so another channel (WhatsApp) can be added without touching the job.

### Setting up a Telegram bot
1. In Telegram, open a chat with [@BotFather](https://t.me/BotFather), send `/newbot`, choose a
   name and a username ending in `bot`. BotFather replies with the token
   (`123456789:AA…`). Treat it like a password: it goes in `.env` or your shell, never in git.
2. Set `TELEGRAM_BOT_TOKEN=<token>`, `TELEGRAM_BOT_USERNAME=<username without @>` and,
   optionally, `ANTHROPIC_API_KEY`. Restart: `docker compose up -d api bot worker` (compose takes
   these from your shell or `.env`).
3. Link your chat: get a code from the dashboard (or `POST /v1/me/telegram/code`) and send
   `/link CODE` to the bot within 10 minutes. Send `/week`.
4. Upgrading a single-user install: the chat in `TELEGRAM_NOTIFY_CHAT_ID` (else the first of
   `TELEGRAM_ALLOWED_CHAT_IDS`) is linked to the owner by migration 0017, so it keeps working
   without a code ([docs/operations.md](docs/operations.md#telegram-linking)).

## Configuration added in Phase 5
All variables are listed with comments in [.env.example](.env.example). Everything here is
optional for the API and the worker. The web app's variables (one required,
`DASHBOARD_SESSION_SECRET`) are in [Web app](#web-app).

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `OAUTH_RETURN_TO_ALLOWLIST` | API | empty | Browser URLs the OAuth callback may redirect back to (exact match, comma-separated): the web's `/sync`, `/onboarding` and `/me/connections`. Empty = the callback always answers JSON ([ADR 0015](docs/decisions/0015-signed-oauth-return-to.md)) |
| `TELEGRAM_BOT_TOKEN` | bot, worker | empty | From @BotFather. Empty = the bot only serves metrics and no notifications are sent |
| `TELEGRAM_ALLOWED_CHAT_IDS` | worker, migrations | empty | Since Phase 8 only the owner's bootstrap: migration 0017 links the first one (if no notify chat) to the owner; stack-alert fallback |
| `TELEGRAM_NOTIFY_CHAT_ID` | worker, migrations | first allowlisted chat | The owner's bootstrap chat (linked by migration 0017) and stack-alert chat; notifications go to each user's linked chat |
| `TELEGRAM_API_BASE_URL` | bot, worker | `https://api.telegram.org` | Telegram Bot API base (tests point it at a fake) |
| `BOT_API_BASE_URL` | bot | `http://localhost:8000` | The read API the bot calls |
| `BOT_API_KEY` | bot | first of `SERVICE_API_KEYS` | The key the bot sends; must be a service key to act as linked users |
| `BOT_METRICS_PORT` | bot | `9101` | Bot `/metrics` port |
| `DASHBOARD_PUBLIC_URL` | API, bot, worker | empty | The web's public address: new-activity messages link to `<url>/activities/<id>` (empty = no link), a proposal's message to `<url>/proposals`, only with an address that begins with `https://`; the hint in a chat that is not linked names it, and invite and reset links are built on it. Since P9.3 the API lets pages of its origin (scheme, host and port) alone send an Apple Health export straight to it, the only CORS rule of the API ([ADR 0011](docs/decisions/0011-server-side-bff.md)); empty, or no `http` or `https` URL with a host, no web page can, and the API logs `health_import_no_origin` at its start |
| `ANTHROPIC_API_KEY` | bot, API | empty | Enables natural-language questions in the bot; empty = off. The API uses it for drafts and explanations only with `PROPOSALS_LLM_ENABLED` ([below](#configuration-added-for-drafts-by-a-language-model-phase-9)) |
| `ASSISTANT_MODEL` | bot, API | `claude-sonnet-5-5` | Claude model for questions, drafts and explanations |
| `ASSISTANT_RATE_LIMIT_PER_HOUR` | bot | `20` | Questions per chat per hour (counted in Redis) |
| `BOT_TONE`, `BOT_LANG` | bot, worker | `neutral`, `en` | Wording of replies, notifications and the assistant: `neutral` or `hardcore` (a blunt coach, mild profanity, pushes on effort only), `en` or `tr`; compose passes both through ([ADR 0016](docs/decisions/0016-bot-message-packs-and-tone.md)). `BOT_LANG` is the default: `/lang` stores a language per chat ([ADR 0031](docs/decisions/0031-runtime-bot-language.md)) |
| `BOT_INTENSITY` | bot, worker | `normal` | `savage`: the owner's opt-in to an unrestricted, roasting coach (with `hardcore`, either language); guardrails always hold ([ADR 0030](docs/decisions/0030-coach-intensity-and-guardrails.md)) |
| `BOT_PROFANITY` | bot, worker | `roast` | `max`: every savage message swears; `/swear` stores a level per chat ([ADR 0032](docs/decisions/0032-food-roast-profanity-level-and-distress.md)) |
| `SUGAR_LIMIT_G` | bot | `50` | Savage: a day's free sugar (sweets, desserts, sugary drinks, NOVA 4) above this is called out on the next `/eat` |
| `EMERGENCY_NUMBER` | bot, worker | `112` | Named in the calm reply to distress talk |
| `HIGH_SUGAR_PER_100G` | bot | `22.5` | Savage: one `/eat` item above this sugar per 100 g gets a roast (fruit, vegetables, plain dairy never) |
| `WORKOUT_REMINDER_TIME`, `QUIET_HOURS` | worker, bot | `18:00`, `23:00-07:00` | Default start of program days; local window with no proactive coach message |
| `COACH_MESSAGES_ENABLED`, `COACH_MESSAGES_FILE` | worker, bot | on with a bot token, `config/messages.local.yaml` | Timed coach messages; your own extra lines (git-ignored, example in `config/`) |

In compose, the `bot` service takes `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_IDS`,
`ANTHROPIC_API_KEY`, `ASSISTANT_MODEL` and, since P9.9, `ASSISTANT_DAILY_LIMIT` from your shell or
`.env` (the key and the model go to the `api` service too, since P9.7), and the `worker` takes the Telegram variables and
`DASHBOARD_PUBLIC_URL`, which the `api` takes too since P9.3, for the origin of the upload; add any other
variable to that service's `environment` in
`docker-compose.yml`.

## Configuration added in Phase 6
All optional; defaults in [.env.example](.env.example), and compose passes them through.

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `GYM_BAR_KG` | API | `20` | Bar weight for the plate calculator |
| `GYM_PLATES` | API | `25x2,20x2,15x2,10x2,5x2,2.5x2,1.25x2` | Plate inventory as `<kg>x<pairs>` |
| `PROGRESSION_INCREMENT_KG`, `PROGRESSION_LOWER_BODY_INCREMENT_KG` | API | `2.5`, `5` | Double-progression step |
| `OPENFOODFACTS_ENABLED` | API | `true` | Food lookup in Open Food Facts (public, no key); `false` = local foods only |
| `OPENFOODFACTS_BASE_URL`, `OPENFOODFACTS_USER_AGENT`, `OPENFOODFACTS_TIMEOUT_S` | API | public API, `trainsync/0.1 (…)`, `3` | Lookup endpoint, the User-Agent OFF asks for, timeout |
| `CHECKIN_ENABLED` | worker | on with a bot token | Evening check-in prompt |
| `CHECKIN_TIME`, `CHECKIN_TZ` | worker, bot | `21:00`, `UTC` | Local prompt time; the zone of new accounts until they choose one |
| `CHECKIN_REMINDER_MINUTES` | worker | `90` | One reminder after this many minutes; `0` = none |

## Configuration added in Phase 8
Accounts, tenancy, per-user Strava and Telegram
([ADR 0034](docs/decisions/0034-accounts-and-opaque-sessions.md)–[0037](docs/decisions/0037-strava-per-user-fair-sync-deletion-export.md)).
Defaults in [.env.example](.env.example); `compose.prod.yml` requires `OWNER_EMAIL` and
`SERVICE_API_KEYS`. Upgrading an existing install: [docs/operations.md](docs/operations.md#accounts).

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `SERVICE_API_KEYS` | API, bot | empty (compose: `dev-bot-key`) | The bot's key(s): the only keys that may send `X-Acting-User` (act as a linked user). The public gateway strips that header |
| `OWNER_EMAIL` | API, migrations | empty | The owner account. Migration 0016 gives every existing row to it (set it before migrating a database with data); `owner set-password` creates it if missing |
| `REGISTRATION_MODE` | API | `invite` | `invite` (an invite code is needed), `open` or `closed` |
| `SESSION_TTL_DAYS` | API | `30` | A session's sliding expiry, extended on use |
| `SESSION_MAX_AGE_DAYS` | API | `90` | Absolute cap from sign-in |
| `SESSION_TOUCH_INTERVAL_S` | API | `3600` | How often the last-seen time and expiry are written at most |
| `INVITE_TTL_DAYS` | API | `7` | Invite code lifetime |
| `RESET_TTL_MINUTES` | API | `60` | Owner-made password reset link lifetime (no email delivery yet) |
| `LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES` | API | `5`, `15` | Failed logins per email in the window before that email is locked for the window |
| `LOGIN_MAX_FAILURES_PER_IP` | API | `20` | Failed logins per client address in the same window |
| `REGISTER_MAX_PER_HOUR` | API | `5` | Registrations per client address per hour |
| `TELEGRAM_LINK_CODE_TTL_MINUTES` | API | `10` | Lifetime of a `/link` code |
| `TELEGRAM_BOT_USERNAME` | API | empty | The bot's username (no `@`) for the `t.me` link next to the code; empty = no link |
| `BOT_CHAT_CACHE_S` | bot | `60` | Seconds the bot caches chat → user and settings |
| `ASSISTANT_DAILY_LIMIT` | bot | `50` | Questions per user per local day; the owner is exempt |
| `BACKFILL_PAGES_PER_JOB` | worker | `10` | Strava pages per backfill job run; then it re-enqueues so other users' syncs get a turn |

The `BOT_*`, `CHECKIN_*`, `QUIET_HOURS`, `WORKOUT_REMINDER_TIME`, `SUGAR_LIMIT_G` and
`EMERGENCY_NUMBER` values above are now the defaults of a new user's settings; each user's
`PATCH /v1/me/settings` overrides them, and crons run in each user's time zone.

## Configuration added for progress statistics
P8.10, P8.11 ([ADR 0038](docs/decisions/0038-progress-stats-aggregation.md)). Defaults in
[.env.example](.env.example); compose passes the digest variables to the worker, add the others to a service's `environment`.

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `STATS_CACHE_MIN_DAYS` | API, worker | `180` | Windows of at least this many days are cached in Redis, keyed by the user's data version |
| `STATS_CACHE_TTL_S` | API, worker | `86400` | Lifetime of a cached statistics result |
| `STATS_E1RM_MAX_REPS` | API, worker | `10` | e1RM trend and PRs use working sets of at most this many reps (Epley) |
| `STATS_DIGEST_ENABLED` | worker | on with a bot token | Monday and 1st-of-month progress digests and, since P9.9, the messages for the proposals of the weekly reviews; `false` = off for everyone; otherwise each user's `stats_digest_enabled` setting (null = on) decides |
| `STATS_DIGEST_TIME` | worker | `09:00` | Local time of the digests; a proposal's message does not wait for it |

## Configuration added for Hevy (Phase 9)
P9.11 ([ADR 0040](docs/decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md)).
Defaults in [.env.example](.env.example). The client and `fake_hevy` exist; since P9.12 a user
connects with their own key (`PUT /v1/me/hevy`, which asks Hevy once to check it), and since
P9.13 the worker reads each connected user's exercise templates (at connect and once a day) to
link them to trainsync exercises. Since P9.14 the worker imports each connected user's Hevy
workouts into the training history, the whole history once and then the changes every 15
minutes (`HEVY_SYNC_INTERVAL_MINUTES`); there they are read-only. The local compose stack points `HEVY_API_BASE_URL` at the `fake-hevy` service on
port 8002 (seeded keys `fake-hevy-key-1`, `fake-hevy-key-2`). `compose.demo.yml` leaves Hevy
off. `compose.prod.yml` passes `HEVY_ENABLED` from `.env.prod`, off unless set there (P9.19), and
none of the other `HEVY_*` settings, which keep the defaults below in production; turning it on
and the owner checks of the real account are in [docs/operations.md](docs/operations.md#hevy), a
user's steps (the key, the webhook, the routine push, leaving) in
[docs/hevy-setup.md](docs/hevy-setup.md). The local stack leaves it off too unless you set
`HEVY_ENABLED=true` in `.env` or the shell (`HEVY_ENABLED=true docker compose up -d --build`);
then connect on Me → Connections with `fake-hevy-key-1`. `make web-e2e` turns it on for its own
stack.

Since P9.15 a workout saved in Hevy reaches trainsync through Hevy's webhook without waiting for
the next sync. Each user sets the webhook up on Hevy's site; trainsync cannot do it for them,
Hevy's API has no endpoint for it. `POST /v1/me/hevy/webhook-secret` answers, once, the two values to paste into
Hevy's webhook form: the URL, `PUBLIC_API_BASE_URL` followed by `/webhooks/hevy`, and the
`Authorization` header value, `Bearer ` followed by a new secret, for example
`{"url": "https://trainsync.example.ts.net/webhooks/hevy", "authorization": "Bearer EXAMPLE-not-a-real-webhook-value-0000000000"}`.
Only the secret's SHA-256 is stored, so it cannot be shown again: a new call makes a new one and
the old one stops at once, `DELETE /v1/me/hevy/webhook-secret` removes it (remove the webhook on
Hevy's site too), and `GET /v1/me/hevy` says whether one is set (`webhook_secret_set`) and when
Hevy last delivered (`last_webhook_at`). In the web app the Hevy card makes, rotates and removes
it, and shows the two values once, each with a copy button (P9.18). Without the
webhook the incremental sync still brings every workout. A new Hevy workout gets its summary in
the linked Telegram chat once: the `/done` line (sets, exercises, volume, duration) and its
records, in your language and tone, when the webhook brings it, or when the incremental sync
brings it within `HEVY_SUMMARY_MAX_AGE_MINUTES` of its end; the first import and edits send
none. A gym session that is in Hevy and in Strava, a `WeightTraining`, `Workout` or `Crossfit`
activity that starts within `HEVY_STRAVA_MATCH_MINUTES` of the Hevy workout, counts once in the
heatmap, the active minutes and the active days, and the Strava activity is not announced
when the Hevy workout came first; the endurance figures keep the Strava activity.

Since P9.16 the worker reads each connected user's Hevy body measurements, at connect and once a
day: weight, body fat and lean mass per date, not the circumferences or the pictures, into the
body measurements (`source` `hevy`, at noon of each date in the user's time zone). Nothing is
written to Hevy. They have the lowest precedence: a Hevy value counts only on a day without a
value of that kind from another source (a weight entered here, a check-in), so it fills the gaps
in the web's weight chart, the statistics and the trend weight. A value changed, cleared or deleted
in Hevy is changed or removed here by a later read; disconnecting Hevy deletes them. Until one
read of every page has finished, a read takes every page; after that each read takes the newest
`HEVY_BODY_PAGES` pages while Hevy lists them newest first, else every page (that order is
owner check 52 in [docs/operations.md](docs/operations.md#owner-checks)). No screen shows the state of this read: the web's Hevy card
shows the import and the last sync, and `/privacy` says what the read takes (P9.18).

Since P9.17 the worker sends a user's active program to Hevy as routines once they switch it on
(`PATCH /v1/me/hevy` with `{"push_routines": true}`; off by default): one folder named after the
program and one routine per program day, at most seven, each with the day's exercises in order,
their rest, every set's rep range and the weight trainsync suggests for the next session (left out
when there is none), and a note that trainsync manages the routine. It runs after a new version of
the active program, a finished workout or an imported Hevy workout, and once a day, and writes a
routine only when its content changed; an edit made to such a routine in the Hevy app lasts until
then and is overwritten. An exercise that has no Hevy template gets a custom one, made once in the
user's account. Hevy allows each account 40 routine creates, 20 routine updates and 20 folder
creates per 5 minutes; the push waits rather than go over. Nothing is ever deleted in the Hevy
account: after another program is activated or a day is removed, its routine stays there and
`GET /v1/me/hevy` counts it as unmanaged (`routines.unmanaged`), and switching off or
disconnecting stops the writes and leaves the routines. A workout logged in Hevy from such a
routine counts as that program day, so the next day moves on. The web's Hevy card has the
switch and shows the counts, with a text for routines left unmanaged and for days not sent
completely (P9.18). That the routines appear in the Hevy app with the suggested weights is owner
check 49 in [docs/operations.md](docs/operations.md#owner-checks).

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `HEVY_ENABLED` | API, worker | `false` | The whole Hevy integration on or off |
| `HEVY_API_BASE_URL` | API, worker | `https://api.hevyapp.com` | Where the Hevy client sends its requests |
| `HEVY_REQUESTS_PER_5MIN` | API, worker | `600` | Requests per 5-minute window for every user together (1–1000; Hevy allows 1,000 per IP address); above 80 % only webhook fetches and incremental syncs go on |
| `HEVY_BREAKER_FAILURE_THRESHOLD` | API, worker | `5` | Consecutive failed Hevy calls before the circuit opens |
| `HEVY_BREAKER_COOLDOWN_S` | API, worker | `30` | Seconds the circuit stays open before one probe |
| `HEVY_BACKFILL_PAGES_PER_JOB` | worker | `20` | Events pages (10 workouts each) the first import reads before it yields to other users' jobs (1–1000) |
| `HEVY_SYNC_INTERVAL_MINUTES` | worker | `15` | Minutes between two incremental syncs of a connected user (5–1440) |
| `HEVY_EVENTS_OVERLAP_MINUTES` | worker | `60` | Each incremental sync reads the events since its last start minus this many minutes (1–1440) |
| `HEVY_SUMMARY_MAX_AGE_MINUTES` | worker | `90` | A workout the incremental sync imports gets its Telegram summary only if it ended less than this many minutes ago (1–1440); one the webhook brings always does |
| `HEVY_STRAVA_MATCH_MINUTES` | worker | `20` | A Hevy workout and a Strava strength activity (`WeightTraining`, `Workout`, `Crossfit`) that start at most this many minutes apart count as one session (1–180) |
| `HEVY_BODY_PAGES` | worker | `3` | Pages of 10 body measurements a daily read takes once one read of every page has finished, while Hevy lists them newest first; otherwise, and at 1000, every page (1–1000) |
| `PUBLIC_API_BASE_URL` | API | `http://localhost:8000` | The API's public base, an `http` or `https` URL (a trailing `/` is dropped); the Hevy webhook URL the API hands out is `<base>/webhooks/hevy`, and the address for an Apple Health Shortcut `<base>/v1/health/ingest` (P9.2). `compose.prod.yml` passes the value of `.env.prod` |

## Configuration added for the adaptive training engine (Phase 9)
P9.5 ([ADR 0045](docs/decisions/0045-weekly-proposals-from-fixed-rules.md)). Default in
[.env.example](.env.example). No compose file passes it, so in the compose stacks each user's own
setting decides (`PATCH /v1/me/settings` with `{"auto_apply_minor": true}`).

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `AUTO_APPLY_MINOR` | API, worker | `false` | The default of each user's `auto_apply_minor`: the weekly review of the program applies the changes of a reason without asking when every one of them is minor (a rest, or a weight within 5 % of the working weight). Everything else, and every calorie and protein target, always waits for the user's approval |

## Configuration added for drafts by a language model (Phase 9)
P9.7 ([ADR 0047](docs/decisions/0047-llm-drafts-judged-by-the-rules.md)); what the feature does and
what it sends is in [Training and nutrition](#training-and-nutrition-phase-6). Defaults in
[.env.example](.env.example); `docker-compose.yml` and `compose.prod.yml` pass both to the API and the
switch to the worker too, and the demo leaves it off. What has to be there before it is switched on in
production, what it costs
and what its log lines say:
[docs/operations.md](docs/operations.md#drafts-and-explanations-by-a-language-model).

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `PROPOSALS_LLM_ENABLED` | API, worker | `false` | Drafts and explanations of proposals on or off. With an empty `ANTHROPIC_API_KEY` they stay off, and the key alone does not turn them on. The worker puts the button for an explanation under a program's proposal in the chat while it is on (P9.9) |
| `PROPOSALS_LLM_DAILY_LIMIT` | API | `10` | Drafts and explanations together, per user per local day (0–1000); the owner is exempt |

## Configuration added for the Apple Health import (Phase 9)
P9.3 ([ADR 0050](docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md)); what the import does is in
[Apple Health](#apple-health-phase-9). Defaults in [.env.example](.env.example) and
[.env.prod.example](.env.prod.example). `docker-compose.yml` and `compose.prod.yml` pass the four bounds to the
API and the worker and set `HEALTH_IMPORT_DIR` to the mount of the volume `health-imports`, which both
mount and the backup service does not; the demo has neither, since it refuses every import. The import's
lines, metrics, sweep and a full disk:
[docs/operations.md](docs/operations.md#the-import-of-an-export-file-p93).

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `HEALTH_IMPORT_DIR` | API, worker | `/var/lib/trainsync/imports` | The folder the API writes an upload into and the worker reads it from, one directory per import; the compose files set it to the volume's mount, and `.env.example` gives `.health-imports` for a run on the host |
| `HEALTH_IMPORT_MAX_BYTES` | API | `1073741824` (1 GiB) | The largest file an import takes (1 MiB to 8 GiB); an open of a larger one is refused |
| `HEALTH_IMPORT_TOTAL_BYTES` | API, worker | `3221225472` (3 GiB) | The files of every import that has not ended, together (at least `HEALTH_IMPORT_MAX_BYTES`, at most 64 GiB): an open that would pass it is refused with `503 no_room`, to be tried again in an hour. The worker's stack alert fires while the folder's disk has less free space than this |
| `HEALTH_IMPORT_MAX_XML_BYTES` | worker, API | `4294967296` (4 GiB) | What the worker reads of one file's XML unpacked (1 MiB to 16 GiB); past it the import fails with `xml_too_large`, whose text in the API's answer names this bound |
| `HEALTH_IMPORT_MAX_RATIO` | worker | `100` | The bytes of the XML for each byte of the zip read (10 to 1000); past it the import fails with `ratio` |

## API
Interactive docs at http://localhost:8000/docs; the OpenAPI document is committed as
[docs/openapi.json](docs/openapi.json). `/v1` needs one of:

- `Authorization: Bearer <session token>` from `POST /v1/auth/login` (people, the web BFF);
- `X-API-Key` from `API_KEYS`, which acts as the owner (scripts, curl, monitors; `dev-key-1` in
  compose);
- a `SERVICE_API_KEYS` key plus `X-Acting-User: <user id>` (only the Telegram bot).

The exceptions each take a token of their own and nothing else: `POST /v1/health/ingest` a user's health
token, and `GET /v1/health/imports/{import_id}` and `PUT /v1/health/imports/{import_id}/pieces/{offset}` the
token of one import of an Apple Health export. Those two are the only paths that answer CORS, for the
origin of `DASHBOARD_PUBLIC_URL` alone ([Apple Health](#apple-health-phase-9)).

Accounts: `/v1/auth/{registration,register,login,logout,reset}`, `/v1/me` (profile, password,
sessions, settings, export, delete, `strava`, `telegram`, `hevy`, `apple-health`), owner-only
`/v1/admin/{invites,users}`.
```
# Sign in (any account): {"token": …, "expires_at": …, "user": …}
curl -s -H 'Content-Type: application/json' -d '{"email":"owner@example.com","password":"…"}' \
  http://localhost:8000/v1/auth/login
curl -s -H 'Authorization: Bearer <token>' http://localhost:8000/v1/me

# The examples below use the owner tooling key instead

# Newest activities, 50 per page; pass next_cursor back for the next page
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/activities?limit=50&sport_type=Run'
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/activities?limit=50&cursor=<next_cursor>'

# Weekly totals (ISO weeks, Monday start, in the user's time zone), empty weeks zero-filled
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/stats/weekly?from=2026-09-01&to=2026-10-18'

# Progress (ADR 0038): period = week|last_week|month|last_month|3m|6m|year|12m|all|custom (&from&to);
# the old totals plus endurance, strength, consistency, nutrition and body, each with the change
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/stats/summary?period=month'
# One zero-filled point per bucket (day|week|month; default by length), optional sport group
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/stats/series?metric=distance_m&period=3m&bucket=week&sport=run'
# One value per local day of the year: training minutes, sessions, check-in status
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/stats/heatmap?year=2026'
# e1RM records with the value they beat, newest first (default period all)
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/stats/prs?period=year&exercise_id=1'

# Body measurements and goals (P9.1, ADR 0042; the web's Progress page shows them and its goals page
# makes and changes goals since P9.8, and the bot's /progress the trend and the goals).
# One sample, idempotent: 201 the first time, 200 with the same row again
curl -s -X PUT -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"kind":"weight","value":78.4,"measured_at":"2026-10-18T07:42:10+03:00"}' \
  http://localhost:8000/v1/body/measurements
# Trend weight (EMA, alpha 0.1, over each local day's weight), its 7- and 28-day change, lean mass
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/body/trend?from=2026-10-01&to=2026-10-31'
# A goal (one active per kind, per exercise for e1rm), then its projected progress
curl -s -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"kind":"weight","target":78,"target_date":"2026-12-31"}' http://localhost:8000/v1/goals
curl -s -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/goals/<id>/progress

# Apple Health (P9.2, ADR 0049; in the web: Me → Apple Health). Make a health token: the address and the
# Authorization value for the iOS Shortcut, shown once (a second call replaces the token)
curl -s -X POST -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/me/apple-health/token
# What the Shortcut sends with it, one line of text per sample (made-up values); sent twice, nothing is
# stored again. A real token does not belong on a command line: the guide shows how to avoid that
curl -s -H 'Authorization: Bearer <health token>' -H 'Content-Type: application/json' \
  -d '{"samples":"weight | 78,4 | kg | 2026-10-18T07:42:10+03:00 | Xiaomi Home\nbody fat percentage | 22.1 | % | 2026-10-18T07:42:10+03:00 | Xiaomi Home"}' \
  http://localhost:8000/v1/health/ingest
# Steps (or active_kcal) per day, and when your phone last sent and last brought something
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/body/daily-totals?kind=steps&from=2026-10-01&to=2026-10-31'
curl -s -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/me/apple-health

# Program versions (P9.4, ADR 0043; the web shows them on a program's History page since P9.8).
# Newest first, 20 per page; pass next_before back as before for the next page
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/training/programs/<id>/versions?limit=20'
# What changed from version 2 to version 3, as a typed list (exercise swapped, sets changed, …)
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/training/programs/<id>/diff?from=2&to=3'
# Version 2's content again, as the next version (the history only grows)
curl -s -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"version":2,"reason":"Back to the heavier start"}' \
  http://localhost:8000/v1/training/programs/<id>/revert

# What you burn in a day, from the food log and the weights (P9.6, ADR 0046): the estimate with its
# windows, or "insufficient_data" with what is missing
curl -s -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/nutrition/tdee

# Proposals of the weekly reviews (P9.5, P9.6, ADR 0045, ADR 0046; in the Telegram chat since P9.9, in the
# web's inbox since P9.21). What waits, at most one per program and one for the calorie and protein
# targets: typed changes, each with its reason
curl -s -H 'X-API-Key: dev-key-1' 'http://localhost:8000/v1/proposals?status=pending'
# Approve the changes with index 0 and 2 ({} approves them all): a program's as one new version of
# it, targets into the nutrition profile
curl -s -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"changes":[0,2]}' http://localhost:8000/v1/proposals/<id>/approve
# Or reject it: nothing changes in the program or the targets
curl -s -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"note":"Not this week"}' http://localhost:8000/v1/proposals/<id>/reject
# Drafts and explanations (P9.7, ADR 0047; 404 "llm_disabled" unless PROPOSALS_LLM_ENABLED is on with
# a key). Each is a paid request and sends your text to Anthropic. What stood comes back as a pending
# proposal, what the rules took out in "left_out"
curl -s -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"request":"Thursday has to be shorter, and more for my back."}' \
  http://localhost:8000/v1/proposals/draft
curl -s -X POST -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/proposals/<id>/explanation

# Hevy (with HEVY_ENABLED; the local stack's fake-hevy key, never a real one on a command line).
# Connect: 201 new, 200 a new key; the first import, the template sync and the body read start
curl -s -X PUT -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"api_key":"fake-hevy-key-1"}' http://localhost:8000/v1/me/hevy
# The webhook's URL and Authorization value, shown once (a second call replaces the secret)
curl -s -X POST -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/me/hevy/webhook-secret
# Send the active program to Hevy as routines (P9.17), then read the switch and the routine
# counts (managed, unmanaged, errors, pushed_at)
curl -s -X PATCH -H 'X-API-Key: dev-key-1' -H 'Content-Type: application/json' \
  -d '{"push_routines":true}' http://localhost:8000/v1/me/hevy
curl -s -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/me/hevy

# Sync health: runs per athlete, webhook backlog and dead letters, rate-limit usage, circuit state
curl -s -H 'X-API-Key: dev-key-1' http://localhost:8000/v1/sync/status

# Metrics: API on :8000/metrics, worker on :9100/metrics
curl -s http://localhost:8000/metrics | grep strava_
```

## Quality gates
| Command | What it checks |
|---|---|
| `make verify` | ruff (lint + format), mypy `--strict` on `src/`, `fake_strava/` and `fake_hevy/`, unit and integration tests (testcontainers Postgres + Redis + fake_strava), branch coverage ≥ 85% (currently 97%) |
| `make test-fault` | one fault-injection test per row of the [failure-modes table](docs/architecture.md#failure-modes-this-design-handles) |
| `make audit` | `pip-audit` over every locked dependency (hash-pinned) |
| `make compose-smoke` | builds the images, starts the whole stack (including `web` and `bot`) with healthchecks, runs the OAuth flow, checks the web login gate, the BFF and that no response carries the API key, runs the commands of both Apple Health guides as they print them (the import's with a made-up export whose upload breaks off and goes on), tears down |
| `make web-verify` | web: locked install, eslint (incl. the layer boundaries), `tsc`, Vitest (BFF, access gate, every UI primitive with role, keyboard and axe, pages, tr/en message key parity, no raw colours outside the tokens), `next build` with canary secrets, then a scan that fails if any secret is in a browser-served file |
| `make web-e2e` | compose stack + Playwright ([specs](#web-app)): invite → register → onboarding → a workout → sign out and in, Connect Strava and backfill, Today and Progress equal the API, period switching, settings, tenant isolation, Admin hidden for users, axe on every page in both themes, no API key in BFF responses or HTML; writes the screenshots in `docs/img/` (and every page into `SCREENSHOTS_DIR` when set) |

CI (`.github/workflows/ci.yml`) runs all of these in the `verify`, `audit`, `fault`, `compose`,
`web` and `e2e` jobs, plus a docker job that builds the image and checks
three things: it runs as a non-root user, it has a `HEALTHCHECK`, and it contains no
dev/test/load-test packages. The runtime image is 271 MB (linux/arm64 build on the machine
below).

## Load test results
Measured on 2026-10-18 with `make loadtest` on an Apple M1 MacBook Air (8 cores, 16 GB, fanless).
Docker Desktop's VM had 8 CPUs and 8 GB. Locust ran on the same machine. The compose stack was
seeded with 5,000 fake activities, the athlete connected and the backfill finished before the run.
The API is a single uvicorn process, and the worker processed the incoming webhooks during the run.

**Mixed load**: 50 users (25 webhook senders, 25 API readers), spawn rate 10/s, 2 minutes:

| Endpoint | Requests | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Errors |
|---|---:|---:|---:|---:|---:|---:|
| GET /v1/activities | 5,260 | 44.1 | 38 | 110 | 160 | 0.00% |
| GET /v1/activities (next page) | 10,517 | 88.2 | 38 | 100 | 150 | 0.00% |
| GET /v1/stats/weekly | 1,811 | 15.2 | 44 | 130 | 180 | 0.00% |
| POST /webhooks/strava | 14,362 | 120.4 | 44 | 150 | 220 | 0.00% |
| POST /webhooks/strava (duplicate) | 1,629 | 13.7 | 35 | 110 | 170 | 0.00% |
| **All** | 33,579 | 281.5 | 40 | 130 | 190 | 0.00% |

**Webhook intake only**: 25 webhook senders, 2 minutes
(`LOADTEST_CLASSES=WebhookSender LOADTEST_USERS=25 make loadtest`):

| Endpoint | Requests | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Errors |
|---|---:|---:|---:|---:|---:|---:|
| POST /webhooks/strava | 20,140 | 168.9 | 5 | 11 | 18 | 0.00% |
| POST /webhooks/strava (duplicate) | 2,248 | 18.9 | 5 | 9 | 13 | 0.00% |
| **All** | 22,388 | 187.8 | 5 | 11 | 17 | 0.00% |

About 10% of webhook requests are re-deliveries of an event already sent, which are answered
`duplicate`.

**The Phase 3 webhook target (p99 < 100 ms):**
- Met when the API only takes webhooks: p99 is 18 ms at about 170 POST/s.
- Missed under the mixed load: webhook p99 is 220 ms, at about 280 req/s overall in one API
  process.
- A webhook POST is one INSERT and one Redis write (7 ms p99 in
  `tests/integration/modules/sync/test_webhook_intake.py`). Under mixed load it spends most of its time queued
  behind `/v1` reads in the same event loop and CPU.
- The fix, if it ever matters, is to run more API processes behind a load balancer. That stays
  far under Strava's 2-second deadline in either case. A single athlete produces a few events a
  day, not hundreds per second.

Reproduce: `make loadtest` (needs Docker). Tune it with `LOADTEST_USERS`, `LOADTEST_DURATION`
and `LOADTEST_CLASSES`. The CSVs and summaries land in `loadtest/results/`. The `loadtest`
workflow (manual dispatch) runs the same on a GitHub-hosted runner and uploads the results.

## Design decisions
| ADR | Decision |
|---|---|
| [0001](docs/decisions/0001-string-enums-with-check-constraints.md) | String enums with CHECK constraints instead of native Postgres enums |
| [0002](docs/decisions/0002-redis-lock-for-token-refresh.md) | Per-athlete Redis lock for token refresh (rotating refresh tokens) |
| [0003](docs/decisions/0003-arq-instead-of-celery.md) | arq instead of Celery |
| [0004](docs/decisions/0004-two-priority-rate-budget.md) | Two-priority rate budget shared through Redis |
| [0005](docs/decisions/0005-per-process-circuit-breaker.md) | Per-process circuit breaker, state published for status |
| [0006](docs/decisions/0006-ack-persist-then-process-webhooks.md) | Acknowledge, persist, then process webhooks |
| [0007](docs/decisions/0007-fetch-current-state-on-activity-events.md) | Fetch current state on every activity event, never trust the payload |
| [0008](docs/decisions/0008-webhook-retry-and-dead-letters.md) | Webhook retry cron with backoff; dead letters kept in place |
| [0009](docs/decisions/0009-keyset-pagination.md) | Keyset pagination over offset |
| [0010](docs/decisions/0010-metrics-per-process.md) | Prometheus metrics: one registry per process |
| [0011](docs/decisions/0011-server-side-bff.md) | Server-side BFF instead of calling the API from the browser; one exception since P9.3, the upload of an Apple Health export under its import's own token |
| [0012](docs/decisions/0012-telegram-first-behind-a-notifier.md) | Telegram first, behind a `Notifier` interface |
| [0013](docs/decisions/0013-plain-httpx-for-the-telegram-bot.md) | Plain httpx for the Telegram bot, not aiogram |
| [0014](docs/decisions/0014-llm-as-a-planner-over-the-read-api.md) | LLM as a planner over the read API, never as a data source |
| [0015](docs/decisions/0015-signed-oauth-return-to.md) | Allowlisted `return_to` signed into the OAuth state |
| [0016](docs/decisions/0016-bot-message-packs-and-tone.md) | Bot wording in message packs per tone and language |
| [0017](docs/decisions/0017-client-generated-ids-for-set-logging.md) | Client-generated ids for idempotent set logging |
| [0018](docs/decisions/0018-rule-based-programs.md) | Rule-based programs; LLM optional on top |
| [0019](docs/decisions/0019-energy-balance-estimates-and-open-food-facts.md) | Energy-balance estimates and the Open Food Facts lookup |
| [0020](docs/decisions/0020-daily-check-in.md) | Daily check-in: streaks, adherence, scheduler bookkeeping, conversation state |
| [0021](docs/decisions/0021-web-workout-screen-and-pwa.md) | Web workout screen: timestamp timers, retry queue, PWA without a service worker (a shell-only one since ADR 0039) |
| [0022](docs/decisions/0022-public-gateway-with-a-route-allowlist.md) | Production compose with a public-route gateway (Caddy, path allowlist) |
| [0023](docs/decisions/0023-macos-launchagent-and-control-script.md) | The Mac as a server: a login LaunchAgent and one control script |
| [0024](docs/decisions/0024-encrypted-pg-dump-backups-with-a-restore-check.md) | Nightly encrypted pg_dump to iCloud Drive, GFS retention, scripted restore check |
| [0025](docs/decisions/0025-public-https-with-tailscale-funnel.md) | Public HTTPS with Tailscale Funnel, checked from outside |
| [0026](docs/decisions/0026-manual-make-deploy-instead-of-a-self-hosted-runner.md) | Manual `make deploy` on the Mac instead of a self-hosted GitHub runner |
| [0027](docs/decisions/0027-uptime-and-stack-alerts.md) | Uptime check from GitHub Actions, stack alerts from the worker |
| [0028](docs/decisions/0028-read-only-demo-with-a-synthetic-seed.md) | Public demo: read-only by middleware, synthetic seed as code |
| [0029](docs/decisions/0029-backend-on-a-personal-mac-and-how-to-move-it.md) | Backend on a personal Mac behind Tailscale Funnel; how to move it to a VPS |
| [0030](docs/decisions/0030-coach-intensity-and-guardrails.md) | Coach intensity (savage), timed coach messages and hard guardrails |
| [0031](docs/decisions/0031-runtime-bot-language.md) | Runtime bot language per chat (`/lang`), stored through the API |
| [0032](docs/decisions/0032-food-roast-profanity-level-and-distress.md) | Savage food roast, per-chat profanity level (`/swear`), distress guardrail |
| [0033](docs/decisions/0033-modular-monolith-layout.md) | Modular-monolith layout with enforced layers |
| [0034](docs/decisions/0034-accounts-and-opaque-sessions.md) | Accounts, opaque sessions, invites and owner resets |
| [0035](docs/decisions/0035-tenant-isolation-by-user-id.md) | Tenant isolation by `user_id`, and the single-user migration |
| [0036](docs/decisions/0036-telegram-per-user-and-acting-as.md) | One bot for everyone: chat linking, acting as a user, per-user settings and schedules |
| [0037](docs/decisions/0037-strava-per-user-fair-sync-deletion-export.md) | Strava per user, fair sync, account deletion and data export |
| [0038](docs/decisions/0038-progress-stats-aggregation.md) | Progress statistics: local-day SQL aggregation, period rules, trigger-versioned cache |
| [0039](docs/decisions/0039-web-ui-stack.md) | Web UI stack: Tailwind v4 tokens, shadcn-style primitives, next-intl from the user's settings, mobile-first shell, shell-only service worker |
| [0040](docs/decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md) | Hevy per user: personal API keys, sync from the events feed, raw plus projection, routines pushed from the active program |
| [0041](docs/decisions/0041-editing-hevy-workouts-from-trainsync.md) | Editing a Hevy workout from trainsync (proposed, nothing built on it) |
| [0042](docs/decisions/0042-body-measurements-trend-weight-and-goals.md) | Body measurements per sample, trend weight by EMA, goals in the statistics |
| [0043](docs/decisions/0043-program-versions-snapshots-days-by-place-revert.md) | Program versions: whole snapshots, days by place, revert as a new version |
| [0044](docs/decisions/0044-friendly-sync-errors-and-a-rolling-heatmap.md) | Sync error codes for people, a rolling heatmap (numbered 0040 on `main` until M2) |
| [0045](docs/decisions/0045-weekly-proposals-from-fixed-rules.md) | Weekly proposals from fixed rules: typed changes with their reasons, approved by the user as one program version |
| [0046](docs/decisions/0046-calorie-targets-with-hard-limits.md) | Calorie and protein targets: an estimate from the food log and the weight, hard limits first, the user approves |
| [0047](docs/decisions/0047-llm-drafts-judged-by-the-rules.md) | LLM drafts: one request when the user asks, four kinds of change, judged by the rules; body and food data never leave |
| [0048](docs/decisions/0048-proposals-in-the-chat-one-weekly-message.md) | Proposals in the Telegram chat: one message each, decided by a press; the week stays Monday's message |
| [0049](docs/decisions/0049-apple-health-by-shortcut-a-token-per-user.md) | Apple Health by an iOS Shortcut: lines of text under a token per user that opens one route; of two totals of a day the larger stays |
| [0050](docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md) | Apple Health export: an upload in pieces straight to the API under a token of one import, read as a stream in the worker; a day's total from the source with the largest sum, the file deleted when the import ends |

## Status
- [x] Phase 1 — Foundation, OAuth, Strava client
- [x] Phase 2 — Sync engine
- [x] Phase 3 — Webhooks and read API
- [x] Phase 4 — Observability, load test, CI
- [x] Phase 5 — Web dashboard and Telegram bot
- [x] Phase 6 — Strength training, programs and nutrition
- [ ] Phase 7 — Deploy (Mac backend + Vercel web) — built and tested; waiting for the owner checks in [docs/operations.md](docs/operations.md#owner-checks) ([evidence](docs/phases/phase-7-deploy.md#evidence))
- [x] Phase 8 — Multi-user (invite-only accounts, per-user data, Strava and Telegram) and progress statistics (P8.10 API, P8.11 bot `/stats` and weekly / monthly digests), and the new web UI (P8.12–P8.17: design tokens and primitives, tr/en, sign-up, onboarding, settings, admin, Today, Progress, Workout, Food, e2e + axe + Lighthouse gate, [ADR 0039](docs/decisions/0039-web-ui-stack.md)) — deployed together with Phase 7 once its owner checks pass
- [ ] Phase 9 — Body composition, Apple Health and adaptive programs, and Hevy sync (workouts in, routines out; P9.11–P9.19, [ADR 0040](docs/decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md)) — Hevy (P9.11–P9.19) built and tested; waiting for the owner checks 39–54 in [docs/operations.md](docs/operations.md#owner-checks) ([evidence](docs/phases/phase-9-body-and-adaptive-programs.md#evidence)). Body measurements and goals (P9.1) and program versions (P9.4) done, the adaptive training engine (P9.5, [ADR 0045](docs/decisions/0045-weekly-proposals-from-fixed-rules.md)) built and tested, the adaptive nutrition targets (P9.6, [ADR 0046](docs/decisions/0046-calorie-targets-with-hard-limits.md)) built and tested, drafts and explanations by a language model (P9.7, [ADR 0047](docs/decisions/0047-llm-drafts-judged-by-the-rules.md)) built and tested against a fake model and off by default, the proposals with their buttons and the week's summary in the Telegram chat (P9.9, [ADR 0048](docs/decisions/0048-proposals-in-the-chat-one-weekly-message.md)) built and tested against a fake Telegram; Apple Health by an iOS Shortcut (P9.2, [ADR 0049](docs/decisions/0049-apple-health-by-shortcut-a-token-per-user.md), [guide](docs/apple-health-shortcut.md)) built and tested without an iPhone, its owner checks 55–67 open; the progress hub on the web (P9.8: body and strength charts, goals and program versions) built and tested; the web's proposals inbox, calorie and protein targets, Apple Health page and privacy page (P9.21) built and tested; the import of an Apple Health export (P9.3, [ADR 0050](docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md), [guide](docs/apple-health-import.md)) built and tested without an iPhone or the real server, its owner checks 68–75 open; its upload on the web's Apple Health page (P9.20) built and tested in Chromium against the compose stack, not yet on an iPhone (owner check 75); the phase's gate (P9.10) not started
