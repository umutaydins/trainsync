import { act, fireEvent, screen, within, type RenderResult } from "@testing-library/react";
import axe from "axe-core";
import { createTranslator } from "next-intl";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HealthView } from "@/features/health/components/health-view";
import { ImportBlock } from "@/features/health/components/import-block";
import { IMPORT_GUIDE_URL, type AppleHealth, type HealthImport, type ImportFault, type ImportState } from "@/features/health/types";
import { lockName } from "@/features/health/upload/lock";
import { createSecret, type SecretHolder } from "@/features/health/upload/secret";
import { RETRY_DELAYS_MS } from "@/features/health/upload/sender";
import { FAULT_KEEPS, IMPORT_FAULTS, LEFT_OUT_CODES } from "@/features/health/upload/words";
import { POLL_MS } from "@/features/health/use-import-upload";
import type { Locale } from "@/i18n/config";
import { FakeLocks } from "./support/fake-locks";
import { AUTH, AUTH2, COUNTS, DONE, STATUS_URL, UPLOAD_URL, importOf } from "./support/health-import-fixtures";
import { MESSAGES, renderWithIntl } from "./support/intl";
import { nowhere, watch } from "./support/secret-trace";
import { Wire, until, type WireRequest } from "./support/upload-wire";

/**
 * The import of a Health export on `/me/health` (P9.20, plan sections 1, 2, 3 and 6): every state from
 * an answer in both languages with axe; the read followed on Vitest's fake timers (lessons, "Tests",
 * P9.18: one interval per `act`, clicks by `fireEvent`, assertions by `getBy`); one sender at a time;
 * the credential after every way an upload ends; the words of every code. The network is part 2's
 * `Wire` (each request held until the test answers it), the browser's locks part 2's `FakeLocks`.
 */
const NOW = Date.parse("2026-12-20T09:00:00Z");
const SIZE = 2_500_000;
const PIECE = 1_000_000;
const EXPIRES = "2026-12-21T09:00:00Z";
const BFF_LIST = "/api/ts/v1/me/apple-health/imports";
const BFF_IMPORT = `${BFF_LIST}/12`;
const BFF_TOKEN = `${BFF_IMPORT}/token`;
const OPENED = {
  id: 12,
  state: "uploading",
  size: SIZE,
  received: 0,
  piece_bytes: PIECE,
  upload_url: UPLOAD_URL,
  authorization: AUTH,
  expires_at: EXPIRES,
};
const STATUS: AppleHealth = { url: STATUS_URL, token_set: false, token_created_at: null, last_request_at: null, last_data_at: null };

let wire: Wire;
let locks: FakeLocks;
let holders: SecretHolder[];

/** A file whose every byte says which piece it belongs to: piece k holds the value k + 1. */
function fileOf(size = SIZE): File {
  const bytes = new Uint8Array(size);
  for (let i = 0; i < size; i += 1) bytes[i] = Math.floor(i / PIECE) + 1;
  return new File([bytes], "export.zip", { type: "application/zip" });
}

function setLocks(value: FakeLocks | null): void {
  if (value) Object.defineProperty(navigator, "locks", { value: value.asLocks(), configurable: true });
  else Reflect.deleteProperty(navigator, "locks");
}

function block(initial: HealthImport | null, statusUrl = STATUS_URL, now?: () => number): ReactElement {
  return (
    <ImportBlock
      initial={initial}
      statusUrl={statusUrl}
      pollMs={POLL_MS}
      now={now}
      createSecret={() => {
        const holder = createSecret();
        holders.push(holder);
        return holder;
      }}
    />
  );
}

function renderBlock(initial: HealthImport | null, lang: Locale = "en", statusUrl = STATUS_URL, now?: () => number): RenderResult {
  return renderWithIntl(<main>{block(initial, statusUrl, now)}</main>, lang);
}

function upState(received: number, state: ImportState = "uploading") {
  return { id: 12, state, size: SIZE, received, piece_bytes: PIECE, expires_at: EXPIRES };
}

async function flush(): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(0));
}

/** Passes `ms` on the fake clock in one `act`: React commits what the timers started when it ends. */
async function pass(ms: number): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(ms));
}

/** The pending request `method url`, once the page has made it; without moving the clock. */
async function next(method: string, url: string): Promise<WireRequest> {
  let found: WireRequest | undefined;
  await act(async () => {
    await until(() => (found = wire.pending().find((r) => r.method === method && r.url === url)) !== undefined, `${method} ${url}`);
  });
  return found!;
}

/** The pending request to the upload's address or below it. */
async function nextUpload(): Promise<WireRequest> {
  let found: WireRequest | undefined;
  await act(async () => {
    await until(
      () => (found = wire.pending().find((r) => r.url === UPLOAD_URL || r.url.startsWith(`${UPLOAD_URL}/`))) !== undefined,
      "a request to the upload's address",
    );
  });
  return found!;
}

function piece(start: number): Promise<WireRequest> {
  return next("PUT", `${UPLOAD_URL}/pieces/${start}`);
}

async function reply(request: WireRequest, status: number, body?: unknown, headers?: Record<string, string>): Promise<void> {
  await act(async () => request.respond(status, body, headers));
  await flush();
}

async function fail(request: WireRequest): Promise<void> {
  await act(async () => request.fail());
  await flush();
}

function chooseFile(file: File, scope: Pick<typeof screen, "getByLabelText"> = screen): void {
  fireEvent.change(scope.getByLabelText("Health export (zip)"), { target: { files: [file] } });
}

/** Chooses a file, sends it: the open answered with `OPENED`. */
async function startUpload(scope: Pick<typeof screen, "getByLabelText" | "getByRole"> = screen, file = fileOf()): Promise<File> {
  chooseFile(file, scope);
  fireEvent.click(scope.getByRole("button", { name: "Send to trainsync" }));
  const open = await next("POST", BFF_LIST);
  expect(open.body).toBe(JSON.stringify({ size: file.size }));
  await reply(open, 201, OPENED);
  return file;
}

/** Answers each piece from `from` with the count at its end, until the file is there. */
async function sendRest(from: number): Promise<void> {
  for (let start = from; start < SIZE; start += PIECE) {
    const end = Math.min(start + PIECE, SIZE);
    await reply(await piece(start), 200, upState(end, end === SIZE ? "queued" : "uploading"));
  }
}

/** Fails the request to the upload's address in flight, then each read after the waits, until the loop breaks off. */
async function failUntilBroken(): Promise<void> {
  for (const delay of [0, ...RETRY_DELAYS_MS]) {
    if (delay > 0) await pass(delay);
    await fail(await nextUpload());
  }
}

function held(): (string | null)[] {
  return holders.map((holder) => holder.get());
}

function trace(authorizations: string[]): void {
  nowhere(authorizations, { wire, uploadUrl: UPLOAD_URL });
}

async function confirmCancel(): Promise<WireRequest> {
  fireEvent.click(screen.getByRole("button", { name: "Cancel the import" }));
  const dialog = screen.getByRole("dialog", { name: "Cancel the import?" });
  expect(dialog).toHaveTextContent("Its token stops, a read in progress stops, and its file is deleted. What was stored before stays.");
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel the import" }));
  return next("DELETE", BFF_IMPORT);
}

/** axe on the page as it stands, on real timers (axe waits on its own). */
async function axeHere(): Promise<string[]> {
  vi.useRealTimers();
  const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false } } });
  return result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

function translate(lang: Locale) {
  return createTranslator({ locale: lang, messages: MESSAGES[lang], namespace: "health.import", timeZone: "UTC" });
}

