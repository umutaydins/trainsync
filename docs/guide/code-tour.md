# Code tour

Where each part of trainsync is in the code, as the code stands. It is brought up to date at every
checkpoint (`docs/conventions/agent-workflow.md`, "Checkpoints").

- Describes: commit `f0af9c9` on `adaptive-programs` (the checkpoint of the adaptive programs, 2026-12-23).
- Written by: the technical writer, from the code, in a fresh session.
- The design, with the reasons behind it, is in [architecture.md](../architecture.md), its pictures in
  [diagrams.md](../diagrams.md), and each choice in a decision record in [decisions/](../decisions/).
  This tour does not repeat them. It says which file to open.

Paths below are from the repository root. `src/trainsync/` is left out where a path starts with
`core/`, `integrations/`, `modules/`, `entrypoints/` or `ops/`.

## The repository at a glance

| Folder | What is in it |
| --- | --- |
| `src/trainsync/` | The Python service: one package, four layers (next section). |
| `migrations/` | Alembic: `env.py` and one file per revision in `versions/`, `0001` to `0032`. |
| `tests/` | `unit/` and `integration/` mirror `src/trainsync/`; `fault/` holds end-to-end failure scenarios; `fixtures/` and `support/` hold shared data and helpers. |
| `web/` | The Next.js web app, the only browser client. Its code is in `web/src/`, its unit tests in `web/tests/`, its browser tests in `web/e2e/`. |
| `fake_strava/`, `fake_hevy/` | Two small FastAPI apps that imitate the Strava API and the Hevy API, for the local stack and the tests. |
| `deploy/` | The gateway (Caddy) config, the backup image, the macOS launchd files and `prod-check.env`. |
| `scripts/` | Owner tools and checks: `deploy.sh`, `mac-prod.sh`, `invite.py`, `owner.py`, `prod_check.py`, `demo_check.py`, `public_check.py`, `web_e2e.sh`, `verify_linux.sh`, `export_openapi.py` and others. |
| `loadtest/` | `locustfile.py`, run by `scripts/loadtest.sh`. |
| `config/` | `messages.local.example.yaml`; the real file is git-ignored. |
| `docs/` | Architecture, diagrams, decision records, phases, task specs, conventions, templates, task logs, research, this guide, operations. |

The compose files at the root start the stacks: `docker-compose.yml` (local, with both fakes),
`compose.prod.yml` (production on the Mac) and `compose.demo.yml` (the public demo). `Makefile` holds
the commands; `make help` lists them.

## Processes and where each one starts

A process is a program that runs on its own. Each one has a thin entry point under `entrypoints/`
that wires the modules together and holds no business rule (ADR 0033).

| Process | Started by | Entry point |
| --- | --- | --- |
| API (FastAPI, the HTTP server) | `uvicorn trainsync.entrypoints.api.app:create_app --factory` | `entrypoints/api/app.py`: `create_app` builds the app, its lifespan makes the shared database engine, Redis, the one `httpx.AsyncClient`, the Strava client, the Hevy client (`build_hevy_client`) and the language model's client (`app.state.llm`), adds the middleware (`entrypoints/api/middleware.py`, with `ImportUploadCors` for the uploads of an Apple Health export) and includes every router. |
| Worker (arq, the background job runner) | `arq trainsync.entrypoints.worker.settings.WorkerSettings` | `entrypoints/worker/settings.py`: `startup` builds the shared resources and the context objects each family of jobs reads; `WorkerSettings.functions` lists every job and `WorkerSettings.cron_jobs` every cron entry. |
| Telegram bot | `python -m trainsync.entrypoints.bot` | `entrypoints/bot/main.py`, with `polling.py`, `dispatcher.py` and `commands.py`. It calls the API, never the database. |
| Demo seed and reset | `python -m trainsync.entrypoints.demo reset`; the demo worker | `entrypoints/demo/seed.py` builds a synthetic dataset. `store.py`, `reset`, wipes the database, writes the dataset and then lets the rules of the weekly reviews write the proposals for the last Sunday that is over (`_propose`), all in one transaction. `worker.py` holds the nightly reset cron. |
| Owner command line | `python -m trainsync.entrypoints.cli` | `entrypoints/cli/__main__.py`: `invite create|list|revoke`, `owner set-password|reset-link`. |
| Migrations | the one-shot `migrate` service: `alembic upgrade head` | `migrations/env.py` |
| Web app (Next.js) | `pnpm dev`, or the `web` service | `web/src/app/` (routes) |
| Backups | the `backup` service of `compose.prod.yml` | `ops/backup_cli.py`, standard library only |

