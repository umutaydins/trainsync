# QA report: Task M7

- Branch: `adaptive-programs`
- Commits reviewed: `ddf6c9f` (parent `4d74be8`)
- Date: 2026-12-23, round 1, 00:53 to 01:55 UTC (Claude Opus 5.6)
- Fresh session, without the dev session's transcript: yes

## Verdict

PASS WITH NOTES. One minor finding, in the brief's text. The five tests prove as much as before: what `_seed` leaves is the same, row for row, before and after the change.

## Checks

On a `git clone --no-hardlinks` checked out at `ddf6c9f`, clean before and after. P9.20's nine uncommitted files were not in it and were not touched.

| Command | Result | Note |
| --- | --- | --- |
| `make verify` (as `make verify-linux`, 00:54 to 01:36 UTC, on mains) | red by the one exception the lessons name | lint, typecheck, unit (3770 passed) and coverage (98 %) OK. Integration: 1484 passed, 1 failed, `test_stats_performance.py::test_three_years_summarise_within_budget` alone: all 433 ms, year 235, 12m 172, month 2181, against 300. `test_account_lifecycle.py`: 6 passed. Not run again. At about 76 % of the integration suite Claude Code stopped the shell around `make` for low memory; the container went on to its end, and the result is read from the container's own log and exit code |

The probes below ran after it, in the verify image, on a copy of the same clone, one at a time. A plugin of QA's own logged each staleness check (the row's date, the judged day, the answer), both clocks, and what `_seed` left.

| Probe | Clock | Result |
| --- | --- | --- |
| parent `4d74be8`, as it is | real | the five red at `_seed` 161, `409 proposal_stale` (dated 2026-12-13, judged 2026-12-23); the owner's test green |
| the five by node id | real | 5 passed (dated and judged 2026-12-23) |
| parent `4d74be8`, as it is | 9 days back (2026-12-14) | 6 passed: the state before the fault |
| the whole file | 8 days on (2026-12-31) | 6 passed |
| the whole file | 400 days on (2028-01-27) | 6 passed |
| dated 8 days back | real | the five red at `_seed` 165, `409 proposal_stale`, both cases of the parametrized test among them |
| dated 7 days back | real | 6 passed |
| dated 8 days back | 400 days on | the same five red at `_seed` 165 |
| the approval and its assertion taken out of `_seed` | real | the export test red (the fourth proposal `pending`, not `approved`); the other five passed |

How the clock was moved: `libfaketime` under the whole test process and under a throwaway copy of the Postgres image, so that every `datetime.now` in Python and the database's `now()` moved together (both logged: equal to within a second). This covers what the dev's probe names as not proven, the rows' `created_at`. Not proven: Redis kept its real clock; and a midnight between the dating and the approval was not run. That one is plain from the numbers: the proposal is then one day old, and seven days still pass.

## Acceptance coverage