function sizeIn(lang: Locale, bytes: number): string {
  const [value, unit] = bytes >= 1e9 ? [bytes / 1e9, "gigabyte"] : bytes >= 1e6 ? [bytes / 1e6, "megabyte"] : [bytes / 1e3, "kilobyte"];
  return new Intl.NumberFormat(lang, { style: "unit", unit, unitDisplay: "short", minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value);
}

function timeIn(lang: Locale, time: string | number): string {
  return new Intl.DateTimeFormat(lang, { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" }).format(new Date(time));
}

beforeEach(() => {
  wire = new Wire();
  wire.install();
  locks = new FakeLocks();
  setLocks(locks);
  // Desktop: ResponsiveSheet renders a dialog.
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  watch();
  holders = [];
});

afterEach(() => {
  vi.useRealTimers();
  setLocks(null);
});

describe("the import's states, from an answer, in en and tr (plan section 1)", () => {
  const T = { en: translate("en"), tr: translate("tr") };
  const READING = importOf({ state: "reading", size: SIZE, received: SIZE, read: 750_000, uploaded_at: "2026-12-20T09:05:00Z", started_at: "2026-12-20T09:05:01Z" });
  const RESUME = importOf({ size: SIZE, received: PIECE });
  const cases: [string, HealthImport | null, (lang: Locale) => string[]][] = [
    ["nothing open", null, (lang) => [T[lang]("howTo"), T[lang]("deleted"), T[lang]("howToLink")]],
    [
      "uploading, going on after a reload",
      RESUME,
      (lang) => [T[lang]("resume", { received: sizeIn(lang, PIECE), size: sizeIn(lang, SIZE), time: timeIn(lang, EXPIRES) })],
    ],
    ["queued", importOf({ state: "queued", size: SIZE, received: SIZE }), (lang) => [T[lang]("state.queued")]],
    ["reading", READING, (lang) => [T[lang]("state.reading", { read: sizeIn(lang, 750_000), size: sizeIn(lang, SIZE) })]],
    [
      "done",
      DONE,
      (lang) => [T[lang]("state.done", { time: timeIn(lang, DONE.finished_at!) }), T[lang]("counts.title"), T[lang]("totalsNote"), T[lang]("another")],
    ],
    [
      "failed, the samples kept",
      importOf({ state: "failed", error: "damaged_ios16", counts: { samples: { weight: { inserted: 410, known: 0 } }, totals: {}, repeats: 0, left_out: {} } }),
      (lang) => [T[lang]("state.failed"), T[lang]("fault.damaged_ios16"), T[lang]("keeps.samples"), T[lang]("counts.title")],
    ],
    ["failed, nothing kept", importOf({ state: "failed", error: "not_a_zip" }), (lang) => [T[lang]("state.failed"), T[lang]("fault.not_a_zip"), T[lang]("keeps.nothing")]],
    [
      "failed on the system's side",
      importOf({ state: "failed", error: "worker_stopped", counts: COUNTS }),
      (lang) => [T[lang]("fault.worker_stopped"), T[lang]("keeps.stopped_counts"), T[lang]("totalsNote")],
    ],
    ["cancelled, with counts", importOf({ state: "cancelled", counts: COUNTS }), (lang) => [T[lang]("state.cancelled"), T[lang]("counts.title")]],
    ["expired", importOf({ state: "expired" }), (lang) => [T[lang]("state.expired")]],
  ];

  it.each(cases.flatMap(([name, imp, texts]) => (["en", "tr"] as const).map((lang) => [name, lang, imp, texts] as const)))(
    "%s (%s): its words, axe-clean",
    async (_, lang, imp, texts) => {
      renderWithIntl(<main>{<HealthView status={STATUS} imports={{ imports: imp ? [imp] : [] }} />}</main>, lang);
      await act(async () => undefined);
      const card = screen.getByTestId("health-import");
      for (const text of texts(lang)) expect(card.textContent, text).toContain(text);
      expect(await axeHere()).toEqual([]);
    },
  );

  it("nothing open: the form, the link to the guide, Send only once a file of more than 0 bytes is chosen", () => {
    renderBlock(null);
    expect(screen.getByRole("link", { name: "How to make the file" })).toHaveAttribute("href", IMPORT_GUIDE_URL);
    const input = screen.getByLabelText("Health export (zip)");
    expect(input).toHaveAttribute("type", "file");
    expect(input).toHaveAttribute("accept", ".zip,application/zip");
    const send = screen.getByRole("button", { name: "Send to trainsync" });
    expect(send).toBeDisabled();
    chooseFile(new File([], "export.zip"));
    expect(send).toBeDisabled();
    chooseFile(fileOf(1_500_000));
    expect(screen.getByText("File of 1.5 MB")).toBeInTheDocument();
    expect(send).toBeEnabled();
  });

  it("done: the counts of each kind and code the answer holds, in the API's order", () => {
    renderBlock(DONE);
    const kinds = within(screen.getByTestId("health-import-kinds")).getAllByRole("listitem").map((li) => li.textContent);
    expect(kinds).toEqual([
      "Weight: 1,460 new, 12 already there",
      "Body fat: 1,452 new, 12 already there",
      "Resting heart rate: 2,810 new, 0 already there",
      "Steps: 3,650 days: 3,610 new, 6 raised to the file's larger total",
      "Active energy: 1 day: 1 new, 0 raised to the file's larger total",
    ]);
    const counts = screen.getByTestId("health-import-counts");
    expect(counts).toHaveTextContent("41,230 records repeated another one exactly, apart from the device, and were counted once.");
    const leftOut = screen.getByTestId("health-import-left-out");
    expect(leftOut).toHaveTextContent("3 records were not stored:");
    expect(within(leftOut).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "2 in a unit trainsync does not take for their kind",
      "1 of a day before 1900 or after tomorrow, in your time zone",
    ]);
    expect(screen.getByTestId("health-import-result")).toHaveTextContent("Read to its end on Dec 20, 2026, 9:07 AM.");
  });

  it("done with nothing in it says so, and nothing about totals", () => {
    renderBlock(importOf({ ...DONE, counts: { samples: {}, totals: {}, repeats: 0, left_out: {} } }));
    expect(screen.getByTestId("health-import-counts")).toHaveTextContent("No sample and no total came in.");
    expect(screen.queryByTestId("health-import-totals-note")).not.toBeInTheDocument();
    expect(screen.queryByTestId("health-import-left-out")).not.toBeInTheDocument();
  });

  it("reading: a bar of the bytes read", () => {
    renderBlock(READING);
    const bar = screen.getByRole("progressbar", { name: "trainsync reads the file: 750.0 kB of 2.5 MB." });
    expect(bar).toHaveAttribute("aria-valuenow", "30");
    expect(screen.getByRole("button", { name: "Cancel the import" })).toBeInTheDocument();
  });

  it("Import another file brings back the form under the result, and opens nothing", () => {
    renderBlock(DONE);
    expect(screen.queryByLabelText("Health export (zip)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Import another file" }));
    expect(screen.getByLabelText("Health export (zip)")).toBeInTheDocument();
    expect(screen.getByTestId("health-import-result")).toHaveTextContent("Read to its end on");
    expect(wire.requests).toEqual([]);
  });
});

describe("what the totals can get wrong (Fixed 6)", () => {
  const NOTE =
    "A day's steps and active energy are those of the one device or app that counted the most that day, so they can differ from the Health app's: a day split between two devices, such as the phone in the morning and the watch in the afternoon, can come out lower, and an app that counts more than your other devices can make it higher.";
  const SAMPLES_ONLY = { samples: { weight: { inserted: 3, known: 0 } }, totals: {}, repeats: 0, left_out: {} };
  const WITH_TOTALS = { ...SAMPLES_ONLY, totals: { steps: { days: 2, inserted: 2, updated: 0 } } };

  it.each([
    ["done with totals", importOf({ state: "done", finished_at: "2026-12-20T09:07:19Z", counts: WITH_TOTALS }), true],
    ["done without totals", importOf({ state: "done", finished_at: "2026-12-20T09:07:19Z", counts: SAMPLES_ONLY }), false],
    ["failed with totals", importOf({ state: "failed", error: "worker_stopped", counts: WITH_TOTALS }), true],
    ["cancelled with totals", importOf({ state: "cancelled", counts: WITH_TOTALS }), true],
    ["cancelled without totals", importOf({ state: "cancelled", counts: SAMPLES_ONLY }), false],
  ] as const)("%s: shown beside the totals, never hidden", (_, imp, shown) => {
    renderBlock(imp);
    if (shown) {
      expect(screen.getByTestId("health-import-totals-note")).toHaveTextContent(NOTE);
      expect(screen.getByTestId("health-import-totals-note")).toBeVisible();
    } else {
      expect(document.body.textContent).not.toContain("counted the most that day");
    }
  });
});

describe("the words of every fault and left-out code, in en and tr (Fixed 5)", () => {
  it.each(["en", "tr"] as const)("every fault says what happened and what it keeps (%s)", (lang) => {
    const T = translate(lang);
    for (const fault of IMPORT_FAULTS) {
      const { unmount } = renderBlock(importOf({ state: "failed", error: fault as ImportFault }), lang);
      const box = screen.getByTestId("health-import-fault");
      expect(box.textContent, fault).toContain(T("state.failed"));
      expect(box.textContent, fault).toContain(T(`fault.${fault}`));
      expect(box.textContent, fault).toContain(T(`keeps.${FAULT_KEEPS[fault]}`));
      unmount();
    }
  });

  it("the English words of the faults", () => {
    const expected: Record<string, [string, string]> = {
      not_a_zip: ["This file is not a zip. Choose the file that the Health app made, as it is.", "Nothing of this file was stored."],
      damaged_zip: [
        "The file did not arrive whole, or the zip is damaged or not packed as the Health app packs it. Send the file the Health app made, as it is.",
        "Nothing of this file was stored.",
      ],
      damaged_ios16: [
        "iOS 16.0 and 16.1 write a damaged export. Update iOS and export again.",
        "The samples read before the fault are stored; no total of a day is.",
      ],
      too_deep: [
        "This export is damaged and cannot be read to its end. Export again from the Health app.",
        "The samples read before the fault are stored; no total of a day is.",
      ],
      stopped_too_often: [
        "Reading this file stopped three times, so it is not tried again. Export again; if the same happens, this file cannot be imported yet.",
        "What was stored before reading stopped stays.",
      ],
    };
    for (const [fault, [words, keeps]] of Object.entries(expected)) {
      const { unmount } = renderBlock(importOf({ state: "failed", error: fault as ImportFault }));
      expect(screen.getByTestId("health-import-fault")).toHaveTextContent(`The file could not be read to its end.${words}${keeps}`);
      unmount();
    }
  });

  // Each claim of a read empties the counts, so a read that stopped before it wrote anything has none to
  // show: the usual case of both faults (QA round 1, finding 4).
  const STOPPED = {
    en: ["What was stored before reading stopped stays.", "What was stored before reading stopped stays; the counts below are those of the last read."],
    tr: ["Okuma durmadan önce saklananlar kalır.", "Okuma durmadan önce saklananlar kalır; aşağıdaki sayılar son okumanınkiler."],
  } as const;

  it.each((["stopped_too_often", "worker_stopped"] as const).flatMap((fault) => (["en", "tr"] as const).map((lang) => [fault, lang] as const)))(
    "%s names the counts only when the page shows them (%s)",
    (fault, lang) => {
      const [alone, withCounts] = STOPPED[lang];
      const without = renderBlock(importOf({ state: "failed", error: fault }), lang);
      expect(screen.queryByTestId("health-import-counts")).not.toBeInTheDocument();
      expect(screen.getByTestId("health-import-fault").lastElementChild).toHaveTextContent(new RegExp(`^${alone.replaceAll(".", "\\.")}$`));
      without.unmount();
      renderBlock(importOf({ state: "failed", error: fault, counts: COUNTS }), lang);
      expect(screen.getByTestId("health-import-counts")).toBeInTheDocument();
      expect(screen.getByTestId("health-import-fault").lastElementChild).toHaveTextContent(withCounts);
    },
  );

  it.each(["en", "tr"] as const)("every left-out code has its words, with its count and bound (%s)", (lang) => {
    const T = translate(lang);
    const left_out = Object.fromEntries(LEFT_OUT_CODES.map((code, index) => [code, 1000 + index]));
    renderBlock(importOf({ ...DONE, counts: { samples: {}, totals: {}, repeats: 0, left_out } }), lang);
    const items = within(screen.getByTestId("health-import-left-out"))
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(items).toEqual(LEFT_OUT_CODES.map((code, index) => T(`leftOut.${code}`, { count: 1000 + index, max: code === "too_many_sources" ? 1000 : 500000 })));
    if (lang === "en") {
      expect(items.at(-2)).toBe("1,007 of steps or active energy from the sources after the first 1,000");
      expect(items.at(-1)).toBe("1,008 samples after the first 500,000 of a file");
    }
  });
});

describe("following the read (plan section 1, fake timers)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
  });

  function reads(): WireRequest[] {
    return wire.requests.filter((r) => r.method === "GET" && r.url === BFF_IMPORT);
  }

  it("asks every POLL_MS while queued and reading, shows the counts once done, and stops", async () => {
    renderBlock(importOf({ state: "queued", size: SIZE, received: SIZE }));
    expect(screen.getByText("The whole file has arrived and waits to be read.")).toBeInTheDocument();
    await pass(POLL_MS - 1);
    expect(reads()).toHaveLength(0);
    await pass(1);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "reading", size: SIZE, received: SIZE, read: 750_000 }));
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "30");
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, DONE);
    expect(screen.getByTestId("health-import-counts")).toBeInTheDocument();
    expect(reads()).toHaveLength(2);
    await pass(2 * POLL_MS);
    expect(reads()).toHaveLength(2);
  });

  it("stops at once on an ended state read on the first tick", async () => {
    renderBlock(importOf({ state: "reading", size: SIZE, received: SIZE, read: 100 }));
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "expired" }));
    expect(screen.getByText("The upload did not end within 24 hours of its start, so the import ended and its file was deleted.")).toBeInTheDocument();
    await pass(2 * POLL_MS);
    expect(reads()).toHaveLength(1);
  });

  it("keeps the last state when a read fails, and tries at the next tick", async () => {
    renderBlock(importOf({ state: "reading", size: SIZE, received: SIZE, read: 750_000 }));
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 502, { error: "Bad Gateway" });
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "30");
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "reading", size: SIZE, received: SIZE, read: 1_500_000 }));
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "60");
  });

  it("stops when the page is left", async () => {
    const { unmount } = renderBlock(importOf({ state: "queued", size: SIZE, received: SIZE }));
    unmount();
    await pass(2 * POLL_MS);
    expect(wire.requests).toEqual([]);
  });
});

