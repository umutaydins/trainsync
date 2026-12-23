import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

import type { ProposalPage } from "@/features/proposals/types";
import type { WorkoutPage } from "@/features/training/types";

import {
  API_URL,
  APP_PAGES,
  NOT_FOUND_PAGE,
  DESKTOP,
  NOT_A_ZIP,
  PHONE,
  OWNER,
  PUBLIC_PAGES,
  REVIEWER_SHOTS,
  THEMES,
  apiGet,
  apiPost,
  apiPut,
  apiSession,
  createUser,
  gotoReady,
  healthExport,
  importRead,
  login,
  openImport,
  seedHub,
  seedWorkout,
  sendPieces,
  setTheme,
} from "./support";

/** Review screenshots (P8.17), only on request: `SCREENSHOTS_DIR=~/trainsync-screens`. */
const DIR = process.env.SCREENSHOTS_DIR ?? "";
const WIDTHS = [PHONE, DESKTOP] as const;
/** The owner's lifting history for the shots, added once (only when the owner has no workouts). */
const OWNER_WORKOUTS_DAYS_AGO = [1, 3, 8, 15, 30, 45] as const;

test.skip(!DIR, "set SCREENSHOTS_DIR to take the review screenshots");
test.use({ reducedMotion: "reduce" });
test.describe.configure({ timeout: 600_000 });

/** `/` → today, `/training/history/12` → training-history-detail, `/me/profile` → me-profile. */
function pageName(url: string): string {
  if (url === "/") return "today";
  return url
    .slice(1)
    .replace(/\/\d+$/, "/detail")
    .replaceAll("/", "-");
}

async function shoot(page: Page, url: string, name = pageName(url)): Promise<void> {
  for (const theme of THEMES) {
    await setTheme(page, theme);
    for (const viewport of WIDTHS) {
      await page.setViewportSize(viewport);
      await gotoReady(page, url);
      await page.screenshot({ path: join(DIR, `${name}-${viewport.width}-${theme}.png`), fullPage: true });
    }
  }
}

test.beforeAll(() => {
  if (DIR) mkdirSync(DIR, { recursive: true });
});

test("every signed-in page as the owner", async ({ page, request }) => {
  const workouts = await apiGet<{ items: { id: number }[] }>(request, "/v1/training/workouts", { limit: "1" });
  if (workouts.items.length === 0) {
    const { token } = await apiSession(request, OWNER);
    for (const [i, daysAgo] of OWNER_WORKOUTS_DAYS_AGO.entries()) {
      await seedWorkout(request, token, { daysAgo, kg: 60 + i * 2.5, reps: 8 });
    }
  }
  const activities = await apiGet<{ items: { id: number }[] }>(request, "/v1/activities", { limit: "1" });
  const latest = await apiGet<{ items: { id: number }[] }>(request, "/v1/training/workouts", { limit: "1" });
  const detail = [
    ...activities.items.slice(0, 1).map((a) => `/activities/${a.id}`),
    ...latest.items.slice(0, 1).map((w) => `/training/history/${w.id}`),
  ];

  await login(page);
  for (const url of [...APP_PAGES, ...detail]) {
    await test.step(url, async () => {
      await shoot(page, url);
    });
  }
  await shoot(page, NOT_FOUND_PAGE, "not-found");
});

test("empty states of Today and Progress for a fresh account", async ({ page, request }) => {
  const user = await createUser(request, "screens");
  await login(page, user);
  await shoot(page, "/", "today-empty");
  await shoot(page, "/progress", "progress-empty");
});

test("public pages", async ({ page }) => {
  for (const url of PUBLIC_PAGES) {
    await test.step(url, async () => {
      await shoot(page, url);
    });
  }
});

/**
 * P9.19: the Hevy screens for a user connected to `fake-hevy` (only fake data: an `e2e-…@example.com`
 * account and the fake's seeded workouts). `fake-hevy-key-2`, because `hevy.spec.ts` holds
 * `fake-hevy-key-1` and one Hevy account belongs to one user. The webhook block is never used, so
 * no secret is on screen. Disconnects at the end, so the test can run again on the same database.
 */
