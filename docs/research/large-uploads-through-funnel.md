# Large uploads through Tailscale Funnel

Read on 2026-12-17. Quick lookup for P9.3.

## Question

Can a browser send one file of 50 to 500 MB in a single HTTPS request to a server behind Tailscale
Funnel, and which limits apply (size, duration, idle time, throughput)? P9.3 sends an Apple Health
export from the browser to the Mac. If one request of that size is not reliable, the upload has to
be cut into pieces, which is another design.

**Short answer:** nothing found forbids it, and nothing found shows that it works. Tailscale
publishes no limit on size, duration or idle time, and says only that bandwidth is limited. No
source measured an upload. The measured downloads are slow enough that one request would last from
one minute to hours. The owner has to measure it (below).

## Findings

"Verified" means the page was read, through a tool that extracts text from it.

**Tailscale**

- Funnel traffic has "non-configurable bandwidth limits"; the page gives no number, and no limit on
  request size, duration or idle time. Last validated 2026-01-20. Verified:
  [Funnel docs](https://tailscale.com/kb/1223/funnel).
- The relay is a TCP proxy and does not decrypt the traffic (verified, same page). So it cannot
  see a request or its size; it could only cut by bytes, time or idleness of the connection
  (inferred).
- The proxy inside `tailscaled` sets no read, write or idle timeout on its HTTP server and no body
  limit. Verified in [serve.go](https://raw.githubusercontent.com/tailscale/tailscale/main/ipn/ipnlocal/serve.go),
  `main` branch, 2026-12-17; the version on the Mac may differ. Whether the relay has a timeout is
  not known from this file.

**Numbers: all are downloads, none is an upload**

| Date | Measured through Funnel | Source |
| --- | --- | --- |
| 2026-11-18 | 22 to 39 KB/s on a 676 KB file, from Australia; 10.6 MB/s on the private path. Issue open, no maintainer answer | verified: [issue 22486](https://github.com/tailscale/tailscale/issues/22486) |
| 2026-10-14 (article) | 100 MB file, 10 runs from a Mac, relay in Frankfurt: median 7.0 Mbps (119 s), range 3.1 to 8.3, uplink 66.8 | verified: [LocalCan](https://www.localcan.com/blog/tailscale-funnel-alternative), which sells a competing tunnel |
| 2023-03-04 | A 1 Mbps video stream worked, 5 Mbps did not | verified: [Emby forum](https://emby.media/community/topic/116646-tailscale-funnels-for-remote-access) |

Duration of one request if uploads ran at these speeds (calculated, not measured):

| Speed | 50 MB | 500 MB |
| --- | --- | --- |
| 7 Mbps | 1 min | 10 min |
| 3.1 Mbps | 2 min | 22 min |
| 39 KB/s | 21 min | 3.6 h |

**Broken uploads**

- Two searches of Tailscale's issue tracker ("funnel slow", "funnel upload") showed no report about
  a large or broken Funnel upload. That is weak evidence: few people may try it.
- The path does degrade. In November 2026 some relay hosts had slow links, with TLS handshakes of
  up to 11 s on Macs; Tailscale reported a fix for all regions on 2026-11-23. Verified:
  [issue 22018](https://github.com/tailscale/tailscale/issues/22018).

**Caddy, from its documents alone**

- `max_size` answers 413: at once if `Content-Length` is over the limit, otherwise when a read
  passes it. Verified: [request_body](https://caddyserver.com/docs/caddyfile/directives/request_body).
- Request bodies are read into a buffer only if `request_buffers` is set
  ([reverse_proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy), verified). Our
  Caddyfile does not set it, so Caddy should stream the body and hold it neither whole in memory
  nor on disk (inferred; the page does not say so in one sentence).
- No default ends a long upload: `read_body` and `write`
  ([global options](https://caddyserver.com/docs/caddyfile/options)) and the proxy's
  `read_timeout`, `write_timeout` and `response_header_timeout` all default to no timeout. Verified.
  Our Caddyfile sets none of them.

## Open questions

- Upload speed through Funnel, and whether a connection of 10 minutes or more survives. Nobody
  publishes either.
- Whether the relay ends long or idle connections.
- Two more reports could not be opened: a Tailscale forum thread (1 Mbps, according to a search
  result) and a Stack Overflow question on the bandwidth limit.

**How the owner can measure it.** The gateway answers 413 above 1 MB, so the test needs a throwaway
receiver. These commands have not been run. On the Mac, start a receiver that discards the body:

```
python3 -c '
import http.server as h
class S(h.BaseHTTPRequestHandler):
    def do_PUT(s):
        n = int(s.headers["Content-Length"])
        while n > 0:
            b = s.rfile.read(min(n, 65536))
            if not b: return
            n -= len(b)
        s.send_response(204); s.end_headers()
h.HTTPServer(("127.0.0.1", 9099), S).serve_forever()'
```

In a second terminal on the Mac, make it public on the free port 10000, and close it after the test
with `tailscale funnel --https=10000 off`:

```
tailscale funnel --bg --https=10000 http://127.0.0.1:9099
```

Then the one measuring command, from a computer **outside the tailnet** (otherwise it bypasses the
relays), with a 500 MB file of random bytes:

```
curl -sS -o /dev/null -T test.bin -w '%{http_code} %{size_upload} B %{time_total} s %{speed_upload} B/s\n' https://<host>.<tailnet>.ts.net:10000/
```

`204` with the full size means that one request got through. Repeat it at different hours: the
sources show large swings.

## Implications

### Product

- Expect an upload of minutes, possibly much longer. P9.3 has no acceptance criterion for an upload
  that is slow or breaks; adding one is a change to the task spec.

### Backend

- Measure before the upload contract of P9.3 is fixed. Option A, one request: simple and as the task
  describes it, but a break at 90 % starts again from zero. Option B, pieces with resume: a break
  costs one piece, but it needs more API, state and cleanup, and changes scope item 1 of P9.3. The
  lead and the owner decide.
- With option A, the one-time upload URL must not expire while a body is still arriving: check
  `expires_at` when the request starts, or allow for hours.
- In `deploy/gateway/routes.toml` (the Caddyfile is generated from it), raise `max_size` for the
  upload route only and do not set `request_buffers`. Caddy has no timeout by default, so a stalled
  upload stays open unless the API or a timeout on that route ends it.

### Frontend

- Show progress in bytes and a clear failed state with a retry, and set no short client timeout. A
  413 and a broken connection need different messages.
