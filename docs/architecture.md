# Architecture

## Purpose

Keep a complete, always-fresh copy of my Strava activities in my own PostgreSQL database
and expose it through my own API (filters, weekly stats), without depending on Strava
being up or my rate-limit budget being available at read time. Since Phase 8 the same
deployment serves several invite-only accounts, each with its own data, Strava athlete,
Telegram chat and settings (ADR 0034–0037), and progress statistics compare each user's
periods with the ones before, in their own time zone (ADR 0038). Since Phase 9 each user can
also connect their own Hevy account: their Hevy workouts and body measurements come in, and their
active program can go back to Hevy as routines (ADR 0040). An iOS Shortcut that a user builds can
send their weight, steps and other samples from Apple Health (ADR 0049). Once a week fixed rules
review each user's active program and propose changes with their reasons, which the user approves or
rejects (ADR 0045). For a user who logs food and weight the API estimates what they burn, and the same
evening proposes a calorie and a protein target toward their own weight goal, within fixed limits;
no target changes until that user approves (ADR 0046). Where the owner switches it on, a user can
also ask a language model for changes to their program and for an explanation of a proposal: the
rules judge what it drafts, and what stands is a proposal like any other (ADR 0047).

## Components

```
                ┌─────────────────────────── trainsync ───────────────────────────┐
 iPhone  ──samples POST──▶   │  (P9.2, no job)                                    │
 Browser ───export PUT───▶   │  (P9.3, pieces into a volume the worker reads)     │
 Strava  ──webhook POST──▶  API (FastAPI)  ──enqueue──▶  Redis (arq queue)        │
   ▲  Hevy ──webhook POST──▶ │   ▲                           │                    │
   │   ▲                     │   └── read API ◀── PostgreSQL ◀── upsert ──┐       │
   │   │                     │                                            │       │
   └───┼── HTTPS (httpx) ◀── Strava client ◀─┬─ Worker (arq jobs + cron) ─┘       │
       │                                     │                                    │
       └── HTTPS (httpx) ◀── Hevy client ◀───┘                                    │
  Strava client: rate limiter · retries · circuit breaker · token refresh         │
  Hevy client: the user's key per call · 5-minute budget · retries · breaker      │
                └────────────────────────────────────────────────────────────────┘
```

