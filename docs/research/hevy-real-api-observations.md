# Hevy's real API: one read-only pass with the owner's key

- Date: 2026-12-09
- Depth: an observation, not a research run. 16 `GET` requests to `https://api.hevyapp.com`, no write.
- Written by: the lead. The owner gave a personal API key in the conversation. A key is never put
  in a file, so no agent could be sent with it. The key, the account's id, its username and its
  profile address are not in this file, and the answers were kept outside the repository.

## Question

Which open points of ADR 0040 ("Consequences", last bullet) and of
`docs/research/hevy-builtin-template-ids.md` ("Open questions") does the real API answer when it
is only read?

## Findings

The account behind the key has Hevy Pro and holds no workout, no body measurement and no custom
exercise template (`GET /v1/workouts/count` answers `{"workout_count":0}`). So nothing about the
order of a list or about `since` could be observed: those need data in the account.

### 1. User info

`GET /v1/user/info` answers `200`, JSON, `{"data": {...}}` with the fields `id` (a UUID string),
`username`, `name`, `url`, `weight_unit`, `distance_unit` and `is_pro` (a boolean). These are the
fields `UserInfo` in `src/trainsync/integrations/hevy/models.py` reads.

### 2. Empty lists and pages past the end

| Request | Answer |
| --- | --- |
| `GET /v1/workouts?page=1&pageSize=10` | `{"page":1,"page_count":1,"workouts":[]}` |
| `GET /v1/body_measurements?page=1&pageSize=10` | `{"page":1,"page_count":1,"body_measurements":[]}` |
| `GET /v1/workouts/events?page=1&pageSize=10&since=1970-01-01T00:00:00Z` | `{"page":1,"page_count":1,"events":[]}` |
| the same without `since`, and with `since=2100-01-01T00:00:00Z` | the same body |
| the same with `page=2` | `200`, `{"page":2,"page_count":1,"events":[]}` |
| `GET /v1/exercise_templates?page=6&pageSize=100` (the list has 5 pages) | `200`, `page_count` 5, an empty array |

- An empty list has `page_count` 1, not 0.
- The empty events feed carried the key `events`. The public report of an empty feed with a
  `workouts` key instead (`hevy-builtin-template-ids.md`, section 3) was not seen here.
- A page past the last answers `200` with an empty array, not `404`.
- Whether a call without `since` applies the documented epoch default cannot be told on an empty
  account.

### 3. A workout that is not there

`GET /v1/workouts/{id}` with an unknown UUID answers `404` with `Content-Type: text/html` and the
body `Workout not found` (17 bytes, not JSON). The owner also pasted a webhook body,
`{"workoutId": "<UUID>"}`, which is the form ADR 0040 and P9.15 assume. Its id answered the same
`404` with this key, so it is not a workout this key can read.

### 4. Exercise templates

`GET /v1/exercise_templates?pageSize=100`: 5 pages, 451 templates, all with `is_custom` false.

- Fields of a template: `id`, `title`, `type`, `primary_muscle_group`, `secondary_muscle_groups`
  (a list), `equipment`, `is_custom`, `thumbnail_url`.
- Ids: all 8 characters. 448 are uppercase hex; three are not: `32HKJ34K`, `4288G454`, `9373FSD1`.
- The ten ids that public sources pair with a title are all in this account with the same English
  title and `is_custom` false: `79D0BB3A` Bench Press (Barbell), `D04AC939` Squat (Barbell),
  `C6272009` Deadlift (Barbell), `1B2B1E7C` Pull Up, `C6C9B8A0` Plank, `C7973E0E` Leg Press
  (Machine), `07B38369` Incline Bench Press (Dumbbell), `878CD1D0` Shoulder Press (Dumbbell),
  `9237BAD1` Seated Shoulder Press (Machine), `3BC06AD3` 21s Bicep Curl. This is a fifth account
  that agrees with the four in `hevy-builtin-template-ids.md` (E1, E4, E5, E6).
- Every title is ASCII and reads as English. The language the account's app is set to was not
  looked up, so this does not answer whether titles are translated.
- The list starts with "21s Bicep Curl", "Ab Scissors", "Ab Wheel": close to alphabetical by
  title, but not strictly sorted. Nothing should rely on its order.
