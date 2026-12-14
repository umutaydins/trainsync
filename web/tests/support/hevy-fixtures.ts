import type { HevyConnection, HevyLink, HevyLinkPage, HevySync, HevyWebhookSecret } from "@/features/hevy/types";

/** Only fake keys and values in fixtures: this repository is public. */
export const FAKE_KEY = "fake-hevy-key-1";
export const FAKE_WEBHOOK: HevyWebhookSecret = {
  url: "http://localhost:8000/webhooks/hevy",
  authorization: "Bearer test-webhook-value-not-real-0000",
};

export function hevyConnection(overrides: Partial<HevyConnection> = {}): HevyConnection {
  return {
    status: "active",
    username: "lifter_1",
    connected_at: "2026-12-09T08:00:00Z",
    backfill_started_at: "2026-12-09T08:00:02Z",
    backfill_finished_at: "2026-12-09T08:04:30Z",
    last_synced_at: "2026-12-10T09:15:04Z",
    last_error: null,
    last_webhook_at: null,
    webhook_secret_set: false,
    push_routines: false,
    exercise_links: { total: 12, created: 2, untracked: 3, pending: 5 },
    routines: { managed: 0, unmanaged: 0, errors: 0, pushed_at: null },
    ...overrides,
  };
}

export function hevySync(overrides: Partial<HevySync> = {}): HevySync {
  return {
    status: "active",
    first_import: {
      started_at: "2026-12-09T08:00:02Z",
      finished_at: "2026-12-09T08:04:30Z",
      pages_read: 5,
      page_count: 5,
    },
    last_synced_at: "2026-12-10T09:15:04Z",
    events_since: "2026-12-10T09:15:00Z",
    last_error: null,
    workouts: 48,
    skipped_sets: { not_projected_type: 21, untracked: 9 },
    budget: { window_start: "2026-12-10T09:15:00Z", used_ratio: 0.42, blocked_until: null },
    circuit: { state: "closed", processes: [] },
    ...overrides,
  };
}

export function hevyLink(overrides: Partial<HevyLink> = {}): HevyLink {
  return {
    hevy_template_id: "79D0BB3A",
    hevy_title: "Bench Press (Barbell)",
    hevy_type: "weight_reps",
    exercise_id: 20,
    exercise_name: "Bench Press",
    origin: "builtin",
    updated_at: "2026-12-10T08:00:05Z",
    ...overrides,
  };
}

export function hevyLinkPage(items: HevyLink[], nextCursor: string | null = null): HevyLinkPage {
  return { items, next_cursor: nextCursor };
}
