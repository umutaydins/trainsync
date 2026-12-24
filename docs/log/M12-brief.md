# Task M12: CI: the verify job no longer ends at its time limit while every test passes

Status: done (Gate 1 and Gate 2, 2026-12-24, under the Hevy delegation as carried on from 2026-12-24; closing entry in `docs/log/M12.md`)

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

Written by the dev agent on 2026-12-24 (2026-12-23 23:54 to 2026-12-24 00:06 UTC) on `ee99c42`. No file changed but this section and `docs/log/M12.md`.

### 1. Stops for the lead

**S1. The spec's premise is not true for one of the two runs, and a higher limit alone does not make `verify` green.** Attempt 2 of run 51451394838 was cut off at 91 %, not 84 %, and it had a red test: its log says at 23:18:02 UTC `tests/integration/modules/stats/test_stats_performance.py F [ 88%]`. That is the stats budget test (M5). With any limit the attempt would have ended red. Of the 13 `verify` runs read for this plan, 11 reached that test:

| Runner's cloud | Reached the test | Red there |
| --- | --- | --- |
| AWS | 8 | 2 |
| Azure | 3 | 3 |

Of the 34 different jobs of pull request #17's runs, 27 ran on Azure. So the run after the push is more likely than not to end by itself and to be red for this test. M5's plan (branch `phase-9-followups`) expects to change nothing in the test and to end with choices for the owner.

- (a) M12 goes on alone. Its third criterion is reworded: "the run after the push ends by itself before the limit, both suites print their summary, and no test is red but M5's". If M5's test is red, the lead decides on one re-run under the delegation, and otherwise the merge waits for M5's outcome.
- (b) The push waits until M5 is closed and its choice is made.
- (c) The criterion stays as written, and M12 stays open for as long as M5's test decides the run.
- **Recommendation: (a).** It keeps the two causes apart and is honest about what this change can do. A merge still needs a green `verify`, and so does a deploy: `scripts/deploy.sh` reads the whole workflow's result on `main`, where the same spread and the same test apply. Repeating the run until it lands on a fast runner would show nothing about the code; I do not recommend more than the one re-run.

**S2. Higher limit, or two jobs.** (a) `timeout-minutes` from 30 to 45, 50 or 60; (b) unit and integration tests as two jobs. **Recommendation: (a) with 60** (sections 3 and 4). On a slow runner the integration tests alone need about 28 minutes, so (b) needs a higher limit as well.

**S3. Sentences that name the job or its limit.** I found none in `README.md`, `docs/operations.md` or `docs/architecture.md` that becomes false under way (a), so no document changes (section 6). **Recommendation:** strike scope item 3's edit for way (a).

**S4. The full gate on this machine.** The change is one number and a comment in a file that `make verify` reads in two unit tests only (`tests/unit/scripts/test_repo_hygiene.py`: the pinned Ubuntu and the Postgres image tags). (a) `make verify-linux` in full, about 45 minutes beside another backend task; (b) `lint typecheck test-unit` of it here, and the full gate as the one CI run. **Recommendation: (b)**, with the task closed only after that run.