- **API process**: accounts and sessions (`/v1/auth`, `/v1/me`, owner-only `/v1/admin`), OAuth
  endpoints, webhook endpoints, read API, health, metrics; since P9.2 the one route that takes the
  Apple Health samples of a user's iOS Shortcut, with no job behind it (flow 1h, ADR 0049). Since P9.3
  the import of an Apple Health export (flow 1i, ADR 0050): a signed-in user opens one, and the file
  comes in pieces under that import's own token, never through the BFF, into a volume
  (`HEALTH_IMPORT_DIR`) that the API and the worker share; from the web's page on `/me/health` (P9.20)
  or by the `curl` walk of [apple-health-import.md](apple-health-import.md). Those
  two upload paths are the API's only CORS rule, for the web's origin alone (ADR 0011's update). Since P9.7
  it calls Anthropic's Messages API for a draft or an explanation of a proposal, within the user's
  request and only while `PROPOSALS_LLM_ENABLED` is on with a key (flow 7i, ADR 0047).
- **Worker process**: backfill, incremental sync, webhook event processing, scheduled jobs
  (including the evening check-in prompt and the Monday / 1st-of-month progress digests, per user
  in each user's time zone), account purge; since Phase 9 the Hevy jobs of each connected user
  (template sync, first import and incremental sync, the webhook's workout, body read, routine
  push, re-projection, Strava match, disconnect; flows 1b to 1g). While `HEVY_ENABLED` is off
  only the three that call nothing at Hevy run: the re-projection, the match and the disconnect.
  Since P9.5 also the weekly review of each user's active program, and since P9.6 one of their
  calorie and protein targets, on their Sunday evening (flows 7g and 7h); neither calls a provider.
  Since P9.9 it also sends what they propose to the user's chat (flow 7g, "In the chat"). Since P9.3
  it reads the file of an Apple Health import in a thread of its own, writes what it holds and removes
  it, and sweeps the imports every ten minutes (flow 1i); neither calls a provider.
- **Strava client**: the only place that talks to Strava. Owns auth headers, token refresh,
  retries, rate-limit accounting and the circuit breaker.
- **Bot process** (`python -m trainsync.entrypoints.bot`, Phase 5): Telegram long polling, deterministic
  summary commands, training/nutrition commands, the daily check-in (Phase 6) and the buttons under a
  proposal (P9.9). It handles one update at a time, for everybody; only an explanation runs beside that
  (flow 7c). A chat is
  linked to an account with `/link CODE`; the bot calls the read API with its service key and
  `X-Acting-User: <linked user>` (ADR 0036), never the database (ADR 0012, ADR 0013). Optional natural-language questions: Claude chooses read-API
  calls through four validated tools, every number comes from the API (ADR 0014). All wording
  (replies, notifications, the assistant's persona) comes from a message pack chosen by
  `BOT_TONE` × `BOT_LANG` (ADR 0016); since Phase 8 these are defaults that each user's
  `user_settings` override. `BOT_INTENSITY=savage` adds the owner's opt-in brutal
  coach (savage line pack, excuse roasts, timed messages from the worker), and hard guardrails
  (body, slurs, pain/illness, distress, food restriction) hold in every intensity (ADR 0030). `BOT_LANG` is the
  default; `/lang` stores the linked user's language, which the bot and the worker follow (ADR 0031).
  Savage also roasts unhealthy choices (chat mentions, high-sugar or NOVA 4 `/eat` logs) with one
  concrete move, and `BOT_PROFANITY` / `/swear` (per user) decides whether only the roasts or
  every savage message swears (ADR 0032).
- **Web dashboard** (`web/`, Next.js): server-side BFF that signs the user in against the API
  (email + password), keeps the API session token sealed in an httpOnly AES-256-GCM cookie
  (`DASHBOARD_SESSION_SECRET`) and forwards allowlisted method + path combinations with it as
  `Authorization: Bearer` (reads, the account under `/v1/me`, owner-only `/v1/admin`, and
  CSRF-checked JSON writes to training, nutrition, check-ins and the account). It holds no API key
  (ADR 0011, ADR 0034). Since P8.12–P8.17 a mobile-first app in Turkish and English (ADR 0039):
  Today, Workout, Food, Progress and Me tabs, activities, sync, onboarding, legal pages and the
  owner's admin; installable as a PWA with a shell-only service worker. Details in
  [Web app](#web-app).
- **Hevy client** (`integrations/hevy/`, P9.11, ADR 0040): the only place that talks to
  Hevy. Each call takes the user's API key; the client keeps none. Shared 5-minute request budget
  in Redis, retries and its own circuit breaker, both shared with the Strava client through
  `integrations/resilience/`. The API checks a key with it at connect (P9.12). The worker builds
  it too; its Hevy jobs call it only through `HevyAccess` (`modules/hevy/access.py`, P9.12),
  from P9.13 on the template sync (flow 1c), from P9.14 on the first workout import and the
  incremental sync (flow 1d), from P9.15 on the fetch of the one workout a webhook names (flow 1e),
  from P9.16 on the body read (flow 1f), and from P9.17 on the routine push, the one job that
  writes to Hevy (flow 1g).
- **fake_strava**: a small FastAPI app that mimics the endpoints we use, with configurable
  latency, error rate and rate-limit headers. Used for local dev, integration tests and load tests.
- **fake_hevy**: the same for the Hevy endpoints the client uses: accounts by API key, an events
  feed, routines and folders, Hevy's 429 window, control endpoints for tests (P9.11); since P9.17
  per-account limits on routine and folder writes and answers lost after a create was stored, both
  the fake's own guess, and a control add of a workout started from a routine (`routine_id`).

## Code layout

A modular monolith in four layers (ADR 0033). Imports only point down; import-linter checks it
in `make lint`, so CI fails on a wrong-way import.

```mermaid
flowchart TB
  subgraph entrypoints["entrypoints/ — composition roots, independent of each other"]
    api["api: app factory, middleware, health, routers"]
    worker["worker: arq settings, crons"]
    bot["bot: polling, dispatcher"]
    demo["demo: seed, reset"]
    cli["cli: invite, owner"]
  end
  subgraph modules["modules/ — one package per domain"]
    notifications --> chat
    chat --> proposals
    proposals --> stats
    ua["users · admin"]
    stats --> ua
    ua --> apple_health & coach & checkin & nutrition & sync & hevy
    apple_health --> body
    coach & checkin & nutrition --> training
    training --> body
    training & nutrition & sync --> activities
    hevy <--> training
    sync -. "tables" .-> hevy
    body --> auth
    activities -. "tables" .-> strava
    sync --> strava
    strava --> auth
    hevy --> auth
    apple_health --> auth
  end
  subgraph integrations["integrations/ — outbound clients only"]
    stravaClient["strava"]
    hevyClient["hevy"]
    telegram
    anthropic
    off["openfoodfacts"]
    resilience["resilience: retry, breaker"]
    stravaClient & hevyClient --> resilience
  end
  core["core/ — settings, db, ORM base, logging, metrics, crypto, clock, errors, deps, jobs"]
  entrypoints --> modules --> integrations --> core
  ops["ops/ — backups, retention, alerts (standard library only)"]
```

| Folder | Holds | May import |
|---|---|---|
| `core/` | settings, DB engine/session (`db.py`), ORM base (`orm.py`), logging, metrics, crypto, signed state, clock, OpenAPI error docs, FastAPI deps, job queue, shared httpx client | nothing above it |
| `integrations/strava/` | HTTP client, rate limiter, rate budget, the Strava profile of the shared retry and circuit breaker | `core`, `integrations.resilience` |
| `integrations/hevy/` | HTTP client (key per call, never kept), models, errors, 5-minute budget, telemetry, `build_hevy_client` (P9.11, ADR 0040) | `core`, `integrations.resilience` |
| `integrations/resilience/` | retry policy, circuit breaker class, breaker state in Redis per key prefix (ADR 0005, ADR 0040) | `core` |
| `integrations/telegram/` | Bot API client, Telegram notifier | `core`, `integrations` |
| `integrations/anthropic/` | the assistant's turn and its tool definitions (`planner.py`, `tools.py`, ADR 0014); one request for a draft or an explanation of a proposal, with what became of it and its tokens (`structured.py`), and the schema of a draft (`draft_schema.py`) (P9.7, ADR 0047); the count per user and local day of both (`quota.py`) | `core` |
| `integrations/openfoodfacts/` | product lookup | `core` |
| `modules/auth/` | users, sessions, invites, password resets: argon2id hashing, login limits (Redis), `CurrentUser` dependency (Bearer / API key / service key + `X-Acting-User`), `/v1/auth` | `core` |
| `modules/strava/` | OAuth routes bound to the signed-in user, athletes, encrypted tokens, `TokenManager`, `/v1/me/strava` | `auth`, `core`, `integrations` |
| `modules/activities/` | activity upserts, reads, `/v1/activities`; `STRENGTH_SPORT_TYPES`, the sport types of a gym session (P9.15) | `strava` tables |
| `modules/body/` | body measurements per user (P9.1, ADR 0042, flow 7f): `body_measurements` (`models.py`), the sample key, the day key and the Hevy key per date (`keys.py`), a kind's value per local day with the rank by source (`daily.py`, `SOURCE_RANK`, `hevy` last since P9.16), the trend weight (`trend.py`) and derived lean mass (`lean_mass.py`), both pure, `BodyMeasurementRepository` (with `replace_hevy_days` and `delete_source` for the Hevy body read and disconnect, P9.16, and `put_samples` for many samples at once, P9.2); one total per day of steps and of active energy (P9.2, ADR 0049): `daily_totals` (`models.py`) and `DailyTotalRepository` (`totals.py`); `/v1/body`. A layer of its own between `training` and `activities`: every module that reads or writes a weight sits above it | `core`, `auth` (`CurrentUser`) |
| `modules/sync/` | backfill, incremental, webhook intake/processing/retry, deauthorization, `/v1/sync/status`; since P9.15 the dispatch of an event of another source to the handler the worker injects (`SourceHandler`, flow 1e), and the callback after an upsert of a strength activity that queues `hevy_match_activities` by name | `activities`, `strava` |
| `modules/hevy/` | the Hevy connection per user (ADR 0040): connection and encrypted key, `/v1/me/hevy`, the `hevy_disconnect` job, `HevyAccess` (the one way a job calls Hevy for a user) (P9.12); the exercise links (`/v1/me/hevy/exercises`), the committed map of Hevy's built-in templates (`builtin_map.json`), the muscle and equipment tables (`mapping.py`), the `hevy_sync_templates` job and its daily cron, `template_for` and `resolve` (P9.13); the workout import (P9.14, flow 1d): `hevy_workouts` (`workout_repository.py`), the pure projection of a Hevy workout (`projection.py`), the apply of one event and of one read of the events feed (`apply.py`, with `apply_updated` for P9.15), the re-projection and its `hevy_reproject` job (`reproject.py`), the first import and its `hevy_backfill` job (`backfill.py`), the incremental sync, its `hevy_sync` job and the `schedule_hevy_sync` cron (`incremental.py`); the webhook (P9.15, flow 1e): the secret (`webhook_secret.py`, `POST` and `DELETE /v1/me/hevy/webhook-secret`), the intake `POST /webhooks/hevy` (`webhook_router.py`), the processing of a Hevy event (`webhook.py`, the handler the worker injects into `sync`), which new workouts get a summary (`summary.py`), the Strava match and its `hevy_match_activities` job (`match.py`); the body measurement read (P9.16, flow 1f): the read, the values per date and kind and the write (`body.py`), the `hevy_sync_body` job and its daily `schedule_hevy_body` cron (`tasks.py`); the routine push (P9.17, flow 1g): `PATCH /v1/me/hevy`, the mapping `hevy_routines` (`routine_repository.py`), a program day as a routine and its hash (`routines.py`, pure), Hevy's per-account limits as sliding logs (`pacing.py`, pure), the reverse muscle and equipment tables (`mapping.py`), the run, its settling of a create and `queue_push` (`routine_push.py`), the `hevy_push_routines` job and its daily `schedule_hevy_routines` cron (`tasks.py`), and the back-link of a workout from a pushed routine (`apply.link_day`) | `auth`, `core`, `integrations`; by its layer `training` (exercises: `ExerciseRepository.ensure_custom`; workouts and sets: `WorkoutRepository`; programs, the planned exercises with their suggestions and the progression's rules: `ProgramRepository`, `workout_detail`, `progression`, P9.17), `body` (`BodyMeasurementRepository`, P9.16), `activities`, `strava`; never `sync`, only its table `webhook_events` (P9.15) |
| `modules/apple_health/` | Apple Health by an iOS Shortcut (P9.2, ADR 0049, flow 1h): the token of a user, `health_ingest_tokens` (`models.py`), its writes and the lookup by its hash (`repository.py`), `/v1/me/apple-health` (`router.py`); the one route that token opens, `POST /v1/health/ingest` (`ingest_router.py`), its 60 requests an hour (`limits.py`), and every body, limit and text (`schemas.py`); what reads a line, pure: the names and units of Apple Health (`kinds.py`), a value as a phone writes it (`amounts.py`), the lines to samples, totals and problems (`lines.py`). The import of an Apple Health export (P9.3, ADR 0050, flow 1i): `health_imports` (`models.py`, with `ImportState` and `ImportFault`), its statements (`import_repository.py`), the five routes of a signed-in user under `/v1/me/apple-health/imports` (`import_router.py`) and the two that take the import's own token, the state of an upload and a piece (`upload_router.py`), their bodies, codes, limits and texts (`import_schemas.py`) and how they refuse (`refusals.py`); the import's directory and a piece written at its offset (`upload.py`); the read, pure and without a database: the zip and its main XML found by its start (`export_zip.py`), the XML by `pyexpat` with handlers (`export_xml.py`), the export's seven types and their units (`EXPORT_TYPES`, `EXPORT_UNITS` in `kinds.py`), the SQLite staging file with the totals of a day by the largest source (`staging.py`) and one read with its stop flag (`export_read.py`); the claim, the read in a thread, the batches and the end (`import_job.py`), the sweep (`import_sweep.py`), and the `health_import_read` job with the `health_import_sweep` cron (`tasks.py`); `hold_user` (`repository.py`), the user's row that the ingest and every batch of an import take. It writes samples and totals through `body` and makes no outbound call | `auth`, `body`, `core`; its layer, the one of `hevy`, allows `training`, `activities` and `strava` too |
| `modules/training/` | exercises, programs, workouts, sets, generator, progression, plates, `/v1/training` (its body-metric routes write and read through `body`); program versions (P9.4, ADR 0043, flow 7b): `program_versions` (`models.py`), a program's content as one value (`program_snapshot.py`, pure, format 1), the typed diff of two contents (`program_diff.py`, pure), the one versioned write `ProgramRepository.change` (`repository/programs.py`), `/versions`, `/diff` and `/revert` (`routes/program_versions.py`, `program_version_schemas.py`); the routine push's triggers by job name after an activation, a new version of the active program and a finished workout (`queue_routine_push` in `routes/workout_common.py`), and `ProgramRepository.hold_shared` for every writer of a user's Hevy workouts (P9.17, flow 1g); the start weight a proposal set as the next session's weight, once (`engine_weights.py`, pure, read in `workout_detail.planned_exercises`; P9.5, flow 7b) | `body`, `activities` |
| `modules/checkin/` | daily check-ins, streaks, `/v1/checkins` | `training`, `body` |
| `modules/nutrition/` | foods, logs, energy balance, free sugar, `/v1/nutrition`; what a user burns (P9.6, ADR 0046, flow 7h): the estimate from the food log and the daily weights (`expenditure.py`, pure), its reads of one user (`tdee.py`) and `GET /tdee` (`routes/tdee.py`, `schemas/tdee.py`); the profile's row locked and its targets alone written, for an approval and a review (`NutritionRepository.locked_profile`, `set_targets`) | `training`, `body`, `activities` |
| `modules/coach/` | voice, intensity, guardrails, savage lines, schedule, message packs (`packs/`) | `training` |
| `modules/users/` | `/v1/me`: profile, password, sessions, per-user settings (`user_settings`), export, deletion (which ends the health token and Hevy access at once, and cancels an Apple Health import that has not ended and removes its file, P9.3) and the `purge_user` job (which removes the files of every import of the user before the rows) | every module below it |
| `modules/admin/` | owner-only `/v1/admin`: invites, account list, reset links | every module below it |
| `modules/stats/` | `/v1/stats`: weekly totals and progress statistics (periods, endurance, strength, adherence, consistency, food, body, series, heatmap, PRs), the versioned cache and `user_data_versions` (ADR 0038); goals (P9.1, ADR 0042, flow 7f): the `goals` table, `/v1/goals` (`goal_router.py`, `goals.py`), a goal's series (`goal_series.py`) and its projection (`projection.py`, pure) | every module below it (reads check-ins, nutrition rules, user settings, body measurements) |
| `modules/proposals/` | proposed program changes (P9.5, ADR 0045, flow 7g) and proposed calorie and protein targets (P9.6, ADR 0046, flow 7h): the `proposals` table (`models.py`), the typed changes and reasons it holds (`changes.py`), `/v1/proposals` (`router.py`, `schemas.py`), an approval and a rejection (`approval.py`), a list of changes applied to a content (`apply.py`, pure, the other direction of `program_diff.py`), what counts as minor (`minor.py`); the weekly review of a program: the run and who is due for it or for the review of the targets (`review.py`), its one read (`inputs.py`), the eight rules (`rules/`, pure), their firings as one list of changes (`build.py`, pure); in `nutrition/` the targets (P9.6): their typed changes and reasons (`changes.py`), the rule with its limits (`targets.py`, pure), its reads (`inputs.py`), when a proposal is stale (`approval.py`, pure) and the weekly run (`review.py`); the `review_program` and `review_nutrition` jobs and the one hourly cron that queues both, `schedule_program_reviews` (`tasks.py`); in `llm/` the language model's part (P9.7, ADR 0047, flow 7i): the two routes and the switch (`router.py`, `schemas.py`, `refusals.py`), a draft from the wish to the stored proposal (`draft.py`), the changes it may ask for (`changes.py`) and the rules that judge them (`bounds.py`, both pure), what is sent (`facts.py`, `explanation_facts.py`) with the constant instructions (`prompt.py`), an explanation and its checks (`explain.py`, `numbers.py`); the fixed text for a target (`nutrition/explanation.py`). A layer of its own between `chat` and `stats`: it reads check-ins, goals, the trend weight, the training and the expenditure estimate, and writes programs through `ProgramRepository.change` and targets through `NutritionRepository.set_targets` | every module below it (training, check-in adherence, nutrition, goals, trend weight, user settings, the user's row; of `coach` the guard rails, the neutral texts and the weekday of a day without one), `integrations/anthropic` |
| `modules/chat/` | the Telegram conversation over the read API: command features, parsing, formatting, assistant loop (its limit per chat and hour; the one per user and day is `integrations/anthropic/quota.py` since P9.7), chat links (`telegram_chats`), `/v1/me/telegram` and the service-key-only `/v1/telegram/chats`; since P9.9 (ADR 0048) a proposal as a message (`proposal_messages.py`, pure) and the presses of its buttons (`proposals.py`), and the week as a message (`weekly.py`), for `/progress` here and for the worker's digest | every module below it |
| `modules/notifications/` | worker senders: new activity, the Hevy workout summary (`hevy_summary.py`, P9.15), check-in, coach, progress digests, the proposals of the weekly reviews (`proposals.py`, P9.9), stack alerts | everything below it |
| `entrypoints/` | `api/app.py`, `worker/settings.py`, `bot/main.py`, `demo/`, `cli/` (owner tools: `invite`, `owner`) | everything |
| `ops/` | backup CLI, retention, alert delivery | standard library only |

Every module may import any module's `models.py` (tables are shared; `modules/models.py`
imports them all for the metadata). In the picture those are the dotted arrows, and the second head of
the one between `hevy`, which imports `training`, and `training`, which reads `hevy_workouts`. The web
app's layout and boundaries are in [Web app](#web-app).

## Web app

`web/` is a Next.js 16 app (App Router, React 19, server components first) and the only browser
client (P8.12–P8.17, ADR 0039). It reads and writes only through the API, with the signed-in
user's session token (ADR 0011, ADR 0034).

### Folder map (`web/src`)

| Folder | Holds |
|---|---|
| `app/` | routes only, each page a thin composition of a feature. Signed-in group `(app)/` (shell layout with sidebar and tab bar, `error.tsx`, `not-found.tsx`, a `template.tsx` for the CSS page entrance): `(today)/` → `/`, `training/` (start, `programs` with `programs/[id]/history`, `workout/[id]`, `history`, `history/[id]`, `progress` (lifts), `checkins`), `nutrition`, `progress` with `progress/goals`, `proposals`, `me/` (hub, `profile`, `security`, `coach`, `connections` with `connections/hevy/exercises`, `health`, `data`), `activities`, `activities/[id]`, `sync`, `onboarding`, `admin`. Public: `login`, `register`, `invite/[code]`, `forgot-password`, `reset-password` (`?token=` and `[token]`), `privacy`, `terms`, `offline`. Route handlers: `api/auth/{login,logout,register,registration,reset}`, `api/account` (+ `export`), `api/strava/connect`, `api/ts/[...path]` (the BFF), `api/health`, `api/backend-status`, `sw.js` (the service worker), `manifest.ts` |
| `features/<domain>/` | components, loaders, API calls, hooks and types per domain: `activities`, `admin`, `auth`, `checkins`, `legal`, `nutrition` (with the targets card: the estimate or what it still needs, and what a target does not know; P9.21), `onboarding`, `progress` (the period's statistics and charts, the body charts from `/v1/body`, the goals with their bars and their page; P9.8), `settings`, `shell` (sidebar, tab bar, nav, theme switch, link pending bar, service-worker registration, load-failed and last-synced states), `sync`, `today`, `training` (with a program's version history and its changes in words, P9.8), `hevy` (the connection card with the routine push and the webhook block, the exercise links list, the "Hevy" badge and the skipped sets, the error codes' messages; P9.18), `health` (the Apple Health page: the Shortcut, its token shown once, when it last sent, P9.21; the import of a Health export, P9.20: `upload/` sends the file in pieces straight to the API from one tab at a time, the import's token held in memory alone, and goes on after a break or a reload, flow 1i step 11; every code of the import in words), `proposals` (the inbox of the weekly review's proposals, approved all or in part or rejected, a target proposal's reasons with its limits and the way back by one tap, the language model's draft and explanation while the server has them on, and the "Weekly review" card of `/progress`; P9.21) |
| `components/ui/` | shadcn-style primitives on Radix and vaul, copied into the repo, variants with `class-variance-authority`: `button`, `card`, `input`, `field`, `switch`, `segmented`, `tabs`, `dialog`, `sheet` (vaul drawer on phones, dialog on desktop), `confirm-sheet`, `dropdown-menu`, `badge`, `skeleton`, `stat`, `count-up`, `change` (▲▼), `progress-ring`, `toast`, `page-header`, `states` (empty / error) |
| `i18n/` | `config.ts` (locales `en` / `tr`, the `lang` / `tz` cookie names, `Accept-Language` negotiation), `request.ts` (next-intl request config), `messages/{en,tr}/<namespace>.json` with the namespaces `common`, `nav`, `auth`, `onboarding`, `legal`, `settings`, `admin`, `progress`, `today`, `training`, `workout`, `checkins`, `nutrition`, `activities`, `sync`, `hevy`, `health`, `proposals` |
| `styles/` | `tokens.css` (colour for dark and light, radius, spacing, type scale, shadows, motion durations as CSS variables, mapped into Tailwind v4 with `@theme inline`), `globals.css` |
| `lib/` | BFF and server plumbing: `upstream.ts` (the one place that adds the Bearer token), `api.ts` (typed reads for server components), `bff-get.ts` / `mutate.ts` (client calls through the BFF), `session.ts` (sealed cookie), `csrf.ts`, `origins.ts`, `auth.ts`, `login-limit.ts`, `env.ts`, `preferences.ts` (the `lang` / `tz` cookies), `theme.ts`, `motion.ts`, `format.ts`, `time-zones.ts`, `sports.ts`, generated `api-types.ts` |
| `proxy.ts` | the access gate: every non-public path needs a session cookie that opens; issues the CSRF cookie |

### Boundaries

ESLint (`web/eslint.config.mjs`, `make web-verify`) extends ADR 0033 to the web:
`app → features → lib | components/ui | i18n`. `lib/` may not import `app`, `features` or
`components`; `components/ui/` may not import `app` or `features`; `features/` may not import
`app`; `i18n/` is a leaf (no `app`, `features`, `components` or `lib`). `styles/` holds only CSS.
A design change is a token change: a test fails on any raw colour value outside the token files.

### Language, time zone and theme

- next-intl runs without locale routes. `i18n/request.ts` takes the locale from the `lang`
  cookie, else the first supported language of `Accept-Language`, else `en`; the time zone from
  the `tz` cookie, else `UTC`; and loads the 18 namespace files of that locale.
- The BFF writes both cookies (path `/`, `SameSite=Lax`, one year, readable by the page):
  right after sign-in and registration it reads `GET /v1/me/settings` (`lang`) and `GET /v1/me`
  (`timezone`) with the new token, and every BFF answer of those two paths (also the `PATCH`
  answers when the user changes them in Me or onboarding) refreshes them
  (`lib/preferences.ts`). The next render is in the new language and zone; all dates and numbers
  are formatted by next-intl in that language and zone (no fixed locale or zone left).
- A test (`web/tests/i18n.test.ts`) fails when `en` and `tr` do not have the same keys.
- The theme is a `theme` cookie (`system` default, `dark`, `light`) set by the theme switch; the
  root layout puts it on `<html>` so the server renders the right theme without a flash.

### Shell and PWA

- Phones (< 768 px): a bottom tab bar with Today, Workout, Food, Progress, Me; desktop: a sidebar
  that also lists Activities, Sync and, for the owner only, Admin (rendered only for the owner;
  `/admin` is the not-found page for everyone else). Safe-area insets, 44 px touch targets.
- The tab roots have no route-level `loading.tsx`, so their content is in the first HTML; a thin
  pending bar on the nav links covers the time between a tap and the next page. Deeper pages keep
  their skeletons.
- Service worker (`/sw.js`, scope `/`, registered in production builds only): caches the shell
  (`/offline`, the icon, the manifest) under a cache named after the build id, deletes older
  caches on activation and shows `/offline` when a navigation fails. API calls and pages with
  data are never cached.

### Gate

`make web-verify` (eslint with the boundaries, `tsc`, Vitest: BFF, gate, every primitive with role,
keyboard and an axe render, pages, key parity, tokens; `next build` with canary secrets and the
bundle secret scan) and `make web-e2e` (Playwright against the compose stack: accounts and
onboarding, Strava and Today/Progress against the API, training and food, progress periods,
settings, tenant isolation and Admin visibility, Hevy against `fake-hevy` (connect, the first
import, read-only Hevy workouts, a re-link that changes the statistics, disconnect; `make web-e2e`
turns Hevy on for its stack), the progress hub (P9.8: the weight chart with its trend, a goal set on the
goals page reached from `/progress`, a program's history reached from `/training/programs` with its changes
and a revert), the weekly review (P9.21: `scripts/web_e2e.sh` seeds two made-up users with a proposal each by
queueing the review job; the inbox reached from `/progress`, two of three changes approved, the program's one new
version with exactly those; the Apple Health page reached from Me, a token that the ingest takes and that is gone
after "Done" and a reload), the import of a Health export (P9.20: `scripts/web_e2e.sh` makes a made-up export of
three pieces with `tests/support/health_export.py` in the `api` container and gives the API's `DASHBOARD_PUBLIC_URL`
the web's port; from Me, the pieces straight to the API with one broken off and one whose answer was lost, the read to
its end with the API's counts, a reload going on with a new token, a second tab sending nothing, a file that is no
zip, trying again, broken off and cancelled, the import's token nowhere after its end), axe and no sideways scroll on
every page in both themes). Lighthouse
(mobile) on Today, Workout, Food and Progress: 91–98 performance, 100 accessibility (P8.17, a manual
run recorded in ADR 0039).

## Data model

Tenancy (Phase 8, ADR 0035): every user-owned table has `user_id bigint NOT NULL REFERENCES
users ON DELETE CASCADE` and an index led by it; repositories take the user id in their
constructor and add it to every statement, and not-yours answers 404 like missing. Uniqueness is
per user (`(user_id, client_id)`, `(user_id, date)`, `(user_id, dedup_key)`,
`(user_id, kind, date, source)` of a day's total, one active program, one active goal per kind, one
nutrition profile, one health token and one Apple Health import that has not ended per user). Shared rows have `user_id NULL`:
built-in exercises and the food catalogue / Open Food Facts cache; custom exercises and manual
foods carry their owner's id and only the owner sees them. `webhook_events` has no user column:
a Strava event is routed through the athlete, and a Hevy event (P9.15) holds in its payload the
user id that its secret named. Migrations 0015–0017 turn a single-user database into this one and
give every existing row to `OWNER_EMAIL`.

Accounts (Phase 8, ADR 0034, ADR 0036; the health token P9.2, ADR 0049, migration 0031; the imports of an
Apple Health export P9.3, ADR 0050, migration 0032):

| Table | Key columns | Notes |
|---|---|---|
| `users` | `id`, `email` (unique, lower-cased), `password_hash` (argon2id), `display_name`, `role` (`owner` / `user`), `timezone` (IANA), `created_at`, `deleted_at` | partial unique index: exactly one owner; `deleted_at` set → purge pending |
| `sessions` | `id`, `user_id`, `token_hash` (SHA-256, unique), `user_agent`, `created_at`, `last_seen_at`, `expires_at`, `revoked_at` | expiry slides by `SESSION_TTL_DAYS` on use, capped at `SESSION_MAX_AGE_DAYS` from `created_at` |
| `invites` | `id`, `code_hash` (unique), `note`, `created_by`, `created_at`, `expires_at`, `used_at`, `used_by`, `revoked_at` | single use, `INVITE_TTL_DAYS` |
| `password_resets` | `id`, `user_id`, `token_hash` (unique), `created_at`, `expires_at`, `used_at` | owner-generated links, `RESET_TTL_MINUTES` |
| `user_settings` | `user_id` (PK), `tone`, `intensity`, `profanity`, `lang`, `checkin_enabled`, `checkin_time`, `checkin_reminder_minutes`, `quiet_hours`, `workout_reminder_time`, `sugar_limit_g`, `country`, `stats_digest_enabled`, `auto_apply_minor` (migration 0028, P9.5), `updated_at` | NULL = the environment default (`BOT_TONE`, `CHECKIN_TIME`, `STATS_DIGEST_ENABLED`, `AUTO_APPLY_MINOR`, …); `country` picks the emergency number; `auto_apply_minor` lets the weekly review of the program apply minor changes without asking (flow 7g), never a calorie or protein target (flow 7h) and never a draft (flow 7i); `stats_digest_enabled` covers the digests and, since P9.9, the messages for the proposals of the weekly reviews (flows 7e and 7g, ADR 0048); replaces `chat_settings` |
| `user_data_versions` | `user_id` (PK, FK cascade), `version` (bigint) | one row per user, created by a trigger on `users`; bumped by the `bump_user_data_version` row trigger on every table in `stats/models.py` `VERSIONED_TABLES` (activities, training, food, check-ins: migration 0018; body measurements and goals: migration 0024); the statistics cache key (ADR 0038) |
| `telegram_chats` | `chat_id` (PK), `user_id` (unique), `linked_at` | one chat per user; `/link CODE` writes it, the code itself lives in Redis |
| `health_ingest_tokens` | `user_id` (PK, FK cascade), `token_hash` (bytea, SHA-256, unique, 32 bytes by a check), `created_at`, `last_request_at` (nullable), `last_data_at` (nullable) | P9.2 (flow 1h): one per user who has a token, found by its hash; the token opens `POST /v1/health/ingest` alone and never expires. A new token replaces the hash and sets both times to null. `last_request_at`: a request with this token last arrived, whatever came of it, but for one over the hourly limit and one that failed here (a 5xx answer); `last_data_at`: one last brought a sample or a total that could be used, new or known; neither moves back. Exported without the hash; `DELETE /v1/me/apple-health/token` and `DELETE /v1/me` delete the row at once. Its row is also the lock that one user's writers from the phone take first; since P9.3 they take the user's row next, which every batch of an import takes too (flow 1i) |
| `health_imports` | `id`, `user_id` (FK cascade), `state` (uploading / queued / reading / done / failed / cancelled / expired), `token_hash` (bytea, SHA-256, unique, nullable, 32 bytes by a check), `size_bytes`, `received_bytes`, `read_bytes`, `attempts` (0 to 4), `counts` (jsonb, an object), `error` (nullable, a code of `ImportFault`), `created_at`, `expires_at`, `uploaded_at`, `started_at`, `heartbeat_at`, `finished_at` (the last four nullable); index (`user_id`, `id`); partial unique index `uq_health_imports_open_user` on `user_id` where the state is one of the first three | P9.3 (flow 1i): one row per import of an Apple Health export. The file itself is in no table: it lies in the import's directory of `HEALTH_IMPORT_DIR`. Checks: an import that has not ended has its token's hash and one that has ended has none; `finished_at` is set exactly when it has ended, `error` exactly when it failed; `received_bytes` and `read_bytes` lie between 0 and `size_bytes`; only a whole file is `queued`, `reading` or `done`. `expires_at`, 24 hours after the open, ends the upload and its token, and a new token does not move it. `counts` holds per kind what was inserted, known or updated, the exact repeats and what was left out by code, never a name, a value or a date of the file. No trigger of ADR 0038: no statistic reads it. Exported with the user's data without the hash; the sweep deletes a row 30 days after its import ended, and the account's purge every row by the cascade. Its row is the one lock of a piece's count, a cancel, a new token, the claim and a heartbeat, and the second of a batch, after the user's row |

Strava and sync:

| Table | Key columns | Notes |
|---|---|---|
| `athletes` | `id`, `user_id` (unique), `strava_athlete_id` (unique), `active`, `created_at` | one athlete per user and one user per athlete (ADR 0037); `active=false` after deauthorization or disconnect |
| `oauth_tokens` | `athlete_id` (PK/FK), `user_id`, `access_token_enc`, `refresh_token_enc`, `expires_at`, `scope` | encrypted with Fernet |
| `activities` | `id`, `user_id`, `strava_activity_id` (unique), `athlete_id`, `name`, `sport_type`, `start_date` (timestamptz), `distance_m`, `moving_time_s`, `elapsed_time_s`, `elevation_gain_m`, `average_heartrate` (nullable), `raw` (jsonb), `deleted_at` (nullable), `synced_at` | upsert on `strava_activity_id`; soft delete |
| `sync_runs` | `id`, `user_id`, `athlete_id`, `kind` (backfill / incremental), `status`, `cursor` (jsonb), `pages`, `upserted`, `error`, `started_at`, `updated_at`, `finished_at` | `cursor` makes backfill resumable; `updated_at` is a per-page heartbeat |
| `webhook_events` | `id`, `dedup_key` (unique), `payload` (jsonb), `source` (`strava` by default / `hevy`; migration 0023), `status`, `attempts`, `received_at`, `last_attempt_at`, `processed_at` | Strava: dedup on (subscription_id, object_type, object_id, aspect_type, event_time). Hevy (`POST /webhooks/hevy`, P9.15): dedup on (user, Hevy workout id), payload `{"user_id", "workout_id"}`, written by the Hevy intake's own insert |
| `notifications` | `id`, `user_id`, `kind` (`new_activity`, `checkin_prompt`, `checkin_reminder`, `coach_*`, `stats_digest_week`, `stats_digest_month`, `hevy_workout` since migration 0023, `proposal` since migration 0030), `object_id`, `sent_at`; unique (`user_id`, `kind`, `object_id`) | claimed before sending, released on a failed send (ADR 0012); check-in kinds use the local date `yyyymmdd` as `object_id` (ADR 0020), digests the first day of the period, the Hevy workout summary (P9.15) the `workouts.id` of the Hevy workout, a proposal's message (P9.9) the `proposals.id` |

Indexes: `activities (athlete_id, start_date desc)`, `activities (athlete_id, sport_type, start_date)`,
`activities (user_id, start_date desc)`, `webhook_events (status, received_at)`.

Hevy (Phase 9, ADR 0040, migration 0020; P9.12; migration 0021: P9.13; migration 0022: P9.14;
migration 0023: P9.15; migration 0025: P9.16; migration 0027: P9.17):

| Table | Key columns | Notes |
|---|---|---|
| `hevy_connections` | `user_id` (PK, FK `users` cascade), `hevy_user_id` (text, unique), `username`, `status` (`active` / `invalid` / `disconnecting`), `push_routines` (default false), `routines_created` (integer, default 0; P9.17, migration 0027), `routine_writes` (jsonb, default `{}`; P9.17, migration 0027), `connected_at`, `backfill_started_at`, `backfill_cursor` (jsonb), `backfill_finished_at`, `events_since`, `last_synced_at`, `last_webhook_at`, `body_synced_at` (P9.16, migration 0025), `last_error` | one connection per user and one user per Hevy account; `invalid` after Hevy refused the stored key (`last_error` a fixed code such as `invalid_key`), `disconnecting` while `hevy_disconnect` runs; exported with the user's data. `backfill_started_at`, `backfill_cursor` (`{"page": n, "page_count": m}`), `backfill_finished_at`, `events_since` and `last_synced_at` are written by the first import (flow 1d, step 5), `events_since` and `last_synced_at` then by the incremental sync (step 6), `last_webhook_at` by the worker when it processes a Hevy webhook event (flow 1e: the event's `received_at`, never moving back), `body_synced_at` by every body read that wrote (flow 1f, step 4): while it is null, as on a new connection and after a reconnect, the next read takes every page. No answer of the API holds it, and no screen needs it (A3 of `docs/log/P9.18-brief.md`). `push_routines` is the switch of the routine push (P9.17, flow 1g), written by `PATCH /v1/me/hevy` and in every answer of `/v1/me/hevy`; `routines_created` counts the routines this connection made at Hevy (at least 0, check), one less when Hevy answers `404` to an update; `routine_writes` holds, for each kind of write (`folder_create`, `routine_create`, `routine_update`), the times of the push's writes within the last 5 minutes (a JSON object, check) |
| `hevy_api_keys` | `user_id` (PK, FK `hevy_connections` cascade), `api_key_enc` (Fernet, `TokenCipher`), `webhook_secret_hash` (SHA-256, unique, nullable; P9.15) | a secret table: never exported, never logged; deleted at once by `DELETE /v1/me/hevy` and by account deletion. `webhook_secret_hash` is written by `POST` and cleared by `DELETE /v1/me/hevy/webhook-secret` (flow 1e), kept when a new key is saved, and goes with the row; `POST /webhooks/hevy` finds its user by it |
| `hevy_exercise_links` | PK (`user_id`, `hevy_template_id`); `user_id` FK `hevy_connections` cascade; `exercise_id` (nullable, FK `exercises`, no action, `DEFERRABLE INITIALLY DEFERRED`), `hevy_title`, `hevy_type` (text, as Hevy sends it, no check), `hevy_primary_muscle`, `hevy_secondary_muscles` (text[]), `hevy_equipment`, `origin` (`builtin` / `created` / `untracked` / `pending` / `manual` / `pushed`), `updated_at`; index (`user_id`, `exercise_id`) | one per user and Hevy template (flow 1c); a check ties `origin` to `exercise_id` (`builtin`, `created` and `pushed` have one, `untracked` and `pending` none, `manual` either). `pushed` (P9.17, migration 0027): a custom template the routine push made in the user's Hevy account, or took from their list, for one of their exercises (flow 1g, step 8); the downgrade of 0027 turns it into `manual`. It hangs on the connection, not on `users` (ADR 0040), so it goes with the connection, and the purge reaches it through `users → hevy_connections`. A linked exercise cannot be deleted, but that key is checked at commit: the purge's one `DELETE FROM users` removes the user's exercises a cascade level before the links, and a key checked with the statement would refuse it. Exported with the user's data |
| `hevy_workouts` | PK (`user_id`, `hevy_workout_id`); `user_id` FK `hevy_connections` cascade; `workout_id` (unique, FK `workouts` cascade), `raw` (jsonb), `hevy_updated_at`, `projected_sets`, `skipped` (jsonb, default `{}`), `synced_at` | one per user and Hevy workout (ADR 0040, "Workout import, in detail"): `raw` is the workout as Hevy sent it, `workout_id` the `workouts` row it is projected into, which every Hevy workout gets, also with no set projected; `skipped` counts the sets that were not, by reason (`no_link`, `unknown_type`, `not_projected_type`, `no_reps`, `reps_out_of_range`, `weight_out_of_range`, `untracked`; `SkipReason` in `modules/hevy/models.py`), a reason that did not occur is absent. It hangs on the connection like the links; both its keys are cascades, so a deleted workout takes its row, and the purge reaches it through `users → hevy_connections` and `users → workouts` and needs no deferred key. Exported with the user's data, `raw` included. Written by the apply (flow 1d): by the first import, the incremental sync and the re-projection; the workout answers and `/v1/sync/status` read it |
| `hevy_routines` | PK (`user_id`, `program_day_id`); `user_id` FK `hevy_connections` cascade; `program_day_id` FK `program_days` cascade, indexed; `hevy_routine_id` (text, nullable, unique with `user_id`), `hevy_folder_id` (bigint, nullable), `program_version` (at least 1, check), `payload_hash` (bytea, null or 32 bytes, check), `pushed_at`, `create_sent_at`, `last_error` | P9.17, migration 0027 (flow 1g): one per user and day of the active program, the Hevy routine trainsync keeps for that day. A day keeps its row through every program version (ADR 0043). A null routine id is a routine not made yet, a set `create_sent_at` a create whose result is not stored; `payload_hash` is the SHA-256 of the day last sent (its routine, with the template each exercise it left out would be made with), also of one Hevy refused or with nothing to send; `program_version` the program version the routine stands for (raised without a call when its payload did not change), which a workout from it is projected with; `last_error` a fixed word with ids at most (`no_exercises`, `template_failed:<exercise ids>`, `hevy_refused:<status>`). A removed day, a deleted program and a disconnect take their rows by cascade, and the push removes the rows of days outside the active program; their routines stay in Hevy and `GET /v1/me/hevy` counts them as unmanaged. Both keys are cascades, so the purge reaches it through `users → hevy_connections` and `users → programs → program_days` without a deferred key. Not in `VERSIONED_TABLES`. Exported with the user's data without `payload_hash`, which the export leaves out as internal state (`INTERNAL_COLUMNS` in `modules/users/export.py`) |

Training (Phase 6, per user since Phase 8, no `athlete_id`; every table below has `user_id`):

| Table | Key columns | Notes |
|---|---|---|
| `exercises` | `id`, `user_id` (NULL = built-in), `slug` (unique among built-ins, and per user), `name`, `primary_muscle`, `secondary_muscles` (text[]), `equipment`, `movement_pattern` (nullable), `is_custom`, `created_at` | ~70 built-in rows seeded by migration 0005 from `training/seed_exercises.json`; `movement_pattern` feeds the program generator |
| `programs` | `id`, `name`, `goal` (strength / hypertrophy / general), `days_per_week`, `weeks`, `active`, `created_at`, `current_version` (migration 0026) | partial unique index: at most one active program per user. `current_version` is the latest version's number (at least 1, check) and the counter a writer raises under this row's lock (flow 7b); it has no default, so a program is inserted only by `ProgramRepository.add`, which writes its version 1 with it |
| `program_days` | `id`, `program_id` (FK cascade), `day_index`, `name`, `weekday` (0–6, nullable), `start_time` (nullable); unique (`program_id`, `day_index`) | `weekday`/`start_time` drive the coach's reminders; null = default spread and `WORKOUT_REMINDER_TIME` (ADR 0030) |
| `program_exercises` | `id`, `program_day_id` (FK cascade), `exercise_id`, `position`, `sets`, `rep_min`, `rep_max`, `rest_seconds`, `start_weight_kg`, `progression` | `start_weight_kg` is the weight of the first session; one that an approved or applied proposal changed is also the next session's, once (P9.5, flow 7b, "Planning") |
| `program_versions` | `id`, `user_id`, `program_id` (FK cascade), `version` (unique with `program_id`), `snapshot` (jsonb), `change_source` (user / engine / llm), `reason` (nullable), `restored_version` (nullable), `created_at`; index (`user_id`, `program_id`) | P9.4, ADR 0043, migration 0026: one row per change of a program's content, never changed once written; it goes with its program or its account. `snapshot` is the whole content after the change, format 1 (`training/program_snapshot.py`): name, goal, weeks and the days in place order, each with its weekday, start time and planned exercises in position order; no id and no `active`. Checks: `version` at least 1, `restored_version` (set by a revert, the number it restored) at least 1 and below `version`, `reason` at most 500 characters, `snapshot` a JSON object of at most 64 KiB. Version 1 is written with the program (`ProgramRepository.add`: `POST /programs`, the demo seed), and by migration 0026 for every program that existed before it, of its content then, dated by the migration; both as `user` without a reason. Every later version comes from `ProgramRepository.change`. Not in `VERSIONED_TABLES` (the statistics do not read it); exported with the user's data. `user`: the user created, edited or reverted the program. `engine` (P9.5): a proposal the user approved, or minor changes the weekly review applied; its `reason` is the ids of the rules, such as `deload, stalled_lift` (flow 7g). `llm` (P9.7): a draft of the language model that the user approved, whole or in part; its `reason` is `llm_draft` (flow 7i) |
| `workouts` | `id`, `client_id` (uuid, unique per user), `program_day_id` (nullable, set null), `program_version_id` (nullable, FK `program_versions` set null, partial index; migration 0026), `started_at`, `ended_at`, `notes`, `strava_activity_id` (link, no FK), `source` (`app` / `hevy`, default `app`; migration 0022) | started with `PUT` by `client_id`: a retried start is one workout (ADR 0017); a start from a program day stores the version of the day's program current at the start (flow 7b), which a repeated start, a later change and a revert never move; a Hevy workout started from a routine of the user's `hevy_routines` gets that day and the version the routine was pushed with, once (P9.17, flow 1g, step 12); a free workout, any other Hevy one and one from before migration 0026 have none, and no answer shows the version yet; a `hevy` workout is imported from Hevy (`hevy_workouts`) and read-only here (ADR 0040). A `hevy` workout's `strava_activity_id` is written by the match (P9.15, flow 1e): its Strava strength twin, no unique index; an app workout's is never written by it. The demo seed writes the links of its own workouts of both sources, and its `hevy` workouts have a program day and version but no `hevy_workouts` row (P9.19). The consistency statistics leave out an activity that any workout of the user links to (flow 7e) |
| `workout_sets` | `id`, `client_id` (uuid, unique per user), `workout_id` (FK cascade), `exercise_id`, `set_index`, `reps`, `weight_kg` numeric(6,2), `rpe`, `is_warmup`, `completed_at`, `rest_seconds` | upsert on `client_id`: a retried log is one row |
| `daily_checkins` | `id`, `date` (unique per user, local day), `status` (done / partial / skipped / rest / sick_or_injured), `workout_id` (nullable, set null), `reason_note`, `sleep_hours`, `energy_1_5`, `body_weight_kg`, `created_at`, `updated_at` | upsert on (`user_id`, `date`); a body weight is also written as that date's day entry in `body_measurements` (source `checkin`, in the user's zone), the row `PUT /v1/training/body-metrics/{day}` writes too (P6.9, ADR 0020, ADR 0042) |

Index `workout_sets (user_id, completed_at)` (migration 0018) serves the statistics' set ranges.

Training math (`training/math.py`): volume = reps × weight without warm-ups; Epley e1RM for 1–12
reps (none above); records per exercise for weight at a rep count, e1RM and session volume. The
progress statistics use sets of at most `STATS_E1RM_MAX_REPS` (10) for their e1RM trend and PRs
(ADR 0038).

Body and goals (Phase 9, P9.1, ADR 0042, migration 0024, flow 7f; the totals of a day P9.2, ADR 0049,
migration 0031, flow 1h):

| Table | Key columns | Notes |
|---|---|---|
| `body_measurements` | `id`, `user_id`, `measured_at` (timestamptz, to the second), `kind` (weight / body_fat_pct / lean_mass_kg / height_cm / bmi / resting_hr), `value` numeric(7,2), `unit` (one per kind: kg, %, kg, cm, kg/m2, bpm), `source` (manual / apple_health / apple_health_export / checkin / hevy), `source_name` (nullable), `dedup_key`, `created_at`; unique (`user_id`, `dedup_key`); index (`user_id`, `kind`, `measured_at`) | one row per sample, a value above 0 and below its kind's limit (checks). Three forms of the key (`body/keys.py`): the sample key, `sha256(kind|measured_at|value|source_name)`, for a sample (`PUT /v1/body/measurements`, and since P9.2 the Apple Health ingest, flow 1h: insert, or nothing); the day key, `sha256(day|kind|date)`, for a day entry at 12:00 local time (`PUT /v1/training/body-metrics/{day}` and the check-in: an upsert, the last writer of the date wins); the Hevy key, `sha256(hevy|kind|date)`, for Hevy's value of a date at 12:00 local time (`source` `hevy`, `source_name` `Hevy`; the body read, flow 1f: an upsert where the value or the time differs). The value is not in the Hevy key, and it never equals a day key, so a day entry and Hevy's value of one date are two rows and the day's rank decides. Migration 0024 moved every `body_metrics` row here as a day entry (`manual`, 12:00 of its date in the user's zone) and dropped that table; its downgrade keeps each local day's latest weight. `apple_health` is a sample that a user's iOS Shortcut sent (P9.2): any kind but `bmi`, its `source_name` the name that Health gives the device or app, which can hold a person's name and so is in no log line and no answer of the ingest; null when the line had none. `apple_health_export` is a sample of an imported export file (P9.3, flow 1i): one of the same five kinds, with the sample key and the source's name as the file writes it, in the same one form (`source_name`), and in no log line and no answer of the import either. Migration 0025 (P9.16) adds `hevy` to the source check; its downgrade deletes every `hevy` row, which the older check refuses, and since it drops `body_synced_at` too, the first read after a new upgrade takes every page and brings them back. The Hevy disconnect deletes the user's `hevy` rows (flow 1b, step 4) |
| `goals` | `id`, `user_id` (indexed), `kind` (weight / body_fat_pct / e1rm / weekly_volume / running_km), `target` numeric(9,2), `target_date` (nullable), `exercise_id` (FK `exercises`, plain key), `active`, `created_at`, `updated_at` | `exercise_id` set for `e1rm` and only for it (check); the target above 0 and below its kind's limit; at most one active goal per user and kind, and per exercise for `e1rm` (partial unique indexes `uq_goals_active_kind`, `uq_goals_active_exercise`); the start value is computed from the data, never stored. `goals` and `exercises` both hang on `users`, so the purge's one `DELETE FROM users` passes without a deferred key |
| `daily_totals` | PK (`user_id`, `kind`, `date`, `source`); `user_id` FK cascade; `kind` (steps / active_kcal), `date`, `source` (apple_health / apple_health_export), `value` numeric(8,2), `updated_at` | P9.2, migration 0031: one value per day and source; nothing is added up here. Under `apple_health` the phone worked it out, and `date` is the day the phone wrote, whatever the account's time zone. Under `apple_health_export` (P9.3, flow 1i) the import worked it out from the file, only from a file read to its end: of each kind and local day the source with the largest sum, and `date` is the day on which those records start, in the time zone the account had when the file was read. The value is above 0 and below 1,000,000 steps or 20,000 kcal (check). Of the values that come for one key **the higher one stays**: today's count grows, and the oldest day of a Shortcut's window can come cut in half. **The price: a total that was too high stays** (two devices added up, a wrong entry deleted in Health later); no route lowers or deletes one. `updated_at` moves only with the value. Read as the highest of the day's sources by `GET /v1/body/daily-totals` and by nothing else: no balance, estimate or statistic uses steps or active energy. Not in `VERSIONED_TABLES`; exported with the user's data |

A kind's value on a local day (`body/daily.py`, the one place that decides it) is the latest sample
of that day in the user's zone, after a rank by source (`SOURCE_RANK`, a lower rank wins; every
source ranks equal but `hevy`, which ranks last since P9.16); a tie in time goes to the later row.
So a Hevy value counts only on a local day without a sample of that kind from another source, at
any time of that day; on such a day Hevy's value is the day's value. Every
weight the service shows is such a daily value: `GET /v1/training/body-metrics`, the BMR, the
statistics' body block and weight series, the trend and goal progress.

A weight typed by hand and one from the phone (P9.2) rank equal, so as the code stands the later of
the two counts. A weight typed for a date (the web's nutrition profile, `/weight`, the check-in)
stands at 12:00 of that day, one from the phone at the moment of the weighing: a weighing before noon
leaves the typed weight in place, and one after noon counts in its stead, also where the typed one was
a correction. Both rows stay. Whether a typed weight should count in any case is the owner's open
question, to be answered before P9.2 is deployed (`docs/log/P9.2-brief.md`, "Fixed by the lead", 4).

Proposals (Phase 9; P9.5, ADR 0045, migration 0028, flow 7g; P9.6, ADR 0046, migration 0029,
flow 7h; P9.7, ADR 0047, no migration, flow 7i):

| Table | Key columns | Notes |
|---|---|---|
| `proposals` | `id`, `user_id`, `kind` (program / nutrition), `program_id` (nullable, FK `programs` cascade), `base_version` (nullable), `source` (rules / llm), `status` (pending / approved / rejected / expired / applied), `payload` (jsonb), `reasons` (jsonb), `review_date`, `applied_version` (nullable), `applied_changes` (integer[], nullable), `note` (nullable), `created_at`, `decided_at` (nullable); indexes (`user_id`, `id`) and (`program_id`, `review_date`); partial unique indexes `uq_proposals_pending_program`: at most one pending proposal per program, and `uq_proposals_pending_nutrition` (migration 0029): at most one pending `nutrition` proposal per user | one row per proposal, read, approved and rejected as one list. `payload` is the list of changes, each with the index of its reason and whether it is minor: for a program an entry of the version diff's vocabulary (ADR 0043), for `nutrition` a target with its `before` and `after` (`nutrition/changes.py`); `reasons` the rules that fired with the numbers they saw, no sentence (`changes.py`, `nutrition/changes.py`); each a JSON array that is not empty, of at most 128 KiB (checks). `base_version` is the program's version the changes were computed against, `review_date` the local Sunday of the review, of a draft the local day the user asked for it, `applied_version` the version an approval or the review itself wrote (null for `nutrition`: the profile has none), and `applied_changes` the indexes of the changes that went in. Checks: a `program` proposal has a program and a version and another kind neither; `decided_at` null exactly while it is pending; `applied_changes` exactly on an approved or applied one, and `applied_version` exactly on such a `program` one; a `nutrition` proposal never `applied` (migration 0029); `note` (1 to 500 characters, the user's words, never logged) only on a rejected one. Both keys are cascades, so the purge needs no deferred key. Not in `VERSIONED_TABLES`; exported with the user's data. `source` `llm` (P9.7, ADR 0047, flow 7i) is a draft the user asked a language model for: of a program alone, with one reason `llm_draft` per place it changes, no sentence of the model and nothing of what the rules left out. It is never `applied`; code and tests hold that, no check of the table does |

Nutrition (Phase 6, P6.4, per user since Phase 8, no `athlete_id`; ADR 0019):

| Table | Key columns | Notes |
|---|---|---|
| `foods` | `id`, `user_id` (NULL = shared catalogue / Open Food Facts cache), `name`, `brand`, `barcode` (unique among shared rows, and per user; nullable), `kcal_100g` numeric(6,1), `protein_100g` / `carbs_100g` / `fat_100g` (numeric(5,1), nullable = unknown), `source` (manual / openfoodfacts), `created_at` | Open Food Facts results are cached here as shared rows, upserted on `barcode`; a shared row the owner edits turns `manual`, so later lookups leave it alone; a user sees the shared rows plus their own |
| `food_favorites` | (`user_id`, `food_id`) PK | a user's favourites, shared or own foods (replaces `foods.favorite`) |
| `food_logs` | `id`, `user_id`, `client_id` (uuid, unique per user), `date`, `meal` (breakfast / lunch / dinner / snack), `food_id` (FK), `grams` numeric(6,1), `kcal_100g`, `protein_100g`, `carbs_100g`, `fat_100g` (snapshot of the food at log time), `created_at` | upsert on `client_id`: a retried log is one row; summaries read the snapshot, so editing a food never changes past days; index (`user_id`, `date`, `meal`) |
| `nutrition_profile` | `user_id` (PK), `sex`, `birth_year`, `height_cm`, `activity_baseline` (sedentary / light / moderate), `kcal_target`, `protein_target_g`, `updated_at` | one row per user; body weight is not here, it is the latest daily weight of `body_measurements`. The two targets are typed (`PUT /v1/nutrition/profile`) or approved from a proposal (P9.6, flow 7h). The row keeps no history: an approved proposal holds the target it replaced |

Energy balance (`nutrition/energy.py`, pure, all values are estimates; `nutrition/summary.py` reads
the tables):
- **Days are UTC days**, like the rest of the read API: an activity counts on the UTC date of its
  `start_date`; a food log on the `date` the client sent.
- **BMR**: Mifflin–St Jeor (`10w + 6.25h − 5a + 5`, female `− 161`), `w` = the latest daily
  weight on or before the day (its date a local date in the user's zone, the date the user wrote
  it under; ADR 0042), `a` = day's year − birth year. No profile or no weight → BMR,
  baseline, expenditure and balance are null and `estimate_unavailable_reason` says why
  (`no_profile` / `no_body_weight`). Nothing is guessed.
- **Baseline** = BMR × 1.2 / 1.375 / 1.55 (everyday activity, logged exercise excluded).
- **Exercise** per activity of active athletes, soft-deleted excluded: `raw.calories` when > 0, else
  for `sport_type` containing `Ride` `raw.kilojoules` (≈ kcal), else unknown (`kcal: null`,
  `kcal_known: false`). Known values are summed into `exercise_kcal`; unknowns are counted
  (`exercise_unknown_count`, `exercise_complete`).
- **Balance** = intake − (baseline + known exercise); `balance_complete` is false when an activity's
  energy is unknown or there is no baseline. kcal and grams are rounded to 0.1 at the end.
- This expenditure, from the profile and the activities, is one of two: `GET /tdee` estimates
  another one from the food log and the weights, over local days (P9.6, flow 7h). They stand beside
  each other, and neither replaces or corrects the other.
- A `kcal_target` that the user types below the estimated BMR is stored as entered and the profile
  answers with a neutral `warning` (ADR 0019). A target the API proposes keeps the limits of
  ADR 0046 (flow 7h).

Endpoints (`/v1/nutrition`, signed in, per user): `GET/POST /foods`, `GET /foods/lookup?barcode=|q=`,
`PATCH /foods/{id}`, `PUT/DELETE /foods/{id}/favorite`, `GET /log?date=`,
`PUT/DELETE /log/{client_id}` (PUT → 201 created / 200 updated), `GET/PUT /profile`,
`GET /summary?date=`, `GET /summary/weekly?from=&to=` (default: current ISO week, ≤ 92 days),
`GET /tdee` (P9.6, flow 7h).

Open Food Facts (`nutrition/off_client.py`, the only module that calls it): public API, no key,
`OPENFOODFACTS_USER_AGENT`, the process's shared `httpx.AsyncClient` with a 3 s whole-request
timeout, no retries. Timeouts, network errors and non-200/404 answers → the lookup still answers
with local matches and `remote: "unavailable"`; `OPENFOODFACTS_ENABLED=false` → `remote: "disabled"`.
The remote call happens outside any DB session, so a slow lookup never holds a connection.

## Flows

### 0. Accounts and authentication (Phase 8, ADR 0034, ADR 0036)
- **Register**: `POST /v1/auth/register` (email, password 10–128 characters, optional display
  name and IANA time zone, `invite_code` when `REGISTRATION_MODE=invite`); `open` needs no code,
  `closed` refuses. `GET /v1/auth/registration` tells the client which mode is on.
- **Login**: `POST /v1/auth/login` → a random 32-byte token, returned once; only its SHA-256 is
  stored in `sessions`. Errors are one generic message; unknown emails are checked against a
  dummy hash so timing does not reveal them. Limits in Redis (fixed windows, injected clock):
  `LOGIN_MAX_FAILURES` per email per `LOGIN_LOCKOUT_MINUTES` (then locked, right password or
  not), `LOGIN_MAX_FAILURES_PER_IP`, `REGISTER_MAX_PER_HOUR`. The gateway adds 30/min per IP on
  `/v1/auth/*`.
- **Logout / revoke**: `POST /v1/auth/logout`, `DELETE /v1/me/sessions/{id}`; a password change
  (`POST /v1/me/password`) revokes every other session; a reset (`POST /v1/auth/reset` with an
  owner-made token) and account deletion revoke all. Of these only the deletion ends the user's health
  token too (below).
- **Three ways to sign in to `/v1`**, resolved by the `CurrentUser` dependency (`modules/auth/dependencies.py`):

  | Caller | Headers | Acts as |
  |---|---|---|
  | a person (web BFF, any client) | `Authorization: Bearer <session token>` | the session's user |
  | owner tooling (scripts, curl, monitors) | `X-API-Key: <one of API_KEYS>` | the owner |
  | the Telegram bot | `X-API-Key: <one of SERVICE_API_KEYS>` + `X-Acting-User: <user id>` | that user; without the header, the owner |

  `X-Acting-User` from any other key is refused. The public gateway strips the header
  (`deploy/gateway/routes.toml` via `scripts/render_gateway.py`), so it only works from inside
  the stack; `make prod-check` proves it. `/v1/admin/*` needs the owner (403 otherwise);
  `/v1/telegram/chats/*` needs a service key.
- **A fourth way in, for one route** (P9.2, ADR 0049, flow 1h): `POST /v1/health/ingest` takes the
  user's health token as `Authorization: Bearer <health token>` and nothing else. It is no session: it opens
  no other route, and neither a session token nor an API key opens the ingest
  (`tests/integration/modules/apple_health/test_health_token_scope.py` walks every route of the API
  document). It lives until its user replaces or removes it or deletes the account; a password change and
  the lock after wrong passwords leave it alone.

### 1. OAuth connect
1. `GET /auth/strava/login` (or `POST /v1/me/strava/authorize-url`, which the BFF uses) needs a
   signed-in caller and redirects to Strava's authorize URL with `scope=read,activity:read_all`
   and a signed `state` that carries the user id (ADR 0037).
2. `GET /auth/strava/callback` verifies `state`, exchanges `code` for tokens, upserts athlete +
   encrypted tokens bound to that user. An athlete already bound to another user → 409, nothing
   written; a user has at most one active athlete.
3. Enqueues a `backfill` job. `DELETE /v1/me/strava` deactivates the athlete at once; a worker job
   then deauthorizes at Strava and deletes its tokens and activities.
4. Optional `return_to` on step 1 (exact match against `OAUTH_RETURN_TO_ALLOWLIST`) is signed into
   `state`; the callback then sends the browser back there with a 303 (ADR 0015).

### 1b. Hevy connect and disconnect (P9.12, ADR 0040)
All four routes of `/v1/me/hevy` are in the API document (`PATCH`, the routine push's switch,
since P9.17: flow 1g, step 1); while `HEVY_ENABLED` is false each answers 404. Every error answers a fixed code; no answer and no log line holds the key, and a
body FastAPI refuses is answered `422 invalid_request` without the refused value.
1. `PUT /v1/me/hevy {api_key}`: the key is trimmed and must be 1 to 256 visible ASCII characters
   (else `422 invalid_key`, no call). A connection that is `disconnecting` → `409`, no call. Then
   `GET /v1/user/info` with the key, at high priority, no database session open: Hevy 401 →
   `422 invalid_key`; Hevy down, the budget closed or the breaker open → `503 hevy_unavailable`
   (`Retry-After` when known). Nothing is stored on any refusal.
2. One transaction upserts the connection (`active`, `last_error` cleared; `connected_at` and the
   sync state kept) and the encrypted key. A Hevy account another user holds → `409
   hevy_account_taken` (the unique index decides two requests at once); another Hevy account of
   the same user → `409 hevy_account_differs`: disconnect first. `201` new, `200` new key.
3. After the commit, `hevy_backfill` (flow 1d, step 5) is queued while the first import has not
   finished; its job id `hevy-backfill:{user_id}` keeps one in the queue. The template sync
   `hevy_sync_templates` (flow 1c) and the body read `hevy_sync_body` (flow 1f, P9.16) are queued
   after every `201` and `200`, so a sync or a read that paused on a refused key resumes with the
   new one. The line `hevy_connected` says which were queued (`backfill_enqueued`,
   `templates_enqueued`, `body_enqueued`). While `push_routines` is on, the routine push
   `hevy_push_routines` (flow 1g, P9.17) is queued too, so a push that paused on a refused key
   resumes (line `hevy_push_queued`, `path` `connect`). The answer holds the connection with its
   link counts, the switch and the routine counts (flow 1g, step 1).
4. `DELETE /v1/me/hevy`: one transaction sets `disconnecting` and deletes the key, so no call can
   be made any more; then `hevy_disconnect` is queued (`202`, again while `disconnecting`). The
   job holds the connection (`FOR UPDATE`), then the user's program rows (`FOR KEY SHARE`, flow
   1g, step 13), then deletes the connection, and with it the exercise links, the raw copies of
   the Hevy workouts and the routine mapping (cascade), then, in the same transaction and only if
   it deleted the connection, the
   user's Hevy workouts with their sets (P9.14) and the user's Hevy body measurements
   (`source = 'hevy'`, P9.16); the exercises the links made, the workouts logged here and the body
   measurements of every other source stay the user's (ADR 0040, "Leaving"). A body read that
   writes at that moment holds the connection first, so the job waits for it (flow 1f, step 4). It calls nothing at Hevy, runs also while
   Hevy is off, and keeps no result, so a later disconnect can be queued at once. Nothing is deleted in the Hevy account: the folder and routines the push made stay there. Account deletion
   (`DELETE /v1/me`) does step 4's transaction without the job; the purge's cascade removes the
   rows.
5. Jobs call Hevy for a user only through `HevyAccess.call` (`modules/hevy/access.py`): no call
   while Hevy is off or the connection is not `active`; Hevy 401 → `status=invalid`,
   `last_error=invalid_key` (unless a new key was saved meanwhile) and `HevyPausedError`, which
   pauses only that user. Saving a new key makes the connection `active` again.

While `HEVY_ENABLED` is false a stored key stays as it is, and no job reads it (step 5). It cannot
be removed through the API either, since `DELETE /v1/me/hevy` answers 404 like the other routes:
Hevy is turned on for the user to disconnect, or the user deletes their account, whose step 4
runs whatever `HEVY_ENABLED` says (`docs/operations.md`, "Hevy").

### 1c. Hevy exercise links (P9.13, ADR 0040, "Exercise links, in detail")
Hevy names an exercise by template id; each user's `hevy_exercise_links` say which trainsync
exercise a template stands for.
1. `hevy_sync_templates(user_id)` runs after every `PUT /v1/me/hevy` and once a day: the cron
   `schedule_hevy_templates` runs hourly at minute 41 and queues the `active` connections with
   `user_id % 24` equal to the hour (UTC). Nothing while Hevy is off. Job id
   `hevy-templates:{user_id}`, no kept result.
2. The job reads every page of `GET /v1/exercise_templates` through `HevyAccess`, at low priority,
   no session open (at most 20 pages of 100). `HevyPausedError` → `paused`, nothing written; a
   rate limit or the open breaker → arq `Retry` until the window or the breaker opens again, an
   outage → `Retry` after 60 s, at most 5 tries.
3. One transaction holds the connection exclusively, first (flow 1d, step 2), while it is not
   `disconnecting` (else `skipped`, nothing written) and writes one link for each template
   without one: in the committed map (`modules/hevy/builtin_map.json`, 65 of Hevy's built-in
   templates, keyed by
   template id) → `builtin`, on the built-in exercise; a primary muscle group without a
   counterpart (`cardio`, `neck`, `full_body`, `other`) → `untracked`; the user's own template →
   `created`, with a custom exercise made at once (`hevy-<template id>` as slug, the Hevy title
   as name, muscles and equipment through `modules/hevy/mapping.py`); any other built-in template
   → `pending`. A link that exists only gets Hevy's title, type, muscles and equipment refreshed,
   and only when they changed; never its `origin` or its exercise. A template gone from the list
   keeps its link. Two runs at once take turns at the connection and end in the same rows.
4. `GET /v1/me/hevy/exercises?state=all|created|untracked|pending` lists the caller's links,
   keyset-paginated by template id; `GET /v1/me/hevy` counts them (`exercise_links`).
5. `PUT /v1/me/hevy/exercises/{template_id} {exercise_id | null}`: a built-in exercise or one of
   the caller's, or "not tracked"; another user's answers like a missing one (`400
   exercise_not_found`). The link becomes `manual`; after the commit `hevy_reproject(user_id,
   template_id)` is queued with the link's new `updated_at` in its job id, so every change gets
   its own run; the job re-projects that template's workouts (flow 1d, step 4).
6. `HevyExerciseLinkRepository.resolve` (for P9.14) makes the exercise of a `pending` link when a
   workout first uses its template and turns it `created`; a re-link made meanwhile wins.
   `template_for(exercise_id)`, which the routine push reads (flow 1g, step 3), answers the
   user's link (`manual`, then `builtin`, then `created`, then `pushed`), else the map's template
   of a built-in exercise unless the user linked that template elsewhere, else none.

### 1d. Hevy workout import (P9.14, ADR 0040, "Raw plus projection", "Workout import, in detail")
Each Hevy workout is kept as Hevy sent it (`hevy_workouts.raw`) and projected into `workouts`
(`source = 'hevy'`) and `workout_sets`: the projection, the apply, the read-only rule, the
re-projection, the first import and the incremental sync, which reads the changes after the first
import.
1. Projection (`modules/hevy/projection.py`, pure: no session, no clock). The workout's client id
   is `uuid5("hevy:{workout id}")` in the namespace of `training/client_ids.py`, a set's
   `uuid5("hevy:{workout id}:{exercise position}:{set position}")`; the end is never before the
   start, so a Hevy workout is never the user's open one. A set's template type comes from the
   user's link: `weight_reps`, `reps_only` and the two bodyweight types with a load give the
   weight sent (0 when null), the two assisted types 0, every other type is not stored. A set
   that is not stored counts under the first of seven reasons it meets (`no_link`,
   `unknown_type`, `not_projected_type`, `no_reps`, `reps_out_of_range`, `weight_out_of_range`,
   `untracked`). `completed_at` is spread evenly from start to end over every set of the
   workout, skipped ones included, so a later re-link moves no other set.
2. Apply (`modules/hevy/apply.py`), one transaction per workout. An `updated` workout: the
   connection is held exclusively (`FOR NO KEY UPDATE`, `lock_live`) while it is not
   `disconnecting` (else nothing is written). Every transaction that writes a user's links, Hevy
   workouts, their sets, an exercise made for a link or Hevy body measurements takes it first,
   before any other row, and
   holds it until its end: the apply, the re-projection (step 4), the template sync's write (flow
   1c, step 3), the re-link (flow 1c, step 5), the match job (flow 1e, step 5), the body read's
   write (flow 1f, step 4) and each write of the routine push (flow 1g). So one user's
   Hevy writers take turns, a
   disconnect waits for the writer, and another user's writer never waits (A39; two writers that
   held it side by side deadlocked on the user's statistics version row). Since P9.17 a writer of
   the user's Hevy workouts then holds the user's program rows `FOR KEY SHARE`, in id order
   (`ProgramRepository.hold_shared`), before its first workout row: a Hevy workout can have a
   program day now (flow 1g, step 12), and a program writer locks its rows `FOR UPDATE` first, so
   an edit that removes a day and a writer of a workout of that day take turns instead of
   deadlocking on the user's version row (ADR 0040, "Routine push"; flow 1g, step 13). Then the
   workout row is inserted if new and held `FOR UPDATE`, then the stored copy is read; an
   `updated_at` older than the stored one changes nothing (`stale`). Otherwise the exercise of a
   `pending` link is made (`resolve`) only for a template with a set to store, and the workout,
   its sets (by client id; the sets no longer projected deleted) and the raw row are written,
   each only where a value differs, so the same event twice writes no row and bumps no
   statistics version; a workout started from a pushed routine also gets its program day, once
   (the back-link, flow 1g, step 12). A workout with no set to store keeps its row. A `deleted` event holds the
   connection, then the workout, reads the stored copy again and deletes the workout (its sets
   and raw row by cascade) unless `deleted_at` is older; a workout never seen changes nothing.
   Last in the same transaction, unless the copy was stale, the workout is linked to its Strava
   strength twin, or a link that no longer holds is dropped (P9.15, flow 1e, step 5). The apply calls nothing at
   Hevy, queues no job and sends no message; it names the templates of `no_link` sets, and a
   workout whose row it inserted, for its caller. `apply_updated` applies one fetched workout,
   for the webhook (flow 1e, step 3) as for each event of a read. A read of the
   events feed, which Hevy gives newest first, is applied oldest first (`apply_events`), so a
   workout edited and then deleted ends deleted (A16). Metrics:
   `hevy_workouts_applied_total{event}`, and `hevy_sets_skipped_total{reason}` for every
   projection written.
3. Read-only: set `PUT` and `DELETE`, finish and delete of a Hevy workout answer `409
   managed_by_hevy` after the `404` of another user's workout (`get_writable_or_404` in
   `training/routes/workout_common.py`, an `info` line `workout_write_refused`), also while Hevy is
   off. The start by its client id and a check-in that names it are not refused (flow 7b).
4. Re-projection: `hevy_reproject(user_id, template_id | None)` rebuilds the user's Hevy workouts
   that use the template (all of them for `None`) from `raw`, without a call to Hevy, one
   transaction per workout with the apply's locks in the apply's order; the raw copy is read
   while the workout is held, so a re-projection beside an apply of a newer copy projects the
   newer one. It is queued by a re-link (flow 1c, step 5) and by the template sync: after its
   commit, when a set skipped as `no_link` has a link now, it queues one `hevy_reproject(user_id,
   None)` (`hevy_reproject_queued`). The routine push re-projects, in its own run, the workouts
   that name a routine id it has just stored (flow 1g, step 12). The re-projection queues nothing;
   its job queues the routine push while it is on, after a run that changed a workout (flow 1g,
   step 2). It runs also while Hevy is
   off; once the connection is being removed it stops (`skipped`). Job: `max_tries` 3, no kept
   result; `hevy_sync_total{kind="reproject"}`.
5. First import: `hevy_backfill(user_id)` (`modules/hevy/backfill.py`), queued at connect (flow
   1b, step 3). Job id `hevy-backfill:{user_id}`, `max_tries` 1000, no kept result. A run with no
   live connection, or after the import finished, does nothing (`skipped`). It stores
   `backfill_started_at` the first time, then reads `GET /v1/workouts/events` with `since` the
   epoch, page by page from the page after `backfill_cursor`, through `HevyAccess` at low
   priority, with no session open while Hevy answers. Each page's events go through the apply,
   oldest first, one transaction per workout; a page with a `no_link` set queues
   `hevy_sync_templates` 15 minutes late (its job id keeps one, so the events paths queue one per
   user per quarter hour at most; P9.15, A15), which repairs those sets once their links exist
   (step 4). Then the cursor becomes `{"page": n, "page_count": m}`, never moving back. The last
   page (`page >= page_count`, never an empty page alone) finishes the import:
   `backfill_finished_at`, `last_synced_at`, and `events_since = backfill_started_at`, where the
   incremental sync starts (step 6), so a workout that moved between the pages while they were
   read is read again there. After `HEVY_BACKFILL_PAGES_PER_JOB` pages (20) a run yields: arq's `Retry`
   puts the job back for a second under its own id, behind the jobs queued meanwhile, and
   `PUT /v1/me/hevy` cannot start a second import beside it. A killed worker's job runs again
   after the stored page; the page in flight is read twice and changes nothing the second time.
   `HevyPausedError` (Hevy off, the key refused) → `paused`; a rate limit or the open breaker →
   `Retry` until the window or the breaker opens again, an outage → `Retry` after 60 s; the pages
   applied stay. A Hevy workout without `end_time` makes the client refuse its whole page: the
   job fails there (`error`) and the import stays on that page (A2; owner check 54 in
   `docs/operations.md`).
   The import queues no coach job and sends no message: an old history is not news. Once it
   finishes, its job queues the routine push while it is on (flow 1g, step 2). Lines
   `hevy_backfill_yielded` and `hevy_backfill_finished` (pages and counts, never a title or a
   note), `hevy_workouts_paused`, `hevy_workouts_deferred`; `hevy_sync_total{kind="backfill"}`.
6. Incremental sync: `hevy_sync(user_id)` (`modules/hevy/incremental.py`). Job id
   `hevy-sync:{user_id}`, `max_tries` 5, no kept result, so the cron's next slot can queue it
   again at once (the webhook does not queue it: it applies the one workout it names, flow 1e).
   A run with no live connection does
   nothing (`skipped`). While the first import has not finished it reads nothing, queues
   `hevy_backfill` (its job id keeps one) and answers `import_pending`, so an import whose job was
   lost goes on from its cursor within one interval. Otherwise it reads `GET /v1/workouts/events`
   with `since` = `events_since` less `HEVY_EVENTS_OVERLAP_MINUTES` (60), every page up to
   `page_count`, through `HevyAccess` at high priority (a first import stops at 80 % of the shared
   budget, a sync goes on to 100 %), with no session open while Hevy answers. Then the apply takes
   every event it read, oldest first over all the pages, one transaction per workout, so a workout
   edited and then deleted ends deleted; a `no_link` set queues `hevy_sync_templates` once, 15
   minutes late as the first import does. Then
   `events_since` becomes the run's start, never moving back, and `last_synced_at` its end: what
   Hevy saved while the run read is read again by the next one, and an event read twice changes
   nothing. Pause and deferral as the first import's; a deferred run applied nothing and reads it
   all again. It queues no coach job and sends no message itself; a workout it inserted that
   ended less than `HEVY_SUMMARY_MAX_AGE_MINUTES` (90) before the run's start gets
   `notify_hevy_workout` queued by name (P9.15), and one inserted and deleted again in the same
   read gets none. A run whose applies wrote (`updated` or `deleted` above 0) queues the routine
   push while it is on (flow 1g, step 2). Lines
   `hevy_synced` (pages and counts, never a title or a note), `hevy_sync_import_pending`,
   `hevy_workouts_paused`, `hevy_workouts_deferred`; `hevy_sync_total{kind="incremental"}`. The
   cron `schedule_hevy_sync` runs every minute and queues the sync of each `active` connection
   whose `user_id % HEVY_SYNC_INTERVAL_MINUTES` (15) equals the minutes since the epoch modulo the
   interval: every connected user once per interval, spread over it (ADR 0037); nothing while
   Hevy is off. Its line `hevy_sync_scheduled` (slot, users queued) only in a minute with a
   connection due.

### 1e. Hevy webhook, summary and one session once (P9.15, ADR 0040, "Webhook", "One session once")
Hevy's webhook belongs to the user's API key and is set up by the user on Hevy's site; Hevy's API
has no endpoint for it. It fires for new workouts only and sends `{"workoutId": "<id>"}`, so the
incremental sync (flow 1d, step 6) stays the source of truth for edits, deletions and anything
the webhook missed. No real delivery has been seen by a test (owner check 47 in
`docs/operations.md`).
1. Secret: `POST /v1/me/hevy/webhook-secret` (signed in, the caller's own; `404` while Hevy is
   off or `hevy_not_connected`, `409 hevy_disconnecting`) makes 32 random bytes (`new_token`, 43
   URL-safe characters), stores only their SHA-256 in `hevy_api_keys.webhook_secret_hash` in place
   of the one before, which finds nothing from the commit on, and answers `201` once, with
   `Cache-Control: no-store`: `url` (`PUBLIC_API_BASE_URL` + `/webhooks/hevy`) and
   `authorization` (`Bearer <secret>`), the two values to paste into Hevy's webhook form.
   `DELETE /v1/me/hevy/webhook-secret` clears it (`204`, also when none was set and while the
   connection is being removed). `GET /v1/me/hevy` says `webhook_secret_set` and
   `last_webhook_at`, never the value. A new key (`PUT /v1/me/hevy`) keeps the secret; a
   disconnect deletes the key row and the secret with it, so Hevy's next delivery gets `401` and a
   reconnect needs a new secret. Lines `hevy_webhook_secret_created` (`rotated`),
   `hevy_webhook_secret_removed`, `hevy_webhook_secret_refused`. The web's Hevy card (Me →
   Connections, P9.18) shows the two values once after Create or Rotate, each with a copy button
   and the steps to paste them at Hevy, keeps them only until "Done", a reload or leaving the page,
   and then shows the last delivery with Rotate and Remove.
2. Intake: `POST /webhooks/hevy` (`modules/hevy/webhook_router.py`; `404` while Hevy is off)
   validates, persists and enqueues, and calls nothing at Hevy. The secret first: the
   `Authorization` value without one leading `Bearer ` (any case), 1 to 256 visible ASCII
   characters, whose SHA-256 finds a user whose connection is not `disconnecting`; else `401
   unauthorized` with `WWW-Authenticate: Bearer`, one answer for no, a malformed, an unknown, a
   replaced and a removed secret, nothing stored (`hevy_webhook_refused`, a `warning` with
   `reason`). The lookup is by the unique hash, so the secret itself is never compared. Then the
   body, read to 1 KiB: a JSON object whose `workoutId` is a string of 1 to 64 visible ASCII
   characters (other keys ignored), else `400 invalid_webhook`. Then one `INSERT … ON CONFLICT
   (dedup_key) DO NOTHING` into `webhook_events` with `source = 'hevy'`, `dedup_key =
   sha256("hevy:{user_id}:{workoutId}")` and the payload `{"user_id", "workout_id"}`: the
   intake's own statement, since `hevy` may not import `sync`'s repository. A new row queues
   `process_webhook_event(id)` (job id `webhook:{id}`; a failed enqueue is logged and still
   answered `200`, the retry cron finds the stale `pending` event). The answer is exactly `200`,
   `{"status": "queued"}` or `{"status": "duplicate"}`. `webhook_events_total{aspect="hevy:workout"}`
   counts `queued`, `duplicate`, `refused` and `invalid`. No line holds the secret or its hash.
   The gateway forwards the path in its `webhooks` route (64 KB body limit); its logs hold no
   `Authorization` value (`docs/operations.md`).
3. Processing: `process_webhook_event` (`modules/sync/webhooks.py`) claims the event and keeps its
   status, its metric, its log lines (with `source`) and the retries of ADR 0008 as for a Strava
   event; a Hevy event goes to `handle_webhook_event` (`modules/hevy/webhook.py`), which the
   worker's composition root puts into `WorkerContext.webhook_handlers` (`SourceHandler`, a
   `Protocol` in plain types), so `sync` and `hevy` import neither each other. The handler stores
   the event's `received_at` in `last_webhook_at` (never moving back; no connection or one being
   removed → `ignored`), then fetches `GET /v1/workouts/{id}` with that user's key through
   `HevyAccess` at high priority, no session open: Hevy off, the key refused or a connection not
   `active` → `ignored` (the incremental sync imports it once a key works); Hevy's `404` →
   `not_found`, nothing written (also for an id of another user's account: the secret names the
   user, the key is theirs); a rate limit or the open breaker → `deferred`: the event goes back
   to `pending` and arq tries it again when the window or the breaker opens; an outage or any
   other error → `failed`, retried by the cron with its backoff, a dead letter after 8 attempts
   as a Strava event (`/v1/sync/status` counts Hevy events with Strava's). Then the fetched
   workout, not the event, goes through `apply_updated` (flow 1d, step 2): `applied`, or
   `unchanged` when the sync brought it first; `ignored` if the connection is being removed by
   then. Sets without a link queue the template sync 15 minutes late, as the sync does. An
   `applied` workout queues the routine push while it is on (flow 1g, step 2).
4. Summary: the webhook's processing queues `notify_hevy_workout(workout_id)` by name (job id
   `notify-hevy:{workout_id}`) when its apply inserted the workout; the incremental sync when its
   apply inserted it and it ended less than `HEVY_SUMMARY_MAX_AGE_MINUTES` (90) before the run's
   start; the first import, an edit and a re-projection never (`modules/hevy/summary.py`, line
   `hevy_summary_queued` with `path`). The job (`modules/notifications/hevy_summary.py`) is sent
   like the new-activity message (flow 6b): to the user's linked chat whenever the bot is on, no
   quiet hours; it claims (`hevy_workout`, `workouts.id`) before it sends, so the webhook, the
   sync, a second job and a retry send it once; a definite failure releases the claim and arq
   tries again with the same backoff (5 tries), an unknown outcome keeps it. The text, in the
   user's language and tone: a header line (pack key `hevy.workout`), the line `/done` shows
   (sets, exercises, volume, duration) and the records; no program verdict, also for a workout
   started from a pushed routine, which has its program day since P9.17 (flow 1g, step 12). No
   line holds the workout's title or notes. Outcomes
   `hevy_sent`, `hevy_duplicate`, `hevy_skipped` (gone, or not a Hevy workout), `hevy_disabled`
   (no linked chat), `hevy_unknown`, `hevy_failed` in `notifications_total`.
