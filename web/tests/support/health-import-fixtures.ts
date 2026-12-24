import type { HealthImport, ImportCounts } from "@/features/health/types";

/**
 * Made-up imports of a Health export in the API's form (P9.20): nobody's real data. The status's `url`
 * has a base with a path of its own, so the upload's address after a reload keeps it (Gate 1, A1).
 */
export const STATUS_URL = "https://h.example/api/v1/health/ingest";
export const UPLOAD_URL = "https://h.example/api/v1/health/imports/12";

/** Made-up credentials in the API's form (`Bearer ` and 43 characters). */
export const AUTH = "Bearer test-import-value-not-real-first-0000000000";
export const AUTH2 = "Bearer test-import-value-not-real-second-000000000";

export const COUNTS: ImportCounts = {
  samples: {
    weight: { inserted: 1460, known: 12 },
    body_fat_pct: { inserted: 1452, known: 12 },
    resting_hr: { inserted: 2810, known: 0 },
  },
  totals: {
    steps: { days: 3650, inserted: 3610, updated: 6 },
    active_kcal: { days: 1, inserted: 1, updated: 0 },
  },
  repeats: 41230,
  left_out: { unit: 2, date_range: 1 },
};

export function importOf(overrides: Partial<HealthImport> = {}): HealthImport {
  return {
    id: 12,
    state: "uploading",
    size: 10,
    received: 0,
    read: 0,
    attempts: 0,
    created_at: "2026-12-20T09:00:00Z",
    expires_at: "2026-12-21T09:00:00Z",
    uploaded_at: null,
    started_at: null,
    finished_at: null,
    counts: { samples: {}, totals: {}, repeats: 0, left_out: {} },
    error: null,
    error_text: null,
    ...overrides,
  };
}

export const DONE = importOf({
  state: "done",
  received: 10,
  read: 10,
  attempts: 1,
  uploaded_at: "2026-12-20T09:06:41Z",
  started_at: "2026-12-20T09:06:42Z",
  finished_at: "2026-12-20T09:07:19Z",
  counts: COUNTS,
});
