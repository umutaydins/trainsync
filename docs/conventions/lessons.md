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
- Write your log entry before your last round of checks, and note each red run in it as you go. A run that was cut off by the usage limit and had written nothing left nothing to resume from. (be-shop)
- Read `CLAUDE.md` from disk at the start of a run. The copy a session is given can be older than the file. (be-shop)
- Check `docker version` before the first step of a run that needs Docker: the integration and fault tests start containers, and so do `make compose-smoke` and `make prod-check`. A run found Docker stopped only after it had started. (be-shop)
- Change a local file with the file tools or a script, never through a tool that publishes, and put nothing outside the repository. Stage files by name, never with a pattern. A dev run changed a draft through a tool that published it. (be-shop)
- This repository is public. A brief, a log entry, a QA report or a test fixture never holds a real key, a real e-mail address or the owner's own training data. (`docs/log/README.md`)

## Tests

- Run every new test red once, and say so in the log. Two tests passed while protecting nothing. Make the throwaway edit on a copy of the file, restore it, and check `git status` afterwards. (be-shop)
- A red run that fails by a timeout or an earlier error proves nothing about the assertions after that point. (be-shop)
- When a test checks which of two values the code uses, give the two different values. A test that used one ID in two places stayed green when the code read the wrong one. For data that belongs to a user this means two users (ADR 0035). (be-shop)
- Give every entry point a test that makes it refuse. A test that only shows a call passing also passes when the call does nothing. (be-shop)
- A pytest path or marker that matches nothing is ignored without a word. After you add or move a test folder, state the test count before and after. (be-shop)
- An exception shows more than its text: pytest prints its chained cause and the arguments of the frame that raised. Run the failing test and read the report before you write that an error does not hold a key. (be-shop)
- Do not add a test that asserts a wall-clock budget; time-dependent code takes an injected clock (`CLAUDE.md`). The `verify` job of pull request #13 failed on one latency test, 116 ms against a 100 ms budget, while every other job was green. Whether that was timing noise on the runner was not checked. (seen on 2026-12-08)

## Tooling

- On the owner's Windows machine `zoneinfo` has no time-zone data: collecting `tests/integration/modules/checkin/test_checkins.py` stops with `ZoneInfoNotFoundError`, also when only the unit tests are selected, because collection imports every test module. (baseline run of 2026-12-08)
- Shell scripts run inside Linux containers and under bash; a CR at a line end breaks them. `.gitattributes` forces LF since 2026-12-08, but a file checked out before that date keeps CRLF on a Windows working copy until it is checked out again: `git ls-files --eol` shows which. (be-shop, and this repository on 2026-12-08)
- On Windows, Python's `Path.write_text` writes CRLF. Write a file from a script with `newline="\n"` or by bytes. (be-shop)
- `make web-verify` needs `pnpm`, in the version that `web/package.json` pins. It was not installed on the owner's Windows machine on 2026-12-08: check `pnpm --version` before a web run, and report it instead of installing a tool on your own.

## Design and documents

- When a task changes a setting, search `docs/decisions/`, `README.md`, the `.env*.example` files and `docs/operations.md` for the rows that quote it, and name them in the plan. A decision record that still quoted the old paths was found after the task had closed. (be-shop)
- Review contracts before code: the migration, the API shape, the setting. The expensive mistakes were caught at that step. (be-shop)
- A structural choice gets a decision record, with its rejected alternatives, before the first task builds on it. One that had none cost a re-plan after 24 pull requests. (be-shop)
- Render a diagram before the commit. A long left-to-right chain and a dense picture with many labelled arrows both came out unreadable. Draw chains top to bottom, and split a dense picture. (be-shop)
