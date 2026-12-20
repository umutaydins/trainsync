# trainsync — Claude Code instructions

Personal backend service that syncs my training data from the Strava API into my own
database and serves it through a clean HTTP API, with a Next.js web app (`web/`) and a Telegram
bot on top of that API.

These rules bind every contributor, human or AI. `AGENTS.md` points here.

Read `docs/architecture.md` before any change. Work phase by phase from `docs/phases/`, one task
at a time from `docs/tasks/` (id order, respect `depends_on`). Do not start a phase until the
previous phase's acceptance criteria pass. Diagrams live in `docs/diagrams.md`; update them when
the design changes.

## What to read when

| You are about to | Read |
| --- | --- |
| start any task | `docs/conventions/lessons.md`, the task spec in `docs/tasks/`, the task brief, then `docs/log/<task-id>.md` if it exists |
| write or change code | `docs/architecture.md`, `docs/conventions/design-rules.md` |
| plan a phase or a task | the current file in `docs/phases/`, `docs/tasks/README.md` |
| plan work or hand it over | `docs/conventions/agent-workflow.md` |
| branch, commit or open a pull request | `docs/conventions/git-workflow.md` |
| review a task | `docs/conventions/agent-workflow.md`, `docs/templates/qa-report.md` |
| close a phase | "Checkpoints" in `docs/conventions/agent-workflow.md`, `docs/templates/checkpoint-guide.md` |
| change a table, a migration or the API | "Data model" in `docs/architecture.md` and the "Stop and ask" list below |
| run or deploy the stack | `docs/operations.md` |

## Task loop

1. The task brief is filled in from `docs/templates/task-brief.md`, with your plan in it. Wait for
   approval.
2. Contracts first: migration, API change, setting. These are reviewed before any other code.
3. Write tests from the acceptance criteria of the task spec.
4. Write the code.
5. Run `make verify` and the "Verify" commands of the task spec until they are green.
6. Add your entry to `docs/log/<task-id>.md`.
7. Make the task commit, with the entry in it (`docs/conventions/git-workflow.md`). Never push,
   never merge.

Who does which step, the gates and the QA review: `docs/conventions/agent-workflow.md`.

## Stack

- Python 3.12, managed with `uv`
- FastAPI (HTTP API), httpx `AsyncClient` (outbound HTTP)
- PostgreSQL 16 + SQLAlchemy 2.0 (async) + Alembic
- Redis 7 + arq (background jobs, cron)
- structlog (JSON logs), prometheus-client (metrics)
- pytest, pytest-asyncio, respx, testcontainers
- ruff (lint + format), mypy (strict on `src/`)
- Docker Compose for local stack, GitHub Actions for CI

## Layout

Modular monolith, four layers, enforced by import-linter in `make lint` (ADR 0033):
`entrypoints → modules → integrations → core`.

