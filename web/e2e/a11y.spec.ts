import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import {
  API_URL,
  APP_PAGES,
  HEALTH_READ_MS,
  NOT_FOUND_PAGE,
  NARROW,
  NOT_A_ZIP,
  PHONE,
  PUBLIC_PAGES,
  THEMES,
  WIDE_PHONE,
  apiGet,
  createUser,
  expectNoAxe,
  gotoReady,
  healthExport,
  importRead,
  login,
  noHorizontalScroll,
  openImport,
  sendPieces,
  setTheme,
} from "./support";

// Animations off: axe must not judge a colour halfway through a fade.
test.use({ reducedMotion: "reduce" });

async function checkPage(page: Page, url: string): Promise<void> {
  for (const theme of THEMES) {
    await setTheme(page, theme);
    await page.setViewportSize(PHONE);
    await gotoReady(page, url);
    await expect(page.locator("html")).toHaveClass(new RegExp(`\\b${theme}\\b`));
    await expectNoAxe(page, `${url} (${theme}, ${PHONE.width} px)`);
  }
  for (const viewport of [NARROW, WIDE_PHONE]) {
    await page.setViewportSize(viewport);
    await noHorizontalScroll(page, `${url} at ${viewport.width} px`);
  }
}

test("axe and no sideways scroll on every signed-in page, dark and light", async ({ page, request }) => {
  await login(page);
  const activities = await apiGet<{ items: { id: number }[] }>(request, "/v1/activities", { limit: "1" });
  const workouts = await apiGet<{ items: { id: number }[] }>(request, "/v1/training/workouts", { limit: "1" });
  const detail = [
    NOT_FOUND_PAGE,
    ...activities.items.slice(0, 1).map((a) => `/activities/${a.id}`),
    ...workouts.items.slice(0, 1).map((w) => `/training/history/${w.id}`),
  ];
  for (const url of [...APP_PAGES, ...detail]) {
    await test.step(url, async () => {
      await checkPage(page, url);
    });
  }
});

test("axe and no sideways scroll on every public page, dark and light", async ({ page }) => {
  for (const url of PUBLIC_PAGES) {
    await test.step(url, async () => {
      await checkPage(page, url);
    });
  }
});

/**
 * P9.20: `/me/health` in each state of an import that a page reads from the server, for made-up users
 * whose imports are made through the API (the open's token, the pieces sent as the page sends them):
 * an upload with one piece (the page offers to go on), read to its end, a file that is no zip, and
 * cancelled. The states only a sending tab has (sending, trying again, broken off, another tab) are
 * checked in both themes in `health-import.spec.ts`.
 */
test("the Apple Health page in each state of an import, dark and light", async ({ page, request }) => {
  test.setTimeout(HEALTH_READ_MS + 180_000);
  const file = readFileSync(healthExport().path);
  // The whole export first: the worker reads it while the other states are made.
  const done = await createUser(request, "a11y-import-done");
  const read = await openImport(request, done, file.length);
  await sendPieces(request, read, file);
  const resume = await createUser(request, "a11y-import-resume");
  await sendPieces(request, await openImport(request, resume, file.length), file, 1);
  const failed = await createUser(request, "a11y-import-failed");
  const noZip = await openImport(request, failed, NOT_A_ZIP.length);
  await sendPieces(request, noZip, NOT_A_ZIP);
  const cancelled = await createUser(request, "a11y-import-cancelled");
  const gone = await openImport(request, cancelled, file.length);
  await sendPieces(request, gone, file, 1);
  const removed = await request.delete(`${API_URL}/v1/me/apple-health/imports/${gone.id}`, { headers: { Authorization: `Bearer ${cancelled.token}` } });
  expect(removed.status()).toBe(204);
  expect((await importRead(request, failed, noZip.id)).state).toBe("failed");
  expect((await importRead(request, done, read.id)).state).toBe("done");

  const states = [
    { user: resume, view: "resume", state: null },
    { user: done, view: "ended", state: "done" },
    { user: failed, view: "ended", state: "failed" },
    { user: cancelled, view: "ended", state: "cancelled" },
  ] as const;
  for (const { user, view, state } of states) {
    await test.step(`/me/health, ${state ?? "an upload with one piece"}`, async () => {
      await page.context().clearCookies();
      await login(page, user);
      await checkPage(page, "/me/health");
      await expect(page.getByTestId("health-import")).toHaveAttribute("data-view", view);
      if (state) await expect(page.getByTestId("health-import-result")).toHaveAttribute("data-state", state);
    });
  }
});
