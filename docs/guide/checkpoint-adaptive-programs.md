# Checkpoint adaptive programs: body composition, Apple Health and the weekly review

- Date: 2026-12-23
- Commit described: `f0af9c9` on `adaptive-programs`. The last change to code, tests or migrations is
  in `43bf316`; every later commit changes documents alone.
- Written by: the technical writer, from the code, in a fresh session: yes
- Owner's go: 2026-12-24 (01:15 in the owner's time, 22:15 UTC of 2026-12-23). The owner's word after the lead's
  report at the checkpoint was "devam" (go on), and then "Gidebildigin kadar yap tum gece acik birakicam" (do as
  much as you can, I will leave it on all night). The six questions under "Questions for the owner" were not
  answered one by one; how the lead reads the go is in `docs/conventions/agent-workflow.md`, "Owner delegation".

This guide closes the part of Phase 9 that came after the Hevy checkpoint
([checkpoint-hevy.md](checkpoint-hevy.md)): P9.1 to P9.9, P9.20, P9.21, M7, M8 and the gate P9.10.
Paths start at the repository root; `src/trainsync/` is left out where a path starts with `core/`,
`integrations/`, `modules/` or `entrypoints/`.

**What was walked.** The steps marked *walked* were done by the writer in a browser on a throwaway stack.
The steps marked *read* were not tried: they are described from the code. The Telegram bot, a real iPhone,
a real export and a real server are all in the second group. "How this guide was checked" has the details.

## In one page

What exists now:

- An iPhone Shortcut can send weight, body fat, steps and active energy to trainsync under a token of its
  own, and a whole Apple Health export can be uploaded from the web page.
- `/progress` shows weight with its trend, body fat, lean mass, steps, relative strength and goals.
- trainsync estimates what a user burns from the food log and the weights.
- On Sunday evening it reviews the active program and the calorie and protein targets, and proposes changes.
- The user approves all or some of them, or rejects them, on `/proposals` or by buttons in Telegram.
- An approved program change is a new version, and the version history can go back.
- A language model can draft changes and explain a proposal. This is off by default.

What does not exist or is not proven:

- Nothing of Phase 9 is deployed. Owner checks 39 to 75 are all PENDING, so no real iPhone, export, Hevy
  account or public host has been part of any test.
- The box of Phase 9 in the `README.md` "Status" section is open.
- An approved calorie target has no version history. The proposal keeps the old value.

## Try it

**Use a fresh database.** Steps 4 and 6 write made-up weights, food, a nutrition profile and an active
program into the account of the stack they run against. Do not run them where you keep data you need.

The ports are the defaults: the web app on 3000, the API on 8000. If you change `WEB_HOST_PORT`, step 10
fails (finding 7). The API key in step 5 is the development default of `docker-compose.yml`.

| Step | Do | See | Tried |
| --- | --- | --- | --- |
| 1 | `make compose-up`, then `docker compose exec api python -m trainsync.entrypoints.cli owner set-password`. Sign in at `http://localhost:3000` as `owner@example.com`. | The Today page. | walked, on a stack with other ports and names |
| 2 | Me → Apple Health (`/me/health`) → "Make a token". Copy the "Authorization header value", then "Done". | The address ends in `/v1/health/ingest`. The value is shown once; afterwards the page says when the token was made and "Last request: none yet". | walked |
| 3 | Send a weighing with block A below. It does what the Shortcut would do. | The answer has `"inserted":3` and an empty `problems`, then `200`. `/me/health` shows the times of the last request and the last data. | walked with `curl`; the Shortcut itself is untried |
| 4 | Store four made-up weeks with block B. | It prints `four made-up weeks stored`. `/progress` shows the weight chart with its trend, body fat 21 %, lean mass and 8,214 steps. Relative strength is empty, because the block logs no workouts. | walked |
| 5 | `/progress` → "Set a goal" → "New goal": Scale trend, target 78 → "Set goal". | "0% of the way" with an expected date, and a dashed goal line in the weight chart. The review of the targets needs this goal. | walked |
| 6 | Queue the review of the last Sunday with block C. | It prints `True True`. The "Weekly review" card of `/progress` says "2 proposals wait for you." | walked |
| 7 | "Open" on that card (`/proposals`). | One proposal for the program: three times one set more, each with a checkbox and a reason. One for the targets: calories 2600 → 2450 and protein 130 g, with the estimate behind them. `/nutrition` shows the estimate too. | walked |
| 8 | Clear the second checkbox, "Approve selected (2)". Then "Approve all" on the targets. | "Approved", the second change "left out", and a link to version 2. `/nutrition` counts against 2,450 kcal and 130 g. | walked |
| 9 | Follow the link to the version history (`/training/programs/<id>/history`). "Show changes", then "Go back to version 1". | Version 2 comes from the weekly review, with its reason. Going back makes version 3; nothing is deleted. | walked |
| 10 | Make a made-up export with block D. `/me/health` → choose the file → "Send to trainsync". | The upload runs, then "Read to its end" with counts: 8,999 new weights and 3,650 days each of steps and active energy. | walked |
| 11 | `/me/coach`: the switch "Apply small program changes by themselves". `/privacy`: the parts on health data and the language model. | Both pages open. With the switch on, a review applies minor changes without asking (`modules/proposals/minor.py`). | pages opened; the switch was not pressed |
| 12 | The bot: set `TELEGRAM_BOT_TOKEN`, link a chat with `/link`, turn on the weekly digests. | A new proposal comes within 5 minutes outside quiet hours, with Approve and Reject buttons. The week's message comes on Monday from 09:00. | read only: no token was used |
| 13 | The public demo, see below. | Goals, body fat and two waiting proposals. Every write is refused. | walked, in another form |

