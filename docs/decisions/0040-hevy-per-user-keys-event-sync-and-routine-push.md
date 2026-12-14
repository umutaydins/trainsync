# 0040 — Hevy as a per-user strength source: personal keys, event sync, raw plus projection, routine push

- Status: accepted
- Date: 2026-12-08
- Checked against the code at the Hevy gate (P9.19, 2026-12-13): "Built differently" and "Open
  points" at the end.

## Context
The owner logs gym sessions in the Hevy app, not in trainsync's own logger, so the strength
statistics, the progression suggestions and the adaptive engine (P9.5) see nothing of them. Hevy
has a public API (`https://api.hevyapp.com/v1`; OpenAPI document at
`https://developers.hevy.com/openapi.json`, pages `/authentication` and `/rate-limits`, read on
2026-12-08):

- **Auth**: a personal API key in the `api-key` header (needs Hevy Pro), or an OAuth app (bearer
  tokens; works for 10 accounts until Hevy has reviewed it).
- **Data**: workouts (10 per page); a feed of workout events since a timestamp (`updated` with the
  whole workout, `deleted` with the id, newest first); routines and routine folders (read, create,
  update, no delete); exercise templates (100 per page); body measurements (one entry per date).
- **Webhook** (per key, set up by the user on Hevy's site): `POST {"workoutId": …}` when a new
  workout is saved, with an `Authorization` header value the user chooses and no user id. It must
  be answered with `200` within 5 s, is retried after 1, 5 and 15 minutes, and Hevy removes the
  webhook after the last failure. Edits and deletes do not fire it.
- **Limits**: 1,000 requests per 5 minutes per IP address (one address for the whole deployment),
  `429` with an empty body and no `Retry-After`; per Hevy account 40 routine creates and 20
  routine updates per 5 minutes.

Decided by the owner on 2026-12-08: every user may connect with their own key, programs are also
sent to Hevy as routines, and the work is part of Phase 9.

## Decision
- **Connection**: one personal API key per user. `PUT /v1/me/hevy` checks it with
  `GET /v1/user/info`, then stores it encrypted (`TokenCipher`) in `hevy_api_keys`, a secret table
  that is never exported or logged; `hevy_connections` holds the rest (Hevy user id, status, sync
  state). A Hevy account connected by another user is refused (409). `HEVY_ENABLED=false`
  (the default) turns the whole integration off.
- **Layout**: `integrations/hevy/` is the only code that calls Hevy. `modules/hevy/` sits beside
  `sync` in the layer above `training`. Lower modules never import it: a program change or an
  upserted activity enqueues its jobs by name, as `sync` does for notifications.
- **Shared retry and breaker** (decided on 2026-12-09, while planning P9.11): the retry policy
  and the circuit breaker class move from `integrations/strava/` to `integrations/resilience/`,
  and both clients use them. The Strava files keep their names and re-export, so no import
  outside `integrations/strava/` changes, and the Strava breaker keeps its errors, its gauge,
  its log events and its Redis keys (`breaker:{process}`). The Hevy client has its own
  instance, published under `hevy:breaker:{process}`, so the Strava status and the stack alert
  never read it. A read (`GET`) and an update (`PUT`) are retried on network errors, timeouts
  and 5xx. A create (`POST`) is retried only when the request was never sent (connect error,
  connect timeout, pool timeout): Hevy has no delete, so a create that is sent twice leaves a
  duplicate that cannot be removed through the API.
- **Sync by events**: the first import and the incremental sync both read
  `GET /v1/workouts/events`. The first import pages from the epoch with a stored page cursor and
  stops after `HEVY_BACKFILL_PAGES_PER_JOB` pages to re-enqueue itself (fair scheduling, ADR
  0037); the incremental sync runs every `HEVY_SYNC_INTERVAL_MINUTES` from the last sync minus an
  overlap, at a minute offset per user. The webhook only makes a new workout arrive sooner.
- **Raw plus projection**: `hevy_workouts.raw` keeps what Hevy sent. A pure function projects it
  into `workouts` (`source='hevy'`) and `workout_sets` through the user's exercise links, with
  deterministic ids (`uuid5` of workout id, exercise index, set index), so every apply is an
  upsert. Sets that are not weight × reps (duration, distance), are out of range or belong to an
  untracked exercise are not projected and are counted by reason. A changed link or rule is a
  re-projection from `raw`, without a call to Hevy.
- **Set times**: Hevy has no time per set. Sets get `completed_at` spaced evenly between the
  workout's start and end in workout order, because records and "last performance" need an order.
- **Read-only**: a Hevy workout cannot be changed through `/v1/training` (409). Hevy stays the
  logger for those sessions.
- **Exercise links**: `hevy_exercise_links` maps a Hevy template to a trainsync exercise per
  user: a committed map for the built-in library, an auto-created custom exercise otherwise, and
  the user can re-link.
- **Exercise links, in detail** (decided on 2026-12-10, while planning P9.13, by the lead under
  the Hevy delegation of `docs/conventions/agent-workflow.md`; the owner reviews it at the Hevy
  checkpoint): the template sync writes a link for every template in the user's list, but it
  creates a trainsync exercise at once only for a template the user made (`is_custom`). A
  built-in template outside the map gets a link with the origin `pending`, and its exercise is
  created when a workout first uses the template (P9.14). A template whose muscle group has no
  counterpart is `untracked`. Hevy's library has 451 built-in templates and the map covers 65,
  so creating every exercise at connect would put 312 exercises the user never logged into
  each list of exercises. `hevy_exercise_links`, like `hevy_api_keys`, references
  `hevy_connections (user_id)` with cascade, not `users` as ADR 0035 words it: a row of these
  tables cannot outlive its connection, and the purge reaches it through `users →
  hevy_connections`. For that reason the link's key to `exercises` is checked at commit
  (`DEFERRABLE INITIALLY DEFERRED`, still without an action): the purge is one `DELETE FROM
  users`, PostgreSQL removes the user's exercises at the first cascade level and the links only
  at the second, and a key checked with the statement would refuse the delete while the links
  are still there. A linked exercise still cannot be deleted on its own. A later table that
  hangs on `hevy_connections` and points at another table of the user needs the same.
- **Workout import, in detail** (decided on 2026-12-10, while planning P9.14, by the lead under
  the Hevy delegation; the owner reviews it at the Hevy checkpoint): `hevy_workouts` hangs on
  `hevy_connections` like the links, and its key to `workouts` is a cascade, so it needs no
  deferral. Every Hevy workout gets a `workouts` row, also when none of its sets can be
  projected (a cardio session): the history shows it with its skip counts, and it counts as a
  session. A set that is not projected is counted under one of seven fixed reasons (`no_link`,
  `unknown_type`, `not_projected_type`, `no_reps`, `reps_out_of_range`, `weight_out_of_range`,
  `untracked`), and it keeps its slot in the spacing of `completed_at`, so a later re-link
  moves no other set. The projection reads the type names Hevy's document gives and the ones
  its API really sends (`docs/research/hevy-real-api-observations.md`). The events of one read
  are applied oldest first, so an edit followed by a delete ends deleted. A set whose template
  has no link yet is repaired by the template sync, which queues a re-projection once the link
  exists. The downgrade of the migration deletes the imported workouts and resets the import
  state: Hevy can give them back, and the older code could not tell them from workouts logged
  here.
- **One user's Hevy writers take turns** (decided on 2026-12-10, found while implementing P9.14,
  by the lead under the Hevy delegation; the owner reviews it at the Hevy checkpoint): every
  transaction that writes a user's exercise links, Hevy workouts, their sets or an exercise made
  for a link first takes the user's row of `hevy_connections` `FOR NO KEY UPDATE` and holds it to
  its end: the apply of an event, the re-projection, the template sync's write and the re-link.
  The `workouts` row comes second. The first rule, the connection `FOR SHARE` and the workout
  second, let two writers of one user run side by side, and the first import and the re-projection
  that the template sync queues deadlocked in half the runs of one worker test. Both insert the
  exercise of the same `pending` template: one holds the user's row of `user_data_versions`, which
  the trigger of ADR 0038 updates on the first write and holds to the commit, and waits for the
  other's uncommitted exercise; the other waits for that version row. PostgreSQL ended the
  re-projection, and arq does not try a job again after such an error, so its sets stayed
  unrepaired. `FOR NO KEY UPDATE` is the weakest row lock that conflicts with itself; a disconnect
  waits for it too, and the foreign-key checks of other transactions do not. A writer of another
  user never waits. Not chosen: trying the deadlocked job again (the error would come at nearly
  every connect), and queuing the re-projection only after the import (a sync beside a
  re-projection after a re-link would still meet it).