## The four layers

The Python code has four layers, and an import may only point down:
`entrypoints → modules → integrations → core`. Inside `modules/` the packages are layered too. The
contracts are in `pyproject.toml` under `[tool.importlinter]`, and `make lint` fails on an import
they do not allow (ADR 0033). Modules on one line of the picture below may not import each other.
Any module may import any other module's `models.py`, which holds its tables
(`ignore_imports = ["trainsync.modules.** -> trainsync.modules.*.models"]`).

```mermaid
flowchart TB
  entrypoints["entrypoints/: api, worker, bot, demo, cli (independent of each other)"]
  subgraph modules["modules/, top to bottom as in pyproject.toml"]
    direction TB
    notifications --> chat --> proposals --> stats --> usersAdmin["users | admin"]
    usersAdmin --> middle["coach | checkin | nutrition | sync | hevy | apple_health"]
    middle --> training --> body --> activities --> strava --> auth
  end
  integrations["integrations/: strava, hevy, resilience, telegram, anthropic, openfoodfacts"]
  core["core/: settings, db, orm, logging, metrics, crypto, clock, errors, deps, jobs, http, redis, security"]
  entrypoints --> modules
  modules --> integrations
  integrations --> core
  ops["ops/: standard library only (the backup image)"]
```

A module that needs work from a module above it queues that module's worker job by its name
(`core/jobs.py`). Two examples: `modules/training/routes/workout_common.py`, `queue_routine_push`,
queues `hevy_push_routines`; and `modules/sync/context.py` hands `core/jobs.enqueue_hevy_activity_match`
to the Strava sync, which queues `hevy_match_activities`.

## core/

Technical plumbing, no domain code.

| File | Holds |
| --- | --- |
| `core/settings.py` | `Settings`: every setting, read from the environment by pydantic-settings, with its default and its limits (the `hevy_*` group starts at line 101, `proposals_llm_*` at 410, `health_import_*` at 423). |
| `core/db.py`, `core/orm.py` | The async SQLAlchemy engine and session factory; the declarative `Base` with its naming convention and column helpers (`utc_timestamp`, `check_in`). |
| `core/deps.py` | FastAPI dependencies that hand a route the resources the lifespan made (`SessionmakerDep`, `CipherDep`, `JobQueueDep`, `ClockDep`, `SettingsDep`). |
| `core/jobs.py` | `JobQueue`, the one way to queue a worker job, and the job id of each job (`hevy_backfill_job_id` and the rest). A job id makes a repeated enqueue a no-op while that job is queued or running. |
| `core/http.py` | The one shared `httpx.AsyncClient` of a process. |
| `core/crypto.py` | `TokenCipher` (Fernet, several keys for rotation): it encrypts Strava tokens and Hevy API keys. |
| `core/security.py` | argon2id password hashing, random tokens and their SHA-256 (`new_token`, `token_hash`). |
| `core/logging.py`, `core/metrics.py` | structlog set-up with redaction; every Prometheus metric, the `hevy_*` ones from line 30, the `health_import_*` ones from line 110. |
| `core/clock.py` | `Clock` and `Sleep`: time is injected, so tests never wait. |
| `core/errors.py` | The documented error answers of the API document. |
| `core/redis.py`, `core/state.py`, `core/localtime.py`, `core/plate_inventory.py` | The Redis client, signed OAuth `state`, the owner's local day, the plate setting. |

