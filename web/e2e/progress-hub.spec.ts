/**
 * P9.8: the progress hub against the compose stack. A fresh made-up user (weigh-ins, a body fat and
 * a program with two versions, through the public API); each new page is reached by the link that
 * leads to it, without query parameters: the goals page from `/progress`, a program's history from
 * `/training/programs`.
 */
import { expect, test, type Page } from "@playwright/test";

import { PHONE, THEMES, apiGet, createUser, expectNoAxe, gotoReady, login, noHorizontalScroll, seedHub, setTheme } from "./support";

/** The weigh-ins of the last two weeks, whatever day of the month this runs on. */
async function lastThreeMonths(page: Page): Promise<void> {
  await page.getByRole("radio", { name: "Last 3 months" }).click();
  await expect(page).toHaveURL(/period=3m/);
  await expect(page.getByTestId("progress")).toHaveAttribute("data-period", "3m");
}

test("progress hub: goals, the body charts and a program's versions, each reached by a link", async ({ page, request }) => {
  const user = await createUser(request, "hub");
  const { programId, programName } = await seedHub(request, user);
  await login(page, user);

  await test.step("/progress: the weight chart with its trend, the body fat card, no goal yet", async () => {
    await gotoReady(page, "/progress");
    await lastThreeMonths(page);
    const body = page.locator("[data-block='body']");
    const chart = body.getByTestId("weight-chart");
    await expect(chart).toHaveAttribute("aria-label", /^Weight: 7 weigh-ins, from 82\.4 kg to 81\.2 kg; trend weight/);
    // The legend beside the chart: the weigh-ins as a dot, the trend as a line.
    const legend = chart.locator("xpath=..");
    await expect(legend.locator('[data-mark="dot"]')).toHaveText("Weigh-ins");
    await expect(legend.locator('[data-mark="line"]')).toHaveText("Trend weight");
    await expect(body.getByTestId("stat-body-fat")).toContainText("18.6");
    await expect(page.locator("[data-block='goals']").getByTestId("goals-empty")).toBeVisible();
  });

  await test.step("the goals page, by its link: set a weight goal", async () => {
    await page.locator("[data-block='goals']").getByRole("link", { name: "Set a goal" }).click();
    await expect(page).toHaveURL(/\/progress\/goals$/);
    await page.getByRole("button", { name: "New goal" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Target (kg)").fill("79");
    await dialog.getByRole("button", { name: "Set goal" }).click();
    await expect(page.getByTestId("goal")).toHaveCount(1);
    await expect(page.getByTestId("goal").getByRole("heading", { name: "Scale trend" })).toBeVisible();
    const goals = await apiGet<{ items: { kind: string; target: number; active: boolean }[] }>(request, "/v1/goals", {}, user.token);
    expect(goals.items.map((g) => [g.kind, g.target, g.active])).toEqual([["weight", 79, true]]);
  });

  await test.step("back on /progress: the goal in its block and as a dashed line on the weight chart", async () => {
    await page.getByRole("link", { name: "Progress" }).first().click();
    await expect(page).toHaveURL(/\/progress$/);
    await expect(page.locator("[data-block='goals']").getByTestId("goal")).toHaveCount(1);
    await lastThreeMonths(page);
    const chart = page.getByTestId("weight-chart");
    await expect(chart.locator("xpath=..").locator("[data-mark='dash']")).toContainText("Goal 79 kg");
    await expect(chart.locator("line.recharts-reference-line-line")).toHaveAttribute("stroke-dasharray", "6 4");
  });

  await test.step("a program's history, by the link on its row: the change of version 2, then back to version 1", async () => {
    await gotoReady(page, "/training/programs");
    await page.getByRole("link", { name: `Version history of ${programName}` }).click();
    await expect(page).toHaveURL(new RegExp(`/training/programs/${programId}/history$`));
    const v2 = page.locator("[data-version='2']");
    await expect(v2).toContainText("Now");
    await v2.getByRole("button", { name: "Show changes" }).click();
    await expect(v2.getByTestId("program-changes")).toHaveText("Bench Press, day 1: sets 3 → 4");
    await page.getByRole("button", { name: "Go back to version 1" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Go back to this version" }).click();
    const v3 = page.locator("[data-version='3']");
    await expect(v3).toContainText("Back to version 1");
    await expect(v3).toContainText("Now");
    await expect(v2).not.toContainText("Now");
    const versions = await apiGet<{ current_version: number; items: { version: number; restored_version: number | null }[] }>(
      request,
      `/v1/training/programs/${programId}/versions`,
      {},
      user.token,
    );
    expect(versions.current_version).toBe(3);
    expect(versions.items.map((v) => [v.version, v.restored_version])).toEqual([
      [3, 1],
      [2, null],
      [1, null],
    ]);
  });

  await test.step("the history page: axe clean, no sideways scroll on a phone, both themes", async () => {
    await page.setViewportSize(PHONE);
    for (const theme of THEMES) {
      await setTheme(page, theme);
      await gotoReady(page, `/training/programs/${programId}/history`);
      await expect(page.locator("html")).toHaveClass(new RegExp(`\\b${theme}\\b`));
      await expectNoAxe(page, `history (${theme})`);
      await noHorizontalScroll(page, `history (${theme})`);
    }
  });
});
