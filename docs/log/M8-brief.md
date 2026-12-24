# Task M8: A piece sent again beside its broken-off request no longer spoils the import's file

Status: done (Gate 1 and Gate 2, 2026-12-23, under the Hevy delegation; closing entry in `docs/log/M8.md`)

## Goal

An upload of a Health export that goes on after a break ends `done` also when the server has not yet noticed the break: a request for a piece that ends late never takes away bytes that another request stored and the import's count holds. What P9.3 promised about a piece that breaks off stays true and tested.

## Task spec

`docs/tasks/M8-a-piece-sent-again-beside-its-broken-off-request.md`. It holds the scope, the acceptance criteria and the "Verify" command. Where this brief and the spec disagree, stop and ask.

## Shown in

The Apple Health page of the web app (`/me/health`, P9.20), and the guide's curl walk (`docs/apple-health-import.md`, section 5): an upload that went on after a break ends "done" where it could end "damaged". Nothing new is drawn. The owner sees it at the Phase 9 checkpoint (P9.10), in owner checks 70 and 75.

## Design references

- `docs/architecture.md`: flow 1i (the import of an Apple Health export), the step on a piece ("the body is written … at its offset as it comes, never held whole, after the file was cut back to the offset … Only then one transaction takes the …"), and in the failure table the rows "An upload of an Apple Health export that breaks off in the middle of a piece" and "The disk of the imports fills".
- `docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md`, "Decision" and "Update (as built, 2026-12-20)": the upload in pieces, the count in the database as the one truth of how much is there, no finish route.
- `docs/log/P9.3-brief.md`, the Plan's "Q1. The routes, and how a piece is written", accepted at its Gate 1, and `docs/log/P9.3-qa.md`, "For the owner", "Two pieces of one import at once": pieces of one import are not locked against each other. That decision stands; this task closes one consequence of it.
- `docs/log/P9.20-qa.md`, finding 1, and `docs/log/P9.20-brief.md`, L2.
- The code as built: `src/trainsync/modules/apple_health/upload.py` (`write_piece`), `upload_router.py` (`put_piece`, `_write`), `import_repository.py` (`count_piece`, which counts only while the count stands at the offset).
- `docs/conventions/design-rules.md`: every write that can be repeated is idempotent; what a log line holds.
- Research: none.

## In scope

