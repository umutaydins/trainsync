import "server-only";

import { serverEnv } from "@/lib/env";

export type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
export type MutationMethod = "POST" | "PUT" | "PATCH" | "DELETE";

/**
 * The BFF's error code when the API cannot be reached at all (network error or timeout). An API
 * error for clients, not copy: the screens say it in the user's language (`common.states`).
 */
export const BACKEND_UNREACHABLE =
  "The trainsync backend is not answering (the server may be asleep or offline). Your data is safe; try again in a few minutes.";

const READ: readonly Method[] = ["GET"];
const READ_WRITE: readonly Method[] = ["GET", "POST", "PUT", "DELETE"];
const READ_WRITE_PATCH: readonly Method[] = [...READ_WRITE, "PATCH"];
const READ_PATCH: readonly Method[] = ["GET", "PATCH"];
const READ_DELETE: readonly Method[] = ["GET", "DELETE"];
const POST_ONLY: readonly Method[] = ["POST"];
const PUT_ONLY: readonly Method[] = ["PUT"];
const DELETE_ONLY: readonly Method[] = ["DELETE"];

/** Shown when the API refuses the session (expired, revoked, signed out elsewhere). */
export const NOT_SIGNED_IN = "not signed in";

/**
 * The only API paths and methods the web app may use (ADR 0011). A path that matches no rule is
 * 404, a path that matches with another method is 405. Rules are checked against already
 * validated segments (see `splitPath`), so `**` cannot be escaped with `..` or encoded slashes.
 */
export const RULES: readonly { pattern: RegExp; methods: readonly Method[] }[] = [
  { pattern: /^\/v1\/activities$/, methods: READ },
  { pattern: /^\/v1\/activities\/\d{1,20}$/, methods: READ },
  { pattern: /^\/v1\/stats\/weekly$/, methods: READ },
  { pattern: /^\/v1\/stats\/(?:summary|series|heatmap|prs)$/, methods: READ },
  { pattern: /^\/v1\/sync\/status$/, methods: READ },
  // The account (P8.1-P8.6). The web app deletes it and signs out through its own route
  // handlers, which also end the browser session.
  { pattern: /^\/v1\/me$/, methods: [...READ_PATCH, "DELETE"] },
  { pattern: /^\/v1\/me\/strava\/authorize-url$/, methods: POST_ONLY },
  { pattern: /^\/v1\/me\/settings$/, methods: READ_PATCH },
  { pattern: /^\/v1\/me\/password$/, methods: POST_ONLY },
  { pattern: /^\/v1\/me\/sessions$/, methods: READ },
  { pattern: /^\/v1\/me\/sessions\/\d{1,20}$/, methods: DELETE_ONLY },
  { pattern: /^\/v1\/me\/(?:telegram|strava)$/, methods: READ_DELETE },
  { pattern: /^\/v1\/me\/telegram\/code$/, methods: POST_ONLY },
  // Hevy (P9.18, ADR 0040): the connection (read, connect with a key, the routine push switch,
  // disconnect), the webhook secret (make, remove), the exercise links (list, re-link one). A
  // template id is Hevy's: 8 characters for a built-in template, a UUID for the user's own.
  { pattern: /^\/v1\/me\/hevy$/, methods: ["GET", "PUT", "PATCH", "DELETE"] },
  { pattern: /^\/v1\/me\/hevy\/webhook-secret$/, methods: ["POST", "DELETE"] },
  { pattern: /^\/v1\/me\/hevy\/exercises$/, methods: READ },
  { pattern: /^\/v1\/me\/hevy\/exercises\/[A-Za-z0-9-]{1,64}$/, methods: PUT_ONLY },
  // The body and the goals (P9.8, ADR 0042): the progress hub reads the trend, the samples and the
  // daily totals, and makes, changes, ends and deletes goals. No screen writes a measurement.
  { pattern: /^\/v1\/body\/(?:trend|daily-totals|measurements)$/, methods: READ },
  { pattern: /^\/v1\/goals$/, methods: ["GET", "POST"] },
  { pattern: /^\/v1\/goals\/\d{1,20}$/, methods: ["PATCH", "DELETE"] },
  { pattern: /^\/v1\/goals\/\d{1,20}\/progress$/, methods: READ },
  // The weekly review's proposals (P9.21, ADR 0045 to 0047): the inbox reads them, approves all or
  // some, rejects with a note, asks for a draft or an explanation. A proposal's own read is not used.
  { pattern: /^\/v1\/proposals$/, methods: READ },
  { pattern: /^\/v1\/proposals\/draft$/, methods: POST_ONLY },
  { pattern: /^\/v1\/proposals\/\d{1,20}\/(?:approve|reject|explanation)$/, methods: POST_ONLY },
  // Apple Health (P9.21, ADR 0049): when the Shortcut last sent, and its token made, replaced or
  // removed. The token is in the answer of the POST alone; the ingest itself is never forwarded.
  { pattern: /^\/v1\/me\/apple-health$/, methods: READ },
  { pattern: /^\/v1\/me\/apple-health\/token$/, methods: ["POST", "DELETE"] },
  // The import of a Health export (P9.20, ADR 0050): the list and the open, one import's read and
  // its cancel, a new token for its upload. The pieces and the upload's own state go from the
  // browser straight to the API under the import's own token (`/v1/health/imports/…`), which no
  // rule here matches (ADR 0011, "Update (P9.3, Apple Health import)").
  { pattern: /^\/v1\/me\/apple-health\/imports$/, methods: ["GET", "POST"] },
  { pattern: /^\/v1\/me\/apple-health\/imports\/\d{1,20}$/, methods: READ_DELETE },
  { pattern: /^\/v1\/me\/apple-health\/imports\/\d{1,20}\/token$/, methods: POST_ONLY },
  { pattern: /^\/v1\/me\/export$/, methods: READ },
  { pattern: /^\/v1\/me\/coach-preview$/, methods: READ },
  // Owner only; the API answers 403 to everyone else.
  { pattern: /^\/v1\/admin\/(?:invites|users)$/, methods: ["GET", "POST"] },
  { pattern: /^\/v1\/admin\/invites\/\d{1,20}$/, methods: DELETE_ONLY },
  { pattern: /^\/v1\/admin\/users\/\d{1,20}\/reset-link$/, methods: POST_ONLY },
  // Partial updates of a food (P6.4) or a custom exercise (P6.2); the first matching rule wins.
  { pattern: /^\/v1\/nutrition\/foods\/\d{1,20}$/, methods: READ_WRITE_PATCH },
  { pattern: /^\/v1\/training\/exercises\/\d{1,20}$/, methods: READ_WRITE_PATCH },
  // `/v1/training/**`, `/v1/nutrition/**`, `/v1/checkins/**` (the roots included).
  { pattern: /^\/v1\/(?:training|nutrition|checkins)(?:\/[^/]+)*$/, methods: READ_WRITE },
];

