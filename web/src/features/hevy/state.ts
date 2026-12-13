import type { HevyConnection } from "@/features/hevy/types";

/** The API's code for "this user has no Hevy connection" (`404`). */
export const NOT_CONNECTED = "hevy_not_connected";

export type ConnectionState =
  | { kind: "connected"; connection: HevyConnection }
  /** Hevy is on, the user has not connected it. */
  | { kind: "none" }
  /** The server has Hevy turned off: nothing of Hevy is rendered (spec item 7). */
  | { kind: "off" }
  | { kind: "failed" };

type Result<T> = { ok: true; data: T | null } | { ok: false; status: number; error: string };

/**
 * `GET /v1/me/hevy` as a state. The API answers `404` both while `HEVY_ENABLED` is false
 * (`{"detail": "Not Found"}`) and while the user has no connection (`hevy_not_connected`); only that
 * exact code means "not connected", so any other `404` hides Hevy rather than offering a connect that
 * would fail. Shared by the server pages (`load()`) and the card's polling (`bffGet`).
 */
export function connectionState(result: Result<HevyConnection>): ConnectionState {
  if (result.ok) return result.data ? { kind: "connected", connection: result.data } : { kind: "failed" };
  if (result.status !== 404) return { kind: "failed" };
  return result.error === NOT_CONNECTED ? { kind: "none" } : { kind: "off" };
}
