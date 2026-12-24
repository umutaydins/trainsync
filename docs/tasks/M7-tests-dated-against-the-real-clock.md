---
id: M7
title: The account tests' targets proposal no longer dated against the machine's clock
phase: none (maintenance outside the phases; found in P9.20, implement run 8)
depends_on: P9.6 (closed), P9.7 (closed)
---
Written by the lead on 2026-12-22 from the `make verify-linux` of P9.20's implement run 8 (`docs/log/P9.20.md`, the
lead's note of 2026-12-22). A backend task, test code only.

## Goal
`make verify` no longer goes red because the calendar moved: the five account tests that have failed on every tree of
`adaptive-programs` since 2026-12-21 pass on any day, and prove what they proved before.

## Context
- Red since 2026-12-21, in `tests/integration/modules/users/test_account_lifecycle.py`:
  `test_export_has_every_row_of_mine_and_no_secret`, `test_delete_ends_access_at_once_and_the_purge_removes_everything`,
  both cases of `test_the_purge_passes_whichever_key_was_created_first`, `test_delete_account_stops_hevy_at_once`. Each
  fails at line 161 of `_seed`: the approval of the targets proposal answers `409 proposal_stale`.
- Why: `add_nutrition_proposal` (`tests/support/proposals.py`) dates the proposal `SUNDAY = date(2026, 12, 13)` unless
  told otherwise. `is_stale` (`src/trainsync/modules/proposals/nutrition/approval.py`, `TOO_OLD`) calls a targets
  proposal stale from eight days after its Sunday, on the user's local day by the route's clock (`ClockDep`,
  `src/trainsync/core/deps.py`). These tests give the app no clock, so it is the machine's.
- The product is right (ADR 0046); the tests carry a date that the clock has passed. `main` does not hold the helper
  yet; the branch cannot be merged, and neither P9.20 nor P9.10 can pass Gate 2, while `make verify` is red for it.

## Scope
1. The five tests pass on any day. `_seed` still leaves what it left: an approved targets proposal, and the profile's
   protein target from it, so that the export and the purge count the same rows as before. How is the plan's: the
   proposal dated from the clock that judges it, or the app of these tests given a clock.
2. The same fault elsewhere in what uses the helper: every call of `add_proposal` and `add_nutrition_proposal` that
   takes the default date, and every test that imports `SUNDAY`, read against each rule under
   `src/trainsync/modules/proposals/` that compares a proposal's date or age with a clock. The plan lists each with the
   clock its code under test reads and the day it would turn red, or "never". One that would turn red is fixed here, in
   test code.
3. The search stops there. Other dates written in other tests are not searched by this task; one the dev agent meets on
   the way is named under "Open questions" in the log.

## Out of scope
- Any file under `src/`, `migrations/` or `web/`. If only a change there can make the five green, stop and ask.
- `TOO_OLD` and every other rule of the product.
- `tests/integration/modules/stats/test_stats_performance.py` (the wall-clock budget test; M5 is kept for it, a
  question to the owner).
- A new dependency.

## Acceptance criteria
- [ ] The five tests are green in the verify image, and the plan's way of showing that they do not depend on the day
      is carried out (a second run with the judged day moved by at least eight days, or a clock the test sets).
- [ ] They still reach the staleness check: with the proposal dated eight days back from the day the route judges, each
      of the five is red again at the same assertion, the approval in `_seed` (the red run, on a copy).
- [ ] No assertion of `test_account_lifecycle.py` is removed or loosened, and no test is skipped or deleted: what the
      export and the purge are compared with holds the approved targets proposal as before.
- [ ] The list of scope item 2 is in the log, each line with its verdict.
- [ ] `make verify` is green, with the one exception the lessons name (the stats budget test, its timings logged).

## Verify
```
make verify
```
