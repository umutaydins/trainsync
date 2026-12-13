# QA report: Task M2

- Branch: `hevy`
- Commits reviewed: `3284eb0` (part 1), `c8a2a35` (part 2, the merge of `main` at `6a5fdbc`; parents `3284eb0` and `6a5fdbc`, merge base `5099605`)
- Date: 2026-12-12 23:48 UTC to 2026-12-13 00:29 UTC (`date -u`)
- Fresh session, without the dev session's transcript: yes

## Verdict

PASS WITH NOTES

## Checks

Run by QA. Every heavy run ran alone, on a `git clone --no-hardlinks` of the repository in the session scratchpad, checked out at the reviewed commit. That kept the working copy's uncommitted files (the lead's entry in `docs/log/M2.md`, this report) out of the runs: `scripts/verify_linux.sh` copies untracked and modified files too. Docker 29.4.2. Free memory was 3.4 to 3.9 GB at 23:51 UTC, because a game process outside this run held about 8 GB. The runs started at 23:55 UTC, once 6.7 GB were free.

| Command | Result | Note |
| --- | --- | --- |
| spec: `git grep -c -F "$V" HEAD -- .` and `git grep -c -F "${V:0:8}" HEAD -- .` | green | The value was read into `V` from `git show f62e024:tests/support/hevy_webhooks.py` and never printed. Both lines find nothing on `3284eb0` and on `c8a2a35` (exit 1). Neither do its last group of twelve or its second group. On `5e3e659` the value is in the six files the spec names (the intake test holds the first eight characters twice). Two of its four-character groups match hex inside `uv.lock` hashes and one SVG, and they did so at the merge base too: chance. |
| spec: `git merge-base --is-ancestor 6a5fdbc HEAD && git rev-list --parents -1 c8a2a35` | green | exit 0; parents `3284eb0` and `6a5fdbc` |
| spec: `ls docs/decisions \| cut -c1-4 \| sort \| uniq -d` | green | prints nothing; `0044-friendly-sync-errors-and-a-rolling-heatmap.md` follows `0043` |
| spec: `uv run --with tzdata python scripts/export_openapi.py --check` | green | exit 0 on the working copy (its `src/` and `scripts/` equal `c8a2a35`). Exit 0 on an export of `3284eb0` (scratch copy, `PYTHONPATH` on its `src/`). With one character of the example changed in that copy: exit 1, so the check would catch a stale document. |
| spec: `make verify-linux` on `c8a2a35` | green | 23:55:20 to 00:09:32 UTC: ruff green, 868 formatted, import contracts 4 kept and 0 broken, mypy 323 files, unit 1809 passed, integration 726 passed, coverage 98 %. No wall-clock test red. |
| spec: `VERIFY_LINUX_TARGETS=test-fault make verify-linux` on `c8a2a35` | green | 00:09:46 to 00:11:14 UTC, 19 passed (both Hevy webhook fault tests among them) |
| spec: `make restore-check-ci` on `c8a2a35` | green | 00:11:30 to 00:12:07 UTC: `restore-check-ci: OK`. The counts matched, 33 tables (301 rows) restored, five bad backups refused, then the loop, the retention, and the revision 0014 backup restored and migrated to head. |
| spec: `COMPOSE_FILE=docker-compose.yml make compose-smoke` on `c8a2a35` | green | 00:12:20 to 00:12:49 UTC: `smoke: OK`. Host ports were `API_HOST_PORT=28000 WEB_HOST_PORT=28003 FAKE_STRAVA_HOST_PORT=28001 FAKE_HEVY_HOST_PORT=28002 WORKER_METRICS_HOST_PORT=29100 BOT_METRICS_HOST_PORT=29101`: at 00:12 UTC `netsh` showed 17902 to 18001 reserved, and none of the six ports was reserved or in use. No `trainsync-smoke` container was left afterwards. |
| spec: web check (`gen:api`, `tsc --noEmit`, `vitest run`) on `c8a2a35` | green | 00:12:59 to 00:13:31 UTC, `node:22-alpine`, with the copy inside the container (`web/`, `docs/openapi.json`, `tests/fixtures/checkins.json`, `docker-compose.yml`). `gen:api` gives the committed `api-types.ts` byte for byte, with 0 CR. `tsc` exit 0. `vitest` exit 0, 55 files passed. `openapi-typescript` on `3284eb0`'s API document gives `3284eb0`'s `api-types.ts` byte for byte. |
| spec: `make verify-linux` and the fault suite on `3284eb0` (part 1) | green | 00:15:19 to 00:27:24 UTC, one run with the targets `lint typecheck test-unit test-integration coverage test-fault`: unit 1792, integration 723, fault 19 passed, coverage 98 % |
| red edits of the two changed intake cases | done, as expected | 00:13:38 to 00:14:59 UTC, in `trainsync-verify:local` on a copy of the read-only clone, one pytest run of `tests/integration/modules/hevy/test_hevy_webhook_intake.py` per state. Baseline: 24 passed. Then each edit, then the restore (24 passed). See "Acceptance coverage". |
| `git diff` of each side, and `uv lock --check --offline` | green | See "Acceptance coverage", row 4. `uv.lock` is `main`'s byte for byte. `pyproject.toml` is `hevy`'s, and `main` did not change it. The lock check resolves 105 packages. |

