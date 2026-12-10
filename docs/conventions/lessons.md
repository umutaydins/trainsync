# Lessons

Short rules that came out of something going wrong, or nearly wrong. Every dev, QA and technical-writer session
reads this file at its start, after `CLAUDE.md`. The rule is all an agent needs; the place named at the end of a
lesson has the story.

How this file is kept (`docs/conventions/agent-workflow.md`, "Lessons"):

- An agent that learns something a later task should know writes it on the `Lesson:` line of its log entry, or in
  the "Lessons" section of the QA report. It does not edit this file.
- The lead reads those lines when a task closes and adds what is worth keeping here.
- One lesson is one or two lines: the rule first, then where it comes from.
- A lesson leaves this file when a check in `make verify` or a rule in `CLAUDE.md` enforces it. At most forty stay.

A lesson marked (be-shop) was learned in the owner's be-shop repository and carried over on 2026-12-08 with the
agent workflow. Its story is not in this repository. Only lessons that fit this code base were carried over.

## Every task

- Say what exists and what is only planned. A document that describes a target as if it were built makes the next agent build on nothing. (be-shop)
- Start your log entry at the beginning of a run, before any other work, and keep it current after each step and each red run. A run that was cut off and had written nothing left nothing to resume from: once by the usage limit (be-shop), and twice in P9.12, once for an unknown reason and once by a network error.
- Read `CLAUDE.md` from disk at the start of a run. The copy a session is given can be older than the file. (be-shop)
- Check `docker version` before the first step of a run that needs Docker: the integration and fault tests start containers, and so do `make compose-smoke` and `make prod-check`. A run found Docker stopped only after it had started. (be-shop)
- Change a local file with the file tools or a script, never through a tool that publishes, and put nothing outside the repository. Stage files by name, never with a pattern. A dev run changed a draft through a tool that published it. (be-shop)
- This repository is public. A brief, a log entry, a QA report or a test fixture never holds a real key, a real e-mail address or the owner's own training data. (`docs/log/README.md`)
- A dev agent that a usage limit stops is resumed with a message, not started again: its work is saved. Tell it to read `git status` and its own log entry first, and to run again any command that was cut off. (P9.11)
- The trailer of a commit names the model that wrote it. A dev agent's commits carry the agent's own model, which is not the lead's. (P9.11)

## Tests

- Run every new test red once, and say so in the log. Two tests passed while protecting nothing. Make the throwaway edit on a copy of the file, restore it, and check `git status` afterwards. (be-shop)
- A red run that fails by a timeout or an earlier error proves nothing about the assertions after that point. (be-shop) When an earlier assertion catches every plausible edit, prove the later one by pairing the code edit with taking the earlier assertion out of a throwaway copy of the test. (P9.12, qa)
- When a test checks which of two values the code uses, give the two different values. A test that used one ID in two places stayed green when the code read the wrong one. For data that belongs to a user this means two users (ADR 0035). (be-shop)
- Give every entry point a test that makes it refuse. A test that only shows a call passing also passes when the call does nothing. (be-shop)
- A pytest path or marker that matches nothing is ignored without a word. After you add or move a test folder, state the test count before and after. (be-shop)
- An exception shows more than its text: pytest prints its chained cause and the arguments of the frame that raised. Run the failing test and read the report before you write that an error does not hold a key. (be-shop)
- Do not add a test that asserts a wall-clock budget; time-dependent code takes an injected clock (`CLAUDE.md`). The `verify` job of pull request #13 failed on one latency test, 116 ms against a 100 ms budget, while every other job was green. Whether that was timing noise on the runner was not checked. (seen on 2026-12-08)
- Give every case of a parametrized test its own red edit, and read which cases went red. A run that was red overall left one case green, and only the list of failed cases showed it. (P9.11, dev) An edit that moves a case out of the list it is drawn from proves the list and not the case: choose an edit that keeps the case in its list. (P9.12, qa)
- A red-run edit keeps the code running. An edit that crashes it (a `TypeError` on `None`) fails every test of the file and proves none of their assertions. (P9.11, qa)
- Some tests read the source text and decide where code may live, such as the httpx allowlist in `tests/unit/integrations/strava/test_strava_client.py`. Search `tests/` for `read_text` and `rglob` before a plan adds a package or an import across integrations. (P9.11, dev)
- A test that walks the API document can filter what it walks. The isolation test skips every path without a path parameter, so a route under `/v1/me/` needs assertions of its own. Read the filter before a plan relies on the walk. (P9.12, dev)
- `test_models_match_migrations` does not compare check constraints or server defaults. For those, compare the output of `alembic upgrade <previous>:<revision> --sql` with the models' `CreateTable`. (P9.12, dev)
- Two ORM models without a `relationship()` are flushed in no fixed order. A test helper that adds a row and a row that references it needs a flush between the two. (P9.12, dev)

## Tooling

