---
id: M8
title: A piece sent again beside its broken-off request no longer spoils the import's file
phase: none (maintenance outside the phases; found by QA in P9.20, round 1, finding 1)
depends_on: P9.3 (closed)
---
Written by the lead on 2026-12-23 from finding 1 of `docs/log/P9.20-qa.md`. A backend task. It runs before P9.10 and
before owner checks 70 and 75.

## Goal
An upload of a Health export that goes on after a break ends `done` also when the server has not yet noticed the
break: a request for a piece that ends late never takes away bytes that another request has stored and that the
import's count holds.

## Context
- `write_piece` (`src/trainsync/modules/apple_health/upload.py`) cuts the file back to the piece's offset before it
  writes, and again on any fault (lines 94-97). `put_piece` (`upload_router.py`) reads the count, writes, and only
  then counts the piece in one transaction (`count_piece`, `import_repository.py`). Two requests for one piece are
  not locked against each other: P9.3's Plan, Q1, accepted at its Gate 1.
- The case, shown by QA on a compose stack: half of piece 2 arrives on a connection that then says nothing (a phone
  that changed networks: no FIN reaches the server). The page tries again, the whole piece 2 is stored and counted
  (`200`), and piece 3 follows (`200`, `queued`). When the old request ends, its cut-back removes counted bytes. The
  import ends `failed`, `damaged_zip`, and the user is told to export again, though the file was good. With the old
  connection closed before the second try, the import ends `done`. No wrong value is stored in either case.
- P9.3's QA named the risk (`docs/log/P9.3-qa.md`, "For the owner": two pieces of one import at once). P9.20 ruled
  out a second tab; its own retry after a break is the same two requests.
- QA's probe, to read and not to commit: `late.cjs` in QA's scratch folder (the path is in the brief).

## Scope
1. A request for a piece that fails or ends late leaves every byte that the import's count holds as it was stored.
   How is the plan's: no cut-back on a fault (the next piece cuts before it writes), a cut-back only while the count
   still stands at the piece's offset, or another way the plan shows to be safe. The plan reads every place where a
   request for a piece cuts or writes the file (`write_piece` at its start, in its loop and on a fault) against a
   second request for the same offset and against the request for the next piece, and says for each order of events
   what the file and the count hold at the end.
2. What P9.3 promised stays true and stays tested: a piece that broke off counts for nothing; bytes left beyond the
   count are gone before the import is read; a file sent in pieces arrives byte for byte; a piece sent twice changes
   nothing; a full disk and a failed count answer as before.
3. The sentences that describe the cut-back are brought in line with the code as built: the docstrings of
   `upload.py`, flow 1i and the failure table's row of an upload that breaks off in `docs/architecture.md`, and the
   two sentences of `docs/apple-health-import.md` ("a piece that broke off counts for nothing", lines 104-105 and
   243-244), which are read against the fix and changed only if they are still untrue.

## Out of scope
- The API: no route, status, code, header or body changes, and `docs/openapi.json` and `web/src/lib/api-types.ts`
  stay as they are. If only a change of the API can close the case, stop and ask.
- A migration, a table, a setting, the import's token, the worker's read, the sweep.
- A lock, a queue or another mechanism between requests that the plan cannot show to be needed. If the plan finds
  that only one closes the case, it says so with the options and stops for Gate 1 ("Stop and ask" in `CLAUDE.md`).
- Everything under `web/`. The page's retry stays as it is.
- A new dependency.

## Acceptance criteria
- [ ] The two-connection case ends with the file byte for byte and the import `done`: a test in which the first
      request for a piece is still open when the second is stored and counted and the next piece follows, and the
      first ends after that, both by breaking off and by ending short. It is red without the fix.
- [ ] The tests of scope item 2 are green, none removed, skipped or loosened; where the fix changes what one of them
      must assert, the log names the test, the old and the new assertion, and why the new one is no weaker.
- [ ] The plan's table of orders of events is in the log, each row with the test that holds it or the reason none
      is needed.
- [ ] Against a compose stack, the case of the Context ends `done` (the dev's own probe, or QA's read and run).
- [ ] The sentences of scope item 3 say what the code does.
- [ ] `make verify` is green, with the one exception the lessons name (the stats budget test, its timings logged).

## Verify
```
make verify
```