**S5. Statements of the spec and the brief to correct** (they are the lead's files): "both at 84 % … with no test red" (S1); the title's "while every test passes" (true of attempt 1 as far as it came); "Phase 9 added about 500 integration tests": it is 1501 now against 764 at the merge of pull request #16 (`d01ebd5`), so 737 since then, and 1251 since the 250 of 2026-12-12 (`6a5fdbc`).

No other "Stop and ask" item came up: no dependency, no setting, nothing that costs money.

### 2. The measured times

From `gh api …/actions/jobs/<id>/logs` (what `gh run view --log` shows). Times are UTC. The unit and integration columns run from the end of the part before to pytest's summary, with pytest's own figure in brackets.

| | 51372218848 (`5fb7dc7`) | 51451394838, attempt 1 (`31465e7`) | 51451394838, attempt 2 (`31465e7`) | 51366625310 (`f0af9c9`) |
| --- | --- | --- | --- | --- |
| Result | green | cut off by the limit | cut off by the limit | cancelled by a push |
| Runner | AWS, us-west-2 | Azure, eastus | Azure, eastus2 | Azure, westcentralus |
| Job | 15:43:37 to 16:06:25, 22:48 | 22:17:34 to 22:47:49, 30:15 | 22:48:18 to 23:18:33, 30:15 | 15:17:29 to 15:43:34, 26:05 |
| Lint | 15:43:50 to 15:43:51 | 22:17:41 to 22:17:42 | 22:48:27 to 22:48:28 | 15:17:37 to 15:17:38 |
| Type check | to 15:44:02 | to 22:17:58 | to 22:48:39 | to 15:17:53 |
| Unit, 3780 tests | to 15:48:06, 4:04 (4:00) | to 22:24:01, 6:03 (5:58) | to 22:53:05, 4:26 (4:21) | to 15:23:56, 6:03 (5:57) |
| Integration, 1501 tests | to 16:06:13, 18:07 (18:01) | from 22:24:01, cut off | from 22:53:05, cut off | from 15:23:56, cut off |
| … to 25 %, 50 %, 75 %, 100 % | 5:00, 4:30, 4:18, 4:02 | 7:38, 6:56, 6:29, - | 7:20, 7:03, 6:48, - | 7:37, 6:42, -, - |
| … last line | 100 % | 84 % at 22:47:44 | 91 % at 23:18:29 | 71 % at 15:43:23 |
| Coverage | to 16:06:20, 98 % | not reached | not reached | not reached |
| Pace of the integration tests against the green run, same files | 1 | 1.52 | 1.54 | 1.50 |
| **Whole job, projected** | 22:48 | **34:19** | **32:48** | **33:55** |

The four trees differ in documents alone (`git diff --name-only f0af9c9 31465e7`). The projection stretches the green run's remaining time by the run's own pace.

What this says:

- **The green run is the exception, not the rule.** Three of the four would have needed 33 to 34 minutes. The limit is too low for an ordinary runner of today.
- **The spread comes from the runner.** The slowdown is even over the files. In attempt 2 the unit tests ran at 1.09 times the green run's time and the integration tests at 1.54, so what the integration tests add (containers, disk, network) is slower there, not the processor alone. Which of the three was not measured.

Earlier runs, for growth against spread:

| Run | Tree, tests (unit, integration) | Runner | Unit, s | Integration, s |
| --- | --- | --- | --- | --- |
| 49023451323, attempts 1 and 2 | `6a5fdbc`, 1377, 250 | Azure; AWS | 98; 62 | 203; 120 |
| 49116441998, 49133738697 | `c189b96`, `ad23e55`, 1810, 763 | AWS | 86; 89 | 448; 477 |
| 49178457432, 49181163451 (1 and 2), 49183336247 (1) | `3f54acf`, `263e5b1`, `d01ebd5`, 1811, 764 | AWS | 87 to 88 | 462 to 473 |
| 49183336247, attempt 2 | `d01ebd5`, 1811, 764 | Azure | 78 | 539 |
| 51372218848 | `5fb7dc7`, 3780, 1501 | AWS | 240 | 1082 |

On AWS the integration tests grew from 0.61 to 0.72 s a test and nearly doubled in number. The largest factor between two runs of one tree is 1.69 (`6a5fdbc`).

**Slowest files of the integration part.** `--durations` is not set, so no single test's time is in the logs. The time of each file is, from the stamps of pytest's progress lines (green run, then attempts 1 and 2, in seconds):

| File under `tests/integration/` | Green | 1 | 2 |
| --- | --- | --- | --- |
| `entrypoints/api/test_cors.py` (runs first, so it holds the start of the containers and the migrations) | 54 | 73 | 68 |
| `modules/hevy/test_hevy_routine_push.py` | 46 | 69 | 65 |
| `modules/proposals/test_nutrition_proposals.py` | 46 | 66 | 62 |
| `modules/proposals/test_proposals_api.py` | 40 | 57 | 55 |
| `modules/apple_health/test_health_import_read.py` | 36 | 55 | 45 |
| `modules/chat/test_proposal_presses.py` | 32 | 49 | 51 |
| `modules/hevy/test_hevy_backfill.py` | 30 | 48 | 44 |
| `modules/proposals/test_llm_draft.py` | 29 | 43 | 44 |

The ten slowest of 128 files take 34 % of the time; by folder `hevy` 246 s, `proposals` 210 s, `apple_health` 170 s of 1072. No single file explains the length.

### 3. Way (a): a higher limit

- **The slowest run to expect.** 34:19 by projection. With the largest factor ever seen between two runs of one tree (1.69) on the green run: 38:28.
- **What growth costs.** 100 more integration tests take about 1:12 on AWS and 1:49 on Azure. At the 1.69 pace, about 2:02.

| Limit | Above 38:28 | Room for about | |
| --- | --- | --- | --- |
| 45 | 6:32 | 320 integration tests | less than half of what was added since 2026-12-14 (737) |
| 50 | 11:32 | 570 | |
| **60** | 21:32 | 1060 | recommended |

- **What a hang then costs.** The result comes after 60 minutes, not 30. No money: the repository is public and the billable time of run 51451394838 reads 0 ms. The other jobs run beside it and do not wait. One of the plan's 20 concurrent jobs (Free plan; the account's plan was not looked up) is held longer; a new push still cancels it. The log's last progress line still names the file. None of the 13 runs read hung.
- **GitHub's own limits.** A job may run 6 hours, and 360 minutes is the default without a limit (GitHub's documents, read on 2026-12-24). The repository sets nothing that bears on it: no branch protection, no rulesets, artifacts kept 90 days.
- **Nothing is weakened.** The number decides only when a job is given up. Every test, the 85 % threshold and "must be green" stay.

