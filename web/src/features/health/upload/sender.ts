/**
 * The send loop of an import's upload (P9.20; flow 1i, steps 2 and 3): one piece after another,
 * each awaited before the next is cut, each from the byte the server's last answer named. After a
 * failed piece the loop waits, reads the upload's state and goes on from the server's count, never
 * from one the page kept: a piece the server counted whose answer was lost is not sent again, and
 * one it did not count is (the next pieces are written over what a broken one left).
 *
 * | The piece's answer                          | The loop                                          |
 * | ------------------------------------------- | ------------------------------------------------- |
 * | `200` `uploading`                           | goes on from its `received`; the tries start again |
 * | `200` `queued`                              | ends: the file is there; the credential goes      |
 * | no answer, `500`, `502`, `503 not_stored`, `504`, a stall | waits, reads the state, goes on; after five tries: broken off |
 * | `409 wrong_offset`                          | goes on from its `received`; three in a row: broken off, something else sends |
 * | `401 credential_refused`                    | ends: the credential goes; the page reads the import |
 * | `503 no_room`                               | broken off until `Retry-After`                    |
 * | `413 too_large`, `411 length_required`      | broken off                                        |
 * | aborted                                     | ends quietly                                      |
 *
 * Time comes from the injected `sleep` and `now` (`CLAUDE.md`). Nothing here logs.
 */
import type { ImportState, UploadState } from "@/features/health/types";
import { pieceAddress } from "@/features/health/upload/address";
import { nextPiece, sliceOf, type Piece } from "@/features/health/upload/pieces";
import type { SecretHolder } from "@/features/health/upload/secret";
import { browserTransport, type Answer, type Transport } from "@/features/health/upload/transport";

/** The waits before each try after a failure: one more each time, about a minute in all. */
export const RETRY_DELAYS_MS: readonly number[] = [2_000, 4_000, 8_000, 16_000, 30_000];
/** `409 wrong_offset` this many times in a row, with no piece of this page counted between them. */
export const CONFLICTS_IN_A_ROW = 3;

/** What the loop is told at the start: the upload and where the server stands. */
export interface UploadTarget {
  /** The upload's address: the open's `upload_url`, or after a reload the one of `address.ts`. */
  url: string;
  size: number;
  pieceBytes: number;
  /** The bytes the server has: the open's `received` (0) or a new token's. */
  received: number;
  /**
   * Read the upload's state before the first piece, as "Go on" after a break does: the count the
   * page last saw may be behind the server's.
   */
  readFirst?: boolean;
}

export interface Progress {
  /** The bytes the server has counted. */
  received: number;
  /** Those and the bytes of the piece in flight that the browser reports sent. */
  sent: number;
  size: number;
  piece: Piece;
}

export interface Retry {
  /** The try that comes after the wait, from 1. */
  attempt: number;
  delayMs: number;
  /** When the wait ends, by `now`. */
  at: number;
}

export type BrokenReason =
  /** The tries ran out. */
  | "tries"
  /** The server has no room: go on after `retryAt`. */
  | "no_room"
  /** `409 wrong_offset` three times in a row. */
  | "other_sender"
  /** `413`: a piece did not fit the upload. */
  | "too_large"
  /** `411`: the browser sent a piece without its length. */
  | "length_required";

export type UploadEnd =
  /** The whole file has arrived and waits to be read. The credential is cleared. */
  | { kind: "queued" }
  /** `401`: the credential is dead (replaced, the import ended, it ran out). It is cleared. */
  | { kind: "refused" }
  /** The upload's state says it takes no more pieces. The credential is cleared. */
  | { kind: "ended"; state: ImportState }
  /** The upload has not ended and can go on; the credential stays held for "Go on". */
  | {
      kind: "broken";
      reason: BrokenReason;
      received: number;
      /** `no_room`: when to go on, by `now`; null if the answer named no time. */
      retryAt: number | null;
      /** Whether any request to the upload's address got an HTTP answer in this run. */
      answered: boolean;
    }
  /** Aborted by the page, or the credential was cleared meanwhile. */
  | { kind: "aborted" };

export interface SenderOptions {
  transport?: Transport;
  /** Resolves true once `ms` have passed, false when `signal` aborts first. */
  sleep?: (ms: number, signal: AbortSignal) => Promise<boolean>;
  now?: () => number;
  onProgress?: (progress: Progress) => void;
  onRetry?: (retry: Retry) => void;
}

/** A wait on the page's clock that an abort ends early. */
export function sleep(ms: number, signal: AbortSignal): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    if (signal.aborted) {
      resolve(false);
      return;
    }
    const onAbort = (): void => {
      clearTimeout(timer);
      resolve(false);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve(true);
    }, ms);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

/** The body of a `200` of the upload's address, if it is one. */
function uploadStateOf(body: unknown): UploadState | null {
  if (!body || typeof body !== "object") return null;
  const state = body as Partial<UploadState>;
  return typeof state.state === "string" &&
    isCount(state.received) &&
    isCount(state.size) &&
    isCount(state.piece_bytes) &&
    state.piece_bytes > 0 &&
    state.received <= state.size
    ? (state as UploadState)
    : null;
}

function codeOf(body: unknown): string | null {
  const code = body && typeof body === "object" ? (body as { code?: unknown }).code : undefined;
  return typeof code === "string" ? code : null;
}

/** An HTTP date (IMF-fixdate), the one form of a date `Retry-After` takes; `Date.parse` reads far more. */
const HTTP_DATE = /^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4} \d{2}:\d{2}:\d{2} GMT$/;

