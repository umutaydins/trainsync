---
id: M12
title: CI: the verify job no longer ends at its time limit
phase: none (maintenance outside the phases; found by the lead on pull request #17 on 2026-12-23)
depends_on: P9.10 (closed)
---
Written by the lead on 2026-12-24 (01:20 in the owner's time). A backend task on the branch `adaptive-programs`,
because pull request #17 cannot be merged without it. It touches `.github/`: `backend-deep`.

## Goal
The `verify` job of `.github/workflows/ci.yml` ends by itself on a runner of ordinary speed, with every test run,
and its time limit still stops a job that hangs.

## Context
- The job runs `make verify` (lint, type check, unit tests, integration tests, coverage) under `timeout-minutes: 30`.
- Pull request #17, three runs of the job on trees that differ in documents alone: cancelled by a push after 26
  minutes (`f0af9c9`); green in 22 min 48 s (`5fb7dc7`, run 51372218848); cancelled by the limit after 30 min 15 s
  twice (`31465e7`, run 51451394838): attempt 1 at 84 % of the integration tests with no test red, attempt 2 at 91 %
  with the stats budget test red by then (corrected at Gate 1, A1; the lead's first reading had both at 84 %).
- In the two runs that hit the limit the unit tests took 5 min 58 s and 4 min 21 s (3780 tests) and each quarter of
  the integration tests about 7 minutes (1501 tests): about 28 minutes for the integration tests alone.
- There were 764 integration tests at the merge of pull request #16 and there are 1501 now. The limit was set
  before them.
- The lead re-ran the job once, as the delegation allows for a wall-clock reason, and did not re-run it again.
- `cancel-in-progress: true`: a push to the branch cancels the run. The fix is pushed once.

## Scope
1. The plan measures what can be measured without CI: the time of each part of `make verify` in the two runs that
   hit the limit and in the green one, from their logs (`gh run view --log`), and the slowest test files.
2. It weighs at least: (a) a higher limit for the job, with the number argued from the measured times and what a
   hang would then cost; (b) the unit and the integration tests as two jobs side by side, each with its own limit,
   with what that does to the one coverage figure `make verify` checks and to the "must be green" rule; (c)
   anything else it can show to be safe. A dependency (a test runner in parallel) is a "Stop and ask" and is not
   recommended without the owner.
3. The decided change, and the sentences that name the job or its limit (`README.md`, `docs/operations.md`,
   `docs/architecture.md`, the lessons are the lead's) brought in line.
4. No test, marker, coverage threshold or check is removed, skipped or loosened.

## Out of scope
- `make verify` and what it runs on a developer's machine, unless way (b) needs a target, which the plan then names.
- The stats budget test (M5). The other jobs. A faster test suite: a task of its own if the plan finds a cause.

## Acceptance criteria
- [ ] The log holds the measured times of the three runs.
- [ ] The workflow is valid (`actionlint` if it can be run without installing a dependency into the project, else
      the plan's way), and every test that ran before still runs, shown by the counts of collected tests before and
      after.
- [ ] After the one push, the pull request's `verify` ends by itself before the limit, both suites print their
      summary, and no test is red but the stats budget test (M5); the run's id and times go into the log. If that
      test is red, one re-run by the lead; the merge then waits for M5 (Gate 1, A2).

## Verify
```
gh pr checks 17
```
