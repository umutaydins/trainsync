# Task M2: hevy brought up to main

Status: approved (Gate 1, 2026-12-12 22:55 UTC; the contract check is held with it, see "Contracts")

## Goal

`hevy`'s tree no longer holds the workout id the owner asked to keep out of the repository (part 1, a commit of its own), and `main` at `6a5fdbc` (M1 and pull request #13) is merged into `hevy` with every conflict resolved and every check green (part 2, the merge commit), so that P9.17 part 4 starts from a branch that merges into `main` without a conflict.

## Task spec

`docs/tasks/M2-hevy-up-to-main.md`. It holds the scope, the acceptance criteria and the "Verify" commands. Where this brief and the spec disagree, stop and ask.

## Shown in

Nothing to show: an example value in the API document (`POST /webhooks/hevy`) and a merge. It shows at the checkpoint of Phase 9 only in that the web app and the API work on the merged branch.

## Design references

- `docs/conventions/git-workflow.md`: "Commits" (one commit per part, the subject form), "Generated files" (both generated files regenerated, never edited), "Merging" (a merge commit, not a squash).
- `docs/decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md` (keeps its number) and, from `main`, `docs/decisions/0040-friendly-sync-errors-and-a-rolling-heatmap.md` (becomes 0044, spec item 2.3).
- `docs/decisions/0024-encrypted-pg-dump-backups-with-a-restore-check.md` as M1 amended it on `main`: one exact Postgres release in six files.
- `docs/architecture.md`: the description of `GET /v1/sync/status` (where the conflict sits: `hevy`'s `hevy` block, `main`'s `error_code`) and of `GET /v1/stats/heatmap` (`main`'s rolling year).
- `docs/decisions/0038-progress-stats-aggregation.md` and P9.15's spec, `docs/tasks/P9.15-hevy-webhook-and-summary.md` (why `hevy`'s heatmap text says a Strava twin counts once).
- `docs/log/M1.md` and `docs/log/M1-brief.md` on `main`: what M1 changed and why.
- Research: none.

## In scope

Part 1:
- `src/trainsync/modules/hevy/schemas.py` (`WEBHOOK_BODY_EXAMPLE`), `tests/support/hevy_webhooks.py` (`WORKOUT_ID`), `tests/integration/modules/hevy/test_hevy_webhook_intake.py` (the cases `not_json` and `not_visible`), `docs/log/P9.15-brief.md` (the one value).
- `docs/openapi.json`, `web/src/lib/api-types.ts`: regenerated.
- `docs/tasks/README.md` (one row), `docs/tasks/M2-hevy-up-to-main.md` and this brief (both written by the lead, committed in part 1), `docs/log/M2.md` (your entries).

Part 2:
- Every file the merge of `6a5fdbc` brings or changes, as git merges it.
- The five conflicted files; the generated two regenerated.
- `docs/decisions/0040-friendly-sync-errors-and-a-rolling-heatmap.md` renamed to `0044-...` with its heading; its references.
- Files where the merged code is inconsistent without a textual conflict (spec item 2.4): least change, each named in the log.
- `docs/log/M2.md` (your entry, in the merge commit).

## Out of scope

- Any behaviour change, any P9.17 work. Any test, lint rule, type check or import contract loosened, skipped or deleted.
- `main`, rewriting history, `git rebase`, pushing, a pull request. The lead pushes `hevy` later.
- `CLAUDE.md`, `AGENTS.md`, `.claude/`, `docs/conventions/`. (`main` has no `docs/conventions/`; the merge brings nothing there.)
- Log entries and briefs of other tasks, except the one value in `docs/log/P9.15-brief.md`.
- The owner's local stack (Compose project `trainsync`), `docker-compose.override.yml`, `.env`.

## Contracts

No migration, no setting, no change to any route's shape. The API document's text changes: an example value (part 1), and in part 2 what the merge brings: `main`'s routes and fields as pull request #13 made them, and the merged heatmap description. The plan gives the resolved texts of the three hand-resolved conflicts in full; the lead checks them at Gate 1, which stands in for the contract check. If the regenerated document in part 2 differs from "`main`'s changes plus `hevy`'s changes" anywhere else, stop and report.

