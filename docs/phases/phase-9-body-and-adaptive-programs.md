# Phase 9 — Body composition, Apple Health and adaptive programs

Goal: body measurements flow in automatically (Xiaomi S400 → Xiaomi Home → Apple Health →
iOS Shortcut → trainsync), and programs and nutrition targets adapt to measured progress through
proposals the owner approves — rule-based by default, LLM-assisted only when an API key exists.

Added on 2026-12-08 (ADR 0040): gym sessions logged in the Hevy app flow in per user through the
user's own Hevy API key (workouts, edits, deletions, body measurements), and the active program
flows back to Hevy as routines with the suggested weights, so the statistics, the progression and
the adaptive engine work for someone who logs in Hevy.

## Tasks
1. Body measurements model (weight, body fat, lean mass, height; source; trend weight; goals).
2. Apple Health ingest endpoint with a scoped token + step-by-step iOS Shortcut guide.
3. Apple Health `export.zip` history import (streaming, background job).
4. Program versioning: every manual or automatic change is a version with a diff; revert.
5. Adaptive training engine: weekly review → proposals with reasons; approve/reject; optional
   auto-apply for minor changes.
6. Adaptive nutrition targets from intake + trend weight, with hard guard rails.
7. Optional LLM layer that drafts and explains proposals, always validated by the rules.
8. Web progress hub: body composition charts, goals, relative strength, program timeline,
   proposals inbox with diff view.
9. Bot: weekly review with approve/reject buttons; neutral body-data messages.

