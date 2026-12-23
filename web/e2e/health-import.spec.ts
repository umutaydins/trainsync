/**
 * P9.20 against the compose stack: the import of a Health export on `/me/health`, reached from Me by
 * its link. The made-up export of `scripts/web_e2e.sh` (`E2E_HEALTH_EXPORT`, three pieces) goes from
 * the browser straight to the API's `PUBLIC_API_BASE_URL`, never through the BFF (brief Fixed 1), and
 * the web's origin is the API's `DASHBOARD_PUBLIC_URL`, so the API's own CORS answers each piece. Each
 * test has a user of its own (one import may be open per user, three opened a day).
 *
 * Pieces are broken off with `page.route`. While a page has a route, Playwright answers the browser's
 * CORS preflights itself; "a file that is no zip" has none, so there the API's own preflight lets the
 * piece through.
 */
import { closeSync, openSync, readSync } from "node:fs";

import { expect, test, type Page, type Request, type Route } from "@playwright/test";

import type { ImportCounts } from "@/features/health/types";

import {
  BASE_URL,
  HEALTH_READ_MS,
  NOT_A_ZIP,
  PIECE_BYTES,
  THEMES,
  apiGet,
  createUser,
  expectNoAxe,
  healthExport,
  login,
  readImport,
  setTheme,
  settled,
  type User,
} from "./support";

// Animations off: axe must not judge a colour halfway through a fade.
test.use({ reducedMotion: "reduce" });

const FILE_LABEL = "Health export (zip)";
const SEND = "Send to trainsync";
const CANCEL = "Cancel the import";

/** A request of the page, with its `Authorization` as the browser sent it. */
interface Sent {
  method: string;
  url: URL;
  authorization: Promise<string | null>;
  body: string | null;
}

/** Records every request the page makes from now on. */
function watch(page: Page): Sent[] {
  const sent: Sent[] = [];
  page.on("request", (request: Request) => {
    sent.push({
      method: request.method(),
      url: new URL(request.url()),
      authorization: request.headerValue("authorization").catch(() => null),
      // A piece's body is a slice of a file, which the browser does not hand over: only text bodies.
      body: request.url().includes("/pieces/") ? null : request.postData(),
    });
  });
  return sent;
}

const PIECE_PATH = /^\/v1\/health\/imports\/(\d+)\/pieces\/(\d+)$/;

function isPiece(url: URL): boolean {
  return PIECE_PATH.test(url.pathname);
}

/** The byte a piece starts at, from its address. */
function startOf(url: string | URL): number {
  const match = PIECE_PATH.exec(new URL(url).pathname);
  if (!match) throw new Error(`no piece: ${String(url)}`);
  return Number(match[2]);
}

function importIdOf(url: URL): number {
  const match = /^\/v1\/health\/imports\/(\d+)/.exec(url.pathname);
  if (!match) throw new Error(`no upload address: ${url.href}`);
  return Number(match[1]);
}

/** The requests to the upload's own address (pieces and state reads). */
function toUpload(sent: Sent[], origin: string): Sent[] {
  return sent.filter((s) => s.url.origin === origin && s.url.pathname.startsWith("/v1/health/imports/"));
}

function puts(sent: Sent[]): Sent[] {
  return sent.filter((s) => s.method === "PUT");
}

/** The origin the browser sends the pieces to: the API's `PUBLIC_API_BASE_URL`, as its status names it. */
async function uploadOrigin(page: Page, user: User): Promise<string> {
  const status = await apiGet<{ url: string }>(page.request, "/v1/me/apple-health", {}, user.token);
  const origin = new URL(status.url).origin;
  expect(origin, "the upload goes to the API, not to the web").not.toBe(new URL(BASE_URL).origin);
  return origin;
}

/** Me → Apple Health, by the link. */
async function openHealth(page: Page): Promise<void> {
  await page.goto("/me");
  await settled(page);
  await page.getByRole("link", { name: /Apple Health/ }).first().click();
  await expect(page).toHaveURL(/\/me\/health$/);
  await expect(page.getByTestId("health-import")).toBeVisible();
}