## Acceptance

| Acceptance criterion | Test or command that will prove it |
| --- | --- |
| No file of `hevy`'s tree holds the old id or its first eight characters | the spec's two `git grep -c -F` lines, after each part, with the value read from `f62e024` and never printed |
| The webhook tests prove what they proved, with the new value | `tests/integration/modules/hevy/test_hevy_webhook_intake.py` and every test that imports `tests/support/hevy_webhooks.py`, green; `not_json` and `not_visible` still refused for their own reason (the assertion on the refusal's reason, as before) |
| `hevy` contains `main` at `6a5fdbc` through one merge commit | `git merge-base --is-ancestor 6a5fdbc HEAD`; `git rev-list --parents -1` on the merge commit shows two parents |
| Every conflict keeps both sides' meaning | the resolved texts in the log entry; QA reads them against both parents |
| One decision record per number; 0040 means `hevy`'s, 0044 the sync errors' | `ls docs/decisions \| cut -c1-4 \| sort \| uniq -d` prints nothing; `git grep -n "ADR 0040\|ADR 0044"` read line by line |
| The generated files are current after each part | `export_openapi.py --check` exit 0; `api-types.ts` regenerated in the Node 22 container equals the committed file; `git ls-files --eol` LF |
| Checks green | after part 1: `make verify-linux`; after part 2: `make verify-linux`, the fault suite, the web check (`tsc --noEmit`, `vitest run`), `make restore-check-ci`, the smoke test |
| M1's leftover item 3: the six files keep M1's tag | `test_every_postgres_image_is_one_exact_release` green on the merged tree (part of `make verify-linux`); `git grep -n "postgres:1[0-9]"` read |

## Parallel safety

Yes: `docs/openapi.json` and `web/src/lib/api-types.ts`, and through the merge `uv.lock`, `pyproject.toml`, the compose files and `deploy/`. No other task runs. P9.17 is paused between parts 3 and 4 with no agent running; it goes on after M2 closes.

## Risks and open questions

Risk level: high. The merge brings a dependency change (`uv.lock`) and touches serialised areas (the generated files, the compose files, `deploy/`, `pyproject.toml`); a wrong resolution would ship in the pull request of `hevy`.

- R1. The id. Read it into a shell variable from `git show f62e024:tests/support/hevy_webhooks.py` and work with the variable; never print it (no `grep -n` that shows the line, no diff that shows it in a report). The diff of part 1 shows it to git, and that is expected; your log entry and your report do not hold it. The new value is `aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee`.
- R2. M1's leftover item 3 (M1's closing entry names a carrier that was never written; this brief carries it now): the merged tree must have `postgres:16.16-alpine3.24` in all six files of M1, or M1's test turns red. The trial merge shows it merges by itself; confirm it on the result.
- R3. Semantic conflicts. Both branches changed `GET /v1/sync/status` (`main`: `error_code`; `hevy`: the `hevy` block) and the stats (`main`: the rolling heatmap; `hevy`: Hevy workouts counted with their Strava twin once). Tests that compare an answer's keys with a fixed list, demo seeds and the demo check, and web fixtures may need the other branch's field (lessons, "Design and documents", on required fields and key lists). Search for them before the long runs. A fix that changes what a test asserts, beyond adding the other branch's field, is a design choice: stop and report.
- R4. Line ends. `main` has no `.gitattributes`; `hevy` has one that forces LF. After the merge, check `git ls-files --eol` for every file the merge brought or changed; a file stored with CRLF on `main` is reported, not normalised on the side.
- R5. A merge cannot be committed in pieces. If your run ends mid-merge, the next run finds `MERGE_HEAD` and the resolved files in the tree: keep the log entry current after each resolved file, so it can go on. Do not `git merge --abort` a merge whose resolutions are not in the log.
- R6. After the merge `uv.lock` has changed: run `uv sync` before any native check; the verify image installs from the lock by itself.
- R7. The commits: part 1's subject starts `M2 (part 1)`; the merge commit's subject `M2 (part 2) merge: main into hevy (...)`, not git's default text. The owner's git identity as the repository has it, with your own model's trailer (lessons).
- R8. Wall-clock tests: `test_three_years_summarise_within_budget` (lessons, "Tooling") and `test_p99_latency_under_100ms` (lessons, "Tests") failed on runners on 2026-12-12 and on 2026-10-19. If one of them is the only red test of a run, write its timing into the log and go on; do not change it.
- R9. Lessons that bear on this task (`docs/conventions/lessons.md`): "Every task" (start the log entry first, keep it current, times from `date -u`; this repository is public); "Tooling" (Docker and at least 6 GB free before a heavy run; `make verify-linux`; one heavy run at a time; the export with `uv run --with tzdata`, written as bytes, checked with `git ls-files --eol`; `api-types.ts` regenerated in a Node 22 container on a copy; the web check on a copy moved into the container, with the files the web tests read outside `web/`; the smoke test with `COMPOSE_FILE=docker-compose.yml` and the host ports moved, after `docker ps` and `netsh interface ipv4 show excludedportrange protocol=tcp`; `ruff format --check` on the Markdown you write); "Design and documents" (key lists, required fields; a floating image tag names two releases).
- R10. The plan answers: (Q1) the resolved text of each of the three hand-resolved conflicts, in full; (Q2) the forms of the new value for `not_json` and `not_visible`, and why each still tests its case; (Q3) the files you expect under spec item 2.4, from a search, and how you will find the rest; (Q4) the order of the runs and the checks on this machine, with the heavy runs one at a time.