```
src/trainsync/
  core/            # settings, db engine/session + ORM base, logging, metrics, crypto, clock,
                   # errors, FastAPI deps, job queue, http client, password/token hashing, redis
  integrations/    # outbound clients only, never import modules
    notifier.py    #   Notifier interface (Telegram today, another channel later)
    strava/        #   Strava HTTP client, rate limiter, retries, circuit breaker, budget
    hevy/          #   Hevy HTTP client (key per call), models, 5-minute budget (ADR 0040)
    resilience/    #   retry policy and circuit breaker shared by strava/ and hevy/
    telegram/      #   Bot API client, Telegram notifier
    anthropic/     #   Claude Messages API calls: the assistant with its tool definitions, one request
                   #   for a draft or an explanation of a proposal; the daily limit per user
    openfoodfacts/ #   product lookup
  modules/         # one package per domain: router.py, schemas.py, repository.py, models.py,
                   # tasks.py (worker jobs) where they apply; models.py = the tables
    auth/          #   users, sessions, invites, reset links, login limits, CurrentUser (/v1/auth)
    strava/        #   OAuth bound to the signed-in user, athletes, encrypted tokens (/v1/me/strava)
    activities/    #   activity upserts and reads (/v1/activities)
    sync/          #   backfill, incremental, webhooks, deauthorize/disconnect (/v1/sync,
                   #   /webhooks/strava)
    hevy/          #   Hevy connection per user: encrypted API key, disconnect job, HevyAccess
                   #   (the one way a job calls Hevy for a user), exercise links, the template
                   #   sync, the workout import (raw plus projection, first import, incremental
                   #   sync, re-projection), the webhook and its secret, the Strava match, the
                   #   body measurement read, the routine push (one folder and a routine per
                   #   program day, once-only creates, paced under Hevy's limits) and the program
                   #   day of a workout from a pushed routine (/v1/me/hevy, /webhooks/hevy)
    apple_health/  #   Apple Health by an iOS Shortcut: one token per user, stored as its SHA-256,
                   #   which opens the ingest and no other route (/v1/me/apple-health,
                   #   /v1/health/ingest, ADR 0049); samples and totals are written by body/;
                   #   the import of the Health app's export (P9.3, ADR 0050): an upload in pieces
                   #   under a token of its own, straight from the browser (/v1/me/apple-health/
                   #   imports, /v1/health/imports), read as a stream by a worker job, swept
    training/      #   exercises, programs and their versions (snapshot, diff, revert), workouts,
                   #   sets, progression, plates (/v1/training)
    body/          #   body measurements (sample, day and Hevy keys), the value per local day, trend
                   #   weight, lean mass, one total per day of steps and of active energy (/v1/body);
                   #   own layer between training and activities (ADR 0042, ADR 0049)
    checkin/       #   daily check-ins, streaks (/v1/checkins)
    nutrition/     #   foods, favourites, logs, energy balance, the estimate of what a user burns from
                   #   the log and the weights (/v1/nutrition, ADR 0046)
    coach/         #   voice, guardrails, savage lines; packs/ = message packs (tr/en, tones)
    users/         #   /v1/me: profile, password, sessions, per-user settings, export, deletion
    admin/         #   owner-only /v1/admin: invites, accounts, reset links
    stats/         #   weekly totals and progress statistics (/v1/stats), SQL per local day,
                   #   Redis cache keyed by the trigger-bumped user_data_versions (ADR 0038);
                   #   goals and their progress (/v1/goals, ADR 0042); own layer between
                   #   proposals and admin|users
    proposals/     #   proposed program changes: the weekly review (hourly cron, Sunday from 20:00
                   #   local) and its eight fixed rules, typed changes with their reasons, approved
                   #   (all or some, as one program version) or rejected by the user, minor ones
                   #   applied for a user who lets it (/v1/proposals, ADR 0045); nutrition/ =
                   #   calorie and protein targets, a weekly job of their own, hard limits first,
                   #   never applied without the user (ADR 0046); llm/ = drafts by a language model
                   #   that the rules judge, and explanations, only when the user asks, off unless
                   #   PROPOSALS_LLM_ENABLED (ADR 0047); own layer between chat and stats
    chat/          #   Telegram conversation over the read API (bot features, read-API client),
                   #   chat links (/v1/me/telegram, /v1/telegram/chats), a proposal's message with
                   #   its buttons and what a press does, the week's message (ADR 0048)
    notifications/ #   worker senders per user: new activity, Hevy workout summary, check-in,
                   #   coach, weekly and monthly digest, the proposals of a review (ADR 0048),
                   #   stack alerts
    models.py      #   imports every models.py (complete Base.metadata)
  entrypoints/     # thin composition roots
    api/           #   app factory, middleware (incl. demo read-only), health, router registry
    worker/        #   arq WorkerSettings, cron registry
    bot/           #   long polling, dispatcher, feature wiring
    cli/           #   owner tools: invite create|list|revoke, owner set-password|reset-link
    demo/          #   read-only demo seed and reset
  ops/             # backup + retention + alerts, standard library only (backup image)
web/src/           # Next.js: app/ (routes only), features/<domain>/, lib/ (BFF, generated
                   # API types, session, preferences, config), components/ui/ (primitives),
                   # i18n/ (next-intl; tr/en messages per feature), styles/ (design tokens);
                   # ESLint boundaries
fake_strava/       # standalone FastAPI app that imitates the Strava API (dev + tests + load tests)
fake_hevy/         # the same for the Hevy API (port 8002, seeded keys fake-hevy-key-N)
tests/{unit,integration}/<mirror of src/trainsync>/   tests/fault/ (end-to-end scenarios)
config/            # messages.local.example.yaml (the real file is git-ignored)
deploy/            # gateway (Caddy), backup image, launchd, compose overlays
scripts/           # owner CLIs and checks (deploy, invite, owner, strava-subscription,
                   # prod/demo/public checks)
loadtest/          # locust files
migrations/        # alembic
.claude/           # agents/ (lead, backend, frontend, qa, researcher, technical-writer), commands/
docs/              # architecture, diagrams, decisions/ (ADRs), phases/, tasks/ (specs),
                   # conventions/ (agent workflow, git workflow, design rules, lessons), templates/,
                   # log/ (task briefs, task logs, QA reports), research/, guide/, operations
```

