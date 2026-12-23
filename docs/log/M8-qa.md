# QA report: Task M8

- Branch: `upload-retry`
- Commits reviewed: `581de72` (the task commit) on `ee172a6`; base of the task `731a572`. Of `967dd40` only ADR 0050's M8 update.
- Date: 2026-12-23
- Fresh session, without the dev session's transcript: yes

## Verdict

PASS WITH NOTES

Round 1. The fix holds: no order of requests carrying one file was found that spoils the file or ends the import other than `done`. Two minor findings, neither in the code that ships.

## Checks

Run on a `git clone --no-hardlinks` checked out at `581de72`, on mains. The base image and the "before" runs come from a second clone at `731a572`, or from `ee172a6`'s `upload.py` (the same code).

| Command | Result | Note |
| --- | --- | --- |
| `make verify` | green but for the one exception | as `make verify-linux`, 05:48 to 06:29 UTC: lint, typecheck, coverage (98 %) OK; unit 3776 passed; integration 1489 passed, 1 failed, `test_three_years_summarise_within_budget` alone: all 335 ms, year 143, 12m 165, month 124 against 300 (the exception the lessons name, not a finding) |
| `make prod-check` | green | 07:29 to 07:30 UTC, through Caddy: one piece broken off and sent again at once, one twice, one at a wrong offset, 10 MB refused; read by the worker, the file gone. The older `prodcheck` image tags were put back |
| Red edits, one harness in the verify image (06:30 to 06:50 UTC) | as expected | 15 edits and the code before the fix, read by case and line; unedited 28 and 38 green. See "Acceptance coverage" |
| Random orders of requests for one import (QA's own probe) | green on the fix, red without it | 250 of 250 runs `done` on the fix. Before the fix 56 of 60 failed; with only the cut on a fault 56, only the cut at the start 51, a cut to the piece's end 44. Of the 56 before the fix, 54 broke at the look after a step (the file up to the count is not the export) and 2 at the read (`not_a_zip`, `damaged_zip`) |
| The case on a throwaway Compose project (QA's own probe, a made-up export of 21.3 MB in three pieces) | `done` in 5 of 5 modes on the fix | file compared by SHA-256 with the worker stopped, then read. Before the fix 3 of 5 failed, see below |
| `ruff format --check` on this report and the log | not run | neither holds a Python block |
| `make compose-smoke`, `make web-verify`, the web e2e, the fault suite | not run | not under "Verify" of the spec; nothing under `web/` or in the smoke script changed, and the script's step on a broken piece reads the count and not the file's length |

The stack case, first connection called F, the piece sent again R:

| Mode | Before the fix (`731a572`) | Fixed (`581de72`) |
| --- | --- | --- |
| F closed before R (control) | `done` | `done` |
| F closed after R was counted, before the last piece | file of the right length with a hole; `failed`, `token_too_long`, 9,575 samples kept | `done` |
| F closed after the last piece | file 8,388,608 bytes; `failed`, `damaged_zip` | `done` |
| F arrives whole after the last piece (`409`) | `done` | `done` |
| F arrives whole and is counted while R is under way; last piece; R closed | file 8,388,608 bytes; `failed`, `damaged_zip` | `done` |

The random orders: up to five requests open at once; pieces of one length or of random lengths; each request held at any of three points (let in but not started, between two parts of its body, all written and before its `fsync`); it ends whole, broken off, short, too long, cancelled, by a disk that fails halfway through a part, or by a count that fails; the token replaced meanwhile. After every step the file up to the count was compared with the export, and the whole file once `queued`. In 116 of the 250 runs other requests were still open, and went on writing, while the worker read.

## Acceptance coverage

| Acceptance criterion | Test or command that proves it | Fails without the change | Result |
| --- | --- | --- | --- |
| The two-connection case ends byte for byte and `done`, by breaking off and by ending short | T1 `test_a_request_that_ends_after_its_piece_was_sent_again_takes_nothing_away`, T2 `test_a_piece_counted_while_it_is_sent_again_stays_whole`, T3 `test_a_piece_changes_nothing_outside_its_own_bytes` | yes. Cut on a fault put back alone: T1 `disconnect`, `short`, `longer`; T2 at its last look; T3 in five of six. Cut at the start alone: T2 at its first look, T3 in six of six. T1 `whole` and T3 `whole`: the cut to the piece's end | ok, with finding 1 |
| The tests of scope item 2 green, none removed, skipped or loosened; changed assertions in the log | the two files; the old files of `ee172a6` run on the new code | yes. The old files fail in 16 unit and 9 integration cases, each at the one assertion the log lists | ok. 22 and 33 cases became 28 and 38; five renamed, none removed. Each new assertion is exact over the whole file, and most now also send the piece again and compare |
| A piece that broke off counts nothing; a leftover never reaches the read | `…_counts_nothing_and_the_upload_goes_on` (both), `test_a_body_that_ends_before_its_length_is_no_piece`, `test_an_import_that_is_not_queued_is_not_read` | yes: a short body or a break taken for a piece; a disk fault taken for stored; an uploading import let into the read | ok. The sweep, a cancel and the deletion remove the directory whole and look at no length |
| The table of orders is in the log, each row with its test or the reason | `docs/log/M8.md` | not applicable | ok. The stack held rows 2, 3, 4 and 7; the random orders held the rows without a test (2, 10, 12) and more |
| Against a compose stack the case ends `done` | the table above | yes | ok |
| The sentences of scope item 3 say what the code does | read against the code; every test name in the failure table matched to a `def` in the file it links (216 names, none missing) | not applicable | ok for flow 1i, the three rows, the docstrings and `docs/apple-health-import.md` 104-105 and 243-244. ADR 0050: finding 2 |
| `make verify` green, with the one exception | above | not applicable | ok |

## Rule check

The rules of `CLAUDE.md`, by their subject.

| Rule | Result | Note |
| --- | --- | --- |
| Design first: the code follows `docs/architecture.md` and the decision records; a design change has its record | ok | ADR 0050, "Update (M8)"; finding 2 on two of its sentences |
| Layers: the import contracts hold and none was loosened | ok | 4 kept |
| Outbound calls only through the provider's client in `integrations/`; one shared HTTP client; explicit timeouts | not applicable | |
| Repeatable writes are idempotent | ok | a piece sent again beside its first request now changes nothing either |
| A webhook handler only validates, persists and enqueues | not applicable | |
| Tokens and keys are encrypted at rest; no secret in a log line, a response, an export or an error text | ok | no log line changed; `make prod-check` finds no upload token in the gateway's logs |
| Settings come from the environment; no hard-coded URL except a default | ok | none added |
| Tests never reach a real provider | ok | |
| Schema changes only through migrations | not applicable | none |
| Time-dependent code takes an injected clock or sleep; no real sleep in a test | ok | the held request waits on events, not on time |
| Functions are small and typed; no `Any` in a public signature | ok | |
| Documents and diagrams changed with the behaviour | ok | diagram 45 and the comment in `sender.ts` are knowingly untrue and carried to P9.10 (A5, B3) |

## Scope check

- Files changed outside the task brief: none. Eight files, all in "In scope" with A2 and A3. `docs/openapi.json`, `web/`, `docs/diagrams.md`, `migrations/`, `pyproject.toml` and `uv.lock` are untouched.
- Checks weakened (tests deleted, skipped or loosened; lint or type rules relaxed; an import contract loosened): none. `scripts/prod_check.py` changed in `_Upload.break_off` alone: it no longer waits for the cut that is gone; that the half is not counted is still checked by its caller, and the whole upload by the read.
- Documents updated with the behaviour: flow 1i, three rows of the failure table, four docstrings, ADR 0050.
- Abstractions, flags or extension points the task did not require: none. No lock, setting or file per request.
- Domain code in `core/`, or logic copied from another module: none.
- Design and log rules in `docs/conventions/design-rules.md` (one owning module per rule, no import upward, per-user scoping tested with two users, fixed event names, no secret or personal data in a log line): ok; no query and no log line changed.
- Lessons in `docs/conventions/lessons.md` that the change repeats: "give a test with a barrier a bound, or its red run hangs" (finding 1).

## Findings

| # | Severity | File and line | What is wrong | Suggested fix |
| --- | --- | --- | --- | --- |
| 1 | minor | `tests/integration/modules/apple_health/test_health_import_upload.py` 569, 571 (T1) | Not every wait of T1 is bounded. The held request's are, but the piece sent again and the last piece are plain `put_piece` calls. A change that makes the retry wait for the first request (a lock, the obvious thing somebody will try here) makes T1 hang for good in place of failing: with a lock around the write QA stopped it after 90 s, while T2 failed after its 30 s. The project sets no pytest timeout, so CI would run into the job's limit. The Plan's section 5 promised "that a red run fails and does not hang" | `async with asyncio.timeout(BOUND_S)` around the two calls (and T2's at 606); red with a lock around `_write` |
| 2 | minor | `docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md`, "Update (M8)", last three sentences (`967dd40`, the lead's) | Two statements on a file with two requests' different bytes do not hold. "Such a file fails when it is read": not when the bytes differ outside the health data; with another route's bytes the import ended `done` (harmless, nothing is read from there; the failure table's row says it right, "where they lie in the health data"). "That it cannot happen is not shown": it can. QA stored a weight of 81.20 kg that neither file holds (one holds 71.20, the other 84.90): the import ended `failed`, `damaged`, and the value stayed. It takes two exports of exactly the same size, with the XML stored unpacked in the zip, which the API accepts and `docs/research/apple-health-export-file.md` (85-86) names beside deflate; with a deflated zip, as the 600 files were, it was not seen | "Where the bytes lie in the health data, the read fails …", and "a value that neither file holds can be among them (shown by QA with two stored zips of one size)" |

## Lessons

- A race between requests is best searched by random orders with a check after every step, run on the old code too: before the fix 56 of 60 random orders failed, and on the fix 250 passed.
- A bound belongs on every request of a test that holds one open, not only on the held one: the other requests are the ones a lock would stop.

## For the owner

- **A6, with a wrong value shown.** The decision (two requests with different bytes for one place are not locked against each other) was not judged again. But its risk is now shown and not only possible (finding 2), and M8 widens it a little. QA ran two orders on both trees. The first request goes on after the retry was counted: 81.20 kg is stored before M8 and after it. The first request is counted while the retry is under way, and the retry then breaks off: before M8 the cuts spoiled the file (`not_a_zip`, nothing stored), now 81.20 kg is stored. It needs a user who starts an upload, reloads within a piece and goes on with another file of exactly the same number of bytes, while the first request is still open, and, as far as QA saw, a zip whose XML is stored unpacked. How often the Health app writes one is not known here. The import says `failed`, and says how many samples it kept. To be read with ADR 0050's point 11 at the checkpoint (P9.10, item 7).
- How long Caddy and the Funnel keep a dead connection is still not measured. It no longer decides whether an upload survives; a dead connection now costs an open request, and up to 8 MiB of disk beyond the count until the next pieces are written over it or the import ends.
- Not tried: a real phone that changes networks in the middle of a piece (owner checks 70 and 75).
- Judgement calls by QA: finding 1 as minor, since the tests are red on the fault they are for; finding 2 as minor, since the ADR states the main point (the samples are kept) and the case is A6's.
- Beside the checks: P9.20's QA started its e2e stack in the same seconds as QA's second probe run (06:57 UTC), and the two ran side by side for eleven minutes until QA stopped its own. No timing was read from that run.

## Round 2

- Commits reviewed: `440c411` (`M8 fix: …`), on `fc38680`; of `fc38680` ADR 0050's M8 update. `7ace4ad` on top is the lead's change of the brief alone.
- Date: 2026-12-23, 08:39 to 09:14 UTC
- Fresh session, without the dev session's transcript: yes

### Verdict (round 2)

PASS WITH NOTES

Finding 1 of round 1 is closed: four changes of QA's own that make a later request wait for the one held open each fail T1 and T2 at a bound, in about 31 s a case, and the run goes on to its end. One new minor finding, one sentence of ADR 0050 (the lead's); nothing in code or tests.

