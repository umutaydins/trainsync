// @vitest-environment node
import { NextRequest, type NextResponse } from "next/server";
import { beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";

import { DELETE, GET, PATCH, POST, PUT, maxDuration } from "@/app/api/ts/[...path]/route";
import { CSRF_COOKIE } from "@/lib/csrf-cookie";
import {
  BACKEND_UNREACHABLE,
  DEFAULT_TIMEOUT_MS,
  DEMO_READ_ONLY,
  LLM_TIMEOUT_MS,
  MAX_BODY_BYTES,
  allowedMethods,
} from "@/lib/upstream";
import { TEST_TOKEN, jsonResponse, sessionCookie, stubServerEnv } from "./support/env";

const fetchMock = vi.fn<typeof fetch>();
const ORIGIN = "http://localhost:3000";
const TOKEN = "A".repeat(22) + "b".repeat(21);
const HANDLERS = { GET, POST, PUT, PATCH, DELETE } as const;
type HandlerMethod = keyof typeof HANDLERS;

interface Options {
  body?: BodyInit | null;
  headers?: Record<string, string>;
  cookieToken?: string | null;
  headerToken?: string | null;
  origin?: string | null;
}

function call(method: HandlerMethod, path: string, options: Options = {}): Promise<NextResponse> {
  const headers: Record<string, string> = {};
  const origin = options.origin === undefined ? ORIGIN : options.origin;
  if (origin !== null) headers.origin = origin;
  const cookieToken = options.cookieToken === undefined ? TOKEN : options.cookieToken;
  const cookies = [sessionCookie()];
  if (cookieToken !== null) cookies.push(`${CSRF_COOKIE}=${cookieToken}`);
  headers.cookie = cookies.join("; ");
  const headerToken = options.headerToken === undefined ? TOKEN : options.headerToken;
  if (headerToken !== null) headers["x-csrf-token"] = headerToken;
  if (options.body !== undefined && options.body !== null) headers["content-type"] = "application/json";
  Object.assign(headers, options.headers);
  const request = new NextRequest(`${ORIGIN}/api/ts/${path}`, {
    method,
    headers,
    body: options.body ?? null,
    // Required by Node for streaming request bodies.
    ...(options.body instanceof ReadableStream ? { duplex: "half" } : {}),
  });
  // Next.js hands the handler decoded segments; mimic that.
  const segments = path.split("?")[0]?.split("/").map(decodeURIComponent) ?? [];
  return HANDLERS[method](request, { params: Promise.resolve({ path: segments }) });
}

const SET = "v1/training/workouts/42/sets/0b9c7a52-5d0e-4c43-9a8e-2f1d6c7b8a90";
const SET_BODY = JSON.stringify({ exercise_id: 3, reps: 5, weight_kg: 100 });

describe("BFF allowlist (method × path)", () => {
  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
  });

  // [method, path, expected status]: 200 forwarded, 404 unknown path, 405 known path, wrong method.
  const TABLE: [HandlerMethod, string, number][] = [
    ["GET", "v1/activities", 200],
    ["GET", "v1/activities/123", 200],
    ["GET", "v1/stats/weekly", 200],
    ["GET", "v1/stats/summary", 200],
    ["GET", "v1/sync/status", 200],
    ["GET", "v1/training", 200],
    ["GET", "v1/training/programs/7", 200],
    ["GET", "v1/nutrition/log/2026-10-18", 200],
    ["GET", "v1/checkins/2026-10-18", 200],
    ["POST", "v1/training/workouts", 200],
    ["PUT", SET, 200],
    ["DELETE", SET, 200],
    ["POST", "v1/nutrition/foods", 200],
    ["PUT", "v1/nutrition/log/2026-10-18/abc-123", 200],
    ["DELETE", "v1/nutrition/log/abc-123", 200],
    ["PUT", "v1/checkins/2026-10-18", 200],
    ["PATCH", "v1/training/workouts/42", 405],
    ["PATCH", "v1/nutrition/foods/1", 200],
    ["PATCH", "v1/nutrition/log/abc-123", 405],
    ["PATCH", "v1/training/exercises/12", 200],
    ["POST", "v1/activities", 405],
    ["PUT", "v1/activities/123", 405],
    ["DELETE", "v1/activities/123", 405],
    ["POST", "v1/sync/status", 405],
    ["DELETE", "v1/stats/summary", 405],
    ["GET", "v1/trainingx", 404],
    ["POST", "v1/trainingx/workouts", 404],
    ["POST", "v1/sync/backfill", 404],
    ["POST", "auth/strava/login", 404],
    ["POST", "webhooks/strava", 404],
    ["DELETE", "metrics", 404],
    ["GET", "health/ready", 404],
    ["POST", "v1", 404],
    ["PUT", "v2/training/workouts", 404],
  ];

  it.each(TABLE)("%s %s → %i", async (method, path, status) => {
    const body = method === "POST" || method === "PUT" || method === "PATCH" ? SET_BODY : undefined;
    const response = await call(method, path, { body });
    expect(response.status).toBe(status);
    expect(fetchMock).toHaveBeenCalledTimes(status === 200 ? 1 : 0);
    if (status === 405) expect(response.headers.get("allow")).toMatch(/^GET/);
  });

  it("lists the allowed methods in Allow", async () => {
    const response = await call("PATCH", "v1/training/workouts/42", { body: "{}" });
    expect(response.headers.get("allow")).toBe("GET, POST, PUT, DELETE");
  });

  // Each of these, once decoded and joined, would leave /v1/training if it reached the URL parser.
  it.each([
    "v1/training/../../metrics",
    "v1/training/..",
    "v1/training/.",
    "v1/training/%2e%2e/%2e%2e/metrics",
    "v1/training/a%2F..%2F..%2F..%2Fmetrics",
    "v1/training/a%5C..%5Cmetrics",
    "v1/training/%252e%252e/metrics",
    "v1/training/.hidden",
    "v1/training//workouts",
    "v1/training/a%00b",
    "v1/training/a%20b",
    "v1/training/a%3Fx%3D1",
    "v1/training/a%23frag",
    "v1/training/a@evil.example",
  ])("rejects traversal or odd segments in %s", async (path) => {
    for (const method of ["GET", "POST", "PUT", "DELETE"] as const) {
      const body = method === "POST" || method === "PUT" ? "{}" : undefined;
      expect((await call(method, path, { body })).status).toBe(404);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("matches only validated paths", () => {
    expect(allowedMethods("/v1/training/workouts/42")).toEqual(["GET", "POST", "PUT", "DELETE"]);
    expect(allowedMethods("/v1/training/a/../../../metrics")).toBeNull();
    expect(allowedMethods("v1/training")).toBeNull();
    expect(allowedMethods(`/v1/training${"/x".repeat(20)}`)).toBeNull();
  });
});

describe("BFF mutations: CSRF", () => {
  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(jsonResponse({ client_id: "x" }, 201));
    vi.stubGlobal("fetch", fetchMock);
  });

  it("forwards a correct mutation with the API key, body and query", async () => {
    const response = await call("PUT", `${SET}?dry_run=1`, { body: SET_BODY });
    expect(response.status).toBe(201);
    expect(await response.json()).toEqual({ client_id: "x" });
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(String(url)).toBe(`http://api.test:8000/${SET}?dry_run=1`);
    expect(init?.method).toBe("PUT");
    expect(init?.body).toBe(SET_BODY);
    const headers = new Headers(init?.headers);
    expect(headers.get("authorization")).toBe(`Bearer ${TEST_TOKEN}`);
    expect(headers.get("content-type")).toBe("application/json");
    // Browser credentials never travel upstream.
    expect(headers.get("cookie")).toBeNull();
    expect(headers.get("x-csrf-token")).toBeNull();
  });

  it("accepts a same-origin Referer when Origin is absent", async () => {
    const response = await call("POST", "v1/training/workouts", {
      body: "{}",
      origin: null,
      headers: { referer: `${ORIGIN}/training/today?x=1` },
    });
    expect(response.status).toBe(201);
  });

  it("uses WEB_PUBLIC_URL as the allowed origin", async () => {
    stubServerEnv({ WEB_PUBLIC_URL: "https://dash.example.com/" });
    const ok = await call("POST", "v1/training/workouts", {
      body: "{}",
      origin: "https://dash.example.com",
    });
    expect(ok.status).toBe(201);
    const local = await call("POST", "v1/training/workouts", { body: "{}", origin: ORIGIN });
    expect(local.status).toBe(403);
  });

  it.each<[string, Options]>([
    ["no Origin and no Referer", { origin: null }],
    ["a foreign Origin", { origin: "https://evil.example" }],
    ["a look-alike Origin", { origin: "http://localhost:3000.evil.example" }],
    ["another port", { origin: "http://localhost:3001" }],
    ["another scheme", { origin: "https://localhost:3000" }],
    ["Origin: null", { origin: "null" }],
    ["a foreign Referer", { origin: null, headers: { referer: "https://evil.example/localhost:3000" } }],
    ["a foreign Origin with a same-origin Referer", {
      origin: "https://evil.example",
      headers: { referer: `${ORIGIN}/` },
    }],
  ])("403 for %s", async (_name, options) => {
    const response = await call("POST", "v1/training/workouts", { body: "{}", ...options });
    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ error: "cross-origin request refused" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each<[string, Options]>([
    ["no token header", { headerToken: null }],
    ["no token cookie", { cookieToken: null }],
    ["neither", { headerToken: null, cookieToken: null }],
    ["a different token", { headerToken: "B".repeat(43) }],
    ["a malformed token in both", { headerToken: "short", cookieToken: "short" }],
    ["an empty token in both", { headerToken: "", cookieToken: "" }],
  ])("403 for %s", async (_name, options) => {
    for (const method of ["POST", "PUT", "DELETE"] as const) {
      const response = await call(method, SET, { body: "{}", ...options });
      expect(response.status).toBe(403);
      expect(await response.json()).toEqual({ error: "missing or invalid CSRF token" });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not require a CSRF token for reads", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ items: [] }));
    const response = await call("GET", "v1/training/workouts", {
      origin: null,
      cookieToken: null,
      headerToken: null,
    });
    expect(response.status).toBe(200);
  });
});

describe("BFF mutations: body rules", () => {
  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(jsonResponse({}, 200));
    vi.stubGlobal("fetch", fetchMock);
  });

  it.each(["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", "application/jsonx"])(
    "415 for POST with %s",
    async (type) => {
      const response = await call("POST", "v1/training/workouts", {
        body: "{}",
        headers: { "content-type": type },
      });
      expect(response.status).toBe(415);
      expect(fetchMock).not.toHaveBeenCalled();
    },
  );

  it("415 for PUT without a content type", async () => {
    const response = await call("PUT", SET);
    expect(response.status).toBe(415);
  });

  it("accepts application/json with a charset", async () => {
    const response = await call("POST", "v1/training/workouts", {
      body: "{}",
      headers: { "content-type": "application/json; charset=utf-8" },
    });
    expect(response.status).toBe(200);
  });

  it("forwards a DELETE without a body", async () => {
    const response = await call("DELETE", SET);
    expect(response.status).toBe(200);
    const [, init] = fetchMock.mock.calls[0] ?? [];
    expect(init?.body).toBeNull();
    expect(new Headers(init?.headers).get("content-type")).toBeNull();
  });

  it("415 for a DELETE with a non-JSON body", async () => {
    const response = await call("DELETE", SET, {
      body: "x=1",
      headers: { "content-type": "text/plain" },
    });
    expect(response.status).toBe(415);
  });

  it("400 for a body that is not JSON", async () => {
    const response = await call("POST", "v1/training/workouts", { body: "{not json" });
    expect(response.status).toBe(400);
    expect(await response.json()).toEqual({ error: "invalid JSON body" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards a body of exactly the limit", async () => {
    const body = JSON.stringify({ note: "x".repeat(MAX_BODY_BYTES - 11) });
    expect(Buffer.byteLength(body)).toBe(MAX_BODY_BYTES);
    expect((await call("POST", "v1/nutrition/foods", { body })).status).toBe(200);
  });

  it("413 for a body over the limit", async () => {
    const body = JSON.stringify({ note: "x".repeat(MAX_BODY_BYTES) });
    const response = await call("POST", "v1/nutrition/foods", { body });
    expect(response.status).toBe(413);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("413 from a lying Content-Length: the stream is read with a cap", async () => {
    let pulled = 0;
    const chunk = new Uint8Array(16 * 1024).fill(0x20);
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        pulled += 1;
        controller.enqueue(chunk);
      },
    });
    const response = await call("POST", "v1/nutrition/foods", {
      body: stream,
      headers: { "content-length": "2" },
    });
    expect(response.status).toBe(413);
    // An endless body: reading stopped right after the limit.
    expect(pulled).toBeLessThanOrEqual(MAX_BODY_BYTES / chunk.byteLength + 2);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("413 from a declared Content-Length over the limit without reading", async () => {
    const response = await call("POST", "v1/nutrition/foods", {
      body: "{}",
      headers: { "content-length": String(MAX_BODY_BYTES + 1) },
    });
    expect(response.status).toBe(413);
  });
});

describe("BFF mutations: upstream answers", () => {
  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  it("passes 409 and 422 through with their status and detail", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "workout already finished" }, 409));
    const conflict = await call("PUT", SET, { body: SET_BODY });
    expect(conflict.status).toBe(409);
    expect(await conflict.json()).toEqual({
      error: "workout already finished",
      detail: "workout already finished",
    });

    const detail = [{ loc: ["body", "reps"], msg: "must be > 0", type: "value_error" }];
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail }, 422));
    const invalid = await call("PUT", SET, { body: SET_BODY });
    expect(invalid.status).toBe(422);
    expect(await invalid.json()).toEqual({ error: "invalid request parameters", detail });
  });

  it("keeps upstream auth failures opaque and ends a session the API refused", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: `bad token ${TEST_TOKEN}` }, 401));
    const response = await call("POST", "v1/training/workouts", { body: "{}" });
    expect(response.status).toBe(401);
    expect(await response.json()).toEqual({ error: "not signed in" });
    expect(response.headers.get("set-cookie")).toMatch(/ts_session=;/);
  });

  it("keeps the session when a password change is refused for a wrong current password", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "the current password is wrong" }, 401));
    const response = await call("POST", "v1/me/password", {
      body: JSON.stringify({ current_password: "wrong", new_password: "a brand new password" }),
    });
    expect(response.status).toBe(401);
    expect(response.headers.get("set-cookie")).toBeNull();
  });

  it("says so when the read-only demo refuses a write, and only for its marked 403", async () => {
    const demo = new Response(JSON.stringify({ detail: "This is a read-only demo." }), {
      status: 403,
      headers: { "content-type": "application/json", "x-trainsync-demo": "read-only" },
    });
    fetchMock.mockResolvedValueOnce(demo);
    const refused = await call("PUT", SET, { body: SET_BODY });
    expect(refused.status).toBe(403);
    expect(await refused.json()).toEqual({ error: DEMO_READ_ONLY });
    expect(refused.headers.get("x-trainsync-demo")).toBeNull();

    // A 403 without the marker stays an opaque authorization failure.
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "This is a read-only demo." }, 403));
    const plain = await call("PUT", SET, { body: SET_BODY });
    expect(await plain.json()).toEqual({ error: "not allowed" });
  });

  it("answers 204 without a body", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    const response = await call("DELETE", SET);
    expect(response.status).toBe(204);
    expect(await response.text()).toBe("");
  });

  it("returns 502 when the API is unreachable", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError(`fetch failed ${TEST_TOKEN}`));
    const response = await call("POST", "v1/training/workouts", { body: "{}" });
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ error: BACKEND_UNREACHABLE });
  });

  it("never echoes the API key or upstream headers", async () => {
    const leaky = () =>
      new Response(JSON.stringify({ ok: true }), {
        status: 201,
        headers: {
          "content-type": "application/json",
          "x-api-key": TEST_TOKEN,
          "set-cookie": `upstream=${TEST_TOKEN}`,
          "x-upstream-debug": TEST_TOKEN,
        },
      });
    fetchMock.mockImplementation(async () => leaky());
    const responses = [
      await call("POST", "v1/training/workouts", { body: "{}" }),
      await call("PUT", SET, { body: SET_BODY }),
      await call("DELETE", SET),
      await call("POST", "v1/training/workouts", { body: "{}", headerToken: null }),
      await call("POST", "v1/training/workouts", { body: "{nope" }),
    ];
    for (const response of responses) {
      const headers = [...response.headers.entries()].map(([k, v]) => `${k}: ${v}`).join("\n");
      expect(`${headers}\n${await response.text()}`).not.toContain(TEST_TOKEN);
      expect(response.headers.get("x-upstream-debug")).toBeNull();
      expect(response.headers.get("set-cookie")).toBeNull();
    }
  });
});