### 4. Way (b): two jobs

It can be done without weakening anything, and it is not worth it now.

- **How the one figure would be kept.** Job `unit` runs `make lint typecheck test-unit`, job `integration` runs `make test-integration`; each uploads its `.coverage` as an artifact. A third job, named `verify`, needs both, downloads the two files, runs `coverage combine` on them and then `make coverage`, which checks the 85 % over the union as today. One new `Makefile` target (`coverage-combine`). The recorded paths fit: every log, on both clouds, shows the checkout at `/home/runner/work/trainsync/trainsync`.
- **What `verify` would mean.** In the pull request it would be the last of three checks. `make verify` stays whole on a developer's machine, but CI would no longer run it: the `Makefile`'s "CI runs the same targets" and README's list of jobs (line 953) would change.
- **What could go wrong.**
  - A job whose needed job failed is skipped, and GitHub reports a job skipped by a condition as "Success". The third job needs a condition that always runs it and a first step that reads both results. `main` has no required checks, so nothing but the reader stops a merge.
  - `.coverage` is a hidden file, and `upload-artifact` leaves hidden files out unless told otherwise.
  - The union must be shown equal once (green run: 23096 statements, 290 missed, 3776 branches, 171 partly).
- **What it gains.** On the slow runners the integration job alone takes about 28 minutes (attempt 1: 27:58, attempt 2: 28:08), and more than 30 at the 1.69 pace. It needs a higher limit too, and a run ends about 5 minutes earlier. The price is about 35 lines of YAML and a third installation.
- Cutting the integration tests into two halves would bring real time. Without a new package the halves are lists of folders, and a new folder in neither list would not run, with nothing red. That needs a check of its own. A later task, if the 60 minutes come near.

### 5. Anything else

- `pytest-xdist`, `pytest-timeout`, `pytest-split`: dependencies, the owner's. Not recommended here. Larger runners cost money. I know of no way to choose the cloud of a standard runner and did not look for one.
- Unit and integration tests side by side in one job: both write one coverage file, and more load on the machine turns the wall-clock tests red. Not safe.
- Leaving `verify` out for commits of documents alone: tests unrun. No.
- **For later tasks, not this one** (`tests/` and `pyproject.toml` are out of scope): (1) why an integration test costs 0.7 to 1.1 s. Every test empties all tables with a `TRUNCATE` on a Postgres with its default settings (`tests/support/containers.py`); that its writes to disk are the cost is a guess to be measured. (2) A bound per test for a hang: pytest 9.1.1, already locked, has `faulthandler_timeout` and `faulthandler_exit_on_timeout`, which would end a hung test within minutes and name it, whatever the job's limit.

### 6. The recommended change

`.github/workflows/ci.yml`, line 15, nothing else:

```diff
   verify:
     runs-on: ubuntu-24.04
-    timeout-minutes: 30
+    # Only stops a job that hangs. One tree took 23 minutes on one runner and a projected 33 to 34
+    # on three others (docs/log/M12.md), so the limit stands well above both.
+    timeout-minutes: 60
```

Sentences searched for (`timeout`, `30 min`, `time limit`, `verify` beside "job" or "CI"):