5. Match (`modules/hevy/match.py`): a Hevy workout links (`workouts.strava_activity_id`) the
   user's nearest activity of a strength sport type (`WeightTraining`, `Workout`, `Crossfit`;
   `STRENGTH_SPORT_TYPES` in `modules/activities/models.py`), not soft-deleted, that starts at
   most `HEVY_STRAVA_MATCH_MINUTES` (20) before or after the workout and that no other workout
   links to; a tie goes to the lower Strava id, and where several Hevy workouts want one activity
   the nearest pair is linked first. Two writers keep the links, each under `lock_live` first,
   then the user's program rows (`FOR KEY SHARE`, flow 1d, step 2) and then the workout rows: the
   apply relinks its own workout last in its transaction (a new
   workout, an edited start, an activity deleted meanwhile; a deleted Hevy workout takes its link
   with it), and the job `hevy_match_activities(user_id, strava_activity_ids)` relinks the user's
   Hevy workouts near those activities or linked to them. `sync` queues that job by name
   (`core/jobs.enqueue_hevy_activity_match`) after the commit of every upsert that holds a
   strength activity: the webhook's `activity create` and `update`, and each backfill and
   incremental page. A link is written only where it differs (line `hevy_strava_linked`), so the
   statistics' version moves only then; an app workout's link is never written. The job has no
   fixed id, `max_tries` 3, no kept result, runs also while Hevy is off, and answers `skipped`
   without a live connection. So whichever of the two arrives second links them.
6. One session once: `stats/consistency.training_days` leaves out an activity that any workout of
   the user links to, app or Hevy (flow 7e). The new-activity message is skipped for an activity
   that a Hevy workout stands for (flow 6b): the workout's summary is that session's message.
   When Strava arrives first there is no Hevy workout yet, so both messages are sent.

Left open, reported to the owner at the Hevy checkpoint (`docs/log/P9.19-brief.md`, O;
`docs/log/P9.15-brief.md`, A3, A17, A43, A46; R9): a
cardio-only Hevy workout and the same run from Strava count as two sessions; the endurance block
keeps a linked twin; an activity whose sport type changes at Strava from strength to another
keeps its link until the workout's next apply, and of two Hevy workouts the farther one that
arrived first keeps the activity until a match job for it runs; a session whose Hevy workout came
without a summary and whose Strava twin arrives later gets neither message; refused deliveries
have no rate limit of their own.

### 1f. Hevy body measurements (P9.16, ADR 0040, "Body measurements")
Hevy keeps one entry per date (`GET /v1/body_measurements`, 10 a page, no "since" parameter). The
body read (`modules/hevy/body.py`, its job in `modules/hevy/tasks.py`) copies three values of each
entry into `body_measurements` with the lowest precedence; nothing is written to Hevy.
1. Queued: `hevy_sync_body(user_id)` by `PUT /v1/me/hevy` after every `201` and `200` (flow 1b,
   step 3), and by the cron `schedule_hevy_body`, hourly at minute 23, for the `active`
   connections with `user_id % 24` equal to the hour (UTC): each connected user once a day.
   Nothing while Hevy is off; the line `hevy_body_scheduled` (`hour`, `users` queued) every hour.
   One job id for both, `hevy-body:{user_id}`; `max_tries` 5 (a deferral is a try; once they run
   out, the next day's run reads again); no kept result, so a connect right after a run queues it
   again at once.
2. Read (`read_body`): a short session reads the connection; none, or `disconnecting`, →
   `skipped`, no call. Then pages of `GET /v1/body_measurements` through `HevyAccess` at low
   priority (the shared budget stops it at 80 % of a window, as the first import), with no
   session open while Hevy answers. While `body_synced_at` is null a run reads every page up to
   `page_count`. Later runs look at page 1: while its dates fall strictly from the first entry to
   the last (newest first; also with 0 or 1 entry) they read the newest `HEVY_BODY_PAGES` (3)
   pages, otherwise every page. No run reads more than 1000 pages. Hevy's order is not documented
   and was never seen (ADR 0040): a run that does not see newest first reads everything, and
   `HEVY_BODY_PAGES=1000` makes every run do so.
3. Values (`day_values`, pure): `weight_kg` → `weight`, `fat_percent` → `body_fat_pct`,
   `lean_mass_kg` → `lean_mass_kg`; circumferences and the picture are not read. An entry read
   twice (the list moved between two pages) counts once, as first read. A null is no value; so is
   a value that is not above 0 and below its kind's limit, before and after rounding half up to
   0.01 (also NaN and infinity), which counts as `skipped`.
4. Write (`store_body`, one transaction): the user's connection `FOR NO KEY UPDATE` first
   (`lock_live`; none or `disconnecting` → `skipped`, nothing written), then `users.timezone`,
   then `BodyMeasurementRepository.replace_hevy_days`: one row per date and kind at 12:00 of that
   date in the user's zone with the Hevy key (Data model, "Body and goals"), in upserts of at most
   1,000 rows that insert a new row, update `value` and `measured_at` where either differs and
   write nothing for an equal row, so a read that changed nothing moves no data version. Then the
   user's Hevy rows that the read did not hold are deleted, within what it read: every one after a
   read that reached the last page; otherwise, while the dates fall strictly over every entry
   read (page 1's order says nothing of the pages after it), those from local midnight of the
   oldest date read on; otherwise none: a newest read whose later pages hold an earlier date than
   the pages after them (a back-dated entry under an order by creation would move the bound to its
   date), or a read in another order that stopped at 1000 pages, whose oldest date bounds nothing
   (P9.16's QA finding 1, closed in P9.17: `BodyRead.removal`,
   `test_the_removal_of_each_kind_of_read`). So a value set to null at Hevy, or one that cannot be
   stored, removes its row, and an entry deleted at Hevy goes once a read covers its date. Last, `body_synced_at` = now. One user's Hevy writers take turns
   with this write and a disconnect waits for it (flow 1d, step 2); another user's writers do not.
   The order of the locks is proven by the recorded statements
   (`test_the_write_takes_the_user_s_connection_first`) and by the writers test (case `body sync`
   of `test_hevy_writers_take_turns.py`), not by a burst-worker test: run without the lock, the
   burst-worker test of the body read beside the sync's apply stayed green, as the race allows.
5. Outcomes, each counted in `hevy_sync_total{kind="body", outcome}`: `synced`, with the line
   `hevy_body_synced` (`read` `all` or `newest`, `order` `newest_first` or `other`, `pages`,
   `page_count`, `entries`, `inserted`, `updated`, `deleted`, `unchanged`, `skipped`: counts only,
   never a date or a value of an entry); `paused` on `HevyPausedError` (Hevy off, the key refused,
   the connection not `active`, also after a disconnect between two page calls) and `skipped`
   without a live connection, each with `hevy_body_paused` (`outcome`) and nothing written;
   `deferred` on a rate limit or the open breaker (arq `Retry` until the window or the breaker
   opens again, plus a second) or an outage (`Retry` after 60 s), with `hevy_body_deferred`
   (`error`, `resume_at`): that run wrote nothing and the next try reads from page 1; `error` on
   any other exception, which is raised again (arq logs it and does not try again; the next day's
   run reads again).
6. What the user sees: the daily values (flow 7f) take a Hevy value on a day without another
   source's value of that kind: `GET /v1/training/body-metrics`, the BMR, the statistics' body
   block and weight series, the trend and goal progress; `GET /v1/body/measurements` lists the
   Hevy rows (`source` `hevy`, `source_name` `Hevy`). A Hevy row deleted through
   `DELETE /v1/body/measurements/{id}` comes back with the next read that holds its date. A row a
   later read holds moves to the noon of the user's zone at that time; one it does not hold keeps
   its noon, whose local date holds for a zone change of up to 11 hours. A reconnect starts with a
   new connection, so its first read takes every page again (flow 1b, step 4 deleted the rows).

Left open, owner check 52 in `docs/operations.md` (ADR 0040, "Open points"; A11 of
`docs/log/P9.16-brief.md`): the order of
Hevy's list, whether the app can delete an entry, and that `weight_kg` and `lean_mass_kg` hold
kilograms whatever the account's unit. Page 1 cannot tell an order by date from an order by
creation that looks the same: a back-dated entry deeper than page 1 is not seen by a newest read,
a newest read whose pages hold one removes nothing, and an older entry deleted at Hevy stays here
until a read of every page (a reconnect, a page 1 that is not newest first, or `HEVY_BODY_PAGES`
1000). Hevy pages by position, so an entry deleted
at Hevy while a run pages through the list moves the rest one place forward, and the entry at that
page boundary is not seen: its rows are deleted and come back with the next read that holds it.
No answer shows the read's state (`body_synced_at`), and no screen needs it: the web's Hevy card
shows the import's pages, the last sync and the counts (A3 of `docs/log/P9.18-brief.md`). The
privacy page says what the read takes, that a disconnect removes the Hevy values, and that a Hevy
value deleted here comes back with the next read while Hevy holds it (P9.18).

### 1g. Hevy routine push (P9.17, ADR 0040, "Routine push")
For a user who switches it on, the active program is one Hevy folder with one routine per program
day, written with the user's own key: the one job that writes to Hevy. Nothing is ever deleted at
Hevy (its API has no delete). The run is `modules/hevy/routine_push.py`, its job
`hevy_push_routines` in `modules/hevy/tasks.py`; diagram 39.
1. Switch: `PATCH /v1/me/hevy {push_routines}` (signed in, the caller's own; `404` while Hevy is
   off or `hevy_not_connected`, `409 hevy_disconnecting`, `422 invalid_request` for a body that
   is not `{"push_routines": true}` or `false`, a strict JSON boolean, the value never repeated):
   one `UPDATE … WHERE status <> 'disconnecting'`, allowed while `invalid` (the push then waits
   for a new key). After the commit `true` queues the push, also when it was on; `false` queues
   nothing, sends nothing and keeps the mapping, so the back-link goes on and switching on again
   writes only what changed. Lines `hevy_push_routines_set` (`push_routines`, `push_enqueued`)
   and `hevy_push_routines_refused`. `GET`, `PUT` and `PATCH /v1/me/hevy` answer `push_routines` and
   `routines`: `managed` (rows with a routine id), `unmanaged` (`routines_created` less
   `managed`, never below 0), `errors` (rows with a `last_error`) and `pushed_at` (the latest
   write of a routine, null before the first).
2. Queued by job name, `hevy_push_routines(user_id)` with job id `hevy-push:{user_id}`
   (`core/jobs.py`), so many triggers make one push. By `training` after its commit
   (`queue_routine_push` in `training/routes/workout_common.py`; `training` imports nothing of
   `hevy`): an activation, a `PUT` or a revert of the active program whose `change` wrote a
   version, a finish that finished the workout; since P9.5 also by `proposals`, with the same
   function after its commit: an approval that wrote a version of the active program, and a weekly
   review that applied minor changes to it (flow 7g); nothing while `HEVY_ENABLED` is false, and
   whether the user's push is on is the job's to decide; a failed enqueue is a `warning`
   `hevy_push_not_queued` with the error's type, and the route answers as before. A program's
   delete queues nothing. By the Hevy side only while the user's push is on (`queue_push`, line
   `hevy_push_queued` with `path`): `hevy_sync` after a run whose applies wrote, the webhook's
   processing after `applied`, `hevy_backfill` once, when it finishes, `hevy_reproject` after a run
   that changed a workout, and `PUT /v1/me/hevy` (`connect`); and by `PATCH` with `true`. Daily:
   the cron `schedule_hevy_routines`, hourly at minute 53, queues the `active` connections with the
   push on and `user_id % 24` equal to the hour (UTC); nothing while Hevy is off; line
   `hevy_routines_scheduled` (`hour`, `users`). Job: `max_tries` 10 (deferrals, waits and re-runs
   are tries; once they run out, the next trigger or the daily run queues it again), no kept
   result, so a trigger right after a run queues it at once; its Hevy calls ask the shared budget
   at low priority.
3. Read, in one session without a lock: Hevy off (checked first) or a connection that is not
   `active` → `paused`, and no connection or one being removed → `skipped`, each before any write,
   so no marker stands for a create that cannot be sent. Then the user's data version (ADR 0038),
   the switch, the active program's days by place and `current_version`, for each day its planned
   exercises with the suggestions `GET /v1/training/programs/active/next-day` shows for it
   (`workout_detail.planned_exercises`, ADR 0018) and each exercise's template (`template_for`,
   flow 1c), the user's rows and `user_settings.lang`.
4. Remove, in a transaction of its own: the rows of days outside the active program (none active:
   every row); their routines stay in Hevy and count as unmanaged. Also while the switch is off;
   then the run ends there (`off`).
5. Rows, in one transaction before any call: a row for each day of the program without one, and
   the current version on the rows whose version differs, without a call, since a routine whose
   payload did not change stands for the new version too.
6. Folder: every row of the program shares one folder; without one a folder titled with the
   program's name is made once (step 10). It is never renamed: the client has no folder update, so
   a renamed program keeps the folder's first title.
7. Payload (`routines.py`, pure): the day's name as title, the folder, trainsync's note in the
   user's language (pack key `hevy.routine_note`, which the worker passes in, since `hevy` cannot
   read the packs; no language: `BOT_LANG`), and the day's exercises in place order, each with its
   template, its rest, and `sets` copies of one `normal` set with `rep_range` (plain `reps` when
   both ends are equal) and the suggested `weight_kg`, left out when there is none. No warm-up
   set, superset or exercise note. The day's hash is the SHA-256 of the canonical JSON of the
   body as sent, with the template each exercise it leaves out would be made with (step 8) under
   `left_out`; the program's name, the version and the time are not in it.