- **Webhook**: `POST /webhooks/hevy` finds the user by the SHA-256 of the presented
  `Authorization` value (a per-user secret trainsync issues), stores the event in
  `webhook_events` (new column `source`) and enqueues; the existing retry and dead-letter cron
  (ADR 0008) covers it.
  Decided on 2026-12-11 while planning P9.15, by the lead under the Hevy delegation: `sync` keeps
  the claim, the status, the metric and the retries of every event, and hands a Hevy event to a
  handler that the worker's composition root injects (`SourceHandler`, a `Protocol` in plain
  types), so `sync` and `hevy` import neither each other; the Hevy intake runs its own
  one-statement insert into the shared table.
- **One session once**: a Hevy workout is linked to a Strava strength activity that starts within
  a few minutes of it (`workouts.strava_activity_id`), and the consistency statistics leave out
  activities a workout links to.
- **Budget**: one Redis fixed window (`HEVY_REQUESTS_PER_5MIN`, default 600 of Hevy's 1,000) for
  all users, two priorities as in ADR 0004; a `429` closes the window for everyone until it ends.
- **Routine push** (opt-in per user): the active program becomes one Hevy folder with one routine
  per program day, each set with its rep range and the weight the progression suggests. trainsync
  wins over edits made in Hevy; a payload hash skips unchanged routines. A workout started from
  such a routine gets its `program_day_id` back through Hevy's `routine_id`.
  Decided on 2026-12-12 while planning P9.17, by the lead under the Hevy delegation. The mapping
  is `hevy_routines`, one row per day of the active program, hanging on the connection and on the
  day (both cascades); a day keeps its routine through every program version (ADR 0043); rows of
  days outside the active program go, their routines stay in Hevy, and `GET /v1/me/hevy` reports
  them as `routines_created` less the mapped rows. Every create is made once: the rows exist
  before any call, a create's marker (`create_sent_at`) commits before the call and its id right
  after it, and a later run that finds a marker takes the folder or routine from Hevy's list
  before it creates again; a custom template is looked up by title among the user's unlinked
  custom templates first; a create is never retried. Hevy's per-account limits (40 routine
  creates, 20 updates, 20 folder creates per 5 minutes) are paced as sliding logs on the
  connection, checked under its lock before each write; over a limit the job waits by arq `Retry`.
  A routine is written only when the SHA-256 of its day changed (the canonical payload, and the
  template each exercise it leaves out would be created with), so an edit made in Hevy lasts until
  trainsync's next change; a payload or a custom template Hevy refused is not sent again until the
  day changes. Triggers are enqueued by job name (`hevy-push:{user_id}`): an activation, a version of
  the active program, a finished workout, a Hevy run that wrote workouts, switching push on, a new
  key and a daily run; a run that saw the user's data version move runs again. The back-link sets
  a Hevy workout's day and version once; since a Hevy workout can now have a day, every
  transaction that writes a user's Hevy workouts takes the user's program rows `FOR KEY SHARE` in
  id order between the connection and the first workout row, and program writers take theirs `FOR
  UPDATE` first, so the two take turns (a deadlock through the version row of ADR 0038 was shown
  otherwise). A link the push writes for a template it created has the origin `pushed`. Unchecked
  on the real API: whether a routine created a moment ago is in the list at once, whether routines
  and folders carry `created_at`, Hevy's answer at its per-account limits, and `reps_only` for a
  created bodyweight template; owner checks 50 and 51 ("Open points").