| Place | What it says | Under way (a) |
| --- | --- | --- |
| `README.md` 946, 953 | what `make verify` checks; the list of CI's jobs | stays true. "Currently 97%" is 98 % in the green run: seen, not part of this task |
| `docs/operations.md` 136 | a deploy needs the `ci` workflow's success | stays true |
| `docs/architecture.md` 106 | `make lint` in CI | stays true; names neither the job nor the limit |
| `docs/guide/checkpoint-adaptive-programs.md` 427 | CI's `verify` had no result yet | history |
| `docs/phases/phase-4`, `-5`, `-9` | the job's name; its red runs | history |
| `docs/conventions/lessons.md`, "Tests" | "after 26 of the job's 30 minutes" | history, the lead's file |

Steps of the implement run, in order:

1. Log entry. Confirm the branch, a clean tree and that nothing was pushed since `31465e7`.
2. Check the workflow as it stands, so that old findings are known: `MSYS_NO_PATHCONV=1 docker run --rm --network none -v "C:/Users/seumu/Documents/GitHub/trainsync-ci-limit:/repo:ro" -w /repo rhysd/actionlint:1.7.12 -color .github/workflows/ci.yml`. The tag exists in the registry; the image was not pulled or run in plan mode. Nothing is added to the project.
3. The edit above.
4. The same command again: no finding that step 2 did not have.
5. Load both versions of the file with PyYAML (already a dependency) and compare: the same jobs, every key equal except `verify`'s `timeout-minutes`, 30 and 60.
6. `VERIFY_LINUX_TARGETS="lint typecheck test-unit" make verify-linux` (S4), when the lead says the machine is free. It runs on a `git clone --no-hardlinks` in scratch with the edit in it: in a worktree `.git` is a file that points outside the container. Expected: 3780 unit tests.
7. `git diff --stat ee99c42` names `ci.yml` and `docs/log/M12*` alone. With `Makefile`, `pyproject.toml`, `tests/` and `src/` untouched, the same tests are selected: 3780 unit, 1501 integration, 20 fault, 5301 collected (logs of `31465e7`).
8. `ruff format --check` on the two documents, the log entry, the commit `M12 CI: the verify job's time limit from 30 to 60 minutes, …`. No push.

No new test: a test that asserts the number would only repeat it.

### 7. What only the run after the push can show

- That GitHub accepts the file, that the job ends by itself, its times and its cloud, and the counts 3780 and 1501 in pytest's own lines. Those go into the log with the run's id.
- A run on a fast runner ends in about 23 minutes and does not show that a slow one now fits; for that the projection stands until a run passes 30 minutes.

| Red because of | What it means for M12 |
| --- | --- |
| M5's test alone | S1. The change worked; the pull request still cannot be merged |
| the file is refused, or a job is missing | this change: a fix round |
| another test | not this change (the trees differ in documents and this number). Report it. The files after 91 % of the integration tests have not run on Azure on this tree |
| cut off at 60 minutes | a hang, or a pace of more than 2.6 times the green run's. Read the last progress line; do not raise the number again |

### 8. Not read, not checked

- `actionlint` was not run, only its tag looked up. No test was run here.
- Why Azure's runners are slower: the logs name no processor. The cloud and the time go together in 13 runs; that is all that is shown.
- Which assertion failed in attempt 2: pytest prints it at the end, which the limit cut off. That it was the 300 ms budget is likely and not proven.
- Way (b) was not tried, nor what `needs` reports for a job cut off by its limit.
- Runs before 2026-12-12 were listed, their logs not read. M5's plan and log were read on `phase-9-followups` in extracts only.

Approved by: lead, under the Hevy delegation as carried on from 2026-12-24, 2026-12-24, with A1 to A7 under "Gate 1".

## Gate 1

Approved by: lead, under the Hevy delegation as carried on from 2026-12-24 (`docs/conventions/agent-workflow.md`, "Owner delegation"), 2026-12-24, with A1 to A7. Where they differ from the Plan or from the brief above, they count. The lead read the Plan's stops and its table of times through the dev's report.

