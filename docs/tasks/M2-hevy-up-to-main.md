---
id: M2
title: hevy brought up to main (the owner's example workout id replaced; main merged into hevy)
phase: none (maintenance outside the phases, before the merge of hevy into main)
depends_on: M1 and pull request #13, both merged into main on 2026-12-12
---
## Goal
The tree of `hevy` holds no copy of the Hevy workout id that the owner asked to keep out of the
repository, and `main` (M1 and pull request #13) is merged into `hevy` with every conflict
resolved and every check green, so that P9.17 goes on from a branch that merges into `main`
without a conflict.

## Context
- The id. On 2026-12-09 the owner pasted a real workout id from the Hevy account into the
  conversation, to stay out of the repository. It became the example of the Hevy webhook body
  (P9.15). On 2026-12-12 the owner chose: replace it with a plainly fake one in a new commit; the
  old commits keep it (the owner accepts that it becomes public when `hevy` is pushed; it never
  was). Where it is: `WEBHOOK_BODY_EXAMPLE` in `src/trainsync/modules/hevy/schemas.py`,
  `WORKOUT_ID` in `tests/support/hevy_webhooks.py`, two shortened forms in
  `tests/integration/modules/hevy/test_hevy_webhook_intake.py` (the cases `not_json` and
  `not_visible` of the malformed bodies: the first eight characters, and in `not_visible` also
  a later fragment of the id), `docs/openapi.json` (two places) and `web/src/lib/api-types.ts`
  (one place), both generated, and `docs/log/P9.15-brief.md` (one place). Find them by the value
  of `WORKOUT_ID` at `f62e024` and by its first eight characters. Never write the value into a
  file, a log entry, a commit message or a report.
- `main` moved on 2026-12-12. M1 (pull request #14): four locked packages upgraded in `uv.lock`;
  one exact Postgres release, `postgres:16.16-alpine3.24`, in six files (the three compose
  files, `deploy/backup/Dockerfile`, `scripts/restore_check_ci.py`,
  `tests/support/containers.py`), kept one by
  `tests/unit/scripts/test_repo_hygiene.py::test_every_postgres_image_is_one_exact_release`;
  ADR 0024 amended. Pull request #13 (`ui-review-fixes`): sync error codes, the rolling heatmap,
  web fixes, and `docs/decisions/0040-friendly-sync-errors-and-a-rolling-heatmap.md`.
- A trial merge (`git merge-tree`) of `origin/main` at `6a5fdbc` into `hevy` conflicts in five
  files, one block each: `docs/architecture.md` (the sync status: `hevy`'s paragraph on the `hevy`
  block, `main`'s on `error_code`), `src/trainsync/modules/stats/router.py` (the heatmap's
  description: `hevy`'s "a Strava twin of a Hevy workout counts once", `main`'s "of `year` or of
  the last 12 months, cut at today, never a future day"), `src/trainsync/modules/sync/router.py`
  (two imports), `docs/openapi.json` and `web/src/lib/api-types.ts` (generated). M1's six files
  merge by themselves, and `hevy` adds no Postgres image reference of its own.
- Two ADR 0040s. `main`'s new record and `hevy`'s
  `0040-hevy-per-user-keys-event-sync-and-routine-push.md` have different file names, so git
  reports nothing. The lead decided: `main`'s becomes 0044. Its number is cited twice, both in
  `docs/architecture.md`; `hevy`'s is cited in commit messages and every Hevy document.

## Scope
Part 1, one commit on `hevy` before the merge:
1. The id replaced by `aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee` in the code, the test support and
   the P9.15 brief; the two shortened forms in the intake test by forms of the new value that keep
   what each case tests (`not_json` stays a body that is not JSON; `not_visible` stays an id with
   a character that is not visible ASCII).
2. `docs/openapi.json` and `web/src/lib/api-types.ts` regenerated, never edited by hand.
3. `docs/tasks/README.md`: one row for the maintenance tasks outside the phases (M1, M2).

Part 2, the merge commit:
1. `origin/main` at `6a5fdbc` merged into `hevy`: a merge commit with two parents. No rebase,
   no squash, no change to `main`.
2. Each of the five conflicts resolved so that both sides' meaning stays: the heatmap's
   description says both things; both imports stay; the architecture paragraph holds both
   paragraphs in an order that reads; the two generated files are regenerated from the merged
   source.
3. `main`'s ADR 0040 renamed to `0044-friendly-sync-errors-and-a-rolling-heatmap.md`, with its
   heading and its two references in `docs/architecture.md` (and any other reference to it
   outside `docs/log/`). `hevy`'s ADR 0040 keeps its number.
4. What the merged code makes inconsistent without a textual conflict (a test that lists an
   answer's keys without a field the other branch added; a web fixture without a field the
   regenerated types require; a document that one branch changed around a sentence the other
   branch made false) fixed in the merge commit, with the least change, each fix named in the
   log. A fix that needs a design choice is not made: stop and report.
5. `uv.lock` as `main` has it (`hevy` does not change it); `pyproject.toml` as git merges it,
   checked by hand.

## Out of scope
- Any change of behaviour, any P9.17 work, any test loosened or deleted.
- Rewriting history, pushing, a pull request, any change to `main`.
- `CLAUDE.md`, `AGENTS.md`, `.claude/`, `docs/conventions/`.
- Log entries of other tasks; the P9.15 brief changes in its one value and nowhere else.

## Acceptance criteria
- [ ] No file of `hevy`'s tree holds the old id or its first eight characters.
- [ ] The webhook tests prove what they proved before, with the new value.
- [ ] `hevy` contains `main` at `6a5fdbc`, through one merge commit with two parents.
- [ ] Every conflict keeps both sides' meaning; the resolved texts are in the log.
- [ ] One decision record per number in `docs/decisions/`; every reference to ADR 0040 means
      `hevy`'s record, every reference to 0044 the sync errors' record.
- [ ] `docs/openapi.json` and `web/src/lib/api-types.ts` are what the source generates, after
      each part.
- [ ] `make verify-linux` and the fault suite are green after each part; the web check, `make
      restore-check-ci` and the smoke test are green after part 2.

## Verify
```
V=$(git show f62e024:tests/support/hevy_webhooks.py | sed -n 's/^WORKOUT_ID = "\(.*\)"$/\1/p')
git grep -c -F "$V" HEAD -- . ; git grep -c -F "${V:0:8}" HEAD -- .   # both find nothing
git merge-base --is-ancestor 6a5fdbc HEAD && git rev-list --parents -1 <merge commit>
ls docs/decisions | cut -c1-4 | sort | uniq -d                          # prints nothing
uv run --with tzdata python scripts/export_openapi.py --check
make verify-linux
VERIFY_LINUX_TARGETS=test-fault make verify-linux
make restore-check-ci
COMPOSE_FILE=docker-compose.yml make compose-smoke   # with the host ports moved (lessons)
```
The web check: `web/src/lib/api-types.ts` regenerated and `tsc --noEmit` and `vitest run` in a
Node 22 container on a copy (lessons, "Tooling").
