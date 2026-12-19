import type { Loaded } from "@/lib/api";
import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];

export type Goal = Schemas["GoalOut"];
export type GoalList = Schemas["GoalList"];
export type GoalKind = Schemas["GoalKind"];
export type GoalProgress = Schemas["GoalProgressOut"];
export type GoalIn = Schemas["GoalIn"];
export type GoalPatch = Schemas["GoalPatch"];

/** A goal with its progress (null for an ended one, which has none to show) and its lift's name. */
export interface GoalCard {
  goal: Goal;
  progress: Loaded<GoalProgress> | null;
  /** The exercise of an `e1rm` goal, by name; null otherwise or when the library did not load. */
  exercise: string | null;
}

/** Every kind, in the order the form offers them. */
export const GOAL_KINDS = ["weight", "body_fat_pct", "e1rm", "weekly_volume", "running_km"] as const satisfies readonly GoalKind[];

/** The API's bound per kind: a target is above 0 and below this (`GOAL_LIMITS`, `stats/models.py`). */
export const GOAL_LIMITS: Record<GoalKind, number> = {
  weight: 500,
  body_fat_pct: 100,
  e1rm: 1000,
  weekly_volume: 1_000_000,
  running_km: 1000,
};

/** Kinds whose series is a weekly total (the progress fits 8 weeks, not 28 days). */
export const WEEKLY_KINDS: ReadonlySet<GoalKind> = new Set(["weekly_volume", "running_km"]);

/**
 * Nobody sets one of these to lift or run less (`ONLY_UPWARD` of the bot's weekly message,
 * `src/trainsync/modules/chat/weekly.py`, P9.9).
 */
export const ONLY_UPWARD: ReadonlySet<GoalKind> = new Set(["e1rm", "weekly_volume", "running_km"]);

/** The API rounds the share of the way: 99.96 is 100.0 there, while its status says "not yet". */
export const MOST_ON_THE_WAY = 99;

/**
 * How a goal stands, by the bot's rule (`_goal` in `chat/weekly.py`), so the web and the chat say
 * the same:
 * - `none`: no value, or only one carried forward from before the window (`points` empty);
 * - `plain`: "current → target", no bar and never "reached": a lift, volume or running goal whose
 *   target lies below its start (the API takes it for a way down), no start to count from, or
 *   further away than at the start;
 * - `reached`: the API says `achieved`; for a lift, volume or running goal without a start
 *   (set before the first value), the current value is at or above the target;
 * - `part`: the share of the way, at most 99 %.
 */
export type GoalState = { state: "none" } | { state: "plain" } | { state: "reached" } | { state: "part"; percent: number };

export function goalState(progress: GoalProgress): GoalState {
  const { current, start, target, kind } = progress;
  if (current == null || progress.points.length === 0) return { state: "none" };
  const upward = ONLY_UPWARD.has(kind);
  if (upward && start != null && start > target) return { state: "plain" };
  const reached = upward && start == null ? current >= target : progress.status === "achieved";
  if (reached) return { state: "reached" };
  const share = progress.progress_pct;
  if (share == null || share < 0) return { state: "plain" };
  return { state: "part", percent: Math.min(Math.floor(share), MOST_ON_THE_WAY) };
}

/** Why a target cannot be sent, or null: above 0 and below the kind's bound, two decimals at most. */
export function targetError(kind: GoalKind, raw: string): "missing" | "range" | null {
  const text = raw.trim().replace(",", ".");
  if (text === "") return "missing";
  const value = Number(text);
  if (!Number.isFinite(value) || !/^\d+(?:\.\d{1,2})?$/.test(text)) return "range";
  return value > 0 && value < GOAL_LIMITS[kind] ? null : "range";
}

/** The target as the API takes it (a dot for the decimal comma a Turkish keyboard types). */
export function parseTarget(raw: string): number {
  return Number(raw.trim().replace(",", "."));
}

/**
 * The goal that keeps a new one of `kind` (and of `exerciseId` for a lift) from being active: at
 * most one active goal per kind, or per exercise for e1rm (`uq_goals_active_*`).
 */
export function activeTwin(goals: readonly Goal[], kind: GoalKind, exerciseId: number | null, except?: number): Goal | undefined {
  return goals.find(
    (g) => g.active && g.id !== except && g.kind === kind && (kind !== "e1rm" || g.exercise_id === exerciseId),
  );
}

/** The goal routes' error texts (`detail`, passed on by the BFF as `error`; `stats/goal_router.py`). */
const CODES = {
  "an active goal of this kind exists": "activeExists",
  "exercise not found": "exerciseNotFound",
  "goal not found": "notFound",
} as const;

export type GoalErrorKey = (typeof CODES)[keyof typeof CODES] | "backendDown" | "failed";

/** A failed goal request (`mutate`; status 0: no answer) → its message key under `progress.goals.errors`. */
export function goalErrorKey({ status, error }: { status: number; error: string }): GoalErrorKey {
  if (Object.hasOwn(CODES, error)) return CODES[error as keyof typeof CODES];
  if (status === 0 || status === 502 || status === 504) return "backendDown";
  return "failed";
}

/** Active goals first, then by id (the order the API lists them in). */
export function sortGoals(goals: readonly Goal[]): Goal[] {
  return [...goals].sort((a, b) => Number(b.active) - Number(a.active) || a.id - b.id);
}