## Acceptance coverage

| Acceptance criterion | Test or command that proves it | Fails without the change | Result |
| --- | --- | --- | --- |
| No file of `hevy`'s tree holds the old id or its first eight characters | The spec's two `git grep -c -F` lines on `3284eb0` and `c8a2a35`. The new value appears only where the old one was, plus the M2 spec. | yes: on `5e3e659` both lines find the six files | ok |
| The webhook tests prove what they proved before, with the new value | Red edits, one per changed case. (1) In `_workout_id` of `webhook_router.py`, a body that starts with `workoutId=` is turned into JSON before validation, a fallback that keeps the route running. Exactly `[not_json]` goes red (200 queued instead of 400). (2) The pattern `^[!-~]+$` is changed to `^[ -~]+$`. Exactly `[not_visible]` goes red (200 queued). Both new bodies keep the old shapes and lengths (18 and 30 bytes). `WORKOUT_ID` keeps its length of 36, so `_padded(1024)` and `_padded(1025)` still hit their bounds. The other users of `tests/support/hevy_webhooks.py` (the processing and secret tests, two fault tests) were green in both runs. The fault tests do not read `WORKOUT_ID`. | yes: each case red under its own edit, green again after the restore | ok |
| `hevy` contains `main` at `6a5fdbc`, through one merge commit with two parents | `git merge-base --is-ancestor`, `git rev-list --parents -1 c8a2a35` | yes: `6a5fdbc` is not an ancestor of `3284eb0` | ok |
| Every conflict keeps both sides' meaning; the resolved texts are in the log | `git show --cc c8a2a35` shows only five places that differ from both parents. Three are the hand resolutions, one is the ADR heading, and one is an adjacent auto-merge in `sync/common.py` that holds each side's import unchanged. The resolutions, read against the base and both parents: (a) `sync/router.py` holds both imports. (b) The heatmap `description` holds `main`'s text word for word, then `hevy`'s one added sentence word for word. `hevy`'s "(default: this year)" was base text, which `main` replaced, and `main`'s `summary` is taken. (c) The `GET /v1/sync/status` bullet in `docs/architecture.md` holds `hevy`'s seven lines, then `main`'s three lines with `ADR 0044`. Side by side, file by file, with sorted changed lines: what `hevy` received (`3284eb0..c8a2a35`) equals `main`'s change (`5099605..6a5fdbc`), apart from the ADR rename and heading, the two `0044` lines, the merged heatmap description (source, API document, web types) and `docs/log/M2.md`. What `main` received equals `hevy`'s change in the same way. In the large generated files that diff only showed matched `+`/`-` pairs from the diff's alignment, so those two files were settled by regenerating them (row 6). The resolved texts are in the dev entry of `docs/log/M2.md`. | not applicable: a review of text | ok |
| One decision record per number; every reference to ADR 0040 means `hevy`'s record, every reference to 0044 the sync errors' record | `uniq -d` prints nothing. `git grep 0040 6a5fdbc` shows `main` cited its record only in two lines of `docs/architecture.md`, and both now read `ADR 0044`. Outside `docs/log/` and `uv.lock`, the count of `0040` in every file of `c8a2a35` equals its count on `3284eb0`. No commit subject of `5099605..6a5fdbc` names 0040. | yes: on `6a5fdbc` merged without the rename there are two 0040 files | ok, with one note under "For the owner" (the M2 spec's own wording) |
| `docs/openapi.json` and `web/src/lib/api-types.ts` are what the source generates, after each part | `export_openapi.py --check` on both trees. `gen:api` and `openapi-typescript` byte for byte against both committed files. `git ls-files --eol`: `i/lf w/lf` for both. | yes: one changed character turns the export check red | ok |
| `make verify-linux` and the fault suite green after each part; the web check, `make restore-check-ci` and the smoke test green after part 2 | The runs under "Checks" | not applicable | ok |
| Brief: M1's leftover item 3 (the six files keep M1's tag) | `test_every_postgres_image_is_one_exact_release` passed in the unit run. `git grep -n "postgres:1[0-9]" c8a2a35` outside `docs/log/` shows `postgres:16.16-alpine3.24` in all six files. The other hits are documents: the label in `docs/diagrams.md`, ADR 0024, and old task specs. | not applicable | ok |

