---
id: M3
title: web — display defects found at the Hevy checkpoint (links filter, workout summary, Strava mark in the dark theme, the lift chart's anchor) and the Hevy screenshots retaken
phase: none (maintenance outside the phases; found at P9.19, the Hevy gate)
depends_on: P9.19 (closed)
---
## Goal
The Hevy exercise links page, a workout's summary, the Strava button in the dark theme, and the record links on Progress all display as intended at phone width in both themes. Each fix has a test that fails without it. The six Hevy screenshots in `docs/img/` are retaken from the test that README says they come from, under the same names.

## Context
P9.19's implement run looked at its new phone screenshots by eye, at 375 px in both themes (`docs/log/P9.19.md`, "Open questions"). It found three defects that axe and the no-sideways-scroll check did not catch. QA of P9.19 confirmed all three (`docs/log/P9.19-qa.md`). None comes from P9.19.
- **The links page's filter labels overlap.** On `/me/connections/hevy/exercises` at 375 px, the four state filters with their counts overlap one another. This is P9.18's `web/src/features/hevy/components/links-list.tsx`. See `docs/img/hevy-exercises-light.png` and `-dark.png`.
- **A workout's summary runs the duration into the volume.** It shows "1:00:002,140 kg" on `/training/history/{id}` for a Hevy workout (`docs/img/hevy-workout-*.png`). The summary is `web/src/features/training/components/workout-summary.tsx`. Whether an app workout's summary does the same is not known.
- **The Strava button's "POWERED BY" is nearly invisible in the dark theme.** It appears on Me → Connections (`web/src/features/settings/components/connection-cards.tsx`) and probably in onboarding (`web/src/features/onboarding/components/strava-step.tsx`). See `docs/img/hevy-connection-dark.png`.
- **The lift chart's anchor (P8.15).** `web/src/features/progress/components/lifts-block.tsx` is a server module. It imports `LIFT_CHART_ID` from the `"use client"` module `e1rm-chart.tsx`, so on the server it gets a client reference, not the string `"lift-chart"`.
  - Every record link's `href` (line 100) ends in that reference's text, not in `#lift-chart`. P9.19's probe of the running app saw this on all 17 links.
  - `Block` builds `${id}-title` (`web/src/features/progress/components/block.tsx`, lines 28 and 30), so the heading's id and the block's `aria-labelledby` get the same text, which has spaces. The label link cannot work.
  - Vitest renders server and client code in one realm and cannot see this (`docs/conventions/lessons.md`).
- **The screenshot names (QA finding 1 of P9.19).** README says the six Hevy images come from the test "Hevy screens for a user connected to fake-hevy" (`web/e2e/screenshots.spec.ts`, lines 105 to 126). That test writes names such as `hevy-connections-375-light.png`, while the committed files are named like `docs/img/hevy-connection-light.png`. Retaking them needs a copy and rename that no document describes.

## Scope
1. **The links page.** Each filter label is readable and none overlaps another at 360, 375 and 430 px, in both themes.
2. **The workout summary.** Duration and volume read as separate figures, for a Hevy workout and for an app workout.
3. **The Strava mark.** "POWERED BY" is readable in the dark theme wherever the button is shown, within Strava's brand rules for the button and the "Powered by Strava" mark. If the fix needs a Strava asset that the repository does not hold, stop and ask.
4. **The lift chart's id.** `LIFT_CHART_ID` moves to a module without `"use client"` that both files import. The record links end in `#lift-chart`, and the block's `aria-labelledby` names its heading. Search every server module under `web/src/` for another import of a non-component from a `"use client"` module; P9.18's QA scan found only this one. Report any other you find; fix it only if it is the same defect.
5. **The screenshots.**
   - The screenshot test writes the Hevy screens under the names README uses, or README states the copy step; one of the two.
   - The six PNGs in `docs/img/` are retaken after 1 to 3, holding only fake data, and each is viewed before the commit.
6. **Documents.** `docs/architecture.md` ("Web app") and README, where a sentence names what changes.

## Out of scope
- Any API, table, migration or setting change; the Hevy behaviour.
- The fixed tab bar in a full-page phone screenshot. That is how a full-page shot draws a fixed element, not a defect of the app.
- Other screens' design.

## Acceptance criteria
- [ ] For 1, 2 and 4, a test fails without the fix and passes with it:
  - an e2e assertion where only the running app shows the defect (4, and the overlap of 1, by the labels' boxes at 375 px);
  - otherwise a Vitest test (2, if the summary's markup shows it).
- [ ] 3 is shown by a screenshot viewed in the dark theme, and by a test where the markup can show it.
- [ ] The six Hevy screenshots are retaken under README's names and hold only fake data.
- [ ] `make web-verify` and `make web-e2e` are green. `make verify` stays green.

## Verify
`make web-verify`, `make web-e2e` (and once with `SCREENSHOTS_DIR` for the Hevy screens), `make verify`
