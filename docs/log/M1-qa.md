# QA report: Task M1

- Branch: `ci-audit-restore` (worktree `C:\Users\seumu\Documents\GitHub\trainsync-ci-audit-restore`)
- Commits reviewed: `69da712` (task commit), `99f66c4` (lead's ADR 0024 wording fix); diff `5099605..99f66c4`
- Date: 2026-12-12, 20:02 to 20:17 UTC
- Fresh session, without the dev session's transcript: yes

## Verdict

PASS WITH NOTES

## Checks

Run by QA on the reviewed commit (`99f66c4`; the worktree was clean apart from this report). One row per command.

| Command | Result | Note |
| --- | --- | --- |
| `make verify` | green | In a Linux container (QA's copy of the dev's scratch script `m1-verify.sh`, read first; only the image tag, cache volume and label renamed; the worktree and the main repository's `.git` mounted read-only). 1079 files, branch `ci-audit-restore`, HEAD `99f66c4`. ruff: all checks passed, 632 files formatted; import contracts 4 kept, 0 broken; mypy: no issues in 258 files; unit: 1361 passed, none skipped; integration: 247 passed; coverage 97 %; "verify: OK" (229 s). The wall-clock tests passed. |
| `make audit` | green | Natively (Git Bash), 15 s: "No known vulnerabilities found", exit 0. Also green in the container run (27 s). |
| `make test-fault` | green | Not in the spec's "Verify", run because CI's `fault` job uses the changed testcontainers image: 12 passed (28 s), same container run. |
| `make restore-check-ci` | green | Natively, 28 s: counts match for 26 tables (301 rows), 5 bad backups rejected (truncated, flipped byte, wrong identity, disagreeing sidecar, missing sidecar), loop, retention, revision 0014 backup migrates to head, "restore-check-ci: OK". |
| `MSYS_NO_PATHCONV=1 make shellcheck` | green | Exit 0, no output from shellcheck v0.10.0. |
| `make prod-check` | green | Natively, 29 s, project `trainsync-prodcheck`: config, missing secret, routes 5 forwarded and 10 blocked, headers and limits, "prod-check: OK"; torn down. |
| `make demo-check` | green | Natively, 25 s, project `trainsync-democheck`: reads, login, 5 writes refused, reset, "demo-check: OK"; torn down. |
| `COMPOSE_FILE=docker-compose.yml make compose-smoke` | green | Natively, 27 s, project `trainsync-smoke`. Ports 8000, 8001, 3000, 9100 and 9101 were free and outside Windows' reserved ranges first; the worktree has no override file. Readiness, OAuth flow, database, web dashboard, dev-default warning, "smoke: OK"; torn down. |

Before the first Docker step: Docker 29.4.2, 9.2 GB free; 8 GB free before the container run. One heavy run at a time. The owner's `trainsync` and `be-shop` containers stayed stopped and untouched; no `.env` file was read or written. Afterwards no container, network, volume or image of QA's runs is left, and `git status` shows only this report.

## Acceptance coverage

| Acceptance criterion | Test or command that proves it | Fails without the change | Result |
| --- | --- | --- | --- |
| `make audit` exits 0, with no vulnerability ignored | `make audit` on `99f66c4`; `Makefile`, `.github/workflows/ci.yml` and pip-audit's flags unchanged (`git diff 5099605..99f66c4` touches neither file) | yes: the same commands on `5099605`'s `pyproject.toml` and `uv.lock` (scratch export) give "Found 6 known vulnerabilities in 4 packages", exit 1 | ok |
| `make restore-check-ci` is green; the truncated, altered, wrong-key and count-mismatched backups still fail | `make restore-check-ci` on `99f66c4`; the script's diff is the one image string on line 115, no assertion changed | yes: on a scratch export of `99f66c4` with only `deploy/backup/Dockerfile` back on `postgres:16.15-alpine3.24` (CI's state: a 16.16 server, a 16.15 backup image) it fails on the good backup with `pg_restore: error: ... unrecognized parameter "pg_attver"`, CI's error | ok |
| A later release behind a floating tag cannot make the server and the backup image disagree without a red check or a deliberate change | the six exact tags, and `test_every_postgres_image_is_one_exact_release` | yes: QA's red edits below, each of the three assertions red alone | ok, with finding 1 |
| Every CI job is green on the branch's pull request | `gh pr checks` on pull request #14 | not QA's evidence (the brief) | not checked by QA; see "For the owner" |

QA's red edits of `test_every_postgres_image_is_one_exact_release`, on a scratch export of `99f66c4` outside the worktree, one pytest run of the file per edit (`-k postgres`, `PYTHONDONTWRITEBYTECODE=1`), each file's original bytes restored after its run:

| # | Edit | Result |
| --- | --- | --- |
| 0 | none | green |
| 1 | all six on `postgres:16-alpine` (one release, all floating: (b) alone) | red by (b) |
| 2 | `deploy/backup/Dockerfile` back on `16.15-alpine3.24` (exact, another release: CI's failure, (c) alone) | red by (c) |
| 3 | `compose.prod.yml` floating | red by (b) |
| 4 | `scripts/restore_check_ci.py` floating | red by (b) |
| 5 | `tests/support/containers.py` on `16.17-alpine3.24` | red by (c) |
| 6 | `docker-compose.yml` as a digest ((a) alone) | red by (a) |
| 7 | `docker-compose.yml` as `image: postgres` (no tag) | red by (a) |
| 8 | `compose.demo.yml` as `docker.io/library/postgres:16-alpine` | red by (b) |
| 9 | new `deploy/extra.yml` with `image: postgres:16-alpine` | red by (b) |
| 10 | `compose.prod.yml` as `image: ${PG_IMAGE:-postgres:16-alpine}` | red by (a) |
| 11 | new `scripts/extra.sh` with an unquoted `docker run -d postgres:16-alpine` | green (finding 1) |
| 12 | a `Makefile` target with an unquoted `docker run --rm postgres:16-alpine true` | green (finding 1) |
| 13 | new `deploy/Dockerfile.pg` with `FROM --platform=linux/amd64 postgres:16-alpine` | green (finding 1) |
| 14 | new `deploy/docs/compose.yml` with a floating image (a folder named `docs` below the root) | green (finding 1) |

The lock: compared with `tomllib`, `5099605` and `99f66c4` hold the same 105 packages and the same header (`version = 1`, `revision = 5`, `requires-python = "==3.12.*"`). Only four versions move, each to its fix version as pip-audit names it: `brotli` 1.2.0 to 1.2.1, `certifi` 2026.7.22 to 2026.10.18, `dnspython` 2.9.0 to 2.9.2, `opentelemetry-api` 1.45.1 to 1.45.2. No dependency list or other field of any package changes, and no other package's artifacts change. `pyproject.toml` is unchanged.

## Rule check

| Rule | Result | Note |
| --- | --- | --- |
| Design first: the code follows `docs/architecture.md` and the decision records; a design change has its record | ok | ADR 0024 amended: the image in the first "Decision" bullet, a new "Decision" bullet, a new "Alternatives considered" bullet |
| Layers: the import contracts hold and none was loosened | ok | no `src/` change, `pyproject.toml` unchanged; 4 contracts kept |
| Outbound calls only through the provider's client in `integrations/`; one shared HTTP client; explicit timeouts | not applicable | no application code changed |
| Repeatable writes are idempotent | not applicable |  |
| A webhook handler only validates, persists and enqueues | not applicable |  |
| Tokens and keys are encrypted at rest; no secret in a log line, a response, an export or an error text | not applicable | no secret, key or personal data in the brief, log, spec or ADR |
| Settings come from the environment; no hard-coded URL except a default | ok | no setting added (a `POSTGRES_IMAGE` setting was weighed and rejected) |
| Tests never reach a real provider | ok | the new test reads files only |
| Schema changes only through migrations | not applicable | no schema change |
| Time-dependent code takes an injected clock or sleep; no real sleep in a test | not applicable |  |
| Functions are small and typed; no `Any` in a public signature | ok | `postgres_image_tags() -> dict[str, list[str]]` |
| Documents and diagrams changed with the behaviour | ok, with finding 1 | ADR 0024 names the pin and the test. QA's search: `README.md`, `docs/operations.md` and `docs/architecture.md` quote no Postgres image or tag; `docs/diagrams.md` names `postgres:16`, still true. The other tracked mentions of `postgres:16-alpine` are in old task specs (P1.2, P1.8) and the M1 brief and log, which record history |

## Scope check

- Files changed outside the task brief: none. The 12 files are those of the brief's "In scope", plus the spec and the brief, committed with the task as the lead answered at Gate 1 (Q1). Every changed file is LF in the index and the working tree (`git ls-files --eol`).
- Checks weakened (tests deleted, skipped or loosened; lint or type rules relaxed; an import contract loosened): none. `Makefile`, `.github/workflows/ci.yml` and `pyproject.toml` are untouched. pip-audit runs with the same flags and no ignore list. The only change to `scripts/restore_check_ci.py` is the image string; its assertions are unchanged. The unit test count went from 1360 to 1361 (the dev's count) and the Linux run collected 1361 with none skipped.
- Documents updated with the behaviour: ADR 0024. No other document quotes the image.
- Abstractions, flags or extension points the task did not require: none. One test and two module constants in the existing repository-checks file.
- Domain code in `core/`, or logic copied from another module: none.
- Design and log rules in `docs/conventions/design-rules.md`: not applicable (no module, no log line, no user data).
- Lessons in `docs/conventions/lessons.md` that the change repeats: none. The new test ran red once (dev and QA). The red edits ran on a scratch copy. Each assertion was proven alone (lessons, "Tests"). Docker and free memory were checked before the heavy runs. Line endings were checked.

## Findings

| # | Severity | File and line | What is wrong | Suggested fix |
| --- | --- | --- | --- | --- |
| 1 | minor | `tests/unit/scripts/test_repo_hygiene.py:19`; `docs/decisions/0024-encrypted-pg-dump-backups-with-a-restore-check.md:43-46` | The ADR says the test scans `.sh` files and the `Makefile` and fails "when a Postgres image there is a floating tag". The pattern only sees an image after `image:`, after `FROM ` or right after a quote. An unquoted `docker run ... postgres:16-alpine` in a `.sh` file or the `Makefile`, or `FROM --platform=... postgres:16-alpine`, stays green (red edits 11 to 13). `SKIPPED_DIRS` also leaves out a folder named `docs` or `web` at any depth, not only at the root (red edit 14). No such reference exists in the tree today, so the six places are covered and acceptance criterion 3 holds. A new place in one of these forms would be a deliberate change, but the ADR says the test would catch it, and it would not. | Either narrow the ADR sentence to what the pattern sees ("an image after `image:` or `FROM`, or in quotes"), or widen the pattern to an unanchored `postgres:` that is not followed by a port number. The lead decides whether this goes back to the dev in fix mode or stands as a note. |
| 2 | minor | `docs/log/M1-brief.md:120` (Plan, section 3, step 4, the owner's deploy steps) | The step says `make rollback` keeps the server on 16.16 because it uses the checked-out `compose.prod.yml`. That holds for `postgres`, but `compose.prod.yml:165` names the backup image `trainsync-backup:${TRAINSYNC_TAG}`, and `scripts/deploy.sh:345` starts the previous deploy's tag. A rollback to a deploy from before M1 brings back a backup image built `FROM postgres:16.15-alpine3.24` beside the 16.16 server. Its dumps copy the `pg_attver` stamp of any column 16.16 created, and its weekly restore check fails on them. Those backups still restore into 16.16. Today this matters only if 16.16 has created columns (a migration run under 16.16). | When the lead passes plan section 3 to the owner, add to step 4: after a rollback to a pre-M1 deploy, the backup service runs the old 16.15 image until the next deploy. A restore-check alert in that window is expected, and the fix is to deploy forward again. |

## Lessons

- A repository test that finds references with a regular expression covers only the forms its pattern names: give red edits for the forms the decision record claims (an unquoted shell or Makefile reference, a `FROM` with a flag), not only edits of the files known today. (M1, qa finding 1)
- A production rollback runs the previous deploy's SHA-tagged images, the backup image included (`trainsync-backup:${TRAINSYNC_TAG}`): a change to the backup image's base is undone by a rollback, while the server keeps the image the checked-out compose file names. (M1, qa finding 2)

## For the owner

- Acceptance criterion 4 (every CI job green on pull request #14) was not checked by QA: the brief makes CI's result the lead's evidence, not QA's. QA ran every CI target except `web-verify`, `web-e2e` and the `docker` job on this machine instead (table above). `web-verify` and `web-e2e` were not run because the task changes nothing under `web/`. The `docker` job was not run because it is not in the spec's "Verify". Read `gh pr checks 14` before merging.
- Production: at the next `make deploy` the `postgres` container moves to 16.16 on the same `pgdata` volume. Follow the lead's copy of plan section 3: `select version()` before and after, then `make backup-now` and `make restore-check`. Add finding 2's caveat about a rollback to a deploy from before M1.
- The new test walks the working copy with `os.walk`, not `git ls-files`. A local untracked or git-ignored file of a matching type that names a floating Postgres image can turn a native run red while CI stays green. Your current `docker-compose.override.yml` names no Postgres image (QA counted pattern matches only and read nothing else).
- The pin means a future PostgreSQL 16 security release arrives only when someone changes the six tags in one commit, with `make restore-check-ci` green (ADR 0024). Nothing tells you when one is out.
- QA's red run of the restore check rebuilt the local tag `trainsync-backup:restorecheck-ci` from the 16.15 base. `make restore-check-ci` builds that tag again on every run, so it has no effect. It is not the production backup image.
- When `main` is merged into `hevy`, the new test also scans `hevy`'s tree. `hevy` names `postgres:16-alpine` in the same five files and `16.15-alpine3.24` in the Dockerfile, so the merge must take M1's lines in all six files, or the test turns red there. That is the purpose of the test.