## Rule check

| Rule | Result | Note |
| --- | --- | --- |
| Design first: the code follows `docs/architecture.md` and the decision records; a design change has its record | ok | No design change. `main`'s record is renumbered, not changed beyond its heading. |
| Layers: the import contracts hold and none was loosened | ok | 4 kept, 0 broken. `pyproject.toml` is `hevy`'s. `main` did not touch it. |
| Outbound calls only through the provider's client in `integrations/`; one shared HTTP client; explicit timeouts | not applicable | No outbound code changed |
| Repeatable writes are idempotent | not applicable |  |
| A webhook handler only validates, persists and enqueues | ok | `webhook_router.py` unchanged. Only an example value and two test bodies changed. |
| Tokens and keys are encrypted at rest; no secret in a log line, a response, an export or an error text | ok | The old id is in no file of either commit. `main`'s ADR 0044 hides `error` from members. `hevy`'s `hevy.last_error` is a fixed code (`modules/hevy/repository.py`, `KEY_REFUSED`), so the merge makes no raw error text visible to a member. |
| Settings come from the environment; no hard-coded URL except a default | not applicable |  |
| Tests never reach a real provider | ok | No test changed its target |
| Schema changes only through migrations | not applicable | No migration on either side of M2 |
| Time-dependent code takes an injected clock or sleep; no real sleep in a test | not applicable |  |
| Functions are small and typed; no `Any` in a public signature | not applicable | No function added by M2 |
| Documents and diagrams changed with the behaviour | ok | `docs/architecture.md` holds both paragraphs. The heatmap description says both things. The task index has its M1/M2 row. README's table of decision records (0041 to 0044 missing) is the lead's item G3, older than M2. |

## Scope check