Block A, the weighing. Type the value from step 2 at the prompt, so it does not land in the shell history:

```sh
read -rs TS_HEALTH; echo
TS_URL=http://localhost:8000
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
printf 'header = "Authorization: %s"\n' "$TS_HEALTH" \
  | curl -sS -K - -w '\n%{http_code}\n' -H 'Content-Type: application/json' \
    -d "{\"samples\": \"weight | 80,0 | kg | $NOW | Kitchen scale\nbody fat percentage | 21.0 | % | $NOW | Kitchen scale\nsteps | 8214 | count | ${NOW%T*}\"}" \
    "$TS_URL/v1/health/ingest"
```

Block B, four made-up weeks of weights and food, and an active program:

```sh
docker compose exec -T worker python - <<'PY'
import uuid
from datetime import datetime, timedelta

import httpx

api = httpx.Client(base_url="http://api:8000", headers={"X-API-Key": "dev-key-1"}, timeout=30)

def call(method, path, body):
    response = api.request(method, path, json=body)
    response.raise_for_status()
    return response.json()

today = datetime.now().date()
call("PUT", "/v1/nutrition/profile", {"sex": "male", "birth_year": 1990, "height_cm": 180, "activity_baseline": "light", "kcal_target": 2600})
food = call("POST", "/v1/nutrition/foods", {"name": "Made-up day of food", "kcal_100g": 100, "protein_100g": 6})
for back in range(1, 29):
    day = today - timedelta(days=back)
    call("PUT", f"/v1/training/body-metrics/{day}", {"weight_kg": round(80 + back * 0.04, 2)})
    call("PUT", f"/v1/nutrition/log/{uuid.uuid4()}", {"date": str(day), "meal": "dinner", "food_id": food["id"], "grams": 2500})
library = {e["slug"]: e["id"] for e in api.get("/v1/training/exercises").json()["items"]}
plan = [
    {"exercise_id": library[slug], "sets": 2, "rep_min": 10, "rep_max": 15, "rest_seconds": 60, "progression": "double", "start_weight_kg": None}
    for slug in ("lateral-raise", "dumbbell-curl", "triceps-pushdown")
]
program = {"name": "Walk", "goal": "hypertrophy", "weeks": 8, "days": [{"name": "Arms", "exercises": plan}]}
call("POST", f"/v1/training/programs/{call('POST', '/v1/training/programs', program)['id']}/activate", {})
print("four made-up weeks stored")
PY
```

Block C, both reviews for the last Sunday. By itself the worker reviews only on Sunday from 20:00 local time
(`modules/proposals/review.py`, `due`). The `1` is the owner's user id on a fresh database:

```sh
docker compose exec -T worker python - <<'PY'
import asyncio
import os
from datetime import datetime, timedelta

from arq import create_pool
from arq.connections import RedisSettings

from trainsync.core.jobs import ArqJobQueue

async def main():
    today = datetime.now().date()
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    queue = ArqJobQueue(await create_pool(RedisSettings.from_dsn(os.environ["REDIS_URL"])))
    print(await queue.enqueue_program_review(1, sunday), await queue.enqueue_nutrition_review(1, sunday))

asyncio.run(main())
PY
```

