/**
 * Shared helpers for the e2e specs (P8.17): sign-in, navigation that waits for Next's streamed
 * page to settle, the API with the dev key, fresh users, axe and layout checks.
 */
import { randomUUID } from "node:crypto";
import { statSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";

import type { HealthImport, ImportOpened } from "@/features/health/types";

export const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3000";
export const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";
export const API_KEY = process.env.E2E_API_KEY ?? "dev-key-1";
export const OWNER = {
  email: process.env.E2E_EMAIL ?? "owner@example.com",
  password: process.env.E2E_PASSWORD ?? "dev-e2e-owner-password",
};

/**
 * P9.21: the two made-up users that `scripts/web_e2e.sh` seeds with a proposal of the weekly review
 * each (the review runs from its cron on Sunday evenings alone): the proposals spec's and the
 * screenshot test's. Each has one active program of three accessories at two sets; the proposal
 * raises each by one set.
 */
const REVIEW_PASSWORD = process.env.E2E_REVIEW_PASSWORD ?? "dev-e2e-review-password";
export const REVIEWER = { email: process.env.E2E_REVIEW_EMAIL ?? "e2e-review@example.com", password: REVIEW_PASSWORD };
export const REVIEWER_SHOTS = { email: process.env.E2E_REVIEW_SHOTS_EMAIL ?? "e2e-review-shots@example.com", password: REVIEW_PASSWORD };

export const PHONE = { width: 375, height: 812 } as const;
export const DESKTOP = { width: 1280, height: 800 } as const;
export const NARROW = { width: 360, height: 780 } as const;
export const WIDE_PHONE = { width: 430, height: 932 } as const;

/** Every signed-in page (as the owner, who also sees /admin). */
export const APP_PAGES = [
  "/",
  "/training",
  "/training/programs",
  "/training/history",
  "/training/checkins",
  "/training/progress",
  "/nutrition",
  "/progress",
  "/progress/goals",
  "/proposals",
  "/activities",
  "/sync",
  "/me",
  "/me/profile",
  "/me/coach",
  "/me/connections",
  "/me/connections/hevy/exercises",
  "/me/health",
  "/me/data",
  "/me/security",
  "/admin",
  "/onboarding",
] as const;

/** A signed-in URL that renders the not-found page (no workout has this id). */
export const NOT_FOUND_PAGE = "/training/history/2147483647";

/** Pages without a session. */
export const PUBLIC_PAGES = ["/login", "/register", "/forgot-password", "/privacy", "/terms", "/offline"] as const;

export type Theme = "dark" | "light";
export const THEMES: readonly Theme[] = ["dark", "light"];

export interface User {
  id: number;
  email: string;
  password: string;
  /** An API session token of the user (for `apiGet`/`apiPost` as them). */
  token: string;
}

/**
 * After a full page load Next streams the page: for a moment a hidden server-rendered copy sits in
 * `body > div[hidden]` beside the client's, and strict locators would see both. Wait it out. Some
 * hidden divs stay for good but hold only Suspense markers or an empty `<template>`: only one
 * with real elements in it counts. Then wait for the route's loading skeleton to go.
 */
export async function settled(page: Page): Promise<void> {
  await page.waitForLoadState("load");
  await page.waitForFunction(
    () =>
      Array.from(document.querySelectorAll("body > div[hidden]")).every((div) => div.querySelector(":not(template)") === null) &&
      // A route's loading skeleton (a labelled `Skeleton`) can still stand in for the page after "load".
      document.querySelector('.animate-pulse[role="status"]') === null,
  );
}

/** `page.goto` and wait until the streamed page has settled. */
export async function gotoReady(page: Page, url: string): Promise<void> {
  await page.goto(url);
  await settled(page);
}

/** Wait for a (full-load) navigation to `url`, e.g. the redirect after a form post, then settle. */
export async function arrived(page: Page, url: string | RegExp | ((url: URL) => boolean)): Promise<void> {
  await page.waitForURL(url);
  await settled(page);
}

/** Sign in through the form; ends on the page the app redirects to (Today by default). */
export async function login(page: Page, user: { email: string; password: string } = OWNER): Promise<void> {
  await gotoReady(page, "/login");
  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Password").fill(user.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await arrived(page, (url) => url.pathname !== "/login");
}

/** Sign out with the button on Me (on phones it is the only one; on desktop the sidebar has one too). */
export async function logout(page: Page): Promise<void> {
  await gotoReady(page, "/me");
  await page.getByRole("button", { name: "Sign out" }).filter({ visible: true }).first().click();
  await arrived(page, /\/login/);
}

type Query = Record<string, string>;

function headers(token?: string): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : { "X-API-Key": API_KEY };
}

