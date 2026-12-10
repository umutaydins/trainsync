# Git workflow

## Branches

- `main` is always deployable: `make deploy` ships it (ADR 0026). Nobody commits to it directly. The owner merges pull requests into it.
- One branch per phase part or feature area, cut from up-to-date `main` and named for the area in lower case with hyphens, as `web-ui`, `progress-stats` and `hevy` were. The tasks of that area are commits on it, in id order.
- If `main` moves while a branch is open, tell the owner. An agent does not rebase or merge on its own.

## Commits

- English. One commit per task, made when the task's checks are green: the task commit.
- The subject line starts with the task ID, or with the area for work outside a task, then says what changed in plain words and lists the main parts. It is one line and may be long. There is no type prefix such as `feat:` or `fix:`. From the history:
  - `P8.17 docs: README front page (screenshots, web app, env, tests), architecture and diagrams for the web, Vercel env, operations, phase 8 tasks 12-17, layout`
  - `Quality pass (4): program schemas and body-metric routes out of the training routes, food catalogue repository split from the nutrition repository; named limits`
- A task too large for one commit is split into parts that each leave the checks green: `P8.16 (part 2) web: ...`.
- A fix after a QA finding is a commit of its own: `P9.12 fix: ...`.
- The lead closes a task with the closing commit, which holds the QA report, the task log entries of QA and the lead, and any lesson: `P9.12 closed: QA PASS WITH NOTES, report and task log`.
- The body is empty unless the reason is not obvious from the subject. A commit written with an AI tool ends with that tool's `Co-Authored-By` trailer.
- Before every commit run `git status` and check:
  - every new file the change needs is tracked
  - nothing unrelated is included
  - no `.env`, key, dump or local scratch file is staged
- Stage files by name, never with a pattern such as `git add .` or `git add -A`.
- Never commit a secret. If one is committed, stop and tell the owner; removing it later is not enough.
- Never skip a hook (`--no-verify`).

## Pull requests

- One pull request per branch. The owner opens it, or asks the lead to.
- The title names the phase part or the area. The description lists the task IDs, what changed, the `make verify` summary, deviations from the plans, and links to the task logs and the QA reports in `docs/log/`.
- One branch does one phase part. Unrelated fixes get their own branch.

## Merging

- The owner merges, when every task on the branch is closed ("Closing a task" in `docs/conventions/agent-workflow.md`) and CI is green.
- A merge commit, not a squash: each task commit stays in the history of `main`.
- No agent merges. The one exception is the lead, where "Owner delegation" in `docs/conventions/agent-workflow.md` hands it the merge; the conditions above hold for it as for the owner.

## Generated files

- `docs/openapi.json` is written by `scripts/export_openapi.py`, and `web/src/lib/api-types.ts` by the `gen:api` script in `web/package.json`. A change to the API regenerates both in the same commit.
- Never edit a generated file by hand. Change the source and regenerate.
- A new generated file starts with a header that names its source and the command that regenerates it.

## Never

- force-push `main`
- rewrite the history of a branch that is pushed, or that another agent is working on
- merge your own pull request (the lead may, only under the delegation named in "Merging")
- mix a formatting sweep with a behaviour change
