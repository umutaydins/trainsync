# Research index

One row per research file in this folder. A research file is input for briefs
and decision records; it is never a decision itself. Dev agents look at this
table at the start of a task.

What was read about the Hevy API on 2026-12-08 is in the context section of
`docs/decisions/0040-hevy-per-user-keys-event-sync-and-routine-push.md`.

| File | Topic | Areas affected | Date |
| --- | --- | --- | --- |
| [hevy-builtin-template-ids.md](hevy-builtin-template-ids.md) | Whether Hevy built-in template ids are global, public template lists and their licenses, and ADR 0040's other open points (body measurement order, events `since`, the `POST /v1/exercise_templates` answer) | Product, Backend, Frontend (P9.11, P9.13, P9.14, P9.16, P9.17, P9.18) | 2026-12-09 |
| [hevy-real-api-observations.md](hevy-real-api-observations.md) | What Hevy's real API answered to 16 read-only requests with the owner's key, on an account without workouts: empty lists and `page_count`, the `404` of a workout, the built-in template list (451, ids, fields, values), response headers; and which open points of ADR 0040 are still open | Backend (P9.13, P9.14, P9.15, P9.16, P9.17, P9.19) | 2026-12-09 |
| [hevy-key-page-and-webhook-form.md](hevy-key-page-and-webhook-form.md) | Where a Hevy user makes their API key (hevy.com Settings → Developer, Pro only; the exact URL unverified) and whether any public source describes Hevy's webhook form (none does; the closest is a third-party `url` + `authToken` sent as `Authorization`) | Frontend, Backend (P9.18) | 2026-12-13 |