/**
 * One path segment: ids, UUIDs, dates, slugs. No leading dot (so no `.`/`..`), no `/`, `\`, `%`,
 * whitespace or other characters a URL parser could reinterpret.
 */
const SEGMENT = /^[A-Za-z0-9_~-][A-Za-z0-9_.~-]{0,127}$/;
const MAX_SEGMENTS = 16;

/**
 * Per-request budget for the API call. Below Vercel's default function limit (P7.6), so a Mac
 * that is asleep or offline gives a friendly "backend unreachable" answer, not a platform timeout.
 */
export const DEFAULT_TIMEOUT_MS = 8_000;

/**
 * The budget of the two calls that wait for a language model (P9.21, brief Fixed 6): a draft and an
 * explanation. The API gives the model 25 s (flow 7i, step 4); 5 s more cover what the route does
 * around the call (a read, the quota, the rules, a transaction that may wait on the program row), as
 * the bot's 30 s for an explanation do. The function's own limit is `maxDuration` of the BFF route.
 */
export const LLM_TIMEOUT_MS = 30_000;
const LLM_PATHS = /^\/v1\/proposals\/(?:draft|\d{1,20}\/explanation)$/;

function timeoutMs(path: string): number {
  const value = Number(process.env.UPSTREAM_TIMEOUT_MS);
  const general = Number.isFinite(value) && value > 0 ? value : DEFAULT_TIMEOUT_MS;
  // The larger of the two, so that an operator's longer general timeout is not shortened. `RULES`
  // let only a POST reach these two paths.
  return LLM_PATHS.test(path) ? Math.max(general, LLM_TIMEOUT_MS) : general;
}

/** Largest mutation body the BFF forwards to the API. */
export const MAX_BODY_BYTES = 64 * 1024;

/** `/a/b` → `["a", "b"]`, or null if any segment is unsafe. */
function splitPath(path: string): string[] | null {
  if (!path.startsWith("/")) return null;
  const segments = path.slice(1).split("/");
  if (segments.length > MAX_SEGMENTS) return null;
  return segments.every((segment) => SEGMENT.test(segment)) ? segments : null;
}