/** GET on the API as the owner (the dev API key), or as a user with their `token`. */
export async function apiGet<T>(request: APIRequestContext, path: string, params: Query = {}, token?: string): Promise<T> {
  const response = await request.get(`${API_URL}${path}`, { params, headers: headers(token) });
  expect(response.ok(), `GET ${path} → ${response.status()}`).toBeTruthy();
  return (await response.json()) as T;
}

/** POST on the API as the owner (the dev API key), or as a user with their `token`. */
export async function apiPost<T>(request: APIRequestContext, path: string, body: unknown = {}, token?: string): Promise<T> {
  const response = await request.post(`${API_URL}${path}`, { data: body, headers: headers(token) });
  expect(response.ok(), `POST ${path} → ${response.status()}: ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

/** PUT on the API as the owner (the dev API key), or as a user with their `token`. */
export async function apiPut<T>(request: APIRequestContext, path: string, body: unknown, token?: string): Promise<T> {
  const response = await request.put(`${API_URL}${path}`, { data: body, headers: headers(token) });
  expect(response.ok(), `PUT ${path} → ${response.status()}: ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

const DAY_MS = 24 * 60 * 60 * 1000;
const BACK_SQUAT = "back-squat";

/**
 * A finished free workout `daysAgo` days back with `sets` sets of back squats, through the API
 * (the same idempotent calls the workout screen makes). Returns the workout id.
 */
export async function seedWorkout(
  request: APIRequestContext,
  token: string,
  { daysAgo, kg, reps, sets = 3 }: { daysAgo: number; kg: number; reps: number; sets?: number },
): Promise<number> {
  const { items } = await apiGet<{ items: { id: number; slug: string }[] }>(request, "/v1/training/exercises", {}, token);
  const squat = items.find((e) => e.slug === BACK_SQUAT);
  if (!squat) throw new Error("the exercise library has no back squat");
  const started = new Date(Date.now() - daysAgo * DAY_MS);
  const workout = await apiPut<{ id: number }>(request, `/v1/training/workouts/${randomUUID()}`, { started_at: started.toISOString() }, token);
  for (let index = 1; index <= sets; index += 1) {
    const completed = new Date(started.getTime() + index * 3 * 60 * 1000).toISOString();
    await apiPut(
      request,
      `/v1/training/workouts/${workout.id}/sets/${randomUUID()}`,
      { exercise_id: squat.id, set_index: index, reps, weight_kg: kg, completed_at: completed },
      token,
    );
  }
  await apiPost(request, `/v1/training/workouts/${workout.id}/finish`, {}, token);
  return workout.id;
}

/** Unique per call and per run, so the specs can run again on the same database. */
export function uniqueEmail(prefix: string): string {
  return `e2e-${prefix}-${Date.now()}-${randomUUID().slice(0, 8)}@example.com`;
}

export const USER_PASSWORD = "e2e-user-password-1";

/** One fake client address per registration: the API allows a few sign-ups per address and hour. */
function fakeAddress(): Record<string, string> {
  const byte = () => Math.floor(Math.random() * 250) + 1;
  return { "X-Forwarded-For": `10.${byte()}.${byte()}.${byte()}` };
}

export interface Invite {
  code: string;
  url: string;
}

export async function createInvite(request: APIRequestContext, note = "e2e"): Promise<Invite> {
  return apiPost<Invite>(request, "/v1/admin/invites", { note });
}

/** A fresh account (owner invite → register on the API) and an API session for it. */
export async function createUser(request: APIRequestContext, prefix = "user", timezone = "Europe/Berlin"): Promise<User> {
  const invite = await createInvite(request, `e2e ${prefix}`);
  const email = uniqueEmail(prefix);
  const registered = await request.post(`${API_URL}/v1/auth/register`, {
    data: { email, password: USER_PASSWORD, invite_code: invite.code, timezone },
    headers: fakeAddress(),
  });
  expect(registered.ok(), `register → ${registered.status()}: ${await registered.text()}`).toBeTruthy();
  const { token, id } = await apiSession(request, { email, password: USER_PASSWORD });
  return { id, email, password: USER_PASSWORD, token };
}

/** Sign in on the API: a session token (and the user id) for `apiGet`/`apiPost` as that user. */
export async function apiSession(
  request: APIRequestContext,
  user: { email: string; password: string },
): Promise<{ token: string; id: number }> {
  const session = await request.post(`${API_URL}/v1/auth/login`, { data: user, headers: fakeAddress() });
  expect(session.ok(), `login → ${session.status()}`).toBeTruthy();
  const { token, user: me } = (await session.json()) as { token: string; user: { id: number } };
  return { token, id: me.id };
}

/** The theme cookie the server renders `html.<theme>` from (no flash, no JS needed). */
export async function setTheme(page: Page, theme: Theme): Promise<void> {
  await page.context().addCookies([{ name: "theme", value: theme, url: BASE_URL }]);
}

/**
 * axe-core with every rule on the current page; `what` names the page in the failure. Soft: the
 * test goes on and reports every page's violations at the end.
 */
export async function expectNoAxe(page: Page, what: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze();
  const found = results.violations.map((v) => `${v.id} (${v.impact ?? "?"}): ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
  expect.soft(found, `axe on ${what}`).toEqual([]);
}

/** The page does not scroll sideways at the current viewport (soft, like `expectNoAxe`). */
export async function noHorizontalScroll(page: Page, what = "page"): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect.soft(overflow, `${what} scrolls sideways`).toBeLessThanOrEqual(0);
}

/**
 * The toast with `text`. Never `getByText` for a toast: Radix also copies its text into a hidden
 * live region, so the text is on the page twice and a strict locator fails.
 */
export function toast(page: Page, text: string | RegExp): Locator {
  return page.getByTestId("toast").filter({ hasText: text });
}

/** The signed-in app's not-found page. */
export async function expectNotFound(page: Page): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Back to Today" })).toBeVisible();
}

/**
 * P9.8: weigh-ins and a body fat, a program with two versions, for a fresh made-up user through
 * the public API (the e2e's own setup, ADR 0035: nothing of another spec's).
 */
export async function seedHub(request: APIRequestContext, user: User): Promise<{ programId: number; programName: string }> {
  const weights = [82.4, 82.1, 81.9, 82.0, 81.6, 81.4, 81.2];
  for (const [i, kg] of weights.entries()) {
    const at = new Date(Date.now() - (weights.length - i) * 2 * DAY_MS).toISOString();
    await apiPut(request, "/v1/body/measurements", { kind: "weight", value: kg, measured_at: at }, user.token);
  }
  await apiPut(request, "/v1/body/measurements", { kind: "body_fat_pct", value: 18.6, measured_at: new Date(Date.now() - DAY_MS).toISOString() }, user.token);
  const { items } = await apiGet<{ items: { id: number; slug: string }[] }>(request, "/v1/training/exercises", {}, user.token);
  const id = (slug: string) => {
    const exercise = items.find((e) => e.slug === slug);
    if (!exercise) throw new Error(`the exercise library has no ${slug}`);
    return exercise.id;
  };
  const planned = (slug: string, sets: number) => ({ exercise_id: id(slug), sets, rep_min: 8, rep_max: 12, rest_seconds: 90, progression: "double", start_weight_kg: null });
  const programName = "Hub Upper/Lower";
  const body = (sets: number) => ({
    name: programName,
    goal: "hypertrophy",
    weeks: 8,
    days: [
      { name: "Upper", exercises: [planned("bench-press", sets)] },
      { name: "Lower", exercises: [planned("back-squat", 3)] },
    ],
  });
  const created = await apiPost<{ id: number }>(request, "/v1/training/programs", body(3), user.token);
  // Version 2: one more set of bench presses.
  await apiPut(request, `/v1/training/programs/${created.id}`, body(4), user.token);
  return { programId: created.id, programName };
}

/** P9.20: the bytes of one piece of an import's upload, as the API cuts them (`PIECE_BYTES`). */
export const PIECE_BYTES = 8_388_608;

/**
 * P9.20: how long the worker may take to read the made-up export of `scripts/web_e2e.sh` (600,000
 * records, an XML of about 184 MB), from `queued` to `done`, with the page's poll of 5 s on top. Measured
 * on 2026-12-20 on the owner's machine: 10.6 s, the read alone on the worker; about ten times that.
 */
export const HEALTH_READ_MS = 120_000;

/**
 * P9.20: the made-up Health export that `scripts/web_e2e.sh` makes (`E2E_HEALTH_EXPORT`), three pieces
 * long. Never anybody's real export.
 */
export function healthExport(): { path: string; size: number } {
  const path = process.env.E2E_HEALTH_EXPORT ?? "";
  if (!path) throw new Error("E2E_HEALTH_EXPORT names no file: scripts/web_e2e.sh makes the made-up export");
  const { size } = statSync(path);
  if (size <= 2 * PIECE_BYTES || size > 3 * PIECE_BYTES) throw new Error(`the made-up export is not three pieces: ${size} bytes`);
  return { path, size };
}

/** P9.20: a file of the name the Health app gives, that is no zip (the read fails with `not_a_zip`). */
export const NOT_A_ZIP = Buffer.from("A made-up file that is no zip.\n".repeat(64));

/** P9.20: an import opened through the API as `user`, with the token its open answers once. */
export async function openImport(request: APIRequestContext, user: User, size: number): Promise<ImportOpened> {
  return apiPost<ImportOpened>(request, "/v1/me/apple-health/imports", { size }, user.token);
}

/** P9.20: the first `count` pieces of `body` sent to the import's own address, as the page sends them. */
export async function sendPieces(request: APIRequestContext, opened: ImportOpened, body: Buffer, count = Number.POSITIVE_INFINITY): Promise<void> {
  for (let start = 0, sent = 0; start < body.length && sent < count; start += opened.piece_bytes, sent += 1) {
    const piece = body.subarray(start, Math.min(start + opened.piece_bytes, body.length));
    const answer = await request.put(`${opened.upload_url}/pieces/${start}`, { data: piece, headers: { Authorization: opened.authorization } });
    expect(answer.status(), `PUT piece ${start} → ${answer.status()}: ${await answer.text()}`).toBe(200);
  }
}

/** P9.20: one import of `user` as the API answers it. */
export async function readImport(request: APIRequestContext, user: User, id: number): Promise<HealthImport> {
  return apiGet<HealthImport>(request, `/v1/me/apple-health/imports/${id}`, {}, user.token);
}

/** P9.20: waits until the worker has read the import to its end, or to a fault; the import then. */
export async function importRead(request: APIRequestContext, user: User, id: number, timeout = HEALTH_READ_MS): Promise<HealthImport> {
  await expect
    .poll(async () => (await readImport(request, user, id)).state, { timeout, intervals: [1_000], message: `the read of import ${id}` })
    .toMatch(/^(done|failed)$/);
  return readImport(request, user, id);
}
