import { vi } from "vitest";

/**
 * The network of an import's upload, made up for tests (P9.20): a fake `XMLHttpRequest` for the
 * pieces and a fake `fetch` for every other request, each held open until the test answers it, fails
 * it, or the page aborts it. Every request is recorded in order with its method, address, headers,
 * body and whether it carried cookies; `overlaps` counts each request sent while another was open.
 */
export interface WireRequest {
  via: "xhr" | "fetch";
  method: string;
  url: string;
  headers: Record<string, string>;
  body: unknown;
  /** `withCredentials` of an XHR; `credentials: "include"` or `"same-origin"` of a fetch. */
  cookies: boolean | "same-origin";
  done: boolean;
  aborted: boolean;
  /** XHR only: the browser reports `loaded` bytes of the body sent. */
  progress(loaded: number): void;
  /** XHR only: the whole body is out. */
  bodySent(): void;
  respond(status: number, body?: unknown, headers?: Record<string, string>): void;
  /** No answer: offline, reset, refused by CORS. */
  fail(): void;
}

type Handler = ((event: ProgressEvent) => void) | null;

export class Wire {
  readonly requests: WireRequest[] = [];
  overlaps = 0;
  private readonly open = new Set<WireRequest>();

  install(): void {
    const begin = (request: WireRequest): void => this.begin(request);
    const end = (request: WireRequest): void => this.end(request);

    class FakeXMLHttpRequest {
      method = "";
      url = "";
      withCredentials = false;
      status = 0;
      responseText = "";
      timeout = 0;
      responseType = "";
      readonly upload: { onprogress: Handler; onload: (() => void) | null } = { onprogress: null, onload: null };
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onabort: (() => void) | null = null;
      ontimeout: (() => void) | null = null;
      private readonly headers: Record<string, string> = {};
      private responseHeaders: Record<string, string> = {};
      private request: WireRequest | null = null;

      open(method: string, url: string): void {
        this.method = method;
        this.url = url;
      }

      setRequestHeader(name: string, value: string): void {
        this.headers[name] = value;
      }

      getResponseHeader(name: string): string | null {
        const key = Object.keys(this.responseHeaders).find((k) => k.toLowerCase() === name.toLowerCase());
        return key === undefined ? null : (this.responseHeaders[key] ?? null);
      }

      send(body: unknown): void {
        const request: WireRequest = {
          via: "xhr",
          method: this.method,
          url: this.url,
          headers: { ...this.headers },
          body,
          cookies: this.withCredentials,
          done: false,
          aborted: false,
          progress: (loaded) => {
            if (request.done) throw new Error("progress on a request that has ended");
            this.upload.onprogress?.({ loaded, total: (body as Blob).size, lengthComputable: true } as ProgressEvent);
          },
          bodySent: () => {
            this.upload.onload?.();
          },
          respond: (status, answer, headers = {}) => {
            end(request);
            this.status = status;
            this.responseText = answer === undefined ? "" : JSON.stringify(answer);
            this.responseHeaders = headers;
            this.onload?.();
          },
          fail: () => {
            end(request);
            this.onerror?.();
          },
        };
        this.request = request;
        begin(request);
      }

      abort(): void {
        const request = this.request;
        if (!request || request.done) return;
        request.aborted = true;
        end(request);
        this.onabort?.();
      }
    }

    const fakeFetch = vi.fn((input: string | URL | Request, init: RequestInit = {}) => {
      return new Promise<Response>((resolve, reject) => {
        const request: WireRequest = {
          via: "fetch",
          method: init.method ?? "GET",
          url: String(input),
          headers: Object.fromEntries(new Headers(init.headers).entries()),
          body: init.body ?? null,
          cookies: init.credentials === "include" ? true : init.credentials === "omit" ? false : "same-origin",
          done: false,
          aborted: false,
          progress() {
            throw new Error("a fetch reports no upload progress here");
          },
          bodySent() {
            throw new Error("a fetch reports no upload progress here");
          },
          respond(status, answer, headers = {}) {
            end(request);
            const text = answer === undefined ? "" : JSON.stringify(answer);
            resolve({
              ok: status >= 200 && status < 300,
              status,
              headers: new Headers(headers),
              text: async () => text,
              json: async () => (text === "" ? null : (JSON.parse(text) as unknown)),
            } as Response);
          },
          fail() {
            end(request);
            reject(new TypeError("Failed to fetch"));
          },
        };
        init.signal?.addEventListener("abort", () => {
          if (request.done) return;
          request.aborted = true;
          end(request);
          reject(new DOMException("The operation was aborted.", "AbortError"));
        });
        begin(request);
      });
    });

    vi.stubGlobal("XMLHttpRequest", FakeXMLHttpRequest);
    vi.stubGlobal("fetch", fakeFetch);
  }

  /** The requests that have not ended. */
  pending(): WireRequest[] {
    return [...this.open];
  }

  /** The last request, which the test expects to be there. */
  last(): WireRequest {
    const request = this.requests.at(-1);
    if (!request) throw new Error("no request was made");
    return request;
  }

  private begin(request: WireRequest): void {
    if (this.open.size > 0) this.overlaps += 1;
    this.open.add(request);
    this.requests.push(request);
  }

  private end(request: WireRequest): void {
    if (request.done) throw new Error(`${request.method} ${request.url} has ended already`);
    request.done = true;
    this.open.delete(request);
  }
}

/**
 * Lets the page's promises run until `condition` holds, without moving the clock; fails if it never
 * does. Only microtasks run here, so a step that waits on a timer is never reached by accident.
 */
export async function until(condition: () => boolean, what: string, turns = 1000): Promise<void> {
  for (let turn = 0; turn < turns; turn += 1) {
    if (condition()) return;
    await Promise.resolve();
  }
  if (!condition()) throw new Error(`never reached: ${what}`);
}
