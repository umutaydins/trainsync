# 0041 — Editing a Hevy workout from trainsync

- Status: proposed (drafted by the lead on 2026-12-10; waits for the owner's decision; nothing is
  built on it)
- Date: 2026-12-10

## Context
On 2026-12-10 the owner said what the Hevy integration should let trainsync do: check trainings,
edit trainings, track training, check the volume, create a new training program, "and other
useful things".

Most of that is what ADR 0040 and the tasks P9.13 to P9.19 already build:

| The owner's wish | Where it is |
| --- | --- |
| check and track trainings | P9.14 (import and incremental sync), P9.15 (webhook, summary in Telegram), P9.18 (the web pages) |
| check the volume | the statistics, records and suggestions read imported workouts like logged ones (P9.14, ADR 0040 "Raw plus projection") |
| create a new training program | P9.17: the active program becomes Hevy routines with rep ranges and suggested weights |

One wish is against a decision in force. ADR 0040 says under "Read-only" that a Hevy workout
cannot be changed through `/v1/training` (409) and that Hevy stays the logger, and it lists
"Editing Hevy workouts from trainsync (`PUT /v1/workouts/{id}`)" among the rejected alternatives,
"conflict handling for little gain". P9.14 builds that 409.

What is known about the write: Hevy's API has `PUT /v1/workouts/{workoutId}` (ADR 0040) and no
delete. That the `PUT` takes a whole workout and replaces it is the lead's reading of a `PUT`
and was not checked against Hevy's document for this draft; the task's plan checks it first.
trainsync stores what Hevy sent in `hevy_workouts.raw` (from P9.14 on; not built yet) and
projects only weight × reps sets; set types, duration and distance sets, notes and supersets live
only in `raw`. Hevy's developer terms rule out a continuous sync that is the core of a replacement
strength logger (ADR 0040, "Terms risk").

## Decision
Not taken. The lead recommends option B, as a task after P9.18 and before the Hevy gate (P9.19),
and only on the owner's yes:

- A. Stay read-only, as ADR 0040 says. A workout is edited in the Hevy app and the next sync
  mirrors it (within `HEVY_SYNC_INTERVAL_MINUTES`).
- B. Write-through. An edit made in trainsync is applied to the stored `raw` workout, sent to
  Hevy with `PUT /v1/workouts/{id}`, and the answer is imported like any other update. trainsync
  never keeps an edit that Hevy does not have, so there is nothing to merge. Only the fields the
  edit form shows change (weight, reps, a set added or removed); every other field goes back as
  Hevy sent it.
- C. Edit locally and keep the difference from Hevy.

## Alternatives considered
- A — the least work and no write to the owner's log, but the owner asked for editing.
- C — two versions of one workout, and the next sync from Hevy either loses the edit or needs
  merge rules. Rejected.
- Building B from the projection instead of `raw` — the `PUT` replaces the whole workout, so
  everything the projection does not hold (set types, notes, supersets, duration sets) would be
  deleted in the owner's Hevy log.

## Consequences
If B is chosen:
- A new write path with the user's key to the user's real training log. A wrong body loses data
  that the API cannot restore, so the task needs a round trip test (`raw` → body → `raw`
  unchanged when nothing was edited), `fake_hevy` must implement the `PUT`, and an owner check on
  the real account comes before the feature is switched on.
- It leans further into the terms risk of ADR 0040 than reading does. The owner accepts or
  declines that again.
- P9.14's 409 for Hevy workouts becomes a write to Hevy for the fields named above; the web
  screen of P9.18 gains the edit. ADR 0040 "Read-only" is replaced by this record.
- One more task in Phase 9, with its own brief and QA; the Hevy checkpoint moves by that task.

If A stays: nothing changes, and this record is closed as rejected.