- **Body measurements**: read only, `source='hevy'`, used in the trend only on days without a
  row from another source.
  Decided on 2026-12-12 while planning P9.16, by the lead under the Hevy delegation: the body read
  is one job per user (`hevy-body:{user_id}`), at low priority, and a writer of the user's rows
  that takes its turn by `lock_live` first. It reads every page until one read has finished
  (`hevy_connections.body_synced_at`); later runs check the order of page 1 and read the newest
  `HEVY_BODY_PAGES` pages only while the dates fall strictly, else every page. Hevy rows that a
  run's read no longer holds are removed, within what it read (after a newest read only when
  the dates fall strictly over every entry read, P9.17); a deletion at Hevy during a read
  can hide a neighbour until a later read. Unchecked on the real API (the owner's account holds no
  body measurement): the list's order, whether the app deletes an entry, and that `weight_kg` and
  `lean_mass_kg` are kilograms; owner check 52 ("Open points").
- **Leaving**: `DELETE /v1/me/hevy` deletes the key at once and a job deletes every Hevy-sourced
  row of the user (as Strava in ADR 0037). Routines already sent stay in Hevy: its API has no
  delete. The trainsync exercises that the links created also stay (decided on 2026-12-10 with
  "Exercise links, in detail"): from then on they are the user's own exercises and may be in a
  program, and a reconnect finds them again by their slug.