/** `Retry-After` in seconds (the API's form) or as an HTTP date, as a time by `now`; null without one. */
export function retryAt(header: string | null, now: number): number | null {
  if (header === null) return null;
  const value = header.trim();
  if (/^\d{1,9}$/.test(value)) return now + Number(value) * 1000;
  if (!HTTP_DATE.test(value)) return null;
  const date = Date.parse(value);
  return Number.isNaN(date) ? null : Math.max(date, now);
}

/**
 * Sends `file` from where the server stands until the upload ends, breaks off or is aborted. The
 * credential is read from `secret` for each request, so a new token (`set`) takes effect at the
 * next one; it is cleared here on the ends that end the upload.
 */
export async function sendUpload(
  file: Blob,
  target: UploadTarget,
  secret: SecretHolder,
  signal: AbortSignal,
  options: SenderOptions = {},
): Promise<UploadEnd> {
  const transport = options.transport ?? browserTransport;
  const wait = options.sleep ?? sleep;
  const now = options.now ?? Date.now;
  const size = target.size;
  let received = target.received;
  let pieceBytes = target.pieceBytes;
  let failures = 0;
  let conflicts = 0;
  let answered = false;
  // Gate 1, A7: the stall check aborts from a piece's start once a piece of this run had progress.
  let progressSeen = false;
  let mode: "send" | "read" = target.readFirst ? "read" : "send";

  const broken = (reason: BrokenReason, at: number | null = null): UploadEnd => ({
    kind: "broken",
    reason,
    received,
    retryAt: at,
    answered,
  });
  const ended = (end: UploadEnd): UploadEnd => {
    secret.clear();
    return end;
  };
  /** What a state of the upload, from a piece's `200` or a read, says: go on, or the end. */
  const judge = (state: UploadState): UploadEnd | "go on" => {
    received = state.received;
    pieceBytes = state.piece_bytes;
    if (state.state === "queued") return ended({ kind: "queued" });
    if (state.state !== "uploading") return ended({ kind: "ended", state: state.state });
    return "go on";
  };
  /** A failed try: wait, then read the state. Undefined while tries are left. */
  const failed = async (): Promise<UploadEnd | undefined> => {
    failures += 1;
    if (failures > RETRY_DELAYS_MS.length) return broken("tries");
    const delayMs = RETRY_DELAYS_MS[failures - 1] ?? 0;
    options.onRetry?.({ attempt: failures, delayMs, at: now() + delayMs });
    if (!(await wait(delayMs, signal))) return { kind: "aborted" };
    mode = "read";
    return undefined;
  };

  /** What the answer of a piece means; undefined to go on with the next one. */
  const afterPiece = async (
    answer: Extract<Answer, { kind: "answer" }>,
    piece: Piece,
  ): Promise<UploadEnd | undefined> => {
    const code = codeOf(answer.body);
    if (answer.status === 200) {
      const state = uploadStateOf(answer.body);
      // A `200` that does not move the count past the piece's start moved nothing: a failed try.
      if (state === null || (state.state === "uploading" && state.received <= piece.start)) return failed();
      const end = judge(state);
      if (end !== "go on") return end;
      failures = 0;
      conflicts = 0;
      options.onProgress?.({ received, sent: received, size, piece });
      return undefined;
    }
    if (answer.status === 401) return ended({ kind: "refused" });
    if (answer.status === 409 && code === "wrong_offset") {
      const at = (answer.body as { received?: unknown }).received;
      if (!isCount(at) || at > size) return failed();
      conflicts += 1;
      received = at;
      if (conflicts >= CONFLICTS_IN_A_ROW) return broken("other_sender");
      return undefined;
    }
    if (answer.status === 503 && code === "no_room") return broken("no_room", retryAt(answer.retryAfter, now()));
    if (answer.status === 413) return broken("too_large");
    if (answer.status === 411) return broken("length_required");
    // `500`, `502`, `503 not_stored`, `504` and whatever else no rule names: a failed try.
    return failed();
  };

  for (;;) {
    const authorization = secret.get();
    if (signal.aborted || authorization === null) return { kind: "aborted" };

    if (mode === "read") {
      const answer = await transport.readState(target.url, authorization, signal);
      if (answer.kind === "aborted") return { kind: "aborted" };
      if (answer.kind === "answer") answered = true;
      if (answer.kind === "answer" && answer.status === 401) return ended({ kind: "refused" });
      const state = answer.kind === "answer" && answer.status === 200 ? uploadStateOf(answer.body) : null;
      // A state that says "uploading" with the whole file there gives no piece to send: a failed try.
      if (state && !(state.state === "uploading" && state.received >= state.size)) {
        const end = judge(state);
        if (end !== "go on") return end;
        mode = "send";
        continue;
      }
      const end = await failed();
      if (end) return end;
      continue;
    }

    const piece = nextPiece(received, size, pieceBytes);
    if (piece === null) {
      // The page's count says the file is there, yet no answer said `queued`: ask the server.
      mode = "read";
      const end = await failed();
      if (end) return end;
      continue;
    }
    const answer = await transport.sendPiece({
      url: pieceAddress(target.url, piece.start),
      authorization,
      body: sliceOf(file, piece),
      signal,
      watchStall: progressSeen,
      onProgress: (sent) => {
        progressSeen = true;
        const inPiece = Math.min(Math.max(sent, 0), piece.end - piece.start);
        options.onProgress?.({ received, sent: piece.start + inPiece, size, piece });
      },
    });
    progressSeen = progressSeen || answer.progressed;
    if (answer.kind === "aborted") return { kind: "aborted" };
    if (answer.kind === "network") {
      const end = await failed();
      if (end) return end;
      continue;
    }
    answered = true;
    const end = await afterPiece(answer, piece);
    if (end) return end;
  }
}
