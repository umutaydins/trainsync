# Checkpoint Hevy: the Hevy part of Phase 9 (P9.11 to P9.19)

- Date: 2026-12-13
- Commit described: `3f54acf` on `hevy` (P9.19's task commit, reviewed by QA; pull request #16)
- Written by: the technical writer, from the code, in a fresh session: yes
- Owner's go: waiting

The standing map of the code is [code-tour.md](code-tour.md). The design is in
[architecture.md](../architecture.md), flows 1b to 1g, and [ADR 0040](../decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md).

## In one page

What exists now. This is the first checkpoint, so "new" means built in Phase 9 so far: the Hevy
tasks P9.11 to P9.19, and P9.1 and P9.4, which the Hevy tasks needed.

1. A user connects their own Hevy account with their own API key, stored encrypted
   (`modules/hevy/router.py`, `connect`; `core/crypto.py`, `TokenCipher`), and disconnects it, which
   deletes their Hevy rows here and nothing at Hevy (`modules/hevy/repository.py`, `finish_disconnect`).
2. Every call to Hevy goes through one client with a request budget all users share, retries and a
   circuit breaker (`integrations/hevy/client.py`, `budget.py`), and every job reaches it through
   `HevyAccess` (`modules/hevy/access.py`).
3. Each Hevy exercise template is linked to a trainsync exercise: from a committed map of Hevy's
   built-in templates, made as a custom exercise, or chosen by the user (`modules/hevy/templates.py`,
   `link_repository.py`, `builtin_map.json`).
4. Hevy workouts come in: once the whole history (`backfill.py`), then the changes every 15 minutes
   (`incremental.py`), and at once through Hevy's webhook (`webhook_router.py`, `webhook.py`). Each is
   kept as Hevy sent it and projected into `workouts` and `workout_sets` (`projection.py`,
   `apply.py`). Hevy workouts are read-only here (`training/routes/workout_common.py`).
5. A new Hevy workout gets a summary in Telegram, once (`notifications/hevy_summary.py`), and a gym
   session that is also on Strava counts once (`modules/hevy/match.py`, `stats/consistency.py`).
6. Hevy's weight, body fat and lean mass come in with the lowest rank (`modules/hevy/body.py`,
   `body/daily.py`), into the body measurements of P9.1 (`modules/body/`).
7. The active program can go to Hevy as one folder with a routine per day, with the suggested
   weights, and a workout started from such a routine counts as that program day
   (`routine_push.py`, `apply.link_day`), on top of the program versions of P9.4.
8. The web app has the Hevy card, the exercise links page and the Hevy badge (`web/src/features/hevy/`).

What does not exist yet: the Apple Health ingest and import (P9.2, P9.3), the adaptive engine and
its proposals (P9.5 to P9.7), the progress hub that shows body data and program versions in the web
(P9.8), the bot's weekly review (P9.9). No bot command reads Hevy. Hevy workouts cannot be edited
from trainsync (ADR 0041 is "proposed"). Nothing has been checked against the real Hevy API: owner
checks 39 to 54 are open.

## Try it

The owner's way, from README ("Configuration added for Hevy (Phase 9)" and "Run locally"). Hevy is
off in the local stack unless `HEVY_ENABLED` is set; the stack then points the API and the worker at
`fake_hevy` (`docker-compose.yml`, `HEVY_API_BASE_URL: http://fake-hevy:8002`), whose seeded keys are
`fake-hevy-key-1` and `fake-hevy-key-2` (`fake_hevy/seed.py`, `account_key`). Each fake account has 40
workouts, a folder with two routines and body measurements every two weeks.

| Step | Do | See |
| --- | --- | --- |
| 1 | `HEVY_ENABLED=true docker compose up -d --build --wait` (or `HEVY_ENABLED=true` in `.env`, then `make compose-up`) | the stack is up; the API answers on :8000, the web on :3000, `fake_hevy` on :8002 |
| 2 | `docker compose exec api python -m trainsync.entrypoints.cli owner set-password` | the owner `owner@example.com` (`OWNER_EMAIL` in `docker-compose.yml`) has a password |
| 3 | Open `http://localhost:3000`, sign in, go to Me → Connections | the Hevy card, "Not connected", with a field for the key (`hevy-card.tsx`, `connect-form.tsx`) |
| 4 | Enter `fake-hevy-key-999`, then "Connect Hevy" | "Hevy did not accept this key …"; nothing stored (`PUT /v1/me/hevy` answers `422 invalid_key`) |
| 5 | Enter `fake-hevy-key-1`, then "Connect Hevy" | "Connected as …", the import's progress, then "History imported" and "40 Hevy workouts imported" (the card polls every 5 s, `POLL_MS`) |
| 6 | On the card, open the exercise links | `/me/connections/hevy/exercises`: each Hevy template, its trainsync exercise and where the link came from, filtered by state |
| 7 | Change a link (for example Bench Press to "Not tracked") | "Link saved."; the workouts with that template are projected again in the background, and the tonnage on Progress changes |
| 8 | Workout → History, open a workout with the "Hevy" badge | the summary, "Change it in Hevy", the sets that were not imported with their reasons; no button to change a set or finish |
| 9 | With an active program (Workout → Programs), switch "Send my program to Hevy" on and wait a few seconds | against the real Hevy: one folder named after the program and a routine per day. In the local stack a generated program shows "4 program days were not sent completely": the folder is made, and `fake_hevy` refuses each routine (finding 8). Switch it on at least a second after the activation (finding 7) |
| 10 | On the card: Webhook → Create | the URL and the `Authorization` value, shown once, each with a copy button |
| 11 | Sync (desktop sidebar) | the Hevy block of `GET /v1/sync/status`: the import, the last sync, the skipped sets, the budget and the breaker |
| 12 | `/privacy` | the Hevy section: what is read, the webhook, the push, leaving, the body read |
| 13 | On the card: "Disconnect Hevy" and confirm | "Stays at Hevy" in the dialog; then the card offers "Connect Hevy" again and the history has no Hevy workout |

