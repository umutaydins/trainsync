import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ImportState } from "@/features/health/types";
import { INGEST_PATH, UPLOAD_PATH, openedAddress, pieceAddress, uploadAddress } from "@/features/health/upload/address";
import { lockHeld, lockName, locksOf, withImportLock, type Held } from "@/features/health/upload/lock";
import { nextPiece, pieceCount, pieceNumber, sliceOf } from "@/features/health/upload/pieces";
import { createSecret, type SecretHolder } from "@/features/health/upload/secret";
import {
  CONFLICTS_IN_A_ROW,
  RETRY_DELAYS_MS,
  retryAt,
  sendUpload,
  type Progress,
  type Retry,
  type UploadEnd,
  type UploadTarget,
} from "@/features/health/upload/sender";
import { STALL_MS, STATE_TIMEOUT_MS } from "@/features/health/upload/transport";
import { FakeLocks } from "./support/fake-locks";
import { Wire, until, type WireRequest } from "./support/upload-wire";

// Made-up credentials in the API's form (`Bearer ` and 43 characters); nobody's real token.
const AUTH = "Bearer test-import-value-not-real-upload-000000000";
const AUTH2 = "Bearer test-import-value-not-real-second-000000000";
const URL_12 = "https://h.example/api/v1/health/imports/12";
const NOW = Date.parse("2026-12-20T09:00:00Z");
// Saved before any test spies on the readers of a Blob (Fixed 4): the tests read a piece's bytes.
const ORIGINAL_ARRAY_BUFFER = Blob.prototype.arrayBuffer;
const DOC = JSON.parse(readFileSync(join(process.cwd(), "..", "docs", "openapi.json"), "utf8")) as {
  paths: Record<string, unknown>;
  components: { schemas: Record<string, { properties: Record<string, { description?: string }> }> };
};

/** A file whose every byte says which piece it belongs to: piece k holds the value k + 1. */
function fileOf(size: number, pieceBytes: number): File {
  const bytes = new Uint8Array(size);
  for (let i = 0; i < size; i += 1) bytes[i] = Math.floor(i / pieceBytes) + 1;
  return new File([bytes], "export.zip", { type: "application/zip" });
}

async function bytesOf(request: WireRequest): Promise<number[]> {
  return [...new Uint8Array(await ORIGINAL_ARRAY_BUFFER.call(request.body as Blob))];
}

async function settle(turns = 300): Promise<void> {
  for (let turn = 0; turn < turns; turn += 1) await Promise.resolve();
}

describe("the pieces of an upload (Fixed 4)", () => {
  it("cuts each piece from the server's count, the last one short", () => {
    expect(nextPiece(0, 10, 4)).toEqual({ start: 0, end: 4 });
    expect(nextPiece(4, 10, 4)).toEqual({ start: 4, end: 8 });
    expect(nextPiece(8, 10, 4)).toEqual({ start: 8, end: 10 });
    expect(nextPiece(8, 12, 4)).toEqual({ start: 8, end: 12 });
    expect(nextPiece(10, 10, 4)).toBeNull();
    expect(nextPiece(12, 12, 4)).toBeNull();
  });

  it("takes the API's piece_bytes, 8,388,608 as built", () => {
    expect(nextPiece(8_388_608, 20_000_000, 8_388_608)).toEqual({ start: 8_388_608, end: 16_777_216 });
    expect(nextPiece(16_777_216, 20_000_000, 8_388_608)).toEqual({ start: 16_777_216, end: 20_000_000 });
    expect(pieceCount(20_000_000, 8_388_608)).toBe(3);
  });

  it("never gives more than piece_bytes, nothing empty and nothing past the size", () => {
    for (let size = 1; size <= 40; size += 1) {
      for (let pieceBytes = 1; pieceBytes <= 9; pieceBytes += 1) {
        for (let received = 0; received < size; received += 1) {
          const piece = nextPiece(received, size, pieceBytes);
          expect(piece?.start, `${received}/${size}/${pieceBytes}`).toBe(received);
          const length = (piece?.end ?? 0) - received;
          expect(length > 0 && length <= pieceBytes && (piece?.end ?? 0) <= size, `${received}/${size}/${pieceBytes}`).toBe(true);
        }
      }
    }
  });

  it("counts the pieces and names the one that starts at the count", () => {
    expect(pieceCount(10, 4)).toBe(3);
    expect(pieceCount(12, 4)).toBe(3);
    expect(pieceCount(1, 8_388_608)).toBe(1);
    expect([0, 4, 8, 10].map((received) => pieceNumber(received, 10, 4))).toEqual([1, 2, 3, 3]);
    expect(pieceNumber(12, 12, 4)).toBe(3);
  });

  it("refuses counts that are no whole numbers, and piece_bytes of 0", () => {
    expect(() => nextPiece(0, 10, 0)).toThrow(RangeError);
    expect(() => nextPiece(-1, 10, 4)).toThrow(RangeError);
    expect(() => nextPiece(0.5, 10, 4)).toThrow(RangeError);
    expect(() => pieceCount(10, 0)).toThrow(RangeError);
  });

  it("slices the file without reading it", async () => {
    const piece = sliceOf(fileOf(10, 4), { start: 4, end: 8 });
    expect(piece.size).toBe(4);
    expect(piece.type).toBe("");
    expect([...new Uint8Array(await ORIGINAL_ARRAY_BUFFER.call(piece))]).toEqual([2, 2, 2, 2]);
  });
});