## integrations/

Outbound clients only. Nothing here imports `modules/` (`integrations/__init__.py` says so, and the
layer contract checks it).

| Folder | Holds |
| --- | --- |
| `integrations/strava/` | `client.py`, the only code that calls Strava; its rate limiter and budget (`ratelimit.py`, `budget.py`), errors, models, and the Strava profile of the shared breaker (`breaker.py`, `breaker_status.py`). |
| `integrations/hevy/` | `client.py`, the only code that calls Hevy (`HevyClient`, `build_hevy_client`); `budget.py`, the 5-minute request budget all users share; `models.py`, Hevy's JSON as pydantic models; `errors.py`; `telemetry.py`, the `hevy_call` log line and its metrics. |
| `integrations/resilience/` | The retry policy (`retry.py`), the circuit breaker class (`breaker.py`) and its state in Redis (`breaker_status.py`), shared by Strava and Hevy. |
| `integrations/telegram/` | The Bot API client and the Telegram notifier. |
| `integrations/anthropic/` | Claude's Messages API. For the bot's questions: the call (`planner.py`) and the assistant's tools (`tools.py`). For a draft or an explanation of a proposal: one request with a structured answer (`structured.py`, `LanguageModel.ask`), the form of a draft (`draft_schema.py`) and the daily limit per user (`quota.py`). |
| `integrations/openfoodfacts/` | The product lookup client. |

## modules/

One package per domain. Most have `models.py` (tables), `repository.py` (reads and writes, scoped to
one user), `router.py` (HTTP routes), `schemas.py` (request and answer models) and, where there is
background work, `tasks.py` or a file per job. `modules/models.py` imports every `models.py`, so
`Base.metadata` holds every table.

