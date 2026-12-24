import { format } from "node:util";
import { expect, vi, type MockInstance } from "vitest";

import type { Wire } from "./upload-wire";

/**
 * Where a page could keep a credential it was given, and the check that none holds it (P9.21's brief,
 * Fixed 5, moved here from `tests/health-page.test.tsx` for P9.20's brief, Fixed 3). `watch()` runs in
 * `beforeEach`, after the test's own stubs; the test file's `afterEach` restores the spies.
 */
const CONSOLE_METHODS = [
  "log",
  "info",
  "warn",
  "error",
  "debug",
  "trace",
  "dir",
  "dirxml",
  "table",
  "group",
  "groupCollapsed",
  "assert",
  "count",
  "timeLog",
] as const;

let pushState: MockInstance;
let replaceState: MockInstance;
let setItem: MockInstance;
let consoles: [string, MockInstance][] = [];

/** Spies on the history, on `Storage.setItem` and on every method of `console`. */
export function watch(): void {
  window.localStorage.clear();
  window.sessionStorage.clear();
  // jsdom keeps one window for the file: each test starts at a URL without a hash and without a name.
  window.history.replaceState(null, "", "/");
  window.name = "";
  pushState = vi.spyOn(window.history, "pushState");
  replaceState = vi.spyOn(window.history, "replaceState");
  setItem = vi.spyOn(Storage.prototype, "setItem");
  consoles = CONSOLE_METHODS.map((method) => [method, vi.spyOn(console, method)]);
}

/** Every attribute of every element, and each field's live value, which the HTML does not show. */
function attributes(): string {
  return [...document.querySelectorAll("*")]
    .flatMap((element) => [
      ...[...element.attributes].map((attribute) => `${attribute.name}=${attribute.value}`),
      ...(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement ? [`value=${element.value}`] : []),
    ])
    .join("\n");
}

function stored(storage: Storage): string {
  return Array.from({ length: storage.length }, (_, index) => storage.key(index) ?? "")
    .map((key) => `${key}=${storage.getItem(key) ?? ""}`)
    .join("\n");
}

function text(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "";
  if (value instanceof Blob) return `[Blob ${value.size}]`;
  return format("%o", value);
}

export interface Requests {
  wire: Wire;
  /** The upload's own address: its requests carry the credential in `Authorization` and nowhere else. */
  uploadUrl: string;
}

/**
 * Nothing of a credential anywhere a page keeps it: the page's HTML, every attribute and field, the URL
 * and its hash, the window's name, a cookie, storage, the history, the console; and with `requests`, no
 * request to another address than the upload's in its address, headers or body, and the upload's own
 * requests with the credential in `Authorization` alone, never an older one after a newer (P9.20, plan
 * section 3). Called while the credential is in use as well as after its end: a place that is cleaned at
 * the end shows it only meanwhile.
 *
 * It looks for the secret itself, the value without its `Bearer `, and its URL-encoded form: a check
 * for the whole value passed over the secret alone, or URL-encoded, in the hash and in an attribute
 * (P9.21, QA round 1, finding 2). Every encoded form of the whole value (`Bearer%20…`, `Bearer+…`) holds
 * the secret; the API's secret is URL-safe (`secrets.token_urlsafe`), so its own encoded form is itself.
 *
 * `authorizations` are the values the page was given, oldest first.
 */
export function nowhere(authorizations: readonly string[], requests?: Requests): void {
  const secrets = authorizations.map((authorization) => {
    const secret = authorization.slice("Bearer ".length);
    expect(`Bearer ${secret}`).toBe(authorization);
    return secret;
  });
  const places: [string, string][] = [
    ["the page's HTML", document.documentElement.outerHTML],
    ["an attribute or a field", attributes()],
    ["location.hash", window.location.hash],
    ["the URL", window.location.href],
    ["window.name", window.name],
    ["a cookie", document.cookie],
    ["localStorage", stored(window.localStorage)],
    ["sessionStorage", stored(window.sessionStorage)],
    ["history.pushState", JSON.stringify(pushState.mock.calls)],
    ["history.replaceState", JSON.stringify(replaceState.mock.calls)],
    ["Storage.setItem", JSON.stringify(setItem.mock.calls)],
    ...consoles.map(([method, spy]): [string, string] => [`console.${method}`, spy.mock.calls.map((call) => call.map(text).join(" ")).join("\n")]),
  ];
  if (requests) {
    for (const request of requests.wire.requests) {
      if (request.url.startsWith(`${requests.uploadUrl}/`) || request.url === requests.uploadUrl) continue;
      places.push([
        `the request ${request.method} ${request.url}`,
        [request.url, JSON.stringify(request.headers), text(request.body)].join("\n"),
      ]);
    }
  }
  for (const secret of secrets) {
    for (const form of new Set([secret, encodeURIComponent(secret)])) {
      for (const [place, value] of places) expect(value, `${place} holds the secret`).not.toContain(form);
    }
  }
  expect(window.localStorage.length).toBe(0);
  expect(window.sessionStorage.length).toBe(0);

  if (requests) {
    let newest = 0;
    for (const request of requests.wire.requests) {
      if (!(request.url.startsWith(`${requests.uploadUrl}/`) || request.url === requests.uploadUrl)) continue;
      const place = `${request.method} ${request.url}`;
      // A piece's header as the page set it; the state read's as `Headers` keeps it, in lower case.
      const header = Object.entries(request.headers).find(([name]) => name.toLowerCase() === "authorization")?.[1] ?? "";
      const index = authorizations.indexOf(header);
      expect(index, `${place} carries one of the page's credentials`).toBeGreaterThanOrEqual(0);
      expect(index, `${place} carries an older credential after a newer one`).toBeGreaterThanOrEqual(newest);
      newest = index;
      const others = Object.entries(request.headers).filter(([name]) => name.toLowerCase() !== "authorization");
      for (const secret of secrets) {
        expect(`${request.url}\n${JSON.stringify(others)}\n${text(request.body)}`, `${place} holds the secret outside Authorization`).not.toContain(secret);
      }
    }
  }
}