## Alternatives considered
- An OAuth app — the right tool once many people connect, and no user would need Hevy Pro, but it
  needs Hevy's review beyond 10 accounts, a client secret and rotating refresh tokens, and the
  review is the place where a tracker that imports workouts would be refused. Revisit if more than
  a handful of users connect.
- Reusing `sync_runs` — it is bound to `athletes` and to the Strava status API; Hevy's state is
  one cursor per user and fits on the connection row.
- Paging `GET /v1/workouts` for the first import — its order is not documented and it cannot
  report deletions; the events feed does both.
- The webhook as the main path — it only fires for new workouts, Hevy removes it after four
  failed deliveries, and the Mac deployment's public URL was unreachable from 2026-11-26 to at
  least 2026-12-08.
- Writing straight into `workouts` without `raw` — every mapping change would need a new fetch,
  and sets we cannot store today would be lost.
- Widening `workout_sets` now (set types, duration, distance) — it touches every statistic;
  `raw` keeps the data until a feature needs it.
- Editing Hevy workouts from trainsync (`PUT /v1/workouts/{id}`) — conflict handling for little
  gain.
- A trainsync exercise for every Hevy template at connect (P9.13 as first specified) — 312
  unused custom exercises for each user in the exercise list, the picker and the bot's name
  lookup, and they would stay after a disconnect.
- Links only for mapped templates and the user's own, the rest not tracked until the user links
  them by hand — no automatic exercise for most of what a user logs.

- **The Hevy client imports the breaker from `integrations/strava/`**: one unit test keeps
  every httpx client outside that package from importing it, so that only the Strava client
  can call Strava. Importing through a module without httpx would pass the test and defeat its
  purpose; narrowing the test would loosen a check.
- **Retrying a create like a read**: a read timeout after Hevy stored the routine would create
  it a second time.

## Consequences
- Statistics, records, suggestions, digests and the adaptive engine work from Hevy-logged
  sessions with no change to their code, apart from the consistency block's de-duplication.
- **Terms risk, accepted by the owner on 2026-12-08**: Hevy's developer terms rule out importing
  workout data into another workout tracker, continuous sync as the core of a replacement
  strength logger, and sharing API credentials. Syncing your own data into your own tools with a
  personal key is what Hevy's documentation describes; other users pasting their keys into this
  deployment goes further than that. What limits it: opt-in per user, a key only ever reads and
  writes its owner's data, Hevy workouts are read-only here, nothing is shared or published,
  everything is deleted on disconnect, and the privacy page says what is read and that questions
  to the assistant (ADR 0014) send training numbers to the AI provider. If Hevy objects:
  `HEVY_ENABLED=false`, then the OAuth route above.
- Every user who connects needs Hevy Pro.
- One IP limit for everybody: a large first import slows other users' low-priority work, never
  their fresh workouts.
- The projection is lossy by design (set types other than warm-up, duration and distance sets,
  assistance weight); the numbers are in `raw` and the skipped counts are shown to the user.
- Set times of Hevy workouts are synthetic; nothing may read them as measured rest.
- A program that is replaced leaves its old routines behind in Hevy.
- To check against the real API before relying on it (not in the documentation): the order of
  `GET /v1/body_measurements`; whether built-in template ids are the same on every account;
  whether `since` on the events feed is inclusive and which timestamp it compares; the id type
  `POST /v1/exercise_templates` returns (the document says integer, template ids elsewhere are
  strings). These and the points the later tasks found are listed under "Open points", each with
  the owner check its answer comes from.

## Built differently

Read against the code at the Hevy gate (P9.19, 2026-12-13). Each point is a refinement that a
task's brief decided; none changes the decision above.