test("Hevy screens for a user connected to fake-hevy", async ({ page, request }) => {
  const user = await createUser(request, "hevy-screens");
  const auth = { Authorization: `Bearer ${user.token}` };
  const connected = await request.put(`${API_URL}/v1/me/hevy`, {
    data: { api_key: "fake-hevy-key-2" },
    headers: auth,
  });
  expect(connected.status(), await connected.text()).toBe(201);
  // The worker imports in the background: the first import has finished once this is set.
  const imported = async () =>
    (await apiGet<{ backfill_finished_at: string | null }>(request, "/v1/me/hevy", {}, user.token)).backfill_finished_at;
  await expect.poll(imported, { timeout: 120_000 }).not.toBeNull();
  const workouts = await apiGet<WorkoutPage>(request, "/v1/training/workouts", { limit: "100" }, user.token);
  const skipped = workouts.items.find((w) => w.source === "hevy" && Object.keys(w.skipped_sets ?? {}).length > 0);
  if (!skipped) throw new Error("no imported workout with skipped sets");

  await login(page, user);
  await shoot(page, "/me/connections", "hevy-connections");
  await shoot(page, "/me/connections/hevy/exercises", "hevy-exercises");
  await shoot(page, "/training/history", "hevy-history");
  await shoot(page, `/training/history/${skipped.id}`, "hevy-workout");
  await shoot(page, "/sync", "hevy-sync");

  const removed = await request.delete(`${API_URL}/v1/me/hevy`, { headers: auth });
  expect(removed.status()).toBe(202);
});

/**
 * P9.8: the progress hub for a made-up user: weigh-ins, a body fat, two workouts of back squats, a
 * weight goal, and a program with three versions (the third back to the first). `/progress` over
 * the last three months, so that every weigh-in of the last two weeks is in it on any day of a month.
 */
test("progress hub screens", async ({ page, request }) => {
  const user = await createUser(request, "hub-screens");
  const { programId } = await seedHub(request, user);
  await seedWorkout(request, user.token, { daysAgo: 9, kg: 80, reps: 8 });
  await seedWorkout(request, user.token, { daysAgo: 2, kg: 82.5, reps: 8 });
  await apiPost(request, "/v1/goals", { kind: "weight", target: 79 }, user.token);
  await apiPost(request, `/v1/training/programs/${programId}/revert`, { version: 1 }, user.token);
  await login(page, user);
  await shoot(page, "/progress?period=3m", "hub-progress");
  await shoot(page, "/progress/goals", "hub-goals");
  await shoot(page, `/training/programs/${programId}/history`, "hub-history");
});

/**
 * P9.21: the weekly review's inbox with a waiting proposal and, after two of its three changes are
 * approved, decided; the targets card on Food, the Apple Health page with a token, the Weekly review
 * card on Coach & reminders. For the made-up user that the seed of `scripts/web_e2e.sh` gives a
 * proposal (`REVIEWER_SHOTS`). The token is made through the API, so no value of it is on screen.
 */
test("weekly review, targets and Apple Health screens", async ({ page, request }) => {
  const { token } = await apiSession(request, REVIEWER_SHOTS);
  const waiting = await apiGet<ProposalPage>(request, "/v1/proposals", { status: "pending" }, token);
  const proposal = waiting.items[0];
  if (!proposal) throw new Error("the seed's proposal is not waiting: take these shots on a fresh stack");
  await apiPut(request, "/v1/nutrition/profile", { sex: "female", birth_year: 1990, height_cm: 168, activity_baseline: "light", kcal_target: 2100, protein_target_g: 110 }, token);
  await apiPost(request, "/v1/me/apple-health/token", {}, token);
  await login(page, REVIEWER_SHOTS);
  await shoot(page, "/proposals", "review-inbox");
  await shoot(page, "/nutrition", "review-targets");
  await shoot(page, "/me/health", "review-health");
  await shoot(page, "/me/coach", "review-coach");
  await apiPost(request, `/v1/proposals/${proposal.id}/approve`, { changes: [0, 2] }, token);
  await shoot(page, "/proposals", "review-decided");
});

/**
 * P9.20: the import of a Health export on `/me/health`, for made-up users whose imports are made
 * through the API: two with the made-up export of `scripts/web_e2e.sh`, an upload with one piece (the
 * page offers to go on with the same file) and one read to its end with its counts, and one with a
 * file that is no zip.
 */
test("Apple Health import screens", async ({ page, request }) => {
  const file = readFileSync(healthExport().path);
  const done = await createUser(request, "import-screens-done");
  const read = await openImport(request, done, file.length);
  await sendPieces(request, read, file);
  const resume = await createUser(request, "import-screens-resume");
  await sendPieces(request, await openImport(request, resume, file.length), file, 1);
  const failed = await createUser(request, "import-screens-failed");
  const noZip = await openImport(request, failed, NOT_A_ZIP.length);
  await sendPieces(request, noZip, NOT_A_ZIP);
  expect((await importRead(request, failed, noZip.id)).state).toBe("failed");
  expect((await importRead(request, done, read.id)).state).toBe("done");
  const screens = [
    [resume, "health-import-resume"],
    [done, "health-import-done"],
    [failed, "health-import-failed"],
  ] as const;
  for (const [user, name] of screens) {
    await page.context().clearCookies();
    await login(page, user);
    await shoot(page, "/me/health", name);
  }
});