describe("sending (plan sections 2 to 4, fake timers)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
  });

  it("sends the pieces straight to the upload's address, shows its progress, then follows the read", async () => {
    // Fixed 4: nothing of the file is read by the page; the browser sends each slice.
    const proto = Blob.prototype as unknown as Record<string, unknown>;
    const readers = ["arrayBuffer", "text", "stream", "bytes"]
      .filter((name) => typeof proto[name] === "function")
      .map((name) => vi.spyOn(Blob.prototype, name as "arrayBuffer"));
    expect(readers.length).toBeGreaterThanOrEqual(2);
    const fileReader = vi.fn();
    vi.stubGlobal("FileReader", fileReader);
    renderBlock(null);
    await startUpload();
    const first = await piece(0);
    expect(first.headers).toEqual({ Authorization: AUTH });
    expect(first.via).toBe("xhr");
    expect(locks.holds(lockName(12))).toBe(true);
    await act(async () => first.progress(500_000));
    expect(screen.getByRole("progressbar", { name: "Sending: 500.0 kB of 2.5 MB" })).toHaveAttribute("aria-valuenow", "20");
    expect(screen.getByText("Piece 1 of 3")).toBeInTheDocument();
    expect(screen.getByText(/^Keep this page open while it sends\./)).toBeInTheDocument();
    await reply(first, 200, upState(PIECE));
    const second = await piece(PIECE);
    await act(async () => second.progress(500_000));
    expect(screen.getByRole("progressbar", { name: "Sending: 1.5 MB of 2.5 MB" })).toHaveAttribute("aria-valuenow", "60");
    expect(screen.getByText("Piece 2 of 3")).toBeInTheDocument();
    await reply(second, 200, upState(2 * PIECE));
    await reply(await piece(2 * PIECE), 200, upState(SIZE, "queued"));

    expect(screen.getByText("The whole file has arrived and waits to be read.")).toBeInTheDocument();
    expect(wire.requests.map((r) => `${r.via} ${r.method} ${r.url}`)).toEqual([
      `fetch POST ${BFF_LIST}`,
      `xhr PUT ${UPLOAD_URL}/pieces/0`,
      `xhr PUT ${UPLOAD_URL}/pieces/${PIECE}`,
      `xhr PUT ${UPLOAD_URL}/pieces/${2 * PIECE}`,
    ]);
    for (const reader of readers) expect(reader).not.toHaveBeenCalled();
    expect(fileReader).not.toHaveBeenCalled();
    expect(locks.holds(lockName(12))).toBe(false);
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, DONE);
    expect(screen.getByTestId("health-import-result")).toHaveAttribute("data-state", "done");
    expect(wire.overlaps).toBe(0);
  });

  it("says it tries again while it waits after a break", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    await fail(await piece(PIECE));
    expect(screen.getByRole("status")).toHaveTextContent("The upload was interrupted. Trying again in 2 s.");
    await pass(1_999);
    expect(wire.pending()).toEqual([]);
    await pass(1);
    await reply(await next("GET", UPLOAD_URL), 200, upState(PIECE));
    const again = await piece(PIECE);
    await act(async () => again.progress(1));
    expect(screen.queryByText(/Trying again/)).not.toBeInTheDocument();
  });

  it("is axe-clean while sending", async () => {
    renderBlock(null);
    await startUpload();
    const first = await piece(0);
    await act(async () => first.progress(10));
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(await axeHere()).toEqual([]);
  });

  it.each([
    ["trying again", false],
    ["broken off", true],
  ] as const)("is axe-clean while %s", async (_, broken) => {
    renderBlock(null);
    await startUpload();
    if (broken) await failUntilBroken();
    else await fail(await piece(0));
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", broken ? "broken" : "sending");
    expect(await axeHere()).toEqual([]);
  });
});

