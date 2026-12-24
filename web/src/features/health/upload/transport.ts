/**
 * The two requests to an import's own upload address (P9.20; flow 1i, steps 2 to 4), from the
 * browser straight to the API, never through the BFF (brief Fixed 1). Both carry the import's
 * credential in `Authorization` and no cookie: the API's CORS rule for these two paths allows one
 * origin without credentials, and a credentialed request would be refused.
 *
 * A piece goes by `XMLHttpRequest`, for what `fetch` cannot give: the bytes sent within a piece
 * (`upload.onprogress`) and so a stalled piece told from a slow one. A piece has no other time limit
 * (`docs/research/large-uploads-through-funnel.md`, "Frontend": no short client timeout). The
 * state is read by `fetch`. Neither logs anything, and neither reads the file: the body of a piece
 * is a slice that the browser sends from the disk.
 */

/** What a request to the upload's address came to. */
export type Answer =
  /** An HTTP answer: its status, its JSON body (null if none) and its `Retry-After`. */
  | { kind: "answer"; status: number; body: unknown; retryAfter: string | null }
  /** No answer: offline, a connection reset, refused by CORS, or stalled. */
  | { kind: "network" }
  /** Aborted by the page (a cancel, the page left). */
  | { kind: "aborted" };

export type PieceAnswer = Answer & {
  /** Whether the browser reported upload progress for this piece. */
  progressed: boolean;
};

export interface PieceRequest {
  /** `<upload_url>/pieces/<start>`. */
  url: string;
  /** The value of the `Authorization` header: `Bearer ` and the import's token. */
  authorization: string;
  /** The piece: a slice of the file. */
  body: Blob;
  signal: AbortSignal;
  /**
   * Whether a stall aborts this piece from its start (Gate 1, A7): true once a piece of this upload
   * has had a progress event. Before that, only a progress event arms the stall check: a browser
   * that reports no upload progress must not have every slow piece aborted, and its own network
   * error ends a dead connection.
   */
  watchStall: boolean;
  /** The bytes of this piece sent so far, as the browser reports them. */
  onProgress?: (sent: number) => void;
}

export interface Transport {
  sendPiece(request: PieceRequest): Promise<PieceAnswer>;
  readState(url: string, authorization: string, signal: AbortSignal): Promise<Answer>;
}

/** No progress for this long aborts a piece, once the stall check is armed: a failed try. */
export const STALL_MS = 60_000;
/** The longest a read of the upload's state may take. */
export const STATE_TIMEOUT_MS = 30_000;

function parsed(text: string): unknown {
  if (text === "") return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

/** A piece by `XMLHttpRequest`: `PUT`, the credential, the slice as the body, no cookie. */
export function sendPiece(request: PieceRequest): Promise<PieceAnswer> {
  return new Promise<PieceAnswer>((resolve) => {
    let progressed = false;
    if (request.signal.aborted) {
      resolve({ kind: "aborted", progressed });
      return;
    }
    const xhr = new XMLHttpRequest();
    let stalled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let settled = false;

    const disarm = (): void => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
    };
    const arm = (): void => {
      disarm();
      timer = setTimeout(() => {
        stalled = true;
        xhr.abort();
      }, STALL_MS);
    };
    const onAbort = (): void => xhr.abort();
    const finish = (answer: Answer): void => {
      if (settled) return;
      settled = true;
      disarm();
      request.signal.removeEventListener("abort", onAbort);
      resolve({ ...answer, progressed });
    };

    xhr.open("PUT", request.url);
    xhr.withCredentials = false;
    xhr.setRequestHeader("Authorization", request.authorization);
    xhr.upload.onprogress = (event: ProgressEvent) => {
      progressed = true;
      arm();
      request.onProgress?.(event.loaded);
    };
    // The body is out: the stall check, once armed, now waits for the answer.
    xhr.upload.onload = () => {
      if (progressed || request.watchStall) arm();
    };
    xhr.onload = () =>
      finish({
        kind: "answer",
        status: xhr.status,
        body: parsed(xhr.responseText),
        retryAfter: xhr.getResponseHeader("Retry-After"),
      });
    xhr.onerror = () => finish({ kind: "network" });
    xhr.ontimeout = () => finish({ kind: "network" });
    xhr.onabort = () => finish(stalled ? { kind: "network" } : { kind: "aborted" });
    request.signal.addEventListener("abort", onAbort, { once: true });
    if (request.watchStall) arm();
    xhr.send(request.body);
  });
}

/** The upload's state by `fetch`: `GET` with the credential, no cookie, at most `STATE_TIMEOUT_MS`. */
export async function readState(url: string, authorization: string, signal: AbortSignal): Promise<Answer> {
  if (signal.aborted) return { kind: "aborted" };
  const controller = new AbortController();
  const onAbort = (): void => controller.abort();
  signal.addEventListener("abort", onAbort, { once: true });
  const timer = setTimeout(() => controller.abort(), STATE_TIMEOUT_MS);
  try {
    const response = await fetch(url, {
      method: "GET",
      headers: { Authorization: authorization, Accept: "application/json" },
      credentials: "omit",
      cache: "no-store",
      signal: controller.signal,
    });
    const body = parsed(await response.text());
    return { kind: "answer", status: response.status, body, retryAfter: response.headers.get("Retry-After") };
  } catch {
    return signal.aborted ? { kind: "aborted" } : { kind: "network" };
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", onAbort);
  }
}

/** The browser's transport. */
export const browserTransport: Transport = { sendPiece, readState };