- Files changed outside the task brief: none. Part 1 is the ten files of the brief's part 1. Part 2 is `main`'s 84 files as merged, the rename of `main`'s record to 0044, and `docs/log/M2.md`.
- Checks weakened: none. No test, rule, type check or contract changed. The two intake bodies keep their shape and reason (red edits above).
- Documents updated with the behaviour: yes (see the rule check). Merging `main` made no other document false: "default: this year" and "Training calendar of a year" occur in no file of `c8a2a35`, and `hevy`'s heatmap sentences in `docs/architecture.md` (P9.15 demo counts, the "one session once" bullet) still hold.
- Abstractions, flags or extension points the task did not require: none.
- Domain code in `core/`, or logic copied from another module: none.
- Design and log rules in `docs/conventions/design-rules.md`: not touched by M2.
- Semantic merges without a textual conflict (spec item 2.4), checked by QA:
  - `main`'s `error_code` reads the exception name that `short_error` stores. `hevy` changed neither `short_error` nor `strava/errors.py` nor `TokenRefreshTimeoutError`, and no Hevy job writes `sync_runs` (Hevy has its own `SyncRun` dataclass in `modules/hevy/incremental.py`).
  - `consistency.heatmap` has one caller in `src/` and none in `tests/`, so `main`'s new signature broke nothing on `hevy`.
  - `SyncStatusOut.hevy` is optional in the web types, so `main`'s new sync fixtures type-check.
  - `tsc` covers `web/tests` and `web/e2e` (`include: **/*.ts`).
  - The dev's search found nothing to fix, and the green runs agree.
- Line ends: of the 85 files the merge changed on `hevy`, 78 are `i/lf w/lf` and 7 are PNGs (`-text`). The part 1 files are all LF.
- Lessons in `docs/conventions/lessons.md` that the change repeats: none found. The id never appears in the log, the brief, the spec or the commit messages. The export was written as LF. The smoke ports were taken from `netsh`, not from the lesson's list.

## Findings

| # | Severity | File and line | What is wrong | Suggested fix |
| --- | --- | --- | --- | --- |
| 1 | minor | `docs/log/M2-brief.md:100` (committed in `3284eb0`) | The Plan's section 1 still ends with the unfilled placeholder `TRIAL_VERIFY_RESULT` where the trial's `make verify-linux` result belongs. G1 in the same file explains it, but a reader of section 1 meets a placeholder that reads as a result. ("Every task": say what exists and what is only planned.) | Replace the placeholder with the plain fact, for example "not finished; see G1", in the closing commit. Otherwise leave it, since G1 already says it. |

## Lessons

- A QA run makes its heavy checks on a `git clone --no-hardlinks` checked out at the reviewed commit. `scripts/verify_linux.sh` copies untracked and modified files as well (`git ls-files -co`), so the lead's uncommitted log entry and QA's own report would enter a run on the working copy. The clone also gives `make restore-check-ci` and the smoke test exactly the commit. A second clone at the earlier commit checks an earlier part without touching the working copy. (M2, qa)
- A case that is said to have no code red edit, such as "not JSON", often has one: a fallback that accepts the case's input form keeps the route running and turns only that case red. Here a body starting with `workoutId=` was read as JSON. (M2, qa)
- To check a merge, compare `git diff <own parent> <merge>` with `git diff <base> <other parent>` file by file, as sorted changed lines. That settles hand-written files. In a large generated file the diff's alignment turns the comparison into matched `+`/`-` noise, so settle generated files by regenerating them, byte for byte. (M2, qa)

## For the owner

- The M2 spec (`docs/tasks/M2-hevy-up-to-main.md`, lines 32 and 61) and brief still call `main`'s record "ADR 0040" and name its old file, which no longer exists. They describe the task's input, so QA reads the acceptance row "every reference to ADR 0040 means `hevy`'s record" as covering the code base and its standing documents, not the task's own description of the rename. The dev made the same call (log, deviation 3). QA's judgement: leave them.
- Two git-ignored bytecode caches in the working copy still hold the first eight characters of the old id (`tests/support/__pycache__/hevy_webhooks.cpython-312.pyc`, `tests/integration/modules/hevy/__pycache__/test_hevy_webhook_intake.cpython-312-pytest-9.1.1.pyc`). QA confirmed it by name only. They were never committed and are yours to delete; the next native run of those tests overwrites them.
- The old commits on `hevy` (before `3284eb0`) keep the id, as you chose. It becomes public when `hevy` is pushed.
- README's table of decision records lacks 0041 to 0044. That gap is older than M2 and is carried by the lead (brief, G3).
- The ADR now numbered 0044 keeps its date of 2026-10-19 and does not say that it was numbered 0040 on `main` before the merge. Only `docs/log/M2.md` records that.