8. Templates, only for a day that needs a write: an exercise without a template gets one, once
   per run. First the user's template list is read (once per run, as the template sync reads it)
   and a custom template with the exercise's name that no link names is taken; else
   `POST /v1/exercise_templates` with the name, `reps_only` for a bodyweight exercise and
   `weight_reps` otherwise, and muscles and equipment through the reverse tables of `mapping.py`
   (not paced: Hevy's per-account limits name no template). Its link is `pushed`, written under
   `lock_live`; a `created` link the template sync wrote for it meanwhile is taken over, any other
   link stays. A template Hevy refuses leaves its exercise out of the routine
   (`template_failed:<exercise ids>` in the row's `last_error`, a `warning`
   `hevy_template_refused` with the status) and stays in the day's hash, so that create is sent
   again only once the day changes (step 9).
9. Routines, day by day in place order: a day whose hash equals the stored one makes no call; a
   day with nothing to send makes no routine call, stores its hash with `no_exercises` and leaves
   its routine as it is; a routine not made yet is made once (step 10); one whose hash differs
   from the stored one is written again (`PUT`, the whole routine). A day that met a refused
   template create keeps that hash, whether it sent nothing or its other exercises, so a run with
   nothing changed makes no Hevy call at all: no template list, no create, no routine. A day that
   changed, a rename of the exercise left out included, is tried again, its refused template
   creates with it. Hevy's `404` to an update (the user deleted it in the app): the row loses it,
   `routines_created` goes one down, and the day's routine is made again in the same run. A
   payload Hevy refuses keeps the day's hash (step 7) and `hevy_refused:<status>` and is not sent
   again until the day changes, also when only an exercise it leaves out changes (a `warning`
   `hevy_routine_refused` with the status, never Hevy's text); the run goes on. trainsync wins at
   its next change: an edit made in Hevy lasts until then, as the note says.
10. Once-only creates: no session is open while Hevy answers. Before a folder or routine create
    one transaction commits its marker (`create_sent_at`) on the rows it creates for; right after
    the call another stores the id and clears it. The client never retries a create; one whose
    outcome is not known (no answer, or one it cannot read) keeps its marker and the job waits
    60 s, as after an outage. A later run that finds a marker reads Hevy's list of that kind (every
    page, at most 100) and takes the first match: a folder with the program's name, or a routine
    in the row's folder with the day's name, used by no row of the user's, made at most 5 minutes
    before the marker or later (an answer without `created_at` matches without the bound). A
    routine taken so counts as made and is written with trainsync's content in the same run; when
    nothing matches, the marker is cleared and the create is sent.
11. Pacing: before each folder create, routine create and routine update one transaction takes
    the connection (`lock_live`), reads the switch again (off: nothing more is sent, `off`) and
    logs the write in `routine_writes`. A write that would be the 41st routine create, the 21st
    update or the 21st folder create within 5 minutes is not sent: the job waits by arq `Retry`
    until the oldest logged write of that kind is 5 minutes old, plus a second (`limited`, line
    `hevy_routines_limited` with `write` and `resume_at`). A time counts from the decision, so a
    call that never went out still counts until it leaves the window. The shared budget's denial,
    a `429` and the open breaker defer as in the other Hevy jobs, until the window or the breaker
    opens, plus a second; an outage 60 s (`deferred`, `hevy_routines_deferred`).
12. Back-link (spec item 8): `write_projection` (the apply and the re-projection, flow 1d) gives a
    Hevy workout whose `routine_id` a row of the user's maps, and that has no program day, that
    row's day and the version row of the version the row holds (`apply.link_day`), once: a later
    apply never moves or clears it, a removed day clears it by its own `SET NULL`, and a routine
    no longer mapped links nothing. So the next-day rotation and the adherence count a session
    logged in Hevy from a pushed routine (the suggestions read its sets as before, P9.14). A run
    that stored a routine id it did not have re-projects the user's Hevy workouts whose raw copy
    names it (`reproject_these`), so a workout imported before its routine's id was stored gets
    its day (`relinked`).
13. Locks: every write of the push takes the user's connection first (`lock_live`), so it takes
    turns with the user's other Hevy writers, a disconnect waits for it, and a disconnect between
    the read and a write leaves it writing nothing (`skipped`). Every writer of a user's Hevy
    workouts (the apply of an update and of a delete, the re-projection, the match job, the
    disconnect's delete) and the push's insert of rows, which name program days, hold the user's
    program rows `FOR KEY SHARE` in id order between the connection and their first such row
    (`ProgramRepository.hold_shared`; flow 1d, step 2). The disconnect holds its connection
    `FOR UPDATE`, then the programs, and only then deletes: the connection's delete reaches the
    mapping rows by cascade, as an edit's delete of a day does.
14. Re-run: the run reads the user's data version again at its end; when it moved during the run
    (an edit, a set, a back-link of step 12), the job asks for `Retry` in 5 s (`rerun`), since arq
    refuses the job id of a trigger while the push runs.
15. Outcomes, each counted once in `hevy_sync_total{kind="routines", outcome}`: `pushed` (a write
    went out or a create was settled; line `hevy_routines_pushed`: `program_id`, `version`, `days`,
    `folder` `kept` / `created` / `taken`, `created`, `taken`, `updated`, `unchanged`, `removed`,
    `templates_created`, `templates_taken`, `left_out`, `refused`, `relinked`; counts and ids only,
    never a title, a name, a note or a weight), `unchanged` (the same line, nothing written at
    Hevy), `off` (`hevy_routines_off`, the same counts without `program_id`, `version` and `days`:
    at the read only `removed`, after a switch-off during the run also what it made before the
    stop, such as `folder` `created`), `paused` and `skipped` (`hevy_routines_paused`, `outcome`),
    `deferred`, `limited`, `rerun` (each a `Retry`), `error` (any other exception, raised: arq logs
    it and does not try again; the next trigger or the daily run does).

Left open, owner checks 49 to 51 in `docs/operations.md` (ADR 0040, "Open points"; "Not found out
in plan mode" of `docs/log/P9.17-brief.md`): the folder and its routines in the Hevy app with the suggested weights
(the spec's last acceptance criterion); whether Hevy's list shows a routine created a moment ago,
which the settling relies on; whether real routines and folders carry `created_at`; Hevy's answer
at its per-account limits and when their windows start (the fake's `429` with an empty body is its
guess); whether Hevy accepts `reps_only` for a created template, a `weight_kg` of 0, a `rep_range`
on a `reps_only` exercise and `folder_id` in a `PUT`. Reported to the owner at the Hevy checkpoint
(`docs/log/P9.19-brief.md`, O): an app workout's set `PUT` beside an edit that removes its day can
still deadlock on the user's version row (older than P9.17, A7 of the brief). A rollback of
migration 0027 turns `pushed` links into `manual` and drops the mapping, while the routines stay in
Hevy (B4; the rollback table in `docs/operations.md`, "Rollback").

### 1h. Apple Health by an iOS Shortcut (P9.2, ADR 0049)
Apple Health has no server that could be asked, so the user's iPhone sends: a Shortcut that the user
builds after [apple-health-shortcut.md](apple-health-shortcut.md) reads the last days from Health and
posts them whenever an app they chose is opened. A locked phone cannot read Health, which is why it is an
app and not a time of day. trainsync asks nobody for this, queues no job and has no setting or switch for
it. The code is `modules/apple_health`, the writes are `modules/body`'s; diagram 44.
1. Token: `POST /v1/me/apple-health/token` (signed in, the caller's own) makes 32 random bytes
   (`new_token`, 43 URL-safe characters), stores only their SHA-256 in `health_ingest_tokens.token_hash`
   in place of the one before, which finds nothing from the commit on, sets both times of step 7 to null
   and answers `201` once, with `Cache-Control: no-store`: `url` (`PUBLIC_API_BASE_URL` +
   `/v1/health/ingest`) and `authorization` (`Bearer <token>`), the two values for the Shortcut.
   `DELETE /v1/me/apple-health/token` removes it (`204`, also when none was set). `GET
   /v1/me/apple-health` answers `url`, `token_set`, `token_created_at`, `last_request_at` and
   `last_data_at`, never the token. Lines `health_token_created` (`replaced`) and `health_token_removed`
   (`removed`). The web makes, replaces and removes it on `/me/health` (P9.21, `features/health`), where the two
   values are shown once and held in the page's state alone; the guide does it with `curl` too.
2. Credential: `POST /v1/health/ingest` looks the SHA-256 of its bearer value up, for an account that is
   not marked deleted. No, a malformed, an unknown, a replaced and a removed token, a session token and an
   API key get one answer, `401` with `WWW-Authenticate: Bearer`, before the body is read
   (`health_ingest_refused`, a `warning` with `reason` `no_credential` or `unknown_credential`).
3. Limit: 60 requests per user and clock hour, counted in Redis (`health:ingest:{user_id}:{hour}`) under
   the user, so that a new token gives no fresh hour. The next one is a `429` with `Retry-After` and
   stores nothing, its time neither. A constant (`REQUESTS_PER_HOUR`). Without Redis the route answers
   `500`, as a login does.
4. Body: read with no transaction open, up to 900,000 bytes (`MAX_BYTES`; the gateway cuts at 1 MB with
   an empty answer, so up to here the words are ours), and as JSON by hand, so that no answer of the
   framework can repeat a line. `samples` is a text with one line per sample, or a list of such texts:
   `kind | value | unit | start date | source`. More bytes or more than 5,000 lines (`MAX_LINES`) are a
   `413`; no JSON, no text there or dictionaries a `400`, each with words that say what to change in the
   Shortcut. A refused body stores the time of its request and nothing else.
5. Lines (`lines.py`, pure): a line that cannot be used is left out and the others are stored. Seven kinds
   are taken, by the words of the guide and Apple's English names (`KIND_NAMES`): weight, body fat, lean
   body mass, height and resting heart rate as samples, steps and active energy as one total per day.
   Units are converted to kg, cm and kcal (`UNITS`), a missing one is never taken for kg, and a body fat up
   to 1 is a share. A value is a plain number with a point or a comma; one that can be read as thousands
   and as decimals is refused, not guessed. A date is written `YYYY-MM-DD` and in no other form of ISO
   8601 (a week would be read as its Monday). A sample's needs a time and an offset; a total takes the
   plain day too, and its day is the one the phone wrote. Several different values for one kind and day in
   one request are all refused, since nobody knows which is right, and nothing is ever added up. Each fault
   has a fixed code and text (`PROBLEM_TEXTS`), of a line with several only the first is named, and a
   problem holds the number of a line and never a word of it. Lines that came and were all left out, with a
   problem, are a `422` with the first one; a `200` with zeros would read like success. No line at all is a
   `200` with `no_samples`.
6. Write, in one transaction: the token's row first (`FOR NO KEY UPDATE`), looked up by the hash again, so
   that a token replaced or removed while its request was arriving ends in the `401` of step 2 with nothing
   stored, and no time under the new one. Since P9.3 then the user's row (`FOR NO KEY UPDATE`, an account not
   marked deleted, else the same `401`), which every batch of an import of the export takes first, so that the
   two take turns on the samples they both write (flow 1i). Then the samples with the sample key and the source
   `apple_health` (`put_samples`, 1,000 a statement, insert or nothing), then the totals (`daily_totals`,
   the higher value stays), then the times. One user's requests take turns on that row: without it two that
   sent the same samples in opposite order ended in a deadlock in every round tried (ADR 0049). What ends a
   token waits for the request that is being stored: a new token, its removal, and the deletion of the
   account, which takes the row before any other. An error of the database is a `503` with nothing stored
   (`health_ingest_failed`, an `error` line with the error's type alone, since its text holds the samples).
7. Answer: `inserted`, `updated`, `duplicate`, `ignored` and `refused` add up to the lines that are not
   blank; `by_kind` counts the used ones, `problems` names what was wrong. The line `health_ingest` has the
   same counts and the problems' codes; a body refused whole is `health_ingest_refused` at `info` with its
   `status`. No line and no answer of this route holds a value, a date of a sample, a source's name or the
   token.
   `last_request_at` is when a request under this token last passed steps 2 and 3 and either arrived whole,
   whatever came of it but a 5xx, or was a `413` for its bytes, which is read only up to the bound of step
   4; `last_data_at` when one last had a line that could be used, new or known.
   The two are all the server knows about the phone, and `/me/health` shows them: trainsync tells nobody that a
   Shortcut has stopped (whether the iPhone does is not known, guide section 13).
8. What the user sees: a sample is a measurement like any other (flow 7f), so a weight from the phone is in
   the day's weight, the trend, the goals, the statistics, the BMR and the estimate of what they burn. Which
   weight counts where one is typed and one measured on a day: Data model, "Body and goals". Steps and
   active energy are read by `GET /v1/body/daily-totals` alone, and no calculation uses them. A sample
   deleted here comes back while the phone still sends it. The privacy page names the seven kinds, the
   device's name on a measurement and the token's fingerprint (P9.21).

Left open: what an iPhone really writes, shows and does, owner checks 55 to 67 in `docs/operations.md`; a
total that was too high stays (ADR 0049); which of a typed and a measured weight counts, the owner's
question, to be answered before the deploy. The import of the export file is flow 1i: it reads the file's
own names and units (`EXPORT_TYPES`, `EXPORT_UNITS` in `kinds.py`, beside the Shortcut's) and writes under a
source of its own, `apple_health_export`.

### 1i. Apple Health export, an import of the whole history (P9.3, ADR 0050)
The Health app's "Export All Health Data" writes everything it holds into one zip, which can hold an XML of
gigabytes (`docs/research/apple-health-export-file.md`); trainsync reads it once, beside the last days that
the Shortcut sends (flow 1h). No serverless function of the web takes such a file, so it goes in pieces
straight to the API under a token of that one import (ADR 0011's update), and the worker reads it as a
stream. A user sends it from the web's page on `/me/health` (step 11) or by the `curl` walk of
[apple-health-import.md](apple-health-import.md).
The code is `modules/apple_health`, the writes are `modules/body`'s; diagram 45.
1. Open: `POST /v1/me/apple-health/imports` (signed in, the caller's own) with `{"size": <bytes>}`, a whole
   number above 0 (else `422`). In this order: a size above `HEALTH_IMPORT_MAX_BYTES` is `413 too_large`; an
   import of the user's that has not ended is `409 import_open` with its `id`; a fourth open within 24 hours,
   counted from the rows, is `429 too_many_imports` with `Retry-After`; the sizes of every user's imports that
   have not ended together with this one above `HEALTH_IMPORT_TOTAL_BYTES`, or a disk that would keep less
   than 256 MiB beside the file, is `503 no_room` with `Retry-After: 3600`. Then one transaction writes the
   row (`uploading`, `expires_at` 24 hours on) and makes the import's directory with an empty `upload.zip`;
   of two opens at once the partial unique index lets one through, and the other gets the `409`. The answer is
   `201`, once, with `Cache-Control: no-store`: `id`, `state`, `size`, `received` 0, `piece_bytes`
   (8,388,608), `upload_url` (`PUBLIC_API_BASE_URL` + `/v1/health/imports/{id}`), `authorization`
   (`Bearer <token>`: 32 random bytes of which only the SHA-256 is stored) and `expires_at`. Beside it,
   signed in: `GET /v1/me/apple-health/imports` (newest first, those that have not ended and those that ended
   within 30 days), `GET …/{id}` (`404` for another user's, as for none), `DELETE …/{id}` (step 9) and
   `POST …/{id}/token`, a new token for an upload that goes on after a page or a window was closed: the old
   one stops at once, `expires_at` does not move, and an upload that has ended or run out gets
   `409 not_uploading`. Line `health_import_opened`.
2. Credential: `GET /v1/health/imports/{id}` and `PUT /v1/health/imports/{id}/pieces/{offset}` take the
   import's token and nothing else (scheme `HealthImportToken`): its SHA-256 and the id of the path must name
   one import, before its `expires_at`, of an account not marked deleted; an import that has ended has no
   token. None, a malformed, unknown, replaced or run-out token, one of another import or of an import that
   has ended, a session token, an API key and a health token get one answer, `401 credential_refused` with
   `WWW-Authenticate: Bearer`, before the body is read; and the token opens no other route. No transaction
   stays open while a piece arrives. The `GET` answers `id`, `state`, `size`, `received` (where the next
   piece starts), `piece_bytes` and `expires_at`.
3. A piece, the next bytes of the file as the body, with any `Content-Type`. In this order: no
   `Content-Length` is `411 length_required`; a piece that lies wholly before `received` was sent again and
   is a `200` with the state, nothing written (the last piece sent again queues the read again); one that
   starts elsewhere than `received` is `409 wrong_offset` with `received`; one above 8 MiB or past the opened
   size is `413 too_large`; a disk that would keep less than 256 MiB beside it is `503 no_room` with
   `Retry-After`. Then the body is written into `<HEALTH_IMPORT_DIR>/<id>/upload.zip` at its offset as it
   comes, never held whole; then `fsync`. A piece never makes the file shorter: another request for the same
   piece can still be open (a retry after a break the server has not noticed), and a cut would take its
   bytes. What a broken piece left beyond the count is written over by the next pieces. A fault of the disk is
   `503` (`no_room` for a full disk, `not_stored` for another one, `health_import_piece_failed` with its
   `reason`); a body that breaks off or ends short is `not_stored`, a longer one `413`. Only then one
   transaction takes the import's row, by the same token again, and counts the piece: `received` moves there
   and nowhere else. A token that ended, ran out, was replaced or lost its account meanwhile is the `401`, and
   nothing counts; a count that stands elsewhere by then is `409 wrong_offset`; a database that does not take
   it is `503 not_stored`, and the bytes beyond `received` are written over by the next pieces. The piece that
   completes the size makes the import `queued` (`uploaded_at`, line `health_import_uploaded`) and queues the
   read, `health_import_read` with the job id `health_import:<id>`. A queue that cannot be reached does not
   refuse that piece (`health_import_queue_failed`): sent again it queues the read, and so does the sweep
   after 5 minutes. A stored piece writes no line; `health_import_bytes_received_total` counts its bytes.
4. From another origin: the two upload paths are the API's only CORS rule (`ImportUploadCors`, outside the
   demo's guard). One origin, that of `DASHBOARD_PUBLIC_URL` (scheme, host and port), may send `GET` and `PUT`
   with `Authorization` and `Content-Type`, without credentials, and read `Retry-After`; a preflight is kept
   600 s. No other path answers any origin, and no other origin gets `Access-Control-Allow-Origin`. An empty
   value, or one that is no `http` or `https` URL with a host, allows no origin, and the API logs
   `health_import_no_origin` at its start. A preview of the web on Vercel has an origin of its own and gets no
   upload. Through the gateway the two paths are the route `health-import`: 9 MB a request and 240 requests a
   minute per client, listed before `api`. The API refuses a piece above 8 MiB before it reads it, so Caddy's
   9 MB is a second bound behind the API's.
5. The read, in the worker. `health_import_read` (its own timeout of 1,800 s, 5 tries of arq's, no kept
   result, so that the same job id can be queued again) first claims the import under its row: `queued` or
   `reading` becomes `reading` with one more attempt, `read_bytes` 0, the counts empty, `started_at` and
   `heartbeat_at` now; the fourth claim fails it (`stopped_too_often`) and removes its directory; an upload
   that goes on is not read (`not_queued`), an ended import is `ended`, a missing one `gone`. The staging file
   is made anew. The read runs in a thread (`asyncio.to_thread`), so the loop goes on with every other job,
   and looks at its stop flag after every MiB of XML. Every 2 s the job writes `read_bytes` and
   `heartbeat_at` under the import's row alone, for this attempt; once the import is no longer being read by
   it (a cancel, the deletion of the account, the sweep), it sets the stop flag and the run ends as `ended`
   (`health_import_stopped`).
   - The zip: a zip by its first bytes; its member list bounded on what `zipfile` reads of it (no read above
     8 MiB while the list is read, at most 50,000 members); the main XML found by its start
     (`<!DOCTYPE HealthData` or `<HealthData`) among at most 16 `.xml` members at most one folder deep and not
     under `__MACOSX/`, whatever its name; a password, a way of packing other than stored or deflate, members
     that overlap, a CRC-32 that does not match: each a fault. Nothing is unpacked to disk, and no name from
     the zip is used as a path, logged or answered.
   - The XML, read as a stream: its bytes bounded by `HEALTH_IMPORT_MAX_XML_BYTES`, and their ratio to the
     zip's bytes read by `HEALTH_IMPORT_MAX_RATIO`, both counted after every MiB; what stands before
     `<HealthData` (at most 1 MiB, the DTD in it) cut away before `pyexpat` sees it, so neither the broken DTD
     of iOS 16.0 and 16.1 nor an entity reaches the parser; at most 1 MiB that the parser holds of one token,
     by its own byte index, and a depth of 32.
   - Each `Record` straight under `HealthData` of the seven types of `EXPORT_TYPES` becomes a sample (weight,
     body fat, lean body mass, height, resting heart rate; at most 500,000 a file) or a record of a day's
     total (steps, active energy; from at most 1,000 sources), or is left out with a code (`left_out`); a
     copy inside a `Correlation` and the sums of a `Workout` are not read. The point is the decimal sign, a
     unit is matched with its case (`EXPORT_UNITS`: `Cal` and `kcal` are a kcal, `kJ` is divided by 4.184,
     `cal` is refused), a body fat is a share. The day of a record is the local day of its start in the
     account's time zone at the claim: the offset in the file is that of the export, so an export of the same
     history with another offset changes nothing.
   - The samples, and the records of totals keyed by themselves, go into a SQLite file beside the upload: a
     record that repeats another one exactly apart from its device is one (`repeats`). A sample is rounded as
     it is stored, a record of a total not; once the file has been read to its end, each kind and local day
     gets the source with the largest sum of that day, rounded once, and a day whose largest sum is not above
     0 or not below the kind's limit is left out (`total_range`). Memory stays flat: the test of acceptance 1
     reads 1,000 and 100,000 records each in a process of its own and bounds the peak and its growth.
6. Write: nothing reaches PostgreSQL before the read has ended. Then the samples (source
   `apple_health_export`, the sample key, insert or nothing), then, of a file read to its end alone, the
   totals (`daily_totals` under `apple_health_export`, the larger stays), 1,000 rows a transaction. Each
   batch takes the user's row first (`FOR NO KEY UPDATE`; an account marked deleted writes nothing), then the
   import's (still `reading` by this attempt, else nothing more is written), then its rows, then the counts
   so far with `heartbeat_at`. The ingest of the Shortcut takes the user's row after its token's, so the two
   take turns and never meet in the rows they both write (Data model, `health_ingest_tokens`). Then, under the
   import's row, the end: `done` (the token gone, `read` the whole size), or `failed` with the file's fault
   and `read` as far as it came. The directory goes with the staging file in it as soon as the import has ended,
   however it ended; a run that is tried again (step 7) finds it there.
   Lines `health_import_done` or `health_import_failed` (a `warning`, `code`), with the counts and the
   seconds of the read (`health_import_read_seconds`); `health_import_runs_total` counts each outcome.
   **What a damaged file keeps:** after a fault of the XML (`damaged_ios16`, `damaged`, `no_health_data`,
   `token_too_long`, `too_deep`) the samples read before it are written, and no total, as the fault's text
   says; after any other fault of the file nothing is written, since a CRC-32 that does not match is known
   only at the member's end and nothing read before it can be trusted (`damaged_zip`, `ratio`,
   `xml_too_large`, and `not_a_zip`, `encrypted`, `too_many_members`, `no_health_file`,
   `several_health_files`, found before any record).
7. A run that stops. A fault of the database or of the disk while the import is still being read is arq's
   `Retry` a minute later (`health_import_interrupted`, an `error` with the error's type alone, outcome
   `interrupted`); a worker that stops cancels the job, the thread ends within a MiB, and arq runs it again
   at the next start; a worker that is killed leaves arq's marker, and the job runs again once that has
   expired, 1,810 s after its start. Each run claims the import again and reads the file from its start;
   every write can be repeated, so the rows end as those of one run. A file that stopped its read three
   times is not read a fourth time (`stopped_too_often`). A run that arq gave up (its timeout) or that Redis
   lost is the sweep's.
8. The sweep, `health_import_sweep`, a cron at minutes 3, 13, …, 53, each step committed on its own: an
   upload past its `expires_at` is `expired` and its directory goes (`health_import_expired`); a read whose
   heartbeat is older than 35 minutes is `failed` with `worker_stopped` and its directory goes; an import
   that has waited more than 5 minutes for its read is queued again under the same job id; a row 30 days
   after its import ended is deleted; a directory of the folder named by an id that belongs to no import that
   has not ended is removed, that of an ended import at once and one without a row once it is 10 minutes old,
   since an open makes its directory before its row is committed. Then it sets the gauges
   `health_import_files_bytes` and `health_import_disk_free_bytes`, and writes `health_import_swept`. Two stack
   alerts watch it (ADR 0027): `health_import_stuck` and `health_import_disk_low` (flow 8).
9. Cancel and deletion. `DELETE /v1/me/apple-health/imports/{id}` ends an import that has not ended
   (`cancelled`, its token gone) under its row, `409 import_ended` with its state otherwise, and removes its
   directory after the commit (`health_import_cancelled`, `by` `user`); a read in progress stops at its next
   heartbeat, and what was written before stays. `DELETE /v1/me` cancels the user's imports that have not
   ended in its transaction, after the token's row and the user's row, and removes their directories after
   its commit (`by` `account_deleted`); the purge removes the directory of every import of the user before
   its `DELETE`, and the cascade takes the rows.
10. What the user sees: an imported sample is a measurement like any other (flow 7f); the totals are read by
    `GET /v1/body/daily-totals` alone, as the highest of the day's sources, and no calculation uses them. The
    import's state, `counts`, `error` and `error_text` are in `GET /v1/me/apple-health/imports/{id}`; the
    export of one's data holds the rows, without the hash. No line and no answer of the import holds a
    source's name, a member's name, a value or a date of the file, or a token.
11. The web's page (P9.20), the third card of `/me/health` (`features/health`). The list, the open, one import's
    read, its cancel and a new token go through the BFF, three rows of `RULES` (ADR 0011); a refusal comes back
    as `{error, detail}` alone, and the page names its code by the route and the status, since each status of
    those routes has one code in the API document. The pieces and the upload's `GET` go from the browser straight
    to the open's `upload_url` with its `authorization`, without credentials (`XMLHttpRequest` for a piece, for its
    progress; `fetch` for the state), one piece after another, each cut with `Blob.slice` at the server's count;
    nothing of the zip is read in the browser. Across the tabs of one browser the Web Locks API holds a lock named
    by the import's id (`ifAvailable`) for the whole send: another tab shows that the upload is sent elsewhere
    and sends nothing, and a browser without the API sends nothing. A failed piece (no answer, `500`, `502`,
    `503 not_stored`, `504`, or 60 s without progress once a piece of the run has shown progress) is tried again
    after 2, 4, 8, 16 and 30 s, each time from the count of a `GET` first, and then the upload is broken off with
    "Go on"; `409 wrong_offset` goes on from its `received`, and three in a row break it off; `401` drops the
    token and reads the import: no longer `uploading`, the page shows its state; still `uploading` before its
    `expires_at`, the page says that the upload was taken over and offers to go on here; past it, up to ten
    minutes before the sweep, that the upload ran out, with the cancel alone; `503 no_room` breaks it off with
    its `Retry-After` said as a time. The token lives in a holder in memory, never in the page's HTML,
    a storage, a URL, a cookie or a log line, and goes with the piece that makes the import `queued`, a cancel, a
    `401`, a read that finds the import no longer `uploading` or sent from another tab, "Import another file" and
    the page's unmount. After a reload the page takes the address from `GET /v1/me/apple-health`'s `url`, which
    the API builds from the same `PUBLIC_API_BASE_URL` (its `/v1/health/ingest` replaced by
    `/v1/health/imports/{id}`; a `url` that does not end so gives no address and leaves the cancel alone), asks for
    a new token once the user has chosen a file of the import's size, and goes on from the server's count. While
    the import has not ended and this tab is not sending (queued, read, sent from another tab, broken off, or after
    a reload), the page reads it through the BFF every 5 s. Every refusal, state, fault (with what it keeps) and
    `left_out` code has words in `en` and `tr`, and beside the totals the page says what a day's total by the
    largest source can get wrong. The privacy page names the import: what it reads, keeps and deletes. Tests:
    `web/tests/health-upload.test.ts` (the loop, the pieces, the address), `health-import.test.tsx` (every state,
    one sender, the token after each end), `health-import-words.test.ts` (every code of the API document in both
    languages), `bff-write.test.ts` (no rule for the upload's paths); `web/e2e/health-import.spec.ts` against the
    compose stack.

Left open: what a real export, a real iPhone and the real Funnel show, owner checks 68 to 75 in
`docs/operations.md`, the web's page in Safari on an iPhone among them (check 75); how far a day's total by the
largest source lies from the Health app's own number (ADR 0050, "Consequences"); which of a typed and an imported
weight counts, the owner's question as in flow 1h.

### 2. Token refresh
- Before each Strava call: if `expires_at - 5 min < now`, refresh.
- On a 401: refresh once, retry once, then fail.
- Refresh is guarded by a per-athlete Redis lock, because concurrent jobs refreshing at the same
  time would race and one of them could end up storing a stale refresh token.
- Always persist the refresh token returned by Strava (it can change).

### 3. Strava client: retries, rate limits, circuit breaker
- **Timeouts**: connect 3 s, read 10 s, pool 5 s.
- **Retries**: only for network errors, timeouts, 5xx and 429. Exponential backoff with full jitter,
  max 4 attempts. Never retry other 4xx.
- **Rate limits**: Strava returns `X-RateLimit-Limit` and `X-RateLimit-Usage` as `"<15min>,<daily>"`.
  Parse them on every response and store the latest values in Redis. Do not hard-code the limits.
  - Above 80% of the 15-minute budget, low-priority work (backfill) pauses until the next window;
    webhook-driven fetches keep going. This is a two-priority budget.
  - On 429, wait until the next 15-minute window boundary (check Strava docs for reset rules)
    instead of hammering with retries.
- **Circuit breaker** (per process): opens after N consecutive 5xx / timeouts, half-opens after a
  cooldown and lets one probe request through. While open, jobs are re-queued with a delay
  instead of failing. 4xx and 429 mean Strava answered, so they count as successes. A sync job
  that gets `StravaUnavailable` while the circuit is still closed is also paused and deferred
  (30 s) instead of failed. See ADR 0005.
- Metrics for every call: endpoint, status, duration, retry count.

### 4. Backfill
- Paginate `GET /athlete/activities?per_page=200&page=N` (or `before=` timestamp cursor).
- Upsert each page in one transaction, then persist the cursor in `sync_runs.cursor`.
- If the worker dies or the rate budget runs out, the next run resumes from the cursor.
- Cursor = oldest `start_date` on the page + 1 s (always `page=1`), so activities sharing the
  boundary second are re-fetched instead of skipped; the history is done on an empty page or when
  a short page makes no progress.
- One backfill per athlete: arq job id `backfill:{athlete_id}`, and a `running` run whose
  `updated_at` heartbeat is younger than 5 minutes is left alone (older = its worker died → resume).
- Fair scheduling (Phase 8, ADR 0037): a job stops after `BACKFILL_PAGES_PER_JOB` pages, keeps
  its cursor and re-enqueues itself with a short defer, so several athletes' backfills interleave;
  incremental syncs and webhook fetches keep their higher priority in the shared budget.

### 5. Incremental sync (cron, every 30 min)
- `after = max(start_date) - 2 days` overlap window to catch late edits and uploads.
- Same upsert path as backfill. Safety net for missed webhooks.

### 6. Webhooks
- `GET /webhooks/strava`: subscription validation. Check `hub.verify_token`,
  respond `{"hub.challenge": "<value>"}` with 200.
- `POST /webhooks/strava`: must return 200 within 2 seconds (Strava retries up to 3 times otherwise).
  - Validate `subscription_id`.
  - `INSERT ... ON CONFLICT (dedup_key) DO NOTHING` into `webhook_events`.
  - Enqueue `process_webhook_event(event_id)` and return 200 immediately.
- Worker processing (the event's `owner_id` → athlete → user; rows are written for that user only):
  - `activity create/update` → fetch `GET /activities/{id}` and upsert. Use the fetched data,
    not the event, so out-of-order events end in the correct final state. After the upsert of
    a strength activity (`WeightTraining`, `Workout`, `Crossfit`), `hevy_match_activities` is
    queued by name (P9.15, flow 1e, step 5).
  - `activity delete` → soft delete.
  - `athlete update` with `authorized=false` → mark athlete inactive, delete tokens and the
    athlete's activities.
- Failed events stay in `webhook_events` with `status=failed` and `attempts`. A cron job retries them
  with backoff. This acts as a simple dead-letter table. The same cron (every 5 min) re-enqueues
  `pending` events older than 10 minutes that have no live job, and releases events stuck in
  `processing` for over 10 minutes. After 8 attempts an event is a dead letter (ADR 0008). The
  `webhook_failed` line names the error's type only, for every source (P9.15): a database
  error's text holds the statement's parameters.
- Hevy's deliveries (`POST /webhooks/hevy`, P9.15, flow 1e) share the table (`source = 'hevy'`),
  the job and the cron. `process_webhook_event` reads `source`: a Strava event goes the way above,
  a Hevy event to the handler the worker injects, and an event of a source without a handler is
  `ignored`. The claim, the status, the metric, the log lines and the retries stay in `sync`.

### 6b. New-activity notifications (Phase 5)
- After a live `activity create` event is upserted, webhook processing enqueues
  `notify_new_activity(strava_activity_id)` with job id `notify:{id}`. Backfill and incremental
  sync never do: history is not news.
- The job claims `(new_activity, id)` in `notifications` (`ON CONFLICT DO NOTHING`), commits, then
  sends through the `Notifier` (Telegram, or the `NullNotifier` without a token). A definite
  failure releases the claim and arq retries with backoff (10 s, 30 s, 90 s, 270 s; 5 tries).
  A timeout after the request went out keeps the claim: at most one message per activity.
- An activity that a Hevy workout of the user stands for is not announced (P9.15): before the
  claim the job asks `hevy.match.workout_for_activity` which Hevy workout the match gives the
  activity now, the stored link or the one the match job queued beside it is about to write;
  with one, outcome `linked`, line `notification_skipped` (`reason` `hevy_workout`), nothing
  claimed or sent. The workout's summary is that session's message; when Strava arrives first,
  both are sent.
- The Hevy workout summary `notify_hevy_workout` (P9.15, flow 1e, step 4) claims and sends with
  the same steps (`claim_and_send`, `retry_or_give_up` in `modules/notifications/tasks.py`).

### 7. Read API (any of the three auth modes in flow 0; every read is scoped to the caller's user)
- `GET /v1/activities?from=&to=&sport_type=&limit=&cursor=`: keyset pagination on `(start_date, id)`.
- `GET /v1/activities/{strava_activity_id}`: one activity; 404 if unknown or soft-deleted.
- `GET /v1/stats/weekly?from=&to=&sport_type=`: per ISO week (Monday start, the user's time zone)
  distance, moving time, elevation, count (SQL aggregation).
- `GET /v1/stats/summary?period=&from=&to=&sport_type=`: totals for the range, the same totals per
  `sport_type`, and the longest activity (greatest distance), plus the progress blocks of flow 7e.
  One SQL query per block.
- `GET /v1/stats/series`, `/heatmap`, `/prs`: flow 7e.
- `GET /v1/sync/status`: last sync runs, last webhook, webhook retry and dead-letter counts, current
  rate-limit usage, circuit state of every process (each publishes its breaker transitions to Redis).
  Its `hevy` block (P9.14) is the caller's Hevy connection: `status` and `last_error`, the first
  import (`started_at`, `finished_at`, `pages_read` and `page_count` from `backfill_cursor`),
  `last_synced_at`, `events_since`, the count of Hevy workouts and their skipped sets summed by
  reason (`hevy_workouts`), the Hevy budget's current window (`HevyBudget.usage()`, which reads
  the shared Redis keys and counts no call) and the Hevy client's breakers (under `hevy:breaker:`,
  which the Strava `circuit` never reads). Null while `HEVY_ENABLED` is false or the caller has no
  connection; a `disconnecting` connection shows until `hevy_disconnect` removed it.
  A failed run carries an `error_code` the web app turns into a translated message with an action
  (Reconnect for `strava_auth` / `deauthorized`); the raw `error` text is for the owner only
  (ADR 0044).
- Responses include `last_synced_at`, so the client knows how fresh the data is when Strava is degraded.
- `GET/PATCH /v1/me/settings`: the user's settings (`user_settings`, null = the environment
  default), written by the dashboard and the bot's `/lang` and `/swear`, read by the bot (cached
  `BOT_CHAT_CACHE_S`) and the worker at send time (ADR 0031, ADR 0036). `auto_apply_minor` (P9.5)
  is read by the weekly review of the program as it writes (flow 7g); no screen or bot command sets
  it yet.
- `GET /v1/me/export`: one JSON document with every row the user owns (no Strava tokens);
  `DELETE /v1/me` (password): soft delete, sessions revoked, Telegram unlinked, the health token and
  the Hevy key deleted at once, then
  the `purge_user` job deauthorizes Strava and deletes the user's rows (ADR 0037). The owner
  account cannot be deleted.
- Telegram linking (ADR 0036): `POST /v1/me/telegram/code` issues an 8-character code in Redis
  (`TELEGRAM_LINK_CODE_TTL_MINUTES`, deleted on use); the bot redeems it with
  `POST /v1/telegram/chats/{chat_id}/link`, looks chats up with `GET /v1/telegram/chats/{chat_id}`
  (user id + settings) and unlinks with `DELETE` (service key only). `DELETE /v1/me/telegram`
  unlinks from the dashboard.

### 7b. Training API (Phase 6, `/v1/training`, signed in, per user)
Routers in `api/training/`; every number (volume, e1RM, records, weekly muscle volume) comes from
`training/math.py`. Weights are exact decimals in requests (0–500 kg in 0.25 steps; reps 0–100;
RPE 1–10 in 0.5 steps) and JSON numbers in responses.
- Exercises: `GET /exercises?q=&muscle=&equipment=`; custom ones via `POST /exercises` and
  `PATCH /exercises/{id}` (built-ins are read-only, `409`).
- Programs: CRUD under `/programs`, `GET /programs/active`, `POST /programs/{id}/activate`
  (one active at a time). Every program answer carries `version`, the program's current version
  (P9.4; optional in the API document).
- Program versions (P9.4, ADR 0043): every change of a program's content is one numbered row of
  `program_versions`, and one function writes it, `ProgramRepository.change`:
  - **The versioned write.** `change` locks the program row (`SELECT … FOR UPDATE`, scoped to the
    user) before it reads or writes anything, takes the snapshot of the rows and compares it with
    the new content. An equal content writes nothing and answers the current version: a repeated
    `PUT`, a weight sent as `100` where `100.00` is stored, or a start time sent with an offset
    (`18:00:00+03:00`), which the content keeps as the `time` column does, `18:00:00` (P9.4's QA
    finding 1, closed in P9.17). Else it writes the content and one
    version numbered `current_version + 1` with its source, its reason and, for a revert,
    `restored_version`, in the request's one transaction. A second writer of the same program
    waits at the lock and then compares with what the first committed, so the numbers follow
    each other without a gap or a duplicate; the unique key (`program_id`, `version`) is the
    backstop.
  - **A day is its place.** The content's days in order are the places 0, 1, …: a kept place
    keeps its `program_days` row (its name, weekday and start time updated, its planned exercises
    replaced only when they differ; nothing points at a planned exercise), new places are added
    at the end, and the places past the new end are removed, their workouts' `program_day_id`
    becoming null. So the workouts of kept days keep their day, and the next-day rotation and the
    adherence go on counting them. A client that reorders days moves their content, not the rows.
  - **Which routes write a version.** `POST /programs` writes version 1 with the program
    (`ProgramRepository.add`), and so does the demo seed. `PUT /programs/{id}` (the program looked
    up first, so `404` comes before the `400` of an unknown exercise) and `POST
    /programs/{id}/revert` go through `change`, and so do, outside these routes, the approval of a
    proposal (`engine`, or `llm` for a draft; P9.5, P9.7, flows 7g and 7i) and the weekly review's
    minor changes (`engine`). Activation, delete
    and generate write none:
    `activate` changes a state, not content; a delete takes the program's versions with it
    (cascade), and its workouts stay with both links null; generate is a preview.
    `test_every_write_route_under_programs_is_classified` fails on a write route under `/programs`
    that is in neither list.
  - **Activation's lock order.** `activate` first locks the programs it changes, the active one
    and the new one, in id order, and only then writes. An activation and an edit of one of those
    programs take turns at the program rows instead of deadlocking on the user's
    `user_data_versions` row (ADR 0038).
  - **Reads.** `GET /programs/{id}/versions`: newest first, keyset by number (`limit` 1–200,
    default 50; `before`; `next_before`, null on the last page), with `current_version`.
    `GET /programs/{id}/diff?from=&to=` (both required): the typed list of `program_diff.py`,
    sixteen kinds told apart by `type` (the program renamed, its goal or weeks changed; a day
    added, removed, renamed or rescheduled; an exercise added, removed or swapped, a day's
    exercises reordered; sets, reps, rest, weight or progression changed). A day's exercises pair
    by exercise id and occurrence, the unpaired ones as swaps in order of place, the rest as
    additions and removals. `from` equal to `to` gives no changes, `from` above `to` reads the
    change backwards. Its `exercises` holds the exercises the changes name that the caller can
    see: one the caller cannot see is left out, in practice a deleted custom exercise, which no
    route deletes today (A23 of `docs/log/P9.4-brief.md`).
  - **Revert.** `POST /programs/{id}/revert` (`{"version": n, "reason": …}`) makes version n's
    content the program's content as a new version with `restored_version` n: the history only
    grows. It checks the content's exercises as create and the `PUT` do (`400 unknown exercise
    ids`); a content that already equals version n's writes nothing and answers `200` with the
    current version. A version without days (migration 0026 wrote version 1 of a program that had
    none as `[]`) cannot be written, since `days_per_week` counts the days: `change` raises
    `ProgramWithoutDaysError` before any write and the revert answers `400 version has no days`
    (P9.4's QA finding 2, closed in P9.17). A day that version n had and the current content lacks comes back as a new
    row: workouts whose link became null when it was removed stay null.
  - **A workout's version.** A start from a program day (`PUT /workouts/{client_id}`) stores
    `program_version_id`, the version of the day's program current when the start's statement
    runs (a scalar subquery in the insert); a repeated start keeps the first one, and a later
    change never moves it. A Hevy workout started from a pushed routine gets its day and the
    version the routine was pushed with, once (P9.17, flow 1g, step 12); free, other Hevy and
    earlier workouts have none. No workout answer shows it, and `planned` reads the day's current
    exercises, as before.
  - **Isolation, export, deletion.** `program_versions` carries `user_id` with `ON DELETE
    CASCADE`; every read and write is scoped to the caller, and another user's program or version
    answers `404` like a missing one. `GET /v1/me/export` holds the user's versions and the
    workouts' `program_version_id`; the purge removes them with the user (ADR 0037). Migration
    0026 is reversible: its downgrade drops the versions and the workouts' links to them, and
    every other row stays.
  - **On the web** (P9.8). `/training/programs/<id>/history`, linked from each program's row, lists
    the versions newest first (`/versions`, a page at a time, older ones by `before`): who made each
    one (`change_source`), its reason (an engine version's rule ids each as words, an unknown id as it
    is), the restored version, and on request its changes against the version before
    (`/diff?from=n-1&to=n`), in the bot's words. "Go back to version N" reverts after a confirmation,
    without a reason, and reads the list again. In the chat a user approves a weekly proposal since
    P9.9, which writes a version (flow 7g). Since P9.18 the web's
    program editor keeps each day's weekday and start time when it saves (A11 of
    `docs/log/P9.4-brief.md`; ADR 0043, "Consequences", names the fault), so a save no longer
    writes `day_rescheduled` entries for days whose schedule the user left alone.
  - **To Hevy (P9.17).** After the commit, an activation, and a `PUT` or a revert whose `change`
    wrote a version of the active program, queue the routine push by job name, and so do a
    finish that finished a workout, whose sets change the suggestions, and since P9.5 the approval
    of a proposal for the active program and a review that applied minor changes
    (`queue_routine_push`, nothing while `HEVY_ENABLED` is false; flow 1g, step 2). A program
    writer locks its rows before its first write, and a writer of the user's Hevy workouts holds
    them `FOR KEY SHARE` first (`hold_shared`), so the two take turns (flow 1g, step 13).
- Workouts: `PUT /workouts/{client_id}` (idempotent start, free or `program_day_id`),
  `GET /workouts` (keyset on `(started_at, id)`, ADR 0009), `GET /workouts/{id}`,
  `POST /workouts/{id}/finish`, `DELETE`.
  Start, get and finish return one shape: summary (`volume_kg`, `set_count`), `planned` (the day's
  exercises with `last_performance`), `sets` and `records` (PRs the sets beat against all earlier
  workouts).
- Sets: `PUT /workouts/{id}/sets/{client_id}` upserts by a client-generated UUID (`201` first,
  `200` on a repeat, `409` when the id belongs to another workout); `DELETE` is idempotent (ADR 0017).
- Hevy workouts (P9.14, ADR 0040, "Read-only"): every workout answer (the list, the detail, the
  start and the finish) carries `source` (`app` / `hevy`) and `skipped_sets`, the counts by reason
  of the Hevy sets that were not imported (`{}` for an app workout; read from `hevy_workouts` for
  the Hevy workouts of the page only, filtered on the caller). Both have defaults, so they are
  optional in the API document. The API document gives `409 managed_by_hevy` for the four writes
  of a Hevy workout (set `PUT` and `DELETE`, finish, delete), after the `404` of another user's
  workout, and the four routes refuse them (flow 1d, step 3), also while Hevy is off. A start by
  a Hevy workout's client id and a check-in that names one are not refused.
- Progress: `GET /exercises/{id}/progress` (best set, e1RM and volume per workout),
  `GET /volume/weekly` (working sets and kg per ISO week and primary muscle), `GET /prs` (standing
  records, found by replaying workouts oldest first through `detect_prs`).
- Body metrics: `PUT /body-metrics/{date}` writes the day entry of that local date in
  `body_measurements` (the next writer of the date, this route or a check-in, replaces it),
  `GET /body-metrics?from=&to=` lists each local day's weight (flow 7f). Paths and answers are
  those from before P9.1.
- Planning (ADR 0018, all pure functions in `training/`): `POST /programs/generate` returns a
  deterministic rule-based preview (`generator.py`), and its `program` field is the body to `POST
  /programs` to save it. Each `planned` exercise of a workout has a `suggestion` from double
  progression (`progression.py`: `start` / `increase` / `hold` / `deload`, with `weight_kg`).
  One weight comes before the progression's, once (P9.5, ADR 0045): a start weight that an
  `engine` or `llm` version changed is the suggestion for that place of the program, a day and
  the occurrence of the exercise in it, with `from_proposal` true; `action` then only compares it
  with the last weight. It ends with the first session started after that version that has a set
  of the exercise beyond the warm-up, unless that session followed another day of the program that
  plans the exercise too, and with a later version that changes the exercise or the start weight
  there; then the progression goes on from the history. The workout being read is left out, so the
  weight stays while the session is logged. A start weight the user edits keeps its old meaning,
  and so does one that a proposal brought in with a swapped or added exercise. `planned_exercises`
  is the one place that builds a suggestion, so the workout and next-day answers, the coach and
  the routine push (flow 1g) all see it; a program no proposal changed costs one query more, or
  none for a day without exercises (`engine_weights.py`, `WorkoutRepository.last_trained`,
  `ProgramRepository.changed_by` and `versions_since`).
  `GET /plates?target=` gives the plates per side (`plates.py`), using `GYM_BAR_KG` and
  `GYM_PLATES`.
- Next day (P6.8): `GET /programs/active/next-day` is the active program's day that is up, in
  rotation: the day after the one the latest workout followed (wrapping around), the first day
  without history, or the day of a still-open workout (`open_workout_id`). Planned exercises come
  with their `suggestion`, so `/today` in the bot shows suggested weights without starting a workout.

### 7c. Bot: training and nutrition commands (Phase 6, P6.8)
The bot stays an API client (read and write, its service key acting as the linked user). Commands live in `Feature` groups
(`modules/chat/training.py`, `modules/chat/nutrition.py`, `modules/chat/checkin/`, since P9.9 also
`modules/chat/proposals.py`, which has buttons and no command: flow 7g) that the dispatcher asks in turn:
- `/today` (next program day with suggested weights), `/plates 102.5`, `/log bench 80x5x3`
  (also `80x5,5,4` and `bw x12x3`, one parser in `modules/chat/parsing.py` shared with the check-in),
  `/done` (finish, summary with volume and records), `/eat <food> <grams>`, `/kcal`, `/weight 78.4`.
- **Local day**: "today" is the linked user's day in their time zone (`users.timezone`; a new
  account defaults to `CHECKIN_TZ`, UTC unless set), not the server's zone:
  `/log` adds to the open workout started on that day (or starts a free one), `/eat`, `/kcal` and
  `/weight` send that date explicitly. The meal is picked from the local hour.
- **Idempotency**: client ids are `uuid5` of `tg:{chat}:{update_id}:{n}` (`/log` set n) and
  `tg:{chat}:{update_id}:eat`. A redelivered update (the bot crashed before confirming it)
  rewrites the same rows; a set that already exists keeps its `set_index`.
- **Exercise names**: a small alias table (`bench`, `dl`, `ohp`, `rdl`, `pullup`, …), then
  `GET /exercises?q=` matched on slug/name, exact before prefix. Food names match stored foods
  (favourites first), falling back to the Open Food Facts lookup. More than one candidate → a
  numbered list; the choice waits in Redis (`bot:pending:{chat}`, 15 min) and a number answers it.
- **A button** acts as whoever the chat is linked to when it is pressed (P9.9, ADR 0048). The bot keeps
  whose chat it is for `BOT_CHAT_CACHE_S`; before every press, a check-in's too, it asks the API anew,
  since the button can be older than the link. In a chat that is linked to nobody a press gets the link
  hint as its toast and does nothing. When the API cannot say whose chat it is, the press gets the "API
  is down" line and its buttons stay. Answering the press and taking its buttons off are two calls to
  Telegram, and one that fails leaves the other (`info` lines `bot_button_ack_failed` and
  `bot_buttons_not_removed`); a toast that was all there was to say comes as a message then. In a group
  everybody who can press acts for the linked user, as everybody who can write there can with `/log`.
- **A reply that Telegram does not take** is lost, whatever kept it away: a refusal, an outage, no answer,
  or a flood limit that outlasts the client's four tries (P9.9). It ends in one `warning`
  `bot_reply_failed`, and the bot goes on with the next update. What the update did stays done.
- **What takes too long for the loop** (P9.9, ADR 0048). The bot handles one update after the other, so
  what waits in it keeps everybody waiting. A press can hand the dispatcher a follow-up
  (`PressResult.later` in `modules/chat/common.py`): the press is answered at once, and the follow-up
  runs as a task of its own, in the context of the user who pressed (who it acts as, language, tone),
  whatever update comes next. Only the explanation of a proposal uses it (flow 7g, "In the chat").
  Before it sends anything the dispatcher asks the API once more whose chat it is, without keeping the
  answer: where the chat is not that user's any more, nothing is sent (`info` line
  `bot_chat_changed`). Where the API cannot say, only the "API is down" line goes out, which is about
  nobody. No error in a follow-up ends the process: it ends in one line (`bot_read_api_failed`,
  `bot_reply_failed`, or the `error` `bot_later_failed` with the type of an error that no code
  expected). When the bot stops, what still runs is cancelled and has ended before the HTTP client and
  Redis close.
- **Wording**: training texts come from the tone packs; food, scale, sleep and energy texts come
  from a tone-free layer (`coach/packs/neutral.py`, `NeutralKey`), identical in every `BOT_TONE`.
  So do the reasons and the changes of a proposal, also of one for the program (P9.9).

### 7d. Daily check-in (Phase 6, P6.9, ADR 0020)
- **API** (`/v1/checkins`, signed in, local days): `GET ?from=&to=` (default 12 weeks),
  `GET /{date}`, `PUT /{date}` (upsert by date: `201` / `200`), `GET /summary?from=&to=` (current
  and longest streak, adherence = planned days done / planned days per ISO week from the active
  program's `days_per_week`, minus sick/injured days; done + partial count as done). The weekly
  review of the program counts adherence with the same function (`low_adherence`, flow 7g).
- **Scheduler**: worker cron every 5 minutes (`modules/notifications/checkin.py`), for each user
  with a linked chat (`modules/notifications/recipients.py`). At or after the user's check-in
  time (default `CHECKIN_TIME`) in the user's time zone (the wall time of each local date,
  DST-safe) it sends the prompt once, only if that day has no check-in; one reminder
  `checkin_reminder_minutes` later, still unanswered. "Sent" is a claim in `notifications`
  (`user_id`, `checkin_prompt` / `checkin_reminder`, object id `yyyymmdd`), so restarts and
  overlapping ticks never send twice. Off without a bot token, for users without a linked chat,
  or with check-ins disabled (`CHECKIN_ENABLED=false`, or the user's setting).
- **Conversation** (`modules/chat/checkin/`, state diagram 17): a state machine in Redis
  (`checkin:{chat}:{yyyymmdd}`, 6 h TTL). Status buttons → planned exercises one by one (As
  planned = planned sets × bottom of the rep range at the suggested weight, ±2.5 kg, Skip, or
  typed sets) or free `/log` lines without a program → reason (skipped) → scale, sleep, energy
  (each skippable) → summary with volume, records and streak, plus an Edit button. Works without
  an Anthropic key.
- **Idempotency**: sets use `uuid5("checkin:{date}:{exercise_id}:{set_index}")`, the check-in is
  a `PUT` by date; buttons carry a per-step `seq` (stale or double presses are answered politely
  and change nothing); a redelivered text answer is recognised by its `update_id`.
- **Web**: `/training/checkins` calendar heatmap and day editor; streak and adherence tiles on
  the dashboard (writes through the BFF's CSRF-checked `PUT`).

### 7e. Progress statistics (Phase 8, P8.10, P8.11, ADR 0038)
- **Periods** (`stats/periods.py`): `week`, `month`, `year` are calendar units to date, compared
  with the same number of days at the start of the unit before (a short month clamps);
  `last_week`, `last_month` are whole units compared with the unit before; `3m`, `6m`, `12m` end
  today, `custom` is `from`..`to`, both compared with the same number of days right before; `all`
  starts at the user's first data and has no previous period. Every number carries `change`
  (value − previous) and `change_pct` (null when the previous value is 0 or missing).
- **Local days in SQL**: a period is inclusive local dates in the user's zone; the bounds are the
  UTC instants of the local midnights (`zoneinfo`, DST-safe), so the `(user_id, …)` indexes serve
  the range, and rows are grouped by `date(timezone(:tz, start_date))`. Date columns (food logs,
  check-ins) are already local; a weight's day is the local date of its `measured_at` (flow 7f).
  Sums, counts and e1RM maxima are computed in Postgres, one query per block; Python only shapes
  the result.
- **Blocks** of `GET /v1/stats/summary`: endurance per sport group (run, ride, walk, swim, other;
  time-weighted average heart rate, longest and fastest); strength (sessions, working sets, reps,
  tonnage, volume per muscle and exercise, best e1RM per lift, PR count, adherence to the active
  program); consistency (active days, training streak in ISO weeks, check-in streak in days,
  check-in rate); nutrition (average kcal vs target, macros, days over the sugar limit, logged
  days); body (the daily weights of flow 7f: first / last / change, 7-day moving average, rate
  per week; `body_fat_pct` stays null: the web takes body fat from `/v1/body/measurements`, P9.8).
- **Series, heatmap, PRs**: `GET /v1/stats/series?metric=&period=&bucket=day|week|month&sport=`
  gives one zero-filled point per bucket (weight: the mean, null without entries; kcal with the
  target); the default bucket is day up to 31 days, week up to 183, month beyond.
  `GET /v1/stats/heatmap?year=` is one entry per local day (training minutes, sessions, check-in
  status): without `year` the last 12 months up to today, with it that calendar year cut at
  today; never a future day (ADR 0044). `GET /v1/stats/prs?period=&exercise_id=` lists e1RM records (strictly above every
  earlier set of the lift, window function over the whole history) with the value they beat.
- **One session once** (P9.15, ADR 0040): `consistency.training_days` counts the sessions and
  minutes of a local day from the workouts (their duration) and from the activities (moving
  time) that no workout of the user links to, app or Hevy (`NOT EXISTS` over the user's
  workouts, no index of its own). A linked twin counts as its workout, on the workout's day with
  the workout's minutes: the heatmap, the series' `active_minutes`, the summary's active days
  and training streak, and through them the digests and the bot's `/stats`. The endurance block,
  the series' endurance metrics, `/v1/stats/weekly` and the energy balance keep the activity,
  whose distance, heart rate and calories exist only there. The link is an update of `workouts`,
  a versioned table, so the cache below sees it at once.
- **Cache** (`stats/cache.py`): windows of `STATS_CACHE_MIN_DAYS` (180) or more are stored in
  Redis under `stats:<user>:<data version>:<view>:<hash of the parameters>` for
  `STATS_CACHE_TTL_S`. The data version is the user's row in `user_data_versions`, bumped by a
  row trigger on every table the statistics read, so any writer (API, bot, sync, demo seed,
  `psql`) invalidates it; a stale entry is never read again and expires on its TTL. Redis down →
  computed instead. `stats_cache_total{outcome=hit|miss|error}`.
- **Bot** (`modules/chat/progress.py`): `/stats [week|month|3m|6m|year|all]` (default `week`) reads
  `/v1/stats/summary` as the linked user and answers with the main numbers and their changes, then
  a verdict from the mean change of moving time, tonnage and active days: praise or a roast
  (savage categories `progress_up` / `progress_down`, `coach/savage_progress.py`), a calm recovery
  line when the period had sick / injured check-ins. Body weight is never in it. Beside the average of
  the calories stands the target of today ("target now"), because the profile keeps no earlier one. The
  older `/stats [4w|12w|52w] [sport]` keeps its totals and best week. `/progress` (P9.9) is the week's
  message below, for this ISO week up to today.
- **The week's message** (`modules/chat/weekly.py`, P9.9, ADR 0048) is one function for Monday's digest
  and for `/progress`, over the answers of the API: the worker calls the functions behind the
  routes (`summary_of`, `trend_of`, `progress_of`), the bot the routes, one call for each active goal.
  - *Training first*: activities, the running distance, workouts, the plan, records, active days, then
    the verdict as in `/stats`. Below it, under the heading "Scale, food and goals" and the same in
    every tone, so that no line in the coach's voice stands beside the body: the trend weight with its
    change over 7 days, the average of the calories, and up to five active goals with the number of
    those left.
  - *As of the day it is made*, also under last week's title: the trend, the goals, the calorie target
    and the plan. An approval on Sunday evening changes the last two, so their lines say "target now"
    and "by your program as it is now". The plan of a week that still runs counts up to today and says
    so. It counts as `strength.adherence` of the summary does: a day trained twice is two sessions.
  - *Left out*: running without a run, or where every activity is one; the plan without an active
    program or with nothing planned; the trend without a weight in the last 7 days; a goal without a
    current value, or whose series holds no point of its window (flow 7f).
  - *A goal* shows its current value, its target and the share of the way as a whole number, rounded down,
    at most 99 until the API's `status` is `achieved`. One for a lift, the volume or the running is only
    a way up, while the API also takes it for a way down: where its target lies below its start it has no
    share and is never "reached", and where it has no start, since it was set before its first value, it is
    "reached" from its target on, whatever the `status`. One that cannot be worked out is left out, and
    the message goes out without it (an `error` line `digest_goal_failed` in the worker, a `warning`
    `bot_goal_failed` in the bot).
  - With a sick or injured check-in in the week no tone puts an opener above it.
- **Digests** (`modules/notifications/digest.py`): worker cron every 5 minutes; on Monday from
  `STATS_DIGEST_TIME` in the user's zone it owes last week's message (above), on the 1st last month's
  summary, in the form of `/stats month`: without the plan, the trend and the goals.
  Quiet hours hold it until they end (same local day); each digest is claimed once in
  `notifications` (`stats_digest_week` / `stats_digest_month`, object id = first day of the
  period) before it is built; an empty period is claimed and not sent, also one with weights alone:
  nobody is written to about the scale alone. Once it is built the user's chat is read again, as for a
  proposal (flow 7g, "In the chat", point 2): who has none by then gets nothing, and the claim is released
  (outcome `digest_unlinked`). Off without a bot token,
  with `STATS_DIGEST_ENABLED=false`, or with the user's `stats_digest_enabled=false`; the two also
  switch off the messages for proposals (flow 7g, "In the chat").
- The trend weight and the goals go through Telegram, whose servers can read a bot's messages. The
  privacy page says so (P9.21).

### 7f. Body measurements, trend weight and goals (Phase 9, P9.1, ADR 0042)
- **Measurements** (`/v1/body`, signed in, per user, `modules/body`): `PUT /measurements` stores
  one sample with source `manual`; the server rounds `measured_at` half up to the second and keys
  the sample by its kind, that second, its value and its source name, so the same measurement
  again is the same row: `201` with the new row, `200` with the stored one (`ON CONFLICT DO
  NOTHING`, then the stored row is read). `GET /measurements?kind=&from=&to=&limit=&cursor=`:
  newest first, keyset on (`measured_at`, `id`) (ADR 0009). `DELETE /measurements/{id}`: `204`;
  a Hevy row comes back with the next body read that holds its date (flow 1f, step 6), one from Apple
  Health with the next run of the Shortcut while it is within its days (flow 1h, step 8).
  `from` and `to` are local days in the user's zone, inclusive; another user's row answers `404`
  like a missing one (ADR 0035).
- **Daily values** (`body/daily.py`): one query, the one place that decides a day's value (Data
  model, "Body and goals"), with `hevy` ranked last (P9.16); `daily` and `latest_daily` of
  `BodyMeasurementRepository` read it.
- **Totals of a day** (`GET /v1/body/daily-totals?kind=&from=&to=`, P9.2, ADR 0049): `steps` or
  `active_kcal` (`kind` is required) as the phone or the import of an export worked them out, oldest first,
  only the days that have one, the highest where two sources do. The day is the one the phone wrote, or for
  an import the local day of its records (flow 1i); only the default range, `to` today and `from` 89 days
  before it, goes by the user's zone. Written by flows 1h and 1i alone.
- **Trend** (`GET /v1/body/trend?from=&to=`, `body/trend.py`, pure): an exponential moving
  average with α = 0.1 over the daily weights, one step per local day with a weight, seeded at the
  user's first weight and run over the whole history, so a day's trend does not depend on the
  range asked for; a day without a weight adds no point and keeps the trend. `change_7d_kg` and
  `change_28d_kg` are the trend at `to` minus the trend 7 or 28 days before, each carried
  forward from the last weight on or before its day, null when there is none. `to` defaults to
  today in the user's zone, `from` to 89 days before it. `Decimal` arithmetic, rounded half up to
  0.01 kg only in the answer. `lean_mass`
  holds the measured lean masses of the range and the derived ones (`body/lean_mass.py`, pure):
  for a body fat, the nearest weight within ±5 minutes (a tie goes to the earlier weight, then the
  lower id) gives `weight × (1 − body fat / 100)` at the weight's time, unless a measured lean
  mass lies within 5 minutes of that weight; a derived value is never stored. The pairing knows
  no source rank: Hevy's samples stand at 12:00 local time, as the day entries do, so a Hevy body
  fat pairs with whichever weight of that noon has the lower id, Hevy's or a day entry's, and a
  Hevy lean mass is listed beside another source's (left so by P9.16, A6 of
  `docs/log/P9.16-brief.md`; the web's chart draws the two as two dots and lists both, P9.8).
- **Goals** (`/v1/goals`, signed in, per user, `modules/stats`): `POST` (`201`; an `e1rm` goal
  names a built-in exercise or one of the caller's, otherwise `400`; a second active goal of a
  kind, or of an exercise for `e1rm`, is `409`, decided by the partial unique indexes, so two
  requests at once cannot both pass), `GET` (by `id`, `?active=` filters), `GET`, `PATCH` and
  `DELETE /{id}`. `PATCH` changes the target (checked against the goal's kind), the target date
  (null clears it) and `active`; an explicit null for `target` or `active` is `422`; the kind and
  the exercise never change.
- **Progress** (`GET /v1/goals/{id}/progress`; `stats/goal_series.py`, `stats/projection.py`,
  pure): the series of the goal's kind as of today in the user's zone. `weight` and
  `body_fat_pct`: the trend above, on the days with a value in the last 28 days. `e1rm`: the best
  e1RM of the exercise per local day of the last 28 days, from working sets of 1 to
  `STATS_E1RM_MAX_REPS` reps as the statistics count them (`strength.daily_best_e1rm`).
  `weekly_volume` and `running_km`: the tonnage of working sets and the distance of the `run`
  group in km per ISO week of the 8 complete weeks before this one, a week without data counting
  0, from the activities `/v1/stats` counts. A least-squares line through the points gives
  `rate_per_week`, `projected_value` (carried from the day of the current value to `target_date`)
  and `projected_date`, which is null where the line reaches the target only after 9999-12-31, the last
  day a date can name: rounding can leave the line of a value that does not move a slope that is not
  quite 0 (P9.9; before, the route answered 500). `on_track` says whether the projected value reaches
  the target. `start` is the series' value as of the local day of the goal's `created_at`, computed,
  never stored.
  `status` is `achieved` once the current value reached the target, `insufficient_data` without a
  current value or with fewer than 2 points that hold data (the rate, the projected numbers and
  `on_track` are then null), else `ok`. Values are rounded only in the answer (0.01, the progress
  0.1). No cache.
- **Isolation, export, deletion**: the three tables (`body_measurements`, `goals`, `daily_totals`)
  carry `user_id` with `ON DELETE CASCADE`; every read and write is scoped to the caller;
  `GET /v1/me/export` holds all three, the purge removes them with the user (ADR 0037). The Hevy
  disconnect deletes the user's `hevy` measurements and no other row (flow 1b, step 4); the removal of a
  health token deletes nothing that it brought. Measurements and goals are in `VERSIONED_TABLES`, so a
  write invalidates the statistics cache (flow 7e); the totals are not, since no statistic reads them.
- **In the chat** (P9.9): `/progress` and Monday's digest show the trend weight and the active goals
  (flow 7e, "The week's message"). No command sets or changes a goal.
- **On the web** (P9.8): `/progress` reads, for the period's window, `/v1/body/trend` (the day's weights
  as dots, the trend weight as a line, the lean masses), `/v1/body/measurements` (body fat and resting
  heart rate, every page up to 5,000 samples) and `/v1/body/daily-totals` (steps), and the active goals
  with their progress, each with its bar and as a dashed line on its chart (named in the legend and
  not drawn where the target lies far outside the drawn values); `/progress/goals` makes,
  changes, ends and deletes goals. A goal of a lift, of volume or of running whose target lies below its
  start has no bar and is never shown as reached, as in the bot (P9.9).
- **Not built yet**: the web's other weights still come through `/v1/training/body-metrics`, the
  nutrition answers and the statistics, and `/weight` in the chat writes through the first; a Hevy
  weight shows there on a day without another weight, and one from Apple Health as the rank by source
  has it (Data model, "Body and goals"). No screen shows active energy or writes through `/v1/body`; the
  health token is made on `/me/health` (P9.21, flow 1h). Hevy's measurements
  arrive since P9.16 (flow 1f), Apple Health's since P9.2 (flow 1h), and those of its export file since
  P9.3 from the web's page on `/me/health` (P9.20) or by the guide's `curl` walk (flow 1i).

### 7g. Adaptive training engine and proposals (Phase 9, P9.5, ADR 0045)
Once a week eight fixed rules review each user's active program against their training and propose
typed changes with a reason for each. Nothing in the program changes until that user approves,
except minor changes for a user who chose so. `modules/proposals`; diagrams 41 and 42. No provider
is called and no LLM takes part. The table, the routes and the cron also serve the proposals of
calorie and protein targets, whose review, rule and approval are flow 7h's; the table and an approval
also serve the drafts a user asks a language model for (flow 7i).
- **Who is due** (`review.py`, `reviews_due`): the cron `schedule_program_reviews`, hourly at
  minute 37, takes the users who are not deleted and due for one of the two weekly reviews, and
  keeps those whose local time (`users.timezone`) is Sunday 20:00 or later. The review of the program
  is for who has an active program, or a pending proposal for one; the review of the targets for who
  has a nutrition profile and an active `weight` goal, or a pending proposal of targets. A proposal
  that waits is a reason for the review of its own kind alone, which expires it. Each review is a
  job of its own with that local Sunday, so a slow or failing one holds up no other user and not the
  same user's other review: `review_program(user_id, review_date)` with the job id
  `proposals-review:{user_id}`, and `review_nutrition` (flow 7h). A run after midnight still reviews
  that Sunday. An evening has four such runs per user between 20:00 and midnight, in every zone, also
  one at a half or a quarter hour. A zone `zoneinfo` cannot load is left out with a `warning`
  `program_review_zone_unknown`. Line `program_reviews_scheduled`: `hour` in UTC, and how many jobs
  it queued, `users` for programs and `nutrition_users` for targets; a review still queued or running
  counts in neither.
- **The run** (`run_review`; the job has no kept result, so a later hour can queue it again):
  1. In a transaction of its own every pending `program` proposal of the user from before the Sunday
     becomes `expired`, whatever its program: the rules' of an earlier Sunday, and a draft of an
     earlier day (flow 7i). A deleted account ends the run before that (`no_user`).
  2. The read, in one session without a lock (`inputs.py`): the active program with its versions
     since the window began, the workouts with a logged set (app and Hevy) and the check-ins of the
     28 local days that end on the Sunday, the rules' proposals for the program of the three reviews
     before, the active `weight` and `e1rm` goals, the trend weight on the Sunday (flow 7f) and the
     exercises the user can see. No active program: `no_program`. A program that has a proposal of
     the rules of this Sunday, whatever became of it, was reviewed: `already_reviewed`. A draft is
     read nowhere here, so a run writes the same with and without one.
  3. The rules (below), pure functions over those values. Nothing fires: `nothing`, and the next
     hour looks again, so a session logged in between still counts.
  4. The write, one transaction that locks the program row first. A program with another version
     than the one read, or deleted, or not the active one any more: nothing is written and the job
     goes again after 5 s by arq `Retry` (line `program_review_rerun`, at most 3 tries). Else a
     draft that waits for the program expires, also where the run only applies minor changes
     (point 5): the rules go first. And one `pending` proposal holds what fired, on the version
     read (`proposed`).
  5. Auto-apply: with the user's `auto_apply_minor` on (null: `AUTO_APPLY_MINOR`, default false) a
     firing whose changes are all minor is written into the program in that transaction, all of
     them as one `engine` version, and recorded as an `applied` proposal; the rest is one pending
     proposal built on the version after it, so it is not stale from the start (`applied` when
     nothing is left to ask). A change is minor (`minor.py`) when it is a rest, or a weight within
     5 % of the working weight the reason holds, not of the start weight it replaces. A firing
     with one change that is not minor is asked for as a whole.
  6. After the commit a version the run wrote queues the routine push (flow 1g, step 2).

  Line `program_review`: `user_id`, `program_id`, `review_date`, `outcome`, `proposal_id`, `rules`,
  `pending_changes`, `applied_changes`, `applied_version`, `expired` (what point 1 expired, and the
  draft that gave way in point 4): ids, rule ids and counts, never a weight, a change or a note.
- **The rules** (`rules/`; the order is `rules/__init__.py`'s). A session of an exercise is a
  workout of either source with at least one working set of it that has a rep. A working set logged
  with 0 reps is a set of that session, below any minimum, as the progression counts it (P9.6); a
  workout with such sets alone is no session here, though the progression counts it as a miss. The
  best set of a session has the most reps at the heaviest weight that has one. A workout of the
  review's Sunday without an end is still under way: it only makes its day a trained one
  (`low_adherence`); an earlier one without an end counts in full. A place is an exercise on a day
  of the program. Its own sessions are those that followed that day, or any workout when no other
  day plans the exercise; a day that plans an exercise twice gives neither place any. `deload`,
  `stalled_lift` and `overperformance` read only exercises with progression `double` and a load, and
  only the sessions since the place's rep range and start weight last changed, so an approved weight
  or rep range is not proposed again from the same sessions. An approval of only the set of a deload
  or a stall changes neither: the next review asks for one set less again from the same sessions,
  beside the weight or the rep range the user left out, until a deload is at one set and a stall at
  three.

  | Rule | Fires when | Proposes | Held back by |
  |---|---|---|---|
  | `low_adherence` | fewer than 60 % of the planned days trained in each of the two ISO weeks that end on the Sunday; a workout makes a day without a check-in a trained one, and so does the benefit of the doubt for this Sunday, for a user who trained on an earlier Sunday of the 28 days (the review runs before the default check-in time) | the program made again by the generator with one day less, from what the program shows (its equipment, its longest day, its goal): the name and the weeks stay, and so does the start weight of an exercise that stays, the days lose their weekday and start time; where the generator has no template for that many days, the same days about 15 minutes shorter, but none under 20 | a week without any check-in; a program that did not exist when the two weeks began, or whose number of days has changed since; having fired in the last three reviews |
  | `template_switch` | an active `e1rm` goal on a `hypertrophy` program | the goal `strength` and the generator's strength dose for each exercise's role; an exercise without a movement pattern keeps its dose | having fired in the last three reviews |
  | `deload_end` | a deload of the last three reviews was applied, the place was trained since, and its sets are still as the deload left them | the set back | the user approved or rejected that end before |
  | `deload` | the last two sessions: the e1RM fell at an average RPE of 9 or more, or both had a working set below the minimum of reps | the progression's own deload weight (−10 %, rounded down to 1.25 kg) and one set less | nothing: after a no it comes back while the last two sessions still say so |
  | `stalled_lift` | three sessions with all the planned sets, and in no session since the first of them, a shorter one included, another weight, a better best set or more reps over the planned sets | 3 reps more at both ends of the range, with the weight the e1RM predicts for it (never above the one lifted), and one set less where more than three are planned; where the range would end above 15 reps, or more than 3 above the generator's dose for the goal and the exercise's role, a variation with the same dose and no start weight; without one, nothing | a last session that earned the progression's own next weight; a no of the user to it at this place in the last three reviews |
  | `overperformance` | the last two sessions had all the planned sets, each at least 2 reps past the maximum | the last weight plus twice the progression's increment | a no of the user to it at this place in the last three reviews |
  | `goal_volume_cut` | an active `weight` goal below the trend weight, and the best e1RM of the planned compound lifts (at least two of them) fell by 5 % or more in the median from the first 14 of the 28 days to the last 14 | one set less on every exercise with three or more that no other rule changes; weights untouched | having fired in the last three reviews |
  | `volume_rebalance` | the planned weekly sets of a muscle that is some exercise's primary muscle are below 6 or above 24 | one set more on its first accessory, or one less on the accessory with the most; nothing without an accessory | a `goal_volume_cut` in the same review, or a set change of that muscle by another rule; a no of the user for the muscle in the last three reviews; for a set more also a `goal_volume_cut` or a `low_adherence` in them, and a deload of the muscle whose set is still off |

  `low_adherence` stands alone when it fires, then `template_switch`; of the others the first that
  fires on a place has it, in the order of the table. A weight that equals the stored start weight
  would be no change, so it goes one step (1.25 kg) lower. A variation is the first other exercise
  with the same movement pattern, equipment and primary muscle that no day plans, no swap of the
  last three reviews took out and no other swap of the review brings in; an exercise without a
  movement pattern has none. "Having fired" counts whatever became of the proposal; a no is a
  rejection, or an approval without any change of that firing, and an expired proposal is none.
- **What a proposal holds** (`changes.py`, `build.py`): the diff between the program and the
  program with every change made, in the diff's order and vocabulary (flow 7b), each entry with
  the reason it belongs to and whether it is minor; and the reasons, each the rule's id with the
  numbers it saw. Clients write the words in the user's language.
- **API** (`/v1/proposals`, signed in, the caller's own, both kinds in one list): `GET` (newest
  first, keyset by id: `limit` 1 to 100, default 20, `before`, `next_before`; filters `status` and
  `program_id`), `GET /{id}`, `POST /{id}/approve` with `{"changes": [0, 2]}` for a selection by
  index, or `{}` for all, and `POST /{id}/reject` with an optional `{"note": …}`. Each change says
  whether it was `applied`, `stale` marks a pending proposal that an approval would refuse, for a
  program's because the program has another version by now (for targets: flow 7h), and `exercises`
  holds every exercise the changes and reasons name. The list's answer also has `llm_enabled`,
  whether the two routes of flow 7i answer on this server.
- **An approval** of a program's proposal (`approval.py`) writes the selected changes as one version
  (`engine`, or `llm` for a draft, its reason the ids of their rules) and records it on the proposal
  (`applied_version`, `applied_changes`).
  Refused, with nothing written: `409 proposal_decided` for one that is not pending; `409
  proposal_stale` once the program has another version, since a proposal is never rebased; `422
  unknown_change` for an index it does not hold; `422 incomplete_group` for a part of the changes
  that go together (the regenerated program of `low_adherence`, or what a draft changes at one
  place); `422 selection_not_applicable` when the diff of the result is not exactly the selection or
  the program routes would refuse it, which no proposal of the rules and no draft reaches;
  `400 unknown exercise ids` for an exercise that is gone. A revert (flow 7b) takes an `engine` or
  `llm` version back like any other. **A rejection** changes nothing
  in the program, and a stale proposal can still be rejected. Lines `proposal_decided` (`outcome`,
  `changes`, `version`) and `proposal_refused` (`status`, `outcome`).
- **Locks**: the program row (`FOR UPDATE`), then proposal rows, then the program's content, in
  every transaction that writes both, so approvals, reviews, hand edits and the user's Hevy writers
  (flow 1g, step 13) take turns at the program row, and so does the write of a draft, which holds the
  user's row shared before it (flow 7i). The expiry of point 1 and a rejection touch proposal rows
  only and take no program row.
- **Isolation, export, deletion**: `proposals` carries `user_id` with `ON DELETE CASCADE`; every
  statement is scoped to the user, and another user's proposal answers `404` like a missing one.
  `GET /v1/me/export` holds the rows, the note included; they go with the program or the account.
- **In the chat** (P9.9, ADR 0048; diagram 43). The reviews tell nobody; the worker looks for what they
  wrote, so nothing about a message can hold up or lose a review.
  1. *The tick* (`proposal_tick` in `modules/notifications/proposals.py`, every five minutes) takes every
     user with a linked chat and the digests on (`stats_digest_enabled`, and `STATS_DIGEST_ENABLED` for
     the deployment). It announces the rules' proposals of a review of today or yesterday, in the user's
     zone, that are pending or were applied by themselves: for the targets, or for the program that is
     active now. Not a draft, whose user asked for it a moment ago, and not one that the API calls
     `stale`. Quiet hours hold a message until they end, and after the day that follows the review none
     goes out any more. What was decided, has expired or became stale before its message is never sent,
     and nothing is claimed for it.
  2. *Once*: the text is made from what `GET /v1/proposals/{id}` would answer (`answers`), then the
     proposal is claimed in `notifications` (kind `proposal`) and committed, then sent. The transaction of
     the claim reads the user's chat again, since the tick read everybody's once, at its start: the message
     goes to the chat that is the user's by now, and who has none gets nothing (outcome
     `proposal_unlinked`) and keeps no claim, so that a chat linked again in time still gets it. As in flow
     6b a definite failure releases the claim and an unknown outcome keeps it; the next tick is the retry. A
     worker that dies between the claim and the send loses the message, and the proposal still waits in
     the API. An error in one message (`proposal_message_failed`) holds back no other, also not the same
     user's. Lines `proposal_sent`, `proposal_send_failed` and `proposal_delivery_unknown`: ids, the kind
     and the error.
  3. *The message* (`modules/chat/proposal_messages.py`, pure): a program's proposal has one sentence per
     rule and under it a line for each place, with what changes there and, in brackets, what the rule saw;
     at most 16 lines, the sentences among them, then how many changes are left. The weight before a
     change is the one last lifted, where the reason holds it. A sentence claims what its rule checks and
     no more; a `goal_volume_cut` names the goal for the scale without its weights. A proposal of targets
     has the numbers, the fixed text of flow 7i and the sentences on what a target does not know about its
     user (flow 7h). Only a program's title, its last line and the answer to a decision on it follow the
     tone, and no tone puts an opener above targets, a `low_adherence` or a `goal_volume_cut`: two weeks
     of few sessions can be two weeks of illness.
  4. *The buttons*: one that approves the whole proposal and one that rejects it, while it is pending; a
     part of it can be approved only through the API and the web's inbox. A third is a link to `/proposals`
     of the web, only where `DASHBOARD_PUBLIC_URL` begins with `https://`. A fourth asks for an
     explanation: only under a program's proposal that is pending, and only while
     `PROPOSALS_LLM_ENABLED` is on for the worker, which has the switch without the key. Where it stands,
     the message ends with what goes to Anthropic, the reasons and the numbers, with the exercises the
     proposal names and the loads lifted, where there are any, and what does not: the readings of the scale
     and the goal for it, which the message of a `goal_volume_cut` names.
  5. *A press* (`modules/chat/proposals.py`; `pr:{id}:a` or `pr:{id}:r`, which names no user) calls
     `approve` or `reject` as the user the chat is linked to at that moment (flow 7c). The bot decides
     nothing. Whatever the API answers, the user hears what is true by now and the buttons go: a decision;
     after `409 proposal_decided` what became of the proposal, which the bot reads then, as a toast where
     it is what was pressed; after `409 proposal_stale`, `422`, `400` and `404` why nothing was
     changed. Only when the API is not reached or fails itself do the buttons stay; a second press is safe,
     since the first may have gone through. Line `bot_proposal` (`user_id`, `proposal_id`, `outcome`:
     `approved`, `rejected`, `decided`, `stale`, `no_fit` or `gone`).
  6. *An explanation* (`pr:{id}:e`) is the one press that waits for a language model (flow 7i), so its
     text comes later, beside the bot's loop (flow 7c), and the buttons stay. **One press costs at most
     one call of the route**: the key `bot:explained:{user}:{proposal}` in Redis is set before the call,
     for 60 seconds and only if it is not there. It stays for 8 days once the text was sent and goes when
     none was: after a refusal, when Telegram did not take the text or did not say so, when the chat
     changed hands, and when the bot stops. So a double tap, an update that Telegram delivers again and a
     press after the text hear that it was asked already, and after a failure the next press asks again.
     The call has 30 seconds, every other call the bot makes of the API 10. The text comes with the
     sentence that an AI model wrote it and that the app's own reasons count, which stand in the message
     above it.
     `llm_daily_limit`, `llm_timeout`, `llm_unavailable`, `llm_no_answer` and `llm_disabled` each have a
     sentence, and so has a proposal that is gone; an API that is not reached gives the usual line. The
     `outcome` of `bot_proposal` is `explained`, `gone` or that code; no line holds the text. None of
     these answers gets an opener. *Not covered*: a bot that is stopped while it still handles a later
     update of the same batch gets the press again from Telegram and asks once more. Each such stop can
     cost one more request, until the user's daily limit ends it, which the owner does not have. A flood
     limit on a reply is no stop (flow 7c).
- **On the web** (P9.21): `/proposals`, reached from the "Weekly review" card of `/progress`, the desktop
  sidebar and the note on a program's row in `/training/programs`, lists what waits and then what was
  decided. A card says each reason in the bot's words with what the rule saw, and its changes as the
  history says them; while it waits and is not stale, a checkbox per change (one for the changes of an
  `atomic` reason), "Approve all" (`{}`), "Approve selected" (the chosen indices) and "Reject" with an
  optional note. A `409` reads both lists again and says why. An approved or applied program proposal
  links its version on the program's history. The switch for `auto_apply_minor` is on `/me/coach`, and
  the workout screen says when a suggested weight comes from a proposal (`from_proposal`).
- **In the demo** (P9.10, ADR 0028): the reset asks the rules of both reviews, this one and that of the
  targets (flow 7h), once for the last Sunday that is over, and stores what they answer as pending
  proposals. The demo's worker runs no review, and an approval or a rejection is refused like every write.

### 7h. Expenditure estimate and calorie targets (Phase 9, P9.6, ADR 0046)
For a user who logs food and weight the API estimates what they really burn. Once a week it may
propose a calorie and a protein target toward their own weight goal, within fixed limits. No target
changes without that user's approval. `modules/nutrition` holds the estimate,
`modules/proposals/nutrition` the rest; diagrams 41 and 42. No provider is called and no LLM takes
part, also not in the explanation of such a proposal, which is a fixed text (flow 7i).
- **The estimate** (`GET /v1/nutrition/tdee`, signed in, the caller's own; `expenditure.py`, pure;
  `tdee.py`, the reads of one user) is `mean logged intake − slope of the weight × 7700 kcal per kg`.
  - *Days* are local days up to yesterday, because today's log is still open: a food log by the
    date the client sent, a weight by its local day. (`/summary` keeps its UTC days, which concern
    activities.)
  - *A logged day* has entries of at least 80 % of the BMR, which is computed here from the trend
    weight. A day with less than that is counted (`partly_logged_days`) and left out of the mean.
  - *A window* is the longest of 21 to 14 days that ends on the day, begins with a logged day and
    has 80 % of its days logged. It needs six days with a weight, the first and the last at least
    twelve days apart.
  - *The slope* is the median of the slopes between every two daily weights of the window, not the
    change of the trend weight: the trend lags by nine weighings, which makes an estimate too low
    while a loss is young.
  - *Smoothing*: the windows that end on the day and one, two and three weeks before it, from the
    oldest on, each new one counting one third. A window without an estimate is passed over; without
    one for the day itself there is none. That reads 42 days of the log.
  - A result outside 1.2 to 2.5 times the BMR is no estimate. It does not show that a log is
    complete.

  It is computed at every call and never stored, so a day's value depends on the data up to that day
  and not on when it was asked for, and a corrected log corrects it. Where the data gives none,
  `status` is `insufficient_data` and `gap` names what is missing: `no_profile`, `no_body_weight`,
  `not_enough_logged_days`, `not_enough_weights` or `out_of_range`. Nothing is guessed, and a missing
  profile is an answer (`200`), not a `404`. `windows` shows the counts behind each window.
- **The weekly run** (`proposals/nutrition/review.py`): the job `review_nutrition(user_id,
  review_date)`, id `nutrition-review:{user_id}`, queued by the cron of flow 7g for who is due there,
  without a kept result. One transaction:
  1. The user's row is held shared; a deleted account ends the run (`no_user`, nothing written).
     Then the profile's row is locked.
  2. Every pending nutrition proposal of the user from an earlier Sunday becomes `expired`; a
     program's proposal is not touched. A nutrition proposal of this Sunday, whatever became of it,
     ends the run (`already_reviewed`).
  3. The read (`inputs.py`): the profile (none: `no_profile`), the active `weight` goal (none:
     `no_goal`), the estimate and the trend weight of the day before the Sunday, the numbers `/tdee`
     shows that evening (no estimate: `insufficient_data`), the latest weight up to the Sunday, the
     logged days of the seven days before it, and what the user answered in the two reviews before.
  4. The rule (below). It finds one change, two or none: one `pending` proposal (`proposed`), or
     nothing is written (`nothing`) and the next hour looks again.

  Line `nutrition_review`: `user_id`, `review_date`, `outcome`, `proposal_id`, `changes`, `expired`:
  ids and counts, never a kcal or a weight. `nothing` does not say why, in the line or in any answer,
  because the reason can be the user's age or weight. Only what is missing before the rule runs is
  named.
- **The rule** (`targets.py`, pure). Safety comes before the goal, and the goal before the step:
  1. *Who gets no proposal*, protein included: a user who may be under 18 (the Sunday's year minus
     the birth year is 18 or less), one with fewer than five logged days in the last seven, and one
     whose estimate lies below their BMR or the least intake of point 2, where no target is left to
     propose.
  2. *The floor* is the highest of the BMR (from the higher of the trend weight and the latest
     weight), 1200 kcal for female or 1500 for male, 75 % of the estimate, and what a loss of 0.75 %
     of the trend weight a week leaves. *The ceiling* is 115 % of the estimate.
  3. *A low BMI*: while the trend weight or the goal lies below a BMI of 20, or 22 from the age of 70,
     calories are only proposed above a calorie target that is there, and never below the estimate.
     There is no first target and no lower one. The protein is not affected.
  4. *The pace* is what the goal's date asks for. Without a date, or once it has passed, it is 0.5 %
     of the trend weight a week for a loss and 0.25 % for a gain, a gain being at least 150 kcal a
     day. Within 1 % of the goal, and past it, the target goes toward the estimate.
  5. *One step* is at most 150 kcal from the present target, or from the mean intake without one, in
     multiples of 10. A present target outside floor and ceiling comes to them at once: the step
     gives way, never a limit.
  6. *The rhythm*: nothing for less than 150 kcal, so a present target less than that beyond a limit
     stays; no lower target for who already eats no more than it; after an approved change of the
     calories no lower target for two reviews, a higher one at any time; after a no, which is also a
     change that an approval left out, that question rests for two reviews.
  7. *Protein* is 1.6 to 2.2 g per kg of the trend weight, which counts up to the weight at a BMI of
     30. Only a target below 1.6 g/kg, or none, is raised to it, in multiples of 5 g. A higher target
     is the user's and stays.

  The 25 %, the 15 % and the 150 kcal are the task spec's. The sources of the other health numbers are
  in `docs/research/` (`energy-deficit-limits.md`, `energy-expenditure-range.md`,
  `weight-change-rate-and-protein.md`).
- **What the limits do not hold** (ADR 0046, "Consequences", with the simulated numbers). They hold
  for the estimate, not for the person: some who log well were in a deficit above the 25 % as well.
  A log that leaves food out makes the estimate and the target too low. Who logs everything once such
  a target is approved can be in a larger deficit than the 25 % until the estimate has caught up,
  about four weeks later; under the line of point 3 even a raise can then mean less food than before.
  Who becomes much more active during a loss is in a larger deficit for about as long. An approved
  lower target outlives the estimate: who stops weighing or logging, or ends the goal, gets no
  further proposal, so the target for a loss stays as it is, also past the goal. And the app does not
  know about a pregnancy, breastfeeding, an eating disorder, a kidney disease or another illness: the
  one guard is that nothing is proposed without a weight goal the user set. The message in the chat says
  so before its buttons (P9.9): that a target stays as it is when its user stops or ends the goal, that
  the estimate needs about four weeks to follow a change, and who talks to a doctor or a dietitian first
  (`target.stays`, `target.lag`, `target.health.*` in `coach/packs/neutral.py`, the same in every tone).
  The web shows the same texts (P9.21): the targets card of `/nutrition` and a target proposal on
  `/proposals`, the two health texts before its approval; `web/tests/shared-texts.test.ts` compares them
  with `neutral.py`.
- **What a proposal holds** (`changes.py`): `kcal_target_changed` and `protein_target_changed`, each
  with `before` (null: no target was set) and `after`, and each with a reason of its own,
  `energy_target` or `protein_target`, whose numbers give the target again: the goal, the weights, the
  BMR, the estimate, the mean intake and each of the `limits` that moved the number. `aimed_kcal` is
  what the goal asks for and can lie below a limit that the target keeps. The proposal names no
  program and no version, and no change of it is ever `minor`.
- **An approval** (`proposals/approval.py`, `_approve_targets`) writes the chosen targets into the
  profile and nothing else there, and records them on the proposal (`applied_changes`;
  `applied_version` stays null). It writes no program version and queues no routine push, and the
  statistics show the new target at once (flow 7e, "Cache"). Refused, with nothing written: `409
  proposal_decided`, `409 proposal_stale` and `422 unknown_change`. There is no table of versions:
  the approved proposal holds the old target, and the user sets it again with
  `PUT /v1/nutrition/profile`. A rejection changes no target.
- **Stale** (`proposals/nutrition/approval.py`, pure; asked under the approval's locks, and for
  `stale` of every answer). A pending proposal of targets is stale as a whole when
  - the user could get none any more: no profile, no active `weight` goal, or a birth year by which
    they may be under 18;
  - a target it replaces is another one by now;
  - for the calories, the goal is another one or has another target or date, or the sex, the birth
    year or the height gives another BMR; for the protein, the height gives another weight that
    counts;
  - it is the eighth day after its Sunday in the user's zone, or later, also where no review ran.

  Weights and the food log do not make it stale: they move every day, and the next review reads
  them. So an approval does not work the limits out again: they are those of the proposal's Sunday.
- **Never without the user**: the review has no code that writes a target and does not read
  `auto_apply_minor`, and the table refuses an `applied` nutrition proposal
  (`ck_proposals_nutrition_never_applied`).
- **Locks**, in the approval and in the weekly run: the user's row (`FOR KEY SHARE`,
  `UserRepository.hold_shared`), the profile's row (`FOR UPDATE`), then proposal rows, then the
  writes. So a saved profile, an approval and a review take turns at the profile. The user comes
  first because the purge of an account reaches the profile and the proposals in an order that
  depends on the database: it waits, instead of meeting the other two in a deadlock. A rejection
  takes the proposal's row alone, and no approval and no review locks both a program and a profile.
- **Isolation, export, deletion**: as in flow 7g. The estimate has no path parameter and reads the
  caller's rows alone.
- **In the chat** (P9.9): a proposal of targets comes as a message of its own with its buttons, as flow 7g
  has it.
- **On the web** (P9.21): the targets card of `/nutrition` shows the estimate, or the words for what it still
  needs, with the texts above, a link to `/proposals` and a note while a target proposal waits. On
  `/proposals` a target proposal says why each target is proposed, with each limit that held it; `aimed_kcal`
  is never shown alone. Once approved, the way back is one tap: `PUT /v1/nutrition/profile` with the
  proposal's `before`, offered only while the profile still holds its `after`. A profile form (Food, the
  onboarding) reads the profile right before its `PUT`, so it does not write an older target back over an
  approval; one round trip between the read and the write remains (accepted, P9.21's brief).
- **Not built yet**: no bot command shows the estimate. An approved target shows where a typed one does: the
  Food page, the profile, the statistics, `/kcal`, `/stats`, `/progress` and the digests.

### 7i. Drafts and explanations by a language model (Phase 9, P9.7, ADR 0047)
A user can ask a language model for changes to their active program, in their own words, and for a
short explanation of a proposal. The model only asks for changes: fixed rules judge each one, and what
stands is a proposal like any other (flow 7g), which changes nothing until the user approves.
`modules/proposals/llm` and `integrations/anthropic/structured.py`; the third picture of diagram 41,
and 42.
- **Off by default, and only when a user asks.** The two routes answer while `PROPOSALS_LLM_ENABLED`
  is on and `ANTHROPIC_API_KEY` is set. Else both answer `404 llm_disabled`, whatever the fields of
  the body hold, and `llm_enabled` of `GET /v1/proposals` is false. The key alone, which may be there
  for the bot's questions, turns nothing on. The API process asks the model (`ASSISTANT_MODEL`) within
  the user's request; it makes the client at its start, and only while the feature is on. No cron and
  no weekly review asks it.
- **A draft** (`POST /v1/proposals/draft`, `{"request": …}` of 1 to 300 characters; `draft.py`), in an
  order in which nothing is held while the model answers and no refusal costs a call:
  1. The words of the wish. One in which the word lists of `coach/guardrails.py` find distress or pain
     is not sent: `422 mentions_distress` or `mentions_pain`, which the web answers with a calm text, for
     distress with the user's emergency number where their settings can be read (P9.21).
  2. One session reads and is closed: what a weekly review reads (flow 7g, point 2), as of the user's
     local day (`read_for_draft`). Its past goes up to that day, so a draft on a Monday knows the set
     that Sunday's deload took. No active program: `404 no active program`. A proposal that waits for
     the program, the rules' or a draft: `409 proposal_pending`; the user decides on it first.
  3. The count of the day: `429 llm_daily_limit` once `PROPOSALS_LLM_DAILY_LIMIT` (10) is used up.
  4. One request to the Messages API, without tools, its answer bound by a constant schema
     (`draft_schema.py`), with no session, transaction or lock. It ends after 25 seconds, a second try
     by the SDK included. What the model declines, Anthropic runs again on its own fallback model
     within the same request, as for the bot's questions.
  5. The rules judge what came (below).
  6. Where something stands, one transaction holds the user's row `FOR KEY SHARE`, locks the program
     and looks again at its version, at whether it is the active one and at what waits (`409
     program_changed`, `409 proposal_pending`). It stores one `pending` proposal with `source` `llm`.
     Where nothing stands nothing is stored, and `proposal` of the answer is null.
- **What leaves for a draft** (`facts.py`): the program's goal and its weekly sets per muscle; of each
  day its number, its weekday and, only where it is one of the generator's own names, its name; of each
  place the exercise, its muscle, equipment and role, the sets, the rep range and the rest; the
  exercises offered for a swap, with their ids; and the wish, the one text of the user's that does. A
  day without a weekday is sent with the one of the default spread on which the app expects it, since
  "Thursday" in a wish means nothing without it. **What stays here**: body weight, everything about
  food, the weights lifted, the name of the program, a day's name the user chose, dates, notes and ids
  of the user; an exercise of their own is sent as "custom exercise".
- **What the model may ask for, and the bounds** (`changes.py`, `bounds.py`, both pure): another number
  of sets, another rep range, another rest, or another exercise, each with a place of the program and
  the new value. Days, names, the goal, the order and the weights are not among them. The changes are
  judged in the model's order, each together with those that stand already, so of two that do not go
  together the later one is left out.
  - *Places*: at most 8 in a draft, one change of a kind at each and a swap beside none; none where the
    day plans the exercise twice.
  - *Sets*: 1 to 5. No raise takes a muscle above 24 planned sets a week, and no cut leaves it under 6.
    A muscle gets at most 2 more than the program planned for it seven days before, and none while a
    `goal_volume_cut` or a `low_adherence` of the last three weeks, or a deload whose set is still off,
    holds them back.
  - *Reps*: from 3 up, the ends 3 to 5 apart, no higher than a stall may lead to at that place. A range
    that goes up at either end needs a session there in the last 28 days, where the program has a
    start weight; for an exercise with progression `double` it comes with the weight the e1RM of the
    last one predicts, as with `stalled_lift`, never above the one lifted there.
  - *Rest*: 60 to 180 seconds in steps of 15.
  - *Exercise*: a built-in one with the same primary muscle and role, with equipment the program uses or
    none, that no day plans. An exercise of the user's own is neither offered nor swapped out.

  Raises and cuts of a muscle are added up apart, so a part of the draft that the user approves stays
  inside the bounds too. All bounds hold as of the day the draft is asked for; an approval on a later day
  does not judge them again (ADR 0047). The 2 sets and the 8 places come from a simulation, not from a source
  (ADR 0047). What does not stand is named in `left_out` of the answer, with one of fifteen codes
  (`LeftOutCode`, `llm/schemas.py`), and counted in the line; it is stored nowhere.
- **A draft beside the weekly review** (flow 7g). Its `review_date` is the local day it was asked for:
  one from Monday to Saturday expires with the next Sunday's review in any case, one from a Sunday
  can wait until the Sunday after it. A review that proposes or applies anything expires a draft that
  waits for the program, in the same transaction. To the rules a draft is no review of its Sunday and
  no part of their memory, and an approved one is what an edit by hand is. No change of a draft is
  ever `minor`, so nothing applies one without the user. Its approval is flow 7g's: each place is a
  reason of its own, taken or left as a whole, and the version has `change_source` `llm`.
- **An explanation** (`POST /v1/proposals/{id}/explanation`, for the caller's proposal of any status).
  - *Of a program's proposal* the model writes it, in the user's language and the same in every tone
    (`explain.py`), in the order above: the read, the count, which it shares with the drafts, the call.
    What leaves (`explanation_facts.py`): for each reason a fixed sentence on what its rule saw, the
    numbers it saw and those that can be counted from them (the sessions, the sets in each, the days a
    week after); the names of the built-in exercises that the reasons and the changes name, one of the
    user's own as "custom exercise"; and the first 20 changes with the value before, the value after and, of
    a number, the difference (of a rename, a schedule, an order or a whole day only that there is one). A sentence
    claims what its rule checks and no more. The one weight beside the reps of several sessions is named
    as the top weight of the last of them (`last_session_top_weight_kg`): the sessions before can have had
    another, and a reason does not hold it.
    The weight before a change is the one last lifted, where the reason holds it, and not the start
    weight the program stores, which can be months old. The sentence on a `template_switch` says that the
    user set a strength goal for that exercise, without its target. No place, index, id or date is among them,
    no name the user gave, and of a `goal_volume_cut` neither the trend weight nor that there is such a goal.
  - *Its checks*: at most 1200 characters; no number but one that was sent, as it is or rounded
    (`numbers.py` reads digits and the number words of the language); none of the guard rails of
    ADR 0030 broken. A text that fails one is not shown (`503 llm_no_answer`), and no second call is
    made.
  - *Of calorie and protein targets* it is a fixed text from the typed reasons
    (`nutrition/explanation.py`, the `target.*` texts of `coach/packs/neutral.py`), one paragraph for
    the calories and one for the protein. No call, no count and no line. It says what each limit holds
    and never whom a limit is for, and does not show `aimed_kcal`.

  `source` of the answer says who wrote the text, `llm` or `rules`. It is neither stored nor logged:
  each request makes it anew.
- **What the checks do not see** (ADR 0047, "Consequences", with how it was counted).
  - *A wrong sentence with right numbers*, and "half" or "twice". In 71 made-up good texts in which each
    number was moved by a plausible step, 9 % of the wrong weights passed and 52 % of the wrong small
    counts (sets, reps, sessions off by 1 or 2), because a small number nearly always stands somewhere
    in the request; 3 of the 71 were refused as they were. So a client shows the proposal's own reasons
    beside the text, never the text alone.
  - *Most words on one's health.* Of 20 made-up sentences the lists knew 3; "I am pregnant" or "I have a
    heart condition" would be sent, and a draft made. Of 28 plain wishes they refused 2, both with "pull
    back". Better lists are proposed (M6, `docs/tasks/M6-words-for-pain-and-illness.md`).
  - *Whether a draft is any good.* The bounds say what it may change, not whether it serves the wish. No
    real model was asked: the tests script one.
- **No answer**: `503` with `llm_timeout`, `llm_unavailable` (not reached, or an error status), or
  `llm_no_answer` (refused, cut off, empty, not readable, or a text that failed a check). Nothing is
  written, and the call counts in the day's limit.
- **The limit, and the lines.** Drafts and the model's explanations share one count per user and local
  day in Redis (`proposals_llm:daily:…`, two days), apart from the bot's questions. It is raised before
  the call; the owner is exempt from it and from nothing else. Line `proposal_draft`: `user_id`,
  `program_id`, `proposal_id`, `outcome`, `changes`, `left_out_codes` (how many per code), `model`,
  `llm_in`, `llm_out`, `duration_ms`; `proposal_explained` the same without the program and the counts,
  with `lang`. `model` is the one that answered, and `llm_in` and `llm_out` are the tokens of every
  attempt, under names that the redaction leaves readable. A timeout or a provider that fails is also a
  `warning` `llm_unavailable` with the class of the error and nothing else of it, since the SDK's error
  holds the request with the key. No line holds the wish, a change or a text, and a refusal before the
  call writes none: that a wish spoke of pain is about the person.
- **Isolation, export, deletion**: as in flow 7g; a draft is a row of `proposals`. What Anthropic
  receives it keeps for up to 30 days, longer when it flags it (ADR 0047).
- **In the chat** a button under a program's proposal asks for its explanation (P9.9; flow 7g, "In the
  chat", point 6). Nothing in the chat asks for a draft.
- **On the web** (P9.21), only while `llm_enabled`: on `/proposals` a field for the wish, with what it sends
  and that nothing about one's health belongs in it; the draft's proposal at the top with what the rules left
  out; "Explain (AI)" under a program's proposal after `EXPLAIN_NOTICE`, "Explain" under a target proposal (a
  fixed text, nothing sent), the text below the reasons with who wrote it, never in their place. The BFF waits
  30 s for these two paths, or the general timeout where that is longer (ADR 0011). The privacy page says what
  is sent and how long Anthropic keeps it. Before the switch goes on, the owner confirms the Vercel project's
  maximum duration (`docs/deploy-vercel.md`; `docs/operations.md`, "Drafts and explanations by a language
  model").

### 8. Operations
- `GET /health/live` (process up), `GET /health/ready` (DB + Redis reachable).
- `GET /metrics` Prometheus endpoint on the API; each worker serves its own on
  `WORKER_METRICS_PORT` (default 9100). One registry per process, no multiprocess mode (ADR 0010).
- JSON logs with `request_id` (API) / `job_id`, `job_name`, `athlete_id` or `event_id` (worker)
  correlation.
- Hevy (Phase 9, ADR 0040): off unless `HEVY_ENABLED`; `compose.prod.yml` passes it since P9.19,
  and the other `HEVY_*` settings keep their defaults there. To watch: the caller's `hevy` block
  of `/v1/sync/status`, the `hevy_*` log lines, and the metrics `hevy_requests_total`,
  `hevy_sync_total`, `hevy_workouts_applied_total`, `hevy_sets_skipped_total` and
  `hevy_budget_used`; Hevy events share `webhook_events` and its dead-letter alert. Turning it on
  and off, a key stored while it is off, what a rollback of each Phase 9 migration loses, and the
  owner checks 39 to 54: `docs/operations.md`, "Hevy" and "Deploy and rollback"; a user's steps:
  `docs/hevy-setup.md`.
- Apple Health (P9.2, ADR 0049, flow 1h): nothing to switch on; the route is public through the
  gateway's `api` route, and `make prod-check` and `make public-check` ask it with a made-up token for
  exactly 401. No metric of its own; its lines, the owner checks 55 to 67 and what its deploy waits for:
  `docs/operations.md`, "Apple Health"; a user's steps: `docs/apple-health-shortcut.md`.
- Apple Health import (P9.3, ADR 0050, flow 1i): nothing to switch on either. The files lie in the volume
  `health-imports` (`HEALTH_IMPORT_DIR`, `/var/lib/trainsync/imports`, the user `app` with mode 700), which
  `api` and `worker` of both compose files mount and the backup service does not, so no backup holds them;
  the demo has neither the volume nor an import, since it refuses every open and every piece. Four bounds are
  settings (`HEALTH_IMPORT_MAX_BYTES`, `HEALTH_IMPORT_TOTAL_BYTES`, `HEALTH_IMPORT_MAX_XML_BYTES`,
  `HEALTH_IMPORT_MAX_RATIO`); the CORS rule takes its origin from `DASHBOARD_PUBLIC_URL`. The gateway's route
  `health-import` takes the upload; `make public-check` asks a piece with a made-up token for exactly 401, and
  `make prod-check` sends a made-up export through the gateway, with a break, a repeat, a wrong offset and
  10 MB, until the worker's `done`. Metrics: `health_import_bytes_received_total` in the API;
  `health_import_runs_total`, `health_import_read_seconds`, `health_import_files_bytes` and
  `health_import_disk_free_bytes` in the worker. Two stack alerts: `health_import_stuck` (a read without a
  heartbeat for 15 minutes, or a wait for the read of 30) and `health_import_disk_low` (less free space in
  the folder than `HEALTH_IMPORT_TOTAL_BYTES`). Its lines, the sweep, a full disk and the owner checks 68 to
  75: `docs/operations.md`, "Apple Health"; a user's steps: `docs/apple-health-import.md`.
- Drafts and explanations by a language model (P9.7, ADR 0047, flow 7i): off unless
  `PROPOSALS_LLM_ENABLED` is on with `ANTHROPIC_API_KEY`; both compose files pass the two to the
  `api` service, which the bot's key alone does not turn on, and since P9.9 the switch without the key
  to the `worker`, for the button in the chat. What has to be there first, what it
  costs and what its lines say: `docs/operations.md`, "Drafts and explanations by a language model".
- Public demo (P7.9, ADR 0028): `compose.demo.yml` runs the same image with `DEMO_MODE=true`.
  `DemoReadOnlyMiddleware` answers every non-GET request and `/auth/strava/*` with
  `403 This is a read-only demo.` (header `X-Trainsync-Demo: read-only`) before routing; the only
  writes it lets through are `POST /v1/auth/login` and `POST /v1/auth/logout`, so the web can sign
  in to the published demo account (`demo@trainsync.invalid` / `trainsync-demo`). The data
  is `trainsync.entrypoints.demo.seed` (synthetic, fixed RNG, twelve weeks before today, owned by
  the demo user), written by
  `python -m trainsync.entrypoints.demo reset` (wipe + seed in one transaction, DEMO_MODE only) on `up` and
  nightly by the demo worker (`trainsync.entrypoints.demo.worker`, reset cron only). Its 40
  workouts each link a `WeightTraining` twin, so since P9.15 the heatmap and the active minutes
  count each such session once: over the twelve weeks, computed for 2026-12-11, 67 sessions and
  4229 training minutes instead of 107 and 6192; the 66 active days stay. Since P9.19 the workouts
  of the program's two "B" days are `hevy` (21 of the 40 for 2026-12-11), with no draw of the
  generator, so those figures stay: the demo shows the "Hevy" badge and the read-only state with
  no Hevy connection, key, raw copy or webhook event, and Hevy stays off (`compose.demo.yml`
  passes no `HEVY_ENABLED`). Since P9.10 the seed also holds a weight goal, a running goal, one body fat a
  week and a calorie target of 2000, again with no draw of the generator, and the program, its version 1
  and the goals are dated to the first of the twelve weeks. The two proposals beside them are no part of the
  seed: the rules write them from these rows, in the reset's transaction (flow 7g).

## Failure modes this design handles

| Failure | Behavior | Proven by (`make test-fault`) |
|---|---|---|
| Strava 5xx / timeouts | retries with backoff → circuit opens → jobs delayed, reads unaffected | [`tests/fault/test_strava_5xx_burst.py`](../tests/fault/test_strava_5xx_burst.py), [`tests/fault/test_strava_timeouts.py`](../tests/fault/test_strava_timeouts.py) |
| Rate limit near / exceeded | backfill pauses, webhooks still processed; 429 waits for window reset | [`tests/fault/test_rate_limit_burst.py`](../tests/fault/test_rate_limit_burst.py) |
| Worker crash mid-backfill | resumes from persisted cursor; upserts are idempotent | [`tests/fault/test_worker_restart.py`](../tests/fault/test_worker_restart.py) (real SIGKILL) |
| Duplicate webhook delivery | dedup key, `ON CONFLICT DO NOTHING` | [`tests/fault/test_duplicate_webhooks.py`](../tests/fault/test_duplicate_webhooks.py) |
| Out-of-order webhook events | worker always fetches the current activity state | [`tests/fault/test_out_of_order_webhooks.py`](../tests/fault/test_out_of_order_webhooks.py) |
| Missed webhooks | incremental sync with an overlap window | [`tests/fault/test_missed_webhooks.py`](../tests/fault/test_missed_webhooks.py) |
| Expired / rotated tokens | proactive refresh, 401 retry, per-athlete lock | [`tests/fault/test_token_rotation.py`](../tests/fault/test_token_rotation.py) |
| User revokes access | deauth event → tokens and data removed (also mid-backfill) | [`tests/fault/test_deauth_during_backfill.py`](../tests/fault/test_deauth_during_backfill.py) |
| Telegram down when a new activity arrives | notification claim released, job retried with backoff, exactly one message once Telegram is back | [`tests/fault/test_telegram_down.py`](../tests/fault/test_telegram_down.py) |
| Hevy rate limit near or exceeded, open breaker or outage (P9.14) | the first import asks at low priority and stops at 80 % of the shared budget (`HEVY_REQUESTS_PER_5MIN`), while another user's incremental sync, at high priority, still gets its requests in the same window; a 429 from Hevy closes the window for both priorities until it ends. A job that cannot call Hevy defers through arq `Retry` until the window or the breaker opens again (60 s after an outage) and gives its worker slot back meanwhile; the pages applied stay, the cursor never moves back. The body read (P9.16) asks at low priority too and defers the same way; a deferred run writes nothing, and its next try reads from page 1 | [`tests/fault/test_hevy_rate_limit_burst.py`](../tests/fault/test_hevy_rate_limit_burst.py); integration: [`tests/integration/modules/hevy/test_hevy_backfill.py`](../tests/integration/modules/hevy/test_hevy_backfill.py), [`tests/integration/modules/hevy/test_hevy_sync.py`](../tests/integration/modules/hevy/test_hevy_sync.py), `test_a_rate_limit_or_the_open_breaker_defers_and_an_outage_waits_a_minute` in [`tests/integration/modules/hevy/test_hevy_body.py`](../tests/integration/modules/hevy/test_hevy_body.py) |
| Worker killed mid-import (Hevy) | once arq's in-progress marker has expired, a worker runs the job again, and it goes on after the stored page; the page in flight is read twice and changes nothing the second time, so the rows equal those of an import that was not killed | [`tests/fault/test_hevy_worker_restart.py`](../tests/fault/test_hevy_worker_restart.py) (real SIGKILL) |
| Two Hevy jobs of one user write at once (the import, a re-projection, the template sync, a re-link; P9.14; the body read, P9.16; the routine push, P9.17) | each holds the user's connection exclusively from its first statement to its commit, so they take turns instead of deadlocking on the user's statistics version row; a disconnect waits for the writer; another user's writers do not wait. A body read or a write of the routine push whose connection is being removed by the time it writes writes nothing (`skipped`) | no fault test; integration: [`tests/integration/modules/hevy/test_hevy_writers_take_turns.py`](../tests/integration/modules/hevy/test_hevy_writers_take_turns.py) (case `routine push`, and the push beside the sync's apply in a burst worker); for the body read also `test_the_write_takes_the_user_s_connection_first` (the recorded statements) and `test_a_disconnect_between_the_read_and_the_write_writes_nothing` in [`tests/integration/modules/hevy/test_hevy_body.py`](../tests/integration/modules/hevy/test_hevy_body.py); for the push `test_every_write_of_the_push_takes_the_user_s_connection_first` and `test_a_disconnect_between_the_read_and_the_write_writes_nothing` in [`tests/integration/modules/hevy/test_hevy_routine_push.py`](../tests/integration/modules/hevy/test_hevy_routine_push.py); the burst-worker tests of `tests/integration/modules/hevy/` fail on any failed job try |
| A Hevy workout edited and then deleted between two syncs (P9.14) | the sync applies what it read oldest first, so the workout ends deleted, its sets and raw copy with it, and no other row changes | [`tests/fault/test_hevy_edit_then_delete.py`](../tests/fault/test_hevy_edit_then_delete.py) proves that a delete read after an edit removes the workout, its sets and its raw copy and no other row; fake_hevy's feed keeps one event per workout, so it cannot show the order of two events in one read. That order, oldest first: `test_an_edit_and_a_delete_in_one_read_end_deleted` in [`tests/integration/modules/hevy/test_hevy_sync.py`](../tests/integration/modules/hevy/test_hevy_sync.py), which builds both events itself |
| Hevy key revoked mid-import (P9.14) | Hevy's 401 marks the connection `invalid` (`last_error` `invalid_key`), and the import stops (`paused`) without another request and keeps the pages it applied; the user's later jobs call nothing until a new key is saved, which queues the import again, and it goes on after the stored page | [`tests/fault/test_hevy_key_revoked.py`](../tests/fault/test_hevy_key_revoked.py) |
| A Hevy job ends on an unexpected error (P9.14) | arq logs it (`error`) and does not try the job again, whatever `max_tries` says: `max_tries` counts deferrals and yields only (A44 of `docs/log/P9.14-brief.md`). An import waits for the user's next incremental sync, which queues it again and it goes on from its cursor; a sync runs again at its next slot; a re-projection is not repeated: the daily template sync queues one again only for sets without a link, a re-link's only at the next re-link. No retry of its own: a known limit, reported to the owner at the Hevy checkpoint (`docs/log/P9.19-brief.md`, O) | none; the fault tests that run a worker, and the burst-worker tests of `tests/integration/modules/hevy/`, fail on any failed job try |
| A Hevy workout without `end_time` (never seen; A2 of `docs/log/P9.14-brief.md`) | the client refuses its whole events page (`HevyBadResponse`): the job fails there and is not tried again (row above); the next sync queues the import again, or runs again itself, and fails on the same page, an `error` line each interval: the import or the sync stays on that page | none: owner check 54 in `docs/operations.md` |
| Duplicate Hevy webhook delivery (P9.15) | the dedup key per user and Hevy workout, `ON CONFLICT DO NOTHING`, every delivery answered `200`: three deliveries are one event, one fetch at Hevy and one summary (the claim `hevy_workout`), and the next sync reads the workout as unchanged and queues no second summary; the same workout id from another user's secret is another event, fetched with that user's key, and Hevy's `404` writes nothing of theirs | [`tests/fault/test_hevy_duplicate_webhooks.py`](../tests/fault/test_hevy_duplicate_webhooks.py); integration: [`tests/integration/modules/hevy/test_hevy_webhook_intake.py`](../tests/integration/modules/hevy/test_hevy_webhook_intake.py) |
| Missed Hevy webhook (P9.15) | the incremental sync imports the workout within its interval and queues its summary when it ended less than `HEVY_SUMMARY_MAX_AGE_MINUTES` before the run (a workout logged later gets none); the summary is sent once, and neither the next sync nor a late delivery of the same workout queues another | [`tests/fault/test_hevy_missed_webhook.py`](../tests/fault/test_hevy_missed_webhook.py) |
| A Hevy webhook fetch that keeps failing (P9.15) | an outage fails the event, the retry cron tries it again with the backoff of ADR 0008, and after 8 attempts it is a dead letter, as a Strava event is, counted in `/v1/sync/status`; a rate limit or the open breaker puts it back to `pending`, not `failed`, and arq tries it again when the window or the breaker opens, as for a Strava event | no fault test; integration: `test_a_failing_fetch_ends_as_a_dead_letter_after_the_attempts_of_a_strava_event` and `test_a_rate_limit_or_the_open_breaker_defers_without_failing` in [`tests/integration/modules/hevy/test_hevy_webhook_processing.py`](../tests/integration/modules/hevy/test_hevy_webhook_processing.py) |
| A gym session in Hevy and in Strava (P9.15) | whichever arrives second, the Hevy workout links its Strava strength twin (`HEVY_STRAVA_MATCH_MINUTES`); the heatmap, the active minutes and the active days count one session with the workout's minutes, and the new-activity message is skipped when the Hevy workout came first; without a twin nothing changes | no fault test; integration: [`tests/integration/modules/stats/test_one_session_once.py`](../tests/integration/modules/stats/test_one_session_once.py), [`tests/integration/modules/hevy/test_hevy_strava_match.py`](../tests/integration/modules/hevy/test_hevy_strava_match.py), [`tests/integration/modules/notifications/test_notifications.py`](../tests/integration/modules/notifications/test_notifications.py) |
| The same body measurement sent twice, or by two users (P9.1) | the sample key is unique per user (`ON CONFLICT DO NOTHING`): a repeat is the same row, answered `200`, and writes nothing (the data version stays); the same measurement of another user is a row of their own | no fault test; integration: `test_the_same_measurement_twice_is_one_row` and `test_two_users_with_the_same_measurement_have_a_row_each` in [`tests/integration/modules/body/test_body_api.py`](../tests/integration/modules/body/test_body_api.py) |
| A user's time zone that PostgreSQL does not know, at migration 0024 (P9.1) | the move of `body_metrics` fails as a whole in the migration's transaction: no row moved, no table dropped, the database stays at 0023; a count guard stops it the same way if a row did not arrive | no fault test; integration: `test_0024_stops_on_an_unknown_zone_before_any_row_moves` in [`tests/integration/migrations/test_body_measurements_migration.py`](../tests/integration/migrations/test_body_measurements_migration.py) |
| The same weight from Hevy and from another source (P9.16; Hevy can mirror Apple Health) | `hevy` ranks last in a day's value, so another source's sample of that kind wins at any time of the day, and Hevy's counts only on a day without one, in the trend, the statistics and every other daily value; both rows stay | no fault test; integration: `test_another_source_s_weight_wins_over_hevy_s_in_the_trend_and_the_statistics` and `test_a_body_fat_from_another_source_wins_over_hevy_s` in [`tests/integration/modules/body/test_body_precedence.py`](../tests/integration/modules/body/test_body_precedence.py) |
| Hevy's body measurement list not newest first (P9.16; its order was never seen, ADR 0040) | every run checks page 1: dates that do not fall strictly make it read every page, so an entry added at Hevy arrives in either order; the line says which (`order`, `read`). Page 1 cannot tell an order by creation that looks like one by date: a back-dated entry deeper than page 1 is not seen by a newest read, and a newest read whose pages hold one removes nothing, since a removal from the oldest date read needs the dates to fall strictly over every entry read (P9.16's QA finding 1, closed in P9.17). Owner check 52 in `docs/operations.md` | no fault test; integration: `test_the_order_of_page_1_decides_what_a_daily_run_reads` (both orders of `fake_hevy`) in [`tests/integration/modules/hevy/test_hevy_body.py`](../tests/integration/modules/hevy/test_hevy_body.py); unit: `test_page_1_is_newest_first_only_while_its_dates_fall_strictly` and `test_the_removal_of_each_kind_of_read` in [`tests/unit/modules/hevy/test_body_values.py`](../tests/unit/modules/hevy/test_body_values.py) |
| A Hevy body value changed, set to null or deleted at Hevy (P9.16) | the value is not in the Hevy key, so a change updates its row (same id); a null removes it; an entry gone from the list loses its rows once a read covers its date: a newest read from its oldest date on while the dates of every entry it read fall strictly (else nothing), an older entry only with a read of every page. An entry deleted at Hevy during a read can hide its neighbour at a page boundary until a later read | no fault test; integration: `test_a_changed_value_updates_one_row`, `test_a_nulled_value_removes_its_row` and `test_an_entry_gone_from_the_list_takes_its_rows_with_it` in [`tests/integration/modules/hevy/test_hevy_body.py`](../tests/integration/modules/hevy/test_hevy_body.py) |
| A Hevy body value trainsync cannot store (P9.16): 0 or below, at or above the kind's limit after rounding, NaN, infinity | it counts as no value: not written, counted as `skipped` in the run's line, and its row removed as for a null; the run and the other values go on, and the table's check never refuses the run's transaction | no fault test; unit: `test_a_value_that_cannot_be_stored_is_skipped` in [`tests/unit/modules/hevy/test_body_values.py`](../tests/unit/modules/hevy/test_body_values.py); integration: `test_the_line_holds_counts_and_no_date_or_value` (a weight of 0 skipped, the body fat of the same entry written) in [`tests/integration/modules/hevy/test_hevy_body.py`](../tests/integration/modules/hevy/test_hevy_body.py); the removal of a row stored earlier is the null's, proven by `test_a_nulled_value_removes_its_row` |
| Two edits of one program at once, or an edit beside an activation of the same user (P9.4) | every writer of program content locks the program row before its first write, and an activation locks the programs it changes in id order first, so they take turns: the second edit compares its content with what the first committed and is numbered right after it, without a gap or a duplicate; an activation and an edit no longer deadlock on the user's statistics version row (ADR 0038); another user's edit or activation does not wait | no fault test; integration: `test_two_edits_of_one_program_are_numbered_one_after_the_other`, `test_an_activation_beside_an_edit_does_not_deadlock` and `test_the_program_is_locked_before_anything_is_written` (the recorded statements) in [`tests/integration/modules/training/test_program_versions.py`](../tests/integration/modules/training/test_program_versions.py) |
| A program edit or a revert sent again (a retry, a second tap; P9.4) | the content is compared under the program row lock: an equal one writes no row and no version, the user's data version stays, and the answer holds the current version; a weight in another form (`100` against `100.00`) is the same content, and so is a start time with an offset, kept as the column keeps it (P9.17) | no fault test; integration: `test_an_edit_that_changes_nothing_writes_nothing` in [`tests/integration/modules/training/test_program_versions.py`](../tests/integration/modules/training/test_program_versions.py); the repeated body in `test_put_keeps_the_days_and_answers_the_version` and the reverts to the current content in `test_revert_restores_the_snapshot_as_a_new_version`, and the body with an offset in `test_the_same_body_with_an_offset_writes_one_version`, in [`tests/integration/modules/training/test_program_versions_api.py`](../tests/integration/modules/training/test_program_versions_api.py) |
| A program edited while workouts follow its days, one of them still open (P9.4) | a day is its place: the workouts of a kept place keep their day, so the next-day rotation and the adherence go on; a removed place's workouts lose the link, and a day added again at that place is a new row they are not bound to; an open workout keeps the version it started under | no fault test; integration: `test_days_keep_their_place_and_their_workouts` and `test_a_workout_keeps_the_version_it_started_under` in [`tests/integration/modules/training/test_program_versions.py`](../tests/integration/modules/training/test_program_versions.py); `test_put_keeps_the_days_and_answers_the_version` in [`tests/integration/modules/training/test_program_versions_api.py`](../tests/integration/modules/training/test_program_versions_api.py) |
| A routine push stopped between a create at Hevy and the write of its id, or the answer to a create lost after Hevy stored it (P9.17) | the create's marker committed before the call stays; the next run reads Hevy's list of that kind once and takes the folder or routine the create made (its title, its folder, made at most 5 minutes before the marker or later) before it creates again, and a custom template is looked up by title among the user's unlinked templates first; so the user's account holds one folder, one routine per day and one template, each routine counted once. A real `SIGKILL` cannot be aimed between the call and the write, so no fault test kills a worker there | no fault test; integration: `test_a_create_whose_result_was_not_stored_is_not_sent_again` (cases `folder-killed`, `routine-killed`, `template-killed`, `routine-answer-lost`) in [`tests/integration/modules/hevy/test_hevy_routine_push.py`](../tests/integration/modules/hevy/test_hevy_routine_push.py) |
| Hevy's per-account limits on routine writes (40 routine creates, 20 updates, 20 folder creates per 5 minutes; P9.17) | each write is logged before its call in the connection's sliding log of its kind, and a write over the limit is not sent: the job waits by arq `Retry` until the oldest logged write leaves the window, plus a second, so Hevy answers no `429` that would close the shared window for every user; 21 updates at one time send 20, and the 21st goes after the wait. What Hevy answers at these limits and when its windows start: owner check 51 in `docs/operations.md` | no fault test; integration: `test_21_updates_in_one_window_send_20_and_the_last_waits` in [`tests/integration/modules/hevy/test_hevy_routine_push.py`](../tests/integration/modules/hevy/test_hevy_routine_push.py); unit: [`tests/unit/modules/hevy/test_routine_pacing.py`](../tests/unit/modules/hevy/test_routine_pacing.py) |
| A program edit that removes a day beside a writer of a Hevy workout of that day (P9.17) | every writer of the user's Hevy workouts holds the user's program rows `FOR KEY SHARE` between the connection and its first workout row, and the edit locks its program `FOR UPDATE` before its first write, so the two take turns instead of deadlocking on the user's version row (ADR 0038); both commit, and the workout loses the removed day. The same cycle for an app workout's set `PUT` is older than P9.17 and reported to the owner at the Hevy checkpoint (`docs/log/P9.19-brief.md`, O) | no fault test; integration: `test_a_reprojection_beside_an_edit_that_removes_the_day_does_not_deadlock` (both orders) and `test_every_writer_of_hevy_workouts_holds_the_user_s_programs_before_a_workout` (the recorded statements of six writers) in [`tests/integration/modules/hevy/test_hevy_routine_backlink.py`](../tests/integration/modules/hevy/test_hevy_routine_backlink.py) |
| A pushed routine deleted in the Hevy app (P9.17) | Hevy answers `404` to its update: the row forgets it, it no longer counts as made, and the day's routine is made again in the same run, so it is not reported as unmanaged | no fault test; integration: `test_a_routine_deleted_in_hevy_is_made_again` in [`tests/integration/modules/hevy/test_hevy_routine_push.py`](../tests/integration/modules/hevy/test_hevy_routine_push.py) |
| Hevy refuses a routine or a template the push sends (P9.17) | a refused routine keeps the day's hash (flow 1g, step 7) and `hevy_refused:<status>` and is not sent again until the day changes; a refused template leaves its exercise out of the routine (`template_failed:<ids>`, or `no_exercises` when nothing is left to send) and stays in the day's hash, so that create is sent again only once the day changes; each a `warning` with the status, never Hevy's text, and the run goes on with the next day | no fault test; integration: `test_a_refused_payload_is_not_sent_again_until_it_changes`, `test_a_template_hevy_refuses_leaves_its_exercise_out`, `test_a_refused_template_is_not_sent_again_while_the_day_is_unchanged`, `test_a_changed_day_sends_its_refused_template_again` and `test_a_changed_day_refused_again_is_not_sent_again` in [`tests/integration/modules/hevy/test_hevy_routine_push.py`](../tests/integration/modules/hevy/test_hevy_routine_push.py) |
| The routine push switched off, or switched off during a run (P9.17) | nothing is sent: the job checks the switch at its read and again in the transaction before every write, so a switch turned off after the folder was made sends no routine; the rows of days outside the active program still go; the mapping stays, so a workout from a routine sent before keeps getting its day; the `off` line counts what the run removed and made before it stopped | no fault test; integration: `test_with_push_off_nothing_is_ever_sent` (activation, edit, revert, finish, a Hevy apply and the cron with the push off, and the switch turned off after the folder) and `test_the_off_line_holds_what_the_run_did` (the rows removed, and the folder made before the switch went off) in [`tests/integration/modules/hevy/test_hevy_routine_push.py`](../tests/integration/modules/hevy/test_hevy_routine_push.py) |
| A weekly review run twice for one Sunday: a later hour of the evening, or a job queued again (P9.5, P9.6) | a program with a proposal of the rules of that Sunday, whatever became of it, was reviewed (`already_reviewed`, nothing written; a draft of that Sunday does not count, P9.7), and so were the targets of a user with a nutrition proposal of it; the partial unique indexes (one pending proposal per program, one of targets per user) are the backstop. Two runs for the same targets at once take turns at the profile's row. A run that found nothing leaves no mark, so the next hour reviews again, with what was logged in between | no fault test; integration: `test_a_second_run_proposes_nothing_more` and `test_a_program_with_a_proposal_of_this_sunday_was_reviewed` (every status) in [`tests/integration/modules/proposals/test_program_review.py`](../tests/integration/modules/proposals/test_program_review.py); for the targets `test_targets_with_a_proposal_of_this_sunday_were_reviewed` (every status) and `test_the_next_run_of_the_evening_looks_again` in [`tests/integration/modules/proposals/test_nutrition_review.py`](../tests/integration/modules/proposals/test_nutrition_review.py), `test_two_reviews_of_the_same_targets_take_turns` in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py), `test_the_table_holds_one_pending_nutrition_proposal_a_user` in [`tests/integration/modules/proposals/test_nutrition_proposals.py`](../tests/integration/modules/proposals/test_nutrition_proposals.py) |
| A program edited, deleted or switched during its weekly review (P9.5) | the write locks the program row and compares it with what was read: nothing is proposed or applied over a version the review has not seen; the job goes again after 5 s by arq `Retry` (at most 3 tries) and reads anew; once the tries run out, the next hour of the evening queues it again | no fault test; integration: `test_a_program_that_moves_during_the_run_is_reviewed_again` (edited, deleted, another one activated) in [`tests/integration/modules/proposals/test_program_review.py`](../tests/integration/modules/proposals/test_program_review.py), `test_a_review_beside_a_hand_edit_runs_again` in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py) |
| The nutrition profile saved, or a proposal of targets decided, during the weekly review of the targets (P9.6) | the review holds the profile's row from before its first read to its commit, so the two take turns and nothing is asked over a target it has not seen; there is no `Retry`. An approval that came first stays approved and is not asked again; one that waited for the review finds its proposal `expired` (`409 proposal_decided`) and writes no target. The goal's row is not locked: a goal changed within the run leaves a proposal that is stale from the start, and that Sunday gets no second one | no fault test; integration: `test_a_review_of_targets_beside_a_saved_profile_reads_the_new_target`, `test_a_review_of_targets_beside_an_approval_waits_for_it`, `test_an_approval_beside_a_review_finds_its_proposal_expired` and `test_a_review_of_targets_holds_the_user_and_the_profile_then_writes_the_proposals` (the recorded statements) in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py); none for the goal |
| A weekly review that fails on an unexpected error, such as a database that is down (P9.5, P9.6) | arq ends the job and does not try it again. For a program nothing of its write transaction stays, and what it expired stays expired; the review of the targets is one transaction, so nothing of it stays and last Sunday's proposal still waits. Each is a job of its own: an error in one does not cost the user the other. No result is kept, so the next hour's run queues it again: that run is the retry. After the last of the four runs between 20:00 and midnight, the user's time, that Sunday has no review; the next one reads its own days, and a proposal of targets that still waits is stale from the eighth day after its Sunday on | no fault test, and none of a failing review: `test_the_burst_worker_runs_the_review` (the same job id can be queued again after a run) in [`tests/integration/modules/proposals/test_program_review.py`](../tests/integration/modules/proposals/test_program_review.py) and `test_the_burst_worker_runs_both_reviews` in [`tests/integration/modules/proposals/test_nutrition_review.py`](../tests/integration/modules/proposals/test_nutrition_review.py); who is due at which hour: `test_each_user_s_review_is_queued_on_their_sunday_evening` in [`tests/integration/modules/proposals/test_review_schedule.py`](../tests/integration/modules/proposals/test_review_schedule.py) |
| An account deleted after its weekly review was queued, or while it runs, or beside an approval of targets (P9.5, P9.6) | the review of a program looks at the account before it expires anything and again in its write transaction: `no_user`, nothing written. The review of the targets and an approval of targets hold the user's row shared before any other row: the purge waits for them, or they wait for it and then write nothing (`no_user`; `404`) | no fault test; integration: `test_a_deleted_account_gets_no_review` and `test_an_account_deleted_during_the_run_gets_no_proposal` in [`tests/integration/modules/proposals/test_program_review.py`](../tests/integration/modules/proposals/test_program_review.py); `test_a_deleted_account_gets_no_review` in [`tests/integration/modules/proposals/test_nutrition_review.py`](../tests/integration/modules/proposals/test_nutrition_review.py); `test_a_review_of_targets_beside_the_account_s_deletion_writes_nothing` and `test_an_approval_of_targets_beside_the_account_s_deletion_finds_nothing` in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py) |
| A proposal approved after its program changed, or beside a hand edit of it (P9.5) | the approval compares the program's version with the proposal's under the program row lock, which every program writer takes: `409 proposal_stale`, nothing written, never rebased; an approval that meets an edit in progress waits for it and then answers the same. The next review expires the proposal | no fault test; integration: `test_a_stale_proposal_can_only_be_rejected` in [`tests/integration/modules/proposals/test_proposals_api.py`](../tests/integration/modules/proposals/test_proposals_api.py); `test_an_approval_beside_a_hand_edit_finds_the_program_changed`, `test_an_approval_beside_a_hevy_writer_takes_its_turn` and `test_an_approval_locks_the_program_then_the_proposal_then_writes` (the recorded statements) in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py) |
| A proposal of targets approved after a target, the goal or the profile behind it changed, beside a save of the profile, or more than a week late (P9.6) | the approval compares them under the profile's row lock: `409 proposal_stale`, nothing written; one that meets a save in progress waits for it and then answers the same. From the eighth day after its Sunday in the user's zone it is refused in any case, also where the worker stood still and no review expired it. New weights and food do not make it stale; its limits are those of its Sunday (flow 7h, "Stale") | no fault test; integration: `test_a_stale_proposal_can_only_be_rejected`, `test_what_the_targets_do_not_rest_on_leaves_a_proposal_as_it_was` and `test_a_proposal_is_stale_from_the_eighth_day_of_the_user_s` in [`tests/integration/modules/proposals/test_nutrition_proposals.py`](../tests/integration/modules/proposals/test_nutrition_proposals.py), `test_an_approval_beside_a_saved_profile_finds_the_target_changed` in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py); unit: [`tests/unit/modules/proposals/test_targets_stale.py`](../tests/unit/modules/proposals/test_targets_stale.py) |
| A proposal approved or rejected twice: a second tap, two approvals at once (P9.5, P9.6) | the second reads the status under the row locks and answers `409 proposal_decided`; one version is written, or the targets once | no fault test; integration: `test_a_proposal_is_decided_once` and `test_two_approvals_at_once_apply_once` in [`tests/integration/modules/proposals/test_proposals_api.py`](../tests/integration/modules/proposals/test_proposals_api.py); for targets `test_a_proposal_is_decided_once` in [`tests/integration/modules/proposals/test_nutrition_proposals.py`](../tests/integration/modules/proposals/test_nutrition_proposals.py) and `test_an_approval_of_targets_beside_another_decision_writes_nothing` in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py) |
| A food log with gaps, or one that cannot be true (P9.6) | a day whose entries stay below 80 % of the BMR is left out of the mean; with fewer than 80 % of the days logged, or with too few weights, there is no estimate, and the gap is named; nor is there one outside 1.2 to 2.5 times the BMR. Without an estimate, or with fewer than five logged days in the last seven, nothing is proposed. One mistyped weight hardly moves the slope. **Not caught**: a log that leaves out about a quarter of the food every day looks like a true one, and the estimate and the target are then too low until about four weeks after it became complete (flow 7h, "What the limits do not hold") | no fault test; unit: [`tests/unit/modules/nutrition/test_expenditure.py`](../tests/unit/modules/nutrition/test_expenditure.py); integration: `test_what_is_missing_is_named_and_nothing_is_guessed` in [`tests/integration/modules/nutrition/test_tdee.py`](../tests/integration/modules/nutrition/test_tdee.py), `test_a_user_who_gets_no_proposal` in [`tests/integration/modules/proposals/test_nutrition_review.py`](../tests/integration/modules/proposals/test_nutrition_review.py) |
| The language model is slow, not reached, refuses, is cut off or answers what cannot be read (P9.7) | the call ends after 25 seconds, a second try by the SDK included, and the route answers `503` with `llm_timeout`, `llm_unavailable` or `llm_no_answer`. Nothing is written and no database connection was held; the call counts in the day's limit. The line of the call has the outcome, and a timeout or a provider that fails also a `warning` `llm_unavailable`, without the error's text. The weekly reviews, the approvals and the fixed text for a target never ask the model | no fault test; integration: `test_a_model_that_gives_nothing_to_use_is_a_503_and_writes_nothing` and `test_no_connection_is_out_while_the_model_answers` in [`tests/integration/modules/proposals/test_llm_draft.py`](../tests/integration/modules/proposals/test_llm_draft.py), `test_a_model_that_gives_no_text_is_a_503` in [`tests/integration/modules/proposals/test_llm_explanation.py`](../tests/integration/modules/proposals/test_llm_explanation.py), `test_no_weekly_job_asks_the_model` in [`tests/integration/modules/proposals/test_llm_beside_review.py`](../tests/integration/modules/proposals/test_llm_beside_review.py); unit: [`tests/unit/integrations/anthropic/test_structured.py`](../tests/unit/integrations/anthropic/test_structured.py) |
| The language model asks for something the rules would refuse (P9.7) | each change is judged by itself together with those that stand, and what does not stand is left out with a code; the rest becomes the proposal, and where nothing stands there is none. Nothing the rules would refuse on the day it was asked for can be approved from a draft, as a whole or in part | no fault test; unit: `test_no_part_of_a_draft_holds_what_the_rules_refuse` (20,000 random programs, histories and lists) in [`tests/unit/modules/proposals/test_llm_property.py`](../tests/unit/modules/proposals/test_llm_property.py), [`tests/unit/modules/proposals/test_llm_bounds.py`](../tests/unit/modules/proposals/test_llm_bounds.py); integration: `test_where_nothing_stands_nothing_is_stored` in [`tests/integration/modules/proposals/test_llm_draft.py`](../tests/integration/modules/proposals/test_llm_draft.py) |
| The program edited, switched or deleted, its account deleted, or another proposal stored while the language model answers (P9.7) | the write looks again under the program's lock: `409 program_changed` or `409 proposal_pending`, and nothing is stored; of two drafts asked for at once one is. A weekly review that runs during the call goes first | no fault test; integration: `test_what_moves_during_the_call_is_never_written_over` in [`tests/integration/modules/proposals/test_llm_draft.py`](../tests/integration/modules/proposals/test_llm_draft.py), `test_a_review_while_the_model_answers_goes_first` in [`tests/integration/modules/proposals/test_llm_beside_review.py`](../tests/integration/modules/proposals/test_llm_beside_review.py), `test_a_draft_beside_a_hand_edit_finds_the_program_changed`, `test_a_draft_beside_a_review_s_write_finds_its_proposal`, `test_of_two_drafts_at_once_one_is_stored`, `test_a_draft_beside_the_account_s_deletion_writes_nothing` and `test_a_draft_holds_the_user_then_the_program_and_writes_the_proposal_alone` (the recorded statements) in [`tests/integration/modules/proposals/test_proposal_locks.py`](../tests/integration/modules/proposals/test_proposal_locks.py); none of a purge that begins while the draft's write holds the user's row |
| A draft that waits, is approved or was rejected when the weekly review of its program runs (P9.7) | the review writes what it would write without one: a draft of that Sunday is no review of it and no draft is part of the rules' memory. A draft that waits expires when the review proposes or applies anything, and one of an earlier day in any case. Nothing of a draft is applied without the user, also with `auto_apply_minor` on | no fault test; integration: `test_a_review_writes_the_same_beside_a_draft_which_gives_way`, `test_a_draft_of_the_sunday_is_no_review_of_it`, `test_an_approved_draft_is_to_the_rules_what_an_edit_by_hand_is`, `test_a_review_that_only_applies_minor_changes_expires_the_draft_too` and `test_where_no_rule_fires_a_draft_waits_on_until_the_next_week` in [`tests/integration/modules/proposals/test_llm_beside_review.py`](../tests/integration/modules/proposals/test_llm_beside_review.py) |
| An explanation names a number that was not sent, is too long or breaks a guard rail (P9.7) | the text is not shown: `503 llm_no_answer`, the line names the check, and the call counts. **Not caught**: a right number in a wrong sentence, and about half of the wrong small counts, since the number stands elsewhere in the request (flow 7i, "What the checks do not see") | no fault test; integration: `test_a_text_that_breaks_a_check_is_not_shown` and `test_a_text_on_the_edge_of_the_checks_is_shown` in [`tests/integration/modules/proposals/test_llm_explanation.py`](../tests/integration/modules/proposals/test_llm_explanation.py); unit: [`tests/unit/modules/proposals/test_llm_explanation_texts.py`](../tests/unit/modules/proposals/test_llm_explanation_texts.py) (`test_a_right_number_in_a_wrong_sentence_passes` among them), [`tests/unit/modules/proposals/test_llm_numbers.py`](../tests/unit/modules/proposals/test_llm_numbers.py) |
| Telegram refuses, is down or does not answer when a proposal goes out, or the worker stops between the claim and the send (P9.9) | a definite failure releases the claim and the next tick tries again, until the end of the day after the review; with the default quiet hours a chat that blocked the bot is tried about 220 times for each proposal. An unknown outcome and a worker that stopped keep the claim: better no message than two, and the proposal still waits in the API. Two ticks at once send one message | no fault test; integration: `test_a_definite_failure_is_tried_again_by_the_next_tick`, `test_an_unknown_outcome_is_not_tried_again`, `test_a_worker_that_stops_between_claim_and_send_sends_nothing_twice`, `test_two_ticks_at_once_send_one_message` and `test_until_the_end_of_the_day_after_the_review` in [`tests/integration/modules/notifications/test_proposal_messages.py`](../tests/integration/modules/notifications/test_proposal_messages.py); the number of tries is the plan's simulation (`docs/log/P9.9-brief.md`), no test holds it |
| A proposal decided, expired or stale before its message goes out: in the quiet hours, after an outage, or between two ticks (P9.9) | it is read anew at every tick and is then not sent, and nothing is claimed for it. One decided in the moment between the read and the send arrives with buttons that answer what is true by then | no fault test; integration: `test_what_still_stands_is_announced_and_nothing_else`, `test_quiet_hours_hold_it_until_they_end` and `test_what_is_decided_on_the_web_in_the_quiet_hours_is_never_sent` in [`tests/integration/modules/notifications/test_proposal_messages.py`](../tests/integration/modules/notifications/test_proposal_messages.py), `test_a_press_after_a_decision_on_the_web_changes_nothing` in [`tests/integration/modules/chat/test_proposal_presses.py`](../tests/integration/modules/chat/test_proposal_presses.py) |
| A chat unlinked, or linked to another user, after a tick of the worker has read whom to write to (P9.9) | before every proposal's message and every digest the user's chat is read again: the message goes to the chat that is theirs by then. Who has none gets nothing and nothing stays claimed (outcomes `proposal_unlinked`, `digest_unlinked`), so a chat linked again in time still gets it. **Not caught**: a chat that changes during the waits inside one send, of which there is one, for as long as Telegram asks under a flood limit or a second after an outage. The check-in's question, which holds nothing of the user's, and the coach's timed reminders, which name the day of the program, go to the chat read at the start of their tick | no fault test; integration: `test_a_chat_that_is_not_the_user_s_any_more_gets_nothing_of_theirs`, `test_who_moved_to_another_chat_within_the_tick_gets_it_there` and `test_every_message_asks_anew_whose_chat_it_is` in [`tests/integration/modules/notifications/test_proposal_messages.py`](../tests/integration/modules/notifications/test_proposal_messages.py), `test_a_chat_that_is_not_the_user_s_any_more_gets_no_digest_of_theirs` and `test_a_chat_that_changes_while_the_digest_is_made_is_seen_too` in [`tests/integration/modules/notifications/test_stats_digests.py`](../tests/integration/modules/notifications/test_stats_digests.py) |
| A proposal's button pressed twice, by two people at once, late, or after a decision elsewhere, and an update that Telegram delivers again (P9.9) | the API decides a proposal once and refuses the rest. The bot turns each refusal into what is true by now and takes the buttons off: approved, rejected or expired already, stale, or gone | no fault test; integration, through the real API: `test_the_same_update_twice_decides_once`, `test_the_other_button_afterwards_changes_nothing_and_says_what_is_true`, `test_two_presses_at_once_make_one_version`, `test_yes_and_no_at_once_make_one_decision_and_both_hear_it` and `test_a_late_press_hears_what_became_of_it` in [`tests/integration/modules/chat/test_proposal_presses.py`](../tests/integration/modules/chat/test_proposal_presses.py); unit: `test_every_refusal_says_what_is_true_and_takes_the_buttons_off` in [`tests/unit/modules/chat/test_bot_proposals.py`](../tests/unit/modules/chat/test_bot_proposals.py) |
| A button pressed in a chat that was unlinked, or linked to another user, since its message came (P9.9) | the bot asks the API anew for every press and acts as whoever the chat belongs to then. To that user another's proposal is gone (`404`), and neither user's changes. An unlinked chat gets the link hint as a toast | no fault test; integration: `test_a_button_acts_for_whoever_the_chat_belongs_to_by_now`, `test_a_chat_unlinked_a_moment_ago_decides_nothing` and `test_another_user_s_proposal_answers_as_one_that_is_gone` in [`tests/integration/modules/chat/test_proposal_presses.py`](../tests/integration/modules/chat/test_proposal_presses.py); unit: `test_every_press_asks_anew_whose_chat_it_is` and `test_a_press_in_an_unlinked_chat_gets_the_whole_link_hint_as_a_toast` in [`tests/unit/entrypoints/bot/test_bot_handlers.py`](../tests/unit/entrypoints/bot/test_bot_handlers.py) |
| The API is down, or Telegram does not take an answer, when a proposal's button is pressed (P9.9) | with the API down the user hears so and the buttons stay. The first press may have gone through: a second one then says that it did. Where Telegram takes the toast and not the removal of the buttons, or the other way round, the one does not keep the other away, and a toast that was all there was to say comes as a message. A message that Telegram does not take, to a press or to anything else, is lost and the bot goes on, also under a flood limit that outlasts the client's four tries | no fault test; unit: `test_an_api_that_is_down_keeps_the_buttons`, `test_an_api_that_goes_down_between_the_two_calls_keeps_the_buttons`, `test_a_toast_that_fails_keeps_neither_the_buttons_nor_the_answer`, `test_what_only_a_toast_would_have_said_comes_as_a_message_when_it_fails` and `test_buttons_that_stay_do_not_keep_the_answer_away` in [`tests/unit/modules/chat/test_bot_proposals.py`](../tests/unit/modules/chat/test_bot_proposals.py), `test_a_press_is_answered_when_the_api_cannot_say_whose_chat_it_is` and `test_a_reply_that_telegram_does_not_take_is_lost_and_the_bot_goes_on` in [`tests/unit/entrypoints/bot/test_bot_handlers.py`](../tests/unit/entrypoints/bot/test_bot_handlers.py) |
| An explanation asked for in the chat takes long, fails, is asked for twice, or ends after its chat changed hands, the bot stopped or Telegram refused it (P9.9) | it runs beside the bot's loop, so everybody else is answered meanwhile. A second press, two at once and an update delivered again ask for nothing while a text is under way or was sent; after a failure the next press asks again. A refusal, an API that is not reached and an error that no code expected end in a sentence or a line, never in the end of the process. A chat that is not the user's any more gets nothing. A bot that stops cancels the call and gives the key back; one that is killed leaves it for at most 60 seconds, in which a press hears that it was asked already. A flood limit on somebody else's reply does not end the bot, so it costs no second request. **Not caught**: a press delivered again after a stop within its batch asks once more, and each such stop can cost one more request until the user's daily limit, which the owner does not have (flow 7g, "In the chat", point 6) | no fault test; integration, through the real API with a scripted model: `test_a_double_tap_and_an_update_delivered_again_ask_once`, `test_two_presses_at_once_ask_once`, `test_after_a_failure_the_next_press_asks_again`, `test_each_refusal_of_the_route_has_its_sentence`, `test_nothing_is_sent_to_a_chat_that_is_not_the_user_s_any_more` and `test_a_bot_that_stops_gives_back_what_it_asked_for` in [`tests/integration/modules/chat/test_proposal_explanations.py`](../tests/integration/modules/chat/test_proposal_explanations.py); unit: `test_everybody_else_is_answered_while_a_text_is_under_way`, `test_a_flood_limit_on_another_reply_leaves_the_text_under_way`, `test_an_api_that_is_not_reached_is_said_once`, `test_what_telegram_does_not_take_ends_in_one_line_and_can_be_asked_again` and `test_an_error_nobody_expected_ends_in_a_line_with_its_type_alone` in [`tests/unit/modules/chat/test_bot_explanations.py`](../tests/unit/modules/chat/test_bot_explanations.py) |
| A proposal whose message cannot be made, or a goal that cannot be worked out, beside others (P9.9) | the one is left out with an `error` line (`proposal_message_failed`, `digest_goal_failed`; in the bot a `warning`, `bot_goal_failed`) and the rest goes out: the same user's other proposal, the week without that goal, and the messages of the users after them. The proposal is tried again at the next tick. Any other error while a digest is made still costs its user that digest, whose claim is committed first, and ends the tick: the users after them get theirs at the next one | no fault test; integration: `test_an_error_in_one_message_holds_back_no_other_one` and `test_an_error_before_a_user_s_messages_leaves_the_others_theirs` in [`tests/integration/modules/notifications/test_proposal_messages.py`](../tests/integration/modules/notifications/test_proposal_messages.py), `test_a_goal_that_fails_takes_no_message_away` in [`tests/integration/modules/chat/test_week_messages.py`](../tests/integration/modules/chat/test_week_messages.py); unit: `test_a_goal_the_api_cannot_work_out_does_not_take_the_week_away` in [`tests/unit/entrypoints/bot/test_bot_handlers.py`](../tests/unit/entrypoints/bot/test_bot_handlers.py); none of a digest's other errors |
| A goal whose value does not move (P9.1, found in P9.9) | rounding can leave its line a slope so small that it reaches the target only after the last day a date can name: no projected date then, and every other number as before (flow 7f). The route answered `500` | no fault test; integration: `test_a_lift_that_does_not_move_gets_an_answer_without_a_date` in [`tests/integration/modules/stats/test_goal_progress.py`](../tests/integration/modules/stats/test_goal_progress.py); unit: `test_a_value_that_does_not_move_gets_an_answer_without_a_date` (2,000 made-up series of each kind) and `test_a_small_slope_has_a_date_up_to_the_last_day_of_the_calendar` in [`tests/unit/modules/stats/test_projection.py`](../tests/unit/modules/stats/test_projection.py) |
| The same Health samples sent again: the Shortcut sends its last days at every opening of an app (P9.2) | the sample key is unique per user (`ON CONFLICT DO NOTHING`) and a total changes only when a higher one comes, so a repeat counts as `duplicate` and writes nothing but the two times; of days that moved on by one, only the new day and what has grown since are written. The same lines of another user are rows of their own | no fault test; integration: `test_a_morning_of_every_kind_is_stored_once_as_its_user_s` and `test_a_window_of_three_days_that_moves_by_one` in [`tests/integration/modules/apple_health/test_health_ingest.py`](../tests/integration/modules/apple_health/test_health_ingest.py), `test_the_same_samples_again_insert_nothing` in [`tests/integration/modules/body/test_body_samples.py`](../tests/integration/modules/body/test_body_samples.py) |
| Two requests of one user's Shortcut at once, or a token replaced, removed or deleted with its account while one is under way (P9.2) | each takes the token's row before any other and holds it to its commit, so they take turns instead of deadlocking on the same samples in another order; another user's request does not wait. A request that is being stored is waited for; one that is still arriving when its token ends writes nothing, no time under the new token either, and gets the `401` | no fault test; integration: `test_the_same_lines_in_opposite_order_neither_deadlock_nor_double`, `test_the_token_s_row_is_taken_before_any_other` (the recorded statements), `test_a_request_still_arriving_when_its_token_ends_writes_nothing` and `test_a_change_of_the_token_waits_for_the_request_that_is_being_stored` in [`tests/integration/modules/apple_health/test_health_ingest_at_once.py`](../tests/integration/modules/apple_health/test_health_ingest_at_once.py) |
| A day's total that comes cut in half, or twice with different values (P9.2) | the higher one stays, in whatever order they come, so the oldest day of a Shortcut's "last 3 days" does not lower a day that was sent whole. Different values for one day in one request are all refused (`several_totals`). **Not caught**: a total that was too high, from two devices added up or an entry deleted in Health later, stays, and no route corrects it; and a day of which only a part ever came stays too low | no fault test; integration: `test_the_highest_total_of_a_day_stays_in_whatever_order_they_come` in [`tests/integration/modules/body/test_daily_totals.py`](../tests/integration/modules/body/test_daily_totals.py), `test_a_window_of_three_days_that_moves_by_one` in [`tests/integration/modules/apple_health/test_health_ingest.py`](../tests/integration/modules/apple_health/test_health_ingest.py); unit: `test_different_totals_of_one_day_are_all_refused` in [`tests/unit/modules/apple_health/test_lines.py`](../tests/unit/modules/apple_health/test_lines.py); none of a total that was too high |
| A phone that is locked when its Shortcut runs (P9.2) | it cannot read Health. Reports differ on what the Shortcut does then, an error or nothing, and whether it can send an empty request is open. An empty one is a `200` with `no_samples` and moves `last_request_at` alone; without one the server has no trace. The next run on an unlocked phone sends the days again, as long as they are within its window (14 days for samples and 3 for totals in the guide); an older gap stays | no fault test; integration, of the empty request: `test_a_request_without_samples_is_200_and_brings_no_data` in [`tests/integration/modules/apple_health/test_health_ingest.py`](../tests/integration/modules/apple_health/test_health_ingest.py), `test_which_request_moves_which_time` in [`tests/integration/modules/apple_health/test_health_ingest_refusals.py`](../tests/integration/modules/apple_health/test_health_ingest_refusals.py); none of a phone: owner check 61 in `docs/operations.md` |
| A block of the Shortcut that finds nothing (P9.2) | as one source reports it for iOS 27.2, the whole Shortcut stops there, so what the other blocks have found is not sent either: nothing arrives, every day, and `last_request_at` stands still. The server cannot tell it from a phone that was not used. The guide has the user build a block only for a kind they have values of, and look back 14 days for samples | none: owner check 62 in `docs/operations.md` |
| A health token that is lost, or that somebody else has (P9.2) | it is stored as its SHA-256 and cannot be shown again: a new one takes its place and the old one gets the `401` from that commit on, as after a removal. Whoever has it can write samples for that user, 60 requests an hour, and reads nothing but the counts of what they sent. A new password does not end it. Until the new one is in the Shortcut nothing arrives; what was stored stays | no fault test; integration: `test_a_new_token_stops_the_one_before_and_starts_the_times_anew` and `test_a_removed_token_opens_nothing_and_what_it_brought_stays` in [`tests/integration/modules/apple_health/test_health_token.py`](../tests/integration/modules/apple_health/test_health_token.py), `test_a_health_token_opens_the_ingest_and_no_other_route` and `test_the_ingest_refuses_every_other_credential_with_one_answer` in [`tests/integration/modules/apple_health/test_health_token_scope.py`](../tests/integration/modules/apple_health/test_health_token_scope.py), `test_60_requests_a_clock_hour_and_user` in [`tests/integration/modules/apple_health/test_health_ingest_refusals.py`](../tests/integration/modules/apple_health/test_health_ingest_refusals.py) |
| The database does not take the samples of a request, or goes away while its body arrives (P9.2) | `503`, nothing of the request stored, no sample, no total and no time; an `error` line `health_ingest_failed` with the error's type alone. There is no retry of its own: the next run of the Shortcut sends the same days again. A database that is gone before the token was looked up, or a Redis that is, ends in the `500` of every other route | no fault test; integration: `test_an_error_of_the_database_is_503_and_stores_nothing`, `test_a_database_that_goes_away_while_the_body_arrives_is_503_too` and `test_without_redis_a_request_fails_and_writes_nothing` in [`tests/integration/modules/apple_health/test_health_ingest_refusals.py`](../tests/integration/modules/apple_health/test_health_ingest_refusals.py); none of a database that is gone before |
| An upload of an Apple Health export that breaks off in the middle of a piece: the connection goes, Control-C, a closed window (P9.3) | nothing of that piece counts: the count moves only once the whole piece is on the disk, and a body that ends short is `503 not_stored`; the bytes that it or a crash left beyond the count are written over by the next pieces, and nothing reads the file before the last one is counted. A request that ends late, after its piece was sent again and counted, takes nothing away. The sender asks `GET /v1/health/imports/{id}` for `received` and goes on from there, in a new window with a new token (`POST /v1/me/apple-health/imports/{id}/token`); the upload's 24 hours from the open do not move. The guide's block does it when it is pasted again | no fault test; integration: `test_a_piece_that_breaks_off_counts_nothing_and_the_upload_goes_on`, `test_a_count_that_fails_leaves_bytes_the_next_pieces_write_over`, `test_a_file_sent_in_pieces_arrives_byte_for_byte`, `test_a_request_that_ends_after_its_piece_was_sent_again_takes_nothing_away` and `test_a_piece_counted_while_it_is_sent_again_stays_whole` in [`tests/integration/modules/apple_health/test_health_import_upload.py`](../tests/integration/modules/apple_health/test_health_import_upload.py); unit: `test_a_piece_that_breaks_off_at_any_mib_changes_nothing_before_it` and `test_a_piece_changes_nothing_outside_its_own_bytes` in [`tests/unit/modules/apple_health/test_upload.py`](../tests/unit/modules/apple_health/test_upload.py); through the gateway `make prod-check` (a piece cut off halfway, then sent again) and the smoke test's step `apple health import` (the guide's blocks, the second piece broken off) |
| A piece of an upload sent twice, or at another byte than the server's count (P9.3) | a piece that lies wholly before `received` is answered `200` with the state and changes neither the file nor the count; the last piece sent again queues the read again under the same job id. Any other offset is `409 wrong_offset` with `received`, and nothing counts; so is a piece whose place another sender (a second window) took meanwhile. **Not caught before the read**: two requests with different bytes for one place, which nothing locks against each other, since the sender is one page that sends one file, a piece at a time; where they lie in the health data the read fails, with `damaged_zip` or, when the XML breaks before the CRC-32 at its end is reached, with a fault of the XML, which keeps the samples read before it | no fault test; integration: `test_a_piece_sent_again_changes_nothing`, `test_the_last_piece_sent_again_queues_the_read_again`, `test_a_piece_at_another_byte_is_told_where_the_upload_stands` and `test_a_piece_counted_meanwhile_is_told_where_the_upload_stands` in [`tests/integration/modules/apple_health/test_health_import_upload.py`](../tests/integration/modules/apple_health/test_health_import_upload.py); through the gateway `make prod-check` (one piece twice, one at a wrong offset) |
| The same export imported again, or the same history exported with another offset (P9.3) | a sample keeps its key (kind, second, value, source), whose moment the offset only places, and is inserted or nothing; the day of a total is its local day in the account's time zone, and of two totals of a day the larger stays: the second import inserts and updates nothing, and the data version stays | no fault test; integration: `test_the_same_export_again_inserts_nothing`, `test_the_same_history_at_another_offset_changes_nothing` and `test_of_two_totals_of_a_day_from_exports_the_larger_stays` in [`tests/integration/modules/apple_health/test_health_import_read.py`](../tests/integration/modules/apple_health/test_health_import_read.py) |
| A worker stopped or killed while it reads an export, or a fault of the database or the disk during the read (P9.3) | nothing reaches PostgreSQL before the read has ended, and every write can be repeated (a sample is inserted or nothing, of two totals of a day the larger stays): the next run claims the import again, makes its staging file anew, reads the file from its start, and the rows end as those of one run. A stopped worker's job runs again at the next start, a killed worker's once arq's in-progress marker has expired (1,810 s), and a fault of the database or the disk a minute later by arq's `Retry`. Each run is an attempt, and the fourth claim fails the import (`stopped_too_often`) and removes its file. A run that arq gave up or that Redis lost leaves a heartbeat that stops, and the sweep fails the import after 35 minutes (`worker_stopped`) | [`tests/fault/test_health_import_worker_restart.py`](../tests/fault/test_health_import_worker_restart.py) (real SIGKILL during the read of 500,000 records; arq's marker deleted in place of waiting 1,810 s); integration: `test_a_run_stopped_halfway_and_run_again_writes_what_one_run_writes`, `test_the_claim_after_the_third_fails_the_import` and `test_a_fault_of_the_disk_while_the_import_is_being_read_is_tried_again` in [`tests/integration/modules/apple_health/test_health_import_read.py`](../tests/integration/modules/apple_health/test_health_import_read.py), `test_a_read_whose_heartbeat_stopped_fails_and_its_file_goes` in [`tests/integration/modules/apple_health/test_health_import_sweep.py`](../tests/integration/modules/apple_health/test_health_import_sweep.py) |
| A damaged export: the fault of iOS 16.0 and 16.1, a file that did not arrive whole, a zip whose CRC-32 does not match, a file that is no zip (P9.3) | the import ends `failed` with a fixed code and its text, and its file goes. After a fault of the XML the samples read before it are stored and no total of a day; after any other fault of the file nothing, since a CRC-32 that does not match is known only at the member's end. `counts` says what was stored. The broken DTD of iOS 16.0 and 16.1 is cut away with the rest of the header, so only its doubled attribute fails a file (`damaged_ios16`: update iOS and export again) | no fault test; integration: `test_a_damaged_file_stores_the_samples_before_its_fault_and_no_total` and `test_a_file_that_is_no_zip_fails_and_stores_nothing` in [`tests/integration/modules/apple_health/test_health_import_read.py`](../tests/integration/modules/apple_health/test_health_import_read.py); unit: `test_the_fault_of_ios_16_keeps_the_samples_before_it_and_no_total`, `test_a_fault_that_keeps_no_sample_returns_nothing_but_itself`, `test_a_crc_that_fails_at_the_member_s_end_keeps_none_of_the_samples_read_before` and `test_a_member_refused_for_its_ratio_keeps_none_of_the_samples_read_before` in [`tests/unit/modules/apple_health/test_export_read.py`](../tests/unit/modules/apple_health/test_export_read.py), `test_the_broken_dtd_of_ios_16_is_read_past` and `test_a_doubled_attribute_is_the_fault_of_ios_16_and_keeps_what_came_before` in [`tests/unit/modules/apple_health/test_export_xml.py`](../tests/unit/modules/apple_health/test_export_xml.py), `test_a_member_whose_crc_does_not_match_is_damaged` and `test_a_zip_that_did_not_arrive_whole_is_damaged` in [`tests/unit/modules/apple_health/test_export_zip.py`](../tests/unit/modules/apple_health/test_export_zip.py) |
| A file past a bound: a zip that unpacks to far more than its bytes, a name that climbs out of the folder, a zip of millions of members, one endless attribute or comment, a deep nest, too many sources or samples, too large a file (P9.3) | every bound is counted on what was really read, not on what the zip declares: the member list on `zipfile`'s own read of it (8 MiB, 50,000 members), the XML's bytes and their ratio to the zip's bytes after every MiB, the header (1 MiB), what the parser holds of one token by its own byte index (1 MiB), the depth (32). A name with `..` or a leading `/` is never a candidate, nothing is unpacked, and no name is used as a path. A bound of the file fails the import with its code (`too_many_members`, `xml_too_large`, `ratio`, `no_health_data`, `token_too_long`, `too_deep`); the sources after 1,000 and the samples after 500,000 are left out and counted. A file above `HEALTH_IMPORT_MAX_BYTES` is refused at the open, a piece above 8 MiB or past the opened size at once (`413`). The memory of a read does not grow with the file | no fault test; unit: [`tests/unit/modules/apple_health/test_export_bounds.py`](../tests/unit/modules/apple_health/test_export_bounds.py) (each bound, and each moved by one), `test_no_other_member_is_a_candidate`, `test_a_zip_of_too_many_members_is_refused_before_zipfile_lists_them` and `test_a_member_list_of_more_than_8_mib_is_refused` in [`tests/unit/modules/apple_health/test_export_zip.py`](../tests/unit/modules/apple_health/test_export_zip.py), `test_100k_records_are_read_under_a_bound_that_does_not_grow_with_the_file` in [`tests/unit/modules/apple_health/test_export_memory.py`](../tests/unit/modules/apple_health/test_export_memory.py) (Linux only); integration: `test_a_file_is_taken_up_to_its_bound` in [`tests/integration/modules/apple_health/test_health_import_open.py`](../tests/integration/modules/apple_health/test_health_import_open.py), `test_a_piece_too_large_or_past_the_size_is_refused` in [`tests/integration/modules/apple_health/test_health_import_upload.py`](../tests/integration/modules/apple_health/test_health_import_upload.py) |
| An account deleted, or an import cancelled, while its file is uploaded or read (P9.3) | the deletion cancels the user's imports that have not ended in its own transaction, after the token's row and the user's row, and removes their files after its commit; a cancel does the same under the import's row. A read in progress sees it at its next heartbeat (2 s) and stops within a MiB; a batch that comes after it finds the user's row marked deleted or the import ended and writes nothing, and the purge's `DELETE` waits for a batch that holds the user's row. A piece that is still arriving gets the `401` at its count and counts nothing. The purge removes the files of every import of the user before the rows | no fault test; integration: `test_an_import_ended_during_the_read_stops_it_at_the_next_heartbeat` (a cancel and the deletion), `test_a_batch_of_an_account_marked_deleted_writes_nothing` and `test_nothing_is_written_after_an_import_ends_between_two_batches` in [`tests/integration/modules/apple_health/test_health_import_locks.py`](../tests/integration/modules/apple_health/test_health_import_locks.py), `test_the_deletion_of_the_account_ends_its_imports_and_their_files`, `test_a_cancel_ends_the_import_and_its_file_and_leaves_the_others` and `test_the_purge_removes_the_files_of_every_import_of_the_user` in [`tests/integration/modules/apple_health/test_health_import_files.py`](../tests/integration/modules/apple_health/test_health_import_files.py), `test_a_piece_of_an_import_that_ends_while_it_is_written_is_refused` in [`tests/integration/modules/apple_health/test_health_import_upload.py`](../tests/integration/modules/apple_health/test_health_import_upload.py) |
| The disk of the imports fills (P9.3) | an open needs room for the whole file and 256 MiB beside it, and the files of every import that has not ended stay under `HEALTH_IMPORT_TOTAL_BYTES` together; else `503 no_room` with `Retry-After: 3600`. A piece needs room for itself and 256 MiB; a write that fails all the same (`ENOSPC`) counts nothing and is `503 no_room`, and the upload goes on later from the server's count. The staging file of a read comes on top of the upload: a read that cannot write it is tried again a minute later, as any fault of the disk, within the three reads of a file. The stack alert `health_import_disk_low` fires while the folder's disk has less free space than `HEALTH_IMPORT_TOTAL_BYTES` | no fault test; integration: `test_an_open_keeps_256_mib_of_the_disk_free` and `test_the_files_of_every_user_share_a_bound` in [`tests/integration/modules/apple_health/test_health_import_open.py`](../tests/integration/modules/apple_health/test_health_import_open.py), `test_a_piece_keeps_256_mib_of_the_disk_free` and `test_a_write_that_fails_counts_nothing_and_the_upload_goes_on` in [`tests/integration/modules/apple_health/test_health_import_upload.py`](../tests/integration/modules/apple_health/test_health_import_upload.py), `test_a_fault_of_the_disk_while_the_import_is_being_read_is_tried_again` in [`tests/integration/modules/apple_health/test_health_import_read.py`](../tests/integration/modules/apple_health/test_health_import_read.py); unit: `test_a_disk_that_fills_or_fails_changes_nothing_before_the_piece` in [`tests/unit/modules/apple_health/test_upload.py`](../tests/unit/modules/apple_health/test_upload.py), `test_the_disk_of_the_imports_is_low_below_the_bound_of_all_files` in [`tests/unit/modules/notifications/test_stack_alerts.py`](../tests/unit/modules/notifications/test_stack_alerts.py) |
| The Shortcut sends while an import writes the same samples (P9.3) | both take the user's row (`FOR NO KEY UPDATE`) before they write a sample or a total: the ingest after its token's row, every batch of the import first and then the import's row. So they take turns, one batch of at most 1,000 rows at a time, and never deadlock on the same samples in another order; the order token, user, import is the deletion's too, so none of them waits for another in a circle. A sample that came both ways with the same key is one row; whether the Shortcut and the file give the same key is open (owner check 74) | no fault test; integration: `test_an_ingest_and_a_batch_with_the_same_samples_take_turns` (25 rounds with a random start, under a bound of time) and `test_a_batch_takes_the_user_s_row_then_the_import_s_then_writes` (the recorded statements) in [`tests/integration/modules/apple_health/test_health_import_locks.py`](../tests/integration/modules/apple_health/test_health_import_locks.py), `test_the_token_s_row_is_taken_before_any_other` in [`tests/integration/modules/apple_health/test_health_ingest_at_once.py`](../tests/integration/modules/apple_health/test_health_ingest_at_once.py) |