Hevy (task files P9.11–P9.19; planned after the P9.10 gate, built before it under the owner's delegation of 2026-12-08, with P9.1 and P9.4, which P9.16 and P9.17 need; P9.11–P9.15 need nothing from tasks 1–9):

10. Hevy client (budget for the shared IP limit, retries, breaker) and `fake_hevy`.
11. Connection per user with the user's own API key, encrypted; disconnect deletes Hevy data.
12. Exercise links: Hevy templates ↔ trainsync exercises (built-in map, auto-created, re-link).
13. Workout import: raw + projection, first import and incremental sync from the events feed,
    Hevy workouts read-only.
14. Webhook, workout summary in Telegram, and one count for a session that is also on Strava.
15. Body measurements from Hevy into the Phase 9 model (lowest precedence).
16. Active program → Hevy routines with rep ranges and suggested weights; routine → program day.
17. Web: connection card, exercise links, Hevy badge on workouts, sync and privacy pages.
18. Hevy gate.

## Owner's direction of 2026-12-19

The owner's words, in the lead's session of 2026-12-19: "dont do a lot of work on telegram bot just
continue to hevy and after that we follow to user progress and we will update the user fitness rutin and
fitness program.and We made return to user to progress . weigt is up like that. and we update the user
program. Also calorie tracktion is needed if user just enter the makros vitamins and supplements like
kreatin bcaa togat ali, boron magnazium. focus on that also user can use the site when he in gym. can enter
weights, reps to program after start workout.and a count down for between sets. and handle other bussiness"

How the lead reads it, item by item, with what exists today. Each reading can be turned round by the owner.

1. **The bot.** No new bot feature in what is left of Phase 9 or in what the lead proposes after it: the
   web app is where a feature is shown ("Checkpoints" allows a screen or a bot command). The bot's existing
   messages stay and are kept working; P9.9, the last bot task, is closed.
2. **Hevy.** Built (P9.11 to P9.19) and merged into `main` with pull request #16. What is left needs the
   owner: owner checks 39 to 54 with the real Hevy account, and the deploy. The lead asked the owner on
   2026-12-19 whether "continue to hevy" means more than that.
3. **Progress, the program updated from it, and the user told how they are doing ("weight is up").** The API
   is built: trend weight and goals (P9.1), program versions (P9.4), the weekly review with its proposals
   (P9.5), calorie and protein targets (P9.6), drafts and explanations (P9.7), the bot's weekly message (P9.9).
   Its screens are P9.8. **Decided by the lead under the delegation: P9.8 goes before P9.3**, and the
   `export.zip` upload of P9.8, item 5, is split off into P9.20, after P9.3 and P9.8. P9.3's plan run, which
   had started before this, is taken to Gate 1; its contracts wait until P9.8 is closed. At P9.3's Gate 1 its brief's
   "Shown in" names P9.20 in place of P9.8, item 5.
4. **Calorie tracking with macros alone, vitamins and supplements** (creatine, BCAA, tongkat ali, boron,
   magnesium are the owner's examples). Not built: the food log takes a food and its grams (kcal, protein,
   carbs, fat and sugars per 100 g, `modules/nutrition/models.py`); there is no entry of macros without a
   food, no vitamin and no supplement. New tasks, a backend task and its screen, with a decision record
   first, since they add tables and routes. Outside the delegation until the owner says otherwise. Questions
   asked on 2026-12-19: what "just enter the macros" means, what a supplement entry holds, and whether
   these tasks come into Phase 9 before its gate or open Phase 10.
5. **In the gym: weights and reps after starting a workout, and a countdown between sets.** Built in Phase 8
   (2026-10-19): `/training/workout/[id]`, `web/src/features/training/components/workout-screen.tsx` and
   `rest-timer.tsx` (a full-screen ring, -/+15 s, skip, a bar while hidden, a notification). Not deployed yet
   (README, "Status", Phase 7). The owner was asked to try it and say what is missing.
6. **"Handle other business"**: the rest of Phase 9 (P9.3, P9.20, P9.10) and its checkpoint, as before.

Order from 2026-12-19: P9.8; the nutrition tasks of item 4, once the owner has answered where they go;
P9.3; P9.20; P9.10 and the checkpoint.

At P9.8's Gate 1 (2026-12-19) the lead split it in two, on its plan's advice (`docs/log/P9.8-brief.md`, A1): P9.8 keeps
the charts, the goals and the program versions; P9.21 takes the proposals inbox, the targets, the Apple Health page,
the switch for minor changes and the privacy page. The order becomes: P9.8; P9.21; the nutrition tasks; P9.3; P9.20;
P9.10.

## Acceptance criteria
- Shortcut payload sent twice stores each sample once (test); `export.zip` of 100k records
  imports in bounded memory (test with generated fixture).
- Trend weight, TDEE estimate and proposals match hand-computed fixtures.
- No program or target changes without approval unless auto-apply is enabled and the change is
  classified minor (test). Every change is versioned and revertible (test).
- Calorie targets never below BMR, deficit ≤ 25 %, planned loss ≤ 0.75 % body weight/week (tests).

Hevy:
- The first import ends with as many workouts as Hevy's `GET /v1/workouts/count`; importing again
  changes no row; an edit or a delete at Hevy is mirrored by the next sync (tests against
  `fake_hevy`, and an owner check on the real account).
- Statistics, PRs and suggestions over an imported history equal the same history logged through
  `/v1/training` (test).
- A duplicate webhook is one event, one fetch and one summary; a missed webhook is caught by the
  incremental sync; a worker killed mid-import resumes without duplicates; a 429 burst pauses the
  import while another user's fresh workouts still arrive (`make test-fault`).
- A Hevy key is never in a response, an export or a log line; two users never see each other's
  Hevy data; disconnect deletes every Hevy-sourced row of that user (tests).
- A gym session that is in Hevy and on Strava counts as one session (test).
- With routine push on, a second push with nothing changed makes no Hevy call, a changed
  suggestion updates only its day's routine, and a workout from a pushed routine counts as that
  program day (tests); with it off nothing is ever written to Hevy (test).

## Evidence

The Hevy criteria only (tasks 10 to 18, P9.11 to P9.19), recorded at the Hevy gate on
2026-12-13. The other criteria get their evidence at the phase's own gate.

Everything the repository can prove about Hevy is proven by a test that runs in CI, against
`fake_hevy` or respx; no test calls the real Hevy API. What only the owner's real Hevy account can
show is an owner check in [operations.md → Owner checks](../operations.md#owner-checks), rows 39
to 54. Each stays **PENDING** until the owner runs it and pastes the output; none is filled in
here. Their answers go into ADR 0040's "Open points". Paths are under `tests/` unless they start
with `web/`.

Hevy criteria:

| Criterion | Proven by | Owner check |
|---|---|---|
| The first import ends with as many workouts as Hevy's count; importing again changes no row; an edit or a delete is mirrored by the next sync | `integration/modules/hevy/test_hevy_backfill.py::test_the_first_import_matches_the_fake_s_count` (against the client's `workout_count`), `::test_importing_again_changes_no_row`; `integration/modules/hevy/test_hevy_sync.py::test_a_removed_set_and_a_changed_weight_show_exactly_the_new_sets`, `::test_a_deleted_workout_leaves_no_row`, `::test_an_edit_and_a_delete_in_one_read_end_deleted`; `fault/test_hevy_edit_then_delete.py::test_a_workout_edited_and_deleted_between_two_syncs_ends_deleted` | **PENDING**: 41, 42, 43; for the real events feed, 53 and 54 |
| Statistics, PRs and suggestions over an imported history equal the same history logged here | `integration/modules/hevy/test_hevy_parity.py::test_an_imported_history_reads_like_the_same_history_logged_here` | none |
| A duplicate webhook is one event, one fetch and one summary; a missed webhook is caught by the sync; a killed worker resumes without duplicates; a 429 burst pauses the import while another user's workouts arrive (`make test-fault`) | `fault/test_hevy_duplicate_webhooks.py::test_one_delivery_three_times_is_one_event_one_fetch_one_summary`; `fault/test_hevy_missed_webhook.py::test_the_sync_imports_a_workout_whose_webhook_never_came_and_sends_its_summary_once`; `fault/test_hevy_worker_restart.py::test_a_killed_worker_resumes_the_import_from_its_cursor`; `fault/test_hevy_rate_limit_burst.py::test_the_import_pauses_at_the_budget_while_another_user_s_sync_runs`, `::test_a_429_closes_the_window_for_both_until_it_ends`; also `fault/test_hevy_key_revoked.py::test_a_key_revoked_mid_import_stops_the_import_and_marks_the_connection`. The fault suite has 19 tests, 7 of them in the six Hevy files | **PENDING**: 47 (one real delivery, one summary) |
| A Hevy key is never in a response, an export or a log line; two users never see each other's Hevy data; disconnect deletes every Hevy-sourced row of that user | key: `integration/modules/hevy/test_hevy_connection.py::test_no_answer_holds_the_key`, `::test_no_log_line_holds_the_key`, `::test_the_stored_key_is_encrypted`; `unit/integrations/hevy/test_hevy_key_hygiene.py::test_api_key_is_in_no_log_line_and_no_error_text`; `integration/modules/users/test_account_lifecycle.py::test_export_has_every_row_of_mine_and_no_secret`. Two users, all under `integration/modules/hevy/`: `test_hevy_connection.py::test_each_user_sees_only_their_own_connection`, `test_hevy_exercise_links.py::test_lists_and_counts_never_show_another_user_s_links`, `test_hevy_backfill.py::test_two_users_import_only_their_own_history`, `test_hevy_sync.py::test_one_user_s_sync_writes_nothing_of_another_user_s`, `test_hevy_read_only.py::test_another_user_s_hevy_workout_is_404`, `test_hevy_webhook_processing.py::test_each_delivery_is_fetched_with_its_user_s_key_and_writes_only_their_rows`, `test_hevy_body.py::test_one_user_s_run_never_touches_another_user_s_rows`, `test_hevy_workout_answers.py::test_the_skip_counts_are_read_for_the_caller_only`. Disconnect: `integration/modules/hevy/test_hevy_disconnect.py::test_delete_marks_disconnecting_and_drops_the_key_at_once`, `::test_the_job_removes_only_this_user_s_connection`, `::test_the_job_removes_the_user_s_hevy_body_measurements_and_nothing_else`; `integration/modules/users/test_account_lifecycle.py::test_delete_account_stops_hevy_at_once`, `::test_delete_ends_access_at_once_and_the_purge_removes_everything`. The exercises the links made stay after a disconnect (ADR 0040, "Leaving"; decided for the owner in P9.13, A7) | **PENDING**: 41 (no answer holds the real key) |
| A gym session that is in Hevy and on Strava counts as one session | `integration/modules/stats/test_one_session_once.py::test_a_linked_twin_counts_as_its_workout_and_one_outside_the_window_on_its_own`, `::test_the_summary_counts_one_session_and_endurance_keeps_the_twin`; `integration/modules/hevy/test_hevy_strava_match.py::test_strava_first_the_apply_links_and_hevy_first_the_job_links`; `integration/modules/notifications/test_notifications.py::test_an_activity_a_hevy_workout_links_to_is_not_announced`, `::test_an_activity_a_hevy_workout_would_link_to_is_not_announced`. Known limit: a cardio-only Hevy workout and its Strava run count as two (P9.15, R9) | none |
| With routine push on, a second push with nothing changed makes no Hevy call, a changed suggestion updates only its day's routine, and a workout from a pushed routine counts as that program day; with it off nothing is ever written to Hevy | `integration/modules/hevy/test_hevy_routine_push.py::test_a_second_push_with_nothing_changed_makes_no_hevy_call`, `::test_with_push_off_nothing_is_ever_sent`; `integration/modules/hevy/test_hevy_routine_backlink.py::test_an_imported_workout_that_raises_a_suggestion_updates_only_its_day`, `::test_a_workout_from_a_pushed_routine_has_its_day_and_the_rotation_moves_on` | **PENDING**: 49, 50, 51 |

Hevy tasks:

| Task | Proven by | Owner checks |
|---|---|---|
| P9.11 client and `fake_hevy` | `unit/integrations/hevy/` (budget, breaker, errors, every method, the client against the fake, key hygiene, metrics, settings); `unit/fake_hevy/`; ADR 0040 | none; the real API's answers: `docs/research/hevy-real-api-observations.md` |
| P9.12 connection per user | `integration/modules/hevy/test_hevy_connection.py`, `test_hevy_access.py`, `test_hevy_disconnect.py`; `unit/modules/hevy/test_hevy_key_shape.py`; `integration/migrations/test_hevy_migration.py`; `integration/modules/users/test_account_lifecycle.py` | **PENDING**: 40, 41 |
| P9.13 exercise links | `integration/modules/hevy/test_hevy_exercise_links.py`, `test_hevy_template_sync.py`, `test_hevy_template_schedule.py`; `unit/modules/hevy/test_builtin_map.py`, `test_mapping.py`, `test_template_decisions.py`; `integration/migrations/test_hevy_links_migration.py` | **PENDING**: 44 |
| P9.14 workout import | `integration/modules/hevy/test_hevy_backfill.py`, `test_hevy_sync.py`, `test_hevy_apply.py`, `test_hevy_reproject.py`, `test_hevy_read_only.py`, `test_hevy_parity.py`, `test_hevy_sync_schedule.py`, `test_hevy_sync_status.py`, `test_hevy_workout_answers.py`, `test_hevy_writers_take_turns.py`; `integration/integrations/hevy/test_hevy_redis.py`; `unit/modules/hevy/test_projection.py`; `fault/test_hevy_worker_restart.py`, `test_hevy_rate_limit_burst.py`, `test_hevy_key_revoked.py`, `test_hevy_edit_then_delete.py`; `integration/migrations/test_hevy_workouts_migration.py` | **PENDING**: 42, 43, 53, 54 |
| P9.15 webhook, summary, one session once | `integration/modules/hevy/test_hevy_webhook_intake.py`, `test_hevy_webhook_processing.py`, `test_hevy_webhook_secret.py`, `test_hevy_strava_match.py`; `integration/modules/notifications/test_hevy_summary.py`; `integration/modules/stats/test_one_session_once.py`; `unit/modules/hevy/test_webhook_secret.py`; `unit/fake_hevy/test_fake_hevy_webhook.py`; `fault/test_hevy_duplicate_webhooks.py`, `test_hevy_missed_webhook.py`; `integration/migrations/test_hevy_webhook_migration.py`; `make prod-check` (the `Authorization` canary) | **PENDING**: 45, 47, 48 |
| P9.16 body measurements from Hevy | `integration/modules/hevy/test_hevy_body.py`, `test_hevy_body_schedule.py`; `integration/modules/body/test_body_hevy_days.py`; `unit/modules/hevy/test_body_values.py`; `integration/migrations/test_hevy_body_migration.py` | **PENDING**: 52 |
| P9.17 routine push | `integration/modules/hevy/test_hevy_routine_push.py`, `test_hevy_routine_backlink.py`, `test_hevy_push_switch.py`; `unit/modules/hevy/test_routine_pacing.py`, `test_routine_payload.py`; `integration/migrations/test_hevy_routines_migration.py` | **PENDING**: 49, 50, 51 |
| P9.18 web | `web/tests/hevy-card.test.tsx`, `hevy-errors.test.ts`, `hevy-links.test.tsx`, `hevy-workouts.test.tsx`; `web/e2e/hevy.spec.ts` (CI's `e2e` job) | **PENDING**: 46 |
| P9.19 gate | This section; operations.md ("Before the first Phase 9 deploy", the rollback table, "Hevy", owner checks 39 to 54); `docs/hevy-setup.md`; ADR 0040 ("Built differently", "Open points"); diagrams 1, 2, 3, 5b, 21, 25, 36, 37, 39 and 40; the demo's Hevy workouts (`unit/entrypoints/demo/test_demo_seed.py`, `integration/entrypoints/demo/test_demo_reset.py`, `make demo-check`); README | **PENDING**: 39 |

The automated gates of the Hevy part ran green on the P9.19 tree on 2026-12-13 (`docs/log/P9.19.md`):
`make verify` (as `make verify-linux`: unit 1811, integration 764), `make test-fault` (19, the
seven Hevy tests among them), `make web-verify` (in a `node:22-alpine` container: 751 tests),
`make web-e2e` (through a container harness: 15 passed, the four screenshot tests skipped),
`make prod-check`, `make demo-check`, and `mermaid.parse` of every changed diagram. CI runs them on
`hevy`'s pull request.

**Phase 9 is not ticked in README Status**: tasks 3, 8 and 10 (P9.3, P9.8, P9.10) are
not done (P9.5, P9.6 and P9.7 were closed on 2026-12-16, P9.9 and P9.2 on 2026-12-17, their reports are
`docs/log/P9.5-qa.md`, `docs/log/P9.6-qa.md`, `docs/log/P9.7-qa.md`, `docs/log/P9.9-qa.md` and
`docs/log/P9.2-qa.md`), and the owner
checks 39 to 54 (Hevy) and 55 to 67 (Apple Health) are open. The Hevy part is built and tested; it waits
for the owner checks.
