"""Prometheus metrics (names fixed in docs/phases/phase-4-reliability-ci.md).

Every process has its own registry, the default one. The API serves it at `/metrics`, and each
worker serves it on `WORKER_METRICS_PORT` (ADR 0010). Labels stay low-cardinality: endpoint
*templates*, route *templates*, status codes, a handful of enum values.
"""

from prometheus_client import Counter, Gauge, Histogram

STRAVA_REQUESTS = Counter(
    "strava_requests_total",
    "HTTP requests sent to Strava, one per attempt",
    ["endpoint", "status"],
)
STRAVA_REQUEST_DURATION = Histogram(
    "strava_request_duration_seconds",
    "Duration of one HTTP attempt to Strava",
    ["endpoint"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
STRAVA_RETRIES = Counter("strava_retries_total", "Retried Strava attempts (5xx, timeouts)")
STRAVA_CIRCUIT_STATE = Gauge(
    "strava_circuit_state", "Circuit breaker of this process: 0 closed, 1 half_open, 2 open"
)
STRAVA_RATELIMIT_USAGE = Gauge(
    "strava_ratelimit_usage_ratio",
    "Share of Strava's rate limit used, from the latest response",
    ["window"],
)
HEVY_REQUESTS = Counter(
    "hevy_requests_total",
    "HTTP requests sent to Hevy, one per attempt",
    ["endpoint", "status"],
)
HEVY_REQUEST_DURATION = Histogram(
    "hevy_request_seconds",
    "Duration of one HTTP attempt to Hevy",
    ["endpoint"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
HEVY_RETRIES = Counter("hevy_retries_total", "Retried Hevy attempts (5xx, timeouts)")
HEVY_BUDGET_USED = Gauge(
    "hevy_budget_used",
    "Share of the Hevy 5-minute budget used, as this process last counted it (ADR 0040)",
)
# Hevy workout import (P9.14). Label values are fixed lists, never a user or a workout id:
# kind: backfill, incremental, reproject; outcome: finished, yielded, synced, reprojected,
# deferred, paused, skipped, import_pending, error.
HEVY_SYNC = Counter(
    "hevy_sync_total", "Hevy sync job runs by kind and outcome (P9.14)", ["kind", "outcome"]
)
# event: updated (rows created or changed), deleted (a workout removed), unchanged (no row
# changed), stale (older than the stored copy), reprojected (a re-projection changed rows).
HEVY_WORKOUTS_APPLIED = Counter(
    "hevy_workouts_applied_total", "Hevy workouts applied, by what the apply did", ["event"]
)
# reason: the seven values of `SkipReason` (modules/hevy/models.py), counted for every written
# projection.
HEVY_SETS_SKIPPED = Counter(
    "hevy_sets_skipped_total", "Hevy sets not projected, by reason", ["reason"]
)
SYNC_JOBS = Counter("sync_jobs_total", "Finished sync job runs", ["kind", "status"])
WEBHOOK_EVENTS = Counter(
    "webhook_events_total",
    "Webhook events received (queued/duplicate/ignored) and processed (outcome)",
    ["aspect", "status"],
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "API request duration by route template",
    ["route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)


def webhook_aspect(object_type: str, aspect_type: str) -> str:
    """`activity:create`, `athlete:update`, … (6 values at most)."""
    return f"{object_type}:{aspect_type}"


# ---------------------------------------------------------------- bot + notifications (Phase 5)
# The bot is its own process and serves these on BOT_METRICS_PORT (ADR 0010).
BOT_UPDATES = Counter(
    "bot_updates_total",
    "Telegram updates handled by the bot, by command (a fixed set) and outcome",
    ["command", "outcome"],
)
STATS_CACHE = Counter(
    "stats_cache_total", "Statistics cache lookups (ADR 0038) by outcome", ["outcome"]
)
NOTIFICATIONS = Counter(
    "notifications_total",
    "New-activity notification attempts by channel and outcome",
    ["channel", "outcome"],
)