- The public list of 454 ids (E3) is three longer than this one. Which three was not checked.
- Values seen, built-in templates only:
  - `type`, with the number of built-in templates: `weight_reps` 287, `reps_only` 104, `duration`
    24, `distance_duration` 13, `bodyweight_weighted` 10, `short_distance_weight` 6,
    `bodyweight_assisted` 5, `floors_duration` 1, `steps_duration` 1. These are not the eight
    values of `ExerciseType` in `src/trainsync/integrations/hevy/models.py`, which P9.11 took
    from Hevy's OpenAPI document. Five names are in both. The document's `bodyweight_reps`,
    `bodyweight_assisted_reps` and `weight_duration` were not seen on any template, and the list
    has `bodyweight_weighted`, `bodyweight_assisted`, `floors_duration` and `steps_duration`,
    which the document does not name. Added on 2026-12-10 from the same answers.
  - `equipment`: `barbell`, `dumbbell`, `kettlebell`, `machine`, `plate`, `resistance_band`,
    `suspension`, `none`, `other`.
  - `primary_muscle_group`: `abdominals`, `abductors`, `adductors`, `biceps`, `calves`, `cardio`,
    `chest`, `forearms`, `full_body`, `glutes`, `hamstrings`, `lats`, `lower_back`, `neck`,
    `other`, `quadriceps`, `shoulders`, `traps`, `triceps`, `upper_back`.

### 5. Response headers

No answer carried a rate-limit header or `Retry-After`. Header names seen on a `200`:
`Content-Type`, `Content-Length`, `Date`, `Etag`, `Server`, `Via`, `X-Powered-By`, the
`Access-Control-Allow-*` set, `Nel`, `Report-To`, `Reporting-Endpoints`.

## Open questions

Not answered, because the account is empty. Each needs workouts or measurements in the account:
logged in the app, or created through the API, which cannot delete them again.

- The order of `GET /v1/body_measurements`, and of `GET /v1/workouts`.
- Whether `since` on the events feed is inclusive, which timestamp it compares, the order of the
  events, and whether a call without `since` returns the whole history.
- The form of the answer to `POST /v1/exercise_templates` (a write).
- Whether built-in titles are translated for an account set to another language.

## Implications

### Backend

1. P9.13: key `builtin_map.json` by template id. The real account confirms implication 2 of
   `hevy-builtin-template-ids.md`; the sentence "keyed by template id if …" in
   `docs/tasks/P9.13-hevy-exercise-links.md` can be settled in P9.13's brief.
2. P9.13: the real list carries every field the map needs (id, title, type, muscle groups,
   equipment) for all 451 built-in templates, so the map of trainsync's 72 exercises can be
   written from the owner's own list, as the spec says, and the slugs that have no public
   candidate need not stay unmapped. The list is Hevy's catalogue: it is not committed, only
   trainsync's own `slug → {hevy_template_id, hevy_title}` entries are. The list is five requests
   and was not stored in the repository; how the dev agent gets it without the key is for
   P9.13's brief.
3. P9.13, P9.14, P9.17: a template id is `text` with no format check. Confirmed: three built-in
   ids are not hex.
4. P9.14: `fake_hevy` answering `page_count` 1 for an empty list is what Hevy does (the point
   left behind by P9.11). Stop paging on `page_count`; a page past the end is `200` and empty.
   That the fake reads `since` as inclusive is still unconfirmed, so the 60-minute overlap stays
   as specified.
5. P9.15: Hevy's `404` for a workout is `text/html`, not JSON. `HevyClient` decides by the status
   code and does not read that body, so the client needs no change.
6. P9.16: the order of body measurements is still open and stays an owner check.
7. ADR 0040, last bullet of "Consequences", for P9.19: "built-in template ids are the same on
   every account" is now supported by a fifth account. The other three points are open.
8. P9.13, P9.14, P9.17 (added on 2026-12-10): the `type` of a template is free text for
   trainsync. `hevy_exercise_links.hevy_type` gets no check against the documented names, and
   P9.14 must not decide which sets it projects by the documented names alone: 15 built-in
   templates carry `bodyweight_weighted` or `bodyweight_assisted`, which the document does not
   have. `fake_hevy/seed.py` seeds its templates with the documented names; whether it should
   send the names the real API sends is for the briefs of P9.13 and P9.14. Which names
   `POST /v1/exercise_templates` accepts is not known (P9.17).

### Product

none

### Frontend

none
