# Design rules

How to write code in this repository. `CLAUDE.md` holds the binding rules; this file says how to apply them day to day. It was copied on 2026-12-08 from the owner's be-shop repository and fitted to this code base: the rules on simplicity are the same, the rules on modules follow the layers of ADR 0033, and the rules on logs follow the structlog set-up in `src/trainsync/core/logging.py`.

## Simplicity

- Write the simplest code that solves the current task. No new abstraction, interface, configuration flag or extension point unless the task requires it.
- Before writing a helper, search the code base for an existing one and reuse it.
- Business rules, validation and calculations live in exactly one place. If the rule is needed elsewhere, call it; never copy it.
- Similar-looking code is not duplication. Do not extract a shared abstraction until there are three real usages with the same reason to change.
- Tests may repeat setup. Each test must be readable on its own.
- If simplicity and deduplication conflict, choose simplicity and say so in the task log.

## Modules

A module is one package under `src/trainsync/modules/`, one per domain. An integration is an outbound client under `src/trainsync/integrations/`. A service is something that runs as its own process: the API, the worker, the bot, the gateway. Do not call a module a service.

- The layers, and the order of the modules inside their layer, are the contracts under `[tool.importlinter]` in `pyproject.toml` (ADR 0033). `make lint` checks them. An import that a contract does not allow is a design change: stop and ask. Never add to `ignore_imports` to get green.
- A business rule has exactly one owning module. Another module calls the owner, downward in the order of the contract; it never reimplements the rule.
- Tables are the one thing shared in every direction: any module may import another module's `models.py`. Nothing else of a module above it.
- A module that needs work done by a module above it enqueues that module's worker job by its name. It never imports upward.
- `integrations/` holds outbound clients only and never imports `modules/`. Every call to a provider goes through that provider's client there, on the process's one shared `httpx.AsyncClient`, with explicit timeouts.
- `core/` is for technical concerns only: settings, database, logging, metrics, crypto, clock, errors, job queue, HTTP client. Do not add domain code to it.
- Entrypoints are thin composition roots. They wire modules together and hold no business rule.
- Every row that belongs to a user carries that user's id, and every read and write is scoped to the caller's user (ADR 0035). A test of that scoping uses two users.
- A write that can be repeated is idempotent by a unique key: an upsert, a webhook event, a sync checkpoint. Its test runs it twice.
- Do not propose a new module, service, queue or resilience pattern (retry, circuit breaker, budget) unless the task explicitly requires it. The patterns already decided are in `docs/architecture.md` and `docs/decisions/`.
- A change to the API is exported to `docs/openapi.json` and regenerated into the web app's types in the same commit (`docs/conventions/git-workflow.md`, "Generated files").

## Logs

Code logs through structlog, set up once per process by `configure_logging` in `src/trainsync/core/logging.py`: one JSON object per line outside `ENV=dev`. A module gets its logger with `get_logger(__name__)`.

These rules bind every log line written from 2026-12-08 on. The lines written before that date were not checked against them; a task that touches one brings it in line.

Form:

- The event name is a fixed text in snake_case, a constant in the code: `circuit_opened`. It is never built from a value, so equal lines can be counted.
- Every value goes into a field of its own, never into the event name: `user_id`, `activity_id`, `status`, `attempt`, `endpoint`. Names are snake_case, and one name means one thing across all modules: look for the name in use before you add one.
- Say which row or which event by its ID, in a field of its own.
- A request's lines carry `request_id`, which the API middleware binds for the whole request. Code inside a request does not pass it.

Levels:

- `debug`: detail for a developer, off outside a developer's machine. Nothing that is needed to follow a request.
- `info`: something happened that the operator may want to follow: a process started or stopped, a request ended, a job changed its state, a sync finished.
- `warning`: something went wrong and the system dealt with it; one such line needs nobody. A retryable provider error with the next attempt planned, a rate limit reached, a circuit that opened, a webhook or a token refused.
- `error`: a failure that a person must look at. An error no code expected, answered with 500; a permanent provider error; a job that gave up.
- `critical`: the process cannot go on, such as a missing setting or an unreachable database at start.
- Log a failure once, at the place that deals with it: where the request is answered, the job is put back or given up, or the process ends. A layer that only passes an error on does not log it.
- What a caller did wrong is not a failure of the system. A refused request (404, 409, 422) is an `info` line with its status code, not a `warning` and not an `error`.

What a log line never holds:

- a secret: a password, a token, an API key, a session id, a signature, a connection address that holds a password. The redaction in `core/logging.py` replaces the values of keys that look sensitive; it is a second line of defence, not a permission.
- personal data of a user: a name, an e-mail address, the text of a chat message.
- the body of a request, of a provider's answer or of a webhook, the arguments of a job beyond its IDs, file bytes.
- a value taken from a message as text.

A log line holds IDs, types, counts, durations, status codes and names that the code itself defines. The same goes for the text of an exception this code raises, since that text can be logged. A log line that a task's acceptance criteria ask for is behaviour: a test checks its level, its event name and each field by name, not a substring of a text.