describe("the upload's address (Gate 1, A1)", () => {
  it("is the status's url with the ingest's path cut off and the upload's added, a base path kept", () => {
    expect(uploadAddress("https://h.example/api/v1/health/ingest", 12)).toBe("https://h.example/api/v1/health/imports/12");
    expect(uploadAddress("http://localhost:8000/v1/health/ingest", 7)).toBe("http://localhost:8000/v1/health/imports/7");
    expect(uploadAddress("https://trainsync.example.ts.net/v1/health/ingest", 1)).toBe(
      "https://trainsync.example.ts.net/v1/health/imports/1",
    );
  });

  it.each([
    ["a trailing slash", "https://h.example/v1/health/ingest/"],
    ["another last segment", "https://h.example/v1/health/ingestx"],
    ["another path", "https://h.example/v1/health/other"],
    ["a query after it", "https://h.example/v1/health/ingest?x=1"],
    ["the path inside a query", "https://h.example/?x=/v1/health/ingest"],
    ["a base that ends with a slash", "https://h.example//v1/health/ingest"],
    ["a relative url", "/v1/health/ingest"],
    ["another scheme", "ftp://h.example/v1/health/ingest"],
    ["a script", "javascript:alert(1)//v1/health/ingest"],
    ["a user in the url", "https://someone:pw@h.example/v1/health/ingest"],
    ["an empty url", ""],
  ])("gives no address for %s", (_, url) => {
    expect(uploadAddress(url, 12)).toBeNull();
  });

  it("gives no address without a url or a valid id", () => {
    expect(uploadAddress(null, 12)).toBeNull();
    expect(uploadAddress(undefined, 12)).toBeNull();
    for (const id of [0, -1, 1.5, Number.NaN]) expect(uploadAddress("https://h.example/v1/health/ingest", id), String(id)).toBeNull();
  });

  it("takes the open's upload_url only as the upload address of its own import", () => {
    expect(openedAddress("http://localhost:8000/v1/health/imports/12", 12)).toBe("http://localhost:8000/v1/health/imports/12");
    expect(openedAddress("https://h.example/api/v1/health/imports/12", 12)).toBe("https://h.example/api/v1/health/imports/12");
    expect(openedAddress("http://localhost:8000/v1/health/imports/12", 13)).toBeNull();
    expect(openedAddress("http://localhost:8000/v1/health/imports/112", 12)).toBeNull();
    expect(openedAddress("javascript:x//v1/health/imports/12", 12)).toBeNull();
    expect(openedAddress("/v1/health/imports/12", 12)).toBeNull();
    expect(openedAddress(undefined, 12)).toBeNull();
  });

  it("sends a piece to /pieces/<start> of the upload's address", () => {
    expect(pieceAddress(URL_12, 8_388_608)).toBe(`${URL_12}/pieces/8388608`);
  });

  it("rests on the API document: both paths built from the one public base", () => {
    expect(DOC.paths[INGEST_PATH]).toBeDefined();
    expect(DOC.paths[`${UPLOAD_PATH}/{import_id}`]).toBeDefined();
    expect(DOC.paths[`${UPLOAD_PATH}/{import_id}/pieces/{offset}`]).toBeDefined();
    const schemas = DOC.components.schemas;
    expect(schemas.AppleHealthOut?.properties.url?.description).toContain(`\`<PUBLIC_API_BASE_URL>${INGEST_PATH}\``);
    expect(schemas.ImportOpenedOut?.properties.upload_url?.description).toContain(`\`<PUBLIC_API_BASE_URL>${UPLOAD_PATH}/<id>\``);
  });
});

