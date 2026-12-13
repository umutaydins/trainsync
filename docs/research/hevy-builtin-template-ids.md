# Hevy built-in exercise template ids, and ADR 0040's other open points

- Date: 2026-12-09
- Depth: standard
- Requested by: lead, for P9.13 (`docs/tasks/P9.13-hevy-exercise-links.md`)

## Question

P9.13 needs a committed map, `modules/hevy/builtin_map.json`, from trainsync's 72 built-in
exercises (slugs in `src/trainsync/modules/training/seed_exercises.json`) to Hevy's built-in
exercise templates. The spec says the map is written from the owner's real template list, and that
it is keyed by template id "if built-in ids prove to be the same on every account (ADR 0040, open
point), else by normalised title". Nobody on this run has a Hevy account or key. The lead needs to
know what public sources alone establish, so it can decide how P9.13 is built and what is left as
an owner check.

Asked, in order of importance:

1. Are the ids of Hevy's built-in (not custom) templates the same on every account?
2. Is there a public list of built-in templates with id, title, type, primary and secondary muscle
   groups and equipment? Where, how complete, how old, under what license, and can it be a source
   for a committed map?
3. The other three open points of ADR 0040 ("Consequences", last bullet), only where public
   evidence exists: the order of `GET /v1/body_measurements`; whether `since` on
   `GET /v1/workouts/events` is inclusive and which timestamp it compares; the id type
   `POST /v1/exercise_templates` returns.

Method: public web pages, GitHub repositories and the published OpenAPI document only. No account,
no key, no request to Hevy's API. All sources were read on 2026-12-09. Pages were read through a
fetch tool that summarises them; short quotes below are as that tool returned them, so recheck a
quote at its source before an ADR cites it word for word.

## Findings

### 1. Built-in template ids across accounts

Summary: several independent sources from different accounts, and from Hevy itself, pair the same
8-character id with the same exercise, over a span of five years. No source was found that shows a
built-in id differing between accounts. No source states in words that ids are global.

