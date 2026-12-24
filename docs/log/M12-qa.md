# QA report: Task M12

- Branch: `adaptive-programs`
- Commits reviewed: `e456078`, on top of `ee061af` (`ee061af..e456078`)
- Date: 2026-12-24, from 00:11 UTC
- Fresh session, without the dev session's transcript: yes

## Verdict

PASS WITH NOTES. No finding. The note is the third acceptance criterion: it can only be met by the CI run after the push, and it is open until then.

## Checks

The tree was clean at `e456078` before the start. No CI run was started, re-run or cancelled, and nothing was pushed.

| Command | Result | Note |
| --- | --- | --- |
| `make verify` | not run | By the task message and Gate 1, A5: the diff holds no code. The full gate is the CI run after the push |
| `gh pr checks 17` (the spec's "Verify") | red, as expected before the push | `verify` fail, 30m15s; the ten other CI jobs and the two Vercel checks pass. This is still the run of `31465e7` |
| `git diff ee061af..e456078` | ok | Two files: `.github/workflows/ci.yml` (+3 −1) and `docs/log/M12.md` (+18). `git diff --quiet` over `Makefile`, `pyproject.toml`, `uv.lock`, `tests/`, `src/`: no difference |
| Own script: both versions loaded with PyYAML (every scalar as its text), compared by path, with each mapping's keys in order and each list's length | ok | 198 entries on each side, one differs: `jobs / verify / timeout-minutes`, `30` to `60`. So triggers, `concurrency`, every other job and every step are the same |
| `actionlint` 1.7.12 from its image, `--network none`, worktree mounted read-only | ok | On `ci.yml`: 0 errors, exit 0. Scratch copy with `timeout-minutes: sixty`: exit 1, names line 17. Scratch copy with the key `timeout-minute`: exit 1, names line 17. The image was not there before and was removed |
| `gh run view <id> --attempt <n> --json jobs`, and the four `verify` logs, read by an own script | ok | Table below |
| `ruff format --check docs/log/M12.md` | green | |

The times, read again from GitHub:

| Run, attempt | Cloud | Job | Unit | Last integration line | Pace against the green run | Whole job, projected by QA | In the log |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 51372218848, 1 | AWS | 15:43:37 to 16:06:25, 22:48, green | 3780 passed, 4:00 | 1501 passed, 18:01 | 1 | - | 22:48 |
| 51366625310, 1 | Azure | 15:17:29 to 15:43:34, 26:05, cancelled | 3780 passed, 5:57 | 71 % at 15:43:23, no `F` | 1.500 | 33:55 | 33:55 |
| 51451394838, 1 | Azure | 22:17:34 to 22:47:49, 30:15, cancelled | 3780 passed, 5:58 | 84 % at 22:47:44, no `F` | 1.522 | 34:19 | 34:19 |
| 51451394838, 2 | Azure | 22:48:18 to 23:18:33, 30:15, cancelled | 3780 passed, 4:21 | 91 % at 23:18:29, one `F` | 1.529 | 32:48 | 32:47 |

- The arithmetic for 51451394838, attempt 1: the integration tests had run 23:42.7 when the last line was printed; the green run reached the same line after 15:35.0, so the pace is 1.522. The green run needed another 2:43.5 to the end of its job; at that pace 4:08.8. The line stood 30:10.5 after the job's start: 34:19.
- Attempt 2 shows `23:18:02 tests/integration/modules/stats/test_stats_performance.py F [ 88%]`, 29 seconds before the cut. Gate 1, A1, is right: with any limit that attempt would have ended red.
- The workflow's comment ("23 minutes on one runner and a projected 33 to 34 on three others") is borne out: 22:48, and 32:48, 33:55 and 34:19. "One tree" holds for the code: each run checked out a merge into the same `main` (`d01ebd5`), and the three heads differ in four documents.
- The projection assumes that the rest of a run is slowed as much as the part before it. The pace was even over the files that ran, but no slow run has been seen to its end.

## Acceptance coverage

| Acceptance criterion | Test or command that proves it | Fails without the change | Result |
| --- | --- | --- | --- |
| The log holds the measured times of the three runs | The table in `docs/log/M12.md`, compared with the logs above | not applicable: a record | ok |
| The workflow is valid, and every test that ran before still runs | `actionlint`; the YAML comparison; the empty diff over what selects the tests. Before: 3780 unit and 1501 integration in the logs. After: not counted, it follows from the diff until the run shows it | `actionlint`: yes, red on both broken copies | ok |
| After the one push, `verify` ends by itself before the limit, both suites print their summary, no test red but the stats budget test | The CI run after the push | yes: under 30 minutes both attempts of 51451394838 were cut off at 30:15 | open, cannot be known before the push |

## Rule check

| Rule | Result | Note |
| --- | --- | --- |
| Design first: the code follows `docs/architecture.md` and the decision records; a design change has its record | not applicable | No design change |
| Layers: the import contracts hold and none was loosened | ok | `pyproject.toml` untouched |
| Outbound calls only through the provider's client in `integrations/`; one shared HTTP client; explicit timeouts | not applicable | |
| Repeatable writes are idempotent | not applicable | |
| A webhook handler only validates, persists and enqueues | not applicable | |
| Tokens and keys are encrypted at rest; no secret in a log line, a response, an export or an error text | ok | The diff holds run ids, times and counts, no secret |
| Settings come from the environment; no hard-coded URL except a default | not applicable | |
| Tests never reach a real provider | not applicable | |
| Schema changes only through migrations | not applicable | |
| Time-dependent code takes an injected clock or sleep; no real sleep in a test | not applicable | |
| Functions are small and typed; no `Any` in a public signature | not applicable | |
| Documents and diagrams changed with the behaviour | ok | None needed: see "Scope check" |

## Scope check

- Files changed outside the task brief: none.
- Checks weakened (tests deleted, skipped or loosened; lint or type rules relaxed; an import contract loosened): none, as I read the rule. The limit decides only when GitHub gives a job up; it asserts nothing about the code, and the same `make verify` with the same tests and the 85 % threshold still has to pass. What does get looser: a suite that grows slower is now stopped at 60 minutes and not at 30. No document states 30 minutes as a bound on the suite's duration.
- Documents updated with the behaviour: none, and none is needed. Searched for the limit in `README.md`, `CLAUDE.md` and all of `docs/`: Gate 1, A4, holds. `README.md` 953, `docs/operations.md` and `docs/architecture.md` 106 speak of CI without the limit and stay true. `docs/conventions/lessons.md` 37 ("after 26 of the job's 30 minutes") tells what happened on 2026-12-23 and stays true as history; so does the spec's "Context".
- Abstractions, flags or extension points the task did not require: none.
- Domain code in `core/`, or logic copied from another module: none.
- Design and log rules in `docs/conventions/design-rules.md`: not applicable, no code.
- Lessons in `docs/conventions/lessons.md` that the change repeats: none. The comment's numbers name their source, and the source holds them.

## Findings

| # | Severity | File and line | What is wrong | Suggested fix |
| --- | --- | --- | --- | --- |
| - | - | - | none | - |

## What this review does not cover

- That GitHub accepts the file. `actionlint` is not GitHub's own parser.
- That `verify` ends by itself on a slow runner. It rests on the projection until a run passes 30 minutes.
- The counts after the change, and whether the integration files after 91 % pass on Azure on this tree: no run there has reached them.
- The Plan's nine other CI runs, its figure of 1.69 and its counts by cloud were not read again. No test was run.

What the lead reads in the run after the push:

1. All 11 jobs are listed, and `verify` has a conclusion other than `cancelled`; its start, end and the `Cloud:` line at the head of its log.
2. `3780 passed, 1521 deselected` and `1501 passed, 3800 deselected`; with the stats test red, `1 failed, 1500 passed`.
3. Which test is red, from pytest's summary. A red integration test stops `make verify` before `coverage`, so that run prints no coverage total and no `verify: OK`: this is not a second fault.
4. If the job took less than 30 minutes, the run does not show that a slow runner now fits. The closing entry should say which of the two it was.

## Lessons

- When two CI logs are compared by pytest's progress lines, match them line by line and not by file name: a file whose dots wrap has several lines, and a cut-off run holds only the first. My first projection for 51366625310 was half a minute off for this reason.

## For the owner

- The limit of the `verify` job was raised from 30 to 60 minutes in your place, by the lead under the delegation. The cost: a job that hangs is seen after an hour and not after half an hour.
- This does not make pull request #17 green by itself. The stats budget test (M5) is a second cause: it was red in attempt 2 before the cut. If it is red again after the one re-run, the merge waits for M5 and your choice.
- After the merge the same holds on `main`: `scripts/deploy.sh` refuses a commit whose CI has not completed with success, so a deploy may wait about 35 minutes for `verify`, and the stats test can block it.