/** Methods allowed on `path`, or null when the path is not allowlisted at all. */
export function allowedMethods(path: string): readonly Method[] | null {
  if (!splitPath(path)) return null;
  return RULES.find((rule) => rule.pattern.test(path))?.methods ?? null;
}

export function isAllowed(method: Method, path: string): boolean {
  return allowedMethods(path)?.includes(method) ?? false;
}

export function isAllowedPath(path: string): boolean {
  return isAllowed("GET", path);
}

const DEMO_HEADER = "x-trainsync-demo";
export const DEMO_READ_ONLY = "This is a read-only demo.";

export type UpstreamResult =
  | { ok: true; status: number; data: unknown }
  | { ok: false; status: number; error: string; detail?: unknown; retryAfter?: string | null };

type Fetch = typeof fetch;

/**
 * GET an allowlisted API path as the signed-in user. Shared by the BFF route handler
 * (browser → /api/ts/...) and by server components (lib/api.ts).
 */
export function upstreamGet(
  path: string,
  search: URLSearchParams,
  token: string | null,
  fetchImpl: Fetch = fetch,
): Promise<UpstreamResult> {
  return upstreamRequest("GET", path, search, null, token, fetchImpl);
}

/**
 * Send an allowlisted request as the signed-in user (`Authorization: Bearer <token>`; the shared
 * API key never serves a user request, ADR 0034). `body` is already validated JSON text (or
 * null). Only the status and the JSON body of the answer are used; upstream headers are never
 * passed on.
 */
export async function upstreamRequest(
  method: Method,
  path: string,
  search: URLSearchParams,
  body: string | null,
  token: string | null,
  fetchImpl: Fetch = fetch,
): Promise<UpstreamResult> {
  if (!isAllowed(method, path)) return { ok: false, status: 404, error: "not found" };
  if (!token) return { ok: false, status: 401, error: NOT_SIGNED_IN };
  return send(method, path, search, body, { Authorization: `Bearer ${token}` }, fetchImpl);
}

/** The sign-in routes of the API (`/v1/auth/*`): no session yet, so no credentials. */
export function authRequest(
  method: Method,
  path: `/v1/auth/${string}`,
  body: string | null,
  headers: Record<string, string> = {},
  fetchImpl: Fetch = fetch,
): Promise<UpstreamResult> {
  return send(method, path, new URLSearchParams(), body, headers, fetchImpl);
}

async function send(
  method: Method,
  path: string,
  search: URLSearchParams,
  body: string | null,
  auth: Record<string, string>,
  fetchImpl: Fetch,
): Promise<UpstreamResult> {
  const env = serverEnv();
  const url = new URL(`${env.apiUrl}${path}`);
  url.search = search.toString();

  const headers: Record<string, string> = { ...auth, Accept: "application/json" };
  if (body !== null) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetchImpl(url, {
      method,
      headers,
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutMs(path)),
    });
  } catch {
    return { ok: false, status: 502, error: BACKEND_UNREACHABLE };
  }

  const data: unknown = await response.json().catch(() => null);
  if (response.ok) return { ok: true, status: response.status, data };
  // The public read-only demo (P7.9) refuses writes with a 403 marked by this header; say so
  // instead of reporting an authorization problem.
  if (response.status === 403 && response.headers.get(DEMO_HEADER) === "read-only") {
    return { ok: false, status: 403, error: DEMO_READ_ONLY };
  }
  if (response.status === 429) {
    return { ok: false, status: 429, error: errorMessage(429, data), retryAfter: response.headers.get("retry-after") };
  }
  const error = errorMessage(response.status, data);
  // Field-level details (409 conflicts, 422 validation) help forms; auth failures stay opaque.
  if (!isAuthFailure(response.status) && data && typeof data === "object" && "detail" in data) {
    return { ok: false, status: response.status, error, detail: (data as { detail: unknown }).detail };
  }
  return { ok: false, status: response.status, error };
}

function isAuthFailure(status: number): boolean {
  return status === 401 || status === 403;
}

function errorMessage(status: number, body: unknown): string {
  if (status === 401) return NOT_SIGNED_IN;
  if (status === 403) return "not allowed";
  if (body && typeof body === "object" && "detail" in body) {
    const { detail } = body as { detail: unknown };
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return "invalid request parameters";
  }
  return `trainsync API error (${status})`;
}
