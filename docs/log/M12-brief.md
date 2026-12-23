# Task M12: CI: the verify job no longer ends at its time limit while every test passes

Status: draft

## Goal

The `verify` job of CI ends by itself with every test run, and pull request #17 can show a green `verify` without a re-run.

## Task spec

`docs/tasks/M12-the-verify-jobs-time-limit.md`. The spec holds the scope, the acceptance criteria and the "Verify" command. Where this brief and the spec disagree, stop and ask.

## Shown in

Nothing to show: CI. It becomes visible as a green `verify` on pull request #17.

## Design references

- `.github/workflows/ci.yml` as it stands; `Makefile`, the targets `verify`, `test-unit`, `test-integration`, `coverage`.
- `docs/conventions/git-workflow.md` (CI green before a merge) and `docs/conventions/agent-workflow.md`, "Owner delegation" (the lead pushes the working branch; a push cancels a running CI run).
- `docs/conventions/lessons.md`, "Tooling": the lessons on CI, on a push while CI runs, and on the wall-clock test.
- `CLAUDE.md`, "Never": no check weakened to get green.
- Research: none.

## In scope

- `.github/workflows/ci.yml`: the `verify` job alone, and a job split from it if Gate 1 approves that way.
- `Makefile` only for a target that way (b) needs, named in the plan.
- The sentences in `README.md`, `docs/operations.md` and `docs/architecture.md` that name the job or its limit.
- `docs/log/M12.md` (your entries) and this brief's Plan section.

## Out of scope

- Any test, marker, coverage setting, `pyproject.toml`, `tests/`, `src/`.
- The other jobs of the workflow; `cancel-in-progress`.
- `docs/conventions/`, `CLAUDE.md`. A dependency.
- Pushing: the lead pushes, once, after QA.

## Contracts

None: no migration, no API change, no setting.

## Acceptance

| Acceptance criterion | Test or command that will prove it |
| --- | --- |
| The measured times of the three runs | `gh run view <id> --attempt <n> --log`, read into a table in the log |
| The workflow valid, every test still run | the plan's check of the YAML; the collected counts of unit and integration tests before and after, from a dry collection or from the logs |
| `verify` green after one push, without a re-run | `gh pr checks 17` after the lead's push; the run's id and times in the log |

## Parallel safety

Yes: `.github/` is a serialised area. No other open task touches it. The task runs in the worktree `C:\Users\seumu\Documents\GitHub\trainsync-ci-limit` on `adaptive-programs`; its commits are the only new ones on that branch.

## Risks and open questions

Risk level: high, for the serialised area ("Never unattended"): `backend-deep`.

- **Not a weaker check.** The limit guards against a job that hangs; it says nothing about the code. Any change keeps every test, the coverage threshold and "must be green". If the plan's way would let a red test pass or leave a test unrun, it is the wrong way.
- **It cannot be tried before the push.** CI runs on the push alone, and a push cancels a running run. The plan says what is checked locally and what only the one run can show; if that run is red for a reason of this change, the fix is a fix round.
- **Coverage is one figure over unit and integration tests.** Two jobs side by side need the data of both in one place before the threshold is checked; the plan shows how, or sets way (b) aside.
- **The owner did not ask for this task.** It was opened under the delegation because the merge of pull request #17, which the owner's go of 2026-12-24 covers, cannot happen without a green `verify`. The closing entry names it under "Decided for the owner".
- **What the plan answers under "Stop and ask"**: (1) the measured times and what they say about the runner's spread; (2) way (a), (b) or another, with a recommendation and the number of minutes; (3) every sentence in the documents that names the job or its limit.

## Plan

Filled in by the dev agent: steps, files, tests, order.

Approved by: <owner>, <date>