## Plan

Written by the dev agent (`backend-deep`, plan mode) on 2026-12-12, 20:58 to 21:2x UTC. No tracked file was changed and nothing was committed in the repository. Everything below was found in the repository through git (`git show`, `git grep`, `git merge-tree`), and in a trial outside it. The trial was a `git clone --no-hardlinks` in the session scratchpad, with part 1 and part 2 done there as this plan says. The id was only ever held in a shell variable.

### 1. What the trial showed

- Part 1 in the clone: the four files changed as in section 3. The export changes 4 lines of `docs/openapi.json` (the two example values) and `gen:api` 1 line of `api-types.ts`. After that, `git grep -c -F` finds neither the value nor its first eight characters, nor its last group of twelve, anywhere in the tree.
- The merge of `6a5fdbc` on top of part 1 conflicts in exactly the spec's five files, one block each. Part 1 adds no conflict.
- Resolved as in section 2, with the ADR renamed and both generated files regenerated:
  - natively: `ruff check` green; `ruff format --check` 865 files; `lint-imports` 4 kept, 0 broken; `mypy` 323 files green; `export_openapi.py --check` exit 0;
  - in `node:22-alpine`: `pnpm typecheck` exit 0; `pnpm test` 55 files, 626 tests passed.
- Merged against `hevy` after part 1, the change to `docs/openapi.json` and to `api-types.ts` equals `main`'s change (`5099605..6a5fdbc`) line for line, with one exception: the heatmap's description, which holds both texts (sorted `+`/`-` lines compared). Nothing else differs, so the contract condition of the brief holds.
- `uv.lock` is `main`'s byte for byte (`hevy` never changed it). `pyproject.toml` is `hevy`'s (`main` never changed it). `uv lock --check`: consistent (105 packages).
- R2: `postgres:16.16-alpine3.24` is in all six files of M1. `git grep -n "postgres:1[0-9]"` finds no other image outside `docs/`.
- R4: none of the 84 files `main` brings has a CR in its blob. `git ls-files --eol` on the merged index shows `i/lf` for every text file.
- `make verify-linux` on the merged clone: TRIAL_VERIFY_RESULT

### 2. Q1: the three hand-resolved conflicts, in full

No word of either side changes. Only the order and the line breaks are chosen, plus `main`'s ADR number (spec item 2.3).

`src/trainsync/modules/sync/router.py`: both imports stay, in ruff's (isort's) order. The third line is the unchanged context after the block:

```text
from trainsync.modules.hevy.models import HevyStatus, SkipReason
from trainsync.modules.sync.errors import SyncErrorCode, error_code
from trainsync.modules.sync.models import SyncKind, SyncRun
```