What the writer ran for this table, and what not, is under "How this guide was checked" at the end.

## What changed since the last checkpoint

There was no checkpoint before this one. The table lists the tasks of Phase 9 done so far, in the
order they were built on `hevy`. "Commit" is the task's first and closing commit.

| Task | Commit | What it added | Where in the code |
| --- | --- | --- | --- |
| P9.11 | `a301dc3` … `523d0e9` | The Hevy client and `fake_hevy`; the retry and breaker code moved to a shared package; `make verify-linux` | `integrations/hevy/`, `integrations/resilience/`, `fake_hevy/`, `scripts/verify_linux.sh` |
| P9.12 | `37c9d8e` … `b48e707` | The connection per user, the encrypted key, disconnect, `HevyAccess`; migration 0020 | `modules/hevy/router.py`, `repository.py`, `access.py`, `tasks.py` (`hevy_disconnect`) |
| P9.13 | `15775c7` … `2447d96` | Exercise links, the built-in map, the template sync and its daily cron; migration 0021 | `modules/hevy/templates.py`, `link_repository.py`, `builtin_map.json`, `mapping.py` |
| P9.14 | `cb03ec6` … `5e889ed` | The workout import: raw copy and projection, first import, incremental sync, re-projection, read-only Hevy workouts, the lock order of one user's writers; migration 0022 | `modules/hevy/projection.py`, `apply.py`, `backfill.py`, `incremental.py`, `reproject.py`; `training/repository/workouts.py` |
| P9.15 | `19101ef` … `0586fff` | The webhook (secret, intake, processing), the summary in Telegram, the Strava twin and one session once; migration 0023 | `modules/hevy/webhook_secret.py`, `webhook_router.py`, `webhook.py`, `summary.py`, `match.py`; `sync/webhooks.py`; `notifications/hevy_summary.py`; `stats/consistency.py` |
| P9.1 | `aadca9c` … `88bbc2c` | Body measurements, trend weight, goals; migration 0024 | `modules/body/`, `stats/goals.py`, `goal_router.py` |
| P9.16 | `9e020ca` … `d2f463d` | Body measurements from Hevy; migration 0025 | `modules/hevy/body.py`; `body/daily.py`, `keys.py`, `repository.py` |
| P9.4 | `21a1920` … `96eb601` | Program versions, diff and revert; migration 0026 | `training/program_snapshot.py`, `program_diff.py`, `repository/programs.py` (`change`), `routes/program_versions.py` |
| M1 | `69da712` … `430a104` | CI's audit and restore check green again (dependency updates) | `uv.lock`, `deploy/` |
| M2 | `3284eb0` … `e876881` | `main` merged into `hevy` | (merge) |
| P9.17 | `dad3108` … `db7665a` | The routine push, its switch, once-only creates, pacing, the back-link of a workout to its program day; migration 0027 | `modules/hevy/routine_push.py`, `routines.py`, `pacing.py`, `routine_repository.py`, `apply.link_day`; `training/routes/workout_common.py` (`queue_routine_push`) |
| P9.18 | `215eb9a` … `9814f3f` | The web: the Hevy card, the links page, the badge and the read-only workout, the BFF rules | `web/src/features/hevy/`, `web/src/app/(app)/me/connections/`, `web/src/lib/upstream.ts` |
| P9.19 | `b0fc206` … `3f54acf` | The gate: `HEVY_ENABLED` passed by `compose.prod.yml`, operations and owner checks, `docs/hevy-setup.md`, evidence, diagrams, the demo's Hevy workouts, screenshots | `compose.prod.yml`, `entrypoints/demo/seed.py` (`HEVY_DAYS`), `scripts/demo_check.py` (`check_hevy`) |

## Follow one request through the code

