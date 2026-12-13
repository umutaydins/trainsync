# 0043 — Program versions: whole snapshots, days by place, revert as a new version

- Status: accepted by the lead under the Hevy delegation (`docs/conventions/agent-workflow.md`, "Owner delegation"); the owner reviews it at the Hevy checkpoint (P9.19)
- Status note (P9.19): since P9.18 the web's program editor keeps each day's weekday and start time on save (A2 of `docs/log/P9.18-brief.md`), so the editor sentence of "Consequences" no longer holds: a save without a change writes no version.
- Date: 2026-12-12

## Context
From Phase 9 on, a program changes not only when the user edits it: the adaptive engine (P9.5)
and the LLM layer (P9.7) apply approved proposals, and P9.17 pushes each new state of the active
program to Hevy as routines. Every change must be visible, explainable and reversible (P9.4). Until P9.4 an edit
(`PUT /v1/training/programs/{id}`) deleted every day and inserted new ones, so a workout lost its
day, the next-day rotation started again and the adherence forgot the workouts done before the
edit; with weekly engine changes, and routines keyed by day, that would happen every week. The
plan of P9.4 (`docs/log/P9.4-brief.md`, Q1 to Q12) has the detail.

## Decision
- **One immutable snapshot per change.** Every change of a program's content (create, edit,
  revert; the engine and the LLM layer later) writes one row of `program_versions`: the whole
  content after the change (`snapshot`, format 1, without ids), its source (`user`, `engine`,
  `llm`), an optional reason and, for a revert, the number it restored. A version is never
  changed; it goes only with its program or its account.
- **The pointer is the counter.** `programs.current_version` is the latest version's number. A
  writer locks the program row first, compares the new content with the current one, writes
  nothing when they are equal, else `current_version + 1`. A writer of several programs (an
  activation) locks them in id order before it writes, so it cannot deadlock with an edit of the
  same user through the version row of ADR 0038.
- **A day is its place.** A new version updates the days in place, adds days at the end and
  removes the days past the end. Workouts keep their day, and so do the next-day rotation, the
  adherence and P9.17's routines; a removed day's workouts lose the link, as before.
- **Revert is a new version.** It applies an old snapshot as the next version; the history only
  grows.
- **A workout keeps its version.** `workouts.program_version_id` is the version current when the
  workout started; a later change never moves it. Free, imported and earlier workouts have none.
- **A typed diff.** Two snapshots compare into a typed list of sixteen kinds; the exercises of a
  day are paired by exercise id and occurrence, the unpaired ones as swaps in order of place, the
  rest as additions and removals. P9.5 and P9.7 use the same vocabulary for their proposals.

## Alternatives considered
- A log of changes instead of snapshots: a revert and a diff over a span would replay it.
- A revert that moves the pointer back: the current version would not be the latest, and the
  history would hide what was in force when.
- New day ids for every version: the rotation, the adherence and the routines would lose their day.
- Day ids in the request: the web sends none, so a web edit would still replace every day.
- A pointer with a foreign key to the version row: a cycle of keys between the two tables.
- One lock per user for every program writer: a wider lock than the rows a writer changes.

## Consequences
- An edit through the API that reorders days moves their content, not the rows: a past workout of
  a place shows the place's new name, as a renamed day's workouts did before.
- Every save of the web's program editor writes a version when the content differs; the editor
  dropping a day's weekday and start time on save (found in planning P9.4) therefore shows as a
  change, until a frontend task fixes it.
- P9.5, P9.7 and P9.17 build on the snapshot's format 1; a later format is a new number.