describe("one sender at a time (Fixed 2, fake timers)", () => {
  const OTHER_TAB = "This upload is being sent from another tab or window of this browser. Close that one to go on here.";

  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
  });

  it("a second tab of one browser sends nothing while the first sends", async () => {
    const tabA = renderWithIntl(block(null));
    const a = within(tabA.container);
    await startUpload(a);
    const first = await piece(0);
    // The second tab opens the page while the first one's piece is out.
    const tabB = renderWithIntl(block(importOf({ size: SIZE, received: 0 })));
    const b = within(tabB.container);
    await flush();
    expect(b.getByTestId("health-import")).toHaveAttribute("data-view", "otherTab");
    expect(b.getByRole("status")).toHaveTextContent(OTHER_TAB);
    expect(b.queryByRole("button", { name: "Go on" })).not.toBeInTheDocument();
    expect(b.queryByLabelText("Health export (zip)")).not.toBeInTheDocument();
    expect(b.getByRole("button", { name: "Cancel the import" })).toBeInTheDocument();

    await reply(first, 200, upState(PIECE));
    await sendRest(PIECE);
    expect(wire.requests.filter((r) => r.via === "xhr").map((r) => r.url)).toEqual([
      `${UPLOAD_URL}/pieces/0`,
      `${UPLOAD_URL}/pieces/${PIECE}`,
      `${UPLOAD_URL}/pieces/${2 * PIECE}`,
    ]);
    // B's next read: the file is there.
    await pass(POLL_MS);
    for (const request of wire.pending().filter((r) => r.url === BFF_IMPORT)) await reply(request, 200, importOf({ state: "queued", size: SIZE, received: SIZE }));
    expect(b.getByText("The whole file has arrived and waits to be read.")).toBeInTheDocument();
    expect(wire.requests.filter((r) => r.via === "xhr")).toHaveLength(3);
    expect(holders.map((holder) => holder.get())).toEqual([null, null]);
  });

  it("two tabs that both offer Go on after a reload: the second is refused, asks no token and sends nothing", async () => {
    const a = within(renderWithIntl(block(importOf({ size: SIZE, received: PIECE }))).container);
    const b = within(renderWithIntl(block(importOf({ size: SIZE, received: PIECE }))).container);
    await flush();
    chooseFile(fileOf(), a);
    chooseFile(fileOf(), b);
    fireEvent.click(a.getByRole("button", { name: "Go on" }));
    await reply(await next("POST", BFF_TOKEN), 201, { authorization: AUTH2, expires_at: EXPIRES, received: PIECE });
    await reply(await next("GET", UPLOAD_URL), 200, upState(PIECE));
    const second = await piece(PIECE);
    // No poll has run yet: B still offers Go on, and only the lock can refuse it.
    expect(b.getByTestId("health-import")).toHaveAttribute("data-view", "resume");
    const before = wire.requests.length;
    fireEvent.click(b.getByRole("button", { name: "Go on" }));
    await flush();
    expect(wire.requests.slice(before).map((r) => `${r.method} ${r.url}`)).toEqual([]);
    expect(b.getByTestId("health-import")).toHaveAttribute("data-view", "otherTab");
    expect(b.getByRole("status")).toHaveTextContent(OTHER_TAB);
    expect(held()).toEqual([AUTH2, null]);

    // A goes on undisturbed, with its own token.
    await reply(second, 200, upState(2 * PIECE));
    await reply(await piece(2 * PIECE), 200, upState(SIZE, "queued"));
    expect(a.getByTestId("health-import")).toHaveAttribute("data-view", "queued");
    expect(wire.requests.filter((r) => r.url === BFF_TOKEN)).toHaveLength(1);
    expect(held()).toEqual([null, null]);
    trace([AUTH2]);
  });

  /** A broken off with its credential held; B, opened after it, goes on with a new token and holds the lock. */
  async function brokenWhileAnotherGoesOn() {
    const a = within(renderWithIntl(block(null)).container);
    await startUpload(a);
    await reply(await piece(0), 503, { code: "no_room", detail: "…" }, { "Retry-After": "3600" });
    expect(a.getByTestId("health-import")).toHaveAttribute("data-view", "broken");
    const b = within(renderWithIntl(block(importOf({ size: SIZE, received: 0 }))).container);
    await flush();
    chooseFile(fileOf(), b);
    fireEvent.click(b.getByRole("button", { name: "Go on" }));
    await reply(await next("POST", BFF_TOKEN), 201, { authorization: AUTH2, expires_at: EXPIRES, received: 0 });
    const read = await next("GET", UPLOAD_URL);
    expect(held()).toEqual([AUTH, AUTH2]);
    return { a, b, read };
  }

  it("a broken-off tab's Go on while another tab sends: refused, nothing sent, its credential dropped", async () => {
    const { a, b, read } = await brokenWhileAnotherGoesOn();
    expect(a.getByTestId("health-import")).toHaveAttribute("data-view", "broken");
    const before = wire.requests.length;
    fireEvent.click(a.getByRole("button", { name: "Go on" }));
    await flush();
    expect(wire.requests.slice(before).map((r) => `${r.method} ${r.url}`)).toEqual([]);
    expect(a.getByTestId("health-import")).toHaveAttribute("data-view", "otherTab");
    expect(a.getByRole("status")).toHaveTextContent(OTHER_TAB);
    expect(held()).toEqual([null, AUTH2]);

    await reply(read, 200, upState(0));
    await sendRest(0);
    expect(b.getByTestId("health-import")).toHaveAttribute("data-view", "queued");
    expect(held()).toEqual([null, null]);
    trace([AUTH, AUTH2]);
  });

  it("a broken-off tab's own read that finds another tab sending drops its credential", async () => {
    const { a, read } = await brokenWhileAnotherGoesOn();
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ size: SIZE, received: 0 }));
    expect(a.getByTestId("health-import")).toHaveAttribute("data-view", "otherTab");
    expect(held()).toEqual([null, AUTH2]);
    trace([AUTH, AUTH2]);
    expect(read.done).toBe(false);
  });

  it("a cancel from the second tab: the first one's next piece meets the 401 and shows how it ended", async () => {
    const tabA = renderWithIntl(block(null));
    const a = within(tabA.container);
    await startUpload(a);
    const first = await piece(0);
    const tabB = renderWithIntl(block(importOf({ size: SIZE, received: 0 })));
    const b = within(tabB.container);
    await flush();
    fireEvent.click(b.getByRole("button", { name: "Cancel the import" }));
    const dialog = screen.getByRole("dialog", { name: "Cancel the import?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel the import" }));
    await reply(await next("DELETE", BFF_IMPORT), 204);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "cancelled" }));
    expect(b.getByTestId("health-import-result")).toHaveAttribute("data-state", "cancelled");
    // A's piece was out: its answer is the API's refusal of a token that ended with the import.
    expect(first.aborted).toBe(false);
    await reply(first, 401, { code: "credential_refused", detail: "…" });
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "cancelled" }));
    expect(a.getByTestId("health-import-result")).toHaveAttribute("data-state", "cancelled");
    expect(held()).toEqual([null, null]);
    expect(locks.holds(lockName(12))).toBe(false);
  });

  it("goes on in the second tab once the first is closed", async () => {
    const tabA = renderWithIntl(block(null));
    await startUpload(within(tabA.container));
    await piece(0);
    const tabB = renderWithIntl(block(importOf({ size: SIZE, received: 0 })));
    await flush();
    expect(within(tabB.container).getByTestId("health-import")).toHaveAttribute("data-view", "otherTab");
    tabA.unmount();
    await flush();
    expect(locks.holds(lockName(12))).toBe(false);
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ size: SIZE, received: 0 }));
    expect(within(tabB.container).getByTestId("health-import")).toHaveAttribute("data-view", "resume");
  });

  it("one piece at a time, through a break and a 409; two clicks on Go on start one run", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    await fail(await piece(PIECE));
    await pass(RETRY_DELAYS_MS[0]!);
    await reply(await next("GET", UPLOAD_URL), 200, upState(PIECE));
    await reply(await piece(PIECE), 409, { code: "wrong_offset", detail: "…", received: 2 * PIECE });
    await reply(await piece(2 * PIECE), 503, { code: "no_room", detail: "…" }, { "Retry-After": "3600" });
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "broken");
    const goOn = screen.getByRole("button", { name: "Go on" });
    // Two clicks in one frame: React renders nothing between them, so the button is there for both.
    act(() => {
      goOn.click();
      goOn.click();
    });
    await reply(await next("GET", UPLOAD_URL), 200, upState(2 * PIECE));
    await reply(await piece(2 * PIECE), 200, upState(SIZE, "queued"));
    expect(wire.requests.filter((r) => r.url.startsWith(UPLOAD_URL)).map((r) => `${r.method} ${r.url.slice(UPLOAD_URL.length) || "/"}`)).toEqual([
      "PUT /pieces/0",
      `PUT /pieces/${PIECE}`,
      "GET /",
      `PUT /pieces/${PIECE}`,
      `PUT /pieces/${2 * PIECE}`,
      "GET /",
      `PUT /pieces/${2 * PIECE}`,
    ]);
    expect(wire.overlaps).toBe(0);
    expect(screen.queryByTestId("health-import-otherTab")).not.toBeInTheDocument();
  });

  it.each(["ends", "is cancelled", "is left"] as const)("the lock goes when the upload %s", async (how) => {
    const { unmount } = renderBlock(null);
    await startUpload();
    const first = await piece(0);
    expect(locks.holds(lockName(12))).toBe(true);
    if (how === "ends") {
      await reply(first, 200, upState(PIECE));
      await sendRest(PIECE);
    } else if (how === "is cancelled") {
      const deletion = await confirmCancel();
      expect(first.aborted).toBe(true);
      await reply(deletion, 204);
      await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "cancelled" }));
    } else {
      unmount();
      await flush();
      expect(first.aborted).toBe(true);
    }
    expect(locks.holds(lockName(12))).toBe(false);
    expect(await locks.query()).toEqual({ held: [], pending: [] });
  });

  it("a browser without Web Locks sends nothing and says why", async () => {
    setLocks(null);
    renderBlock(null);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "This browser cannot keep two of its tabs from sending at the same time. Use a current Safari, Chrome, Firefox or Edge to import.",
    );
    chooseFile(fileOf());
    const send = screen.getByRole("button", { name: "Send to trainsync" });
    expect(send).toBeDisabled();
    fireEvent.click(send);
    await flush();
    expect(wire.requests).toEqual([]);
  });

  it("a browser without Web Locks offers the cancel of an open import, and nothing to send", async () => {
    setLocks(null);
    renderBlock(importOf({ size: SIZE, received: PIECE }));
    await flush();
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "noLocks");
    expect(screen.queryByRole("button", { name: "Go on" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Health export (zip)")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel the import" })).toBeInTheDocument();
  });
});