- **A1 (S5): the spec and the brief were wrong, and so was what the lead told the owner.** Attempt 2 of run 51451394838 was cut off at 91 %, not 84 %, and had a red test by then: `tests/integration/modules/stats/test_stats_performance.py`, the stats budget test (M5). The lead had read both attempts through a filter that showed the same last line for each. "About 500 integration tests" was 737 since the merge of pull request #16 (764 then, 1501 now). The spec is corrected with this commit, and the owner is told in the lead's conversation.
- **A2 (S1): M12 goes on alone, and its third criterion is reworded**: the run after the push ends by itself before the limit, both suites print their summary, and no test is red but the stats budget test. If that test is red, the lead re-runs the job once, as the delegation allows for a wall-clock test; after that the merge of pull request #17 waits for M5 and the owner's choice. The limit and that test are two causes; this task removes the first.
- **A3 (S2): a limit of 60 minutes, way (a).** Three of four runs of one tree project to 33 to 34 minutes, and the largest spread seen is 1.69 times the fastest (about 38 minutes 30). 45 would leave room for about 320 more integration tests, and Phase 10 adds some; 60 leaves room for about 1,060. A job that hangs is then seen after 60 minutes and not 30. Two jobs side by side were set aside: the integration tests alone need about 28 minutes on a slow runner, so that way needs a higher limit as well, saves about five minutes and adds a third job for the one coverage figure.
- **A4 (S3): no document changes.** No sentence of `README.md`, `docs/operations.md` or `docs/architecture.md` names the limit.
- **A5 (S4): no local test run.** The change is one line and its comment in `.github/workflows/ci.yml`; `Makefile`, `pyproject.toml`, `tests/` and `src/` are untouched, which the diff shows. The checks before the push are `actionlint` from its container image on the file before and after, and the comparison of the two YAML documents (one value differs). The full gate is the CI run after the push.
- **A6: the closing entry is written after the CI run** and goes onto the branch with the run's id. Since a push starts CI again, the lead pushes once with the fix, the QA report and the log, and adds the closing entry where the next push or the merge carries it; the brief of that moment says where.
- **A7: seen beside the work, not part of this task**: `README.md`, line 946, says coverage is "currently 97%" while the green run shows 98 % (M11); pytest's own option to end a hung test after a set time could replace part of what the job's limit guards (a later task, if the owner wants it). The counts of red runs of the stats budget test by runner (3 of 3 on Azure, 2 of 8 on AWS, of the 11 runs that reached it) go to M5.

## The implement run and QA round 1, read by the lead; the push

- **B1: the implement run** (`backend-deep`) made `e456078`: `timeout-minutes` of the `verify` job from 30 to 60 with a comment of two lines, and its log entry. `actionlint` 1.7.12 found no error before and after and named both faults of a copy broken on purpose; the two YAML documents differ in that one value. No test ran (A5).
- **B2: QA round 1 is PASS WITH NOTES** with no finding (`docs/log/M12-qa.md`). QA compared the YAML with a script of its own (one of 198 entries differs), ran `actionlint` itself, read the four job logs again (22:48 green; 33:55, 34:19 and 32:48 projected for the three others, at about 1.5 times the green run's pace) and confirmed that attempt 2 of run 51451394838 shows the stats budget test red at 88 %, 29 seconds before the cut. The note: the third acceptance criterion can only be met by the run after the push.
- **B3: the lead pushes `adaptive-programs` once**, with the spec, the brief, the fix, the QA report and the log, and reads the run as QA's report says: all eleven jobs listed, `verify` not cancelled, its cloud, start and end, the counts 3780 and 1501. The task is closed after that run, with its id.
- **B4: the run after the push, 51471153649 on `f73a3b2`, is green in all thirteen checks.** `verify` ran on a runner in Azure (southcentralus) from 00:15:05 to 00:40:38 UTC of 2026-12-24, 25 min 33 s: 3780 unit tests passed in 3 min 37 s, 1501 integration tests passed in 21 min 16 s, the stats budget test among them, coverage 98 %, `verify: OK`. GitHub took the file and listed all eleven jobs. The run ended below the old limit, so it does not show that a run of 33 or 34 minutes now ends by itself; that rests on the projection until such a run happens.
- **B5: Gate 2, accepted on `e456078`**: QA PASS WITH NOTES without a finding, and the third criterion met by B4 as far as one run can meet it. No re-run was needed. The closing entry goes onto the branch with this commit, which is pushed once more; the merge of pull request #17 waits for the run of that push (the delegation asks for CI green on the merged commit).