`src/trainsync/modules/stats/router.py`, the heatmap's `description`. `main`'s two sentences come first, because they say which days the answer holds. `hevy`'s sentence follows, because it says how one of those days counts. The `summary` merges by itself to `main`'s "Training calendar":

```text
    description=(
        "One entry per local day: of `year` (1 January to 31 December, cut at today), or without "
        "`year` of the last 12 months up to today. Training minutes (activities' moving time "
        "plus workout durations), sessions and the check-in status; never a future day. An "
        "activity that a workout links to (such as the Strava twin of a Hevy workout) counts "
        "once, as that workout, with the workout's minutes."
    ),
```

`docs/architecture.md`, inside the `GET /v1/sync/status` bullet of section 7. `hevy`'s paragraph comes first and `main`'s second. In the other order, `hevy`'s "Its `hevy` block" would follow "A failed run …" and read as the run's block. In this order "Its" still points at the answer, and "A failed run" points back at "last sync runs" in the bullet's first line. The bullet's first two lines (context, unchanged), then the resolved block:

```text
- `GET /v1/sync/status`: last sync runs, last webhook, webhook retry and dead-letter counts, current
  rate-limit usage, circuit state of every process (each publishes its breaker transitions to Redis).
  Its `hevy` block (P9.14) is the caller's Hevy connection: `status` and `last_error`, the first
  import (`started_at`, `finished_at`, `pages_read` and `page_count` from `backfill_cursor`),
  `last_synced_at`, `events_since`, the count of Hevy workouts and their skipped sets summed by
  reason (`hevy_workouts`), the Hevy budget's current window (`HevyBudget.usage()`, which reads
  the shared Redis keys and counts no call) and the Hevy client's breakers (under `hevy:breaker:`,
  which the Strava `circuit` never reads). Null while `HEVY_ENABLED` is false or the caller has no
  connection; a `disconnecting` connection shows until `hevy_disconnect` removed it.
  A failed run carries an `error_code` the web app turns into a translated message with an action
  (Reconnect for `strava_auth` / `deauthorized`); the raw `error` text is for the owner only
  (ADR 0044).
```

