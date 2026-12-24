# Task M7: The account tests' targets proposal no longer dated against the machine's clock

Status: done (Gate 1 and Gate 2, 2026-12-23, under the Hevy delegation; closing entry in `docs/log/M7.md`)

## Goal

The five tests of `tests/integration/modules/users/test_account_lifecycle.py` that have been red on every tree of `adaptive-programs` since 2026-12-21 are green on any day and prove what they proved before, and no other user of the dated helper in `tests/support/proposals.py` waits for a day on which it turns red.

## Task spec

`docs/tasks/M7-tests-dated-against-the-real-clock.md`. It holds the scope, the acceptance criteria and the "Verify" command. Where this brief and the spec disagree, stop and ask.

## Shown in

Nothing to show: test code only. It becomes visible at the Phase 9 checkpoint (P9.10) as a green `make verify`.

## Design references

- `CLAUDE.md`, "Rules": time-dependent code takes an injected clock, and tests never rely on real time.
- `docs/decisions/0046-calorie-targets-with-hard-limits.md` and `docs/architecture.md`, section 7h ("Expenditure estimate and calorie targets"): when a targets proposal is stale. The rule as built: `src/trainsync/modules/proposals/nutrition/approval.py` (`TOO_OLD`, `is_stale`) and `src/trainsync/modules/proposals/approval.py` (`_approve_targets`, which judges on `local_today(now, ZoneInfo(user.timezone))`).
- The clock seam: `src/trainsync/core/clock.py` and `get_clock` in `src/trainsync/core/deps.py` (`request.app.state.clock`).
- `docs/decisions/0035-tenant-isolation-by-user-id.md`: the five tests are the proof of what an account's export holds and what its deletion removes.
- Research: none.

## In scope

- `tests/support/proposals.py` and `tests/integration/modules/users/test_account_lifecycle.py`.
- Any other file under `tests/` that the plan's list (the spec's scope item 2) names as turning red on a later day. The plan names each file; a file the plan did not name needs the lead's yes first.
- `docs/log/M7.md` (your entries) and this brief's Plan section.

## Out of scope

- Everything under `src/`, `migrations/`, `web/`, `scripts/`, `deploy/`, the fakes, and every document except the two named above. If only a change outside `tests/` can make the five green: stop and ask.
- The rule itself: `TOO_OLD` and every other constant of the product stay.
- `tests/integration/modules/stats/test_stats_performance.py` (the lessons' wall-clock test; M5 is the owner's question).
- A new dependency, also for a probe inside the project's environment.
- `CLAUDE.md`, `AGENTS.md`, `.claude/`, `docs/conventions/`; the owner's `.env` and `docker-compose.override.yml`.
- **The ten uncommitted files of P9.20** that lie in this working copy (see "Parallel safety"): never changed, staged, stashed or reverted.

## Contracts

None: no migration, no API change, no setting.

## Acceptance

| Acceptance criterion | Test or command that will prove it |
| --- | --- |
| The five tests are green in the verify image, and they do not depend on the day | the five by their node ids in the verify image; and the plan's second showing (the judged day moved by at least eight days, or a clock the test sets); the plan names the command |
| They still reach the staleness check | the red run on a copy: the proposal dated eight days back from the day the route judges, each of the five red at the approval in `_seed` with `409 proposal_stale`; the failed cases read by name, both cases of the parametrized test |
| No assertion removed or loosened, no test skipped or deleted | the diff of `test_account_lifecycle.py`, read line by line in the log; the row counts the export and the purge are compared with unchanged (the plan names where the targets proposal is counted) |
| The list of the spec's scope item 2 is in the log | each call of `add_proposal` and `add_nutrition_proposal` with the default date and each import of `SUNDAY`, with the clock its code under test reads and the day it turns red or "never" |
| `make verify` green | `make verify-linux` on the final tree, with the stats budget test's timings logged if it is the one red test |

## Parallel safety

No serialised area. The task runs in the main working copy on `adaptive-programs`, between implement runs 8 and 9 of P9.20 (`docs/log/P9.20-brief.md`, J3); no other dev agent runs. P9.20's work lies uncommitted in the tree and is not yours:

`README.md`, `docs/apple-health-import.md`, `docs/architecture.md`, `docs/decisions/0011-server-side-bff.md`, `docs/diagrams.md`, `docs/img/review-health-375-dark.png`, `docs/img/review-health-375-light.png`, `docs/operations.md`, `web/e2e/screenshots.spec.ts`, and whatever of `docs/log/P9.20.md` and `docs/log/P9.20-brief.md` is uncommitted when you start.

`make verify-linux` copies the working tree, so your run holds these documents too. One Python test reads one of them (`tests/unit/modules/apple_health/test_import_guide.py` reads `docs/apple-health-import.md`; it passed natively in P9.20's run 7, 27 tests), and `ruff format --check` reads the Markdown. If a check is red through one of these files, stop and report; do not touch the file. Stage your files by name. QA will check your commit on a clone that holds none of them.

## Risks and open questions

Risk level: **high**. No production code changes, but the five tests are the repository's proof of account export and account deletion, which are on the "Never unattended" list: a seed that no longer leaves an approved targets proposal would take rows out of that proof, and nothing would go red. Between medium and high the lead takes the higher one for that reason. The task goes to `backend-deep`.

Questions for the plan, each with the lead's recommendation:

- Q1. **How the five become independent of the day.** (a) `_seed` dates the targets proposal from the clock that judges it: the day `_approve_targets` will read, in the user's time zone, or the Sunday on or before it. (b) The app of these tests gets a clock (`app.state.clock`) that stands near `SUNDAY`. The lead recommends (a) if it keeps every assertion as it is: (b) moves every route of the module onto a clock that stands before the rows' real `created_at` (lessons, "Tests": a fixture on a fixed clock stands before `created_at`), and the module has sessions, a deletion that ends access "at once" and a purge that may read time. Say which, why, and what each would break. Whether the stored `review_date` must be a Sunday (a check, the review's own code, an export assertion that compares the date) is read from the code, not assumed.
- Q2. **The local day.** The route judges on the user's local day. If (a): show for a user whose zone puts the local day on the other side of the UTC day that the proposal is still judged fresh (lessons: a user in UTC has a local day too; a time-zone test needs a time whose local day differs from its UTC day). No new test is asked for if the margin is plain from the numbers; say the numbers.
- Q3. **The second showing of "any day"** (acceptance row 1): what is run, and what it costs. A probe that moves the machine's or a container's system clock is not wanted if it touches the testcontainers' databases or the host; a clock the test sets, or the red and green pair of row 2, may be all there is. Say what is proven and what is not.
- Q4. **The list of scope item 2**: bring it in the plan, not only in the log, so that Gate 1 can name the files in scope. `git grep` over `tests/` for `add_proposal(`, `add_nutrition_proposal(` and `SUNDAY`; for each, which rule under `src/trainsync/modules/proposals/` compares its date or the row's age with a clock, and which clock the test gives it. Read `created_at`-bound rules too (a pending proposal the next review expires; the 8 days of a sent message in section 7g of the architecture).

Lessons that bear on it (`docs/conventions/lessons.md`): start the log entry first and keep every line current, with times from `date -u`; run every changed test red once, on a copy, and read which cases went red by name (each case of a parametrized test); a red run that fails earlier than its claim proves nothing; `created_at` is the machine's real time; "verify is green" means `make verify-linux` here, and the stats budget test alone is not a finding; check `docker version`, mains power and about 6 GB free before a heavy run and give the Docker VM's cache back first; a native run on Windows decides nothing for the suite, and a test that starts an arq worker runs only in the verify image; name the container of a long run and follow it with `docker logs -f` into a file; the trailer of your commit names the model you are.

## Plan

Written by the dev agent (`backend-deep`, Claude Opus 5.6) in the plan run of 2026-12-22, on `beae308`. Paths of tests are under `tests/integration/modules/` where nothing else is said, paths of code under `src/trainsync/modules/proposals/`.

### Stops for the lead

- **S1. The date the targets proposal gets.** (a1) The day the route judges on, read from the app's own clock. (a2) The Sunday on or before that day, as a real review dates it. Nothing reads the weekday: the column has no check (`models.py` 146, migration `0028_proposals.py` 84), neither `is_stale` nor `_approve_targets` asks for one, and no assertion of the file reads `review_date`. (a1) keeps seven days of room to the refusal, (a2) one (Q2). (a2) is closer to production and costs one line of weekday arithmetic. Recommendation: **(a1)**.
- **S2. A sentence in the helper, so that the next test does not fall into the same hole.** (a) `add_nutrition_proposal`'s docstring says that an approval refuses it from eight days after its date, so that an app without a clock of its own needs `review_date`. (b) `review_date` becomes a required argument there; that touches the other eight calls with the default in six files, none of which can turn red (Q4). (c) Nothing. No acceptance criterion asks for it. Recommendation: **(a)**, two lines of docstring in a file that is in scope.
- **S3. The second showing.** Acceptance row 1 by a pytest plugin in the scratch folder that moves the default clock of the API app (Q3); nothing of it is committed, and no system clock and no database is touched. Recommendation: **yes**; it was tried in this run and works.
- **S4. "Red again at the same line"** (the spec's second acceptance criterion). The edit makes `_seed` longer, so the assertion of the approval moves from line 161 to about 165. Recommendation: read it as **the same assertion**, `decided.status_code == 200` in `_seed` with `409 proposal_stale`; the log names both line numbers.

Files in scope if S1 and S2 are approved: `tests/integration/modules/users/test_account_lifecycle.py` and `tests/support/proposals.py`. **The list of Q4 adds no third file.**

### Q1. How the five become independent of the day

(a), in `_seed`; the clock of the app stays the machine's.

- The cause was read again and holds: `_seed` 159 takes the helper's default (`tests/support/proposals.py` 53), the route passes `clock()` (`router.py` 201), `_approve_targets` asks `is_stale(..., local_today(now, ZoneInfo(user.timezone)))` (`approval.py` 106), and `is_stale` refuses from `review_date + TOO_OLD` (`nutrition/approval.py` 22 and 38). The clock is `utc_now` (`src/trainsync/entrypoints/api/app.py` 114), since the `app` fixture (67 to 71) sets none.
- The change:

  ```python
  # Dated on the day the approval judges it: eight days after its date it is refused (ADR 0046).
  # The accounts are in UTC, as the app's clock is.
  targets = await add_nutrition_proposal(
      sessionmaker, user_id, [protein_target(protein)], review_date=app.state.clock().date()
  )
  ```

- Why not (b), a clock near `SUNDAY` for the whole module: it is not wrong on the evidence. With the default clock ten days back (2026-12-12, before every row's real `created_at`) all six tests of the file passed (R2 below), so nothing in the module breaks under it today. (a) is still the better one: it changes the one row that is dated and leaves every route of the export and the deletion on the clock they have in production, the same as the database's `now()`. Under (b) the module would stand further before its rows' `created_at` every day, and the next assertion that compares the two would be wrong from the start.
- What stays as it is: every assertion. Where the approved targets proposal is counted: 251 and 252 (exported rows equal the stored ones), 313 to 321 (the fourth row, `approved`, `[0]`), 323 to 328, 330 to 333 (before `100 + id`, after 130 in the proposal and the profile), 334 to 336, 387 (`proposals: 4`, `nutrition_profile: 1`), 419 (nothing of Alice's left), 380 with 420 and 484 with 505 (Bob's rows unchanged).
- The two program proposals that `_seed` decides (139) keep the default date: a program's proposal is judged by its version alone (`approval.py` 138, `router.py` 75).

### Q2. The local day

`create_user` puts an account in UTC (`tests/support/accounts.py` 36), so the judged day is the clock's UTC date `d`. In any zone from UTC-12 to UTC+14 the local day is `d - 1`, `d` or `d + 1`, and a midnight between the date and the approval gives `d + 1` at most. So the proposal is -1 to 1 day old when it is judged, and refused from 8: seven days of room, plain from the numbers, no new test. With the Sunday of (a2) it would be up to 7 days old, still fresh, with one day of room. The edge itself is held by `test_a_proposal_is_stale_from_the_eighth_day_of_the_user_s` (`proposals/test_nutrition_proposals.py` 470), in two zones.

### Q3. The second showing

A plugin loaded with `-p` replaces the name `utc_now` in `src/trainsync/entrypoints/api/app.py`'s module by `utc_now() + N days`, so `create_app` hands the app that clock. Carried out in this run on `git archive HEAD` in the verify image, with the helper's default date changed in memory in place of the edit:

| Run | Default clock | Targets proposal dated | Result of `test_account_lifecycle.py` |
| --- | --- | --- | --- |
| R1 | real, 2026-12-22 | 2026-12-13, as it is | the five red at 161, `409 proposal_stale`; the sixth test (the owner's account) green |
| R2 | 10 days back | 2026-12-13, as it is | 6 passed |
| R3 | real | the judged day | 6 passed |
| R4 | 8 days on | the judged day | 6 passed |
| R5 | 400 days on (2028) | the judged day | 6 passed |
| R6 | real | 7 days before | 6 passed |
| R7 | real | 8 days before | the five red at 161, `409 proposal_stale`, both cases of the parametrized test among them |

- Proven: the five follow the app's clock, over a change of year too, and still reach the check, whose edge lies between 7 and 8 days.
- Not proven: a day on which the database's `now()` has moved with it. In R4 and R5 the rows' `created_at` stays real, so the app stands ahead of them. On a real later day the two agree, as in R3.
- Cost: 16 to 24 s a run and under 20 s to install. R4 and R5 took 145 and 144 s; the same command with 8 days on took 23 s when run again, and the tests' own times were the same in both. What the two waited for is not known; it was not the shift.

### Q4. The list of scope item 2

Every rule under `src/trainsync/modules/proposals/` that compares a proposal's date or a row's age, and what gives it the other side:

| Rule | Compares | With |
| --- | --- | --- |
| `is_stale` (`nutrition/approval.py` 38) | a targets proposal's `review_date` + 8 days | the user's local day by the caller's clock: `approval.py` 106 for an approval, `router.py` 70 for every answer |
| staleness of a program's proposal (`approval.py` 138, `router.py` 75) | its `base_version` | the program's version; no date |
| `expire`, `of_reviews`, `nutrition_since` (`repository.py` 144, 84, 128) | `review_date` | the Sunday the job is given as an argument |
| `to_announce` (`repository.py` 102; `ANNOUNCED_FOR`, `src/trainsync/modules/notifications/proposals.py` 93) | `review_date` | yesterday by the worker's clock |
| `due` (`review.py` 81) | no row | the worker's clock |
| `judged`, `_same_days_since`, `_a_week_ago` (`rules/exposures.py` 79, `rules/adherence.py` 91, `llm/bounds.py` 240) | a program version's `created_at` | a session's start, or days counted from the review's Sunday |
| the start of a weight goal (`nutrition/inputs.py` 88) | the goal's `created_at` | the days of the weights |

No rule reads a proposal's own `created_at`; it is only shown. The 8 days of flow 7g are the life of a Redis key after a press (`src/trainsync/modules/chat/proposals.py` 52), and compare nothing.

Every call: 36, read with Python's `ast`. 25 take the default date, 10 give one, and `propose` passes its caller's on.

| Calls with the default date (P: a program's, N: targets) | Clock of the code under test | Turns red |
| --- | --- | --- |
| `users/test_account_lifecycle.py` N 159 | the machine's | **since 2026-12-21; fixed here** |
| `users/test_account_lifecycle.py` P 139 | the machine's | never: judged by its version; a rejection asks nothing |
| `test_tenant_isolation.py` N 242 | the machine's | never: Bob's four calls answer 404 in `ProposalRepository.get` or `locked` before any date; the fixed text of an explanation reads none; Alice's answer is asserted on `status` and `note`. It has been `stale` since 2026-12-21 and nothing asserts that. Bob has no nutrition profile, for whom `is_stale` is true on any day, so the proof is as strong as before |
| `test_tenant_isolation.py` P 233 | the machine's | never: `stale` is asserted, and goes by the version |
| `proposals/test_nutrition_proposals.py` N 140 | `NOW` 2026-12-14 (64); in the test of the eighth day the test's own (489) | never |
| `proposals/test_proposal_locks.py` N 479, P 105 | `NOW` 2026-12-14, passed to `approve` and `reject` (76, 100) | never |
| `proposals/test_proposals_api.py` P 189 | `NOW` 2026-12-13 (42) | never |
| `proposals/test_llm_draft.py` P 468, 474, 532, 710 | `NOW` 2026-12-17 (93) | never |
| `proposals/test_llm_explanation.py` P 126, 268, 330, 634; N 546, 549, 580 | `NOW` 2026-12-17 (97) | never |
| `proposals/test_review_schedule.py` P 74, 173; N 170 | the case's `now` (50) | never: who is due goes by kind and status; its `datetime.now` (81, 179, 184) fills columns that are asked for null alone |
| `training/test_engine_weight_suggestion.py` P 247 | `APPROVED` 2026-12-13 (50) | never: judged by its version, whose date the test writes |
| `notifications/test_proposal_messages.py` P 680 | the test's `world.now` (115, 207, 722) | never |
| `tests/support/proposed.py` N 107, and P 94 without a date | its three users: `notifications/test_proposal_messages.py` as above; `chat/test_proposal_presses.py` and `chat/test_proposal_explanations.py` by `tests/support/pressed.py` (`now`, 46, 90, 169) | never |

The ten calls that give a date give a fixed one, against a clock or a Sunday that is fixed too: `proposals/test_llm_beside_review.py` 125 and 238, `proposals/test_llm_explanation.py` 600, `proposals/test_nutrition_proposals.py` 485, `proposals/test_nutrition_review.py` 125 and 134, `proposals/test_program_review.py` 94, `proposals/test_proposal_locks.py` 636, `proposals/test_proposals_api.py` 585, `proposals/test_target_inputs.py` 282. Never.

| Imports of `SUNDAY` | Clock | Turns red |
| --- | --- | --- |
| from `tests/support/proposals.py`: `chat/test_proposal_presses.py`, `notifications/test_proposal_messages.py`, `proposals/test_nutrition_proposals.py`, `test_proposal_locks.py`, `test_proposals_api.py`, `test_review_schedule.py` | as above | never |
| `proposals/test_llm_beside_review.py`, `test_nutrition_review.py`, `test_program_review.py` | `NOW` 2026-12-14 in the worker's ctx, the two burst workers' too (`test_nutrition_review.py` 554, `test_program_review.py` 632); the evening of each Sunday in `test_four_sundays` | never |
| `notifications/test_sunday_to_monday.py` | the test's `now` (106, 112, 121) | never |
| `proposals/test_review_inputs.py`, `test_target_inputs.py` | none: the Sunday is an argument | never |
| `tests/support/eaters.py` | none: it numbers days from it | never, by its users above |
| from `tests/support/reviews.py`, which has its own: `tests/unit/modules/proposals/test_llm_bounds.py`, `test_llm_property.py`, `test_rules_exercises.py`, `test_rules_program.py`; and `test_review_due.py`, `test_targets.py`, which write their own | none: pure functions | never |

Rows with the machine's `created_at`: every weight goal whose start a review reads is dated by its test, and the versions of a program are dated by `add_lifter` or by the test. The few versions that keep the machine's time (the hand edit in `proposals/test_proposal_locks.py`, the program of `_waiting_program` in `proposals/test_nutrition_review.py`) are compared with days up to 2026-12-14 alone, so they stand after them already and can only move further away. The fixtures that lie in the future today (food and weights up to 2027-01-02) are read beside dated goals alone.

Tried, not only read: all these files (the first table's without the account tests, the second's, and the two unit files of the chat that use the same support) with the default clock 400 days on and nothing else changed: 1376 passed in 8:01. That run moves the clock of the API and of the worker, not the database's `created_at`; for that the paragraph above is the argument, read and not run.

### Steps

1. Log entry first. `git status`: P9.20's files are still there and are not touched.
2. `_seed` as under Q1, and S2's sentence in `tests/support/proposals.py`. Nothing else in either file.
3. `ruff check` and `ruff format --check` on both files, and `ruff format --check` on this brief and the log (P9.13's lesson).
4. In the verify image, on a copy of the changed tree, the five by their node ids and the whole file:
   - green with the real clock, with 8 days on and with 400 days on (acceptance row 1);
   - red edit E1, `review_date` eight days before the judged day: each of the five red at the approval in `_seed` with `409 proposal_stale`, read by name, both cases of the parametrized test (row 2); E1b, seven days before: green;
   - red edit E2, the approval and its assertion taken out of `_seed`: expected, not run yet: `test_export_has_every_row_of_mine_and_no_secret` red at the rows of the proposals (313 to 321), and the other four green, because they count the proposal's row and not its status. So the assertion in `_seed` is what holds the approval for those four, today as after the change.
5. The diff of `test_account_lifecycle.py` read line by line into the log: no assertion changed (row 3). The list above goes into the log by reference to this section (row 4).
6. `docker version`, mains, about 6 GB free, the Docker VM's cache given back; then `make verify-linux` on the final tree, its container followed with `docker logs -f` into a file (row 5). The last one took 57 minutes, on battery (18:10 to 19:07 UTC on 2026-12-21, `docs/log/P9.20.md`). If the stats budget test alone is red, its timings go into the log.
7. `git diff --cached --stat` before the commit: the two test files, `docs/log/M7.md` and this brief, staged by name. The trailer names the model of that run.

Order: 1 to 5 are minutes of machine time; 6 decides the length of the run. No new test, no change to a count of tests: 6 in the file before and after.

## Gate 1

Approved by: lead, under the Hevy delegation, 2026-12-23, 00:05 UTC, with A1 to A6. Where they differ from the Plan, they count. That the delegation covers a maintenance task which a task of its scope needs is M2's precedent (`docs/log/M2-brief.md`, "Gate 1"); the owner was told on 2026-12-22 and has not answered. Sources: the spec, ADR 0046, the code as the lead read it (`entrypoints/api/app.py` line 114, the app's clock is `utc_now`; `tests/support/accounts.py` line 36, an account's zone is UTC; `proposals/models.py` line 146, `review_date` is a plain date; `nutrition/approval.py` lines 22 and 38), and the Plan's probes R1 to R7.

- A1. **S1: (a1)**, the day of the app's own clock. Nothing reads the weekday, and seven days of room is better than one for a seed whose job is to be approved. The two program proposals of `_seed` keep the helper's date, as the Plan says.
- A2. **S2: (a)**, the two lines of docstring in `add_nutrition_proposal`, added to the scope at this gate. The sentence is tried against the code like any other (lessons, "Design and documents"): it names the eight days, the day they are counted from and whose clock judges. Nothing else in `tests/support/proposals.py` changes; `review_date` keeps its default.
- A3. **S3: yes.** The plugin stays in the scratch folder and nothing of it is committed. The log says what it proves and what it does not, in the Plan's words under Q3 ("Not proven"). The runs of step 4 are made on the changed tree itself, not with the date changed in memory as in the plan run.
- A4. **S4: the same assertion.** The spec's second criterion now says "at the same assertion, the approval in `_seed`" (changed by the lead with this gate); the log gives both line numbers.
- A5. **E2 is run, and the log says what it showed**, whichever tests go red; the Plan's expectation is not copied into the log as a result. If the other four stay green without the approval, that is a fact about the tests as they were before this task, named under "Open questions" and not fixed here.
- A6. **Files in scope**: `tests/integration/modules/users/test_account_lifecycle.py`, `tests/support/proposals.py`, `docs/log/M7.md` and this brief, nothing else. `test_tenant_isolation.py`'s stale targets proposal stays as it is: nothing asserts on it, and the Plan shows the proof is not weaker. One implement run, to `backend-deep`. Before step 6: Docker, mains power and about 6 GB free, the Docker VM's cache given back; on battery the run waits up to ten minutes and then stops and reports. A red test other than the stats budget test stops the run with a report.