### Checks (round 2)

On a `git clone --no-hardlinks` checked out at `440c411`, on mains, 7.3 GB or more free before each harness run.

| Command | Result | Note |
| --- | --- | --- |
| `make verify` | in part: lint, typecheck and unit green; the whole integration suite and coverage **not run by QA on this commit** | `make verify-linux VERIFY_LINUX_TARGETS="lint typecheck test-unit"`, 09:05 to 09:13 UTC: OK, 4 contracts kept, unit 3776 passed. Between `581de72`, on which QA ran all of `make verify`, and `440c411` one test file and documents differ (`git diff --stat`), and QA ran that file whole. The dev's full run on the final tree is cited, not checked: green but for the stats budget test (all 447 ms of 300) |
| The two test files, unedited | 28 and 38 passed | in the verify image, 1.0 and 30.3 s |
| Red run, QA's own edits (08:41 to 09:05 UTC) | as expected | the table below |
| Probe of ADR 0050's sentence on bytes outside the health data | the sentence does not hold | finding 3 |
| `make prod-check`, the Compose case, the random orders, round 1's fifteen red edits | not run again | round 1's results stand: `src/`, `scripts/`, `migrations/`, `web/`, `tests/support/` and `tests/unit/` are the same in both commits |

The red run. On `440c411` the four cases of T1, T2 and `test_a_piece_sent_again_changes_nothing` (five cases) ran in **one** pytest process, with an outer limit of 330 s: so it also shows that a request left open by a failed test, with its lock, does not hang the clean-up or the next test. On the test file of `fc38680` T1 `disconnect` and T2 ran alone, stopped at 75 s.

