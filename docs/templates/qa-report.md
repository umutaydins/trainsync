# QA report: Task <ID>

- Branch:
- Commits reviewed:
- Date:
- Fresh session, without the dev session's transcript: yes | no

## Verdict

PASS | PASS WITH NOTES | FAIL

## Checks

Run by QA on the reviewed commit: `make verify`, and every command under "Verify" of the task spec. One row per command. A command that was not run says why.

| Command | Result | Note |
| --- | --- | --- |
| `make verify` | green, red or not run |  |

## Acceptance coverage

| Acceptance criterion | Test or command that proves it | Fails without the change | Result |
| --- | --- | --- | --- |
|  |  | yes or no | ok or issue |

## Rule check

The rules of `CLAUDE.md`, by their subject.

| Rule | Result | Note |
| --- | --- | --- |
| Design first: the code follows `docs/architecture.md` and the decision records; a design change has its record |  |  |
| Layers: the import contracts hold and none was loosened |  |  |
| Outbound calls only through the provider's client in `integrations/`; one shared HTTP client; explicit timeouts |  |  |
| Repeatable writes are idempotent |  |  |
| A webhook handler only validates, persists and enqueues |  |  |
| Tokens and keys are encrypted at rest; no secret in a log line, a response, an export or an error text |  |  |
| Settings come from the environment; no hard-coded URL except a default |  |  |
| Tests never reach a real provider |  |  |
| Schema changes only through migrations |  |  |
| Time-dependent code takes an injected clock or sleep; no real sleep in a test |  |  |
| Functions are small and typed; no `Any` in a public signature |  |  |
| Documents and diagrams changed with the behaviour |  |  |

Result is one of: ok, issue, not applicable.

## Scope check

- Files changed outside the task brief:
- Checks weakened (tests deleted, skipped or loosened; lint or type rules relaxed; an import contract loosened):
- Documents updated with the behaviour:
- Abstractions, flags or extension points the task did not require:
- Domain code in `core/`, or logic copied from another module:
- Design and log rules in `docs/conventions/design-rules.md` (one owning module per rule, no import upward, per-user scoping tested with two users, fixed event names, no secret or personal data in a log line):
- Lessons in `docs/conventions/lessons.md` that the change repeats:

## Findings

| # | Severity | File and line | What is wrong | Suggested fix |
| --- | --- | --- | --- | --- |
|  | blocker, major or minor |  |  |  |

A blocker or a major finding means FAIL.

## Lessons

What a later task should know and no rule file says yet, one line each. "none" if none.

## For the owner

What to look at by hand: anything QA could not verify, and any judgement call it made.
