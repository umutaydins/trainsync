# 0042 — Body measurements per sample, trend weight by EMA, goals in the statistics

- Status: accepted by the lead under the Hevy delegation (`docs/conventions/agent-workflow.md`, "Owner delegation"); the owner reviews it at the Hevy checkpoint (P9.19)
- Date: 2026-12-12

## Context
Until P9.1 a user's weight lives in `body_metrics`: one row per user and local date, written by
the web's nutrition profile and the bot's `/weight` (`PUT /v1/training/body-metrics/{day}`) and by
the check-in, read by the BMR of ADR 0019 and the statistics of ADR 0038. Phase 9 brings samples
from devices: Apple Health through a Shortcut and an export (P9.2, P9.3), Hevy (P9.16), with body
fat and lean mass beside the weight. The adaptive engines (P9.5, P9.6) and the progress hub (P9.8)
need one weight per day without the scale's noise, and goals with a projected progress. The task
spec of P9.1 predates the multi-user service (ADR 0035). These choices hold for every task that
builds on the model; the plan of P9.1 (`docs/log/P9.1-brief.md`, Q1 to Q13) has the detail.

## Decision
- **One table of samples per user.** `body_measurements` (`user_id`, `measured_at`, `kind`,
  `value`, `unit`, `source`, `source_name`, `dedup_key`) replaces `body_metrics`. Migration `0024`
  moves every row (kind `weight`, source `manual`, `measured_at` at 12:00 of its date in the
  user's time zone, so the local date holds through later zone changes) and drops the old table.
  `GET` and `PUT /v1/training/body-metrics` keep their paths and answers, backed by the new table.
- **Two key forms, unique per user** (`UNIQUE (user_id, dedup_key)`), built by one function. A
  sample key, `sha256(kind|measured_at to the second|value rounded|source_name)`, for samples:
  insert, or nothing when the key exists. A day key, `sha256(day|weight|date)`, for the writers
  that keep one weight per local date (the routes above, the check-in) and the moved rows: an
  upsert, the last writer wins, as before. P9.16's Hevy key per date follows the day pattern.
- **A day's value in one place.** The value of a kind on a local day is its latest sample of that
  day in the user's zone, after a rank by source that one query holds. In P9.1 every source ranks
  equal; P9.16 adds `hevy` with the lowest rank there.
- **Trend weight.** An exponential moving average with α = 0.1 over the daily weights: one step per
  day that has a weight, seeded at the user's first one and run over the whole history, so a value
  never depends on the range asked for; a day without a weight adds no point and keeps the trend.
  The 7- and 28-day changes are differences of the trend at the end of the range. `Decimal`
  arithmetic, rounded only in the answer.
- **Lean mass derived on read.** From a body fat and the nearest weight within ±5 minutes, unless a
  measured lean mass lies within that window; never stored.
- **Module and layer.** The model lives in `modules/body`, a layer of its own between `training`
  and `activities`, so every module that reads or writes a weight sits above it. Goals live in
  `modules/stats` (table, `/v1/goals`, progress), because the progress of `e1rm`,
  `weekly_volume` and `running_km` goals needs series that `stats` owns. At most one active goal
  per user and kind (per exercise for `e1rm`). A goal's progress is a least-squares line through its
  kind's series over the last 28 days (8 complete weeks for weekly kinds), projected to its target.

## Alternatives considered
- A view named `body_metrics` over the weight rows: a view takes no upsert, an ORM model on it
  breaks the model–migration comparison, and the trigger of ADR 0038 cannot sit on it.
- Keeping `body_metrics` and writing both tables: two sources of truth that drift.
- The spec's sample key for the day entries too: a changed value is a second row at the same
  instant, and the bot and the web race to delete the first.
- Storing derived lean mass under a source of its own: an edited or deleted input leaves a stale
  row behind.
- An EMA seeded from a window before the range: the same day shows different trend values in
  different charts.
- Goals in `modules/body` with progress for weight and body fat only: the progress hub could not
  show three of the five kinds without another backend task; a module of its own for goals: a
  second module and contract line for six routes.

## Consequences
- Every writer and reader of a weight goes through `modules/body`; P9.2, P9.3 and P9.16 add
  sources and keys, not tables. (Steps and active energy are no measurements but totals of a day, in a table of their own:
  ADR 0049.)
- A user's time zone decides the day of a sample; a zone change moves later days, not stored rows.
- The precedence of sources is one place to change; a rank for manual entries over device data is
  a later decision, if the owner wants one.
- The decision records 0019 (the BMR's weight) and 0035 (tables that carry `user_id`) name
  `body_metrics`; they get a line pointing here when P9.1 closes.