- The unit suite cannot be green when it runs natively on Windows. `zoneinfo` has no time-zone data there, so collection stops at `tests/integration/modules/checkin/test_checkins.py` with `ZoneInfoNotFoundError`, also when only the unit tests are selected. With the data added for the run (`uv run --with tzdata pytest ...`) 1285 tests pass and 75 fail: 73 in `tests/unit/scripts/`, which run the shell scripts against stub commands and need a POSIX system, one in `tests/unit/core/test_settings.py`, which picks up the developer's own `.env`, and one in `tests/unit/integrations/strava/test_strava_client.py`, which reads source files in the platform's default encoding. A native run on Windows is good for one test file while you work, never for "verify is green". (baseline runs of 2026-12-08 and 2026-12-09, on the commit before any Hevy code) Since P9.12 the same holds for a test that starts an arq worker in burst mode: `arq.Worker.close()` sends `SIGUSR1`, which Windows lacks, so only a Linux run decides such a test, also for its red run. (P9.12, dev)
- On the owner's Windows machine "verify is green" means `make verify-linux` (P9.11): the checks run in a Linux container, as CI runs them. One existing test sits on its wall-clock budget there and is not a finding against a task: `tests/integration/modules/stats/test_stats_performance.py::test_three_years_summarise_within_budget` (300 ms). Run alone on 2026-12-09 it failed in 4 of 8 runs on the tree before P9.11 (301 to 317 ms) and in 2 of 4 after it (304 to 308 ms). If it is the only red test, write its timings into the log and go on; do not change the test or its budget, and do not run it again until it passes. Any other red test is the task's to explain. (`docs/log/P9.11-brief.md`, E2)
- Shell scripts run inside Linux containers and under bash; a CR at a line end breaks them. `.gitattributes` forces LF since 2026-12-08, but a file checked out before that date keeps CRLF on a Windows working copy until it is checked out again: `git ls-files --eol` shows which. (be-shop, and this repository on 2026-12-08)
- On Windows, Python's `Path.write_text` writes CRLF. Write a file from a script with `newline="\n"` or by bytes. (be-shop)
- On Windows `scripts/export_openapi.py` needs `uv run --with tzdata`, as pytest does. Its `--check` reads with universal newlines and stays green on a CRLF file: check `git ls-files --eol docs/openapi.json` after every export. (P9.12, dev)
- On the owner's machine run the smoke test as `COMPOSE_FILE=docker-compose.yml make compose-smoke`. A local `docker-compose.override.yml`, excluded from git, points the stack at the real Strava; Compose merges it by itself and the smoke test stops at its OAuth step. Never touch that file. (baseline of 2026-12-09, `docs/log/P9.11-brief.md`, E4)
- One run at a time on a Compose project, and a background run has ended when its own end is reported, not when a log shows a line that looks final. Two smoke runs overlapped on 2026-12-09 and both failed on each other's container names. (`docs/log/P9.11-brief.md`, E4) Before a smoke run, check with `docker ps` that host ports 3000, 8000, 8001, 8002, 9100 and 9101 are free. Containers of the owner's local stack (project `trainsync`) come back with Docker Desktop and hold 8001; only the owner stops them. (P9.12)
- `make web-verify` needs `pnpm`, in the version that `web/package.json` pins. It was not installed on the owner's Windows machine on 2026-12-08: check `pnpm --version` before a web run, and report it instead of installing a tool on your own.
- A backend task that changes the API regenerates `web/src/lib/api-types.ts` without `pnpm` on the machine: in a Node 22 container, on a copy, with the locked dependencies, and the one file is copied back. `S=$(mktemp -d)`; `git archive HEAD web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml | tar -x -C "$S"`; `mkdir -p "$S/docs" "$S/web/src/lib" && cp docs/openapi.json "$S/docs/"`; `MSYS_NO_PATHCONV=1 docker run --rm -e COREPACK_ENABLE_DOWNLOAD_PROMPT=0 -e CI=1 -v "$(cd "$S" && pwd -W):/w" -v trainsync-pnpm-store:/pnpm-store -w /w/web node:22-alpine sh -c 'corepack enable && pnpm config set store-dir /pnpm-store && pnpm install --frozen-lockfile --ignore-scripts && pnpm gen:api'`; `cp "$S/web/src/lib/api-types.ts" web/src/lib/api-types.ts`. On 2026-12-09 this gave the committed file byte for byte. (`docs/log/P9.12-brief.md`, E5)
- To tell a slowdown from noise, export the tree before and after the task (`git archive`), run the one test alone on each in turn, several times, and give the counts. A few runs cannot tell 15 ms apart on a test that sits on its budget. (P9.11, lead and qa)
- `make verify-linux` copies the tree once, at its start. Work on the host while it runs loads the machine and can push a wall-clock test over its budget. (P9.11, qa) A red run in that image needs the network even when the dependencies are cached: `uv run` builds the project again after a source edit and fetches its build backend from PyPI. (P9.12, qa)
- Under Git Bash `make shellcheck` needs `MSYS_NO_PATHCONV=1` in front; without it the path of the container's working directory is rewritten. (P9.11, dev)

## Design and documents

- When a task changes a setting, search `docs/decisions/`, `README.md`, the `.env*.example` files and `docs/operations.md` for the rows that quote it, and name them in the plan. A decision record that still quoted the old paths was found after the task had closed. (be-shop)
- Review contracts before code: the migration, the API shape, the setting. The expensive mistakes were caught at that step. (be-shop)
- A structural choice gets a decision record, with its rejected alternatives, before the first task builds on it. One that had none cost a re-plan after 24 pull requests. (be-shop)
- Render a diagram before the commit. A long left-to-right chain and a dense picture with many labelled arrows both came out unreadable. Draw chains top to bottom, and split a dense picture. (be-shop) This repository has no renderer: keep a diagram edit small and in the syntax of the lines next to it, and write "diagrams not rendered" in the log entry, so that the owner looks at them. (`docs/log/P9.11-brief.md`, A8)
- A fact that comes from research is cited by its file in `docs/research/`, in the brief and in a code comment alike, and that file is committed no later than what cites it. (P9.11, qa findings 1 and 2)
- Where a provider's document and public reports disagree about the form of an answer, read both forms. A create that the provider cannot undo must never fail on the form of its answer: the caller would create it again. (P9.11, A11)
- arq refuses a job id while that job's result is kept (`keep_result`, 3600 s in `WorkerSettings`), not only while the job is queued or running. A job that may be needed again soon after it ended needs `keep_result=0` or another id. (P9.12, dev)