| Edit of the code | `440c411`: T1, four cases | `440c411`: T2 | `fc38680`'s file: T1 `disconnect` | `fc38680`'s file: T2 |
| --- | --- | --- | --- | --- |
| ROW: the import's row held `FOR UPDATE` while a piece is written | red at 572, the piece sent again, 30.7 to 31.0 s | red at 604, `HeldPut.part`, bounded before | hangs | red at 601, the same line |
| THREAD: `flock` on the file, waited for in a thread | red at 572, 30.7 to 31.0 s | red at 604 | hangs | red at 601 |
| SHARED: the last piece takes an advisory lock alone, every other piece shares it | red at 574, the last piece, 30.7 to 31.0 s | red at 610, the last piece, 30.8 s | hangs | hangs |
| READ: the last piece is answered only when no other request of the import writes | red at 574, 30.7 to 31.0 s | red at 610, 30.9 s | hangs | hangs |

Each red is a `TimeoutError` at the line named, and the five cases after T1 and T2 passed under each edit. So 572, 574 and 610 are each reached by two edits, and without the fix the same edits hang there.

**What no such bound can catch.** A lock that blocks the event loop itself (`fcntl.flock` called in `write_piece` without a thread) still hangs T1 (stopped at 75 s): the timeout is a task of the loop that stands still. This is not a finding: C1 asked for this bound, and only a limit outside the process (a pytest timeout, a new dependency) or CI's job limit, which is set, ends such a run.

