# 0045 — Weekly proposals: fixed rules, typed changes, the user approves

- Status: accepted by the lead under the Hevy delegation (`docs/conventions/agent-workflow.md`, "Owner delegation"); the owner reviews it at the Phase 9 checkpoint (P9.10)
- Date: 2026-12-15

## Context
P9.5 reviews each user's training once a week and proposes changes to their active program. The
task spec was written before accounts (Phase 8) and before program versions (ADR 0043), and it
names a working load the program does not hold: a planned exercise stores a start weight that acts
only until the first session, and the next weight is derived from the history (ADR 0018). No
record covers the proposals' table, their payload, the rules, the schedule or what may be applied
without the user. The plan and the lead's answers are in `docs/log/P9.5-brief.md` ("Plan",
"Gate 1").

## Decision
- **Module.** `modules/proposals`, a layer of its own between `chat` and `stats` (ADR 0033): it
  reads check-ins, goals, trend weight and training, and writes programs through
  `ProgramRepository.change`.
- **One row per proposal** (`proposals`), owned by a user (ADR 0035): its program and the version
  it was computed against, the local Sunday it reviews, the changes, the reasons, the status, the
  version it wrote with the changes that went into it, and the user's note. At most one is pending
  per program.
- **Changes and reasons are typed.** A change is an entry of ADR 0043's diff vocabulary. The
  stored list is the diff between the program and the proposed content, in the diff's order, each
  entry with the reason it belongs to and whether it is minor. A reason is a rule id with its
  numbers, never a sentence: clients write the words in the user's language.
- **Approval** applies all changes or a chosen subset as one version with `change_source = engine`
  and the rule ids as its reason. A regenerated program is one group, approved whole or not at all.
- **Statuses.** `pending`; `approved` or `rejected` by the user; `expired` by the next review;
  `applied` for what auto-apply wrote. A proposal whose program has changed since is stale:
  approval refuses it and never rebases it.
- **Locks.** The program row first, then proposal rows, then program content. A transaction that
  touches only proposal rows (a rejection, the expiry) takes no program row.
- **Schedule.** An hourly cron queues one job per user whose local time is Sunday 20:00 or later.
  A proposal of that Sunday for the program makes later runs of the evening do nothing.
- **Auto-apply is the user's choice.** `user_settings.auto_apply_minor`, null meaning
  `AUTO_APPLY_MINOR` (default false). A firing is applied only when every change in it is minor: a
  rest, or a weight within 5 % of the working weight.
- **An engine's start weight is the next session's weight, once.** A `weight_changed` entry in an
  `engine` or `llm` version is the suggestion for that place of the program until the first
  session there after the version; then ADR 0018's progression goes on from the history. A user's
  own edit of a start weight keeps its old meaning. A target equal to the stored start weight
  would write no entry, so it is taken one step (1.25 kg) lower.
- **Eight rules**, pure functions over the last 28 local days, each with a stable id:
  `deload_end`, `deload`, `stalled_lift`, `overperformance`, `low_adherence`, `goal_volume_cut`,
  `template_switch`, `volume_rebalance`. `low_adherence` and `template_switch` stand alone; for
  the others the first that fires on a place wins.
  - The load rules judge a place of the program by its own sessions, and only by those since its
    rep range and start weight last changed, so an approved weight or rep range is not proposed
    again from the same sessions.
  - A lift is stalled when, over three sessions at one load, neither its best set nor its total
    reps grew. Reps added across the sets are progress in double progression. Only sessions with
    the planned number of sets are compared, and a lift whose last session earned the
    progression's own increase is not stalled. The new rep range comes with the weight the e1RM
    predicts for it; it ends at 15 reps or less, and at most 3 above the generator's dose for the
    program's goal. A set is taken only from more than three.
  - A workout still under way at the review is judged by no load rule.
  - Low adherence counts a logged workout as a trained day, and a review day without a check-in
    as trained for a user who trained on an earlier Sunday of the 28 days: the review runs before
    the default check-in time (21:00).
  - `low_adherence`, `template_switch` and `goal_volume_cut` fire at most once in four reviews.
  - `volume_rebalance` adds no set while the last three reviews hold a volume cut, a low
    adherence, or a deload whose set is still off.
  - After a no from the user, `volume_rebalance` leaves the muscle, and `stalled_lift` and
    `overperformance` the place, alone for three reviews.
- **A variation** is another visible exercise with the same movement pattern, equipment and
  primary muscle that no day of the program plans and no swap of the last three reviews took out.
  **Fewer days** regenerates the program from what it shows (its equipment, its longest day, its
  goal), because the generator's inputs are not stored.

## Alternatives considered
- A working load or an increment as program content (snapshot format 2): changes ADR 0043's
  contract, the editor and the Hevy payload for one rule family.
- Dose-only proposals: no deload load, no bigger increment, and nothing minor to auto-apply.
- `AUTO_APPLY_MINOR` alone: one operator switch would change every user's program.
- The rules inside `training`, or inside `stats`: the first copies the adherence rule from a module
  above it, the second makes the statistics write programs.
- Rebasing a stale proposal: it would apply numbers computed on a program the user has changed.
- A row per change: a proposal is read, approved and rejected as one list.
- Reasons as sentences: one language in the database.
- A fixed UTC hour, or a job scheduled at the exact local time: ADR 0020's reasons.
- A committed list of exercise variations: an outside fact nobody has researched.

## Consequences
- The user's first start weight is overwritten by an engine's. It matters only for an exercise
  without history.
- The suggestion's action compares the engine's weight with the last one, so a lighter weight
  for a higher rep range is a `deload`. The answer says with `from_proposal` that the weight is a
  proposal's, so that a client does not give the progression's reason for it.
- A program switched on again from an older one keeps its old versions: the adherence rule cannot
  tell when it became active, because activation is not dated.
- A program that existed before migration 0026 has its first version dated by that migration, so
  the load rules count its sessions from then on.
- A rejected deload comes back the next week while the sessions still say the same.
- A user who approves only the set of a deload or a stall, and not its weight or rep range, is asked
  for one more set the next week from the same sessions.
- A lifter who trains one day of three every week is asked for less three times in ten weeks, down
  to two short days: one of two is under 60 % again.
- After "fewer days" the volume balance waits three reviews and then adds its sets all the same.
- No rule brings a rep range down again: a lift that stalled stays in the higher range until the
  user changes it or goes back to an older version. A swapped exercise keeps the dose.
- `volume_rebalance` fires on programs the generator itself made with fewer than 6 weekly sets
  for a muscle, one set per muscle and week, until the bound is met.
- P9.6 and P9.7 add `kind = nutrition` and `source = llm` to this table and reuse the change list. The
  nutrition proposals have their own changes, reasons, staleness and weekly job: ADR 0046.