describe("the credential's holder (Fixed 3)", () => {
  it("holds the credential until it is cleared, and shows it in no form of the holder", () => {
    const holder = createSecret();
    expect(holder.get()).toBeNull();
    holder.set(AUTH);
    expect(holder.get()).toBe(AUTH);
    const token = AUTH.slice("Bearer ".length);
    const forms: [string, string][] = [
      ["JSON", JSON.stringify(holder)],
      ["String", String(holder)],
      ["keys", Object.keys(holder).join()],
      ["values", Object.values(holder).map(String).join()],
      ["own properties", Object.getOwnPropertyNames(holder).join()],
    ];
    for (const [place, text] of forms) expect(text, place).not.toContain(token);
    expect(Object.isFrozen(holder)).toBe(true);
    holder.set(AUTH2);
    expect(holder.get()).toBe(AUTH2);
    holder.clear();
    expect(holder.get()).toBeNull();
  });
});

describe("one sender per browser: the import's lock (Fixed 2)", () => {
  it("names the lock by the import", () => {
    expect(lockName(12)).toBe("trainsync-health-import-12");
  });

  it("finds no lock manager without the Web Locks API", () => {
    expect(locksOf(undefined)).toBeNull();
    expect(locksOf({} as Navigator)).toBeNull();
    expect(locksOf({ locks: { request: () => undefined } } as unknown as Navigator)).toBeNull();
    // jsdom has none, as a browser without it or a page outside a secure context.
    expect(locksOf()).toBeNull();
    const locks = new FakeLocks();
    expect(locksOf({ locks } as unknown as Navigator)).toBe(locks);
  });

  it("holds the lock while the task runs; a second holder of this browser gets nothing at once and runs nothing", async () => {
    const fake = new FakeLocks();
    const locks = fake.asLocks();
    let release: () => void = () => undefined;
    const first = withImportLock(locks, 12, () => new Promise<string>((resolve) => (release = () => resolve("sent"))));
    await until(() => fake.holds(lockName(12)), "the first tab holds the lock");
    expect(await lockHeld(locks, 12)).toBe(true);
    expect(await lockHeld(locks, 13)).toBe(false);

    const task = vi.fn(async () => "sent twice");
    let second: Held<string> | undefined;
    void withImportLock(locks, 12, task).then((value) => (second = value));
    await until(() => second !== undefined, "the second tab's answer, at once");
    expect(second).toEqual({ held: false });
    expect(task).not.toHaveBeenCalled();
    expect(await withImportLock(locks, 13, async () => "another import")).toEqual({ held: true, value: "another import" });

    release();
    expect(await first).toEqual({ held: true, value: "sent" });
    expect(await lockHeld(locks, 12)).toBe(false);
  });

  it("lets the lock go when the task fails, and passes the failure on", async () => {
    const fake = new FakeLocks();
    const locks = fake.asLocks();
    await expect(withImportLock(locks, 12, async () => Promise.reject(new Error("broken")))).rejects.toThrow("broken");
    expect(await lockHeld(locks, 12)).toBe(false);
    expect(await withImportLock(locks, 12, async () => "again")).toEqual({ held: true, value: "again" });
  });
});

