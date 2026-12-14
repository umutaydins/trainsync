import { expect, test, type Page } from "@playwright/test";

import type { WorkoutPage } from "@/features/training/types";

import {
  NARROW,
  PHONE,
  THEMES,
  WIDE_PHONE,
  apiGet,
  createUser,
  expectNoAxe,
  gotoReady,
  login,
  noHorizontalScroll,
  setTheme,
  toast,
} from "./support";

/**
 * P9.18 against the compose stack with `fake-hevy` (`HEVY_ENABLED=true`, `scripts/web_e2e.sh`): connect
 * with a fake key → the import finishes → the history shows Hevy workouts read-only → re-link an
 * exercise → the statistics change → disconnect removes them. `fake-hevy-key-1` is the first seeded
 * account of `fake_hevy/seed.py` (40 workouts; the oldest has every set type, so skipped sets).
 */
const KEY = "fake-hevy-key-1";
const WRONG_KEY = "fake-hevy-key-999";
const BENCH = "Bench Press (Barbell)";
const LINKS = "/me/connections/hevy/exercises";
// The worker imports and removes in the background; the card asks every 5 s.
const BACKGROUND = { timeout: 120_000 };

test.use({ reducedMotion: "reduce" });
// One test with three background waits (import, re-projection, removal) and axe on six pages.
test.describe.configure({ timeout: 480_000 });

/** axe at 375 px and no sideways scroll at 360, 375 and 430 px, in both themes (spec: "in both themes"). */
async function checkPage(page: Page, url: string): Promise<void> {
  for (const theme of THEMES) {
    await setTheme(page, theme);
    await page.setViewportSize(PHONE);
    await gotoReady(page, url);
    await expect(page.locator("html")).toHaveClass(new RegExp(`\\b${theme}\\b`));
    // The page itself, not the error page (which has no h1): a server render that throws ends there.
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expectNoAxe(page, `${url} (${theme}, ${PHONE.width} px)`);
    for (const viewport of [PHONE, NARROW, WIDE_PHONE]) {
      await page.setViewportSize(viewport);
      await noHorizontalScroll(page, `${url} (${theme}) at ${viewport.width} px`);
    }
  }
}

/** The Strength block's tonnage for all time, as the progress page shows it (its `data-value`). */
async function tonnage(page: Page): Promise<number> {
  await gotoReady(page, "/progress?period=all");
  const stat = page.locator('[data-block="strength"] [data-value]').filter({ hasText: "Tonnage" });
  return Number(await stat.getAttribute("data-value"));
}

test("connect Hevy → import → read-only workouts → re-link → statistics → disconnect", async ({ page, request }) => {
  const user = await createUser(request, "hevy");
  await login(page, user);
  const card = page.getByRole("region", { name: "Hevy" });
  const keyField = card.getByLabel("Hevy API key");

  await test.step("a key Hevy refuses gives its message and leaves the field empty", async () => {
    await gotoReady(page, "/me/connections");
    await expect(card.getByRole("status")).toHaveText("Not connected");
    await keyField.fill(WRONG_KEY);
    await card.getByRole("button", { name: "Connect Hevy" }).click();
    await expect(card.getByText("Hevy did not accept this key. Check it and enter it again.")).toBeVisible();
    await expect(keyField).toHaveValue("");
  });

  await test.step("the fake key connects and the import finishes", async () => {
    await keyField.fill(KEY);
    await card.getByRole("button", { name: "Connect Hevy" }).click();
    await expect(toast(page, "Hevy connected. Your history is being imported.")).toBeVisible();
    await expect(card.getByTestId("hevy-status")).toContainText("Connected as");
    expect(await page.content()).not.toContain(KEY);
    await expect(card.getByTestId("hevy-imported")).toBeVisible(BACKGROUND);
    await expect(card.getByTestId("hevy-workouts")).toContainText("40 Hevy workouts imported", BACKGROUND);
    await expect(card.getByTestId("hevy-links")).toContainText("Hevy exercises linked");
  });

  const workouts = await apiGet<WorkoutPage>(request, "/v1/training/workouts", { limit: "100" }, user.token);
  const hevy = workouts.items.filter((w) => w.source === "hevy");
  const skipped = hevy.find((w) => Object.keys(w.skipped_sets ?? {}).length > 0);
  if (!skipped) throw new Error("no imported workout with skipped sets");

  await test.step("the history shows the Hevy workouts with their badge", async () => {
    expect(hevy).toHaveLength(40);
    await gotoReady(page, "/training/history");
    await expect(page.getByTestId("workout-history").getByTestId("hevy-badge").first()).toBeVisible();
    await expect(page.locator('[data-source="hevy"]').first()).toBeVisible();
  });

  await test.step("a Hevy workout is read-only, with the reasons its sets were skipped", async () => {
    for (const url of [`/training/history/${skipped.id}`, `/training/workout/${skipped.id}`]) {
      await gotoReady(page, url);
      const summary = page.getByTestId("workout-summary");
      await expect(summary).toHaveAttribute("data-source", "hevy");
      await expect(summary.getByTestId("hevy-badge")).toBeVisible();
      await expect(summary.getByTestId("hevy-workout-note")).toContainText("Change it in Hevy");
      await summary.getByText("Some sets of this workout were not imported").click();
      await expect(summary.getByTestId("hevy-skipped").locator("li").first()).toBeVisible();
      await expect(page.getByRole("button", { name: /Set done/ })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Add exercise" })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Finish workout" })).toHaveCount(0);
    }
  });

  await test.step("setting Bench Press to not tracked lowers the tonnage", async () => {
    const before = await tonnage(page);
    expect(before).toBeGreaterThan(0);
    await gotoReady(page, `${LINKS}?state=all`);
    const row = page.locator("[data-template-id]").filter({ hasText: BENCH });
    await expect(row).toContainText("Matched from Hevy's library");
    await row.getByRole("button", { name: `Change the link of ${BENCH}` }).click();
    await page.getByRole("dialog", { name: `Link ${BENCH}` }).getByRole("button", { name: "Set to not tracked" }).click();
    await expect(toast(page, "Link saved.")).toBeVisible();
    await expect(row).toContainText("Your choice");
    await expect(row).toContainText("In trainsync: Not tracked");
    await expect.poll(() => tonnage(page), BACKGROUND).toBeLessThan(before);
  });

  await test.step("axe and no sideways scroll on the Hevy screens, dark and light", async () => {
    for (const url of ["/me/connections", LINKS, `/training/history/${skipped.id}`]) {
      await checkPage(page, url);
    }
  });

  await test.step("disconnect removes the Hevy workouts here", async () => {
    await page.setViewportSize(PHONE);
    await gotoReady(page, "/me/connections");
    await card.getByRole("button", { name: "Disconnect Hevy" }).click();
    const dialog = page.getByRole("dialog", { name: "Disconnect Hevy?" });
    await expect(dialog).toContainText("Stays at Hevy");
    await dialog.getByRole("button", { name: "Disconnect Hevy" }).click();
    await expect(card.getByTestId("hevy-disconnecting")).toBeVisible();
    await expect(card.getByRole("button", { name: "Connect Hevy" })).toBeVisible(BACKGROUND);
    await gotoReady(page, "/training/history");
    await expect(page.getByText("No workouts yet")).toBeVisible();
  });
});