### Acceptance coverage (round 2)

| Acceptance criterion | Test or command that proves it | Fails without the change | Result |
| --- | --- | --- | --- |
| Finding 1: a change that makes a later request wait fails T1 and T2 and does not hang them | the red run above | yes: with `fc38680`'s file the same edits hang | ok, closed |
| No assertion weakened, no test removed, skipped or renamed | the diff; the `assert`, `parametrize`, `skip` and `xfail` lines and the test names of both versions compared | not applicable | ok: identical, 38 cases before and after; `test_upload.py` (28) is untouched |
| The other criteria of the spec | round 1 | round 1 | round 1's results stand, for the reason in "Checks" |

### Rule check (round 2)

| Rule | Result | Note |
| --- | --- | --- |
| Design first: the code follows `docs/architecture.md` and the decision records; a design change has its record | ok | no design change; finding 3 on the record's text |
| Layers: the import contracts hold and none was loosened | ok | 4 kept |
| Outbound calls only through the provider's client in `integrations/`; one shared HTTP client; explicit timeouts | not applicable | |
| Repeatable writes are idempotent | not applicable | no code changed |
| A webhook handler only validates, persists and enqueues | not applicable | |
| Tokens and keys are encrypted at rest; no secret in a log line, a response, an export or an error text | not applicable | |
| Settings come from the environment; no hard-coded URL except a default | not applicable | |
| Tests never reach a real provider | ok | |
| Schema changes only through migrations | not applicable | |
| Time-dependent code takes an injected clock or sleep; no real sleep in a test | ok | the bound is a limit for a red run; a green run waits on nothing |
| Functions are small and typed; no `Any` in a public signature | ok | |
| Documents and diagrams changed with the behaviour | not applicable | no behaviour changed |

