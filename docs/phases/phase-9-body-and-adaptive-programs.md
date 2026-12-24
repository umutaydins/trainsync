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

Recorded at two gates: the Hevy criteria (tasks 10 to 18, P9.11 to P9.19) at the Hevy gate on 2026-12-13, the
others (tasks 1 to 9) at the phase's own gate, P9.10, on 2026-12-23.

Everything the repository can prove is proven by a test, against the fakes, respx or made-up files; no test calls
the real Strava, Hevy, Telegram or Anthropic API, and none has seen a real iPhone, a real export or the real
server. What only the owner's accounts and devices can show is an owner check in
[operations.md → Owner checks](../operations.md#owner-checks): rows 39 to 54 for Hevy, 55 to 67 for Apple Health
by the Shortcut, 68 to 75 for the Apple Health export. Each stays **PENDING** until the owner runs it and pastes
the output; none is filled in here. The Hevy answers go into ADR 0040's "Open points". Paths are under `tests/`
unless they start with `web/`.

### Body composition, Apple Health and adaptive programs

| Criterion | Proven by | Held in part, or by the owner |
|---|---|---|
| A Shortcut payload sent twice stores each sample once; an `export.zip` of 100k records imports in bounded memory | `integration/modules/apple_health/test_health_ingest.py::test_a_morning_of_every_kind_is_stored_once_as_its_user_s`, `::test_a_window_of_three_days_that_moves_by_one`; `unit/modules/apple_health/test_export_memory.py::test_100k_records_are_read_under_a_bound_that_does_not_grow_with_the_file`; `integration/modules/apple_health/test_health_import_read.py::test_the_same_export_again_inserts_nothing` | The memory test measures the read of the file into the staging file, not the write to PostgreSQL after it, which goes in batches (`import_job.py`) and whose memory no committed test measures. QA's probe of the whole import, the write among it, grew by 6.5 MiB at 100k records ([QA report](../log/P9.10-qa.md), "Acceptance coverage"). The test does not see a leak under about 6 MiB. **PENDING**: 63 (a real Shortcut), 69 and 70 (a real export, and the worker's memory while it is read) |
| Trend weight, TDEE estimate and proposals match hand-computed fixtures | Trend: `unit/modules/body/test_trend.py::test_one_step_per_day_with_a_weight_and_no_point_for_a_gap`, `::test_the_changes_at_the_end_of_the_range`. Estimate: `unit/modules/nutrition/test_expenditure.py::test_one_window_is_the_intake_minus_the_slope_of_the_weight`, `::test_the_windows_are_smoothed_from_the_oldest_on`. A program's proposals: `unit/modules/proposals/test_rules_exercises.py::test_two_sessions_below_the_minimum_deload`; `integration/modules/proposals/test_review_inputs.py::test_a_stalled_lift_from_its_rows_to_the_approved_version`. Targets: `unit/modules/proposals/test_targets.py::test_the_targets_with_their_numbers`; `integration/modules/proposals/test_target_inputs.py::test_from_the_rows_to_the_proposed_targets` | none |
| No program or target changes without approval unless auto-apply is enabled and the change is classified minor; every change is versioned and revertible | Approval: `integration/modules/proposals/test_program_review.py::test_with_auto_apply_off_nothing_is_applied`, `::test_with_auto_apply_on_only_minor_firings_are_applied`; `unit/modules/proposals/test_minor.py::test_no_other_kind_is_minor`; `integration/modules/proposals/test_proposals_api.py::test_reject_changes_nothing`, `::test_approve_all_writes_one_engine_version`. Targets, never without the user: `integration/modules/proposals/test_nutrition_review.py::test_auto_apply_leaves_the_targets_to_the_user`. Versions: `integration/modules/training/test_program_versions.py::test_an_edit_writes_one_version_with_the_new_content`. Revert: `integration/modules/training/test_program_versions_api.py::test_revert_restores_the_snapshot_as_a_new_version`; `integration/modules/proposals/test_proposals_api.py::test_an_engine_version_is_reverted_by_p9_4`. A target's way back: `integration/modules/proposals/test_nutrition_proposals.py::test_the_target_before_is_the_way_back` | Whole for programs. **In part for calorie and protein targets**: they have no versions. An approved target is held by its proposal, whose `before` is the way back (ADR 0046); a target that the user types over another leaves no history |
| Calorie targets never below BMR, deficit ≤ 25 %, planned loss ≤ 0.75 % body weight a week | `unit/modules/proposals/test_targets.py::test_each_limit_on_its_bound_and_one_past_it`; `unit/modules/proposals/test_targets_property.py::test_every_limit_holds_on_every_proposal` | The limits hold for the numbers the app has (the estimate, the computed BMR), not for the person (ADR 0046, "Consequences"). A target that the user types is not judged by the rules |