- `src/trainsync/modules/apple_health/upload.py`; `upload_router.py` and `import_repository.py` only where the plan shows that the fix needs them, named in the plan.
- `tests/unit/modules/apple_health/test_upload.py`, `tests/integration/modules/apple_health/test_health_import_upload.py`, and a test helper under `tests/support/` that the plan names.
- `docs/architecture.md` (flow 1i's step on a piece, the failure table's row of an upload that breaks off, and that row's list of tests) and `docs/apple-health-import.md` (lines 104-105 and 243-244 only), each changed only where the fix makes a sentence untrue or true again.
- By Gate 1 (A2, A3): `scripts/prod_check.py`, `_Upload.break_off` and its docstring alone; the failure table's rows of two pieces at the same moment and of a disk that fills, their sentences on the cut and their test names alone.
- `docs/log/M8.md` (your entries) and this brief's Plan section.

## Out of scope

- The API in every part: routes, statuses, codes, headers, bodies, `docs/openapi.json`, `web/src/lib/api-types.ts`. Stop and ask if only a change there closes the case.
- `migrations/`, a table, a setting, `src/trainsync/core/`, the import's token and its scope, the worker's read (`import_job.py`, `export_*.py`), the sweep.
- A lock, a queue or another mechanism between requests, unless the plan shows that nothing less closes the case; then the plan names the options and Gate 1 decides. The API runs as more than one process only if a compose file says so: the plan reads it before it relies on anything a process holds.
- Everything under `web/`, and `docs/diagrams.md`: P9.20's fix round changes them at the same time (see "Parallel safety").
- `docs/decisions/`: a sentence of ADR 0050 that the fix makes untrue is named under "Open questions" in the log; the lead changes it.
- `tests/integration/modules/stats/test_stats_performance.py` (the lessons' wall-clock test; M5 is the owner's question).
- A new dependency, also for a probe inside the project's environment.
- `CLAUDE.md`, `AGENTS.md`, `.claude/`, `docs/conventions/`; the owner's `.env` and `docker-compose.override.yml`.

## Contracts

None: no migration, no API change, no setting. A plan that needs one stops and says so.

## Acceptance

| Acceptance criterion | Test or command that will prove it |
| --- | --- |
| The two-connection case ends with the file byte for byte and the import `done` | an integration test in `test_health_import_upload.py`: the first request for a piece held open in the middle of its body, the same piece stored and counted by a second request, the next piece stored, then the first request ended, once by breaking off and once by ending short; the file compared byte for byte, the state read. Its red run: the fix taken out on a copy. No real sleep: the body of the first request waits on an event the test sets |
| What P9.3 promised stays true and tested | `test_a_piece_that_breaks_off_counts_nothing_and_the_upload_goes_on`, `test_a_write_that_fails_is_cut_back_and_counts_nothing`, `test_a_count_that_fails_leaves_bytes_the_next_piece_cuts_away`, `test_a_file_sent_in_pieces_arrives_byte_for_byte`, `test_a_piece_sent_again_changes_nothing`, `test_a_piece_counted_meanwhile_is_told_where_the_upload_stands` and the tests of `tests/unit/modules/apple_health/test_upload.py`: green, none removed, skipped or loosened; a changed assertion named in the log with the old one, the new one and why it is no weaker |
| The table of orders of events is in the log | the plan's table (two requests for one offset; the late request against the next piece; each of start, loop and fault), each row with its test or the reason none is needed |
| Against a compose stack the case ends `done` | the dev's own probe on a throwaway Compose project, or QA's `late.cjs` read first and then run; the output in the log, the stack taken down |
| The sentences of scope item 3 say what the code does | each sentence quoted in the log, before and after, or "unchanged, still true" with the line of code it rests on |
| `make verify` green | `make verify-linux` on the final tree, with the stats budget test's timings logged if it is the one red test |

## Parallel safety

No serialised area. The task runs **in a worktree of its own**, `C:\Users\seumu\Documents\GitHub\trainsync-upload-retry`, on the branch `upload-retry`, taken from `adaptive-programs`; it is merged back by the lead when the task is closed. Work nowhere else: the main working copy (`C:\Users\seumu\Documents\GitHub\trainsync`) belongs to P9.20's fix round, a frontend task that runs at the same time and changes `web/`, `docs/diagrams.md` and `docs/log/P9.20.md`. Neither task touches the other's files ("Parallel work" in `docs/conventions/agent-workflow.md`; `docs/log/P9.20-brief.md`, L5).

Heavy checks run one at a time on the machine. Name every container of this task `m8-…` and its Compose project `m8…`. Before `make verify-linux`, a compose stack or another heavy check, read `docker ps`: while a container named `p920…` runs, wait in short steps, and after thirty minutes stop and report. The containers named `m119r1…` and `real-estate-…` and every other container that is not this task's are never stopped. In plan mode no heavy check runs at all: single test files in the verify image at most.

## Risks and open questions

Risk level: high. By the list alone it would be medium: no table, no migration, no token, no dependency. It is set high because the code decides whether a user's upload of up to several gigabytes survives, a wrong fix fails silently until the file is read, and the fault is a race between two requests. Sent to `backend-deep`.

- **The fix must not trade one loss for another.** Without any cut-back on a fault, bytes of a broken piece lie beyond the count until the next piece cuts them: the plan shows that nothing reads the file before then, above all the last piece (what makes the file `queued`) and the worker's read, and what happens to an upload that never goes on (the sweep).
- **A late request can also write, not only cut.** The first request can go on writing its body into the region of a piece that a second request has already stored and counted, and its cut at the start can fall after the second request's write began. The plan's table covers these orders, not the fault path alone.
- **A check of the count on the fault path is a read of the database inside an error path**, with the request already failing or cancelled (`ClientDisconnect`, a cancelled task). If the plan takes that way, it shows that the check cannot itself be cancelled halfway into a wrong cut.
- Lessons that bear on this task (`docs/conventions/lessons.md`): "Every task" on heavy checks (Docker answering, mains power, free memory, one at a time, containers named and followed); "Tests" on a test that must fail without the change and on no real sleep; "Tooling" on the stats budget test. From QA's round on P9.20, not yet in the file: test a retry with the first connection still open, and close it after the retry was counted.
- QA's probe of the case lies outside the repository, in the session's scratch folder: `C:\Users\seumu\AppData\Local\Temp\claude\s\994364239188\scratchpad\p920-qa\e2e\late.cjs`, beside the harness it ran in (`e2e.sh`, `overlay.yml`, `seed.py`). Read it; copy what you need into a scratch folder of your own; commit none of it. A reboot can clear that folder: if it is gone, the spec's Context describes the case.
- How long the Funnel and Caddy keep a dead connection is not known (P9.20's QA, "For the owner"). This task does not measure it and does not depend on it.

## Plan

Written by the dev agent (`backend-deep`, Claude Opus 5.6) in the plan run of 2026-12-23, on `731a572`. Code paths are under `src/trainsync/modules/apple_health/`, tests under `tests/unit/modules/apple_health/` (U) and `tests/integration/modules/apple_health/` (I) where nothing else is said.

In short: **the file of an import is never made shorter by a piece, neither at a piece's start nor on a fault.** Two `ftruncate` calls go out of `write_piece` and nothing takes their place. The cut-back on a fault is only half of the cause: the cut at the start spoils a file too (orders 5, 6, 7 and 9 below), so the first two ways the spec names would leave the task's goal unmet.

### Stops for the lead

- **S1. The fix.** (a) No cut at all. (b) No cut-back on a fault, the cut at the start stays. (c) Both cuts, each under the import's row and only while the count stands at the offset. (d) A file of its own per request, moved into the upload under the row. Of the 16 orders tried, 16 end `done` with (a), 11 with (b), 13 with (c); (d) was not built. Recommendation: **(a)**. It is the smallest change and the only one of the three tried that closes every order.
- **S2. `scripts/prod_check.py` comes into scope.** `_Upload.break_off` (332) waits until the file on the disk is back at the offset ("the half piece cut away"). With (a), (b) or (d) that never happens, `make prod-check` fails, and it is a CI job (`.github/workflows/ci.yml` 84-94) that `make verify` does not run. (i) Line 332 goes and the docstring (319-320) says that the half is not counted and is written over: the piece is then sent again without waiting for the old request's end. (ii) As (i), and the connection stays open until the piece sent again was counted, so that CI holds this task's case through Caddy. Recommendation: **(i)**; (ii) is about five lines more and is work the spec does not ask for.
- **S3. Two more rows of the failure table in `docs/architecture.md`.** Row 2335 (the disk fills) says that a failed write "is cut back" and names two tests that S4 renames; row 2329 says "**Not tested**: two different pieces of one import written at the same moment", which T1 now does. The brief lists only row 2328. Recommendation: **both into scope**, those sentences alone.
- **S4. Five tests get other names**, because theirs say "cut away", "cut back" or "as it was", which stops being true; the brief's Acceptance table names two of them. None is removed (section 4). Recommendation: **yes**. If the names must stay, their docstrings say what is meant.
- **S5. Two sentences this task may not touch become untrue**: `docs/diagrams.md` 3093 (diagram 45: "cut back to the offset, write as it comes, fsync"; to become "write at the offset as it comes, fsync") and the comment in `web/src/features/health/upload/sender.ts` 6 ("the API cuts back what a broken piece left"; "writes over"). Recommendation: **the lead changes both after the merge**, when P9.20's fix round no longer holds the files.
- **S6. What stays open, as today:** two requests for one place that carry *different* bytes. The late one can still write its bytes over counted ones. It needs a user who starts an upload with one file, reloads within the first piece and goes on with another file of exactly the same number of bytes (the page refuses another size), or two senders with different files; once a piece is counted, a second file spoils the upload with or without this. The zip's CRC-32 then refuses the file (`damaged_zip`) and nothing wrong is stored. Only (d) or a mechanism between requests closes it. Recommendation: **accept it**, as P9.3's Gate 1 did; row 2329 goes on saying that nothing locks them.
- **S7. ADR 0050** has no sentence that becomes untrue. The choice is not obvious from the code, though, and somebody will want to put the cut back. Recommendation: the lead adds to its "Update" section: "**Point 1, a broken piece.** A piece never shortens the file: what a broken one left beyond the count is written over by the next pieces. A cut can take bytes of another request for the same piece, which the count holds or is about to hold (M8)."

### 1. The cause

- `put_piece` reads the count before the body (`_upload_of` 124-125, no transaction stays open), compares the offset with it (296, 300), and calls `write_piece` through `_write` (312). `write_piece` cuts the file to the offset (81), writes each chunk at its own handle's position (84-89), syncs (93), and on any fault cuts to the offset again (94-97). Only then does `count_piece` take the row and count, if the count still stands at the offset (71).
- So the count is checked under the row, but the file is not: each cut acts on a count read earlier, up to a whole body ago. Whatever another request has written above the offset since then goes, also when it is counted.
- Two faults follow, not one. **The cut on a fault** takes bytes another request stored (QA's case). **The cut at the start** takes bytes of a request that is still under way: when that one ends whole, it counts bytes that the retry removed.
- What the retry of the page adds: it aborts a stalled piece after 60 s and sends again from 2 s on (`transport.ts` 53, `sender.ts` 28). The API sees the end of the first request only when the gateway passes it on.
- The API is one process: `Dockerfile` 32 starts `uvicorn` without `--workers`, and no compose file sets replicas. The fix does not rest on it.

### 2. The orders of events

F is the first request for a piece at offset N, R the second for the same offset, X the next piece at N + P, here the last one, so that the count becomes the size and the import `queued`. "File" is its length. Each order was run through the API with a made-up export of three pieces and then read by `run_read`; "today" is `731a572`, "fixed" is (a).

| # | Order | Today | Fixed | Held by |
| --- | --- | --- | --- | --- |
| 1 | F half, F breaks off, R whole, X | cut at F's end; `done` | F's half stays beyond the count until R writes over it; `done` | `test_a_piece_that_breaks_off_counts_nothing_and_the_upload_goes_on` |
| 2 | F half, R counted, F breaks off, X | **on a fault:** count 2P, file 1P; X writes behind a hole; `damaged_zip` | whole at every step; `done` | no test of its own: order 3 with the end one step earlier |
| 3 | F half, R and X counted, F ends: breaks off, short, too long, disk fault, cancelled | **on a fault:** count at the size, file 1P; `damaged_zip`, each of the five | unchanged by F's end; `done` | T1 (breaks off, short, too long), T3 (disk, cancelled) |
| 4 | as 3, but F's body goes on and arrives whole | **the loop:** F writes the same bytes again and gets `409`; `done` | the same | T1 (whole) |
| 5 | F let in, R and X counted, only then F starts, and breaks off | **at the start:** count at the size, file 1P; `damaged_zip` | nothing is cut; `done` | T3: no way out of `write_piece` changes a byte outside the piece |
| 6 | as 5, but F arrives whole | **at the start:** X's bytes are gone, file 2P; `damaged_zip` | `done` | T3 (whole) |
| 7 | F half, R starts and has a quarter, F arrives whole and is counted, R breaks off, before or after X | **at the start:** R took F's half, so F counts a hole of a quarter piece; then the cut on the fault as well; `damaged_zip` | whole from F's count on; `done` | T2 |
| 8 | as 7, but R arrives whole | spoilt from F's count to R's end, then whole; R gets `409`; `done` | whole from F's count on | T2 looks at the file while R is open |
| 9 | the last piece: F written and in its `fsync`, R let in and started, F counted, the worker reads while R is open | **at the start:** the worker reads a file that ends in the middle of its last piece; `damaged_zip` | `done` | T2 looks at the whole file with R open, T3 |
| 10 | F half, R a quarter, both break off, the upload goes on | `done` | `done` | order 1 twice |
| 11 | X against F's writes | F writes in N to N + P, X from there on: no byte in common | the same | T1 (whole) |
| 12 | X's cut at its start against F | takes nothing below N + P. Pieces of other lengths (F longer than R and X behind R): X cuts F's tail and writes it itself; F's own end then spoils the file as in 3 | no cut; `done` | no test: F's tail is the same bytes, and the case needs a sender that changes its piece size |

Why (a) holds in every order, also those not listed, for requests that carry one file:

1. No request makes the file shorter; the open makes it empty, and the import's end removes it whole.
2. The count moves over a piece only by a request that wrote every byte of it at its place and synced it (`upload.py` 84-93, `import_repository.py` 71-73).
3. A request writes only between its offset and its offset plus its length (`upload.py` 86, before the write), which is never past the size (`upload_router.py` 307).

So a byte below the count was written, is never cut, and can only be written again with the same value. When the count is the size, the file is exactly as long as the size and every byte of it is counted.

What bytes beyond the count can do until then (the brief's first risk): nothing reads them. The worker opens the file only after a claim, and an import still `uploading` is `not_queued` (`import_repository.py` 228; `test_an_import_that_is_not_queued_is_not_read`). The last piece makes the import `queued` only when the count is the size. An upload that never goes on loses its directory whole by the sweep, a cancel or the account's deletion. They cost at most one piece, 8 MiB, of disk per import; the file never passes the size it was opened with, which `HEALTH_IMPORT_TOTAL_BYTES` already counts.

### 3. The fix, and what was set aside

`write_piece` loses line 81 and lines 94-97; `lseek` stays, and so do every fault, status, code and log line. `upload_router.py` changes in its docstring alone (10-12), `import_repository.py` not at all. No API change, migration, setting, dependency or lock.

| Way | Orders `done`, of 16 | Why not |
| --- | --- | --- |
| Today | 4 | |
| **(a) No cut at all** | **16** | |
| (b) No cut-back on a fault, the cut at the start stays | 11 | 5, 6, 7 and 9 stay. It would leave two of the existing tests and diagram 45 as they are |
| The cut-back on a fault only while the count stands at the offset, under the row (QA's first suggestion) | 11 | the same four orders, and a database read in an error path |
| (c) Both cuts only under the row while the count stands at the offset | 13 | 7 and 9 stay: F's bytes are written but not yet counted, so the count still stands at the offset and R's cut is let through. No look at the count can see them |
| (d) A file of its own per request, moved under the row | not tried | closes S6 as well, but writes every byte twice, holds the row for 8 MiB and an `fsync`, and leaves files to clean up |
| A lock per import, or "the newest request wins" | not tried | with a lock the retry waits for the dead connection, as long as the gateway keeps it; the other needs state shared by all requests. Neither is needed, since (a) closes the case |

One more edit was tried because it looks tidy: cutting the file to the piece's *end* after its last byte. It spoils orders 4, 6 and 8 (13 of 16) and is a red edit below.

### 4. The existing tests

Read against (a); the changed assertions compare the whole file, as the old ones do. "Old" pinned the file to the counted bytes. "New" pins it to the counted bytes and exactly those that came, and then sends the piece again and compares with the whole: that second half is what the cut was for, and most of these tests did not have it.

| Test | Line | What becomes of it |
| --- | --- | --- |
| I `test_a_write_that_fails_is_cut_back_and_counts_nothing` | 307 | renamed `test_a_write_that_fails_counts_nothing_and_the_upload_goes_on`. 342: `== DATA[:PIECE]` becomes `== DATA[:PIECE + 1000]` (the one chunk that was written). Added: the disk works again, the pieces from the count on, `queued`, the file `== DATA`. Status, code, count and log line unchanged. No weaker: the old test never showed that the upload goes on after a disk fault |
| I `test_a_piece_that_breaks_off_counts_nothing_and_the_upload_goes_on` | 244 | 263: `== DATA[:PIECE]` becomes `== DATA[:PIECE + cut]`; the count and the end (265-267) unchanged; the docstring's "cut away again" |
| I `test_a_count_that_fails_leaves_bytes_the_next_piece_cuts_away` | 354 | renamed `test_a_count_that_fails_leaves_bytes_the_next_pieces_write_over`. The uncounted piece gets bytes of its own (`b"x" * PIECE`), so that a leftover shows. 387: `== DATA[:1000]` becomes `== DATA[:1000] + b"x" * (PIECE - 1000)`; the end (`queued`, `== DATA`) unchanged and now stronger: before, the leftover was the right bytes already |
| U `test_bytes_left_beyond_the_offset_are_cut_away_before_the_piece` | 58 | renamed `test_a_piece_leaves_what_stands_beyond_its_end_to_the_next_one`. 61: `== BEFORE + b"0123456789"` becomes that and the rest of the leftover; added: the next piece, longer than the rest, and the file has nothing of it |
| U `test_a_piece_that_breaks_off_at_any_mib_leaves_the_file_as_it_was` (8 cases) | 71 | renamed `…_changes_nothing_before_it`. 76: `== BEFORE` becomes `BEFORE`, the bytes that came, and what stood behind them; then the piece whole, `== BEFORE + DATA` |
| U `test_a_body_that_ends_before_its_length_is_no_piece` (3), `test_more_bytes_than_its_length_are_refused` (2) | 80, 88 | 84 and 92 in the same way; the second also shows that nothing is written past the length |
| U `test_a_disk_that_fills_or_fails_leaves_the_file_as_it_was` (2) | 98 | renamed `test_a_disk_that_fills_or_fails_changes_nothing_before_the_piece`. 116 in the same way (three chunks were written) |

Unchanged, the brief's among them: `test_a_file_sent_in_pieces_arrives_byte_for_byte`, `test_a_piece_sent_again_changes_nothing`, `test_a_piece_counted_meanwhile_is_told_where_the_upload_stands`, `test_a_body_longer_than_its_length_is_refused` (its one chunk is refused before it is written) and every other test of the two files; also `test_health_import_files.py`, `_open.py`, `_sweep.py`, `_read.py`, of which none looks at a cut file. The module docstring of `test_upload.py` (1-3) changes with them. This table was read from the code against (a) and not run ("Probes"): the implement run runs both files on (a) before it changes an assertion, and a red test that is not in this table stops it.

### 5. The new tests

**The first request held open.** `HeldPut` in `tests/support/health_imports.py`, beside `raw_put`, with the request's scope shared by both. It runs the app as a task whose `receive` waits on a queue. `part(data)` hands over a part and returns when the route asks for the next message, which it does only after that part was written; `end(*messages)` hands over the end and returns the status. No sleep; each wait is bounded by `BOUND_S` (`tests/support/apple_health.py`), so that a red run fails and does not hang.

| Test | What it does | Its red edits, on a copy |
| --- | --- | --- |
| T1, I: `test_a_request_that_ends_after_its_piece_was_sent_again_takes_nothing_away`, cases `disconnect`, `short`, `longer`, `whole` | a made-up export in three pieces; F half; the piece sent again (`200`) and the last piece (`200`, `queued`); F ends by the case (`503`, `503`, `413`, `409`); the file byte for byte, the count, `run_read` gives `done`, the row says `done` | the cut-back on a fault put back: `disconnect`, `short`, `longer`. A cut to the piece's end before the `fsync`: `whole` |
| T2, I: `test_a_piece_counted_while_it_is_sent_again_stays_whole` | F half, R a quarter, F whole (`200`): the file whole up to the count with R open; X (`queued`): the whole file with R open; R breaks off (`503`): the whole file, `done` | the cut at the start put back, alone: red at the first look at the file. The cut-back on a fault put back, alone: red at the last |
| T3, U: `test_a_piece_changes_nothing_outside_its_own_bytes`, cases `whole`, `breaks off`, `short`, `longer`, `disk`, `cancelled` | `write_piece` over a file that already holds the piece and what comes after it; after each way out, the file byte for byte | the cut-back put back: the last five. The cut at the start put back: all six. The cut to the piece's end: `whole` |

The changed tests get a red edit too: each piece appended at the file's end in place of at its offset, the mistake that leftovers make possible. T1 to T3 stand as drafts in the scratch folder and were not run. Which edit turns T1 and T2 red is read from the orders probe, which ran the same orders on the same edits; T3's is read from the code.

### 6. The sentences

`docs/architecture.md`, flow 1i, step 3:

- 1100-1102: "Then the body is written into `<HEALTH_IMPORT_DIR>/<id>/upload.zip` at its offset as it comes, never held whole, **after the file was cut back to the offset, so that what a broken piece left beyond the count goes**; then `fsync`." Untrue. New: "…never held whole; then `fsync`. A piece never makes the file shorter: another request for the same piece can still be open (a retry after a break the server has not noticed), and a cut would take its bytes. What a broken piece left beyond the count is written over by the next pieces."
- 1102-1104: "A fault of the disk **cuts it back again and** is `503`…" Untrue; the words go. The rest of the sentence stays true.
- 1107-1108: "`503 not_stored`, and the bytes beyond `received` are **cut away by the next piece**." Untrue. New: "written over by the next pieces".

`docs/architecture.md`, the failure table:

- 2328: "a body that ends short **is cut back at once** (`503 not_stored`); bytes that a crash left beyond the count are **cut away by the next piece**." Untrue. New: "a body that ends short is `503 not_stored`; the bytes it left beyond the count are written over by the next pieces, and nothing reads the file before the last one is counted. A request that ends late, after its piece was sent again and counted, takes nothing away". Its tests: T1, T2 and T3 added, the renamed ones under their new names.
- 2335 and 2329, with S3: "a write that fails all the same (`ENOSPC`) **is cut back,** counts nothing" and the two test names; "**Not tested**: two different pieces of one import written at the same moment" becomes "**Not caught before the read**: two requests with different bytes for one place, which nothing locks against each other…" (S6).

`docs/apple-health-import.md`:

- 104-105: "a piece that broke off counts for nothing, and one that arrived twice changes nothing." Untrue today, **true with the fix, unchanged**.
- 243-244: "A piece that broke off counts for nothing, and one that comes twice changes nothing." The same.

Docstrings: `upload.py` 5-7 ("cut back to the offset first … and cut back again on any fault"), 37 ("the file stands as it did before it"), 72-74 ("after the file is cut back"); `upload_router.py` 10-12 ("which the next piece cuts away"). All four untrue, all four changed.

A search of the whole repository outside `docs/log/` for "cut back", "cut away", "cut-back" and "beyond the count" gave no other sentence on this, beside S2, S5, the tests of section 4 and two task specs that tell the history; `README.md` and `docs/operations.md` 637-640 stay true.

### 7. Order of the implement run

No contracts step: there is nothing to review in it.

1. The log entry `docs/log/M8.md`, with the table of section 2.
2. `HeldPut`, T1, T2, T3, run on the code as it is: red (T1 `whole` is green there, as order 4 says; its red edit is its own).
3. `upload.py`; T1 to T3 green; the tests of section 4 changed.
4. The red edits in one harness on a copy, in the verify image, each case read by name.
5. The docstrings, `docs/architecture.md`, `scripts/prod_check.py` (S2). Each test name in the rows matched to a `def` by a few lines of Python; `ruff format --check` over the Markdown.
6. Heavy checks, one at a time, after `docker ps`: `make verify-linux`; QA's case on a throwaway Compose project `m8` (own image tags, ports read from `netsh`), today's image and the fixed one, in the probe's three modes (the old connection closed before the second try, before the last piece, after it); `make prod-check`, whose project is called `trainsync-prodcheck` by the script itself.
7. The log entry finished, one commit.

Files: `upload.py`, `upload_router.py` (docstring), `tests/support/health_imports.py`, `test_upload.py`, `test_health_import_upload.py`, `docs/architecture.md`, `docs/log/M8.md`, and with S2 `scripts/prod_check.py`.

### Probes of this run

On mains, in `trainsync-verify:local` on a copy of `731a572`, with PostgreSQL 16.16 and Redis 7 in containers of their own (`m8-pg`, `m8-redis`, `m8-probe`); nothing of it is in the repository.

- Sixteen orders (the table's twelve rows; row 3 is five runs, row 7 two, row 11 is part of row 4), on seven variants of `upload.py` and `upload_router.py`. `done` in 4 (today), 16 (a), 11 (b), 11 (the fault's cut under the row), 13 (c), 13 (a cut to the piece's end) and 6 (the cut at the start alone taken out). Every order that did not end `done` ended `failed`, `damaged_zip`.
- Not shown: how often each order happens in production, and how long Caddy and the Funnel keep a dead connection. Orders 7 to 9 need F's whole body to arrive after its sender had given it up; orders 5 and 6 need R's count to fall within the few awaits between F's look-up and its start.
- Not run: the two existing test files and the drafts of T1 to T3 on the variants. P9.20's `p920f1-web` started while the orders probe ran and still stood at 04:22 UTC, thirty minutes later, so nothing more was started and this task's containers were removed.

Approved by: lead, under the Hevy delegation, 2026-12-23, with A1 to A9 under "Gate 1".

## Gate 1

Approved by: lead, under the Hevy delegation, 2026-12-23, with A1 to A9. Where they differ from the Plan, they count. Sources: the spec, ADR 0050 (point 1 and its update), `docs/architecture.md` flow 1i and the failure table, P9.3's Plan (Q1) as accepted at its Gate 1, the code of `upload.py`, `put_piece` and `count_piece` as the lead read it today, and the Plan's probe of sixteen orders. The plan was written on `731a572`; the lead read all of it and ran nothing.

- A1. **S1: (a), a piece never makes the file shorter.** Both `ftruncate` calls go out of `write_piece` and nothing takes their place. The lead read the three reasons of the Plan's section 2 against the code: a piece is written only at an offset that was the count when the request was let in (`upload_router.py` 300), never past its length (`upload.py` 86) or the opened size (`upload_router.py` 307), and is counted only after every byte and the `fsync` (`upload.py` 90-93, `import_repository.py` 71-73); nothing reads the file while the import is `uploading`. The spec's scope item 1 names (b) and the cut under the row as ways the plan may take; the probe shows that both leave the goal unmet (11 of 16), so (a) is the one. No lock and no file per request.
- A2. **S2: (i).** `scripts/prod_check.py` joins "In scope", `_Upload.break_off` and its docstring alone: the wait for "the half piece cut away" goes, the wait for the half on the disk stays, and the docstring says that the half is not counted and is written over. Holding the old connection open there (ii) is not taken: the spec does not ask for it, and T1 to T3 hold the case. Since the script changes, `make prod-check` joins the checks of the implement run and of QA.
- A3. **S3: both rows into scope**, 2335 and 2329 of `docs/architecture.md`, those sentences and their test names alone.
- A4. **S4: the five tests are renamed** as the Plan's section 4 says. None is removed, skipped or loosened; the log lists each old and new name and each changed assertion with why it is no weaker, and every test name in the failure table is matched to a `def`.
- A5. **S5: neither sentence is changed in this task**, and not by the lead, who writes no code and no diagram: `docs/diagrams.md` 3093 (diagram 45) and the comment in `web/src/features/health/upload/sender.ts` 6 lie in the file set of P9.20's fix round. Both are carried to P9.10 (its spec, item 9), which the lead writes at this task's close; the log's "Open questions" names them.
- A6. **S6 is accepted**, as P9.3's Gate 1 accepted it: two requests for one place with different bytes are not locked against each other; the zip's CRC-32 refuses such a file and nothing wrong is stored. Row 2329 goes on saying so. It is named for the owner at the checkpoint with ADR 0050.
- A7. **S7: the note is in ADR 0050**, "Update", added by the lead in the commit of this section and accepted under the delegation; the owner reads ADR 0050 whole at the checkpoint (P9.10, item 7). The implement run reads it against the code as built and names a difference under "Open questions".
- A8. **Heavy checks beside P9.20's fix round.** `p920f1-web` is that round's build container and may stand idle for its whole run, so its name alone no longer stops this task. (1) Steps 2 to 4 (single test files and the red-edit harness in the verify image) run while no `p920f1…` container other than `p920f1-web` runs; while another one runs (the e2e stack, Playwright), wait in short steps. Remove your own `m8…` containers as soon as a run of yours ends: P9.20's agent waits on that name and stops after thirty minutes. (2) Step 6 (`make verify-linux`, the Compose project `m8`, `make prod-check`) starts only when the fix round has ended: `git log -1 --format=%s adaptive-programs` starts with `P9.20 fix:` and no `p920f1…` container runs. Wait for that in short steps, up to ninety minutes after step 5 is done; then stop and report, with the work uncommitted and the log entry current. Mains power and free memory before each heavy check, as the lessons say.
- A9. **One research file the brief did not cite**: `docs/research/large-uploads-through-funnel.md`, "Implications", Backend: Caddy has no timeout by default, so a stalled upload stays open unless the API or a route's timeout ends it. It is a reason beside the Plan's against a lock per import (the retry would wait on the dead connection) and changes nothing else in this task. That no gateway timeout ends a stalled piece is carried for the owner in the closing entry.

Next: the implement run (`backend-deep`), the Plan's section 7 with A1 to A9, in the worktree on `upload-retry`; one commit, `M8 …`, with `docs/log/M8.md`.

## The implement run, read by the lead

`581de72` (`M8 …`), on `upload-retry` from `ee172a6`. In the dev's run `make verify-linux` was green but for the stats budget test alone (05:02 to 05:44 UTC, on a clone of the final tree: unit 3776 passed, integration 1489 passed and 1 failed, `all` 342 ms of 300, coverage 98 %), `make prod-check` was OK, and QA's case on a throwaway Compose project ended `done` in all three modes on the fixed image where two of them ended `failed` before the fix. The new tests were red on the code before the fix as the Plan says, and ten red edits were read by case. The lead read the report, the entry and the diff of `upload.py`, `upload_router.py` and `scripts/prod_check.py`, confirmed the file set (eight files, all in "In scope" with A2 and A3) and that nothing under `web/`, `migrations/`, `docs/openapi.json` or `docs/diagrams.md` changed, and ran no suite. Accepted for QA, with B1 to B4.

- B1. **The run's additions are accepted**: four more red edits, the 103 neighbouring import tests, the probe of `read_export`, the stack probe and `make prod-check` before `make verify-linux`, and the completed sentence of the failure table's row on a piece sent twice.
- B2. **A6 and A7 said more than the code does, and are corrected.** A file with two requests' different bytes is not always refused by the zip's CRC-32: with an XML larger than one read the broken XML can be met first, the import then fails with a fault of the XML, and the samples read before the fault are kept (`KEEPS_SAMPLES`, ADR 0050's update, point 11). "Nothing wrong is stored" is therefore not shown, only not seen: in the run's probe of 600 files every read failed and none gave a sample its export did not hold. The lead corrected the ADR's M8 update in the commit of this section. A6 stands as a decision (no lock, as P9.3 accepted), with this as its stated risk: it is named for the owner at the checkpoint with ADR 0050's point 11, which P9.10's item 7 already holds. The comment above `KEEPS_SAMPLES` (`export_read.py` 31-43, "the zip was whole and the bytes read were its own") lies outside this task and is carried to P9.10, item 9.
- B3. **A5's two sentences** (`docs/diagrams.md` 3093, the comment in `web/src/features/health/upload/sender.ts` 6) are untrue from this commit on and are carried to P9.10, item 9, at the close.
- B4. **Next: QA, round 1, on `581de72`**, on a clone of `upload-retry`. QA makes its own `make verify-linux`, `make prod-check` and the case on a Compose project, and its red edits as one harness call. P9.20's QA round 2 runs at the same time in the main working copy: heavy checks one at a time, each run waiting on the other's named work.

## QA round 1, read by the lead

`docs/log/M8-qa.md`, on `581de72`: **PASS WITH NOTES**, two minor findings, neither in shipped code. QA's own `make verify-linux` was green but for the stats budget test alone (unit 3776, integration 1489 passed and 1 failed, `all` 335 ms of 300), `make prod-check` OK, fifteen red edits with every new case red, the case on a Compose project `done` in five modes on the fix (three `failed` before it), and 250 of 250 random orders of up to five requests `done` on the fix (56 of 60 failed before it). The lead read the report and QA's entry and ran no suite. Decided by the lead under the Hevy delegation, with C1 to C4. Gate 2 is not held yet.

- C1. **A fix round for finding 1**, as P9.3, P9.21 and P9.20 had one after a PASS WITH NOTES: T1's piece sent again and its last piece (569, 571) and T2's at 606 get `asyncio.timeout(BOUND_S)`, so that a change that makes the retry wait for the first request fails the test and does not hang it, as the Plan's section 5 promised. Its red run: a lock around `_write` on a copy; T1 and T2 fail within their bound. Nothing else changes: no code under `src/`, no other test.
- C2. **Finding 2 is the lead's and is corrected** in the commit of this section: ADR 0050's M8 update now says that different bytes outside the health data end `done`, and that a value neither file holds can be kept, with QA's case. B2's "not shown, only not seen" is thereby overtaken: it is shown.
- C3. **A6 stands for now and goes to the owner with what QA showed.** Two requests with different bytes for one place can store a value that neither file holds (81.20 kg from 71.20 and 84.90), through ADR 0050's point 11 (the samples read before a fault of the XML are kept). It needs a sender that goes on with another file of exactly the same size while its first request for the piece is still open, and, as far as QA saw, a zip whose XML is stored unpacked. One order that ended `not_a_zip` with nothing stored before M8 stores the value since; another stored it before M8 too. The lead does not hold M8 back for it: without M8 a good file sent once by one page can end as damaged, which is the case a user meets. Whether point 11 stays or the requests of one import get a lock is the owner's decision at the checkpoint (P9.10, item 7, written at the close); the lead recommends that the read keeps nothing after any fault of a file whose upload saw two requests for one piece, or after any fault at all, over a lock.
- C4. **Next: fix round 1** (`backend-deep`, fix mode) in the worktree on `upload-retry`: C1, the two test files in the verify image, the red run, `make verify-linux` on the final tree (a test file changes), one commit `M8 fix: …` with its log entry. Then QA round 2 on that commit: the fix and its red run; QA's round 1 runs stand for the rest unless QA decides otherwise. QA's two lessons are folded into the lessons at the close.

## Fix round 1, read by the lead

`440c411` (`M8 fix: …`), on `upload-retry` from `fc38680`: two files, the integration test file and the task log. T1's piece sent again and its last piece share one `asyncio.timeout(BOUND_S)` (572, 574), T2's last piece has its own (610); no assertion changed, and the two test files pass with 28 and 38 cases as before. In the dev's run `make verify-linux` on a clone of the final tree was green but for the stats budget test alone (07:54 to 08:36 UTC, on mains: unit 3776 passed, integration 1489 passed and 1 failed, `all` 447 ms of 300, coverage 98 %). The lead read the report, the entry and the diff, and ran no suite. Accepted for QA round 2, with D1 to D4.

- D1. **The red run shows what C1 asked, and one edit more.** With a lock per import around `_write` (edit A) T1's four cases fail at 572 within 31.7 s where the test file of `fc38680` hangs (`disconnect` alone was run there, stopped at 100 s); T2 fails at a wait that had its bound before. Since A never reaches the two last pieces, the dev added edit B (the next piece waits for the requests still open for the piece before it): T1 fails at 574 and T2 at 610 within 31.0 s, where both hang without the fix. The addition is accepted: without it two of the three new bounds would have no red run.
- D2. **On battery for four minutes** (07:37:18 to 07:41:24 UTC): the unedited run of the two files and the first red cases. Accepted, since they decide by a bound of 30 s and not by speed; `make verify-linux` ran on mains.
- D3. **The stats budget test read 447 ms**, more than in this task's two runs before (342 and 335). It is the one exception the lessons name, and its four timings are all above the budget as before; nothing in this commit is read by it. It joins M5 for the owner as one more reading and is not followed here.
- D4. **One older test has the same fault and is not changed in this task**: `test_a_piece_counted_meanwhile_is_told_where_the_upload_stands` (P9.3's, 494) sends its second request from inside the first one's write (512) without a bound and hangs under edit A. It is not a test of M8, QA's finding 1 names T1 and T2, and C1 said no other test. It is carried to P9.10's spec (item 8, small faults found and not fixed) at the close.

Next: QA round 2 on `440c411`, on a clone of `upload-retry`: the fix, its red run by QA's own edits, and whether round 1's runs stand for the rest. No other heavy check runs on the machine.

## QA round 2 and Gate 2, read by the lead

`docs/log/M8-qa.md`, "Round 2", on `440c411`: **PASS WITH NOTES**. Finding 1 of round 1 is closed: four edits of QA's own that make a later request wait each fail T1 and T2 at a bound in about 31 s, where the test file of `fc38680` hangs; no assertion, parameter or test name changed. One new minor finding (3), a sentence of ADR 0050's M8 update, the lead's. The lead read the report and QA's entry and ran no suite. Decided by the lead under the Hevy delegation, with E1 to E4.

- E1. **Finding 3 is the lead's and is corrected** in the closing commit: the update now says that bytes which differ in a member the read does not take end `done`, and that bytes which differ in the zip's member list can end `damaged_zip` with nothing stored. It is the third correction of that paragraph; each time the sentence said what no run had shown.
- E2. **Gate 2: M8 is accepted on `440c411`.** `make verify-linux` on that tree is the dev's run (green but for the stats budget test alone, `all` 447 ms of 300); QA's own full run was on `581de72` (the same but for `all` 335 ms), and on `440c411` QA ran lint, typecheck, unit (3776 passed) and the changed test file whole. Between the two commits one test file and documents differ. Taken as green on the reviewed commit, as P9.20's round 2 was; `make prod-check`, the Compose case and the random orders are round 1's.
- E3. **No further round.** The finding left is in a record the lead writes, and nothing in code or tests is open. A lock that blocks the event loop itself would still hang T1 (QA, no finding): no bound inside the loop can catch it, and CI's job limit ends such a run.
- E4. **Carried at the close**: to P9.10's spec, item 7 (A6 with the wrong value, ADR 0050's point 11 and the M8 update, for the owner's decision; no gateway timeout ends a stalled piece), item 8 (the older test of D4; a real phone that changes networks) and item 9 (diagram 45's line, the comment in `sender.ts`, the comment above `KEEPS_SAMPLES`); the lessons into `docs/conventions/lessons.md` on `adaptive-programs` after the merge.
