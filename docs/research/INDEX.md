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
| [energy-deficit-limits.md](energy-deficit-limits.md) | For whom and down to which daily intake guidelines support a calorie deficit without medical supervision: BMI 18.5 (underweight) against 25 (where weight loss is advised), 1200 / 1500 kcal and the BMR as floors, under 18, the ages behind Mifflin-St Jeor (19 to 78), older adults | Product, Backend, Frontend (P9.6, P9.8, P9.9) | 2026-12-16 |
| [energy-expenditure-range.md](energy-expenditure-range.md) | Between which multiples of the BMR a healthy adult's daily energy expenditure lies (1.35 to 1.40 up to 2.4 to 2.5; 1.2 only for people who hardly move), the Goldberg cut-off for an incomplete food log (0.87 to 0.90 for one day), and how far Mifflin-St Jeor is off for one person; checks the 1.2, 2.5 and 80 % of the P9.6 plan (F4) | Product, Backend, Frontend (P9.6, P9.8, P9.9, ADR 0019, ADR 0046) | 2026-12-16 |
| [weight-change-rate-and-protein.md](weight-change-rate-and-protein.md) | How fast adults who train should lose (0.5 to 1 % of body weight a week, at most 1 kg) and gain weight (0.25 to 0.5 %, weak sources), protein per kg (1.6 to 2.2 holds without obesity; at a high BMI the weight is capped at a BMI of 30), and kidney disease (KDIGO: 0.8 g/kg, not above 1.3); checks F5 and F6 of the P9.6 plan | Product, Backend, Frontend (P9.6, P9.8, P9.9, ADR 0046) | 2026-12-16 |
| [ios-shortcuts-health-samples.md](ios-shortcuts-health-samples.md) | What an iOS Shortcut can read from Apple Health and send as JSON: nothing while the phone is locked (an app trigger instead of a time), the details of a sample, "Active Calories" as the name of active energy, ISO 8601 dates, how people build the body, totals per day and the iPhone and Watch double count, sharing by iCloud link with import questions; open until a test on a real iPhone: decimal comma, body fat scale, Turkish type names, an array of dictionaries | Product, Backend, Frontend, Guide (P9.2, P9.8) | 2026-12-17 |
