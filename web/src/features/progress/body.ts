import { type GoalCard, type GoalKind, goalState } from "@/features/progress/goals";
import type { ExerciseStats } from "@/features/progress/types";
import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];

export type Trend = Schemas["TrendOut"];
export type TrendPoint = Schemas["TrendPointOut"];
export type LeanMass = Schemas["LeanMassOut"];
export type Measurement = Schemas["MeasurementOut"];
export type MeasurementPage = Schemas["MeasurementPage"];
export type MeasurementKind = Schemas["MeasurementKind"];
export type DailyTotals = Schemas["DailyTotalsOut"];
export type TotalKind = Schemas["TotalKind"];

/** The samples of one kind in a window, oldest first, and whether the page cap cut older ones off. */
export interface Samples {
  items: Measurement[];
  /** More than `MAX_SAMPLE_PAGES` pages: only the newest are here. */
  capped: boolean;
}

/** A paged read stops here: 10 pages of 500, the newest 5,000 samples. */
export const MAX_SAMPLE_PAGES = 10;
export const SAMPLE_PAGE = 500;

/** A goal's line on a chart: its target, and the projected date while the goal is on its way. */
export interface ChartGoal {
  target: number;
  projected: string | null;
}

/**
 * The active goal of `kind` (of `exerciseId` for a lift) as a chart draws it. The projection is
 * shown only where the goal's row shows it (`goalState` "part"): elsewhere the API's line can run
 * toward a target the user never meant.
 */
export function chartGoal(cards: readonly GoalCard[], kind: GoalKind, exerciseId?: number): ChartGoal | null {
  const card = cards.find((c) => c.goal.active && c.goal.kind === kind && (kind !== "e1rm" || c.goal.exercise_id === exerciseId));
  if (!card) return null;
  const progress = card.progress?.ok ? card.progress.data : null;
  const onTheWay = progress !== null && goalState(progress).state === "part";
  return { target: card.goal.target, projected: onTheWay ? progress.projected_date : null };
}

/**
 * Whether a goal's target is drawn on a chart of `values`: within the values' span (at least
 * `pad`) above their top or below their bottom. A target further away is named in the legend
 * only, so the values are not squashed against one edge.
 */
export function goalInView(values: readonly number[], target: number, pad: number): boolean {
  if (values.length === 0) return false;
  const low = Math.min(...values);
  const high = Math.max(...values);
  const room = Math.max(high - low, pad);
  return target >= low - room && target <= high + room;
}

/** The most lifts the relative strength chart shows. */
export const MAX_LIFTS = 5;

export interface RelativeLift {
  id: number;
  name: string;
  e1rm: number;
  /** The best e1RM divided by the trend weight. */
  ratio: number;
}

/**
 * The period's lifts with a best e1RM, divided by the trend weight: those with an active e1RM goal
 * first, then by best e1RM, at most five. A display choice: the API names no "main" lift.
 */
export function relativeStrength(exercises: readonly ExerciseStats[], trendKg: number, cards: readonly GoalCard[]): RelativeLift[] {
  const goals = new Set(cards.filter((c) => c.goal.active && c.goal.kind === "e1rm").map((c) => c.goal.exercise_id));
  return exercises
    .flatMap((e) => (e.best_e1rm_kg.value != null && e.best_e1rm_kg.value > 0 ? [{ id: e.exercise_id, name: e.name, e1rm: e.best_e1rm_kg.value }] : []))
    .sort((a, b) => Number(goals.has(b.id)) - Number(goals.has(a.id)) || b.e1rm - a.e1rm)
    .slice(0, MAX_LIFTS)
    .map((lift) => ({ ...lift, ratio: lift.e1rm / trendKg }));
}