All hand computations but one stand in the test files: the comments above `TRENDS` in `test_trend.py`; the docstring of
`test_expenditure.py` and the comments at its cases; the persons in the docstring of `test_targets.py`; the
docstrings of the tests in `test_rules_exercises.py` (its head names Epley's formula) and of
`test_from_the_rows_to_the_proposed_targets`. One stands in the code: that of `test_the_targets_with_their_numbers`
is in the comments above `KCAL_CHANGE_EXAMPLE` and `PROTEIN_CHANGE_EXAMPLE` in
`src/trainsync/modules/proposals/nutrition/changes.py`, and the test imports its expected values from there.

Tasks. A file named whole holds tests of that task alone; of a file that several tasks share, the tests are named.

| Task | Proven by | Owner checks |
|---|---|---|
| P9.1 body measurements, trend, goals | `unit/modules/body/test_trend.py`, `test_lean_mass.py::test_the_four_cases_of_the_fixture`; `integration/modules/body/test_body_api.py::test_the_same_measurement_twice_is_one_row`; `unit/modules/stats/test_projection.py::test_a_weight_goal_answers_fixture_a`; `integration/modules/stats/test_goal_progress.py::test_a_weight_goal_follows_the_trend_weight`, `::test_only_the_owner_reads_a_goal_s_progress`, `test_goals_api.py`; `integration/migrations/test_body_measurements_migration.py` | none |
| P9.2 Shortcut ingest | `integration/modules/apple_health/test_health_ingest.py`, `test_health_ingest_refusals.py`, `test_health_ingest_at_once.py`, `test_health_token.py`, `test_health_token_scope.py::test_a_health_token_opens_the_ingest_and_no_other_route`; `unit/modules/apple_health/test_guide.py`; `integration/migrations/test_apple_health_migration.py`; `make compose-smoke` (the guide's command) | **PENDING**: 55 to 67. The task's last criterion, a real Shortcut, is check 63 alone |
| P9.3 import of an export | `integration/modules/apple_health/test_health_import_open.py`, `test_health_import_read.py`, `test_health_import_upload.py::test_a_piece_that_breaks_off_counts_nothing_and_the_upload_goes_on`, `::test_a_piece_sent_again_changes_nothing`, `test_health_import_files.py`, `test_health_import_sweep.py`, `test_health_import_locks.py`, `test_health_import_token_scope.py`; `unit/modules/apple_health/test_export_memory.py`, `test_export_bounds.py`, `test_export_zip.py`; `fault/test_health_import_worker_restart.py::test_a_killed_worker_reads_the_file_again_and_writes_what_one_run_writes` | **PENDING**: 68 to 74 |
| P9.4 program versions | `integration/modules/training/test_program_versions.py`, `test_program_versions_api.py::test_every_write_route_under_programs_is_classified`, `::test_revert_makes_exactly_one_version`; `unit/modules/training/test_program_diff.py`, `test_program_snapshot.py::test_the_stored_form`; `integration/migrations/test_program_versions_migration.py` | none |
| P9.5 training rules | `unit/modules/proposals/test_rules_exercises.py::test_two_sessions_below_the_minimum_deload`, `::test_a_trained_deload_gives_the_set_back`, `::test_three_sessions_without_a_gain_change_the_rep_range`, `::test_two_sessions_past_the_range_take_a_bigger_step`, `test_rules_program.py`, `test_build.py`, `test_minor.py`; `integration/modules/proposals/test_program_review.py`, `test_proposals_api.py`, `test_review_schedule.py::test_each_user_s_review_is_queued_on_their_sunday_evening`, `test_proposal_locks.py::test_an_approval_locks_the_program_then_the_proposal_then_writes` | none |
| P9.6 estimate, calorie and protein targets | `unit/modules/nutrition/test_expenditure.py`; `integration/modules/nutrition/test_tdee.py`; `unit/modules/proposals/test_targets.py`, `test_targets_property.py`; `integration/modules/proposals/test_target_inputs.py`, `test_nutrition_review.py`, `test_nutrition_proposals.py`; sets of 0 reps: `unit/modules/proposals/test_rules_exercises.py::test_two_sessions_with_a_set_of_0_reps_deload` | none |
| P9.7 drafts and explanations by a model | `integration/modules/proposals/test_llm_draft.py`, `test_llm_explanation.py`, `test_llm_gate.py`, `test_llm_beside_review.py`; `unit/modules/proposals/test_llm_property.py` | no row. A real model was never asked: the owner, with the owner's key, before the switch goes on |
| P9.8 progress hub | `web/tests/progress-body.test.tsx`, `progress-strength.test.tsx`, `goals.test.tsx`, `program-history.test.tsx`; `web/e2e/progress-hub.spec.ts` | no row. The six phone shots |
| P9.9 bot and digests | `integration/modules/chat/test_proposal_presses.py`, `test_week_messages.py`; `integration/modules/notifications/test_proposal_messages.py`; a goal whose value does not move: `unit/modules/stats/test_projection.py::test_a_value_that_does_not_move_gets_an_answer_without_a_date`, `integration/modules/stats/test_goal_progress.py::test_a_lift_that_does_not_move_gets_an_answer_without_a_date` | no row. The messages on a phone |
| P9.20 the export's upload in the web | `web/tests/health-upload.test.ts`, `health-import.test.tsx`, `health-import-words.test.ts`; `web/e2e/health-import.spec.ts` | **PENDING**: 75 (Safari on an iPhone) |
| P9.21 inbox, targets, Apple Health page, privacy page | `web/tests/proposals.test.tsx`, `proposals-llm.test.tsx`, `nutrition-targets.test.tsx`, `health-page.test.tsx` (but for its two tests of the import's card, P9.20's); `web/e2e/proposals.spec.ts` | no row. The ten phone shots, the privacy page, Vercel's 60 s |
| M7 tests dated against the real clock | `integration/modules/users/test_account_lifecycle.py`: the task dated its `_seed`, which five of its tests run through, and added no test | none |
| M8 a piece sent again beside its broken-off request | `integration/modules/apple_health/test_health_import_upload.py::test_a_piece_counted_while_it_is_sent_again_stays_whole`, `::test_a_request_that_ends_after_its_piece_was_sent_again_takes_nothing_away`, `::test_a_write_that_fails_counts_nothing_and_the_upload_goes_on`, `::test_a_count_that_fails_leaves_bytes_the_next_pieces_write_over` | **PENDING**: 70 and 75 (a phone that changes networks) |
| P9.10 gate | This section; diagrams 1, 2, 11, 44 and 45 and the ER diagram; ADR 0011's and ADR 0028's updates of 2026-12-23; owner check 70's reading of the worker's memory; README; the demo's goals, body fat and proposals: `integration/entrypoints/demo/test_demo_reset.py::test_each_day_the_rules_leave_one_pending_proposal_of_each_kind`, `::test_the_demo_api_shows_goals_body_fat_and_proposals_and_refuses_the_decision`; `unit/entrypoints/demo/test_demo_seed.py::test_the_facts_of_p9_10_move_no_draw`; `make demo-check` | the two tables under "For the owner at the checkpoint" |

**The final gates** ran once, on 2026-12-23 from 10:51 to 11:57 UTC, on the owner's Windows machine, each on the
tree of the task commit but for the text of this file and of the log, which no test reads (`docs/log/P9.10.md`,
part 3). The stats budget test was red, everything else green:

| Gate | Result |
|---|---|
| `make verify` (as `make verify-linux`) | **not green: one red test**, `test_three_years_summarise_within_budget` (426, 203, 222 and 212 ms of 300; M5, a question for the owner below). Lint, typecheck and coverage (98 %) green; unit 3780 passed; integration 1500 passed, that 1 failed |
| `make test-fault` | 20 passed |
| `make web-verify` (its steps in a `node:22-alpine` container) | lint, typecheck, 72 files with 1753 tests, build, `check:bundle`: green |
| `make web-e2e` (through a container harness) | 27 passed, the 7 screenshot tests skipped |
| `make demo-check`; the demo's `/progress`, `/proposals` and `/nutrition` in a browser | green; the pages open, and its buttons' words are a row under *Small faults left alone* |
| `make compose-smoke`, `make prod-check`, `make shellcheck`, `make audit`, `make restore-check-ci` | green; the audit knows no vulnerability |

Every test and test file named in the two tables above was in one of these suites and passed there. Not run, because it
cannot run here: CI (the branch was never pushed), `make deploy` and `make public-check` (the owner's), a real
iPhone, a real export, the real Hevy, Telegram and Anthropic accounts.

### Hevy

Hevy criteria:

| Criterion | Proven by | Owner check |
|---|---|---|
| The first import ends with as many workouts as Hevy's count; importing again changes no row; an edit or a delete is mirrored by the next sync | `integration/modules/hevy/test_hevy_backfill.py::test_the_first_import_matches_the_fake_s_count` (against the client's `workout_count`), `::test_importing_again_changes_no_row`; `integration/modules/hevy/test_hevy_sync.py::test_a_removed_set_and_a_changed_weight_show_exactly_the_new_sets`, `::test_a_deleted_workout_leaves_no_row`, `::test_an_edit_and_a_delete_in_one_read_end_deleted`; `fault/test_hevy_edit_then_delete.py::test_a_workout_edited_and_deleted_between_two_syncs_ends_deleted` | **PENDING**: 41, 42, 43; for the real events feed, 53 and 54 |
| Statistics, PRs and suggestions over an imported history equal the same history logged here | `integration/modules/hevy/test_hevy_parity.py::test_an_imported_history_reads_like_the_same_history_logged_here` | none |
| A duplicate webhook is one event, one fetch and one summary; a missed webhook is caught by the sync; a killed worker resumes without duplicates; a 429 burst pauses the import while another user's workouts arrive (`make test-fault`) | `fault/test_hevy_duplicate_webhooks.py::test_one_delivery_three_times_is_one_event_one_fetch_one_summary`; `fault/test_hevy_missed_webhook.py::test_the_sync_imports_a_workout_whose_webhook_never_came_and_sends_its_summary_once`; `fault/test_hevy_worker_restart.py::test_a_killed_worker_resumes_the_import_from_its_cursor`; `fault/test_hevy_rate_limit_burst.py::test_the_import_pauses_at_the_budget_while_another_user_s_sync_runs`, `::test_a_429_closes_the_window_for_both_until_it_ends`; also `fault/test_hevy_key_revoked.py::test_a_key_revoked_mid_import_stops_the_import_and_marks_the_connection`. The fault suite had 19 tests when the Hevy gate counted them on 2026-12-13, 7 of them in the six Hevy files; at P9.10, on 2026-12-23, it has 20, the same 7 among them (the new one is P9.3's `fault/test_health_import_worker_restart.py`) | **PENDING**: 47 (one real delivery, one summary) |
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

### What is not done

**Phase 9 is not ticked in README Status.** Every task before the gate is closed after its QA review (the reports
are `docs/log/<task>-qa.md`; the last two, M7 and M8, on 2026-12-23), and what the repository can prove is built and
tested. Open are the owner checks 39 to 54 (Hevy), 55 to 67 (Apple Health by the Shortcut) and 68 to 75 (the Apple
Health export), and nothing of Phase 9 is deployed: `make deploy` and `make public-check` against the real host are
the owner's, after "Before the first Phase 9 deploy" in [operations.md](../operations.md). CI has not run on this
branch (`adaptive-programs`), which was never pushed; it runs on its pull request. The owner ticks the box once the
checks are recorded.

### For the owner at the checkpoint

What the owner decides or reads, and the small faults that were found beside a task and left alone. The tables were
held against items 7 and 8 of the gate's spec, against the closing entry (the last entry of `docs/log/<task>.md`) of
P9.1 to P9.9, P9.20, P9.21, M7 and M8, and against P9.5's handover entry of 2026-12-14. What waits there for the owner
has a row of its own, or one of the last four rows of the first table names the entries that hold it. What an entry
marks as done, or gave to a task that is closed since, has no row. The closing entries of the Hevy tasks (P9.11 to P9.19) are
not part of this: their points for the owner are in [P9.19's brief](../log/P9.19-brief.md), "O. For the owner at the
Hevy checkpoint", and in [the Hevy checkpoint guide](../guide/checkpoint-hevy.md). The last column of the first table
holds what a decision record, one of those entries or a task's brief recommends; where it says "none", nobody
recommended anything.

*Decisions*

| What the owner decides or reads | Where it stands | Recommended by the lead |
|---|---|---|
| **The box of Phase 9.** The gate's spec wants README's Status to show the phase checked. The box stays open, as Phase 7's does, because the owner checks 39 to 75 are open and nothing of Phase 9 is deployed: that criterion is not met by its letter | README, "Status"; [the gate's brief](../log/P9.10-brief.md), Gate 1, A1 | the owner ticks it once the checks are recorded |
| **What happens with the stats budget test** (`test_three_years_summarise_within_budget`, M5): a red `main` blocks merging this branch. On `d01ebd5`, the merge of pull request #16, `verify` in `main`'s CI failed twice on this test alone (`all` 938 and 1124 ms of 300; `year`, `12m` and `month` about 100 ms). It had failed once on pull request #16 too (829 ms; its re-run passed), and it passed on `3f54acf` with the same stats code. Four choices were put to the owner on 2026-12-14, and no answer is in the repository: (a) run it again; (b) M5, a task that first measures on one tree whether `all` is slow because it is timed first (cold) or because the code is slow; (c) move the test out of `make verify`; (d) raise the budget, which weakens a check and is the owner's alone. The timings of M7, M8 and this gate are in its row among the small faults | [P9.5's log](../log/P9.5.md), the entry "lead (handover …)" of 2026-12-14, "`main`'s CI is red" and (7); closing entry of [P9.6](../log/P9.6.md), (d) | (b), M5 |
| **"Every change is versioned and revertible" is held in part for calorie and protein targets**: an approved target is held by its proposal, whose `before` is the way back; a target typed over another leaves no history. Is the criterion met? | the table of criteria above; ADR 0046, "The way back"; Gate 1, A9 | none: it is the owner's to say |
| The rule choices of the training rules | ADR 0045, "Consequences" | none |
| The deload on a high RPE also fires when the last session was lighter, where the progression suggests more weight | P9.6, S11 | none |
| A workout whose sets of an exercise all have 0 reps is no session to the rules and a miss to the progression: after two good sessions the review can ask for more where the suggestion says less | P9.6, part 5 | none |
| A change of a stalled lift's weight stores the program's start weight as its `before`, not the last lifted one, which stands in the reason: the demo's bench press holds 60 to 63.75 kg with 72.5 kg lifted last, its back squat 70 to 85 kg. The API answers so, and the program's version history shows a version's change so. The web's `/proposals` and the bot's message start from the last lifted weight: the demo's hip thrust, stored as 80 to 95 kg, read "load 105 kg → 95 kg" there in the gate's browser | [P9.10's log](../log/P9.10.md), parts 1 and 3; the brief, B4 (c), which took the stored form for what the page shows | none; it belongs to the rule choices of ADR 0045 |
| How diagram 1 looks, redrawn at the gate. In its first picture no label is hidden any more, but 14 arrows still run behind a box they do not belong to (22 before), among them the Strava and the Hevy webhook behind the Hevy boxes | [diagrams.md](../diagrams.md), section 1; [P9.10's log](../log/P9.10.md), part 2 | none |
| How diagrams 41 and 42 look. Rendered at the gate, unchanged. 41 can be read in all three parts, each label over its own arrow, with three small flaws: the title "Worker: cron schedule_program_reviews (:37)" runs a few pixels over its box, one label of the first part fills the whole gap between two lifelines, and a note of the third part is slightly wider than its box. 42 is clean | [diagrams.md](../diagrams.md), sections 41 and 42; [P9.10's log](../log/P9.10.md), part 2 | none |
| **Which weight counts when one is typed by hand and a device reports another for the same day.** Today both rank equal and the later one counts, the typed one as of 12:00, so it loses to a weighing after noon. **To be answered before P9.2 is deployed** (owner check 55); after the answer it is one line in `src/trainsync/modules/body/daily.py` and a test | closing entries of [P9.9](../log/P9.9.md), "For the owner", (a), and [P9.2](../log/P9.2.md), item 1 | none in the closing entries; P9.2's brief ("Fixed by the lead", 4) and P9.5's handover entry, (1), recommend that the typed one counts |
| Nothing cleans up in bulk what a leaked health token or a Shortcut gone wrong wrote, up to 300,000 samples an hour for its user: samples are deleted one by one, and a day's total that is too high stays, since no route corrects it. Accepted with ADR 0049 | closing entry of [P9.2](../log/P9.2.md), "Left behind", 3; `docs/operations.md`, "Rotating secrets" | none; a way to clean up would be a task of its own |
| The purge of a deleted account that meets a database error is not tried again: the account stays marked deleted with its rows still there. Older than Phase 9's body and program tasks. Beside it: an approval of a program's changes and a purge may take their locks in opposite orders (read in the code, not tried) | closing entries of [P9.5](../log/P9.5.md), "For the owner", (9), and [P9.6](../log/P9.6.md), "Left behind", (6); P9.5's brief, A46, and P9.6's, A42 | a task of its own (the closing entry) |
| ADR 0046 whole: whom the app proposes calories to, and the risk it names first (someone who logs about three quarters of what they eat, and everything once a target is approved, reaches a real deficit of about 28 %) | ADR 0046 | calories under the line for a low BMI as a raise only, as built (P9.6, closing entry, a) |
| Should the app speak up by itself when an approved lower target outlives its estimate or the goal? | ADR 0046, "Consequences" | yes, one sentence in the bot's weekly message, as a small task (P9.6, closing entry, b) |
| Should a raise that the user took back rest like a no? Today it is asked again the next Sunday | ADR 0046, "Consequences" | none |
| The energy balance's factor of 1.2 for a sedentary day (ADR 0019) is 260 to 350 kcal too low for P9.6's test person | closing entry of [P9.6](../log/P9.6.md), "For the owner", (c); its brief, A20; ADR 0046, "Consequences" | a task of its own, not urgent |
| ADR 0047 with some real drafts and explanations made with the owner's key, in both languages, before the owner decides whether the switch stays on and whether the model's explanation is worth keeping. Half of the wrong small counts pass its number check. It needs a real key and costs money | ADR 0047; `docs/operations.md`, "Drafts and explanations by a language model" | none |
| M6 (the words for pain and illness) before `PROPOSALS_LLM_ENABLED` goes on | P9.7, closing entry | yes, M6 first |
| Also before the switch goes on: the Vercel project's maximum duration of 60 s, and the privacy page read in both languages, its `health` item above all | [deploy-vercel.md](../deploy-vercel.md); the web's `/privacy` (P9.21) | none |
| The API's text of `POST /v1/proposals/{proposal_id}/explanation` says that the proposal's reasons are sent, and does not name a strength goal among them, as README and flow 7i of the architecture do: the gate's item 7 is not met by its letter there. Naming it changes the API's document and the two files generated from it | Gate 1, A8 | the text stays |
| The fifteen fixed Turkish sentences on a target | `target.*` in `src/trainsync/modules/coach/packs/neutral.py`: 19 keys, four of them (the lag, the "stays" and the two on health) not counted in the fifteen | none |
| The bot's texts of P9.9 read, above all those on who should talk to a doctor, and the messages looked at on a phone | `src/trainsync/modules/coach/packs/neutral.py`; `/progress` and Monday's message in the chat | none |
| ADR 0048 whole: one weekly message on Monday in place of the spec's Sunday, and which switch turns the proposals off (the one of the digests) | ADR 0048 | none |
| The six phone shots of P9.8, with two calls for the owner's eye: relative strength's label ("1.27 × · e1RM 104.5 kg") wraps into three short lines beside its bar, and in a full-page shot the fixed tab bar covers version 1's button | `docs/img/hub-*-375-{light,dark}.png` | none |
| The ten phone shots of P9.21, where the fixed tab bar covers what stands at a full-page shot's end | `docs/img/review-*` | none |
| A known limit: a profile form saved while a target is approved (one round trip) | P9.21, A5 | none |
| ADR 0050 whole with its "Update (as built)", above all that the samples read before a fault of the XML are kept although no CRC-32 confirmed their bytes | ADR 0050 | see the next row |
| ADR 0050's "Update (M8, 2026-12-23)" whole, which the lead wrote and accepted under the delegation, with point 11. Two requests for one place of an import's file that carry different bytes are not locked against each other, and through point 11 a value that neither file holds can be stored: QA stored 81.20 kg from two exports that hold 71.20 and 84.90. One order of requests stores it only since M8. It needs a page that goes on with another file of exactly the same size while its first request for the piece is still open and, as far as QA saw, a zip whose XML is stored unpacked. The owner decides: point 11 stays; or the requests of one import get a lock; or the read keeps nothing after a fault | ADR 0050; [M8's QA report](../log/M8-qa.md), finding 2 and "For the owner" | the read keeps nothing after a fault, as a task after the checkpoint |
| A known limit: no timeout of the gateway or the API ends a piece whose connection stalled. It costs an open request and up to 8 MiB of disk beyond the count until later pieces are written over it or the import ends | M8, A9 and QA round 1 | none |
| The public demo shows a made-up person a proposal that lowers their calories, from 2000 to 1850 kcal. It goes away with the weight goal in the seed | ADR 0028's update; the brief, A4 and B4 (a) | none |
| From Monday 00:00 to the reset at 03:00 UTC the demo's proposal for the target is eight days old and reads as stale | ADR 0028's update, "As built"; the brief, B4 (b) | none |
| **The older questions of P9.5's handover entry**, with no answer in the repository: (2) may M3 and M4 run, two tasks written at the Hevy checkpoint and not started; (3) is arq's `ctx: dict[str, Any]` an exception to "No `Any` in public signatures"; (4) ADR 0041, editing a Hevy workout from trainsync, still "proposed"; (5) exercises the sync created stay after a disconnect; (6) tasks for `hide_parameters` on the database engine, for an exercise id beyond the column's range, which answers 500, and for encrypting Hevy keys again at a key rotation. (1), the typed weight, and (7), the stats budget test, have rows of their own in this table; (7) stands there with what it did to `main`'s CI and its four choices. (8) lists what the owner does: the deploy, owner checks 39 to 54, a public host that did not resolve then, a look at unrendered diagrams, two optional deletions | [P9.5's log](../log/P9.5.md), the entry "lead (handover …)" of 2026-12-14 | (2) yes, M4 first; (3) yes; (4) after the checks on the real account; (5) confirm; (6) one task each |
| **Known limits that closing entries name and that no row here repeats**, among them: no test makes a weekly review fail; a key set for drafts turns on the bot's questions too; a reply of the bot that Telegram does not take is lost, and a `/log` typed again is then stored twice; the bot's questions to the model hold its loop for up to 20 seconds; `make public-check` is red between the merge and the deploy, since production has no Shortcut route yet | closing entries, "Left behind", of [P9.1](../log/P9.1.md) and [P9.4](../log/P9.4.md) (their points for the owner at the Hevy checkpoint), [P9.2](../log/P9.2.md) 1, [P9.5](../log/P9.5.md) (5), [P9.6](../log/P9.6.md) (4), [P9.7](../log/P9.7.md) (4) and (5), [P9.9](../log/P9.9.md) 2 to 7 | none |
| **What the lead decided for the owner** under the delegation; the owner can turn each round | "Decided for the owner" in the closing entry of each of P9.1 to P9.9, P9.20, P9.21, M7 and M8 | none |
| **What the runs left on the owner's machine**: Docker's build cache and unnamed volumes, scratch folders in the temp folder | closing entries, "Left behind", of [P9.2](../log/P9.2.md) 5, [P9.9](../log/P9.9.md) 8, [P9.20](../log/P9.20.md) 6 and [M8](../log/M8.md) 6 | none |

*Small faults left alone*: a task of their own, or not. "Seen" means found in the code or the document at the gate;
only the demo's pages were opened, its buttons pressed, and the stats budget test and the restore check run.

| Fault | From | At the gate |
|---|---|---|
| `GET /v1/body/trend` and `GET /v1/body/measurements` cannot take a `to` of 9999-12-31, nor a `from` of 0001-01-01 in a zone east of UTC: an `OverflowError` in `day_bounds` and `day_start`, so a 500 | P9.2, part 2 | seen; the routes were not called |
| `DELETE /v1/body/measurements/{id}` can fail with a 500 when a health request of more than 1,000 samples that holds the same one is being stored at that moment: a deadlock, seen once on purpose. The request is stored, and the deletion can be repeated | P9.2, E2 | not checked again |
| A caller who loses the connection while sending to `POST /v1/health/ingest` or `POST /webhooks/hevy` leaves a traceback in the log, without anything of the body (seen on a real server for the first) | P9.2, E3 and QA round 1 | not checked again |
| `test_a_body_is_read_to_the_bound_whatever_its_content_length_says` (the ingest) fills the memory in place of failing when its rule is broken: its stream never waits, so its time bound cannot act | P9.2, QA round 1, Z3 | seen |
| Owner check 47 counts lines with `scripts/mac-prod.sh logs api \| grep -c`, which never ends because `logs` follows. The command in its place is `scripts/mac-prod.sh compose logs`, as in checks 60 to 66. The same `logs` with a `grep` stands in owner checks 30, 50, 51, 52 and 54 and in the check of `proposals_llm_enabled` | P9.2; the gate's plan, A13 | seen |
| The comments on `PUBLIC_API_BASE_URL` in `.env.example` and `.env.prod.example` name Hevy's address and not the one for a Shortcut | P9.2, part 5 | seen |
| `docs/operations.md`, "Locked out", says that an e-mail is locked for `LOGIN_LOCKOUT_MINUTES`, where it is for the rest of a fixed window of that length (611 s of 900 seen) | P9.2, fix round 1 | seen |
| The targets card copies four numbers of `proposals/nutrition/targets.py` (75 %, 115 %, 0.75 % a week, 150 kcal) into the web's `target-parts.tsx`, and no test compares the two | P9.21, QA round 1 | seen |
| The legal texts stand under no committed word check; checking them needs the exemptions that P9.21's brief names | P9.21, QA round 2 | not checked again |
| `scripts/prod_check.py` imports `tests/support/health_export.py`, which `make verify` does not run as a part of the check | P9.3, QA round 1 | seen |
| The failure table's rows of a damaged export and of a bound passed (`docs/architecture.md`) do not name which fault codes keep the samples read before them, as ADR 0050's update does | P9.3, QA round 3 | seen |
| The stats budget test (`test_three_years_summarise_within_budget`; what happens with it is a row of the first table) was the one red test of both runs of M7; its `month` figure was 2181 ms in QA's run where the dev's had 124 ms, on a machine short of memory, and nobody looked for the cause. In M8's three full runs it read 342, 335 and 447 ms of 300 | M7, QA "For the owner"; M8 | run once in the gate's `make verify`: red again, `all` 426 ms, `year` 203, `12m` 222, `month` 212 |
| The privacy page does not say that the samples and day totals Apple Health brings, by the Shortcut or by the import, stay until the account is deleted | P9.20, E2 | seen: it says how long for the file and for the import's record alone |
| On the import's page, a cancel that fails while the first run still sends says "cannot reach trainsync's upload address" although pieces were answered | P9.20, N3 and QA round 2 | not checked again |
| On the import's page, after a reload in the up to ten minutes between the end of an upload's 24 hours and the sweep, "Go on" says "This upload has ended already." above "It can go on until" a time that has passed | P9.20, N3 and QA round 2 | not checked again |
| On the import's page, the words of an upload that ran out rest on the page's clock, so a device hours ahead calls a token that was replaced elsewhere run out until a reload | P9.20, N3 and QA round 2 | not checked again |
| Safari on an iPhone is untried. Owner checks 70 and 75 waited for M8, which is closed | P9.20 | owner check 75 |
| `test_a_piece_counted_meanwhile_is_told_where_the_upload_stands` (P9.3's, in `tests/integration/modules/apple_health/test_health_import_upload.py`) sends a request from inside another's write without a bound, so it hangs in place of failing when a change makes that request wait | M8, D4 and QA round 2 | seen |
| A real phone that changes networks in the middle of a piece is untried | M8 | owner checks 70 and 75 |
| Sections 9, 17, 18 and 22 of `docs/diagrams.md` do not parse with mermaid 11, so where that version draws them they show an error in place of a picture. Older than this task (first noted at P9.15) | the gate's log, part 2; [the brief](../log/P9.10-brief.md), C4 | seen: `mermaid.parse` 11.17.2 fails on the four, and on them alone |
| A text with half a surrogate pair (`"\ud800"`) answers 500 on every route that took text at P9.7. A NUL character in a text field probably does too (not tried). Both belong with the ids beyond a column's range, (6) of P9.5's handover entry | closing entries of P9.7, "Left behind", (6), and P9.5, "For the owner" | not checked again |
| `scripts/restore_check_ci.py` leaves one empty, unnamed Docker volume per run. P9.6's closing entry proposes a task for it and the next row with P9.10 | P9.6, closing entry, "Left behind", (5) | seen: the gate's run left one, removed by hand |
| `docs/architecture.md` names `nutrition/off_client.py`, which does not exist: the client is `src/trainsync/integrations/openfoodfacts/client.py`. In the scope of M4, which has not started | P9.6, closing entry, "Left behind", (5) | seen |
| `src/trainsync/modules/stats/endurance.py` uses a deprecated form of SQLAlchemy's `.distinct(...)`. P9.19's brief recommends a task of its own | P9.1, closing entry | seen |
| The guide `docs/apple-health-shortcut.md` still has four places "Screenshot to add", which need an iPhone | P9.2, closing entry, "Left behind", 2 | seen |
| On a phone (375 px), in the demo's `/progress`, the ride's distance "117.8" is wider than its tile: its last digit runs over the tile's right edge into the gap before the next tile | the gate's log, part 3; QA of P9.10, "For the owner" | seen in the gate's screenshots, on a phone |
| On a phone (375 px), in the demo's `/progress`, the label "Target 2,000" of the food chart lies over the bars under its dashed line, grey on green, and is hard to read there | the gate's log, part 3; QA of P9.10, "For the owner" | seen in the gate's screenshots, on a phone |
| Approve and Reject on the demo's `/proposals`: ADR 0028 ("Consequences") promises "This is a read-only demo." there, and the page says "That did not work. Try again.", because `web/src/features/proposals/errors.ts` does not know the demo's refusal. The lead recommends a small frontend task before the demo is deployed | the gate's plan, S10; Gate 1, A10 | pressed in a browser on a throwaway demo: both buttons, on both proposals, get the API's 403 and show "That did not work. Try again." (Approve under the card's buttons, Reject in its dialog, which stays open); the proposals still wait |