- **Webhook secret**: the user is found by the SHA-256 of the secret, not of the whole
  `Authorization` value. White space and one leading `Bearer` (any case) are taken off first, so
  the value as handed out (`Bearer <secret>`), the bare secret and a value Hevy prefixes itself
  all work (`modules/hevy/webhook_secret.py`, `presented_secret`; P9.15). The secret is stored as
  its hash in `hevy_api_keys.webhook_secret_hash`, so it goes with the key.
- **The created template's id**: the client reads a JSON `{"id": …}` and the bare id as text,
  because two public sources report the second and a create cannot be undone
  (`integrations/hevy/client.py`, `_template_id`; `docs/research/hevy-builtin-template-ids.md`,
  section 3).
- **One session once**: "a few minutes" is `HEVY_STRAVA_MATCH_MINUTES` (20), and only the
  strength sport types `WeightTraining`, `Workout` and `Crossfit` are matched
  (`STRENGTH_SPORT_TYPES`). The endurance figures keep the linked activity (A3 of
  `docs/log/P9.15-brief.md`), and the new-activity message is not sent for an activity a Hevy
  workout links to (P9.15).
- **`HEVY_ENABLED=false`** turns off every route (404) and every call to Hevy, not every job: the
  disconnect, the re-projection and the Strava match call nothing at Hevy and still run. A key
  stored while Hevy is off cannot be removed through the API (`docs/operations.md`, "Hevy").
  `compose.prod.yml` passes only `HEVY_ENABLED` to the containers (P9.19); the other `HEVY_*`
  settings keep their defaults in production.
- **Built-in template ids**: the map (`modules/hevy/builtin_map.json`, 65 of 451 built-ins) is
  keyed by id. That the ids are the same on every account rests on five accounts that agree
  (`docs/research/hevy-builtin-template-ids.md`, section 1;
  `docs/research/hevy-real-api-observations.md`, section 4), not on a statement by Hevy.

## Open points

What the real API has not shown yet, on 2026-12-13. "Research" means a file in
`docs/research/` answers it as far as public sources and one read-only pass with the owner's key
can; "open" means nothing has. Each answer comes from an owner check in `docs/operations.md`
("Owner checks"), which only the owner records. When the owner records one, its answer and date
are written into this list. The code is built so that either answer is safe, unless the row says
otherwise.

| Point | State | Owner check |
| --- | --- | --- |
| The real key connects, and no answer holds it | open | 41 |
| The first import's count equals Hevy's `GET /v1/workouts/count` | open | 42 |
| An edit and a delete in Hevy reach trainsync | open; `fake_hevy` only | 43 |
| Built-in template ids are the same on every account, and how much of a real history the map covers | research: five accounts agree; the coverage is open | 44 |
| Built-in titles for an account in another language | open; no check, since the map is keyed by id | none |
| `/webhooks/hevy` refuses a call without the secret from outside | open | 45 |
| The key page's URL (`https://hevy.com/settings?developer`?), the webhook form and its labels | research: Settings → Developer, from a third party; the URL and the form are open | 46 |
| A real delivery arrives once with its summary, and whether Hevy adds `Bearer` itself | open; both forms are taken | 47 |
| `make public-check` with the `webhooks` route after the Hevy deploy | open | 48 |
| The folder and one routine per day in the Hevy app, with the suggested weights | open | 49 |
| The id `POST /v1/exercise_templates` returns | research: the bare id as text, two sources; both forms are read | 50 |
| Hevy accepts `reps_only` for a created template, a `weight_kg` of 0, a `rep_range` on a `reps_only` exercise and `folder_id` in a `PUT` | open; a refused day is counted and not sent again until it changes | 50 |
| A routine created a moment ago is in Hevy's list at once (the settling of an unfinished create relies on it) | open | 50 |
| Routines and folders carry `created_at` | open | 50 |
| Hevy's answer at its per-account limits, and when their windows start | open; trainsync paces itself under them, so it is not provoked | 51 |
| The order of `GET /v1/body_measurements` | research: newest first, one source; the owner's account had no entry | 52 |
| Whether the app deletes a body entry; `weight_kg` and `lean_mass_kg` in kilograms | open | 52 |
| `since` on the events feed: inclusive or not, which timestamp it compares; the order of the events | research: newest first, one source; the rest open; the 60-minute overlap and "an older `updated_at` is ignored" make it harmless | 53 |
| A removed custom template stays in the template list | research: it answers `200` by id; the list is open | 53 |
| A Hevy workout without `end_time` | never seen; it would stop the import on its page (not safe either way) | 54 |
