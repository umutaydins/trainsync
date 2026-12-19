import "server-only";

import { progressApi } from "@/features/progress/api";
import { type DailyTotals, MAX_SAMPLE_PAGES, type MeasurementKind, type Samples, type Trend } from "@/features/progress/body";
import type { GoalCard } from "@/features/progress/goals";
import { loadGoals } from "@/features/progress/load-goals";
import type { Heatmap, PeriodQuery, ProgressSummary, Records, Series } from "@/features/progress/types";
import { type Loaded, load } from "@/lib/api";

export interface ProgressData {
  query: PeriodQuery;
  /** Today in the user's zone (`YYYY-MM-DD`). */
  today: string;
  summary: Loaded<ProgressSummary>;
  distance: Loaded<Series>;
  tonnage: Loaded<Series>;
  kcal: Loaded<Series>;
  heatmap: Loaded<Heatmap>;
  /** Records of the period (the list). */
  prs: Loaded<Records>;
  /** Every record (the e1RM chart, and the first year of data). */
  allPrs: Loaded<Records>;
  /** The active goals with their progress (P9.8). */
  goals: Loaded<GoalCard[]>;
  /** The period's weigh-ins and trend weight, and its lean masses (`/v1/body/trend`). */
  trend: Loaded<Trend>;
  bodyFat: Loaded<Samples>;
  restingHr: Loaded<Samples>;
  steps: Loaded<DailyTotals>;
  /** Running distance and lifting tonnage per week, side by side. */
  runWeeks: Loaded<Series>;
  liftWeeks: Loaded<Series>;
}

/**
 * Every read of the progress screen, each on its own: one failing call is one block's error
 * state, not the page's. The summary comes first: its window is the period's days, which the
 * body reads take as they are (the web works out no period itself). Kcal is daily (the daily
 * target only exists per day); volume takes the API's default bucket.
 */
export async function loadProgress(query: PeriodQuery, today: string): Promise<ProgressData> {
  const { period, from, to } = query;
  const thisYear = Number(today.slice(0, 4));
  // No year (or one still to come): the last 12 months up to today.
  const year = query.year !== undefined && query.year <= thisYear ? query.year : undefined;
  const summary = await load(() => progressApi.summary(period, from, to));
  // Without the summary there is no window: the body blocks share its error.
  const inWindow = <T,>(read: (from: string, to: string) => Promise<T>): Promise<Loaded<T>> =>
    summary.ok ? load(() => read(summary.data.window.from, summary.data.window.to)) : Promise.resolve(summary);
  const [distance, tonnage, kcal, heatmap, prs, allPrs, goals, trend, bodyFat, restingHr, steps, runWeeks, liftWeeks] = await Promise.all([
    load(() => progressApi.series("distance_m", period, from, to)),
    load(() => progressApi.series("tonnage_kg", period, from, to)),
    load(() => progressApi.series("kcal", period, from, to, "day")),
    load(() => progressApi.heatmap(year)),
    load(() => progressApi.prs(period, from, to)),
    load(() => progressApi.prs("all")),
    loadGoals(true),
    inWindow((f, t) => progressApi.trend(f, t)),
    inWindow((f, t) => samples("body_fat_pct", f, t)),
    inWindow((f, t) => samples("resting_hr", f, t)),
    inWindow((f, t) => progressApi.dailyTotals("steps", f, t)),
    load(() => progressApi.series("distance_m", period, from, to, "week", "run")),
    load(() => progressApi.series("tonnage_kg", period, from, to, "week")),
  ]);
  return { query, today, summary, distance, tonnage, kcal, heatmap, prs, allPrs, goals, trend, bodyFat, restingHr, steps, runWeeks, liftWeeks };
}

/** Every sample of `kind` in the window, oldest first, up to `MAX_SAMPLE_PAGES` pages (newest first). */
async function samples(kind: MeasurementKind, from: string, to: string): Promise<Samples> {
  const items = [];
  let cursor: string | undefined;
  for (let page = 0; page < MAX_SAMPLE_PAGES; page++) {
    const answer = await progressApi.measurements(kind, from, to, cursor);
    items.push(...answer.items);
    if (answer.next_cursor == null) return { items: items.reverse(), capped: false };
    cursor = answer.next_cursor;
  }
  return { items: items.reverse(), capped: true };
}

/**
 * Nothing to show at all: an empty period, no record ever and no training this year (a fresh
 * account). The page then shows one "nothing yet" card with the ways to start.
 */
export function isFresh(data: ProgressData): boolean {
  if (!data.summary.ok || !data.allPrs.ok || !data.heatmap.ok) return false;
  const s = data.summary.data;
  return (
    (s.endurance.totals.count.value ?? 0) === 0 &&
    (s.strength.sessions.value ?? 0) === 0 &&
    (s.nutrition.logged_days.value ?? 0) === 0 &&
    s.body.last_kg == null &&
    data.allPrs.data.count === 0 &&
    data.heatmap.data.max_value === 0
  );
}