A Sunday is reviewed once. A second run for the same Sunday ends `already_reviewed` in the worker's log.

Block D, a made-up export of about 20 MB, written to your home folder:

```sh
{
  cat tests/support/health_export.py
  printf '%s\n' 'import sys, tempfile' 'with tempfile.TemporaryDirectory() as folder:' \
    '    sys.stdout.buffer.write(MadeUp(600_000).write(Path(folder) / "export.zip").read_bytes())'
} | docker compose exec -T api python - > "$HOME/made-up-export.zip"
```

**The demo.** Start it as in [operations.md, "Public demo"](../operations.md#public-demo).
`compose.demo.yml` starts no web app, so one has to be put in front of it. The writer did this with other
names and without a published port. The form below was **not tried**:

```sh
docker run --rm -d --name demo-web --network trainsync-demo_edge -p 3000:3000 \
  -e TRAINSYNC_API_URL=http://gateway:8080 -e WEB_PUBLIC_URL=http://localhost:3000 \
  -e DASHBOARD_SESSION_SECRET="$(openssl rand -hex 32)" trainsync-web:dev
```

Stop the local stack first, since both use port 3000. Sign in with the published demo account
(`README.md`, "Live demo"). On `/proposals` the calorie target goes from 2000 to 1850 kcal, and the hip thrust
from 105 to 95 kg. A refused press says "That did not work. Try again." (finding 2).

## What changed since the last checkpoint

P9.1 and P9.4 were built before the Hevy checkpoint `3f54acf`; this guide covers them because they belong
to this part of the phase.

| Task | Commit | What it added | Where in the code |
| --- | --- | --- | --- |
| P9.1, P9.4 | before `3f54acf` | body measurements, trend, goals; program versions | `modules/body/`, `modules/stats/goals.py`, `modules/training/program_snapshot.py` |
| P9.2 | `b01b2ba` to `ca53839` | the Shortcut's token and ingest, totals per day, lean mass; migration 0031 | `modules/apple_health/`, `modules/body/totals.py`, `modules/body/lean_mass.py` |
| P9.3 | `62cf711` to `b3aef09` | the import of an export: upload in pieces, read as a stream, sweep; migration 0032 | `modules/apple_health/import_*.py`, `upload*.py`, `export_*.py`, `staging.py` |
| P9.5 | `fc11f60` to `06c335f` | the weekly review of the program, eight rules, approve and reject; migration 0028 | `modules/proposals/`, `modules/training/engine_weights.py` |
| P9.6 | `5099f1b` | the expenditure estimate, proposals for calories and protein; migration 0029 | `modules/nutrition/expenditure.py`, `tdee.py`, `modules/proposals/nutrition/` |
| P9.7 | `5fd2a84` to `e40318a` | drafts and explanations by a language model, off by default | `modules/proposals/llm/`, `integrations/anthropic/structured.py`, `draft_schema.py`, `quota.py` |
| P9.8 | `53087f3` to `b9c3013` | the progress hub, goals, version history | `web/src/features/progress/`, `web/src/features/training/components/program-history.tsx` |
| P9.9 | `b75edb8` to `61759be` | proposals and the week's message in Telegram; migration 0030 | `modules/notifications/proposals.py`, `modules/chat/proposals.py`, `proposal_messages.py`, `weekly.py` |
| P9.20 | `d2c80ff` to `e79421e` | the page `/me/health` with token and upload | `web/src/features/health/` |
| P9.21 | `20ba036` to `27b36a6` | the page `/proposals`, the targets card, the privacy text | `web/src/features/proposals/`, `web/src/features/nutrition/components/targets-card.tsx`, `web/src/features/legal/content.ts` |
| M7 | `ddf6c9f` | tests that no longer depend on the real date | `tests/` |
| M8 | `581de72`, `440c411` | a piece sent again beside its broken-off request | `modules/apple_health/upload.py`, `upload_router.py` |
| P9.10 | `e302d12`, `43bf316`, `820c5ae` | the demo's goals, body fat and proposals; the phase's evidence | `entrypoints/demo/seed.py`, `entrypoints/demo/store.py` |

## Follow one request through the code

The most important path: a Sunday's review of the program, and the user's approval.

```mermaid
sequenceDiagram
    autonumber
    participant C as Worker cron (proposals/tasks.py)
    participant J as Job review_program
    participant R as Review and rules (proposals/)
    participant DB as PostgreSQL
    participant W as Web /proposals
    participant A as API (proposals/router.py)
    C->>DB: reviews_due: whose local time is Sunday 20:00 or later
    C->>J: enqueue_program_review(user, sunday)
    J->>R: run_review
    R->>DB: expire older proposals, read_review
    R->>R: evaluate: the eight rules
    R->>DB: _write: lock the program, check its version, store the proposal
    W->>A: GET /v1/proposals?status=pending, through the BFF
    A->>DB: the user's proposals
    A-->>W: changes, reasons, stale or not
    W->>A: POST /v1/proposals/{id}/approve with the chosen changes
    A->>DB: approve: lock program and proposal, check the version
    A->>DB: ProgramRepository.change: the next version
    A-->>W: the proposal, approved, with its version
```

1. `modules/proposals/tasks.py`, `schedule_program_reviews`: runs every hour at minute 37.
2. `modules/proposals/review.py`, `reviews_due` and `due`: finds the users whose Sunday evening it is.
3. `modules/proposals/tasks.py`, `review_program`, then `review.py`, `run_review`: older program proposals expire.
4. `modules/proposals/inputs.py`, `read_review`: reads the program, sessions, versions, goals and past answers.
5. `modules/proposals/rules/__init__.py`, `evaluate`: the rules are pure functions, so they touch no database.
6. `modules/proposals/build.py`, `build`: turns what fired into typed changes with their reasons.
7. `modules/proposals/review.py`, `_write` and `_store`: under the program's lock. If the program changed since
   step 4, `ProgramMovedError` makes the job run again. Minor changes are applied here if the user allows it.
8. `web/src/features/proposals/api.ts` reads the list; `components/proposal-card.tsx` sends the answer.
9. `modules/proposals/router.py`, `approve_proposal`, then `approval.py`, `_approve_program`: a proposal for an
   older version of the program answers `409 proposal_stale`.
10. `modules/training/repository/programs.py`, `change`: writes the new version. Then `queue_routine_push`
    sends it to Hevy, if that push is on.

The review of the targets takes a parallel path: `review_nutrition`, `modules/proposals/nutrition/review.py`,
`targets.py`, and on approval `_approve_targets`, which writes into `nutrition_profile`.

## What to read, in order

| # | File | Why |
| --- | --- | --- |
| 1 | `src/trainsync/modules/apple_health/__init__.py` | a map of the package, in one docstring |
| 2 | `src/trainsync/modules/apple_health/ingest_router.py` | the one route that a phone's token opens |
| 3 | `src/trainsync/modules/apple_health/import_job.py` | how a large untrusted file is read and written |
| 4 | `src/trainsync/modules/body/daily.py` | which value counts on a day; an open question of the owner |
| 5 | `src/trainsync/modules/nutrition/expenditure.py` | the estimate behind every calorie proposal |
| 6 | `src/trainsync/modules/proposals/review.py` | the weekly review, its locks and outcomes |
| 7 | `src/trainsync/modules/proposals/rules/exercises.py` | the rules that change a lift |
| 8 | `src/trainsync/modules/proposals/nutrition/targets.py` | the hard limits on calories and protein |
| 9 | `src/trainsync/modules/proposals/approval.py` | the only place where a user's yes changes something |
| 10 | `src/trainsync/modules/proposals/llm/bounds.py` | what a language model's draft may change |

## Data

The database has 36 tables at revision `0032`. The full list with columns is in
[architecture.md, "Data model"](../architecture.md#data-model). The diagram shows the tables of this part;
**NEW** marks those added since the Hevy checkpoint.

```mermaid
erDiagram
    users ||--o| health_ingest_tokens : "one token"
    users ||--o{ health_imports : opens
    users ||--o{ body_measurements : has
    users ||--o{ daily_totals : has
    users ||--o{ goals : sets
    users ||--o| nutrition_profile : has
    users ||--o{ programs : owns
    users ||--o{ proposals : "is asked"
    programs ||--o{ program_versions : "keeps every"
    programs |o--o{ proposals : "program proposals"
    health_ingest_tokens {
        bytea token_hash "NEW, 0031: SHA-256 only"
    }
    daily_totals {
        text kind "NEW, 0031: steps or active energy"
    }
    health_imports {
        text state "NEW, 0032"
        jsonb counts
    }
    proposals {
        text kind "NEW, 0028 and 0029: program or nutrition"
        text status
        jsonb payload
        jsonb reasons
    }
```

- `health_ingest_tokens` and `health_imports`: `modules/apple_health/models.py`.
- `body_measurements` and `daily_totals`: `modules/body/models.py`. The samples of a phone and of an export go
  into the same two tables, under different sources.
- `proposals`: `modules/proposals/models.py`. A nutrition proposal has no program.
- Migration 0028 also adds `user_settings.auto_apply_minor`; 0030 adds the claim kind `proposal` to
  `notifications`, so a proposal is announced once.

## Jobs and webhooks

New since the last checkpoint. The Hevy, Strava and coach jobs are in
[checkpoint-hevy.md, "Jobs and webhooks"](checkpoint-hevy.md#jobs-and-webhooks). All are registered in
`entrypoints/worker/settings.py`, `WorkerSettings`.

| Job | File | Queued by | Job id |
| --- | --- | --- | --- |
| `review_program` | `modules/proposals/tasks.py` | the hourly cron | `proposals-review:{user}` |
| `review_nutrition` | `modules/proposals/tasks.py` | the hourly cron | `nutrition-review:{user}` |
| `health_import_read` | `modules/apple_health/tasks.py` | the last piece of an upload; the sweep | `health_import:{id}` |

| Cron | File | When | Does |
| --- | --- | --- | --- |
| `schedule_program_reviews` | `modules/proposals/tasks.py` | hourly at :37 | queues both reviews for users in their Sunday evening |
| `proposal_tick` | `modules/notifications/proposals.py` | every 5 minutes | sends new proposals to linked chats |
| `health_import_sweep` | `modules/apple_health/tasks.py` | minutes 3, 13, … 53 | ends uploads that ran out and reads that stopped, removes files |

No webhook route is new. `POST /v1/health/ingest` is not a webhook: it stores its samples at once and queues
no job.

## Screens and bot commands

| Screen or command | Route | Who may open it | Task |
| --- | --- | --- | --- |
| Progress hub: body, goals, relative strength, "Weekly review" card | `/progress` | signed in | P9.8, P9.21 |
| Goals | `/progress/goals` | signed in | P9.8 |
| Proposals (desktop sidebar; on a phone from the card) | `/proposals` | signed in | P9.21 |
| Targets card with the estimate | `/nutrition` | signed in | P9.21 |
| A program's version history | `/training/programs/<id>/history` | signed in | P9.8 |
| Apple Health: token and import | `/me/health` | signed in | P9.20 |
| Coach: the switch for small changes | `/me/coach` | signed in | P9.21 |
| Privacy page | `/privacy` | everybody | P9.21 |
| The week's message, on Monday | Telegram | a linked chat with digests on | P9.9 |
| A proposal with Approve, Reject and, with the model on, an explanation | Telegram | the same | P9.9 |

`/progress` in the bot shows the same week as the Monday message (`entrypoints/bot/commands.py`,
`modules/chat/weekly.py`). There is no bot command for proposals: they come by themselves.

## Acceptance criteria of the phase

The criteria of the phase file that belong to this part. Those of the Hevy tasks are in the Hevy guide. The
tests are named in the phase file's [evidence](../phases/phase-9-body-and-adaptive-programs.md#evidence); the
writer did not run them.

| Criterion | State | Proven by |
| --- | --- | --- |
| A Shortcut's data sent twice is stored once; an export of 100,000 records is read in bounded memory | done with made-up data; no real phone or export | `tests/integration/modules/apple_health/test_health_ingest.py`, `tests/integration/modules/apple_health/test_health_import_read.py`, `tests/unit/modules/apple_health/test_export_memory.py` |
| Trend, expenditure and proposals match values worked out by hand | done | `tests/unit/modules/body/test_trend.py`, `tests/unit/modules/nutrition/test_expenditure.py`, `tests/unit/modules/proposals/test_rules_exercises.py` |
| No change without approval, unless it is minor and the user allows it; every change versioned and revertible | partly: a calorie or protein target has no version, only the old value in its proposal | `tests/integration/modules/proposals/test_program_review.py`, `tests/integration/modules/proposals/test_proposals_api.py` |
| Targets never below the BMR, a deficit of at most 25 %, a loss of at most 0.75 % a week | done | `tests/unit/modules/proposals/test_targets.py`, `tests/unit/modules/proposals/test_targets_property.py` |

## Owner checks

Checks 39 to 75 in [operations.md, "Owner checks"](../operations.md#owner-checks). **All are PENDING.**

| Checks | What they settle | Needs |
| --- | --- | --- |
| 39 to 54 | the Phase 9 migrations deployed, and Hevy with a real key | the deploy |
| 55, 56 | migration 0031 deployed, the ingest reachable from outside | the decision on which weight counts (below) |
| 57 to 62 | what an iPhone really writes and sends, tests A to F | an iPhone; some need no deploy |
| 63 to 67 | the Shortcut against production, by hand and by automation | 55 |
| 68 | migration 0032 deployed, the folder and the route of the uploads | 55, and the privacy page |
| 69 to 75 | a real export: its form, the upload, the disk, the counts | 68, except 69 |

Read [operations.md, "Before the first Phase 9 deploy"](../operations.md#before-the-first-phase-9-deploy-migrations-0020-to-0032)
first.

## Findings

Findings 1 to 4 came from the lead and were checked. The others are the writer's. The small faults already
listed in the phase file are not repeated unless there is more to say.

| # | Where | What | Suggested next step |
| --- | --- | --- | --- |
| 1 | `docs/architecture.md` line 2270 | The last column of the failure table is headed "Proven by (`make test-fault`)", but 58 of its 74 rows name no fault test. | A new heading; the lead's document. |
| 2 | `web/src/features/proposals/errors.ts`, `CODES`; `web/src/lib/upstream.ts` line 146 | In the demo a refused write says "That did not work. Try again." on `/proposals`, `/progress/goals` and `/me/health`, and "Not saved" on `/nutrition`. None says "This is a read-only demo.", which `README.md` and ADR 0028 promise. The phase file names `/proposals` alone. | A frontend task before the demo is deployed. |
| 3 | `tests/integration/modules/stats/test_stats_performance.py`, `test_three_years_summarise_within_budget` | It was red in the gate's local runs and has turned the CI of `main` red. A red `main` blocks the merge. The task M5 that the phase file recommends has no file in `docs/tasks/`. | The owner's decision, below. |
| 4 | `docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md`, point 11 and the M8 update | If two different files are sent for one import, a value that neither file holds can be stored. | The owner's decision, below. |
| 5 | `docs/guide/README.md` lines 5 and 6 | It still says that `code-tour.md` does not exist yet. In the scope of M4, which has not started. | M4, or with this checkpoint's row. |
| 6 | `src/trainsync/core/metrics.py` lines 113 and 114 | The comment lists six outcomes of an import's read. The code has a seventh, `not_queued` (`import_job.py`, `run_read`), which `docs/operations.md` names. | A backend task, one line. |
| 7 | `docker-compose.yml` lines 111 and 113 | `WEB_HOST_PORT` can change, but `DASHBOARD_PUBLIC_URL` defaults to port 3000 and `OAUTH_RETURN_TO_ALLOWLIST` is fixed to it. On another port the browser may not upload an export unless `DASHBOARD_PUBLIC_URL` is set too, and Connect Strava has no allowed address to return to. | A backend task: build both from `WEB_HOST_PORT`. |
| 8 | `docs/`, `scripts/web_e2e.sh` line 107 | No document says how to see a proposal in the local stack on a day other than Sunday evening; the only example is inside this test script. `compose.demo.yml` has no web app, and no document says how to look at the demo's pages locally. | A question for the owner: is a command wanted? |
| 9 | `docs/phases/phase-9-body-and-adaptive-programs.md` lines 169, 212 and 213 | "The branch was never pushed" and "CI has not run on this branch" are out of date: pull request #17 is open and its CI has run. | The lead corrects the phase file. |
| 10 | `README.md` line 163 | The architecture picture lists the bot's commands without `/progress`, which exists (`entrypoints/bot/commands.py`, `COMMANDS`). | A documentation fix. |
| 11 | `docs/apple-health-import.md` line 328; `modules/apple_health/import_schemas.py` line 343 | `known` is described as "Samples trainsync had already". It also counts a sample that stands twice in the same file (`import_job.py`, `_put_samples`). The made-up export holds 9,174 weights, 8,999 of them different, so the page said "175 already there" on a first import. | A backend task: the words, or the count. |
| 12 | `web/src/features/progress/components/time-charts.tsx`, `DotsChart` | With one body fat value the axis reads 20, 21, 21, 22: the steps between are rounded to whole numbers. | A small frontend task. |
| 13 | `docs/guide/checkpoint-hevy.md`, findings 1 to 4 | Still open in the code: for example, `core/crypto.py` line 1 speaks of OAuth tokens alone, and `docs/architecture.md` line 404 names a file that does not exist. M4 holds them. | M4. |

## Shortcuts and debts

- **Targets have no versions.** `_approve_targets` in `modules/proposals/approval.py` writes over the old value;
  the proposal keeps it. No task.
- **Two fixed rules decide which value counts on a day** (`modules/body/daily.py`, `SOURCE_RANK`): Hevy last,
  everything else equal, the later one wins. Waits for the owner.
- **Too high a daily total stays.** `DailyTotalRepository.put` in `modules/body/totals.py` keeps the higher value,
  and no route corrects it. No task.
- **The web copies four limits** of `modules/proposals/nutrition/targets.py` into `target-parts.tsx`, and no test
  compares them. Listed in the phase file; no task.
- **The model's words on pain and illness** are the scope of M6, which is proposed.

The other small faults are in the phase file, under
[For the owner at the checkpoint](../phases/phase-9-body-and-adaptive-programs.md#for-the-owner-at-the-checkpoint).

## Questions for the owner

These need an answer before something is merged or deployed. All other decisions, with the lead's
recommendations, are in the phase file, under
[For the owner at the checkpoint](../phases/phase-9-body-and-adaptive-programs.md#for-the-owner-at-the-checkpoint).

1. **Before the merge: what happens with the stats budget test?** Run it again, measure first in a task (M5, which
   the lead recommends), move it out of `make verify`, or raise the budget.
2. **Before P9.2 is deployed: which weight counts** when you type one and a device reports another on the same
   day? Today the later one counts, and a typed one stands at 12:00. P9.2's brief recommends the typed one.
3. **Is it right that an import keeps what it read before a fault** (finding 4)? The lead recommends keeping
   nothing, as a task after the checkpoint.
4. **Before the demo is deployed:** should the refused press be fixed first (finding 2), and may the demo show a
   made-up person a lower calorie target?
5. **Before `PROPOSALS_LLM_ENABLED` goes on:** M6 first, as the lead recommends? Vercel's limit of 60 s and the
   privacy page also need your look then.
6. **Is the third criterion met** although targets have no versions? And do you tick the box of Phase 9 only once
   the owner checks are recorded?

## How this guide was checked

The code was read at `f0af9c9`. The walk was on 2026-12-23, from about 15:21 to 15:35 UTC.

- **The stack.** Not `make compose-up` as it stands: that would start the owner's project with the owner's
  `docker-compose.override.yml`. Instead the same `docker-compose.yml` ran under a project name, image names and
  host ports of its own, with an empty env file, `HEVY_ENABLED=true` and `OPENFOODFACTS_ENABLED=false`.
- **The browser.** Chromium in the Playwright container, English, light theme, 1280 px wide, and `/progress` once
  at 375 px. The last round ran steps 1 to 10 in order on a fresh database.
- **The language model.** Off: `POST /v1/proposals/draft` and `POST /v1/proposals/{id}/explanation` answered
  `404 llm_disabled`.
- **The demo.** `compose.demo.yml` under a project name of its own, with a web container in front. Refused writes
  were pressed on `/proposals`, `/progress/goals`, `/me/health` and `/nutrition`.
- **The diagrams.** The 2 of this file and the 4 of `code-tour.md` were drawn by mermaid in headless Edge without
  an error. How GitHub draws them was not looked at.
- Everything started for this was removed afterwards.

Not run, and why:

- `make verify`: it takes about 45 minutes on this machine, and CI runs it on the same commit. CI's `verify`
  had no result yet when this was written; its other jobs had passed. The gate's own run was red on the stats
  budget test alone (`docs/log/P9.10.md`).
- The Telegram bot: no token. Its messages and buttons were read in the code.
- A real iPhone, a real export, a real Hevy account, the production machine: owner checks 39 to 75.
- "Reject", the switch for small changes, the way back of an approved target, Turkish, the dark theme, and an
  upload that breaks off and goes on (`web/e2e/health-import.spec.ts` covers the last one).
