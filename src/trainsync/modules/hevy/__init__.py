"""The Hevy connection per user (ADR 0040): the encrypted API key, the connection's status and
sync state, and `/v1/me/hevy`; the exercise links of each user's Hevy templates, kept by the
`hevy_sync_templates` job (at connect and daily), with `HevyExerciseLinkRepository.template_for`
(read by the routine push) and `.resolve`; and the workout import (P9.14): each Hevy workout kept
as Hevy sent it in `hevy_workouts` and projected into `workouts` and `workout_sets`, by the first
import (`hevy_backfill`), the incremental sync (`hevy_sync`, queued by the `schedule_hevy_sync`
cron) and the re-projection (`hevy_reproject`); `apply.apply_updated` applies one fetched workout
(for P9.15's webhook); the body measurement read (P9.16, `hevy_sync_body`), Hevy's weight, body
fat and lean mass per date into `body_measurements`; and the routine push (P9.17,
`hevy_push_routines`, switched by `PATCH /v1/me/hevy`), the active program as one Hevy folder with
one routine per day in `hevy_routines`, and the program day a workout started from such a routine
gets back (`apply.link_day`)."""
