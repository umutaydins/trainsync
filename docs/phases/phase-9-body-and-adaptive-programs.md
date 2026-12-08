# Phase 9 — Body composition, Apple Health and adaptive programs

Goal: body measurements flow in automatically (Xiaomi S400 → Xiaomi Home → Apple Health →
iOS Shortcut → trainsync), and programs and nutrition targets adapt to measured progress through
proposals the owner approves — rule-based by default, LLM-assisted only when an API key exists.

Added on 2026-12-08 (ADR 0040): gym sessions logged in the Hevy app flow in per user through the
user's own Hevy API key (workouts, edits, deletions, body measurements), and the active program
flows back to Hevy as routines with the suggested weights, so the statistics, the progression and
the adaptive engine work for someone who logs in Hevy.

## Tasks
1. Body measurements model (weight, body fat, lean mass, height; source; trend weight; goals).
2. Apple Health ingest endpoint with a scoped token + step-by-step iOS Shortcut guide.
3. Apple Health `export.zip` history import (streaming, background job).
4. Program versioning: every manual or automatic change is a version with a diff; revert.
5. Adaptive training engine: weekly review → proposals with reasons; approve/reject; optional
   auto-apply for minor changes.
6. Adaptive nutrition targets from intake + trend weight, with hard guard rails.
7. Optional LLM layer that drafts and explains proposals, always validated by the rules.
8. Web progress hub: body composition charts, goals, relative strength, program timeline,
   proposals inbox with diff view.
9. Bot: weekly review with approve/reject buttons; neutral body-data messages.

Hevy (task files P9.11–P9.19, after the P9.10 gate; P9.11–P9.15 need nothing from tasks 1–9):

10. Hevy client (budget for the shared IP limit, retries, breaker) and `fake_hevy`.
11. Connection per user with the user's own API key, encrypted; disconnect deletes Hevy data.
12. Exercise links: Hevy templates ↔ trainsync exercises (built-in map, auto-created, re-link).
13. Workout import: raw + projection, first import and incremental sync from the events feed,
    Hevy workouts read-only.
14. Webhook, workout summary in Telegram, and one count for a session that is also on Strava.
15. Body measurements from Hevy into the Phase 9 model (lowest precedence).
16. Active program → Hevy routines with rep ranges and suggested weights; routine → program day.
17. Web: connection card, exercise links, Hevy badge on workouts, sync and privacy pages.
18. Hevy gate.

## Acceptance criteria
- Shortcut payload sent twice stores each sample once (test); `export.zip` of 100k records
  imports in bounded memory (test with generated fixture).
- Trend weight, TDEE estimate and proposals match hand-computed fixtures.
- No program or target changes without approval unless auto-apply is enabled and the change is
  classified minor (test). Every change is versioned and revertible (test).
- Calorie targets never below BMR, deficit ≤ 25 %, planned loss ≤ 0.75 % body weight/week (tests).

Hevy:
- The first import ends with as many workouts as Hevy's `GET /v1/workouts/count`; importing again
  changes no row; an edit or a delete at Hevy is mirrored by the next sync (tests against
  `fake_hevy`, and an owner check on the real account).
- Statistics, PRs and suggestions over an imported history equal the same history logged through
  `/v1/training` (test).
- A duplicate webhook is one event, one fetch and one summary; a missed webhook is caught by the
  incremental sync; a worker killed mid-import resumes without duplicates; a 429 burst pauses the
  import while another user's fresh workouts still arrive (`make test-fault`).
- A Hevy key is never in a response, an export or a log line; two users never see each other's
  Hevy data; disconnect deletes every Hevy-sourced row of that user (tests).
- A gym session that is in Hevy and on Strava counts as one session (test).
- With routine push on, a second push with nothing changed makes no Hevy call, a changed
  suggestion updates only its day's routine, and a workout from a pushed routine counts as that
  program day (tests); with it off nothing is ever written to Hevy (test).