| Module | Routes | Where to start reading |
| --- | --- | --- |
| `auth/` | `/v1/auth` | `dependencies.py` (`CurrentUser`: a session token, an API key, or the bot's service key with `X-Acting-User`), `service.py`, `repository.py` |
| `strava/` | `/v1/me/strava`, `/auth/strava/*` | `router.py`, `tokens.py` (`TokenManager`), `token_repository.py` |
| `activities/` | `/v1/activities` | `repository.py` (upserts), `reads.py`; `models.py` holds `STRENGTH_SPORT_TYPES` |
| `body/` | `/v1/body` | its own section below |
| `training/` | `/v1/training` | `routes/` (one file per resource), `repository/` (`workouts.py`, `programs.py`), `progression.py`, `engine_weights.py` (a start weight that a review changed is the next session's weight), `workout_detail.py`, `program_snapshot.py`, `program_diff.py` |
| `sync/` | `/v1/sync/status`, `/webhooks/strava` | `backfill.py`, `incremental.py`, `webhooks.py` (`process_webhook_event`), `webhook_retry.py`, `router.py` (the status answer, with its `hevy` block) |
| `hevy/` | `/v1/me/hevy`, `/webhooks/hevy` | its own section below |
| `apple_health/` | `/v1/me/apple-health`, `/v1/health/ingest`, `/v1/me/apple-health/imports`, `/v1/health/imports` | its own section below |
| `checkin/` | `/v1/checkins` | `repository.py`, `streaks.py` |
| `nutrition/` | `/v1/nutrition` | `routes/`, `energy.py` (the balance of a day, from the profile and the activities), `expenditure.py` (`estimate`: what a user burns, from the food log and the weights; pure), `tdee.py` (`read_expenditure`, behind `GET /v1/nutrition/tdee`), `summary.py` |
| `coach/` | none | `voice.py`, `guardrails.py`, `packs/` (the message packs, tr and en) |
| `users/` | `/v1/me` | `router.py`, `export.py`, `lifecycle.py` (deletion and the `purge_user` job; both also end the user's Apple Health imports) |
| `admin/` | `/v1/admin` | `router.py` (owner only) |
| `stats/` | `/v1/stats`, `/v1/goals` | `service.py`, `cache.py`, `consistency.py`; goals: `goal_router.py`, `goals.py` (`GoalRepository`), `projection.py` (`project`: how far, and when at this pace) |
| `proposals/` | `/v1/proposals` | its own section below |
| `chat/` | `/v1/me/telegram`, `/v1/telegram/chats` | `read_api.py` (the bot's API client), `assistant.py`, `weekly.py` (`weekly_message`: the week, for `/progress` and for Monday), `proposal_messages.py` (a proposal as a message with buttons), `proposals.py` (`ProposalFeature.press`: what a button does) |
| `notifications/` | none (worker only) | `tasks.py` (new activity), `hevy_summary.py`, `checkin.py`, `coach.py`, `digest.py` (the week on Monday, the month on the 1st), `proposals.py` (`proposal_tick`: sends each new proposal once), `alerts.py` with `alert_conditions.py` |

## The Hevy integration in the code

Hevy (ADR 0040) came with the first part of Phase 9. Its design is flows 1b to 1g of
[architecture.md](../architecture.md#flows) and diagrams 5b and 36 to 40. It is off unless
`HEVY_ENABLED` is true (`core/settings.py`): then every route answers 404
(`modules/hevy/router.py`, `require_hevy_enabled`), `HevyAccess` refuses every call, and the
four Hevy crons queue nothing.

### How a call reaches Hevy

```mermaid
flowchart TB
  route["PUT /v1/me/hevy (modules/hevy/router.py, connect)"]
  job["a Hevy job (modules/hevy/tasks.py)"]
  access["HevyAccess.call (modules/hevy/access.py): Hevy on? connection active? key decrypted"]
  client["HevyClient (integrations/hevy/client.py)"]
  budget["HevyBudget.allow (integrations/hevy/budget.py): shared 5-minute budget in Redis"]
  breaker["CircuitBreaker.guard (integrations/resilience/breaker.py)"]
  send["HevyClient._send: api-key header, explicit timeouts, retries"]
  hevy["Hevy API, or fake_hevy in the local stack and the tests"]
  route --> client
  job --> access --> client
  client --> budget --> breaker --> send --> hevy
```

- Only `PUT /v1/me/hevy` calls the client directly, to check a key that is not stored yet. Every job
  goes through `HevyAccess.call`, which reads and decrypts the user's key for that one request and
  marks the connection `invalid` when Hevy answers 401 (`HevyPausedError`).
- `HevyClient` takes the key as a `SecretStr` on every call and keeps none. Its errors are in
  `integrations/hevy/errors.py`; a job decides what each means (`modules/hevy/tasks.py`, `_defer`).

### Files of `modules/hevy/`

| Part | Files |
| --- | --- |
| Tables | `models.py`: `HevyConnection`, `HevyApiKey`, `HevyExerciseLink` (with `LinkOrigin`), `HevyWorkout` (with `SkipReason`), `HevyRoutine` |
| Routes | `router.py` (`/v1/me/hevy`: connect, read, switch the push, disconnect, the webhook secret, the exercise links), `webhook_router.py` (`POST /webhooks/hevy`), `schemas.py`, `dependencies.py` |
| Calls | `access.py` (`HevyAccess`, `HevyPausedError`) |
| Repositories | `repository.py` (the connection and its key; `lock_live`, `finish_disconnect`), `link_repository.py` (links; `template_for`, `resolve`), `workout_repository.py` (raw copies), `routine_repository.py` (the routine mapping) |
| Exercise links | `templates.py` (read and store the template list), `builtin_map.py` with `builtin_map.json` (Hevy's built-in templates mapped to built-in exercises), `mapping.py` (muscles and equipment, both ways) |
| Workout import | `projection.py` (pure: a Hevy workout to a workout and sets), `apply.py` (one event in one transaction; `apply_updated`, `apply_deleted`, `apply_events`, `link_day`), `backfill.py` (first import), `incremental.py` (incremental sync), `reproject.py` |
| Webhook | `webhook_secret.py`, `webhook_router.py` (intake), `webhook.py` (`handle_webhook_event`, the worker side), `summary.py` (which new workouts get a summary), `match.py` (the Strava twin) |
| Body measurements | `body.py` (`read_body`, `day_values`, `store_body`) |
| Routine push | `routines.py` (pure: a day as a routine and its hash), `pacing.py` (pure: Hevy's per-account limits), `routine_push.py` (`run_push`, `queue_push`) |
| Jobs | `tasks.py`: every Hevy job and cron, and `HevyDeps`, what the worker hands them |

### Where Hevy reaches other modules

| Module | What it does for Hevy |
| --- | --- |
| `training/` | `models.py`: `WorkoutSource` (`app` or `hevy`). `repository/workouts.py`: `lock_imported`, `update_imported`, `replace_imported_sets`, `delete_imported`, `delete_from`, `link_program_day`. `repository/programs.py`: `hold_shared`. `routes/workout_common.py`: `get_writable_or_404` (a Hevy workout answers `409 managed_by_hevy`) and `queue_routine_push`. |
| `body/` | `models.py`: `MeasurementSource.HEVY`. `daily.py`: `hevy` ranks last. `keys.py`: `hevy_day_key`. `repository.py`: `replace_hevy_days`, `delete_source`. |
| `sync/` | `models.py`: `WebhookSource.HEVY`. `webhooks.py`: an event whose `source` is not Strava goes to the handler the worker injected (`WebhookDeps.handlers`). `context.py`: the callback that queues the Strava match. `router.py`: the `hevy` block of `GET /v1/sync/status`. |
| `notifications/` | `hevy_summary.py`: `notify_hevy_workout`. `tasks.py`: a Strava activity that a Hevy workout stands for is not announced. |
| `stats/` | `consistency.py`: an activity that any workout links to counts once, as that workout. |
| `users/` | `lifecycle.py`: account deletion runs `start_disconnect`. `export.py`: `hevy_api_keys` is in `SECRET_TABLES` and never exported. |
| `entrypoints/worker/settings.py` | Builds the Hevy client, `HevyAccess` and `HevyDeps`, registers the Hevy jobs and crons, and injects `handle_webhook_event` for `WebhookSource.HEVY`. |
| `entrypoints/demo/seed.py` | The workouts of the demo program's "Upper B" and "Lower B" days have `source` `hevy` (`HEVY_DAYS`), with no connection or key. |

## Apple Health in the code

`modules/apple_health/` takes a user's Apple Health data in two ways (ADR 0049, ADR 0050; flows 1h and 1i of
[architecture.md](../architecture.md#flows)). Its `__init__.py` holds a map of the package. Both ways write into
the tables of `modules/body/`.

### The Shortcut

An iPhone Shortcut sends lines of text, such as `weight | 80,0 | kg | <date> | <source>`.

| Step | Where |
| --- | --- |
| The user makes a token. It is shown once, and only its SHA-256 is stored. | `router.py`, `repository.py` (`HealthTokenRepository`) |
| `POST /v1/health/ingest` checks that token, which opens no other route. | `ingest_router.py`, `_identified` |
| At most 60 requests an hour per user. | `limits.py` |
| The body and its lines are read. A line that cannot be used is reported by a code, and the others count. | `ingest_router.py` (`_body`, `_lines`), `lines.py`, `kinds.py` (names and units), `amounts.py` (numbers) |
| The samples, the totals of days and the time of the request are stored in one transaction. | `ingest_router.py`, `_store` |

### The import of an export

The file can be up to 1 GiB, so it does not go through the web's server. The browser sends it in pieces straight to
the API, and the worker reads it.

```mermaid
flowchart TB
  open["POST /v1/me/apple-health/imports (import_router.py): size, one open import, free disk"]
  piece["PUT /v1/health/imports/{id}/pieces/{offset} (upload_router.py), under the import's own token"]
  file["upload.zip in HEALTH_IMPORT_DIR (upload.py): a volume that API and worker share"]
  job["health_import_read (tasks.py), run_read (import_job.py)"]
  read["a thread reads the zip and its XML as a stream (export_read.py, export_zip.py, export_xml.py)"]
  staging["staging.sqlite (staging.py): the samples, and the totals of days"]
  tables["body_measurements and daily_totals, in batches of 1,000 (write_batch)"]
  sweep["health_import_sweep (import_sweep.py), every ten minutes"]
  open --> piece --> file
  piece -- "the last piece queues the read" --> job
  job --> read --> staging --> tables
  file --> read
  sweep -. "ends what ran out or stopped, removes files" .-> file
```

- `import_repository.py` holds every change of an import's state; the states and fault codes are in `models.py`
  (`ImportState`, `ImportFault`).
- `import_job.py`, `claim` in the repository: a file is read at most three times. A heartbeat tells the sweep that the
  read is alive.
- Totals of days are written only when the file was read to its end (`_write`).
- `refusals.py` and `import_schemas.py` hold how the routes refuse, and the texts.

## Body data in the code

`modules/body/` keeps every measurement, whoever sent it: typed, Hevy, the Shortcut or an export.

| File | Holds |
| --- | --- |
| `models.py` | `BodyMeasurement` (one row per sample or day) and `DailyTotal` (one value per day, kind and source: steps, active energy) |
| `keys.py` | The three dedup keys. They make a sample that comes twice one row. |
| `daily.py` | Which value counts on a local day: `SOURCE_RANK` puts Hevy last and all others equal, and of equals the latest wins. |
| `totals.py` | `DailyTotalRepository`: a higher total takes the place of a lower one; read back, the highest source of the day counts. |
| `trend.py` | `ema`, the trend weight, and `change`, how it moved. |
| `lean_mass.py` | `lean_masses`: measured, or worked out from a weight and a body fat value taken within five minutes. |
| `router.py` | `/v1/body`: measurements, `trend`, `daily-totals`. `trend_of` also serves the worker's weekly message. |

## The weekly review in the code

`modules/proposals/` proposes changes, and changes nothing unless the user says yes (ADR 0045 to ADR 0047; flows 7g to
7i). The one exception is a minor change, for a user who switched that on (`minor.py`). One table, `proposals`
(`models.py`), holds both kinds: `program` and `nutrition`.

| Part | Files |
| --- | --- |
| Jobs | `tasks.py`: the hourly cron `schedule_program_reviews`, the jobs `review_program` and `review_nutrition` |
| The review of a program | `review.py` (`due`, `run_review`), `inputs.py` (`read_review`: what the rules see), `rules/` (`evaluate`; pure), `build.py` (what fired, as typed changes with reasons), `changes.py`, `apply.py` |
| The rules | `rules/adherence.py` (too few days trained), `rules/goals.py` (another template, less volume), `rules/exercises.py` (deload and its end, a stalled lift, more weight), `rules/volume.py` (weekly sets per muscle), `rules/past.py` (what the user answered before) |
| The review of the targets | `nutrition/review.py` (`run_target_review`), `nutrition/inputs.py` (`read_targets`, or what is missing), `nutrition/targets.py` (`propose`: the limits first; pure), `nutrition/explanation.py` (a fixed text, no model) |
| The user's answer | `router.py` (list, one, approve, reject), `approval.py` (a program change becomes a new version; a target goes into `nutrition_profile`; a proposal that no longer fits is `proposal_stale`) |
| The language model, off unless `PROPOSALS_LLM_ENABLED` | `llm/router.py` (draft, explanation), `llm/draft.py` with `llm/bounds.py` (`judge`: the rules decide what a draft may change), `llm/explain.py` with `llm/numbers.py` (a text with a number that was not sent is refused), `llm/facts.py` and `llm/explanation_facts.py` (all that is sent), `llm/prompt.py` |

How it reaches a user in Telegram: the review queues no message. `modules/notifications/proposals.py`,
`proposal_tick`, looks every five minutes for proposals not announced yet, and claims each one before it sends it.
`modules/chat/proposal_messages.py` writes the message. A press on a button comes to the bot, and
`modules/chat/proposals.py` calls the same API routes as the web.

## The web app

`web/src/` is a Next.js app (App Router). Its folders and the import rules between them are in
[architecture.md, "Web app"](../architecture.md#web-app).

| Where | What |
| --- | --- |
| `web/src/app/` | Routes only. Signed-in pages are under `app/(app)/`; `app/api/ts/[...path]/route.ts` is the BFF (the server-side proxy the browser calls). |
| `web/src/lib/upstream.ts` | `RULES`, the list of API paths and methods the BFF forwards, and `upstreamRequest`, the one place that adds the user's `Authorization: Bearer` token. |
| `web/src/lib/api.ts`, `bff-get.ts`, `mutate.ts` | Reads for server components; reads and writes from the browser through the BFF. One thing does not take this way: the pieces of an Apple Health export go from the browser straight to the API (`web/src/features/health/upload/transport.ts`). |
| `web/src/features/<domain>/` | Components, loaders and types of one domain. `features/hevy/`: the connection card (`components/hevy-card.tsx`, with `connect-form.tsx`, `push-switch.tsx`, `webhook-block.tsx`), the links list (`components/links-list.tsx`), the badge and the skipped sets, `state.ts` (`connectionState`) and `errors.ts`. |
| `web/src/features/health/` | `/me/health`: the token (`components/token-block.tsx`) and the import (`components/import-block.tsx`, `use-import-upload.ts`). `upload/` sends the file: `sender.ts` (pieces and retries), `lock.ts` (one sending tab per import), `secret.ts` (the import's token, kept in memory only). |
| `web/src/features/proposals/` | `/proposals`: `components/inbox.tsx`, `components/proposal-card.tsx` with its checkboxes (`selection.ts`), and `components/review-card.tsx`, the "Weekly review" card of `/progress`. |
| `web/src/features/progress/` | `/progress` (`load.ts`, `components/progress-view.tsx`, `components/hub-blocks.tsx`) and `/progress/goals` (`goals.ts`, `components/goals-manager.tsx`). |
| `web/src/features/training/components/program-history.tsx`, `web/src/features/nutrition/components/targets-card.tsx` | A program's version history; the targets with the estimate and a waiting proposal. |
| `web/src/i18n/messages/{en,tr}/` | Every text a user reads, one file per namespace (`hevy.json`, `health.json` and `proposals.json` among them). |
| `web/eslint.config.mjs` | The web's import boundaries, checked by `make web-verify`. |

### One request from the browser to the database

How a signed-in page reads data, for any route the BFF allows. The Hevy card's `GET /v1/me/hevy`
takes this path.

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant W as Web server (Next.js)
    participant A as API (FastAPI)
    participant DB as PostgreSQL
    B->>W: GET /api/ts/v1/me/hevy with the session cookie
    W->>W: app/api/ts/[...path]/route.ts: allowedMethods (lib/upstream.ts RULES), open the sealed cookie
    W->>A: upstreamRequest: GET /v1/me/hevy, Authorization: Bearer token
    A->>A: entrypoints/api/middleware.py: RequestIdMiddleware, MetricsMiddleware (DemoReadOnlyMiddleware in the demo)
    A->>A: modules/hevy/router.py: require_hevy_enabled, then CurrentUser (modules/auth/dependencies.py)
    A->>DB: HevyConnectionRepository(session, user_id).get(), link and routine counts
    DB-->>A: rows of this user only
    A-->>W: 200 HevyConnectionOut, or 404 hevy_not_connected
    W-->>B: the same status and body
```

A server component reads the same path without the browser: `features/hevy/api.ts` calls
`getJson` in `lib/api.ts`, which goes through `upstreamGet` and so `upstreamRequest` too, with the
same `RULES`.

## Tests

| Kind | Where | Runs in |
| --- | --- | --- |
| Unit | `tests/unit/`, mirroring `src/trainsync/` (also `tests/unit/fake_hevy/`, `tests/unit/scripts/`) | `make test-unit` |
| Integration | `tests/integration/`, the same mirror, against PostgreSQL and Redis in test containers, and `fake_strava` or `fake_hevy` in process; `tests/integration/migrations/` checks each migration | `make test-integration` |
| Fault | `tests/fault/`: Strava and Hevy failure scenarios with a real worker (`test_hevy_*.py` for Hevy, `test_health_import_worker_restart.py` for the import) | `make test-fault` |
| Web unit | `web/tests/` (Vitest), `hevy-*`, `health-*`, `proposals*`, `goals*` and `progress-*` for Phase 9 | `make web-verify` |
| Web e2e | `web/e2e/` (Playwright against the compose stack), `hevy`, `health-import`, `progress-hub` and `proposals` specs for Phase 9 | `make web-e2e` |

`make verify` is lint, mypy, unit, integration and coverage. On Windows it runs as
`make verify-linux` (`scripts/verify_linux.sh`), in a Linux container.

## Migrations

Each file in `migrations/versions/` says in its docstring what it adds and what its `downgrade()`
loses. The tables they build are listed with their columns in
[architecture.md, "Data model"](../architecture.md#data-model). The Phase 9 revisions:

| Revision | Adds |
| --- | --- |
| `0020_hevy_connections.py` | `hevy_connections`, `hevy_api_keys` |
| `0021_hevy_exercise_links.py` | `hevy_exercise_links` |
| `0022_hevy_workouts.py` | `workouts.source`, `hevy_workouts` |
| `0023_hevy_webhook.py` | `webhook_events.source`, the `hevy_workout` claim kind of `notifications` |
| `0024_body_measurements.py` | `body_measurements` (replaces `body_metrics`), `goals` |
| `0025_hevy_body_measurements.py` | the `hevy` source of `body_measurements`, `hevy_connections.body_synced_at` |
| `0026_program_versions.py` | `program_versions`, `programs.current_version`, `workouts.program_version_id` |
| `0027_hevy_routines.py` | `hevy_routines`, `hevy_connections.routines_created` and `routine_writes`, the `pushed` link origin |
| `0028_proposals.py` | `proposals`, `user_settings.auto_apply_minor` |
| `0029_nutrition_proposals.py` | nutrition proposals: one that waits per user, never applied without the user |
| `0030_proposal_messages.py` | the `proposal` claim kind of `notifications` |
| `0031_apple_health.py` | `health_ingest_tokens`, `daily_totals` |
| `0032_health_imports.py` | `health_imports` |

## If you want to change …

| … | open first |
| --- | --- |
| a setting | `core/settings.py`, then the compose files and `.env*.example` that pass it |
| what the API answers | the module's `router.py` and `schemas.py`; then `scripts/export_openapi.py` and the web's generated `web/src/lib/api-types.ts` |
| a table | the module's `models.py` and a new file in `migrations/versions/` |
| a worker job or a cron | the module's `tasks.py` (or its job file), `core/jobs.py`, `entrypoints/worker/settings.py` |
| a call to Strava or Hevy | `integrations/strava/client.py` or `integrations/hevy/client.py` |
| a screen | `web/src/app/` for the route, `web/src/features/<domain>/` for its parts, `web/src/i18n/messages/` for its text |
| what the web may call | `web/src/lib/upstream.ts`, `RULES` |
| a bot command | `modules/chat/` and `entrypoints/bot/commands.py` |
| what a weekly review proposes | `modules/proposals/rules/` for a program, `modules/proposals/nutrition/targets.py` for calories and protein |
| what trainsync reads from Apple Health | `modules/apple_health/kinds.py`, for the Shortcut and the export |
| which measurement counts on a day | `modules/body/daily.py`, `SOURCE_RANK` |
| what the demo shows | `entrypoints/demo/seed.py` |
