---
id: M1
title: CI audit and restore check green again (locked packages with known vulnerabilities, Postgres releases of the backup path)
phase: none (maintenance outside the phases, for pull request #13)
depends_on: none
---
## Goal
`ci / audit` and `ci / restore-check` are green on `main` again, without a change to either check,
so that pull request #13 and every later pull request can be merged on green CI.

## Context
On 2026-12-12 two CI runs of pull request #13 (`ui-review-fixes`; runs 49013310914 and
49014183654) were red on two checks that were green on the same pull request on 2026-10-19 (run
39309673217) and that the pull request does not touch. Both fail on `main` alike: what changed
is the outside world, not the code.

- `audit`: `make audit` (`pip-audit --strict --require-hashes` over
  `uv export --frozen --all-groups`) finds 6 known vulnerabilities in 4 locked packages:
  `brotli` 1.2.0 (PYSEC-2026-4322, fixed in 1.2.1), `certifi` 2026.7.22 (PYSEC-2026-4320, fixed
  in 2026.10.18), `dnspython` 2.9.0 (CVE-2026-128089, fixed in 2.9.2), `opentelemetry-api` 1.45.1
  (CVE-2026-126360, fixed in 1.45.2).
- `restore-check`: `make restore-check-ci` fails on the good backup:
  `pg_restore: error: could not execute query: ERROR: unrecognized parameter "pg_attver"` on
  `ALTER TABLE ONLY public.activities ALTER COLUMN id SET (pg_attver=…)`. The seeded server it
  backs up is `postgres:16-alpine`, a floating tag (`scripts/restore_check_ci.py`); the backup
  image is pinned to `postgres:16.15-alpine3.24` (`deploy/backup/Dockerfile`, ADR 0024), and it
  dumps with its own `pg_dump` and restores into its own scratch server. The lead's reading, for
  the plan to confirm or correct: the floating tag now pulls a later 16.x release whose catalog
  holds a column option that the 16.15 server refuses. Production runs the same floating tag
  (`compose.prod.yml`), so its weekly restore check fails the same way once its server is newer
  than the backup image.

## Scope
1. The four packages in `uv.lock` at their fixed versions or later, by the smallest change of the
   lock that does it (`uv lock --upgrade-package …`). `pyproject.toml` changes only where one of
   its bounds forbids a fix. Every other locked version stays, unless an upgrade needs it; each
   such one is named in the task log.
2. The PostgreSQL releases of the backup path made to agree, so that a dump the backup image
   writes of the server it backs up restores in the image's own scratch server, and so that the
   next release of a floating tag cannot break this again without a red check or a deliberate
   change. The plan chooses the way and weighs the alternatives, among them: the backup image on
   the server's release; the server image pinned to one tag wherever it runs (`docker-compose.yml`,
   `compose.prod.yml`, `compose.demo.yml`, `scripts/restore_check_ci.py`,
   `tests/support/containers.py`); a test that keeps the tags equal. The plan says what the choice
   means for production (the owner pulls and deploys; the server's data directory stays on 16).
3. The documents that state the backup image or the server's tag say what is built:
   ADR 0024 (amended by the lead from the approved plan), `docs/operations.md`, `README.md`,
   `docs/architecture.md` where they quote it.

## Out of scope
- Any change to a check: the `audit` and `restore-check-ci` targets in `Makefile`,
  `.github/workflows/ci.yml`, `pip-audit`'s flags or an ignore list, the assertions of
  `scripts/restore_check_ci.py`. The image tag that script starts is in scope (item 2).
- Any other dependency upgrade, a major PostgreSQL upgrade, anything of pull request #13 or of
  the branch `hevy`.

## Acceptance criteria
- [ ] `make audit` exits 0, with no vulnerability ignored.
- [ ] `make restore-check-ci` is green: the good backup restores with matching counts, and the
      truncated, altered, wrong-key and count-mismatched backups still fail.
- [ ] A later release behind a floating tag cannot make the server and the backup image disagree
      without a red check or a deliberate change (the plan names the test or the pin that
      ensures it).
- [ ] Every CI job is green on the branch's pull request.

## Verify
`make verify` (in a Linux container on Windows), `make audit`, `make restore-check-ci`,
`make shellcheck`; and, where a compose file changes, `make compose-smoke`, `make prod-check` and
`make demo-check`.