## Commands

```
uv sync
docker compose up -d postgres redis fake-strava
uv run alembic upgrade head
uv run uvicorn trainsync.entrypoints.api.app:create_app --factory --reload
uv run arq trainsync.entrypoints.worker.settings.WorkerSettings
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy   # src/ + fake_strava/ + fake_hevy/
make verify          # lint + mypy + unit + integration — must be green before merge
make compose-smoke   # build + start the compose stack, OAuth smoke test, tear down
docker compose up -d --build   # full local stack (migrations run in the one-shot `migrate` service)
```

## Rules

- All outbound calls to Strava go through `integrations/strava/client.py`. Nothing else imports httpx for Strava.
- All outbound calls to Hevy go through `integrations/hevy/client.py`. Nothing else imports httpx for Hevy.
- One shared `httpx.AsyncClient` per process, created in the app/worker lifespan. Explicit timeouts always.
- Every write that can be repeated (upserts, webhook events, sync checkpoints) must be idempotent.
- The webhook POST handler only validates, persists and enqueues. No Strava calls inside it.
- Tokens are encrypted at rest (Fernet key from settings). Never log tokens or secrets.
- Settings come from environment variables via pydantic-settings. No hard-coded URLs except defaults.
- Tests never hit the real Strava API. Use respx for unit tests and `fake_strava` for integration and load tests.
- Tests never hit the real Hevy API. Use respx for unit tests and `fake_hevy` for integration, fault and end-to-end tests.
- Every non-obvious design choice gets a short ADR in `docs/decisions/` (template in `0000-template.md`).
- Keep functions small and typed. No `Any` in public signatures.
- Time-dependent code takes an injected clock/sleep; tests never rely on real sleeps.
- Never make CI green by skipping tests or loosening ruff/mypy config.
- After each phase, update the "Status" section in `README.md`.

How to apply these when writing code, how modules stay apart and what a log line holds:
`docs/conventions/design-rules.md`. It binds like the rules above.

## Stop and ask

Stop and ask the owner before you do any of these:

- change a table, a migration or the API in a way the task does not name
- touch authentication, sessions, token or key encryption, isolation between users, account
  deletion or export outside the task
- add or upgrade a dependency
- need an import that the contracts in `pyproject.toml` do not allow
- find that a task spec and the architecture or a decision record disagree
- want to add a module, a service, a queue or a resilience pattern (retry, circuit breaker, budget)
  that the task does not ask for
- need the real Strava, Hevy, Telegram or Anthropic account, a real key or secret, or anything that
  costs money
- delete or overwrite local data or a git-ignored file (`.env`, volumes, databases, backups)
  outside a throwaway Compose project

## Never

- push to `main`, or merge into it: the owner merges
- push a branch or open a pull request unless the owner asked for it
- edit a database by hand
- commit a secret, a key or a real person's data
- mark a task done while `make verify` is red
- weaken a check to get green: no deleted, skipped or loosened test, lint rule, type check or
  import contract
- edit a generated file by hand (`docs/openapi.json`, `web/src/lib/api-types.ts`)
- add work the task does not ask for, including extra hardening after QA has passed
- fill in an owner check in `docs/operations.md` with output the command did not produce on the
  production machine
- leave a path in a rule file that does not exist

## Language

Code, comments, commit messages and documents are in English. Text a user reads is in the message
packs and the i18n files, in English and Turkish.
