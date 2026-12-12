# Task M1: CI audit and restore check green again

Status: approved (Gate 1, 2026-12-12; no contracts in the workflow's sense, so implement mode follows)

## Goal

`ci / audit` and `ci / restore-check` are green on `main` again, with neither check changed, so that pull request #13 (`ui-review-fixes`) can be merged on green CI and every later pull request meets the same two checks.

## Task spec

`docs/tasks/M1-ci-audit-and-restore-check.md`. It holds the scope, the acceptance criteria and the "Verify" commands. Where this brief and the spec disagree, stop and ask.

## Where the rules live

This branch (`ci-audit-restore`) is cut from `main`, which predates the agent workflow. The workflow and its rules live on the branch `hevy`, checked out at `C:\Users\seumu\Documents\GitHub\trainsync`. Read them from there and change nothing in that copy: `CLAUDE.md`, `docs/conventions/agent-workflow.md`, `docs/conventions/git-workflow.md`, `docs/conventions/design-rules.md`, `docs/conventions/lessons.md`, `docs/log/README.md`, `docs/templates/qa-report.md`. Where `main`'s own `CLAUDE.md` in this worktree differs, the `hevy` copy binds.

Work only in this worktree: `C:\Users\seumu\Documents\GitHub\trainsync-ci-audit-restore`. It is set to check out LF (`core.autocrlf false` for this worktree alone), because `main` has no `.gitattributes`. Keep it that way: check `git ls-files --eol` for every file you change.

## Shown in

Nothing to show: CI and the backup path. It shows in the checks of this branch's pull request and of pull request #13.

## Design references

- `docs/decisions/0024-encrypted-pg-dump-backups-with-a-restore-check.md`: "Decision" (the pinned backup image, the restore check inside the backup container, `make restore-check-ci`) and "Alternatives considered" (the last point: why the dump runs from the Postgres image, not the app image).
- `docs/operations.md`: "Backups and restore".
- `docs/architecture.md`: the sections that name the Postgres image or the backup service, if any (the plan says which).
- CI: `.github/workflows/ci.yml`, jobs `audit` and `restore-check`; `Makefile` targets `audit` and `restore-check-ci`. These are the checks; they do not change.
- The failing runs: `gh run view 49013310914 --log-failed` (both failures in full); run 39309673217 (2026-10-19) is the green one before.

## In scope

- `uv.lock`; `pyproject.toml` only where a bound forbids a fix (spec, item 1).
- `deploy/backup/Dockerfile`; the Postgres image tag in `docker-compose.yml`, `compose.prod.yml`, `compose.demo.yml`, `scripts/restore_check_ci.py` and `tests/support/containers.py`, as the approved plan chooses (spec, item 2).
- A test that keeps the tags in agreement, under `tests/unit/`, if the plan chooses one.
- `docs/operations.md`, `README.md`, `docs/architecture.md`, `docs/diagrams.md`: only the lines that quote the image or its tag.
- `docs/log/M1.md` (your entries), this brief's Plan section.
- ADR 0024 is amended by the lead after Gate 1, from the plan's text; the amendment rides in your task commit.

## Out of scope

- Every check: the `audit` and `restore-check-ci` targets, `.github/workflows/ci.yml`, `pip-audit`'s flags, an ignore list, the assertions of `scripts/restore_check_ci.py`. If a check can only be made green by changing it, stop and report.
- Any other upgrade, a major PostgreSQL upgrade, the web app.
- Pull request #13's branch and the branch `hevy`: nothing is changed in either.
- `CLAUDE.md`, `AGENTS.md`, `.claude/`, `docs/conventions/`.
- Pushing, opening a pull request, merging: the lead does these after QA.

## Contracts

None in the sense of the workflow: no migration, no API change, no setting. The dependency change itself (the four upgrades and anything they pull in) is reviewed at Gate 1 from the plan's list of before and after versions.

## Acceptance

| Acceptance criterion | Test or command that will prove it |
| --- | --- |
| `make audit` exits 0, with no vulnerability ignored | `make audit` on the final tree; the output in the log |
| `make restore-check-ci` is green: the good backup restores, the bad ones still fail | `make restore-check-ci` on the final tree, in Docker on this machine; its summary lines in the log |
| A later release behind a floating tag cannot make the server and the backup image disagree without a red check or a deliberate change | the plan names the test or the pin; a test gets its red run |
| Every CI job is green on the branch's pull request | the lead pushes after your commit; `gh pr checks` |

## Parallel safety

Yes: `pyproject.toml` and `uv.lock`, the compose files and `deploy/`. No other task runs now. The branch `hevy` (P9.17, paused between parts 3 and 4, no agent running) has changed `docker-compose.yml`, `compose.prod.yml`, `pyproject.toml` and `scripts/restore_check_ci.py` against `main`, but not `uv.lock`; `main` is merged into `hevy` later by a dev agent. Keep the changes to those four files to the lines the fix needs, so that the merge stays small.

## Risks and open questions

Risk level: high. The task upgrades dependencies and touches serialised areas (`uv.lock`, `deploy/`, the compose files); the backup path guards the only copy of the owner's data.

- R1. The cause of the restore failure is the lead's reading from the log. Confirm it before the plan builds on it: which release `postgres:16-alpine` pulls today, which release writes `pg_attver`, and whether a dump of a 16.15 server restores in the newer release and the other way round. Pull images only into Docker; do not touch a volume of the owner's (project `trainsync`).
- R2. Production: the owner's server runs `postgres:16-alpine` from `compose.prod.yml`. Whatever the plan chooses must not move the production server to an older release than its data directory was last run with, and the plan says what the owner does at the next deploy. If the plan's choice needs anything on the production machine, it goes to the owner through the lead.
- R3. `opentelemetry-api` usually moves with `opentelemetry-sdk` and its instrumentations. List every package whose locked version changes, before and after.
- R4. `main` has no `make verify-linux`, and `make verify` is not green natively on Windows (lessons, "Tooling"). Run the verify targets in a Linux container the way `scripts/verify_linux.sh` on `hevy` does; do not add that script or target to this branch. A worktree's `.git` is a file that points into the main repository: a container that copies the tree needs a working `.git`, or a check that reads git history fails for that reason. CI on the pull request is the final word on `make verify`.
- R5. Lessons that bear on this task (`docs/conventions/lessons.md` on `hevy`): "Every task" (start the log entry first; times from `date -u`); "Tooling" on Docker and free memory before a heavy run, CRLF in shell scripts, `make shellcheck` under Git Bash with `MSYS_NO_PATHCONV=1`, one Compose run at a time and the owner's ports (`COMPOSE_FILE=docker-compose.yml make compose-smoke` with the host ports moved); "Tests" (a new test runs red once).
- R6. The wall-clock test `test_p99_latency_under_100ms` failed on the October run (116 ms against 100 ms). If it is the only red test in a run, record its timing and go on; do not change it.

## Plan

Written by the dev agent (`backend-deep`, plan mode) on 2026-12-12, 19:14 to 19:43 UTC. Everything below was found by commands run in that time, on scratch copies and throwaway containers. No tracked file was changed. The owner's `trainsync` project, its volumes and the local `postgres:16-alpine` tag were not touched (the tag is still 16.15).

### 1. The cause (R1): confirmed, with one correction

- `postgres:16-alpine` on Docker Hub today is PostgreSQL 16.16 on Alpine 3.25 (digest `sha256:38fc304a…`, pushed 2026-12-10). PostgreSQL 16.16 came out on 2026-11-12 (its release notes). CI pulls the tag fresh on every run, so the green run of 2026-10-19 had 16.15 and the run of 2026-12-12 had 16.16. On this machine the local `postgres:16-alpine` is still 16.15 (built 2026-10-22), so `make restore-check-ci` on unchanged `main` passes here and fails in CI. The floating tag already means two releases on two machines.
- 16.16 stores a column option `pg_attver=<n>` on every column it creates (`CREATE TABLE`, `ADD COLUMN`). The Alpine release does not matter: `16.16-alpine3.24` does it too. 16.15 stores nothing. The 16.16 release notes do not mention `pg_attver`, so this comes from the probes alone.
- On a data directory that 16.15 created, 16.16 leaves the existing columns alone and stamps only the columns it creates. 16.15 still starts and works on a directory that 16.16 has used, but the stamped columns stay.
- Dump and restore, with `pg_restore --no-owner --no-acl --exit-on-error` as `backup.sh` runs it:

  | `pg_dump` release | server dumped | restored into 16.15 | restored into 16.16 |
  | --- | --- | --- | --- |
  | 16.15 | 16.16 | fails: `unrecognized parameter "pg_attver"` | OK |
  | 16.16 | 16.16 | OK (the dump holds no `pg_attver`) | OK |
  | 16.15 | 16.15 | OK | OK |
  | 16.16 | 16.15 | OK | OK |

- The correction to the lead's reading: 16.15 does not refuse a 16.16 dump. The 16.15 `pg_dump` in the backup image copies the 16.16 server's column stamps into its dump, and only a 16.16 server accepts them. A 16.16 `pg_dump` leaves them out. So a backup image on 16.16 can back up a 16.15 or a 16.16 server, and its dump restores in its own scratch server.
- End to end on this machine, on a scratch export of this branch with the new lock: with the seeded server on `postgres:16.16-alpine3.24` and the backup image still on 16.15, `scripts/restore_check_ci.py` fails with CI's exact error (even the same stamp, `pg_attver=26751520`). With the backup image also on `postgres:16.16-alpine3.24` it passes every step: good backup, five bad backups refused, loop, retention, pre-Phase-8 upgrade (`restore-check-ci: OK`, 1 min 17 s).

### 2. The choice for spec item 2

Chosen: one exact tag, `postgres:16.16-alpine3.24`, in all six places a Postgres image is named, plus a unit test that turns red when any of them floats or when two differ. The six places are `deploy/backup/Dockerfile`, `docker-compose.yml`, `compose.prod.yml`, `compose.demo.yml`, `scripts/restore_check_ci.py` and `tests/support/containers.py`; a scan of the tree outside `docs/` and `web/` finds no other.

Why this release and Alpine: 16.16 is the newest 16.x, so no server goes back (R2), and it holds security fixes the backup path uses (the 16.16 notes harden `pg_restore` against corrupt archives, CVE-2026-116314). Alpine 3.24 keeps the backup image's base Alpine as it is. Its `apk` packages (`age`, `bash`, `python3`) stay the same and only the PostgreSQL minor changes. The server's Alpine release does not touch the data: the images use the libc locale provider on musl, and the schema has no ICU collation.

Alternatives weighed:

- The backup image on 16.16, the server tags left floating. This is green today. At 16.17, CI's server moves on release day and the backup image does not, so the same failure comes back with no change in the repository. Production moves whenever the Mac happens to pull. Fails acceptance criterion 3.
- The backup image built `FROM postgres:16-alpine`. On one machine, both resolve to the same local image. But a running server keeps its old image until it is recreated while a rebuild takes the new base, builds stop being reproducible, and a release arrives with no deliberate change. This undoes ADR 0024's pin.
- One variable for the image (`${POSTGRES_IMAGE}` in compose, `ARG` in the Dockerfile, read by the scripts). It is a new setting, which the brief rules out, and its default would still be repeated in several files.
- Digest pins (`@sha256:…`). They would also freeze Alpine's security rebuilds of the same release, and nothing here moves them. The release is what must agree, and `16.16-alpine3.24` fixes the release.
- Making the backup path tolerate the stamp (filter the dump's list, or drop `--exit-on-error`). This changes the backup and the check, which is out of scope, and it would hide the next incompatibility.
- Pinning everything to 16.15. That moves back any machine that already pulled 16.16 (R2) and stays without 16.16's fixes.

### 3. Production (R2): what it means and what the owner does

- The Mac runs `compose.prod.yml`'s `postgres:16-alpine` as the image it last pulled. `up` does not pull a tag that is already present. So the server runs 16.15 or older, unless the owner pulled after 2026-11-12, in which case it runs 16.16. 16.16 is the newest 16.x, so the pin keeps the server or moves it forward, never back. Nothing is needed on the production machine for this task; the deploy is the owner's.
- If production already runs 16.16, the backups taken since then by the 16.15 backup image hold stamps for any column 16.16 created (a migration run after the pull). The weekly restore check of such a backup failed, and its Telegram alert says so. Those backups are not lost: they restore into 16.16 (table above), so with the new backup image, `make restore-check` passes on them again.
- At the next deploy after this branch is merged (for the lead to pass on):
  1. Before: `scripts/mac-prod.sh compose exec postgres psql -U trainsync -XAtc 'select version()'`, and note the release. If it were newer than 16.16 (there is no such release today), stop and tell the lead.
  2. `git switch main && git pull --ff-only && make deploy`, as always. The build pulls `postgres:16.16-alpine3.24` for the backup image. The pre-deploy backup is taken with the 16.16 `pg_dump`, which works against a 16.15 or a 16.16 server. The `postgres` container is recreated on 16.16 with the same `pgdata` volume, by `up -d` or by an earlier `run` that starts it. This is a restart of a few seconds. The release notes say no dump and restore is needed within 16.x. Their `REINDEX` items (btree on `bpchar`, GIN, `pg_trgm` GiST, TOAST indexes after `REINDEX CONCURRENTLY`) do not apply: the schema on `main` and on `hevy` has no `bpchar` column and no GIN or `pg_trgm` index.
  3. After: `select version()` shows 16.16. Then `make backup-now` and `make restore-check`, which should print "row counts match".
  4. Rollback: `make rollback` uses the checked-out `compose.prod.yml` (`main`, pinned), so the server stays on 16.16. A compose file from before this task would start `postgres:16-alpine`, probably 16.15 on the Mac, on a directory 16.16 has used. The server would run, but that checkout's 16.15 backup image would fail the restore check again. So after this deploy, do not start the production stack from an older checkout. When `make rollback` asks for an image rebuilt with `git switch --detach <sha>`, switch back to `main` before running `make rollback`.
  5. Local and demo stacks: their next `docker compose up` pulls `postgres:16.16-alpine3.24` and recreates `postgres` on the same volume, a minor upgrade. The owner does this; no agent touches the `trainsync` project.

### 4. The lock change (R3)

Command, in the worktree: `uv lock --upgrade-package 'brotli==1.2.1' --upgrade-package 'certifi==2026.10.18' --upgrade-package 'dnspython==2.9.2' --upgrade-package 'opentelemetry-api==1.45.2'` (uv 0.13.9). A dry run and a real run on scratch copies give exactly these changes:

| Package | Before | After | Pulled in by |
| --- | --- | --- | --- |
| `brotli` | 1.2.0 | 1.2.1 | `geventhttpclient` (`locust`, group `loadtest`) |
| `certifi` | 2026.7.22 | 2026.10.18 | `httpx`, `httpcore`, `requests`, `geventhttpclient` |
| `dnspython` | 2.9.0 | 2.9.2 | `email-validator` |
| `opentelemetry-api` | 1.45.1 | 1.45.2 | `anthropic`, `fastapi` |

- No other package changes. No dependency list in the lock changes. The header stays `version = 1`, `revision = 5`, with 105 packages. The diff is 50 lines: version, sdist and wheels of the four (brotli 1.2.1 has a few more wheels). The lock has no `opentelemetry-sdk` and no instrumentation, so nothing moves with the API.
- `pyproject.toml` is unchanged: none of the four is a direct dependency, and no bound forbids a fix.
- `make audit`'s exact commands on this lock: "No known vulnerabilities found", exit 0. On the current lock they give CI's 6 findings in 4 packages.
- Rejected: the unpinned `--upgrade-package` takes `certifi` to 2026.11.20 and `opentelemetry-api` to 1.46.1, a new minor. That also audits clean, but it is a larger change than the spec's "smallest change".

### 5. Files

| File | Change |
| --- | --- |
| `uv.lock` | the four entries above, written by the command, not by hand |
| `deploy/backup/Dockerfile` | `FROM postgres:16.16-alpine3.24` (line 4) |
| `docker-compose.yml`, `compose.prod.yml`, `compose.demo.yml` | `image: postgres:16.16-alpine3.24` (one line each; `hevy`'s hunks in these files are far from that line) |
| `scripts/restore_check_ci.py` | the image string of the seeded server (line 115); no assertion changes |
| `tests/support/containers.py` | the testcontainers image (line 45) |
| `tests/unit/scripts/test_repo_hygiene.py` | the new test (section 6) and one clause in the module docstring; `hevy` has not changed this file |
| `docs/decisions/0024-encrypted-pg-dump-backups-with-a-restore-check.md` | the lead's amendment (section 7), in the task commit |
| `docs/log/M1.md`, this brief | entries, this plan |

No change to `docs/operations.md`, `README.md` or `docs/architecture.md`: a search finds no line in them that quotes the image or its tag. `docs/diagrams.md` (node `postgres:16`) names only the major release, which stays true, so it is left alone. `hevy` changed that file heavily, and the lead can still ask for the line.

### 6. The test and its red runs

`test_every_postgres_image_is_one_exact_release` in `tests/unit/scripts/test_repo_hygiene.py` (the home of repository checks, already run by `make test-unit`):

- It walks the tree from `ROOT` with `os.walk`. It skips `docs/`, `web/`, `node_modules/`, `__pycache__/` and every directory whose name starts with a dot except `.github/`. Skipping `.venv/` is necessary: testcontainers carries its own `postgres:latest` there. It reads the files named `Dockerfile*` or `Makefile` and those ending in `.yml`, `.yaml`, `.py`, `.sh` or `.toml`.
- It collects every image reference with the pattern ``(?:image:\s*|FROM\s+|["'])(?:[\w.-]+/)*postgres:([^\s"']+)``. That matches `image:`, `FROM` and quoted strings, with an optional registry prefix. The host in `…@postgres:5432/…` does not match; an unanchored first version of the pattern did, and was dropped. On the tree today it finds exactly the six places.
- It asserts three things. (a) Each of the six files holds a reference, so a scan that misses them is red, not green. (b) Every tag found is an exact release: `\d+\.\d+-alpine\d+\.\d+`. (c) All tags found are the same. The messages name the files and the tags. The test's own source holds no tag.
- The test is written first and run once against today's tags: red by (b). Then the six tags change and it turns green.
- Red edits, one pytest run of the file per edit, on a scratch copy of the tree (`git status` checked afterwards):
  1. `compose.prod.yml` back to `postgres:16-alpine`: red by (b).
  2. `tests/support/containers.py` to `postgres:16.15-alpine3.24`, exact but another release: (b) green, red by (c).
  3. `docker-compose.yml` to the digest form `postgres@sha256:ac201f17…`: red by (a), since the file then has no reference.
  4. A new `deploy/extra.yml` with `image: postgres:16-alpine`: red by (b), which shows the walk reaches past the six files.
- The unit test count is stated before and after (+1).

### 7. Text for the lead's amendment of ADR 0024

For "Decision" (a new bullet, amended 2026-12-12, M1):

> The backup image and the database server run one PostgreSQL release, named by one exact tag, `postgres:16.16-alpine3.24`, in `deploy/backup/Dockerfile`, `docker-compose.yml`, `compose.prod.yml`, `compose.demo.yml`, `scripts/restore_check_ci.py` and `tests/support/containers.py`. `tests/unit/scripts/test_repo_hygiene.py` fails when a Postgres image anywhere outside `docs/` and `web/` is a floating tag or differs from the others. Before this, the server ran the floating `postgres:16-alpine` while the backup image was pinned to 16.15. PostgreSQL 16.16 (2026-11-12) stores a `pg_attver` option on every column it creates. A 16.15 `pg_dump` copies that option into the dump, and a 16.15 server refuses it (`unrecognized parameter "pg_attver"`). So `make restore-check-ci` failed once CI's fresh pull brought 16.16, and production's weekly check fails the same way once its server runs 16.16. A 16.16 `pg_dump` leaves the option out, and in every other direction dumps cross between 16.15 and 16.16 (`docs/log/M1-brief.md`, "Plan"). A later release is a deliberate change of all six tags in one commit, with `make restore-check-ci` green on it. The production server is never started on a release older than the one its data directory last ran with.

For "Alternatives considered":

> One release everywhere, chosen over: the backup image on the new release with the server left floating (it breaks again at the next release, and CI and production run different releases); the backup image built from the floating tag (not reproducible, and a release arrives unannounced); one `POSTGRES_IMAGE` setting (a new setting, with its default repeated anyway); digest pins (every Alpine security rebuild becomes a change, and nothing here moves them); tolerating the option in the restore (it changes the check and hides the next incompatibility).

### 8. `make verify` in Linux without `verify-linux` on this branch (R4)

- A scratch script outside the repository, made from `git show hevy:scripts/verify_linux.sh`, with four differences:
  1. A second read-only mount, `C:/Users/seumu/Documents/GitHub/trainsync/.git:/repo.git:ro`.
  2. The file list comes from `GIT_DIR=/repo.git/worktrees/trainsync-ci-audit-restore GIT_WORK_TREE=/src git ls-files -z -co --exclude-standard`.
  3. Instead of `cp -a /src/.git /work/.git`, it writes `gitdir: /repo.git/worktrees/trainsync-ci-audit-restore` into `/work/.git`. The worktree's `commondir` is relative (`../..`), so git finds the rest.
  4. Its own image tag `m1-verify:local` and its own cache volume `m1-verify-uv`, both removed at the end.
- I checked the git part today in a throwaway container. It read the branch `ci-audit-restore`, 1077 files, the `100755` modes and `HEAD` 5099605. So `test_every_tracked_shell_script_is_executable` reads this branch's index, not a stand-in.
- Targets in one container run: `lint typecheck test-unit test-integration coverage` (that is `make verify`), then `audit`.
- Nothing is added to the branch. CI on the pull request is the final word (R4).

### 9. Order of work and of the Verify commands

Heavy runs go one at a time, never beside each other. Before each Docker step: `docker version` and free memory (about 6 GB).

1. `uv lock --upgrade-package …` as in section 4. Check the diff against the table, then `make audit` natively (Git Bash).
2. Write the test. Run it natively on the current tags (`uv run --with tzdata pytest tests/unit/scripts/test_repo_hygiene.py`): red by (b).
3. Change the six tags. Run the test: green. Then the four red edits on a scratch copy (section 6).
4. `MSYS_NO_PATHCONV=1 make shellcheck`. No shell script changes; this is the spec's command.
5. `make restore-check-ci`, natively. The pre-flight shows it runs on this machine.
6. The Linux container run of section 8 (`make verify` plus `audit`). If `test_p99_latency_under_100ms` is the only red test, record its time and go on (R6).
7. `make prod-check`, then `make demo-check`, natively, each in its own project.
8. `COMPOSE_FILE=docker-compose.yml make compose-smoke`. `main`'s `docker-compose.yml` publishes fixed ports 8000, 8001, 3000, 9100 and 9101; the moved-port variables of the lessons exist only on `hevy`. So `docker ps` must show those ports free first. The owner's `trainsync` containers are stopped now. If they are running at that point, I report instead of stopping them.
9. `git ls-files --eol` and a CR count for every changed file, `uv run ruff format --check .` (it also formats Python blocks in Markdown), the log entry, then the task commit with the lead's ADR amendment in it. No push.

### Lead's answers at Gate 1

- Q1 (the spec and the brief are untracked): stage both in the task commit, with the log, the ADR amendment and the code. That is the repository's precedent: the brief rides in the task commit.
- Q2 (`docs/diagrams.md`, node `postgres:16`): leave it. It names the major release, which stays true.
- Q3 (exact fix versions or the latest allowed): the exact fix versions of section 4. The spec asks for the smallest change of the lock.
- The ADR 0024 amendment is in the worktree now (`docs/decisions/0024-…md`: the image tag in the first bullet, a new "Decision" bullet and a new "Alternatives considered" bullet, from section 7). Commit it as it stands; if the built result differs from its text, say so in the log and do not edit it yourself.
- The production steps of section 3 go to the owner in the lead's report and the closing entry; the deploy is the owner's.

Approved by: lead, under the owner delegation for pull request #13 (`docs/conventions/agent-workflow.md` on `hevy`, "Owner delegation", 2026-12-12) and the owner's "fix that" of 2026-12-12 in the lead's conversation, 2026-12-12 19:45 UTC

Owner, 2026-12-12 19:51 UTC, in the lead's conversation: "okey merge it if it is okey". The lead merges this branch's pull request and then pull request #13, each only on the conditions of "Merging" in `docs/conventions/git-workflow.md` (on `hevy`): the task closed (QA PASS or PASS WITH NOTES, the lead's closing entry), every CI check green on the merged commit, a merge commit.
