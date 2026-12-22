# Task M7: The account tests' targets proposal no longer dated against the machine's clock

Status: draft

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

Filled in by the dev agent: steps, files, tests, order.

Approved by: <owner>, <date>