`docs/openapi.json` and `web/src/lib/api-types.ts`: neither side's block is taken. Both files are written again from the resolved source: the export's `render()` written as bytes, and `gen:api` in `node:22-alpine`. The result is checked as in section 1 (`main`'s change plus the merged description, nothing else).

### 3. Q2: the new value's forms in the intake test

The test asserts the same thing for every case of `BAD_BODIES`: `(400, INVALID)`, nothing stored or queued, the counter, one `hevy_webhook_invalid` line. Each case's own reason is in how its body is built. The route reads the body with `HevyWebhookIn.model_validate_json`; the trial printed pydantic's error type for the old and the new bodies:

| Case | Old form | New form | Error, old and new |
| --- | --- | --- | --- |
| `not_json` | `b"workoutId=<first 8>"` (18 bytes) | `b"workoutId=aaaaaaaa"` (18 bytes) | `json_invalid` |
| `not_visible` | `b'{"workoutId": "<first 8> <chars 9 to 12>"}'` (30 bytes) | `b'{"workoutId": "aaaaaaaa bbbb"}'` (30 bytes) | `string_pattern_mismatch` |

- `not_json` stays a form-encoded pair, which is no JSON text, so the body fails before any field rule.
- `not_visible` stays a JSON object whose `workoutId` is a 13-character string, inside 1 to 64. Its only fault is the space, which `^[!-~]+$` does not allow. Without the space (`"aaaaaaaabbbb"`) the trial's probe accepts it.
- Both new forms are the new value's first group, and its second group for `not_visible`, in the old shapes.
- The new value is a valid UUID 4 (version 4, RFC 4122 variant), so `tests/support/hevy_webhooks.py`'s comment ("an id of the shape Hevy uses (a UUID), made up") becomes true as written.

Implement mode proves it as follows. (a) The same probe, run as a scratch script, prints the error types of the two new bodies. (b) One red edit on a scratch copy: the pattern `^[ -~]+$` in `HevyWebhookIn`, then the intake test file runs alone. Expected: exactly `[not_visible]` red, every other case still `400`. `not_json` has no code edit that keeps the route running, so (a) is its proof.

### 4. Q3: the files expected under spec item 2.4

From the search, none. What was searched, in the merged tree:

- Callers of the signatures `main` changed (`consistency.heatmap`, `views.heatmap`, `RunOut.from_row`): only `main`'s own.
- The names `main`'s `sync/errors.py` relies on are unchanged on `hevy`:
  - `StravaAuthError`, `StravaUnauthorized`, `StravaNotFound`, `StravaRequestError`, `StravaUnavailable`, `TokenRefreshTimeoutError`;
  - `short_error`, which still stores `"<Name>: <message>"`;
  - `Principal.is_owner`.
- Every test that calls `/v1/stats/heatmap` asks for a year that is not in the future and a day inside the cut window:
  - `test_one_session_once.py`: clock 2026-11-10, day 2026-11-02, year 2026;
  - `test_hevy_parity.py`: the years of now − 30 d and now − 15 d; it compares two users, who both get `rolling` and `window`;
  - `test_tenant_isolation.py`: year 2026;
  - `main`'s `test_progress.py`.
- No test compares a sync run's keys with a list. `hevy`'s status tests compare the `hevy` block only, and `test_stats_and_status.py` reads two fields.
- The demo seed writes runs without `error` and no heatmap. The demo check reads neither route.
- `hevy` changed no web file but `api-types.ts`. The trial's `tsc` and `vitest` are green.
- `hevy`'s `hevy.last_error` is "a fixed code", in line with ADR 0044's point.
- Documents: "default: this year" and "Training calendar of a year" occur only in the conflicted texts.
- Left as they are, because neither is made false by the merge:
  - README's ADR table ends at 0040 on `hevy`; 0041 to 0043 are missing there too, so a row for 0044 alone is not this task's;
  - the docstring of `consistency.py` ("the year heatmap") is `main`'s own text.

How the rest is found: every check of section 6 runs on the merged working tree before the merge commit. A red test is read before anything is changed:

- If it is a key list, fixture or document that lacks the other branch's field or sentence, the least change goes into the merge commit, and the log names it.
- Any other change to what a test asserts is a design choice: stop and report (R3).
- A wall-clock test alone in red is R8.

### 5. Files

Part 1, one commit:

| File | Change |
| --- | --- |
| `src/trainsync/modules/hevy/schemas.py` | `WEBHOOK_BODY_EXAMPLE`'s value |
| `tests/support/hevy_webhooks.py` | `WORKOUT_ID`'s value |
| `tests/integration/modules/hevy/test_hevy_webhook_intake.py` | `not_json`, `not_visible` (section 3) |
| `docs/log/P9.15-brief.md` | the one value, nothing else (line 223) |
| `docs/openapi.json`, `web/src/lib/api-types.ts` | regenerated (4 lines, 1 line) |
| `docs/tasks/README.md` | one table row after the Phase 9 row: `\| Outside the phases (maintenance) \| M1, M2 \|` |
| `docs/tasks/M2-hevy-up-to-main.md`, `docs/log/M2-brief.md`, `docs/log/M2.md` | the lead's spec and brief as they stand, the dev entries |

How it is done: `V` and `N` are shell variables, and a Python script reads them from the environment. The script replaces bytes in the four files and asserts each count first: 1, 1, 1, and in the test 1 per case. It never prints a line that holds the value.

Part 2, the merge commit (`git merge --no-ff --no-commit 6a5fdbc`):

- the 84 files `main` brings, as git merges them;
- the three hand-resolved files (section 2);
- the two generated files, regenerated;
- `git mv docs/decisions/0040-friendly-sync-errors-and-a-rolling-heatmap.md docs/decisions/0044-friendly-sync-errors-and-a-rolling-heatmap.md`, with its heading `# 0044 — Sync error codes for people, a rolling heatmap`;
- in `docs/architecture.md`, `main`'s second reference, "today; never a future day (ADR 0044)" in flow 7e's heatmap sentence. The next bullet, "**One session once** (P9.15, ADR 0040)", is `hevy`'s and keeps 0040;
- `docs/log/M2.md` (the part 2 entry, with the resolved texts).

Outside `docs/log/`, `main`'s record is cited only in those two places of `docs/architecture.md` (`git grep 0040 6a5fdbc`).

### 6. Q4: order of runs and checks on this machine

Before each part:

- `date -u`;
- `docker version`; at least 6 GB free;
- `docker ps`; no other heavy run;
- `git status`: part 1 starts from the three untracked M2 files only.

Heavy runs (marked H) run one at a time, never beside another H run or beside host work. Times are the trial's or the lessons'.

Part 1:
1. The script edits (section 5) and the table row.
2. Export: `render()` written as bytes, then `export_openapi.py --check` exit 0, 0 CR, and the diff exactly the 4 value lines.
3. Web in `node:22-alpine`, on a copy moved into the container, with `docs/openapi.json`, `tests/fixtures/checkins.json` and `docker-compose.yml` beside `web/` (about 1 min): `gen:api` copied back (1 line, 0 CR), `pnpm typecheck`, `pnpm test` (its `api-types.test.ts` compares the file).
4. Natively: `ruff check .`, `ruff format --check .` (includes the brief, spec and log), `lint-imports`, `mypy`, `git ls-files --eol` on the changed files. Then `uv run --with tzdata pytest tests/integration/modules/hevy/test_hevy_webhook_intake.py`.
5. Section 3's probe and red edit, on a scratch copy (`git ls-files -co | tar` into the scratchpad). Afterwards `git status` is unchanged.
6. H: `MSYS_NO_PATHCONV=1 make verify-linux` (about 10 min).
7. H: `MSYS_NO_PATHCONV=1 VERIFY_LINUX_TARGETS=test-fault make verify-linux`. The spec asks for the fault suite after each part; the brief's table lists it after part 2 only, and running it after both meets both. Part 1 also changes a module that two fault tests import (`tests/support/hevy_webhooks.py`).
8. The log entry, `git status`, staging by name, and the commit. Then the spec's two `git grep -c -F` lines on `HEAD`, plus `grep -c -F` on the untracked files, which must be none by then.

Part 2:
9. `git merge --no-ff --no-commit 6a5fdbc`. Expect exactly the five conflicts; any other conflict means stop and report. The log entry is updated after every resolved file (R5).
10. Section 2's texts, applied by a script that asserts one conflict block per file, then `git add` by name.
11. The ADR rename, its heading, and `main`'s architecture reference. Then `ls docs/decisions | cut -c1-4 | sort | uniq -d` must print nothing. `git grep -n "ADR 0040\|ADR 0044"` and `git grep -n "decisions/0040\|decisions/0044"` are read outside `docs/log/`:
    - `ADR 0044` must be exactly the two lines of `docs/architecture.md`;
    - in every file, the count of `ADR 0040` must equal its count in `hevy`'s parent (`git grep -c` on both, compared by a script). In the trial: 211 mentions in 114 files, `docs/architecture.md` 19 = 19. `main`'s tree cites its record nowhere else.
12. `uv sync` (R6). `git diff 6a5fdbc -- uv.lock` and `git diff HEAD -- pyproject.toml` must both be empty, and `uv lock --check` must pass.
13. Export as in step 2. Its change against `HEAD` is compared with `main`'s change (sorted `+`/`-` lines). The only difference may be the heatmap description; anything else means stop and report (brief, "Contracts").
14. Web as in step 3 (`gen:api`, `typecheck`, `vitest`), with the same comparison for `api-types.ts`.
15. Natively: as in step 4, plus `git ls-files --eol` for every file the merge brought or changed (R4) and `git grep -n "postgres:1[0-9]"` (R2).
16. H: `MSYS_NO_PATHCONV=1 make verify-linux` (about 10 min; `test_every_postgres_image_is_one_exact_release` is in it).
17. H: `MSYS_NO_PATHCONV=1 VERIFY_LINUX_TARGETS=test-fault make verify-linux`.
18. H: `make restore-check-ci` natively (about 30 s to 1.5 min).
19. H: the smoke test, after `docker ps` and `netsh interface ipv4 show excludedportrange protocol=tcp`: `API_HOST_PORT=18000 WEB_HOST_PORT=18003 FAKE_STRAVA_HOST_PORT=18001 FAKE_HEVY_HOST_PORT=18002 WORKER_METRICS_HOST_PORT=19100 BOT_METRICS_HOST_PORT=19101 COMPOSE_FILE=docker-compose.yml make compose-smoke` (project `trainsync-smoke`).
20. The log entry with the resolved texts, `git status`, staging by name, and `git commit -F <message file>`.
21. After the commit:
    - `git rev-list --parents -1 HEAD` shows two parents (part 1's commit and `6a5fdbc`);
    - `git merge-base --is-ancestor 6a5fdbc HEAD`;
    - the spec's `git grep` lines on `HEAD`;
    - `export_openapi.py --check`;
    - `git status` is clean.

The checks of steps 16 to 19 run on the uncommitted merge, so that the merge commit is the task commit made on green checks. A run that is cut off goes on from `MERGE_HEAD` and the log (R5).

Not planned: `make prod-check` and `make demo-check`, which are not in the spec's "Verify". The merged `compose.prod.yml` holds `hevy`'s hunk (line 17) and `main`'s image line (line 68), far apart. The image line is what M1's test checks.

### 7. Commits

Both commits use the owner's identity as the repository has it, and the trailer of the model that writes them.

- Part 1: `M2 (part 1): the example Hevy workout id replaced by a plainly fake one (webhook body example, test support, the intake test's not_json and not_visible bodies, P9.15 brief); API document and web types regenerated; task index row for M1 and M2; task spec, brief and log`
- Part 2: `M2 (part 2) merge: main into hevy (M1 and pull request #13 at 6a5fdbc); five conflicts resolved (sync status and heatmap texts, sync router imports, both generated files regenerated); main's ADR 0040 renumbered 0044; log`

## Gate 1

Held by the lead under the Hevy delegation (`docs/conventions/agent-workflow.md`, "Owner delegation": the owner's answer of 2026-12-12 on pushing and merging, and the owner's order of work, whose step 4 is this merge by a dev agent). The owner's answer on the id (option (a)) is in the spec's "Context" and in `docs/log/P9.17.md`.

- G1. The plan run was cut off when the Claude Code process exited, at about 21:14 UTC, before it reported. Its Plan is complete except line 100 of section 1, the trial's `make verify-linux`. The lead read the trial's output in the run's scratch folder (`verify-trial.out`): lint and typecheck green, unit 1809 passed, then the integration tests stopped at 12 % when the process ended. No integration result exists. The lead did not send a second plan run for it: implement mode runs `make verify-linux` and the fault suite on the real tree after each part (section 6, steps 6, 7, 16, 17). The run's log entry has no closing lines; the implement run starts its own entry and does not edit the plan entry.
- G2. Approved as written: section 2's three texts (both sides' words, `main`'s ADR number 0044); section 3's forms and their proofs (the probe for `not_json`, the red edit of the pattern for `not_visible`); section 5's files and the scripted replacement that asserts each count first and prints no value; section 6's order, with the fault suite after both parts; section 7's subjects. The contract check is held here: the API document changes by the example value (part 1) and by `main`'s changes plus the merged heatmap text (part 2), nothing else; step 13's comparison enforces it and stops the run otherwise.
- G3. Section 4: README's table of decision records lists `hevy`'s 0040 and not 0041 to 0043 (nor `main`'s record, before or after its renumbering). That gap is older than M2 and is not this task's. The lead carries it to a later task at M2's closing; implement mode does not add the rows.
- G4. A file `grep.exe.stackdump` (a crash dump of Git Bash's `grep`, from the plan run) was left untracked in the repository root. The lead removed it before implement mode; `git status` at the start of part 1 shows only the three M2 files.
- G5. Docker was not running after the process exit. Implement mode starts only after `docker version` answers.

Approved by: lead, under the Hevy delegation, 2026-12-12
