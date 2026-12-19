/**
 * P9.21 against the compose stack: the weekly review's inbox and the Apple Health page, each reached
 * by the link that leads to it, without query parameters. The proposal comes from the seed of
 * `scripts/web_e2e.sh` (`REVIEWER`): one active program of three accessories at two sets each, and
 * a pending proposal that raises each by one set. Two of the three are approved; the program then
 * has one new version with exactly those two changes.
 */
import { expect, test } from "@playwright/test";

import type { Proposal, ProposalPage } from "@/features/proposals/types";

import {
  API_URL,
  PHONE,
  REVIEWER,
  THEMES,
  apiGet,
  apiSession,
  createUser,
  expectNoAxe,
  gotoReady,
  login,
  noHorizontalScroll,
  setTheme,
} from "./support";

const CHANGES = [
  "Dumbbell Lateral Raise, day 1: sets 2 → 3",
  "Dumbbell Curl, day 1: sets 2 → 3",
  "Triceps Pushdown, day 1: sets 2 → 3",
] as const;

test("weekly review: two of three changes approved on /proposals make one new version with exactly those", async ({ page, request }) => {
  const { token } = await apiSession(request, REVIEWER);
  const waiting = await apiGet<ProposalPage>(request, "/v1/proposals", { status: "pending" }, token);
  expect(waiting.items, "the seed's one proposal").toHaveLength(1);
  const seeded: Proposal = waiting.items[0]!;
  expect(seeded.base_version).toBe(1);
  expect(seeded.reasons.map((r) => r.rule)).toEqual(["volume_rebalance", "volume_rebalance", "volume_rebalance"]);
  const programId = seeded.program_id!;
  await login(page, REVIEWER);

  await test.step("/progress: the Weekly review card says one waits and leads to /proposals", async () => {
    await gotoReady(page, "/progress");
    const card = page.getByTestId("review-card");
    await expect(card).toContainText("1 proposal waits for you.");
    await card.getByRole("link", { name: "Open" }).click();
    await expect(page).toHaveURL(/\/proposals$/);
  });

  const card = page.locator(`[data-proposal-id='${seeded.id}']`);
  await test.step("/proposals: the card with its three changes, axe clean and no sideways scroll on a phone", async () => {
    await expect(card).toContainText("Waits for you");
    await expect(card.getByRole("checkbox")).toHaveCount(3);
    for (const change of CHANGES) await expect(card).toContainText(change);
    await page.setViewportSize(PHONE);
    for (const theme of THEMES) {
      await setTheme(page, theme);
      await gotoReady(page, "/proposals");
      await expect(page.locator("html")).toHaveClass(new RegExp(`\\b${theme}\\b`));
      await expectNoAxe(page, `proposals (${theme})`);
      await noHorizontalScroll(page, `proposals (${theme})`);
    }
  });

  await test.step("approve the first and the third change", async () => {
    await card.getByRole("checkbox", { name: new RegExp(`^${CHANGES[0]}`) }).check();
    await card.getByRole("checkbox", { name: new RegExp(`^${CHANGES[2]}`) }).check();
    await card.getByRole("button", { name: "Approve selected (2)" }).click();
    await expect(card).toContainText("Approved");
    await expect(card.getByRole("checkbox")).toHaveCount(0);
    // The change that was not chosen is marked as left out, the two chosen ones are not.
    await expect(card.locator("li", { hasText: CHANGES[1] })).toContainText("left out");
    for (const chosen of [CHANGES[0], CHANGES[2]]) await expect(card.locator("li", { hasText: chosen })).not.toContainText("left out");
  });

  await test.step("Version 2 leads to the program's history: one new version with exactly those two changes", async () => {
    await card.getByRole("link", { name: "Version 2" }).click();
    await expect(page).toHaveURL(new RegExp(`/training/programs/${programId}/history$`));
    const v2 = page.locator("[data-version='2']");
    await expect(v2).toContainText("Now");
    await expect(v2.getByTestId("version-reason")).toContainText("a muscle's weekly sets");
    await v2.getByRole("button", { name: "Show changes" }).click();
    await expect(v2.getByTestId("program-changes").locator("li")).toHaveText([CHANGES[0], CHANGES[2]]);
    await expect(page.locator("[data-version]")).toHaveCount(2);

    const versions = await apiGet<{ current_version: number; items: { version: number }[] }>(
      request,
      `/v1/training/programs/${programId}/versions`,
      {},
      token,
    );
    expect(versions.current_version).toBe(2);
    expect(versions.items.map((v) => v.version)).toEqual([2, 1]);
    const decided = await apiGet<ProposalPage>(request, "/v1/proposals", {}, token);
    const approved = decided.items.find((p) => p.id === seeded.id)!;
    expect([approved.status, approved.applied_version]).toEqual(["approved", 2]);
    expect(approved.changes.map((c) => c.applied)).toEqual([true, false, true]);
  });
});

test("the Apple Health page, from Me: a token shown once, working, and gone after Done and a reload", async ({ page, request }) => {
  const user = await createUser(request, "health");
  await login(page, user);
  await gotoReady(page, "/me");
  await page.getByRole("link", { name: /Apple Health/ }).first().click();
  await expect(page).toHaveURL(/\/me\/health$/);
  await expect(page.getByTestId("health-token-none")).toBeVisible();

  await page.getByRole("button", { name: "Make a token" }).click();
  const shown = page.getByTestId("health-token-shown");
  await expect(shown).toBeVisible();
  await expect(shown.getByLabel("Address", { exact: true })).toHaveValue(/\/v1\/health\/ingest$/);
  const authorization = await shown.getByLabel("Authorization header value", { exact: true }).inputValue();
  expect(authorization).toMatch(/^Bearer \S{20,}$/);

  // The value works on the ingest, as the guide's check does it, and stores nothing.
  const ingest = await request.post(`${API_URL}/v1/health/ingest`, { headers: { Authorization: authorization }, data: { samples: "" } });
  expect(ingest.status(), await ingest.text()).toBe(200);
  expect(await ingest.text()).toContain("no_samples");

  await shown.getByRole("button", { name: "Done" }).click();
  await expect(shown).toHaveCount(0);
  await expect(page.getByTestId("health-token-times")).toContainText("Token made on");
  expect(await page.content()).not.toContain(authorization.slice("Bearer ".length));
  await page.reload();
  await expect(page.getByTestId("health-token-times")).toContainText("Token made on");
  expect(await page.content()).not.toContain(authorization.slice("Bearer ".length));
  expect(page.url()).not.toContain(authorization.slice("Bearer ".length));
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
  expect(stored).not.toContain(authorization.slice("Bearer ".length));
});