describe("the credential after every way an upload ends (Fixed 3, fake timers)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
  });

  it("the last piece answers queued", async () => {
    renderBlock(null);
    await startUpload();
    await sendRest(0);
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "queued");
    expect(held()).toEqual([null]);
    trace([AUTH]);
  });

  it.each(["a piece is in flight", "the page waits to try again"] as const)("held while %s, in no place", async (when) => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    const second = await piece(PIECE);
    await act(async () => second.progress(500_000));
    if (when === "a piece is in flight") {
      expect(second.done).toBe(false);
    } else {
      await fail(second);
      expect(screen.getByRole("status")).toHaveTextContent("Trying again in 2 s.");
      expect(wire.pending()).toEqual([]);
    }
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "sending");
    expect(held()).toEqual([AUTH]);
    trace([AUTH]);
  });

  it("cancelled while a piece is in flight", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    const second = await piece(PIECE);
    const deletion = await confirmCancel();
    expect(second.aborted).toBe(true);
    expect(deletion.body).toBeNull();
    await reply(deletion, 204);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "cancelled", received: PIECE }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByTestId("health-import-result")).toHaveTextContent("You cancelled this import. Its file is deleted; what was stored before stays.");
    expect(held()).toEqual([null]);
    trace([AUTH]);
  });

  it("a piece answered 401: taken over, the credential gone", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    await reply(await piece(PIECE), 401, { code: "credential_refused", detail: "…" });
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ size: SIZE, received: PIECE }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "This page's token for the upload no longer works: it goes on elsewhere, or was replaced. Go on here to take it back; the other one then stops.",
    );
    expect(screen.getByRole("button", { name: "Go on here" })).toBeEnabled();
    expect(held()).toEqual([null]);
    trace([AUTH]);
  });

  it("the page left in the middle of an upload", async () => {
    const { unmount } = renderBlock(null);
    await startUpload();
    const first = await piece(0);
    unmount();
    await flush();
    expect(first.aborted).toBe(true);
    expect(held()).toEqual([null]);
    trace([AUTH]);
  });

  it("the page left while the open is answered: nothing of the answer is kept", async () => {
    const { unmount } = renderBlock(null);
    chooseFile(fileOf());
    fireEvent.click(screen.getByRole("button", { name: "Send to trainsync" }));
    const open = await next("POST", BFF_LIST);
    unmount();
    await reply(open, 201, OPENED);
    await pass(60_000);
    expect(held()).toEqual([null]);
    expect(wire.requests.filter((r) => r.via === "xhr")).toEqual([]);
    trace([AUTH]);
  });

  it("broken off after the tries: held for Go on, in no place", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    await failUntilBroken();
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent(
      "The upload stopped at 1.0 MB of 2.5 MB. Go on: it continues from what trainsync has. If it stops again, check your connection or wait a few minutes.",
    );
    expect(screen.getByRole("button", { name: "Go on" })).toBeEnabled();
    expect(held()).toEqual([AUTH]);
    trace([AUTH]);
  });

  it("a read that finds it expired, while broken off", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 503, { code: "no_room", detail: "…" }, { "Retry-After": "3600" });
    expect(held()).toEqual([AUTH]);
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "expired" }));
    expect(screen.getByTestId("health-import-result")).toHaveTextContent("The upload did not end within 24 hours of its start");
    expect(held()).toEqual([null]);
    trace([AUTH]);
  });

  it("an open whose upload address the page cannot vouch for: no credential kept, nothing sent", async () => {
    renderBlock(null);
    chooseFile(fileOf());
    fireEvent.click(screen.getByRole("button", { name: "Send to trainsync" }));
    await reply(await next("POST", BFF_LIST), 201, { ...OPENED, upload_url: "https://elsewhere.example/v1/health/imports/13" });
    await flush();
    expect(screen.getByTestId("health-import-notice")).toHaveTextContent("This page cannot tell where to send the file");
    expect(held()).toEqual([null]);
    expect(wire.requests.filter((r) => r.via === "xhr")).toEqual([]);
    trace([AUTH]);
  });

  it("taken over, then Go on here: a new token, and never the old one after it", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    await reply(await piece(PIECE), 401, { code: "credential_refused", detail: "…" });
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ size: SIZE, received: 2 * PIECE }));
    fireEvent.click(screen.getByRole("button", { name: "Go on here" }));
    await reply(await next("POST", BFF_TOKEN), 201, { authorization: AUTH2, expires_at: EXPIRES, received: 2 * PIECE });
    const read = await next("GET", UPLOAD_URL);
    expect(read.headers.authorization).toBe(AUTH2);
    await reply(read, 200, upState(2 * PIECE));
    const last = await piece(2 * PIECE);
    expect(last.headers).toEqual({ Authorization: AUTH2 });
    await reply(last, 200, upState(SIZE, "queued"));
    expect(wire.requests.filter((r) => r.url.startsWith(UPLOAD_URL)).map((r) => Object.values(r.headers).find((v) => v.startsWith("Bearer ")))).toEqual([
      AUTH,
      AUTH,
      AUTH2,
      AUTH2,
    ]);
    expect(held()).toEqual([null]);
    trace([AUTH, AUTH2]);
  });

  it("after a reload, a new token goes on from its count", async () => {
    renderBlock(importOf({ size: SIZE, received: PIECE }));
    await flush();
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "resume");
    const goOn = screen.getByRole("button", { name: "Go on" });
    expect(goOn).toBeDisabled();
    // Another file first: its words, and no token asked.
    chooseFile(fileOf(SIZE - 100_000));
    fireEvent.click(goOn);
    await flush();
    expect(screen.getByTestId("health-import-notice")).toHaveTextContent(
      "This file has 2.4 MB, but the upload was started with a file of 2.5 MB. Choose the same file.",
    );
    expect(wire.requests).toEqual([]);

    chooseFile(fileOf());
    fireEvent.click(goOn);
    const token = await next("POST", BFF_TOKEN);
    expect(token.body).toBeNull();
    await reply(token, 201, { authorization: AUTH2, expires_at: EXPIRES, received: PIECE });
    const read = await next("GET", UPLOAD_URL);
    expect(read.headers.authorization).toBe(AUTH2);
    await reply(read, 200, upState(PIECE));
    const first = await piece(PIECE);
    // The address of A1: the status's base with its own path, and the new credential.
    expect(first.url).toBe("https://h.example/api/v1/health/imports/12/pieces/1000000");
    expect(first.headers).toEqual({ Authorization: AUTH2 });
    await reply(first, 200, upState(2 * PIECE));
    await reply(await piece(2 * PIECE), 200, upState(SIZE, "queued"));
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "queued");
    expect(held()).toEqual([null]);
    trace([AUTH2]);
  });
});