describe("BFF allowlist: Hevy (P9.18, spec item 6)", () => {
  const KEY = "fake-hevy-key-1";
  const UUID = "0b9c7a52-5d0e-4c43-9a8e-2f1d6c7b8a90";

  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
  });

  // [method, path, expected status]: 200 forwarded, 404 unknown path, 405 known path, wrong method.
  const TABLE: [HandlerMethod, string, number][] = [
    ["GET", "v1/me/hevy", 200],
    ["PUT", "v1/me/hevy", 200],
    ["PATCH", "v1/me/hevy", 200],
    ["DELETE", "v1/me/hevy", 200],
    ["POST", "v1/me/hevy/webhook-secret", 200],
    ["DELETE", "v1/me/hevy/webhook-secret", 200],
    ["GET", "v1/me/hevy/exercises", 200],
    ["PUT", "v1/me/hevy/exercises/79D0BB3A", 200],
    ["PUT", `v1/me/hevy/exercises/${UUID}`, 200],
    ["POST", "v1/me/hevy", 405],
    ["GET", "v1/me/hevy/webhook-secret", 405],
    ["PUT", "v1/me/hevy/webhook-secret", 405],
    ["PATCH", "v1/me/hevy/webhook-secret", 405],
    ["POST", "v1/me/hevy/exercises", 405],
    ["PUT", "v1/me/hevy/exercises", 405],
    ["DELETE", "v1/me/hevy/exercises", 405],
    ["GET", "v1/me/hevy/exercises/79D0BB3A", 405],
    ["POST", "v1/me/hevy/exercises/79D0BB3A", 405],
    ["PATCH", "v1/me/hevy/exercises/79D0BB3A", 405],
    ["DELETE", "v1/me/hevy/exercises/79D0BB3A", 405],
    ["PUT", `v1/me/hevy/exercises/${"A".repeat(65)}`, 404],
    ["PUT", "v1/me/hevy/exercises/79D0BB3A/x", 404],
    ["PUT", "v1/me/hevy/exercises/79D0_BB3A", 404],
    ["PUT", "v1/me/hevy/exercises/79D0BB3A.json", 404],
    ["GET", "v1/me/hevyx", 404],
    ["GET", "v1/me/hevy/body", 404],
    ["GET", "v1/me/hevy/webhook-secret/x", 404],
    ["POST", "webhooks/hevy", 404],
  ];

  it.each(TABLE)("%s %s → %i", async (method, path, status) => {
    const body = method === "POST" || method === "PUT" || method === "PATCH" ? "{}" : undefined;
    const response = await call(method, path, { body });
    expect(response.status).toBe(status);
    expect(fetchMock).toHaveBeenCalledTimes(status === 200 ? 1 : 0);
    if (status === 200) {
      const [url, init] = fetchMock.mock.calls[0] ?? [];
      expect(String(url)).toBe(`http://api.test:8000/${path}`);
      expect(init?.method).toBe(method);
    }
  });

  it("allows exactly the listed methods on each Hevy path", () => {
    expect(allowedMethods("/v1/me/hevy")).toEqual(["GET", "PUT", "PATCH", "DELETE"]);
    expect(allowedMethods("/v1/me/hevy/webhook-secret")).toEqual(["POST", "DELETE"]);
    expect(allowedMethods("/v1/me/hevy/exercises")).toEqual(["GET"]);
    expect(allowedMethods("/v1/me/hevy/exercises/79D0BB3A")).toEqual(["PUT"]);
    expect(allowedMethods(`/v1/me/hevy/exercises/${UUID}`)).toEqual(["PUT"]);
  });

  it("needs the CSRF token for every Hevy write", async () => {
    for (const [method, path] of [
      ["PUT", "v1/me/hevy"],
      ["PATCH", "v1/me/hevy"],
      ["DELETE", "v1/me/hevy"],
      ["POST", "v1/me/hevy/webhook-secret"],
      ["DELETE", "v1/me/hevy/webhook-secret"],
      ["PUT", "v1/me/hevy/exercises/79D0BB3A"],
    ] as const) {
      const response = await call(method, path, { body: "{}", headerToken: null });
      expect(response.status, `${method} ${path}`).toBe(403);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards the API key once, as sent, and neither answers nor logs it", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((name) =>
      vi.spyOn(console, name).mockImplementation(() => undefined),
    );
    try {
      const body = JSON.stringify({ api_key: KEY });
      for (const answer of [jsonResponse({ status: "active" }, 201), jsonResponse({ detail: "invalid_key" }, 422)]) {
        fetchMock.mockReset();
        fetchMock.mockResolvedValueOnce(answer);
        const response = await call("PUT", "v1/me/hevy", { body });
        const [, init] = fetchMock.mock.calls[0] ?? [];
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(init?.body).toBe(body);
        const headers = [...response.headers.entries()].map(([k, v]) => `${k}: ${v}`).join("\n");
        expect(`${headers}\n${await response.text()}`).not.toContain(KEY);
        expect(response.headers.get("cache-control")).toBe("no-store");
      }
      for (const spy of spies) {
        expect(JSON.stringify(spy.mock.calls)).not.toContain(KEY);
      }
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });

  it("answers the webhook secret with no-store", async () => {
    const secret = { url: "http://localhost:8000/webhooks/hevy", authorization: "Bearer test-webhook-value-not-real-0000" };
    fetchMock.mockResolvedValueOnce(jsonResponse(secret, 201));
    // `mutate` sends a POST without a body with its JSON content type.
    const response = await call("POST", "v1/me/hevy/webhook-secret", { headers: { "content-type": "application/json" } });
    expect(response.status).toBe(201);
    expect(fetchMock.mock.calls[0]?.[1]?.body).toBeNull();
    expect(await response.json()).toEqual(secret);
    expect(response.headers.get("cache-control")).toBe("no-store");
  });
});

