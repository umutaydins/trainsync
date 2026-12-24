/**
 * The words of an import's codes (P9.20, brief Fixed 5 and 6; Gate 1, A2 and A3): which message of
 * `health.import` says each code of the API's four lists, what each fault keeps, and the numbers the
 * words name. No `"use client"`: a server module may import it (lessons, "Tooling").
 *
 * The lists come from the API as built (`src/trainsync/modules/apple_health/import_schemas.py`,
 * `models.py`); `tests/health-import-words.test.ts` holds every one of them to `docs/openapi.json` and
 * to the guide's tables (`docs/apple-health-import.md`), in both languages.
 */
import type { ImportFault, ImportState, LeftOutCode, RefusalCode } from "@/features/health/types";
import type { components } from "@/lib/api-types";

export type SampleKind = components["schemas"]["MeasurementKind"];
export type TotalKind = components["schemas"]["TotalKind"];

/** The kinds of a sample, in the API's order. An import stores five of them; `bmi` never comes. */
export const SAMPLE_KINDS: readonly SampleKind[] = ["weight", "body_fat_pct", "lean_mass_kg", "height_cm", "bmi", "resting_hr"];
/** The kinds of a day's total, in the API's order. */
export const TOTAL_KINDS: readonly TotalKind[] = ["steps", "active_kcal"];

/** The states, in the API's order. */
export const IMPORT_STATES: readonly ImportState[] = ["uploading", "queued", "reading", "done", "failed", "cancelled", "expired"];
/** The states in which an import has ended: no file, no credential (ADR 0050). */
export const ENDED_STATES: readonly ImportState[] = ["done", "failed", "cancelled", "expired"];

export function hasEnded(state: ImportState): boolean {
  return ENDED_STATES.includes(state);
}

/** The message (under `health.import`) of each state; `uploading` has the rows of a live upload. */
export const STATE_KEYS: Record<ImportState, string> = {
  uploading: "resume",
  queued: "state.queued",
  reading: "state.reading",
  done: "state.done",
  failed: "state.failed",
  cancelled: "state.cancelled",
  expired: "state.expired",
};

/**
 * The messages that say each refusal. A code the page meets on two routes has two (`too_large` of the
 * open and of a piece, `no_room` of the open and of a piece); `too_many_imports` has one with the time
 * and one without; `credential_refused` one before the upload's 24 hours ran out and one after; the
 * three a piece's loop handles by itself say what the page then does.
 */
export const REFUSAL_KEYS: Record<RefusalCode, readonly string[]> = {
  too_large: ["refusal.too_large", "refusal.piece_too_large"],
  import_open: ["refusal.import_open"],
  too_many_imports: ["refusal.too_many_imports", "refusal.too_many_imports_later"],
  no_room: ["refusal.no_room", "refusal.no_room_piece"],
  credential_refused: ["takenOver", "ranOut"],
  length_required: ["refusal.length_required"],
  wrong_offset: ["otherSender"],
  not_stored: ["retrying"],
  import_ended: ["refusal.import_ended"],
  not_uploading: ["refusal.not_uploading"],
};

/** What a fault keeps (C1 of P9.3; ADR 0050, "Update (as built)"; flow 1i, steps 6 and 7). */
export type Keeps =
  /** The samples read before the fault are stored; no total of a day is. */
  | "samples"
  /** Nothing of the file was stored: the zip itself was refused before any record. */
  | "nothing"
  /** Reading stopped on the system's side: what was stored before stays, the counts, if any, are the last read's. */
  | "stopped";

export const FAULT_KEEPS: Record<ImportFault, Keeps> = {
  not_a_zip: "nothing",
  encrypted: "nothing",
  too_many_members: "nothing",
  no_health_file: "nothing",
  several_health_files: "nothing",
  xml_too_large: "nothing",
  ratio: "nothing",
  damaged_zip: "nothing",
  damaged_ios16: "samples",
  damaged: "samples",
  no_health_data: "samples",
  token_too_long: "samples",
  too_deep: "samples",
  stopped_too_often: "stopped",
  worker_stopped: "stopped",
};

/** The message of a fault: one key per code, under `health.import.fault`. */
export function faultKey(fault: ImportFault): string {
  return `fault.${fault}`;
}

/**
 * The message of what a fault keeps, under `health.import.keeps`. A read that stopped before it wrote
 * anything has no counts (each claim of a read empties them), and the page shows none: its words name
 * the counts only when `countsShown`.
 */
export function keepsKey(fault: ImportFault, countsShown: boolean): string {
  const keeps = FAULT_KEEPS[fault];
  return `keeps.${keeps === "stopped" && countsShown ? "stopped_counts" : keeps}`;
}

/** The message of a code of `left_out`, under `health.import.leftOut`. */
export function leftOutKey(code: LeftOutCode): string {
  return `leftOut.${code}`;
}

/** The left-out codes, in the API's order. */
export const LEFT_OUT_CODES: readonly LeftOutCode[] = [
  "no_value",
  "value_form",
  "unit",
  "value_range",
  "date_form",
  "date_range",
  "total_range",
  "too_many_sources",
  "too_many_samples",
];

/** The faults, in the API's order. */
export const IMPORT_FAULTS: readonly ImportFault[] = Object.keys(FAULT_KEEPS) as ImportFault[];

/** The bounds two left-out codes name (the guide's table): sources of a day's total, samples of a file. */
export const MAX_SOURCES = 1_000;
export const MAX_SAMPLES = 500_000;

/** The `Retry-After` of every `no_room`, in seconds (`NO_ROOM_RETRY_S`): an hour. */
export const NO_ROOM_RETRY_S = 3_600;
/** How many imports a user may open in 24 hours (`OPENS_PER_DAY`). */
export const OPENS_PER_DAY = 3;
/** The window of that count. */
export const OPENS_WINDOW_MS = 24 * 60 * 60 * 1_000;

/** The three routes of an import that go through the BFF and can refuse. */
export type BffRoute = "open" | "cancel" | "token";

/**
 * The code of each refusal status of those routes (Gate 1, A2): the BFF answers `{error, detail}` and
 * no `code`, so the page takes it from the route and the status. Each of these statuses has exactly
 * one code as built; a `404` is "no import of yours has this id", a `422` of the open an empty file.
 */
export const BFF_REFUSALS: Record<BffRoute, Readonly<Partial<Record<number, RefusalCode>>>> = {
  open: { 409: "import_open", 413: "too_large", 429: "too_many_imports", 503: "no_room" },
  cancel: { 409: "import_ended" },
  token: { 409: "not_uploading" },
};

export function refusalOf(route: BffRoute, status: number): RefusalCode | null {
  return BFF_REFUSALS[route][status] ?? null;
}

/**
 * When the next import can be opened after a `too_many_imports`, by the API's own rule: the third
 * newest import opened in the last 24 hours, plus 24 hours. Null when the list does not show three.
 */
export function nextOpenAt(createdAt: readonly string[], now: number): number | null {
  const recent = createdAt
    .map((value) => Date.parse(value))
    .filter((time) => Number.isFinite(time) && time > now - OPENS_WINDOW_MS)
    .sort((a, b) => b - a);
  const third = recent[OPENS_PER_DAY - 1];
  return third === undefined ? null : third + OPENS_WINDOW_MS;
}