describe("the trace check finds what it is for (plan section 3)", () => {
  const secret = AUTH.slice("Bearer ".length);

  function request(method: string, url: string, headers: Record<string, string>, body: unknown = null): void {
    wire.requests.push({ via: "fetch", method, url, headers, body, cookies: false, done: true, aborted: false } as unknown as WireRequest);
  }

  it.each([
    ["an attribute", () => screen.getByTestId("health-import").setAttribute("data-x", secret), /the page's HTML holds the secret/],
    [
      "a field's live value, which the HTML does not show",
      () => {
        const field = document.createElement("input");
        screen.getByTestId("health-import").append(field);
        field.value = secret;
      },
      /an attribute or a field holds the secret/,
    ],
    ["sessionStorage", () => window.sessionStorage.setItem("x", AUTH), /sessionStorage holds the secret/],
    [
      "window.name",
      () => {
        window.name = secret;
      },
      /window.name holds the secret/,
    ],
    ["the URL's hash", () => window.history.replaceState(null, "", `/#${encodeURIComponent(AUTH)}`), /location.hash holds the secret/],
    ["console.debug", () => console.debug({ authorization: AUTH }), /console.debug holds the secret/],
    ["console.info", () => console.info("open", secret), /console.info holds the secret/],
    ["a request to the BFF's header", () => request("DELETE", BFF_IMPORT, { "x-trace": AUTH }), /the request DELETE \/api\/ts\/.* holds the secret/],
    ["a request to the BFF's body", () => request("POST", BFF_TOKEN, {}, JSON.stringify({ a: secret })), /the request POST .* holds the secret/],
    ["another address with the credential", () => request("GET", "https://h.example/api/v1/health/imports/13", { authorization: AUTH }), /the request GET .*imports\/13 holds the secret/],
    ["the upload's address with no credential of the page", () => request("GET", UPLOAD_URL, { authorization: "Bearer other" }), /carries one of the page's credentials/],
    [
      "the upload's address with an older credential after a newer one",
      () => {
        request("GET", UPLOAD_URL, { authorization: AUTH2 });
        request("PUT", `${UPLOAD_URL}/pieces/0`, { Authorization: AUTH });
      },
      /carries an older credential after a newer one/,
    ],
    ["the upload's address with the secret in another header", () => request("PUT", `${UPLOAD_URL}/pieces/0`, { Authorization: AUTH, "X-Copy": secret }), /holds the secret outside Authorization/],
  ] as const)("%s", (_, leak, message) => {
    renderBlock(null);
    expect(() => trace([AUTH, AUTH2])).not.toThrow();
    leak();
    expect(() => trace([AUTH, AUTH2])).toThrow(message);
  });
});

describe("Go on after a break, and the words of a break (C2)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
  });

  it("reads where the server stands before the first piece", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 503, { code: "no_room", detail: "…" }, { "Retry-After": "3600" });
    fireEvent.click(screen.getByRole("button", { name: "Go on" }));
    const read = await nextUpload();
    expect(`${read.method} ${read.url}`).toBe(`GET ${UPLOAD_URL}`);
    expect(read.headers.authorization).toBe(AUTH);
    await reply(read, 200, upState(PIECE));
    expect((await nextUpload()).url).toBe(`${UPLOAD_URL}/pieces/${PIECE}`);
  });

  it("no request to the upload's address ever answered: it says the page cannot reach it", async () => {
    renderBlock(null);
    await startUpload();
    await failUntilBroken();
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent(
      "This page cannot reach trainsync's upload address. On a preview of the web app use its main address; otherwise check your connection and go on.",
    );
  });

  it("an address that answered before says broken off, also after a Go on that got no answer", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 200, upState(PIECE));
    await failUntilBroken();
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent("The upload stopped at 1.0 MB of 2.5 MB.");
    fireEvent.click(screen.getByRole("button", { name: "Go on" }));
    await failUntilBroken();
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent("The upload stopped at 1.0 MB of 2.5 MB.");
    expect(screen.queryByText(/cannot reach/)).not.toBeInTheDocument();
  });
});