/** The bytes [start, end) of a file, read on the test's side. */
function bytesOf(path: string, start: number, end: number): Buffer {
  const buffer = Buffer.alloc(end - start);
  const fd = openSync(path, "r");
  try {
    readSync(fd, buffer, 0, buffer.length, start);
  } finally {
    closeSync(fd);
  }
  return buffer;
}

/** A size as the page shows it in English: decimal MB with one decimal. */
function mb(bytes: number): string {
  return new Intl.NumberFormat("en", { style: "unit", unit: "megabyte", unitDisplay: "short", minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(bytes / 1e6);
}

/** Something a route handler or another page does, awaited by the test. */
function signal(): { fire: () => void; fired: Promise<void> } {
  let fire = (): void => undefined;
  const fired = new Promise<void>((resolve) => {
    fire = resolve;
  });
  return { fire, fired };
}

const SAMPLE_NAMES: Record<string, string> = {
  weight: "Weight",
  body_fat_pct: "Body fat",
  lean_mass_kg: "Lean body mass",
  height_cm: "Height",
  bmi: "BMI",
  resting_hr: "Resting heart rate",
};
const TOTAL_NAMES: Record<string, string> = { steps: "Steps", active_kcal: "Active energy" };

function count(value: number): string {
  return value.toLocaleString("en-US");
}

/** The lines of "What came in" as the page writes them in English, in the API's order of the kinds. */
function countLines(counts: ImportCounts | undefined): string[] {
  const samples = Object.entries(SAMPLE_NAMES).flatMap(([kind, name]) => {
    const value = counts?.samples?.[kind];
    return value ? [`${name}: ${count(value.inserted)} new, ${count(value.known)} already there`] : [];
  });
  const totals = Object.entries(TOTAL_NAMES).flatMap(([kind, name]) => {
    const value = counts?.totals?.[kind];
    const days = value?.days === 1 ? "1 day" : `${count(value?.days ?? 0)} days`;
    return value ? [`${name}: ${days}: ${count(value.inserted)} new, ${count(value.updated)} raised to the file's larger total`] : [];
  });
  return [...samples, ...totals];
}

/**
 * The trace check of brief Fixed 3 in a real browser: each secret, without its `Bearer ` prefix and
 * URL-encoded, is in none of the page's HTML, its URL, its window's name, its storages or its cookies,
 * and in no request to another address than the upload's.
 */
async function nowhere(page: Page, secrets: string[], others: Sent[], when: string): Promise<void> {
  const html = await page.content();
  const stored = await page.evaluate(() => ({ local: JSON.stringify({ ...localStorage }), session: JSON.stringify({ ...sessionStorage }), name: window.name }));
  const cookies = JSON.stringify(await page.context().cookies());
  for (const secret of secrets) {
    for (const form of [secret, encodeURIComponent(secret)]) {
      expect(html, `the page's HTML ${when}`).not.toContain(form);
      expect(page.url(), `the URL ${when}`).not.toContain(form);
      expect(stored.name, `window.name ${when}`).not.toContain(form);
      expect(stored.local, `localStorage ${when}`).not.toContain(form);
      expect(stored.session, `sessionStorage ${when}`).not.toContain(form);
      expect(cookies, `the cookies ${when}`).not.toContain(form);
      for (const other of others) {
        expect(other.url.href, `the address of ${other.method} ${other.url.pathname}`).not.toContain(form);
        expect((await other.authorization) ?? "", `the Authorization of ${other.method} ${other.url.pathname}`).not.toContain(form);
        expect(other.body ?? "", `the body of ${other.method} ${other.url.pathname}`).not.toContain(form);
      }
    }
  }
}

/** The secrets the page sent to the upload's address, without `Bearer `. */
async function secretsOf(upload: Sent[]): Promise<string[]> {
  const values = await Promise.all(upload.map((s) => s.authorization));
  const secrets = [...new Set(values.map((value) => (value ?? "").replace(/^Bearer /, "")))];
  for (const secret of secrets) expect(secret.length, "a secret sent to the upload's address").toBeGreaterThanOrEqual(20);
  return secrets;
}

test("from Me: a made-up export goes in pieces straight to the API, a piece broken off goes on from the server's count, and the read ends with its counts", async ({ page, request }) => {
  test.setTimeout(HEALTH_READ_MS + 120_000);
  const file = healthExport();
  const user = await createUser(request, "import");
  const origin = await uploadOrigin(page, user);
  const sent = watch(page);
  const secondBroken = signal();
  const thirdLost = signal();
  let secondTries = 0;
  let third: { status: number; state: unknown } | null = null;
  await page.route(isPiece, async (route: Route) => {
    const start = startOf(route.request().url());
    if (start === PIECE_BYTES && secondTries++ === 0) {
      // The second piece's first try never reaches the API.
      await route.abort("connectionreset");
      secondBroken.fire();
      return;
    }
    if (start === 2 * PIECE_BYTES && third === null) {
      // The third piece is stored by the API and its answer lost on the way back. Its body is the
      // file's last piece as the page cuts it: Playwright hands no body read from a file to `fetch`.
      const answer = await route.fetch({ postData: bytesOf(file.path, start, file.size) });
      third = { status: answer.status(), state: ((await answer.json()) as { state?: unknown }).state };
      await route.abort("connectionreset");
      thirdLost.fire();
      return;
    }
    await route.continue();
  });

  await login(page, user);
  await openHealth(page);
  const block = page.getByTestId("health-import");
  await page.getByLabel(FILE_LABEL).setInputFiles(file.path);
  await expect(block).toContainText(`File of ${mb(file.size)}`);
  await page.getByRole("button", { name: SEND }).click();

  await test.step("the second piece breaks off before the API: the page tries again from the server's count", async () => {
    await secondBroken.fired;
    await expect(page.getByText("The upload was interrupted. Trying again in 2 s.")).toBeVisible();
  });
  await test.step("the third piece is stored and its answer lost: the page asks the server, which has the whole file", async () => {
    await thirdLost.fired;
    expect(third, "the API's answer to the third piece").toEqual({ status: 200, state: "queued" });
    await expect(page.getByText("The upload was interrupted. Trying again in 2 s.")).toBeVisible();
    await expect(block).toHaveAttribute("data-view", /^(queued|reading)$/);
  });
  const result = page.getByTestId("health-import-result");
  await test.step("the read, then its end", async () => {
    await expect(block).toContainText(/The whole file has arrived and waits to be read\.|trainsync reads the file: /);
    await expect(result).toHaveAttribute("data-state", "done", { timeout: HEALTH_READ_MS });
  });

  const upload = toUpload(sent, origin);
  const id = importIdOf(upload[0]!.url);
  await test.step("every piece went to the API's address, none through the BFF, the broken one again from its start, no fourth", async () => {
    const pieces = puts(sent);
    for (const piece of pieces) expect(piece.url.origin, `${piece.url.href} goes to the API`).toBe(origin);
    expect(pieces.map((piece) => startOf(piece.url))).toEqual([0, PIECE_BYTES, PIECE_BYTES, 2 * PIECE_BYTES]);
    expect(upload.filter((s) => s.method === "GET"), "a state read after each break").toHaveLength(2);
    expect(sent.filter((s) => s.url.origin === new URL(BASE_URL).origin && s.url.pathname.includes("/v1/health/")), "no request of the upload through the web").toEqual([]);
  });

  await test.step("the counts on the page are the API's, in the form shown", async () => {
    const done = await readImport(request, user, id);
    expect(done.state).toBe("done");
    const lines = countLines(done.counts);
    expect(lines.length, "the made-up export stores samples and totals").toBeGreaterThan(2);
    await expect(page.getByTestId("health-import-kinds").locator("li")).toHaveText(lines);
    await expect(page.getByTestId("health-import-totals-note")).toBeVisible();
    const repeats = done.counts?.repeats ?? 0;
    expect(repeats, "the made-up export repeats records").toBeGreaterThan(0);
    await expect(page.getByTestId("health-import-counts")).toContainText(`${count(repeats)} records repeated another one exactly, apart from the device, and were counted once.`);
  });

  await test.step("the import's secret is nowhere after done and after a reload; axe on the done state", async () => {
    const secrets = await secretsOf(upload);
    expect(secrets, "one token for the whole upload").toHaveLength(1);
    const others = sent.filter((s) => !upload.includes(s));
    await nowhere(page, secrets, others, "after done");
    await expectNoAxe(page, "/me/health, an import done");
    await page.reload();
    await settled(page);
    await expect(result).toHaveAttribute("data-state", "done");
    await nowhere(page, secrets, sent.filter((s) => !upload.includes(s)), "after a reload");
  });
});

test("a reload in the middle goes on with a new token from the server's count", async ({ page, request }) => {
  test.setTimeout(HEALTH_READ_MS + 120_000);
  const file = healthExport();
  const user = await createUser(request, "import-reload");
  const origin = await uploadOrigin(page, user);
  const sent = watch(page);
  const held = signal();
  let holding: Route | null = null;
  let hold = true;
  await page.route(isPiece, async (route: Route) => {
    if (hold && startOf(route.request().url()) === PIECE_BYTES) {
      // The second piece is held until the page is reloaded, which ends it.
      hold = false;
      holding = route;
      held.fire();
      return;
    }
    await route.continue();
  });

  await login(page, user);
  await openHealth(page);
  await page.getByLabel(FILE_LABEL).setInputFiles(file.path);
  await page.getByRole("button", { name: SEND }).click();
  await held.fired;
  const before = puts(sent);
  expect(before.map((piece) => startOf(piece.url))).toEqual([0, PIECE_BYTES]);
  const oldToken = (await before[0]!.authorization) ?? "";
  const id = importIdOf(before[0]!.url);
  const uploadUrl = `${origin}/v1/health/imports/${id}`;

  const block = page.getByTestId("health-import");
  await test.step("after the reload: one piece arrived, the same file goes on", async () => {
    const mark = sent.length;
    await page.reload();
    await settled(page);
    await (holding as Route | null)?.abort().catch(() => undefined);
    await expect(block).toHaveAttribute("data-view", "resume");
    await expect(block).toContainText(`An upload is under way: ${mb(PIECE_BYTES)} of ${mb(file.size)} arrived.`);
    await page.getByLabel(FILE_LABEL).setInputFiles(file.path);
    await page.getByRole("button", { name: "Go on" }).click();
    await expect.poll(() => puts(sent.slice(mark)).length).toBeGreaterThan(0);
    const token = sent.slice(mark).filter((s) => s.method === "POST" && s.url.pathname === `/api/ts/v1/me/apple-health/imports/${id}/token`);
    expect(token, "a new token through the BFF").toHaveLength(1);
    const first = puts(sent.slice(mark))[0]!;
    expect(startOf(first.url), "the first piece after the reload").toBe(PIECE_BYTES);
    const newToken = (await first.authorization) ?? "";
    expect(newToken).toMatch(/^Bearer \S{20,}$/);
    expect(newToken, "the piece goes with the new token").not.toBe(oldToken);
    const refused = await request.get(uploadUrl, { headers: { Authorization: oldToken } });
    expect(refused.status(), "the old token stops at the new one").toBe(401);
  });

  const result = page.getByTestId("health-import-result");
  await expect(result).toHaveAttribute("data-state", "done", { timeout: HEALTH_READ_MS });
  const pieces = puts(sent);
  expect(pieces.map((piece) => startOf(piece.url))).toEqual([0, PIECE_BYTES, PIECE_BYTES, 2 * PIECE_BYTES]);
  for (const piece of pieces) expect(piece.url.origin).toBe(origin);

  await test.step("neither secret is anywhere after done and after a reload", async () => {
    const upload = toUpload(sent, origin);
    const secrets = await secretsOf(upload);
    expect(secrets, "the old and the new token").toHaveLength(2);
    await nowhere(page, secrets, sent.filter((s) => !upload.includes(s)), "after done");
    await page.reload();
    await settled(page);
    await expect(result).toHaveAttribute("data-state", "done");
    await nowhere(page, secrets, sent.filter((s) => !upload.includes(s)), "after a reload");
  });
});

for (const theme of THEMES) {
  test(`a second tab of the same browser sends nothing (${theme})`, async ({ context, page, request }) => {
    const file = healthExport();
    const user = await createUser(request, `import-tabs-${theme}`);
    const origin = await uploadOrigin(page, user);
    await setTheme(page, theme);
    const held: Route[] = [];
    await page.route(isPiece, async (route: Route) => {
      if (startOf(route.request().url()) === PIECE_BYTES) {
        held.push(route);
        return;
      }
      await route.continue();
    });

    await login(page, user);
    await openHealth(page);
    await page.getByLabel(FILE_LABEL).setInputFiles(file.path);
    await page.getByRole("button", { name: SEND }).click();
    await expect.poll(() => held.length, { message: "A's second piece" }).toBe(1);
    await expect(page.getByTestId("health-import")).toHaveAttribute("data-view", "sending");

    const other = await context.newPage();
    const otherSent = watch(other);
    await openHealth(other);
    await expect(other.locator("html")).toHaveClass(new RegExp(`\\b${theme}\\b`));
    await test.step("B shows that another tab sends, offers no Go on, and sends nothing", async () => {
      await expect(other.getByTestId("health-import-otherTab")).toContainText("This upload is being sent from another tab or window of this browser.");
      await expect(other.getByRole("button", { name: "Go on" })).toHaveCount(0);
      await expectNoAxe(page, `/me/health, A sending (${theme})`);
      await expectNoAxe(other, `/me/health, B while another tab sends (${theme})`);
    });

    await test.step("cancelled from B: A's held piece then meets the 401 and A shows the end", async () => {
      await other.getByRole("button", { name: CANCEL }).click();
      await other.getByRole("dialog").getByRole("button", { name: CANCEL }).click();
      await expect(other.getByTestId("health-import-result")).toHaveAttribute("data-state", "cancelled");
      const answer = page.waitForResponse((response) => response.url() === held[0]!.request().url());
      await held[0]!.continue();
      expect((await answer).status(), "A's piece after the cancel").toBe(401);
      await expect(page.getByTestId("health-import-result")).toHaveAttribute("data-state", "cancelled");
    });
    expect(toUpload(otherSent, origin), "B's requests to the upload's address").toEqual([]);
    expect(puts(otherSent)).toEqual([]);
    await other.close();
  });
}

/** The page's own read of its import through the BFF, which the poll makes every 5 s. */
const OWN_READ = /\/api\/ts\/v1\/me\/apple-health\/imports\/\d+$/;

test("two tabs that both offer Go on: the second is refused while the first sends, and the secret is nowhere meanwhile", async ({ context, page, request }) => {
  test.setTimeout(HEALTH_READ_MS + 120_000);
  const file = healthExport();
  const user = await createUser(request, "import-two-tabs");
  const origin = await uploadOrigin(page, user);
  const sent = watch(page);
  const held: Route[] = [];
  let holding = true;
  await page.route(isPiece, async (route: Route) => {
    if (holding && startOf(route.request().url()) === PIECE_BYTES) {
      held.push(route);
      return;
    }
    await route.continue();
  });

  await login(page, user);
  await openHealth(page);
  await page.getByLabel(FILE_LABEL).setInputFiles(file.path);
  await page.getByRole("button", { name: SEND }).click();
  await expect.poll(() => held.length, { message: "A's second piece" }).toBe(1);
  const id = importIdOf(puts(sent)[0]!.url);
  const tokenPath = `/api/ts/v1/me/apple-health/imports/${id}/token`;
  const tokens = (from: Sent[]) => from.filter((s) => s.method === "POST" && s.url.pathname === tokenPath);

  const other = await context.newPage();
  const otherSent = watch(other);
  const reads: Route[] = [];
  const block = page.getByTestId("health-import");
  const otherBlock = other.getByTestId("health-import");
  await test.step("both tabs loaded with nobody sending: each offers Go on", async () => {
    await page.reload();
    await settled(page);
    await held[0]!.abort().catch(() => undefined);
    // B's poll gets no answer from here on, so nothing but the lock can tell B of A.
    await other.route(OWN_READ, async (route: Route) => {
      reads.push(route);
    });
    await openHealth(other);
    for (const [tab, card] of [[page, block], [other, otherBlock]] as const) {
      await expect(card).toHaveAttribute("data-view", "resume");
      await tab.getByLabel(FILE_LABEL).setInputFiles(file.path);
    }
  });

  await test.step("A goes on; B, which still offers it, is refused: no token asked, nothing sent", async () => {
    await page.getByRole("button", { name: "Go on" }).click();
    await expect.poll(() => held.length, { message: "A's second piece again" }).toBe(2);
    await expect(otherBlock).toHaveAttribute("data-view", "resume");
    await other.getByRole("button", { name: "Go on" }).click();
    await expect(otherBlock).toHaveAttribute("data-view", "otherTab");
    await expect(other.getByTestId("health-import-otherTab")).toContainText("This upload is being sent from another tab or window of this browser.");
    expect(tokens(otherSent), "B's requests for a new token").toEqual([]);
    expect(toUpload(otherSent, origin), "B's requests to the upload's address").toEqual([]);
    expect(tokens(sent), "A's requests for a new token").toHaveLength(1);
  });

  await test.step("while A's piece is out, neither secret is in any place of either tab", async () => {
    await expect(block).toHaveAttribute("data-view", "sending");
    const upload = toUpload(sent, origin);
    const secrets = await secretsOf(upload);
    expect(secrets, "the old and the new token").toHaveLength(2);
    await nowhere(page, secrets, sent.filter((s) => !upload.includes(s)), "while A sends");
    await nowhere(other, secrets, otherSent, "of B while A sends");
  });

  await test.step("A's file arrives whole and is read to its end", async () => {
    holding = false;
    await held[1]!.continue();
    await expect(page.getByTestId("health-import-result")).toHaveAttribute("data-state", "done", { timeout: HEALTH_READ_MS });
    expect(puts(sent).map((piece) => startOf(piece.url))).toEqual([0, PIECE_BYTES, PIECE_BYTES, 2 * PIECE_BYTES]);
    expect(toUpload(otherSent, origin), "B's requests to the upload's address").toEqual([]);
    expect(tokens(otherSent), "B's requests for a new token").toEqual([]);
  });
  for (const read of reads) await read.abort().catch(() => undefined);
  await other.close();
});

test("a file that is no zip: one piece, then the read says so and that nothing was stored", async ({ page, request }) => {
  const user = await createUser(request, "import-nozip");
  const origin = await uploadOrigin(page, user);
  const sent = watch(page);
  await login(page, user);
  await openHealth(page);
  await page.getByLabel(FILE_LABEL).setInputFiles({ name: "export.zip", mimeType: "application/zip", buffer: NOT_A_ZIP });
  await page.getByRole("button", { name: SEND }).click();
  const result = page.getByTestId("health-import-result");
  await expect(result).toHaveAttribute("data-state", "failed", { timeout: 60_000 });
  const fault = page.getByTestId("health-import-fault");
  await expect(fault).toContainText("The file could not be read to its end.");
  await expect(fault).toContainText("This file is not a zip. Choose the file that the Health app made, as it is.");
  await expect(fault).toContainText("Nothing of this file was stored.");
  // No route on this page: the browser's own preflight reached the API, and its CORS let the piece go.
  const pieces = puts(sent);
  expect(pieces.map((piece) => [piece.url.origin, startOf(piece.url)])).toEqual([[origin, 0]]);
  await expectNoAxe(page, "/me/health, a file that is no zip");
});

for (const theme of THEMES) {
  test(`sending, trying again, broken off and cancelled (${theme})`, async ({ page, request }) => {
    const file = healthExport();
    const user = await createUser(request, `import-break-${theme}`);
    const origin = await uploadOrigin(page, user);
    // The page's own waits between tries run on a clock the test moves; until then it runs as usual.
    await page.clock.install();
    await setTheme(page, theme);
    const sent = watch(page);
    const held = signal();
    let holding: Route | null = null;
    await page.route(isPiece, async (route: Route) => {
      if (startOf(route.request().url()) === 0) {
        await route.continue();
      } else if (holding === null) {
        // The second piece's first try is held, to look at "sending", then broken off.
        holding = route;
        held.fire();
      } else {
        await route.abort("connectionreset");
      }
    });

    await login(page, user);
    await openHealth(page);
    const block = page.getByTestId("health-import");
    await page.getByLabel(FILE_LABEL).setInputFiles(file.path);
    await page.getByRole("button", { name: SEND }).click();
    await held.fired;
    await test.step("sending", async () => {
      await expect(block).toHaveAttribute("data-view", "sending");
      await expect(block.getByRole("progressbar")).toBeVisible();
      // Piece 1 until the held piece reports its first bytes sent, which it never does here.
      await expect(block).toContainText(/Piece [12] of 3/);
      await expectNoAxe(page, `/me/health, sending (${theme})`);
    });

    await test.step("every try of the second piece breaks off: the waits grow, then the upload stops", async () => {
      // Paused, the page's waits end only when the test moves the clock past them.
      await page.clock.pauseAt(Date.now() + 1_000);
      await (holding as Route | null)?.abort("connectionreset");
      for (const seconds of [2, 4, 8, 16, 30]) {
        await expect(page.getByText(`The upload was interrupted. Trying again in ${seconds} s.`)).toBeVisible();
        if (seconds === 30) {
          // axe runs on the page's timers: the clock goes again for it, the last wait being far longer.
          await page.clock.resume();
          await expectNoAxe(page, `/me/health, trying again (${theme})`);
        }
        await page.clock.runFor(seconds * 1_000);
      }
      await expect(page.getByTestId("health-import-broken")).toContainText(
        `The upload stopped at ${mb(PIECE_BYTES)} of ${mb(file.size)}. Go on: it continues from what trainsync has. If it stops again, check your connection or wait a few minutes.`,
      );
      await expect(block.getByRole("button", { name: "Go on" })).toBeVisible();
      await expectNoAxe(page, `/me/health, broken off (${theme})`);
      const pieces = puts(sent);
      expect(pieces.map((piece) => startOf(piece.url))).toEqual([0, ...Array<number>(6).fill(PIECE_BYTES)]);
      for (const piece of pieces) expect(piece.url.origin).toBe(origin);
    });

    await test.step("cancelled: the page and the API say so", async () => {
      const id = importIdOf(puts(sent)[0]!.url);
      await block.getByRole("button", { name: CANCEL }).click();
      await page.getByRole("dialog").getByRole("button", { name: CANCEL }).click();
      await expect(page.getByTestId("health-import-result")).toHaveAttribute("data-state", "cancelled");
      await expect(page.getByTestId("health-import-result")).toContainText("You cancelled this import. Its file is deleted; what was stored before stays.");
      expect((await readImport(request, user, id)).state).toBe("cancelled");
    });
  });
}