The path that crosses the most of what this checkpoint built: a workout saved in the Hevy app
reaches trainsync through the webhook, is imported, and is announced in Telegram.

```mermaid
sequenceDiagram
    autonumber
    participant H as Hevy (fake_hevy locally)
    participant A as API
    participant DB as PostgreSQL
    participant Q as Redis (arq)
    participant W as Worker
    participant T as Telegram

    H->>A: POST /webhooks/hevy, Authorization: Bearer secret, {"workoutId": id}
    A->>DB: user_for_webhook_secret(SHA-256 of the secret)
    A->>DB: INSERT webhook_events (source hevy) ON CONFLICT (dedup_key) DO NOTHING
    A->>Q: enqueue process_webhook_event(event id)
    A-->>H: 200 {"status": "queued"} (or "duplicate", or 401)
    Q->>W: process_webhook_event (modules/sync/webhooks.py)
    W->>W: event.source is hevy: the injected handler, handle_webhook_event (modules/hevy/webhook.py)
    W->>DB: store_webhook_received: last_webhook_at
    W->>H: HevyAccess.call: HevyClient.workout(key, id), high priority, through budget and breaker
    H-->>W: the workout
    W->>DB: apply_updated: lock_live, hold_shared, lock_imported, write_projection, relink
    W->>Q: enqueue notify_hevy_workout(workout id), when this apply inserted it
    W->>Q: enqueue hevy_push_routines, when the user's push is on
    Q->>W: notify_hevy_workout (modules/notifications/hevy_summary.py)
    W->>DB: claim (hevy_workout, workouts.id) in notifications
    W->>T: the summary, in the user's language and tone
```

The same path as files and functions, in the order they run:

1. `modules/hevy/webhook_router.py`, `receive_delivery`: `require_hevy_enabled` (from `router.py`)
   first; `webhook_secret.presented_secret` takes one leading `Bearer` off; `repository.user_for_webhook_secret`
   finds the user by the secret's hash (`core/security.py`, `token_hash`).
2. `webhook_router._workout_id`: the body, read to 1 KiB, through `schemas.HevyWebhookIn`.
3. `webhook_router._store`: one `INSERT … ON CONFLICT DO NOTHING` into `webhook_events`
   (`modules/sync/models.py`), with `dedup_key` from `webhook_router.dedup_key`.
4. `core/jobs.py`, `ArqJobQueue.enqueue_webhook_event`: job id `webhook:{id}`.
5. `modules/sync/webhooks.py`, `process_webhook_event` → `process_event`: claims the event, sees
   `source` `hevy` and calls the handler from `WebhookDeps.handlers`, which
   `entrypoints/worker/settings.py`, `startup`, filled with `partial(handle_webhook_event, hevy_deps)`.
6. `modules/hevy/webhook.py`, `handle_webhook_event`: `HevyConnectionRepository.store_webhook_received`,
   then `HevyAccess.call` (`access.py`) with `fetch_workout`.
7. `integrations/hevy/client.py`, `HevyClient.workout` → `_fetch` → `_call` (`HevyBudget.allow`,
   `CircuitBreaker.guard`) → `_send` (the `api-key` header, `TIMEOUT`, retries).
8. `modules/hevy/apply.py`, `apply_updated`: `repository.lock_live`, `training/repository/programs.py`
   `hold_shared`, `training/repository/workouts.py` `lock_imported`, then `write_projection`
   (`link_repository.projection_links` and `resolve`, `projection.project`, `update_imported`,
   `replace_imported_sets`, `workout_repository.put`, `link_day`), then `match.relink`.
9. Back in `handle_webhook_event`: `summary.queue_summary` (job `notify-hevy:{workout_id}`), the
   template sync 15 minutes late for sets without a link, and `routine_push.queue_push`.
10. `modules/notifications/hevy_summary.py`, `notify_hevy_workout` → `send_hevy_summary`: claims
    the notification and sends through the notifier (`integrations/telegram/notifier.py`).

## What to read, in order

1. `src/trainsync/modules/hevy/models.py`: the five tables and their vocabularies (`HevyStatus`,
   `LinkOrigin`, `SkipReason`); every later file uses them.
2. `src/trainsync/integrations/hevy/client.py`: the only caller of Hevy, how the key is handled and
   what each error means.
3. `src/trainsync/modules/hevy/access.py`: the one door from a job to the client.
4. `src/trainsync/modules/hevy/router.py`: the user's side, `/v1/me/hevy`, and the 404 while Hevy is off.
5. `src/trainsync/modules/hevy/apply.py` with `projection.py`: how a Hevy workout becomes rows, and the
   lock order every writer follows.
6. `src/trainsync/modules/hevy/tasks.py`: every Hevy job and cron, and what each outcome means.
7. `src/trainsync/modules/hevy/webhook_router.py` and `webhook.py`: the webhook from intake to apply.
8. `src/trainsync/modules/hevy/routine_push.py`: the one job that writes to Hevy (its docstring lists
   the steps).