describe("the words of a break and of a refused token hold for each case they stand for (QA round 1, findings 5 and 6)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
  });

  /** An upload started in `lang`, its first piece out. */
  async function startIn(lang: Locale, now?: () => number): Promise<WireRequest> {
    const T = translate(lang);
    renderBlock(null, lang, STATUS_URL, now);
    fireEvent.change(screen.getByLabelText(T("file")), { target: { files: [fileOf()] } });
    fireEvent.click(screen.getByRole("button", { name: T("start") }));
    await reply(await next("POST", BFF_LIST), 201, OPENED);
    return piece(0);
  }

  const RETRYING = { en: "The upload was interrupted. Trying again in 2 s.", tr: "Yükleme kesintiye uğradı. 2 sn sonra yeniden deneniyor." };
  const BROKEN = {
    en: "Go on: it continues from what trainsync has. If it stops again, check your connection or wait a few minutes.",
    tr: "Devam et: trainsync'te olandan sürer. Yine durursa bağlantını kontrol et ya da birkaç dakika bekle.",
  };
  const FAILURES: [string, (request: WireRequest) => Promise<void>][] = [
    ["no answer", fail],
    ["500", (request) => reply(request, 500, { detail: "…" })],
    ["502", (request) => reply(request, 502)],
    ["503 not_stored", (request) => reply(request, 503, { code: "not_stored", detail: "…" })],
    ["504", (request) => reply(request, 504)],
  ];
  const both = <T extends readonly unknown[]>(cases: readonly T[]) => cases.flatMap((row) => (["en", "tr"] as const).map((lang) => [lang, ...row] as const));

  it.each(both(FAILURES))("%s: a piece that got %s: interrupted, then broken off, in words that hold for the connection and the server alike", async (lang, _, broken) => {
    // The first piece is counted, so the upload's address has answered before.
    await reply(await startIn(lang), 200, upState(PIECE));
    await broken(await piece(PIECE));
    expect(screen.getByRole("status").textContent).toBe(RETRYING[lang]);
    for (const delay of RETRY_DELAYS_MS) {
      await pass(delay);
      await broken(await nextUpload());
    }
    expect(screen.getByTestId("health-import-broken").textContent).toBe(
      `${lang === "en" ? "The upload stopped at 1.0 MB of 2.5 MB." : "Yükleme 1,0 MB / 2,5 MB noktasında durdu."} ${BROKEN[lang]}`,
    );
  });

  const UNTIL = Date.parse(EXPIRES);
  const RAN_OUT = {
    en: "The 24 hours of this upload have run out, so the rest of the file can no longer be sent. A job that runs every ten minutes ends the import and deletes its file; to start again now, cancel it here.",
    tr: "Bu yüklemenin 24 saati doldu; dosyanın devamı artık gönderilemez. On dakikada bir çalışan bir iş içe aktarmayı sona erdirir ve dosyasını siler; hemen yeniden başlamak için burada iptal et.",
  };
  const TAKEN_OVER = {
    en: "This page's token for the upload no longer works: it goes on elsewhere, or was replaced. Go on here to take it back; the other one then stops.",
    tr: "Bu sayfanın yükleme anahtarı artık çalışmıyor: yükleme başka yerde sürüyor ya da anahtar yenisiyle değişti. Geri almak için burada devam et; öteki o zaman durur.",
  };

  it.each(
    both([
      ["a millisecond before its 24 hours end", UNTIL - 1, 200],
      ["as its 24 hours end", UNTIL, 200],
      ["a minute after them", UNTIL + 60_000, 200],
      ["a minute after them, the import not read", UNTIL + 60_000, 502],
    ] as const),
  )("%s: a 401 %s", async (lang, _, at, read) => {
    const T = translate(lang);
    await reply(await startIn(lang, () => at), 401, { code: "credential_refused", detail: "…" });
    // The sweep has not ended the import yet: it is still `uploading`.
    await reply(await next("GET", BFF_IMPORT), read, read === 200 ? importOf({ size: SIZE, received: 0 }) : undefined);
    const over = at < UNTIL;
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", over ? "takenOver" : "ranOut");
    expect(screen.getByRole("alert").textContent).toBe((over ? TAKEN_OVER : RAN_OUT)[lang]);
    expect(screen.queryAllByRole("button", { name: T("goOnHere") })).toHaveLength(over ? 1 : 0);
    expect(screen.getByRole("button", { name: T("cancel") })).toBeInTheDocument();
    expect(held()).toEqual([null]);
    // The page's own read finds the end that the sweep wrote.
    await pass(POLL_MS);
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "expired" }));
    expect(screen.getByTestId("health-import-result")).toHaveTextContent(T("state.expired"));
  });

  it.each(
    both([
      ["1,000 bytes less, the same rounded", 2_499_000, 2_500_000, ["2,499,000 bytes", "2,500,000 bytes"], ["2.499.000 bayt", "2.500.000 bayt"]],
      ["one byte more, the same rounded", 2_500_001, 2_500_000, ["2,500,001 bytes", "2,500,000 bytes"], ["2.500.001 bayt", "2.500.000 bayt"]],
      ["the same rounded, in two units", 999_960, 1_000_000, ["999,960 bytes", "1,000,000 bytes"], ["999.960 bayt", "1.000.000 bayt"]],
      ["another size rounded", 2_400_000, 2_500_000, ["2.4 MB", "2.5 MB"], ["2,4 MB", "2,5 MB"]],
    ] as const),
  )("%s: a file of another size, %s: the words tell the two apart", async (lang, _, picked, size, en, tr) => {
    const T = translate(lang);
    renderBlock(importOf({ size, received: 0 }), lang);
    await flush();
    fireEvent.change(screen.getByLabelText(T("file")), { target: { files: [fileOf(picked)] } });
    fireEvent.click(screen.getByRole("button", { name: T("goOn") }));
    await flush();
    const [has, started] = lang === "en" ? en : tr;
    expect(screen.getByTestId("health-import-notice").textContent).toBe(
      lang === "en"
        ? `This file has ${has}, but the upload was started with a file of ${started}. Choose the same file.`
        : `Bu dosya ${has}, ama yükleme ${started} boyutunda bir dosyayla başladı. Aynı dosyayı seç.`,
    );
    expect(wire.requests).toEqual([]);
  });
});

