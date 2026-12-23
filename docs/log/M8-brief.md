# Task M8: A piece sent again beside its broken-off request no longer spoils the import's file

Status: draft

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

Filled in by the dev agent: steps, files, tests, order.

Approved by: <owner>, <date>