9. `src/trainsync/entrypoints/worker/settings.py`: how all of it is wired into the worker.
10. `web/src/features/hevy/components/hevy-card.tsx`: what the user sees, and which API calls it makes.

## Data

32 tables exist (`modules/*/models.py`; their columns are in
[architecture.md, "Data model"](../architecture.md#data-model), the full picture in diagram 3).
Marked **new** are the tables Phase 9 added (migrations 0020 to 0027); marked *changed* are older
tables that got a column or a value.

| Group | Tables |
| --- | --- |
| Accounts | `users`, `sessions`, `invites`, `password_resets`, `user_settings`, `user_data_versions`, `telegram_chats` |
| Strava and sync | `athletes`, `oauth_tokens`, `activities`, `sync_runs`, `webhook_events` (*changed*: `source`, 0023), `notifications` (*changed*: the `hevy_workout` kind, 0023) |
| Training | `exercises`, `programs` (*changed*: `current_version`, 0026), `program_days`, `program_exercises`, **`program_versions`** (0026), `workouts` (*changed*: `source` 0022, `program_version_id` 0026), `workout_sets`, `daily_checkins` |
| Body and goals | **`body_measurements`** (0024, replaces `body_metrics`; the `hevy` source 0025), **`goals`** (0024) |
| Nutrition | `foods`, `food_favorites`, `food_logs`, `nutrition_profile` |
| Hevy | **`hevy_connections`** (0020; `body_synced_at` 0025, `routines_created` and `routine_writes` 0027), **`hevy_api_keys`** (0020; `webhook_secret_hash` 0023), **`hevy_exercise_links`** (0021; the `pushed` origin 0027), **`hevy_workouts`** (0022), **`hevy_routines`** (0027) |

The Hevy tables and what they hang on, from the foreign keys in `modules/hevy/models.py`:

```mermaid
erDiagram
    users ||--o| hevy_connections : "user_id, cascade"
    hevy_connections ||--o| hevy_api_keys : "user_id, cascade"
    hevy_connections ||--o{ hevy_exercise_links : "user_id, cascade"
    exercises |o--o{ hevy_exercise_links : "exercise_id, checked at commit"
    hevy_connections ||--o{ hevy_workouts : "user_id, cascade"
    workouts ||--o| hevy_workouts : "workout_id, cascade"
    workouts ||--o{ workout_sets : "workout_id, cascade"
    hevy_connections ||--o{ hevy_routines : "user_id, cascade"
    program_days ||--o{ hevy_routines : "program_day_id, cascade"
    programs ||--o{ program_days : "program_id, cascade"
    programs ||--o{ program_versions : "program_id, cascade"
    program_days |o--o{ workouts : "program_day_id, set null"
    program_versions |o--o{ workouts : "program_version_id, set null"
    users ||--o{ workouts : "user_id, cascade"
    users ||--o{ body_measurements : "user_id, cascade"
```

Not drawn: `webhook_events` holds a Hevy event with no key to a user (the user id is in its
payload, `webhook_router._store`); `notifications` claims a Hevy summary by `workouts.id`
(`notifications/models.py`, `HEVY_WORKOUT`); a Hevy body row is a `body_measurements` row with
`source` `hevy`, removed by `BodyMeasurementRepository.delete_source` at a disconnect.

## Jobs and webhooks

All from `entrypoints/worker/settings.py` (`WorkerSettings`) and the files named. "Hevy off" means
`HEVY_ENABLED=false`.

Worker jobs:

| Job | File | Queued by | Job id | While Hevy is off |
| --- | --- | --- | --- | --- |
| `hevy_disconnect` | `modules/hevy/tasks.py` | `DELETE /v1/me/hevy` | `hevy-disconnect:{user}` | runs |
| `hevy_sync_templates` | `modules/hevy/tasks.py` | `PUT /v1/me/hevy`; the cron; an events path with a set without a link (15 minutes late) | `hevy-templates:{user}` | paused |
| `hevy_reproject` | `modules/hevy/tasks.py` | a re-link; the template sync | per change (`hevy_reproject_job_id`) | runs |
| `hevy_backfill` | `modules/hevy/tasks.py` | `PUT /v1/me/hevy` until the import finished; `hevy_sync` while it has not | `hevy-backfill:{user}` | paused |
| `hevy_sync` | `modules/hevy/tasks.py` | the cron only | `hevy-sync:{user}` | not queued |
| `hevy_match_activities` | `modules/hevy/tasks.py` | `sync` after an upsert of a strength activity (`core/jobs.enqueue_hevy_activity_match`) | none | runs |
| `hevy_sync_body` | `modules/hevy/tasks.py` | `PUT /v1/me/hevy`; the cron | `hevy-body:{user}` | paused |
| `hevy_push_routines` | `modules/hevy/tasks.py` | `PATCH /v1/me/hevy` true; `training` after an activation, a new version or a finish; the Hevy jobs that wrote (`queue_push`); `PUT /v1/me/hevy` while the push is on; the cron | `hevy-push:{user}` | paused (training queues nothing) |
| `notify_hevy_workout` | `modules/notifications/hevy_summary.py` | the webhook's apply; the incremental sync for a workout that ended less than 90 minutes before | `notify-hevy:{workout}` | runs |
| `process_webhook_event` | `modules/sync/webhooks.py` | both webhook intakes; the retry cron | `webhook:{event}` | runs; a Hevy event is stored only while Hevy is on, and one processed while it is off ends `ignored` (`webhook.py`, `HevyPausedError`) |
| `backfill`, `incremental_sync`, `strava_disconnect` | `modules/sync/` | Strava connect, the cron, a disconnect | per athlete | (Strava) |
| `notify_new_activity` | `modules/notifications/tasks.py` | a new Strava activity | per activity | (Strava) |
| `purge_user` | `modules/users/lifecycle.py` | account deletion | `purge_user:{user}` | (accounts) |
| `coach_workout_started`, `coach_set_logged`, `coach_rest_over`, `coach_workout_finished` | `modules/notifications/coach.py` | the training routes | | (coach) |
| `ping` | `entrypoints/worker/settings.py` | health | | |

Cron entries:

| Cron | File | When | Does |
| --- | --- | --- | --- |
| `schedule_hevy_sync` | `modules/hevy/tasks.py` | every minute | queues `hevy_sync` for the active connections with `user_id % 15` equal to this minute's slot |
| `schedule_hevy_templates` | `modules/hevy/tasks.py` | hourly at :41 | queues the template sync of the active connections with `user_id % 24` equal to the hour (UTC) |
| `schedule_hevy_body` | `modules/hevy/tasks.py` | hourly at :23 | the same for the body read |
| `schedule_hevy_routines` | `modules/hevy/tasks.py` | hourly at :53 | the same for the routine push, only where it is on |
| `schedule_incremental` | `modules/sync/incremental.py` | :00 and :30 | Strava incremental sync |
| `retry_webhooks` | `modules/sync/webhook_retry.py` | every 5 minutes | pending and failed events of both sources |
| `checkin_tick`, `digest_tick`, `stack_alerts` | `modules/notifications/` | every 5 minutes | check-in prompt, digests, stack alerts |
| `coach_tick` | `modules/notifications/coach.py` | every minute | the coach's timed messages |
| `demo_reset` | `entrypoints/demo/worker.py` | once a day | the demo's reset (demo worker only) |

Every Hevy cron returns 0 and queues nothing while Hevy is off (`deps.enabled`).

Webhook routes (`entrypoints/api/app.py` includes both):

| Route | File | What it does |
| --- | --- | --- |
| `GET`, `POST /webhooks/strava` | `modules/sync/webhook_router.py` | Strava's subscription check and its events |
| `POST /webhooks/hevy` | `modules/hevy/webhook_router.py` | one Hevy delivery: the secret, the body, one stored event, one job; `404` while Hevy is off |

## Screens and bot commands

| Screen or command | Route | Who may open it | Task |
| --- | --- | --- | --- |
| The Hevy card (connect, progress, counts, routine push switch, webhook, disconnect) | `/me/connections` (`web/src/app/(app)/me/connections/page.tsx`, `features/hevy/components/hevy-card.tsx`) | any signed-in user; not rendered while Hevy is off | P9.18 |
| Hevy exercise links | `/me/connections/hevy/exercises` (`app/(app)/me/connections/hevy/exercises/page.tsx`, `links-list.tsx`) | any signed-in user with a connection; the not-found page while Hevy is off | P9.18 |
| The "Hevy" badge in the history | `/training/history` (`features/training/components/history-list.tsx`) | any signed-in user | P9.18 |
| A Hevy workout, read-only, with its skipped sets | `/training/history/[id]`, `/training/workout/[id]` (`workout-summary.tsx`, `skipped-sets.tsx`) | the workout's owner | P9.18 |
| The Hevy block of the sync status | `/sync` (`features/sync/components/hevy-sync.tsx`) | any signed-in user with a connection | P9.18 |
| The Hevy section of the privacy page | `/privacy` (`features/legal/content.ts`) | anyone | P9.18 |
| The Hevy workout summary | a Telegram message from the worker (`notifications/hevy_summary.py`), not a command | the user's linked chat | P9.15 |

No bot command reads or changes Hevy (`modules/chat/` holds none). The public demo shows the badge
and the read-only workout on its seeded Hevy workouts, and no Hevy card (Hevy is off there).

## Acceptance criteria of the phase

From `docs/phases/phase-9-body-and-adaptive-programs.md`. Its `## Evidence` section points at each
test by name; the column below names the main ones.

| Criterion | State | Proven by |
| --- | --- | --- |
| First import equals Hevy's count; importing again changes no row; an edit or a delete at Hevy is mirrored | partly: tests done, owner checks 41 to 43, 53, 54 open | `tests/integration/modules/hevy/test_hevy_backfill.py`, `test_hevy_sync.py`, `tests/fault/test_hevy_edit_then_delete.py` |
| Statistics, PRs and suggestions over an imported history equal the same history logged here | done | `tests/integration/modules/hevy/test_hevy_parity.py` |
| A duplicate webhook is one event, one fetch, one summary; a missed webhook is caught; a killed worker resumes; a 429 burst pauses the import while another user's workouts arrive | done in `make test-fault`; owner check 47 (a real delivery) open | `tests/fault/test_hevy_duplicate_webhooks.py`, `test_hevy_missed_webhook.py`, `test_hevy_worker_restart.py`, `test_hevy_rate_limit_burst.py` |
| A Hevy key is never in a response, an export or a log line; two users never see each other's Hevy data; disconnect deletes every Hevy-sourced row | done (the exercises the links made stay, decided in P9.13, A7); owner check 41 open | `test_hevy_connection.py`, `test_hevy_disconnect.py`, `tests/unit/integrations/hevy/test_hevy_key_hygiene.py`, `tests/integration/modules/users/test_account_lifecycle.py` |
| A gym session in Hevy and on Strava counts as one session | done (a cardio-only Hevy workout and its run count as two) | `tests/integration/modules/stats/test_one_session_once.py`, `test_hevy_strava_match.py` |
| Routine push: a second push with nothing changed calls nothing, a changed suggestion updates only its day, a workout from a pushed routine counts as its day; off writes nothing | done in tests; owner checks 49 to 51 open | `test_hevy_routine_push.py`, `test_hevy_routine_backlink.py` |
| Shortcut payload twice stores each sample once; `export.zip` of 100k records in bounded memory | not started (P9.2, P9.3); the idempotent sample key exists (P9.1) | `tests/integration/modules/body/test_body_api.py` (the sample key only) |
| Trend weight, TDEE estimate and proposals match hand-computed fixtures | partly: trend weight (P9.1); TDEE and proposals not started | P9.1's tests under `tests/unit/modules/body/` and `tests/integration/modules/body/` |
| No program or target change without approval …; every change is versioned and revertible | partly: versions and revert done (P9.4); approval not started (P9.5) | `tests/integration/modules/training/test_program_versions.py`, `test_program_versions_api.py` |
| Calorie targets never below BMR, deficit ≤ 25 %, loss ≤ 0.75 %/week | not started (P9.6) | none |

## Owner checks

Rows 39 to 54 of [operations.md, "Owner checks"](../operations.md#owner-checks). Every one is
**PENDING** on `3f54acf`; no agent fills them in. Checks 43, 47, 49, 50, 52 and 53 write test data
into the owner's real Hevy account, and each row says so.

| # | Check | State |
| --- | --- | --- |
| 39 | Phase 9 migrations deployed (the two queries before `make deploy`, then the deploy) | open |
| 40 | Hevy on in production (`HEVY_ENABLED=true` in `.env.prod`) | open |
| 41 | The real key connects; no answer holds it | open |
| 42 | Imported count equals Hevy's count | open |
| 43 | An edit and a delete at Hevy are mirrored | open |
| 44 | Built-in map coverage | open |
| 45 | `/webhooks/hevy` answers 401 from outside | open |
| 46 | The key page and the webhook form on hevy.com | open |
| 47 | Webhook saved at Hevy; a real workout arrives once, with its summary | open |
| 48 | `make public-check` after the Hevy deploy | open |
| 49 | Routines in the Hevy app | open |
| 50 | The push against the real API | open |
| 51 | Hevy's per-account limits (recorded when they happen) | open |
| 52 | Body list: order, delete, units | open |
| 53 | Events feed: order, `since`, a removed template | open |
| 54 | A workout without `end_time` | open |

## Findings

What the writer found wrong and did not fix. Known and carried already by
`docs/tasks/M3-web-display-fixes-from-the-hevy-checkpoint.md`, so not counted here: the links
page's filter labels overlap at 375 px; a workout's summary runs the duration into the volume; the
dark theme's "POWERED BY" is nearly invisible; the progress page's `LIFT_CHART_ID` anchor; the Hevy
screenshots' names. Known too, and fixed by the lead: line 25 of the phase file ("after the P9.10
gate").

| # | Where | What | Suggested next step |
| --- | --- | --- | --- |
| 1 | `src/trainsync/modules/hevy/tasks.py` lines 270 and 323; `src/trainsync/core/jobs.py` line 78 | The docstring of `hevy_sync` says it is queued "by P9.15's webhook", the comment on `hevy_sync_job` says the webhook "must be able to queue the sync again", and the comment on `hevy_sync_job_id` says "one id for the cron and the webhook". Nothing but the cron queues it: `enqueue_hevy_sync` is called only in `schedule_hevy_sync` (line 341). The webhook applies its one workout (`webhook.py`), as architecture flow 1d, step 6 says. | Correct the docstring and the comment. |
| 2 | `docs/architecture.md` line 338 | "Open Food Facts (`nutrition/off_client.py`, the only module that calls it)": the file does not exist. The client is `src/trainsync/integrations/openfoodfacts/client.py`. | Point the sentence at the integration. |
| 3 | `src/trainsync/core/crypto.py` line 1 | The module docstring says "Encryption of OAuth tokens at rest". `TokenCipher` also encrypts every Hevy API key (`modules/hevy/router.py`, `connect`; `access.py` decrypts). | Widen the docstring. |
| 4 | `src/trainsync/modules/hevy/apply.py` line 89 and `routine_repository.py` line 272 | Two different dataclasses in one package are both named `Written`: what an apply wrote to a workout, and what a routine write leaves on its row. A reader of `routine_push.py` or a search for `Written` meets both. | Give one of them a more specific name. |
| 5 | Every arq job, for example `hevy_backfill(ctx: dict[str, Any], user_id: int)` in `modules/hevy/tasks.py` | `CLAUDE.md` says "No `Any` in public signatures". Each job function takes arq's context as `dict[str, Any]`; the Strava, notification and users jobs do the same. It is arq's form, and mypy is green. | The owner decides whether the rule names this as an exception. |
| 6 | `docs/guide/README.md` line 5 and `docs/conventions/agent-workflow.md` line 50 | Both say `code-tour.md` "does not exist yet". This checkpoint's commit creates it. | Drop the sentence. |
| 7 | `src/trainsync/modules/hevy/router.py`, `switch_push`; `routine_push.py`, `run_push` and `queue_push` | Switching the routine push on can be lost. Seen in the walk: activating a program queued a push (`training/routes/workout_common.py`, `queue_routine_push`); `PATCH /v1/me/hevy {"push_routines": true}` committed while that job ran, and its enqueue was refused because the job id `hevy-push:{user}` was taken (`hevy_push_routines_set`, `push_enqueued: false`, 23:40:06.377). The running job had read the switch before the commit and ended `off` (`hevy_routines_off`, 23:40:06.379). `run_push` returns `off` before it compares the data version, and the switch is not a versioned table, so no re-run follows. Nothing was sent until the next trigger; the daily cron would be the next. `queue_push`'s docstring says a push that is "queued, deferred or running … reads the change", and flow 1g, step 2 of the architecture relies on it. No test covers a switch-on during a running push. | A task: a test that switches on while a push runs, then the fix. |
| 8 | `fake_hevy/seed.py`, `BUILTIN_TEMPLATES`; `modules/hevy/builtin_map.json` | `fake_hevy` seeds 11 built-in templates; 6 of the map's 65 template ids are among them. `template_for` gives a built-in exercise its mapped template, so a routine with any of the other 59 is refused by the fake with `400 Invalid exercise_template_id` (`fake_hevy/app.py`, `create_routine`). In the walk a generated 4-day program got its folder and four refused routines (`hevy_routines_pushed`: `refused` 4; `GET /v1/me/hevy`: `routines.errors` 4). The real Hevy has every built-in template, so this is the local stack only, but the owner cannot see a working routine push there with a generated program. | Seed the map's templates in `fake_hevy`, or say in README how to try the push locally. |

## Shortcuts and debts

What the code does in a simpler form than the design names, each as the code has it. None has a
task yet; the lead reported each to the owner in P9.19's brief ("Risks and open questions", O).

- A Hevy job that ends on an unexpected error is not tried again: `tasks.py` re-raises it, and arq
  repeats a job only after `Retry` (the comment on `hevy_reproject_job`). The next sync or the next
  daily run picks the work up; a failed re-projection waits for the next re-link or template sync.
- The routine folder is never renamed: `HevyClient` has `create_routine_folder` and no update
  (`integrations/hevy/client.py`), so a renamed program keeps its folder's first title
  (`routine_push._folder`).
- Nothing is ever deleted at Hevy: routines of removed days stay there and count as unmanaged
  (`routine_repository.counts`). Hevy's API has no delete (ADR 0040).
- Hevy workouts cannot be changed here (`workout_common.get_writable_or_404`); editing them from
  trainsync is ADR 0041, still "proposed".
- A cardio-only Hevy workout and its Strava run count as two sessions: the match takes only
  `STRENGTH_SPORT_TYPES` (`activities/models.py`; `hevy/match.py`).
- The database engine is made without `hide_parameters` (`core/db.py`, `create_engine`), so the text
  of a database error can hold a statement's parameters, such as a key's ciphertext.
- A key rotation cannot re-encrypt Hevy keys: the old `TOKEN_ENCRYPTION_KEY` stays until every Hevy
  user saved their key again (`docs/operations.md`, "Rotating secrets"; `TokenCipher` decrypts with
  any listed key).

## Questions for the owner

1. Hevy is built and tested against `fake_hevy` only. May owner checks 43, 47, 49, 50, 52 and 53
   write test data into your real Hevy account, as their rows describe?
2. Exercises that the links made stay after a disconnect (P9.13, A7, decided for you by the lead),
   while the phase says "disconnect deletes every Hevy-sourced row". Is that what you want?
3. ADR 0041 (editing a Hevy workout from trainsync) is "proposed". Should it be decided before
   Phase 9 goes on, or left for later?
4. Findings 1 to 8 and the debts above: which become tasks, and in which order against P9.2?

## How this guide was checked

Every statement names its file; each was read at `3f54acf`. The runs, on 2026-12-13 (UTC), one at a
time, with the logs in the writer's scratch folder (not committed):

- `MSYS_NO_PATHCONV=1 make verify-linux` on a `git clone --no-hardlinks` checked out at `3f54acf`,
  23:25:42 to 23:39:21: OK. ruff (880 files formatted), the 4 import contracts kept, mypy (323
  files), unit 1811 passed, integration 764 passed (the wall-clock stats test among them), coverage 98 %.
- The stack, not `make compose-up` as it stands: that starts the owner's project `trainsync` and
  merges the owner's git-ignored `docker-compose.override.yml`. Instead, from the clone:
  `docker compose -p trainsync-guide -f docker-compose.yml -f <a file that only renames the images>`
  with an empty env file, `HEVY_ENABLED=true OPENFOODFACTS_ENABLED=false`, and the host ports
  28000 (API), 28001 (fake_strava), 28002 (fake_hevy), 28003 (web), 28004 and 28005 (Postgres,
  Redis), 29100 and 29101 (metrics). The renamed images kept the owner's `trainsync:dev` and
  `trainsync-web:dev` as they were. Up 23:39:34 to 23:39:59; the owner's password set with
  `cli owner set-password --stdin`.
- An API walk as the owner, 23:40:01 to 23:41:39: before connect `404 hevy_not_connected`;
  `fake-hevy-key-999` → `422 invalid_key`; `fake-hevy-key-1` → `201`, user `ada_1`; the import
  finished in 2 s, 5 pages; `/v1/sync/status` `hevy.workouts` 40, equal to `fake_hevy`'s
  `GET /v1/workouts/count` (40); links 12 (2 created, 1 untracked, 3 pending); a `DELETE` and a
  finish of a Hevy workout → `409 managed_by_hevy`; `POST /v1/me/hevy/webhook-secret` → `201`, the URL
  `http://localhost:28000/webhooks/hevy`; a workout added in `fake_hevy` and its webhook sent by
  `fake_hevy` → `200`, the same delivery again → `{"status": "duplicate"}`, without `Authorization`
  → `401 unauthorized`; the worker's `webhook_processed` `applied`, the workout imported (40 → 41),
  `notify_hevy_workout` ended `disabled` (no Telegram chat); the routine push as in findings 7 and
  8 (a second try, 23:42:02 to 23:43:37, without the race: folder made, 4 routines refused); a
  `PATCH` with a string → `422 invalid_request`; `DELETE /v1/me/hevy` → `202`, then `404`, and no
  Hevy workout left. `fake_hevy` was reset after each walk.
- In a browser: `web/e2e/hevy.spec.ts` in the Playwright container against this stack
  (`E2E_BASE_URL=http://localhost:28003`), 23:44:04 to 23:44:43: 1 passed (connect, import, the
  badge, the read-only workout, a re-link that lowers the tonnage, axe and no sideways scroll in
  both themes, disconnect). Then the screenshot test "Hevy screens for a user connected to
  fake-hevy" with `SCREENSHOTS_DIR`: 1 passed; the writer looked at the card, the sync block and a
  Hevy workout (375 and 1280 px). Not committed. The worker log held no `error` line. Stack, volumes,
  network and image tags removed at 23:45:19.
- `mermaid.parse` (mermaid 11.17.2 with jsdom, in `node:22-alpine`) on the 3 diagrams of
  `code-tour.md` and the 2 of this file: all parse. Not rendered: the owner looks at them on GitHub.

Not run, and why:

- The Telegram bot and the Hevy summary message: the stack has no bot token, so the summary ended
  `disabled`. No real Telegram account may be used.
- Anything against the real Hevy API: owner checks 39 to 54.
- In a browser, steps 9 to 12 of "Try it" (the push switch, the webhook block, the Sync page and `/privacy`) were not clicked: the push and the webhook secret were walked through the API, and the Sync page was seen in a screenshot only.
- `make test-fault`, `make web-verify`, `make prod-check`, `make demo-check`: P9.19's dev run and QA
  ran them green on `3f54acf` (`docs/log/P9.19.md`, `docs/log/P9.19-qa.md`); this run did not repeat them.