describe("the refusals, in words (Fixed 5, fake timers)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
  });

  const recent = (created_at: string) => importOf({ state: "cancelled", created_at });

  it.each([
    [413, null, "This file is larger than trainsync takes. Send the file the Health app made, as it is; the owner of this server can tell you the limit."],
    [409, { imports: [importOf({ size: SIZE, received: PIECE })] }, "An import of yours has not ended yet: go on with it, or cancel it first."],
    [
      429,
      { imports: [recent("2026-12-20T08:00:00Z"), recent("2026-12-19T20:00:00Z"), recent("2026-12-19T10:30:00Z"), recent("2026-12-18T10:00:00Z")] },
      "At most three imports can be started in 24 hours. You can start the next one at Dec 20, 2026, 10:30 AM.",
    ],
    [429, { imports: [recent("2026-12-20T08:00:00Z")] }, "At most three imports can be started in 24 hours. Try again later."],
    [503, null, "The server has no room for this file just now. Try again after Dec 20, 2026, 10:00 AM."],
    [422, null, "This file is empty. Choose the file that the Health app made."],
    [502, null, "The trainsync backend is not answering (the server may be asleep or offline). Your data is safe; try again in a few minutes."],
    [500, null, "That did not work. Try again."],
  ] as const)("the open refused with %i", async (status, list, text) => {
    renderBlock(null);
    chooseFile(fileOf());
    fireEvent.click(screen.getByRole("button", { name: "Send to trainsync" }));
    await reply(await next("POST", BFF_LIST), status, { error: "refused", detail: "refused" });
    if (list) await reply(await next("GET", BFF_LIST), 200, list);
    expect(screen.getByTestId("health-import-notice")).toHaveTextContent(text);
    expect(wire.requests.filter((r) => r.via === "xhr")).toEqual([]);
    expect(held()).toEqual([null]);
    if (status === 409) expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "resume");
  });

  it("the times come from the page's clock, not the browser's (CLAUDE.md)", async () => {
    const later = () => Date.now() + 2 * 3_600_000;
    renderBlock(null, "en", STATUS_URL, later);
    chooseFile(fileOf());
    fireEvent.click(screen.getByRole("button", { name: "Send to trainsync" }));
    await reply(await next("POST", BFF_LIST), 503, { error: "Service Unavailable", detail: "…" });
    expect(screen.getByTestId("health-import-notice")).toHaveTextContent("Try again after Dec 20, 2026, 12:00 PM.");
    // Three opens by the browser's clock (09:00), two by the page's (11:00): the oldest is 25 hours old then.
    fireEvent.click(screen.getByRole("button", { name: "Send to trainsync" }));
    await reply(await next("POST", BFF_LIST), 429, { error: "Too Many Requests", detail: "…" });
    await reply(await next("GET", BFF_LIST), 200, {
      imports: [recent("2026-12-20T08:30:00Z"), recent("2026-12-19T20:00:00Z"), recent("2026-12-19T10:00:00Z")],
    });
    expect(screen.getByTestId("health-import-notice")).toHaveTextContent("At most three imports can be started in 24 hours. Try again later.");
    fireEvent.click(screen.getByRole("button", { name: "Send to trainsync" }));
    await reply(await next("POST", BFF_LIST), 201, OPENED);
    await reply(await piece(0), 503, { code: "no_room", detail: "…" }, { "Retry-After": "3600" });
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent("Go on after Dec 20, 2026, 12:00 PM.");
  });

  it("a piece refused for room: Go on after the hour of Retry-After, nothing sent meanwhile", async () => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), 503, { code: "no_room", detail: "…" }, { "Retry-After": "3600" });
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent(
      "The server has no room for this file just now. Go on after Dec 20, 2026, 10:00 AM.",
    );
    const sent = wire.requests.filter((r) => r.url.startsWith(UPLOAD_URL)).length;
    await pass(60_000);
    for (const request of wire.pending()) await reply(request, 200, importOf({ size: SIZE, received: 0 }));
    expect(wire.requests.filter((r) => r.url.startsWith(UPLOAD_URL)).length).toBe(sent);
  });

  it.each([
    [413, "A piece did not fit this upload: the file is not the one it was started with. Choose the same file, or cancel and start again."],
    [411, "This browser sent a piece without its length. Use a current Safari, Chrome, Firefox or Edge to import."],
  ] as const)("a piece refused with %i: its words, and the cancel alone", async (status, text) => {
    renderBlock(null);
    await startUpload();
    await reply(await piece(0), status, { code: status === 413 ? "too_large" : "length_required", detail: "…" });
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent(text);
    expect(screen.queryByRole("button", { name: "Go on" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel the import" })).toBeInTheDocument();
  });

  it("three 409s in a row: something else sends", async () => {
    renderBlock(null);
    await startUpload();
    for (let i = 0; i < 3; i += 1) await reply(await piece(0), 409, { code: "wrong_offset", detail: "…", received: 0 });
    expect(screen.getByTestId("health-import-broken")).toHaveTextContent(
      "Something else is sending this upload at the same time, from another browser or device. Stop it there, then go on here.",
    );
    expect(screen.getByRole("button", { name: "Go on" })).toBeInTheDocument();
  });

  it("a cancel of an import that had ended: its words, and the state it ended in", async () => {
    renderBlock(importOf({ state: "queued", size: SIZE, received: SIZE }));
    const deletion = await confirmCancel();
    await reply(deletion, 409, { error: "Conflict", detail: "This import has ended; there is nothing to cancel." });
    await reply(await next("GET", BFF_IMPORT), 200, DONE);
    expect(screen.getByTestId("health-import-notice")).toHaveTextContent("This import had ended already.");
    expect(screen.getByTestId("health-import-result")).toHaveAttribute("data-state", "done");
  });

  it("a cancel that does not go through stays open with its words", async () => {
    renderBlock(importOf({ state: "queued", size: SIZE, received: SIZE }));
    await reply(await confirmCancel(), 502, { error: "Bad Gateway" });
    const dialog = screen.getByRole("dialog", { name: "Cancel the import?" });
    expect(within(dialog).getByRole("alert")).toHaveTextContent("The trainsync backend is not answering");
  });

  it("a new token for an upload that has ended: its words, and its state", async () => {
    renderBlock(importOf({ size: SIZE, received: PIECE }));
    await flush();
    chooseFile(fileOf());
    fireEvent.click(screen.getByRole("button", { name: "Go on" }));
    await reply(await next("POST", BFF_TOKEN), 409, { error: "Conflict", detail: "…" });
    await reply(await next("GET", BFF_IMPORT), 200, importOf({ state: "queued", size: SIZE, received: SIZE }));
    expect(screen.getByTestId("health-import-notice")).toHaveTextContent("This upload has ended already.");
    expect(screen.getByTestId("health-import")).toHaveAttribute("data-view", "queued");
    expect(held()).toEqual([null]);
    expect(wire.requests.filter((r) => r.via === "xhr")).toEqual([]);
  });

  it("an upload whose address cannot be derived after a reload: its words, and the cancel alone", async () => {
    renderBlock(importOf({ size: SIZE, received: PIECE }), "en", "https://h.example/api/v1/health/other");
    await flush();
    expect(screen.getByTestId("health-import-noAddress")).toHaveTextContent(
      "This page cannot tell where to send the file: trainsync's address is not set up as the page expects. Cancel the import; the owner of this server can check the address.",
    );
    expect(screen.queryByRole("button", { name: "Go on" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel the import" })).toBeInTheDocument();
  });
});