| Acceptance criterion | Test or command that proves it | Fails without the change | Result |
| --- | --- | --- | --- |
| The five are green in the verify image and do not depend on the day | the five by node id; the file with the clock 8 and 400 days on, app and database | yes: the parent has the five red | ok |
| They still reach the staleness check | dated 8 days back: each of the five red by name at the approval in `_seed`; 7 days back: green; 10 checks logged per green run, 5 per red one | yes | ok |
| No assertion removed or loosened, no test skipped or deleted; the export and the purge are compared with the approved targets proposal as before | the diff: no line with `assert`, `skip` or `xfail` in it, 6 tests before and after. What `_seed` left, for all ten accounts of a run (rows per table, the targets proposal's status, applied changes and payload, the four statuses): identical on the parent at 2026-12-14 and on `ddf6c9f` today, 8 and 400 days on | not applicable | ok |
| The list of scope item 2 is in the log, each line with its verdict | the log names the brief's "Q4", as step 5 of the approved plan says; 36 calls counted again | not applicable | ok, with finding 1 |
| `make verify` green, with the one exception | the full check above | yes: the parent has five more red | ok |

## Rule check

| Rule | Result | Note |
| --- | --- | --- |
| Design first: the code follows `docs/architecture.md` and the decision records; a design change has its record | ok | ADR 0046, "from the eighth day after its Sunday on"; the rule is untouched |
| Layers: the import contracts hold and none was loosened | ok | 4 kept, 0 broken |
| Outbound calls only through the provider's client in `integrations/`; one shared HTTP client; explicit timeouts | not applicable |  |
| Repeatable writes are idempotent | not applicable |  |
| A webhook handler only validates, persists and enqueues | not applicable |  |
| Tokens and keys are encrypted at rest; no secret in a log line, a response, an export or an error text | ok | no code changed; the export test's assertions on secrets are unchanged |
| Settings come from the environment; no hard-coded URL except a default | not applicable |  |
| Tests never reach a real provider | ok |  |
| Schema changes only through migrations | not applicable |  |
| Time-dependent code takes an injected clock or sleep; no real sleep in a test | ok | the date is read from the app's own clock seam, `app.state.clock` |
| Functions are small and typed; no `Any` in a public signature | ok |  |
| Documents and diagrams changed with the behaviour | not applicable | no behaviour changed |

The two new sentences, each tried against the code:

- The comment in `_seed` holds. `_approve_targets` judges on `local_today(now, ZoneInfo(user.timezone))`, `is_stale` refuses from `review_date + 8 days`, `create_user` puts an account in UTC, and `app.state.clock` is `utc_now`. Logged: judged and dated the same day in every run.
- The docstring of `add_nutrition_proposal` holds: the eight days, the day they are counted from, the user's local day, the app's clock. It names the age alone. A missing profile or weight goal makes a proposal stale too, which it does not deny.

## Scope check

- Files changed outside the task brief: none. Three files, all in A6's list.
- Checks weakened (tests deleted, skipped or loosened; lint or type rules relaxed; an import contract loosened): none.
- Documents updated with the behaviour: none needed.
- Abstractions, flags or extension points the task did not require: none.
- Domain code in `core/`, or logic copied from another module: none.
- Design and log rules in `docs/conventions/design-rules.md` (one owning module per rule, no import upward, per-user scoping tested with two users, fixed event names, no secret or personal data in a log line): kept; the tests still seed two users.
- Lessons in `docs/conventions/lessons.md` that the change repeats: none.

The Plan's list (Q4), sampled where a wrong "never" was most likely. Of the integration files that use the helper or `SUNDAY`, two build an app and leave it the machine's clock: the account tests and `test_tenant_isolation.py`. Five more set no clock on an app of their own and were read or run: `test_review_schedule.py`, `test_proposal_locks.py`, `test_target_inputs.py`, `test_review_inputs.py`, `test_proposal_presses.py`; and `test_engine_weight_suggestion.py`, whose program versions carry a real `created_at`. These six and the isolation test, 400 days on, app and database: 112 passed. Without the isolation test, on the real clock: 107 passed. For these files that also runs what the Plan argued about `created_at` without running it. The rest of the list was not redone.

`test_tenant_isolation.py`, QA's reading: the proof is as strong with a stale targets proposal as with a fresh one. Tried by taking the user filter out of `ProposalRepository.get`, of `locked`, and of both, each with the helper's date and with today's, every wrong answer of the walk collected: 4, 2 and 7 wrong answers, the same ones in each pair, and the test red each time. With both filters out, Bob's approval of the targets answers 409 instead of 404 in both cases, because Bob has no profile. The reason goes further than the Plan's (finding 1).

## Findings

| # | Severity | File and line | What is wrong | Suggested fix |
| --- | --- | --- | --- | --- |
| 1 | minor | `docs/log/M7-brief.md`, "Q4", the row of `test_tenant_isolation.py` N 242 | It says of Alice's targets proposal "It has been `stale` since 2026-12-21". It is stale on every day: her one goal is an `e1rm` goal, and `is_stale` answers true without an active weight goal. Logged for her answer: a profile, no weight goal, stale (with the helper's date, age 10); that the date does not matter is read from the `or goal is None` of `is_stale`, not run with a fresh date for her. The verdict "never" is right, and for a stronger reason, since no date ever decided anything there | one sentence in the lead's closing entry that corrects it; the code needs nothing. Shown by reading `active_weight_goal` against `_create_everything` |

## Lessons

- A day-independence probe can move the database with the app: `libfaketime` under pytest and in a throwaway Postgres image. Postgres needs `NO_FAKE_STAT=1` and `FAKETIME_DISABLE_SHM=1`, or its children die; in the verify image `time.sleep` fails with `EINVAL` under it and goes through `select` instead.
- "Stale since a date" is checked against every condition of the rule, not the date alone: log each input of the rule, since another one (no weight goal) can decide on any day.
- To show that a changed seed leaves what it left, log the rows of both trees, the old one on a clock at which it was green, and compare them.

## For the owner

- Nothing to try by hand: test code only.
- The dev's open question (without the approval in `_seed` four of the five stay green): confirmed, the same as before this task, and no gap worth a task of its own. The deletion and the purge never read a proposal's status: `src/trainsync/modules/users/lifecycle.py` does not name proposals, and the rows go with the account. The export is where the status shows, and that test is red without the approval. For the other four, the assertion in `_seed` stops a refused approval at once, which is how this fault was seen.
- The stats budget test was the one red test again, with a month figure of 2181 ms where the dev's run had 124. The machine was short of memory during that run, and M7 changes no file under `src/`. QA did not look for the cause; it bears on M5.
- Not run: the fault suite (not under "Verify", and no path it drives changed).