### Scope check (round 2)

- Files changed outside the task brief: none. `440c411` changes the test file and `docs/log/M8.md`.
- Checks weakened (tests deleted, skipped or loosened; lint or type rules relaxed; an import contract loosened): none.
- Documents updated with the behaviour: none needed.
- Abstractions, flags or extension points the task did not require: none.
- Domain code in `core/`, or logic copied from another module: none.
- Design and log rules in `docs/conventions/design-rules.md` (one owning module per rule, no import upward, per-user scoping tested with two users, fixed event names, no secret or personal data in a log line): ok, nothing under them changed.
- Lessons in `docs/conventions/lessons.md` that the change repeats: none. T1 and T2 now follow "give a test with a barrier a bound".
- **D4: QA agrees that it lies outside this task.** `test_a_piece_counted_meanwhile_is_told_where_the_upload_stands` is P9.3's, was not changed by M8, and passes. It has the same fault: under ROW it hangs (stopped at 75 s); under THREAD it passes, since its first request has closed the file by then. Carrying it to P9.10 is right.

### Findings (round 2)

Finding 1 of round 1: closed. Finding 2 of round 1: its two sentences are corrected in `fc38680`, and what the update now says on the kept value agrees with round 1's runs. The correction brought one new sentence that says more than the code does:

| # | Severity | File and line | What is wrong | Suggested fix |
| --- | --- | --- | --- | --- |
| 3 | minor | `docs/decisions/0050-apple-health-export-upload-in-pieces-read-as-a-stream.md` 94-95 (`fc38680`, the lead's) | "Where the bytes differ outside the health data, the import ends `done` and nothing is read from there." True for a member the read does not take, as the route QA tried in round 1, whose wording ("outside the health data") was too wide as well. Not true for the zip's member list, which lies outside the health data and is read first. QA sent the health data of one export, and for the last piece, which held the list alone, two requests with the lists of two exports of one size: `failed`, `damaged_zip`. The control, the same file's list twice, ended `done`. The error is on the safe side: nothing was stored | "Where the bytes differ in a member the read does not take (a route), the import ends `done`. Where they differ in the zip's member list, it can fail (`damaged_zip`)." |

### Lessons (round 2)

- A bound inside the event loop catches a wait and not a block: a synchronous lock stops the timeout as well.
- Run the red cases of a held request in one process with a normal test behind them: only that shows that the clean-up does not hang on what the failed test left open.

### For the owner (round 2)

- Unchanged from round 1: A6 with the stored value of finding 2, how long the gateway keeps a dead connection, and a real phone that changes networks. Nothing new to look at by hand.
- Judgement calls by QA: no second run of the whole integration suite, for the reason in "Checks"; finding 3 as minor, a sentence in a record whose case fails safely; the hang under a blocking lock as no finding.
- From about 09:06 UTC containers of another project (`m119r2-…`) ran beside QA's lint, type check and unit run. No timing was read from it.