| # | Evidence | Source | Kind |
| --- | --- | --- | --- |
| E1 | Hevy's own public repository for its custom GPT ("HevyGPT") lists 101 templates as `{id, title}` under "Use these exercise templates when creating routines", e.g. `79D0BB3A` Bench Press (Barbell), `D04AC939` Squat (Barbell), `C6272009` Deadlift (Barbell), `1B2B1E7C` Pull Up, `C6C9B8A0` Plank, `C7973E0E` Leg Press (Machine). Created 2025-05-09, last push 2025-09-02. | [hevyapp/hevy-gpt README](https://github.com/hevyapp/hevy-gpt), [raw README](https://raw.githubusercontent.com/hevyapp/hevy-gpt/main/README.md), [repo metadata](https://api.github.com/repos/hevyapp/hevy-gpt) | Verified (read). That the list is meant to work for every user of a public GPT, and so must be account-independent, is **inferred**. |
| E2 | Hevy's OpenAPI document uses `D04AC939` as the example `exercise_template_id` (E1: Squat (Barbell)). Its examples are not consistent with each other: `05293BCA` is shown next to the title "Bench Press (Barbell)" in one schema, and the `ExerciseTemplate` example id is a UUID (`b459cba5-…`) with that same title. `info.version` is `0.0.1`. | [developers.hevy.com/openapi.json](https://developers.hevy.com/openapi.json) | Verified. Weak evidence: the examples are per field, not one real record (E3 maps `05293BCA` to a dumbbell sumo squat). |
| E3 | `src/exercises-pl.json` maps 454 "exercises built into Hevy" from `exercise_template_id` to a Polish name. Its refresh script `scripts/update-pl-names.mjs` fetches `https://hevy.com` without logging in, finds the Next.js build manifest and reads the one JS chunk that contains `"pl_title"`, splitting it on `"id":"…","title":`. Values agree with E1: `79D0BB3A` → bench press (barbell), `D04AC939` → barbell squat, `C6272009` → deadlift (barbell), `C6C9B8A0` → plank, `C7973E0E` → leg press (machine), `1B2B1E7C` → pull-up. Repo created 2026-10-26, last push 2026-12-04, no license. | [kacperpaluch/hevy-companion](https://github.com/kacperpaluch/hevy-companion), [exercises-pl.json](https://raw.githubusercontent.com/kacperpaluch/hevy-companion/main/src/exercises-pl.json), [update-pl-names.mjs](https://raw.githubusercontent.com/kacperpaluch/hevy-companion/main/scripts/update-pl-names.mjs), [repo metadata](https://api.github.com/repos/kacperpaluch/hevy-companion) | Direct, verified: the file and script were read. That Hevy's public, unauthenticated web bundle carries the built-in library with its ids is **inferred** from the script (the bundle itself was not read). If it does, the ids are constants of the app, the same for every visitor. |
| E4 | A gist that maps Fitbod exercise names to Hevy, created 2021-12-27 (before Hevy's public API; it used the web app's requests with the author's own login): `79D0BB3A` Bench Press (Barbell), `D04AC939` Squat (Barbell), `C6272009` Deadlift (Barbell), `C6C9B8A0` Plank, `1B2B1E7C` Pull Up, `07B38369` Incline Bench Press (Dumbbell), `878CD1D0` Shoulder Press (Dumbbell). | [gist Mikulas/155b1fa…](https://gist.github.com/Mikulas/155b1fa36b3aab10cd0857f281ae85ca) | Direct, verified. A different account from E1, and five years earlier. |
| E5 | A public PR of a personal training platform decodes the author's live Hevy history (rows from 2023-01-04 to 2026-09-19): `79D0BB3A` Bench Press (Barbell), `07B38369` Incline Bench Press (Dumbbell), `878CD1D0` Shoulder Press (Dumbbell), `9237BAD1` Seated Shoulder Press (Machine). Merged 2026-09-23. | [averagejoematt/life-platform PR #4097](https://github.com/averagejoematt/life-platform/pull/4097) | Direct, verified. A third account; agrees with E1 and E4 on every shared id. The live query output itself is not shown in the PR. |
| E6 | An MIT-licensed agent skill that checks every endpoint against a live account (last checks 2026-11-18): "`79D0BB3A` is Bench Press (Barbell), from `templates --search`"; a built-in example `3BC06AD3` "21s Bicep Curl" with `is_custom: false`. E3 has `3BC06AD3` as a barbell 21s curl. | [alexseipel/hevy-skill](https://github.com/alexseipel/hevy-skill), [reference/exercises.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/exercises.md), [reference/observed.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/observed.md) | Direct, verified. A fourth account. |
| E7 | Two CLIs use the ids as fixed examples in their READMEs: `79D0BB3A` (MIT), `D04AC939` in a "leg day" example (MIT). | [sajal2692/hevy-cli](https://github.com/sajal2692/hevy-cli), [caarlos0/hevy](https://github.com/caarlos0/hevy) | Verified, but weak: they may have copied the ids from E1 or E2. |
| E8 | Terra's planned-workouts API matches Hevy exercises by "Exact Hevy display name (e.g. Squat (Barbell))" or a catalogue entry "where it carries a Hevy template", and creates a custom template on the user's account otherwise. | [docs.tryterra.co exercise reference](https://docs.tryterra.co/planned-workouts-api/exercise-reference) | Verified that they match by name. Does not settle the id question either way. |

Further facts on template ids:

- Built-in ids are short strings, mostly 8 uppercase hex characters; custom template ids are UUIDs
  (e.g. a custom template `70b39605-52c0-4b79-855c-e26ea10440da` with `is_custom` true).
  Sources: [hevy-skill exercises.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/exercises.md)
  ("Built-in ids are short hex strings such as `3BC06AD3`, not the UUIDs the spec's examples
  show"), [life-platform issue #3770](https://github.com/averagejoematt/life-platform/issues/3770).
  Verified.
- Not every built-in id is hex: E3 contains 8-character keys such as `4288G454`, `9373FSD1` and
  `32HKJ34K`. Verified as read through the fetch tool; worth one look at the raw file before
  relying on it.
- A removed custom exercise disappears from `GET /v1/exercise_templates` but still answers `200`
  on `GET /v1/exercise_templates/{id}` (observed 2026-11-18).
  Source: [hevy-skill observed.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/observed.md). Verified (one source).
- Built-in ids have stayed stable over time: E4 (2021) and E5/E6 (2026) give the same ids.
  Inferred from those sources.
- No source says whether the API returns built-in titles in English for an account set to another
  language. Every title seen is English; E3 shows that Hevy keeps translations as separate fields
  (`pl_title`) in its web bundle. No public evidence on the API's behaviour.

### 2. Public lists of built-in templates

No public list was found that has all the fields P9.13 asks for (id, title, type, primary and
secondary muscle groups, equipment). What exists:

| List | Fields | Size | Age | License |
| --- | --- | --- | --- | --- |
| [hevyapp/hevy-gpt README](https://github.com/hevyapp/hevy-gpt) (Hevy's own) | id, title (equipment only inside the title, e.g. "(Barbell)") | 101 entries (the README says "reduced … to just 100") | last push 2025-09-02 | none (`license: null`), so all rights reserved by default; published by Hevy |
| [kacperpaluch/hevy-companion `src/exercises-pl.json`](https://github.com/kacperpaluch/hevy-companion) | id → Polish name only (no English title) | 454 | refreshed from hevy.com, last push 2026-12-04 | none |
| [gist Mikulas/155b1fa…](https://gist.github.com/Mikulas/155b1fa36b3aab10cd0857f281ae85ca) | Fitbod name → Hevy title → id | a Fitbod-sized subset | 2021-12-27 | none |
| [hevyapp.com/exercises](https://www.hevyapp.com/exercises/) | title, muscle group, equipment; no id | about 50 public pages' worth (5 listing pages) | live site | "Copyright © 2026 Hevy Studios, S.L. All rights reserved." |
| Hevy's web bundle on hevy.com (per E3) | at least id, title, `pl_title`; other fields unknown | likely the full library (E3 found 454) | live | Hevy's code; no license; not read for this file |

Verified, all read on 2026-12-09. Hevy's help centre titles its library article "Hevy Exercise
Library: 400+ Exercises and Custom Exercises" ([help.hevyapp.com](https://help.hevyapp.com/hc/en-us/articles/35688251991575-Hevy-Exercise-Library-400-Exercises-and-Custom-Exercises));
the article body answered 403 and was not read.

Coverage of trainsync's library (inferred, rough): asked to compare the 72 seed exercise names
with the 101 titles of hevy-gpt, the fetch tool found a clear candidate for 45 and none for 27
(among them hack squat, Bulgarian split squat, walking lunge, seated cable row, face pull, cable
curl, leg extension, close-grip bench press, farmers walk and every band exercise). Some of the 45
are judgment calls (dip, bench dip, pec deck, bodyweight lunge). Hevy's full library (400+) very
likely holds most of the 27, but no public source pairs those titles with ids in English.

Use as a source for a committed map (inferred; not legal advice): the map holds at most 72 pairs
of a Hevy id and a trainsync slug, which is catalogue data of an app and nothing personal. None of
the lists above carries a license, so copying one of them (or a large part of it) into the
repository is not covered by any grant; Hevy's site states "All rights reserved". Using a public
list to look up the ids of the 72 exercises trainsync already defines, and writing trainsync's own
map from them, takes far less than the list. Whether Hevy's developer terms say anything about
catalogue data was not checked here (ADR 0040 records the terms risk the owner accepted). The
owner decides.

### 3. ADR 0040's other open points

**Order of `GET /v1/body_measurements`.** One public source, from live checks:
"`/v1/workouts` and `/v1/body_measurements` return newest first", which "is what makes an early
stop safe". It does not say which date "newest" refers to (the entry's `date` is the only
candidate in the shape). The OpenAPI document states no order.
Source: [hevy-skill observed.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/observed.md); [openapi.json](https://developers.hevy.com/openapi.json). Verified (one source, undated for this point).

**`since` on `GET /v1/workouts/events`.** No public evidence on whether it is inclusive or which
timestamp it compares. Related facts that were found (same source, re-checked 2026-11-18):
- Omitting `since` does not apply the documented epoch default: "a call without `since` returned
  `page_count: 1` and zero events"; the advice is to "send `since` explicitly on every call",
  "the epoch for a first backfill, the stored watermark after". Whether an explicit epoch returns
  the whole history is implied by that advice, not stated.
- "Events run newest first"; page size default and maximum 10; a page past the last answers `200`
  with an empty array, so "stop on `page_count`", not on a 404.
- Several updates of one workout show as one `updated` event with the latest state; a deletion is
  a `deleted` event with `id` and `deleted_at`; an empty feed once came back with a `workouts` key
  instead of `events`.
Sources: [hevy-skill observed.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/observed.md), [workouts.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/workouts.md). Verified (one source).

**Id returned by `POST /v1/exercise_templates`.** Two independent public sources say the answer is
not the documented JSON `{"id": <integer>}`:
- "The body is not JSON. It is the new template's id as plain text, served with
  `Content-Type: text/html`", 36 bytes, unquoted, a UUID ("a UUID string like every other");
  observed on 2026-08-23 and 2026-11-18.
  Source: [hevy-skill exercises.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/exercises.md), [observed.md](https://raw.githubusercontent.com/alexseipel/hevy-skill/main/skills/hevy-api/reference/observed.md). Verified.
- "POST /v1/exercise_templates answers 200 with the new template id as bare text, not JSON"
  (merged 2026-11-23). The request body it sends is `{"exercise": {title, exercise_type,
  equipment_category, muscle_group, other_muscles}}`.
  Source: [JoeR96/99-strength PR #67](https://github.com/JoeR96/99-strength/pull/67), [PR #66](https://github.com/JoeR96/99-strength/pull/66). Verified.
- The OpenAPI document still says type `integer`, example `123`.
  Source: [openapi.json](https://developers.hevy.com/openapi.json). Verified.

Not asked, found on the way (same hevy-skill source): routine writes "now answer with the object
the spec documents, where they sent an array in August" 2026. Verified (one source).

## Open questions

- No source states in words that built-in ids are global, and no test across two accounts was
  published. The case rests on four accounts agreeing (E1, E4, E5, E6) and on the web bundle (E3).
- Whether `GET /v1/exercise_templates` returns built-in titles in English for an account whose app
  language is Turkish.
- English titles and ids for the roughly 27 trainsync exercises that hevy-gpt's 101 entries do not
  cover. The 454-entry list has ids but only Polish names.
- Whether Hevy's web bundle also carries type, muscle groups and equipment (not read).
- Whether Hevy's developer terms cover the use of its catalogue ids and titles.
- `since` on the events feed: inclusive or not, and compared with `updated_at`, `created_at` or
  something else. Also whether an explicit `since=1970-01-01T00:00:00Z` returns the whole history.
- Which date orders `GET /v1/body_measurements`, and whether the order holds on more than one
  account.
- Whether built-in ids are ever retired or replaced (none seen; the 2021 ids are still in use in
  2026).

## Implications

### Product

1. The P9.13 owner check can shrink from "generate the map from the real account" to "confirm the
   committed map against the real account": every map id is present in the owner's
   `GET /v1/exercise_templates` with `is_custom=false` and the title the map recorded, plus the
   share of the owner's logged templates that resolve to built-ins (already in P9.13's criteria).
   Options for the lead and owner: (a) write the map now from public sources and keep only the
   confirmation as an owner check; (b) keep the spec as written and wait for the owner's export.
   (a) unblocks P9.13 but leaves roughly a third of the 72 slugs unmapped until the owner's list
   fills them; (b) needs the owner's key before P9.13 can close. Changing the criterion is a
   change to `docs/tasks/P9.13-hevy-exercise-links.md`.

### Backend

2. P9.13: the evidence supports keying `builtin_map.json` by Hevy template id, not by normalised
   title (four accounts and Hevy's own list agree; ids have not changed since 2021; titles may be
   localised and Hevy renames are invisible to an id key). A title key stays possible as a fallback
   only. Whichever is chosen, keep the Hevy title next to the id in each entry, so a reviewer can
   read the map and the sync can count templates whose id matches but whose title differs (a drift
   signal for the owner check, not an error). Update the "keyed by template id if …" sentence of
   P9.13 once the lead decides.
3. P9.13: if the map is written from public sources, look up only the 72 trainsync exercises and
   write trainsync's own `slug → {hevy_template_id, hevy_title}` entries; do not commit or vendor
   hevy-gpt's README, `exercises-pl.json` or Hevy's web bundle (none is licensed). Slugs without
   a public candidate (about 27, e.g. `hack-squat`, `face-pull`, `farmers-walk`, the band
   exercises) stay out of the map and fall to `origin=created` until the owner check adds them.
4. P9.13 schema: `hevy_exercise_links.hevy_template_id` must be `text` with no format check. Built-in
   ids are 8 characters and not always hex (`32HKJ34K`), custom ids are 36-character UUIDs. The map
   test must not validate a hex pattern. The same holds for `exercise_template_id` in P9.14's
   projection and P9.17's routine payloads.
5. P9.11 (in progress) and P9.17: `HevyClient.create_exercise_template` parses the answer as JSON
   into `CreatedExerciseTemplate` (`id: int | str`). Two public sources say Hevy answers `200` with
   the bare UUID as `text/html`. As built, the client would raise `HevyBadResponse` after Hevy has
   already created the template, and since Hevy has no delete, a re-run of the job would create a
   duplicate. Options: accept a bare-text body (and still a JSON `{id}` in case Hevy fixes its
   answer), or keep JSON only and treat this as a P9.19 finding. `fake_hevy`'s
   `POST /v1/exercise_templates` (currently `{"id": <int>}`) should then answer like Hevy. This
   is a change to the P9.11 scope or a P9.17 item; ADR 0040's open point stays until P9.19
   records the real answer.
6. P9.14: send `since` on every events call, the epoch included (the client already always sends
   it; keep it that way and give it a test). Stop paging on `page_count`, never on a 404 or an
   empty page alone, and read a body without `events` as an empty page. Inclusivity and the
   compared timestamp have no public answer, so keep the 60-minute overlap and the "older
   `updated_at` is ignored" rule exactly as specified; they make the open point harmless.
7. P9.13: build the template sync from the list (`GET /v1/exercise_templates`), not from
   `GET /v1/exercise_templates/{id}`: a removed custom template still answers `200` by id. A link
   whose template no longer appears in the list can be kept (its workouts still reference it).
8. P9.16: the one public observation (newest first) matches the daily job's design (newest
   `HEVY_BODY_PAGES` pages). The acceptance criterion "checked against the real API" stays an owner
   check. If the real order differs, the "read every page" fallback is costly for a user who
   logs weight daily (10 entries per page, so a few years of entries is over 100 low-priority
   requests a day), which is a reason to run that check early.
9. `fake_hevy/seed.py` uses invented built-in ids (`FA4E0001` …). If the map is keyed by real
   ids, the fake's built-ins could carry real public ids and titles for the few exercises it seeds
   (e.g. `79D0BB3A` Bench Press (Barbell), `D04AC939` Squat (Barbell)), so that the
   `origin=builtin` path runs end to end in integration tests and in P9.18's e2e. This touches
   P9.11's output and needs the lead's go-ahead.

### Frontend

10. P9.18 (`/me/connections/hevy/exercises`): show `hevy_title` as the user's own template list
    returned it, not the title stored in the committed map, and show the `origin` (built-in match,
    created, manual). The list should not suggest that a built-in match is certain: the map is an
    approximation the user can re-link, and its titles may be English where the user's Hevy app
    is not.