describe("the send loop", () => {
  let wire: Wire;
  let secret: SecretHolder;
  let controller: AbortController;
  let progress: Progress[];
  let retries: Retry[];

  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
    wire = new Wire();
    wire.install();
    secret = createSecret();
    secret.set(AUTH);
    controller = new AbortController();
    progress = [];
    retries = [];
  });

  afterEach(() => {
    controller.abort();
    vi.useRealTimers();
    expect(wire.overlaps, "a request sent while another one was open").toBe(0);
  });

  interface Run {
    end: UploadEnd | undefined;
  }

  function start(target: Partial<UploadTarget> = {}, file: Blob = fileOf(10, 4)): Run {
    const run: Run = { end: undefined };
    void sendUpload(file, { url: URL_12, size: 10, pieceBytes: 4, received: 0, ...target }, secret, controller.signal, {
      onProgress: (value) => progress.push(value),
      onRetry: (value) => retries.push(value),
    }).then((end) => (run.end = end));
    return run;
  }

  /** How the run ended; fails, without waiting on the clock, if it goes on instead. */
  async function endOf(run: Run): Promise<UploadEnd | undefined> {
    await until(() => run.end !== undefined, "the end of the upload");
    return run.end;
  }

  function state(received: number, value: ImportState = "uploading", size = 10, pieceBytes = 4) {
    return { id: 12, state: value, size, received, piece_bytes: pieceBytes, expires_at: "2026-12-21T09:00:00Z" };
  }

  async function nth(n: number): Promise<WireRequest> {
    await until(() => wire.requests.length >= n, `request ${n}`);
    const request = wire.requests[n - 1];
    if (!request) throw new Error(`no request ${n}`);
    return request;
  }

  /** Answers every piece from request `n` on with the count at its end, until the file is there. */
  async function finish(n: number, size = 10, pieceBytes = 4): Promise<void> {
    for (let index = n; ; index += 1) {
      const request = await nth(index);
      const end = Number(request.url.split("/pieces/")[1]) + (request.body as Blob).size;
      request.respond(200, state(end, end === size ? "queued" : "uploading", size, pieceBytes));
      if (end === size) return;
    }
  }

  it("sends the pieces one after another from the server's count, straight to the upload's address with the credential and no cookie", async () => {
    const run = start();
    const first = await nth(1);
    await settle();
    expect(wire.requests).toHaveLength(1);
    first.respond(200, state(4));
    const second = await nth(2);
    await settle();
    expect(wire.requests).toHaveLength(2);
    second.respond(200, state(8));
    (await nth(3)).respond(200, state(10, "queued"));

    expect(await endOf(run)).toEqual({ kind: "queued" });
    expect(wire.requests.map((r) => [r.via, r.method, r.url])).toEqual([
      ["xhr", "PUT", `${URL_12}/pieces/0`],
      ["xhr", "PUT", `${URL_12}/pieces/4`],
      ["xhr", "PUT", `${URL_12}/pieces/8`],
    ]);
    for (const request of wire.requests) {
      // The credential and nothing else: no Content-Type, and no cookie.
      expect(request.headers).toEqual({ Authorization: AUTH });
      expect(request.cookies).toBe(false);
      expect((request.body as Blob).type).toBe("");
    }
    expect(await Promise.all(wire.requests.map(bytesOf))).toEqual([[1, 1, 1, 1], [2, 2, 2, 2], [3, 3]]);
    expect(progress.map((p) => p.received)).toEqual([4, 8]);
    expect(secret.get()).toBeNull();
  });

  it.each([
    ["nothing of it counted: the same piece again", 4, `${URL_12}/pieces/4`, [2, 2, 2, 2]],
    ["counted, its answer lost: the next piece", 8, `${URL_12}/pieces/8`, [3, 3]],
  ])("goes on after a piece broken off halfway from the server's count, %s", async (_, count, url, bytes) => {
    const run = start();
    (await nth(1)).respond(200, state(4));
    const second = await nth(2);
    second.progress(2);
    expect(progress.at(-1)).toMatchObject({ received: 4, sent: 6, size: 10 });
    second.fail();
    await until(() => retries.length === 1, "the first retry");
    expect(retries[0]).toEqual({ attempt: 1, delayMs: 2_000, at: NOW + 2_000 });

    await vi.advanceTimersByTimeAsync(1_999);
    expect(wire.requests).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    const read = await nth(3);
    expect([read.via, read.method, read.url, read.headers.authorization, read.cookies]).toEqual(["fetch", "GET", URL_12, AUTH, false]);
    read.respond(200, state(count));

    const next = await nth(4);
    expect([next.method, next.url]).toEqual(["PUT", url]);
    expect(await bytesOf(next)).toEqual(bytes);
    await finish(4);
    expect(await endOf(run)).toEqual({ kind: "queued" });
  });

  it.each([
    [500, null],
    [502, null],
    [503, { code: "not_stored", detail: "trainsync could not store this piece just now. Send it again." }],
    [504, null],
  ])("tries again after a %i that stored nothing", async (status, body) => {
    const run = start();
    (await nth(1)).respond(status, body ?? undefined);
    await until(() => retries.length === 1, "the retry");
    await vi.advanceTimersByTimeAsync(2_000);
    (await nth(2)).respond(200, state(0));
    const again = await nth(3);
    expect([again.method, again.url]).toEqual(["PUT", `${URL_12}/pieces/0`]);
    await finish(3);
    expect(await endOf(run)).toEqual({ kind: "queued" });
  });

  it("goes on at once from a wrong_offset's received, not from its own count", async () => {
    const run = start();
    (await nth(1)).respond(409, { code: "wrong_offset", detail: "…", received: 8 });
    const next = await nth(2);
    expect(next.url).toBe(`${URL_12}/pieces/8`);
    expect(await bytesOf(next)).toEqual([3, 3]);
    expect(retries).toEqual([]);
    next.respond(200, state(10, "queued"));
    expect(await endOf(run)).toEqual({ kind: "queued" });
  });

  it("breaks off after three wrong_offsets in a row: something else sends", async () => {
    expect(CONFLICTS_IN_A_ROW).toBe(3);
    const run = start();
    (await nth(1)).respond(409, { code: "wrong_offset", detail: "…", received: 4 });
    (await nth(2)).respond(409, { code: "wrong_offset", detail: "…", received: 8 });
    (await nth(3)).respond(409, { code: "wrong_offset", detail: "…", received: 4 });
    expect(await endOf(run)).toEqual({ kind: "broken", reason: "other_sender", received: 4, retryAt: null, answered: true });
    expect(wire.requests.map((r) => r.url.split("/pieces/")[1])).toEqual(["0", "4", "8"]);
    expect(secret.get()).toBe(AUTH);
  });

  it("starts the count of wrong_offsets again after a piece of its own is counted", async () => {
    const run = start({ size: 20 }, fileOf(20, 4));
    const wrong = (received: number) => ({ code: "wrong_offset", detail: "…", received });
    (await nth(1)).respond(409, wrong(4));
    (await nth(2)).respond(409, wrong(8));
    (await nth(3)).respond(200, state(12, "uploading", 20));
    (await nth(4)).respond(409, wrong(16));
    (await nth(5)).respond(409, wrong(12));
    const sixth = await nth(6);
    expect(sixth.url).toBe(`${URL_12}/pieces/12`);
    sixth.respond(409, wrong(16));
    expect(await endOf(run)).toMatchObject({ kind: "broken", reason: "other_sender", received: 16 });
  });

  it.each([["a piece"], ["a read of the state"]])("ends on a 401 to %s, and the credential goes", async (where) => {
    const run = start();
    const first = await nth(1);
    const refused = { code: "credential_refused", detail: "This is not a valid token for this upload." };
    if (where === "a piece") {
      first.respond(401, refused, { "WWW-Authenticate": "Bearer" });
    } else {
      first.fail();
      await until(() => retries.length === 1, "the retry");
      await vi.advanceTimersByTimeAsync(2_000);
      (await nth(2)).respond(401, refused, { "WWW-Authenticate": "Bearer" });
    }
    expect(await endOf(run)).toEqual({ kind: "refused" });
    expect(secret.get()).toBeNull();
    const made = wire.requests.length;
    await vi.advanceTimersByTimeAsync(120_000);
    expect(wire.requests).toHaveLength(made);
  });

  it.each([
    ["at the first piece, an hour", 0, "3600", NOW + 3_600_000],
    ["after a piece, two minutes", 4, "120", NOW + 120_000],
  ])("breaks off on no_room until its Retry-After, %s, and holds the credential", async (_, counted, header, at) => {
    const run = start();
    if (counted > 0) (await nth(1)).respond(200, state(counted));
    const piece = await nth(counted > 0 ? 2 : 1);
    piece.respond(503, { code: "no_room", detail: "The server has no room for this file just now." }, { "Retry-After": header });
    expect(await endOf(run)).toEqual({ kind: "broken", reason: "no_room", received: counted, retryAt: at, answered: true });
    expect(secret.get()).toBe(AUTH);
    const made = wire.requests.length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(wire.requests).toHaveLength(made);
  });

  it("reads Retry-After as seconds or as a date", () => {
    expect(retryAt(null, NOW)).toBeNull();
    expect(retryAt("3600", NOW)).toBe(NOW + 3_600_000);
    expect(retryAt(" 120 ", NOW)).toBe(NOW + 120_000);
    expect(retryAt("Sun, 20 Dec 2026 10:30:00 GMT", NOW)).toBe(Date.parse("2026-12-20T10:30:00Z"));
    expect(retryAt("Sun, 20 Dec 2026 08:00:00 GMT", NOW)).toBe(NOW);
    for (const value of ["soon", "-5", "1.5", "", "2026-12-20T10:30:00Z", "Sun, 20 Dec 2026 10:30:00"]) {
      expect(retryAt(value, NOW), value).toBeNull();
    }
  });

  it.each([
    [413, "too_large"],
    [411, "length_required"],
  ])("breaks off on a %i with its reason, and holds the credential for Go on", async (status, code) => {
    const run = start();
    (await nth(1)).respond(200, state(4));
    (await nth(2)).respond(status, { code, detail: "…" });
    expect(await endOf(run)).toEqual({ kind: "broken", reason: code, received: 4, retryAt: null, answered: true });
    expect(secret.get()).toBe(AUTH);
  });

  it("aborts a piece after a minute without progress once the upload has had progress, and tries it again", async () => {
    const run = start();
    const first = await nth(1);
    first.progress(4);
    first.bodySent();
    first.respond(200, state(4));
    const second = await nth(2);
    await vi.advanceTimersByTimeAsync(STALL_MS - 1);
    expect(second.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(second.aborted).toBe(true);
    await until(() => retries.length === 1, "the retry after the stall");
    await vi.advanceTimersByTimeAsync(2_000);
    const read = await nth(3);
    expect(read.method).toBe("GET");
    read.respond(200, state(4));
    expect((await nth(4)).url).toBe(`${URL_12}/pieces/4`);
    await finish(4);
    expect(await endOf(run)).toEqual({ kind: "queued" });
  });

  it("keeps a slow piece going while it moves; a minute without progress aborts it", async () => {
    expect(STALL_MS).toBe(60_000);
    const run = start();
    const first = await nth(1);
    first.progress(1);
    await vi.advanceTimersByTimeAsync(59_999);
    first.progress(2);
    await vi.advanceTimersByTimeAsync(59_999);
    expect(first.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(first.aborted).toBe(true);
    await until(() => retries.length === 1, "the retry after the stall");
    controller.abort();
    expect(await endOf(run)).toEqual({ kind: "aborted" });
  });

  it("never aborts for a stall before the upload has had a progress event: a piece answered after 90 s ends 200 (A7)", async () => {
    const run = start();
    const first = await nth(1);
    first.bodySent();
    await vi.advanceTimersByTimeAsync(90_000);
    expect(first.aborted).toBe(false);
    first.respond(200, state(4));
    const second = await nth(2);
    await vi.advanceTimersByTimeAsync(90_000);
    expect(second.aborted).toBe(false);
    second.respond(200, state(8));
    (await nth(3)).respond(200, state(10, "queued"));
    expect(await endOf(run)).toEqual({ kind: "queued" });
    expect(retries).toEqual([]);
  });

  it.each([
    ["no answer ever: the page cannot reach the address", "fail", "fail", false],
    ["a 502, then no answer", 502, "fail", true],
    ["no answer to the piece, a 503 to each read", "fail", 503, true],
  ])("breaks off after five tries, about a minute, %s; Go on starts from a fresh read", async (_, toPiece, toReads, answered) => {
    const run = start();
    const first = await nth(1);
    if (toPiece === "fail") first.fail();
    else first.respond(Number(toPiece));
    for (let k = 0; k < RETRY_DELAYS_MS.length; k += 1) {
      await until(() => retries.length === k + 1, `retry ${k + 1}`);
      await vi.advanceTimersByTimeAsync((RETRY_DELAYS_MS[k] ?? 0) - 1);
      expect(wire.requests, `before the end of wait ${k + 1}`).toHaveLength(1 + k);
      await vi.advanceTimersByTimeAsync(1);
      const read = await nth(2 + k);
      expect(read.method).toBe("GET");
      if (toReads === "fail") read.fail();
      else read.respond(Number(toReads), { code: "not_stored", detail: "…" });
    }
    expect(await endOf(run)).toEqual({ kind: "broken", reason: "tries", received: 0, retryAt: null, answered });
    expect(retries.map((r) => r.delayMs)).toEqual([2_000, 4_000, 8_000, 16_000, 30_000]);
    expect(secret.get()).toBe(AUTH);

    const again = start({ readFirst: true });
    const read = await nth(7);
    expect([read.method, read.url]).toEqual(["GET", URL_12]);
    read.respond(200, state(8));
    const piece = await nth(8);
    expect(piece.url).toBe(`${URL_12}/pieces/8`);
    piece.respond(200, state(10, "queued"));
    expect(await endOf(again)).toEqual({ kind: "queued" });
  });

  it("gives up a read of the state after 30 s, as one more try", async () => {
    expect(STATE_TIMEOUT_MS).toBe(30_000);
    start();
    (await nth(1)).fail();
    await until(() => retries.length === 1, "the retry");
    await vi.advanceTimersByTimeAsync(2_000);
    const read = await nth(2);
    await vi.advanceTimersByTimeAsync(29_999);
    expect(read.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(read.aborted).toBe(true);
    await until(() => retries.length === 2, "the second retry");
    expect(retries[1]).toMatchObject({ attempt: 2, delayMs: 4_000 });
  });

  it("treats a 200 that moves nothing as a failed try", async () => {
    const run = start();
    (await nth(1)).respond(200, state(4));
    (await nth(2)).respond(200, state(4));
    await until(() => retries.length === 1, "the retry");
    await vi.advanceTimersByTimeAsync(2_000);
    (await nth(3)).respond(200, state(8));
    await finish(4);
    expect(await endOf(run)).toEqual({ kind: "queued" });
  });

  it.each([
    ["queued: the whole file is there", "queued", { kind: "queued" }],
    ["reading: it takes no more pieces", "reading", { kind: "ended", state: "reading" }],
  ])("ends when a read of the state finds it %s, and the credential goes", async (_, value, end) => {
    const run = start();
    (await nth(1)).fail();
    await until(() => retries.length === 1, "the retry");
    await vi.advanceTimersByTimeAsync(2_000);
    (await nth(2)).respond(200, state(10, value as ImportState));
    expect(await endOf(run)).toEqual(end);
    expect(secret.get()).toBeNull();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(wire.requests).toHaveLength(2);
  });

  it("sends each request with the credential held at that moment", async () => {
    const run = start();
    const first = await nth(1);
    secret.set(AUTH2);
    first.respond(200, state(4));
    expect((await nth(2)).headers.Authorization).toBe(AUTH2);
    secret.clear();
    (await nth(2)).respond(200, state(8));
    expect(await endOf(run)).toEqual({ kind: "aborted" });
    expect(wire.requests).toHaveLength(2);
  });

  it.each([["a piece in flight"], ["a wait"], ["a read of the state"]])("ends quietly when the page aborts %s", async (during) => {
    const run = start();
    const first = await nth(1);
    if (during !== "a piece in flight") {
      first.fail();
      await until(() => retries.length === 1, "the retry");
      if (during === "a read of the state") {
        await vi.advanceTimersByTimeAsync(2_000);
        await nth(2);
      }
    }
    controller.abort();
    expect(await endOf(run)).toEqual({ kind: "aborted" });
    expect(wire.requests.every((r) => r.done)).toBe(true);
    expect(wire.requests.at(-1)?.aborted).toBe(during !== "a wait");
    const made = wire.requests.length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(wire.requests).toHaveLength(made);
  });

  it("never reads the file: each piece is a slice the browser sends (Fixed 4)", async () => {
    const proto = Blob.prototype as unknown as Record<string, unknown>;
    const readers = ["arrayBuffer", "text", "stream", "bytes"]
      .filter((name) => typeof proto[name] === "function")
      .map((name) => vi.spyOn(Blob.prototype, name as "arrayBuffer"));
    expect(readers.length).toBeGreaterThanOrEqual(2);
    const fileReader = vi.fn();
    vi.stubGlobal("FileReader", fileReader);
    const slice = vi.spyOn(Blob.prototype, "slice");

    const run = start();
    await finish(1);
    expect(await endOf(run)).toEqual({ kind: "queued" });
    for (const reader of readers) expect(reader).not.toHaveBeenCalled();
    expect(fileReader).not.toHaveBeenCalled();
    expect(slice.mock.calls).toEqual([
      [0, 4],
      [4, 8],
      [8, 10],
    ]);
  });
});