describe("BFF allowlist: body and goals (P9.8)", () => {
  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
  });

  // [method, path, expected status]: 200 forwarded, 404 unknown path, 405 known path, wrong method.
  const TABLE: [HandlerMethod, string, number][] = [
    ["GET", "v1/body/trend?from=2026-11-01&to=2026-11-30", 200],
    ["GET", "v1/body/daily-totals?kind=steps", 200],
    ["GET", "v1/body/measurements?kind=body_fat_pct&cursor=abc", 200],
    ["GET", "v1/goals?active=true", 200],
    ["POST", "v1/goals", 200],
    ["PATCH", "v1/goals/7", 200],
    ["DELETE", "v1/goals/7", 200],
    ["GET", "v1/goals/7/progress", 200],
    // No screen writes a measurement, and the goal's own read is not used.
    ["PUT", "v1/body/measurements", 405],
    ["POST", "v1/body/measurements", 405],
    ["DELETE", "v1/body/trend", 405],
    ["GET", "v1/goals/7", 405],
    ["PUT", "v1/goals/7", 405],
    ["POST", "v1/goals/7", 405],
    ["PATCH", "v1/goals", 405],
    ["DELETE", "v1/goals", 405],
    ["POST", "v1/goals/7/progress", 405],
    ["DELETE", "v1/body/measurements/7", 404],
    ["GET", "v1/body", 404],
    ["GET", "v1/body/metrics", 404],
    ["GET", "v1/body/trendx", 404],
    ["GET", "v1/goals/abc", 404],
    ["GET", "v1/goals/7/progress/x", 404],
    ["GET", `v1/goals/${"1".repeat(21)}/progress`, 404],
    ["POST", "v1/health/ingest", 404],
  ];

  it.each(TABLE)("%s %s → %i", async (method, path, status) => {
    const body = method === "POST" || method === "PUT" || method === "PATCH" ? "{}" : undefined;
    const response = await call(method, path, { body });
    expect(response.status).toBe(status);
    expect(fetchMock).toHaveBeenCalledTimes(status === 200 ? 1 : 0);
    if (status === 200) {
      const [url, init] = fetchMock.mock.calls[0] ?? [];
      expect(String(url)).toBe(`http://api.test:8000/${path}`);
      expect(init?.method).toBe(method);
    }
  });

  it("allows exactly the listed methods on each body and goal path", () => {
    expect(allowedMethods("/v1/body/trend")).toEqual(["GET"]);
    expect(allowedMethods("/v1/body/daily-totals")).toEqual(["GET"]);
    expect(allowedMethods("/v1/body/measurements")).toEqual(["GET"]);
    expect(allowedMethods("/v1/goals")).toEqual(["GET", "POST"]);
    expect(allowedMethods("/v1/goals/7")).toEqual(["PATCH", "DELETE"]);
    expect(allowedMethods("/v1/goals/7/progress")).toEqual(["GET"]);
  });

  it("needs the CSRF token for every goal write", async () => {
    for (const [method, path] of [
      ["POST", "v1/goals"],
      ["PATCH", "v1/goals/7"],
      ["DELETE", "v1/goals/7"],
    ] as const) {
      const response = await call(method, path, { body: "{}", headerToken: null });
      expect(response.status, `${method} ${path}`).toBe(403);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("BFF allowlist: proposals and Apple Health (P9.21)", () => {
  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
  });

  // [method, path, expected status]: 200 forwarded, 404 unknown path, 405 known path, wrong method.
  const TABLE: [HandlerMethod, string, number][] = [
    ["GET", "v1/proposals?status=pending", 200],
    ["GET", "v1/proposals?before=12&limit=20", 200],
    ["POST", "v1/proposals/draft", 200],
    ["POST", "v1/proposals/7/approve", 200],
    ["POST", "v1/proposals/7/reject", 200],
    ["POST", "v1/proposals/7/explanation", 200],
    ["GET", "v1/me/apple-health", 200],
    ["POST", "v1/me/apple-health/token", 200],
    ["DELETE", "v1/me/apple-health/token", 200],
    // Only what a screen uses: no proposal is written or deleted, and its own read is not used.
    ["POST", "v1/proposals", 405],
    ["DELETE", "v1/proposals", 405],
    ["GET", "v1/proposals/draft", 405],
    ["PUT", "v1/proposals/draft", 405],
    ["GET", "v1/proposals/7/approve", 405],
    ["PUT", "v1/proposals/7/reject", 405],
    ["DELETE", "v1/proposals/7/explanation", 405],
    ["PATCH", "v1/me/apple-health", 405],
    ["POST", "v1/me/apple-health", 405],
    ["DELETE", "v1/me/apple-health", 405],
    ["GET", "v1/me/apple-health/token", 405],
    ["PUT", "v1/me/apple-health/token", 405],
    ["GET", "v1/proposals/7", 404],
    ["DELETE", "v1/proposals/7", 404],
    ["POST", "v1/proposals/abc/approve", 404],
    ["POST", "v1/proposals/7/apply", 404],
    ["POST", "v1/proposals/7/approve/x", 404],
    ["POST", `v1/proposals/${"1".repeat(21)}/approve`, 404],
    ["POST", "v1/proposals/draftx", 404],
    ["GET", "v1/me/apple-healthx", 404],
    ["POST", "v1/me/apple-health/token/x", 404],
    ["POST", "v1/health/ingest", 404],
    ["GET", "v1/health/ingest", 404],
  ];

  it.each(TABLE)("%s %s → %i", async (method, path, status) => {
    const body = method === "POST" || method === "PUT" || method === "PATCH" ? "{}" : undefined;
    const response = await call(method, path, { body });
    expect(response.status).toBe(status);
    expect(fetchMock).toHaveBeenCalledTimes(status === 200 ? 1 : 0);
    if (status === 200) {
      const [url, init] = fetchMock.mock.calls[0] ?? [];
      expect(String(url)).toBe(`http://api.test:8000/${path}`);
      expect(init?.method).toBe(method);
    }
  });

  it("allows exactly the listed methods on each proposal and Apple Health path", () => {
    expect(allowedMethods("/v1/proposals")).toEqual(["GET"]);
    expect(allowedMethods("/v1/proposals/draft")).toEqual(["POST"]);
    expect(allowedMethods("/v1/proposals/7/approve")).toEqual(["POST"]);
    expect(allowedMethods("/v1/proposals/7/reject")).toEqual(["POST"]);
    expect(allowedMethods("/v1/proposals/7/explanation")).toEqual(["POST"]);
    expect(allowedMethods("/v1/me/apple-health")).toEqual(["GET"]);
    expect(allowedMethods("/v1/me/apple-health/token")).toEqual(["POST", "DELETE"]);
  });

  it("needs the CSRF token for every proposal and token write", async () => {
    for (const [method, path] of [
      ["POST", "v1/proposals/draft"],
      ["POST", "v1/proposals/7/approve"],
      ["POST", "v1/proposals/7/reject"],
      ["POST", "v1/proposals/7/explanation"],
      ["POST", "v1/me/apple-health/token"],
      ["DELETE", "v1/me/apple-health/token"],
    ] as const) {
      const response = await call(method, path, { body: "{}", headerToken: null });
      expect(response.status, `${method} ${path}`).toBe(403);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("answers the health token with no-store and logs nothing of it", async () => {
    const token = { url: "http://localhost:8000/v1/health/ingest", authorization: "Bearer test-health-value-not-real-000000000000000" };
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((name) =>
      vi.spyOn(console, name).mockImplementation(() => undefined),
    );
    try {
      fetchMock.mockResolvedValueOnce(jsonResponse(token, 201));
      // `mutate` sends a POST without a body with its JSON content type.
      const response = await call("POST", "v1/me/apple-health/token", { headers: { "content-type": "application/json" } });
      expect(response.status).toBe(201);
      expect(fetchMock.mock.calls[0]?.[1]?.body).toBeNull();
      expect(await response.json()).toEqual(token);
      expect(response.headers.get("cache-control")).toBe("no-store");
      for (const spy of spies) {
        expect(JSON.stringify(spy.mock.calls)).not.toContain(token.authorization);
      }
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });
});

describe("BFF allowlist: the import of a Health export (P9.20)", () => {
  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
  });

  const LIST = "v1/me/apple-health/imports";
  const ONE = "v1/me/apple-health/imports/12";
  const TOKEN_PATH = "v1/me/apple-health/imports/12/token";
  const EVERY: readonly HandlerMethod[] = ["GET", "POST", "PUT", "PATCH", "DELETE"];
  // The two routes of the import's own token: the browser sends to them itself, never through here.
  const UPLOAD_ROUTES = ["v1/health/imports/12", "v1/health/imports/12/pieces/0", "v1/health/imports/12/pieces/8388608"];

  // [method, path, expected status]: 200 forwarded, 404 unknown path, 405 known path, wrong method.
  const TABLE: [HandlerMethod, string, number][] = [
    ["GET", LIST, 200],
    ["POST", LIST, 200],
    ["GET", ONE, 200],
    ["DELETE", ONE, 200],
    ["POST", TOKEN_PATH, 200],
    // Only what the page uses.
    ["PUT", LIST, 405],
    ["PATCH", LIST, 405],
    ["DELETE", LIST, 405],
    ["POST", ONE, 405],
    ["PUT", ONE, 405],
    ["PATCH", ONE, 405],
    ["GET", TOKEN_PATH, 405],
    ["PUT", TOKEN_PATH, 405],
    ["PATCH", TOKEN_PATH, 405],
    ["DELETE", TOKEN_PATH, 405],
    ...UPLOAD_ROUTES.flatMap((path) => EVERY.map((method): [HandlerMethod, string, number] => [method, path, 404])),
    ...EVERY.flatMap((method): [HandlerMethod, string, number][] => [
      [method, "v1/me/apple-health/imports/abc", 404],
      [method, "v1/me/apple-health/imports/12/tokenx", 404],
      [method, "v1/me/apple-health/imports/12/token/x", 404],
      [method, "v1/me/apple-health/imports/12/pieces/0", 404],
      [method, `v1/me/apple-health/imports/${"1".repeat(21)}`, 404],
      [method, `v1/me/apple-health/imports/${"1".repeat(21)}/token`, 404],
    ]),
  ];
  const ALLOW: Record<string, string> = { [LIST]: "GET, POST", [ONE]: "GET, DELETE", [TOKEN_PATH]: "POST" };

  it.each(TABLE)("%s %s → %i", async (method, path, status) => {
    const body = method === "POST" || method === "PUT" || method === "PATCH" ? "{}" : undefined;
    const response = await call(method, path, { body });
    expect(response.status).toBe(status);
    expect(fetchMock).toHaveBeenCalledTimes(status === 200 ? 1 : 0);
    if (status === 200) {
      const [url, init] = fetchMock.mock.calls[0] ?? [];
      expect(String(url)).toBe(`http://api.test:8000/${path}`);
      expect(init?.method).toBe(method);
    }
    if (status === 405) expect(response.headers.get("allow")).toBe(ALLOW[path]);
  });

  it("allows exactly the listed methods on each path of an import, and none on its upload", () => {
    expect(allowedMethods(`/${LIST}`)).toEqual(["GET", "POST"]);
    expect(allowedMethods(`/${ONE}`)).toEqual(["GET", "DELETE"]);
    expect(allowedMethods(`/${TOKEN_PATH}`)).toEqual(["POST"]);
    for (const path of UPLOAD_ROUTES) expect(allowedMethods(`/${path}`), path).toBeNull();
    expect(allowedMethods("/v1/health/imports")).toBeNull();
  });

  it("needs the CSRF token for the open, the cancel and a new token", async () => {
    for (const [method, path] of [
      ["POST", LIST],
      ["DELETE", ONE],
      ["POST", TOKEN_PATH],
    ] as const) {
      const response = await call(method, path, { body: "{}", headerToken: null });
      expect(response.status, `${method} ${path}`).toBe(403);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards the open's size and answers the open and a new token with no-store, logging nothing of either", async () => {
    // Made-up values in the form of the API's (`Bearer ` and 43 characters); nobody's real token.
    const opened = {
      id: 12,
      state: "uploading",
      size: 104_857_600,
      received: 0,
      piece_bytes: 8_388_608,
      upload_url: "http://localhost:8000/v1/health/imports/12",
      authorization: "Bearer test-import-value-not-real-open-00000000000",
      expires_at: "2026-12-21T09:00:00Z",
    };
    const renewed = {
      authorization: "Bearer test-import-value-not-real-renew-0000000000",
      expires_at: "2026-12-21T09:00:00Z",
      received: 8_388_608,
    };
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((name) =>
      vi.spyOn(console, name).mockImplementation(() => undefined),
    );
    try {
      fetchMock.mockResolvedValueOnce(jsonResponse(opened, 201));
      const open = await call("POST", LIST, { body: JSON.stringify({ size: 104_857_600 }) });
      expect(open.status).toBe(201);
      expect(fetchMock.mock.calls[0]?.[1]?.body).toBe('{"size":104857600}');
      expect(await open.json()).toEqual(opened);
      expect(open.headers.get("cache-control")).toBe("no-store");

      fetchMock.mockResolvedValueOnce(jsonResponse(renewed, 201));
      // `mutate` sends a POST without a body with its JSON content type.
      const token = await call("POST", TOKEN_PATH, { headers: { "content-type": "application/json" } });
      expect(token.status).toBe(201);
      expect(fetchMock.mock.calls[1]?.[1]?.body).toBeNull();
      expect(await token.json()).toEqual(renewed);
      expect(token.headers.get("cache-control")).toBe("no-store");

      for (const spy of spies) {
        const logged = JSON.stringify(spy.mock.calls);
        expect(logged).not.toContain(opened.authorization.slice("Bearer ".length));
        expect(logged).not.toContain(renewed.authorization.slice("Bearer ".length));
      }
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });
});

describe("BFF: the longer timeout of the language model's two paths (P9.21, Fixed 6)", () => {
  let timeout: MockInstance<typeof AbortSignal.timeout>;

  beforeEach(() => {
    stubServerEnv();
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    timeout = vi.spyOn(AbortSignal, "timeout");
    return () => timeout.mockRestore();
  });

  async function budget(method: HandlerMethod, path: string): Promise<number | undefined> {
    timeout.mockClear();
    const body = method === "GET" ? undefined : "{}";
    const response = await call(method, path, { body });
    expect(response.status, `${method} ${path}`).toBe(200);
    expect(timeout).toHaveBeenCalledTimes(1);
    return timeout.mock.calls[0]?.[0];
  }

  const LONG: [HandlerMethod, string][] = [
    ["POST", "v1/proposals/draft"],
    ["POST", "v1/proposals/7/explanation"],
  ];
  const GENERAL: [HandlerMethod, string][] = [
    ["GET", "v1/proposals?status=pending"],
    ["POST", "v1/proposals/7/approve"],
    ["POST", "v1/proposals/7/reject"],
    ["GET", "v1/me/apple-health"],
    ["POST", "v1/me/apple-health/token"],
    ["PUT", "v1/nutrition/profile"],
    ["GET", "v1/activities"],
  ];

  it("waits 30 s for a draft and an explanation, 8 s for every other call", async () => {
    expect(LLM_TIMEOUT_MS).toBe(30_000);
    expect(DEFAULT_TIMEOUT_MS).toBe(8_000);
    for (const [method, path] of LONG) expect(await budget(method, path), path).toBe(30_000);
    for (const [method, path] of GENERAL) expect(await budget(method, path), path).toBe(8_000);
  });

  it("takes the larger of the two when UPSTREAM_TIMEOUT_MS is set", async () => {
    stubServerEnv({ UPSTREAM_TIMEOUT_MS: "12000" });
    for (const [method, path] of LONG) expect(await budget(method, path), path).toBe(30_000);
    for (const [method, path] of GENERAL) expect(await budget(method, path), path).toBe(12_000);
    stubServerEnv({ UPSTREAM_TIMEOUT_MS: "40000" });
    for (const [method, path] of LONG) expect(await budget(method, path), path).toBe(40_000);
    for (const [method, path] of GENERAL) expect(await budget(method, path), path).toBe(40_000);
  });

  it("lets the route run 60 s on Vercel, above the 30 s it waits", () => {
    expect(maxDuration).toBe(60);
    expect(maxDuration * 1000).toBeGreaterThan(LLM_TIMEOUT_MS);
  });
});
