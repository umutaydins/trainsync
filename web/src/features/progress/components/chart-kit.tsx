"use client";

import { useReducedMotion } from "motion/react";
import { useLocale, useTranslations } from "next-intl";
import type { ReactNode } from "react";
import { ReferenceLine } from "recharts";

import { type ChartGoal, goalInView } from "@/features/progress/body";
import { formatDay } from "@/features/progress/format";

/** Every progress chart takes this box; the skeletons reserve the same, so nothing shifts. */
export const CHART_HEIGHT = 220;
/** Recharts animates a period change this long (ms), unless the user asked for less motion. */
export const CHART_ANIMATION_MS = 450;
/** Few ticks: a phone-wide axis stays readable. */
export const Y_TICKS = 4;
export const X_TICK_GAP = 28;
export const Y_AXIS_WIDTH = 40;
export const TICK = { fill: "var(--muted)", fontSize: 11 } as const;
export const GRID = "var(--chart-grid)";
export const MARGIN = { top: 8, right: 8, bottom: 0, left: 0 } as const;

/** Whether charts animate (reduced motion: no). */
export function useChartAnimation(): boolean {
  return !useReducedMotion();
}

/**
 * A chart with its accessible summary (`aria-label`, one sentence) and the same numbers as a
 * table behind "Show data" (screen readers, and anyone who wants the exact values).
 */
export function ChartFrame({
  summary,
  caption,
  columns,
  rows,
  height = CHART_HEIGHT,
  testId,
  children,
}: {
  summary: string;
  caption: string;
  columns: readonly string[];
  rows: readonly (readonly string[])[];
  height?: number;
  testId?: string;
  children: ReactNode;
}) {
  const t = useTranslations("progress.chart");
  return (
    <figure className="m-0" aria-label={summary} data-testid={testId}>
      <div style={{ height }} className="w-full select-none">
        {children}
      </div>
      <details className="mt-2 text-sm">
        <summary className="inline-flex h-touch cursor-pointer items-center text-xs font-semibold text-muted hover:text-text">
          {t("showData")}
        </summary>
        <div className="max-h-64 overflow-auto">
          <table className="w-full text-left text-xs tabular">
            <caption className="sr-only">{caption}</caption>
            <thead className="text-muted">
              <tr>
                {columns.map((column, index) => (
                  <th key={column} scope="col" className={index === 0 ? "py-1.5 pr-3 font-medium" : "py-1.5 pl-3 text-right font-medium"}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map(([head, ...cells], index) => (
                <tr key={`${head}-${index}`}>
                  <th scope="row" className="py-1.5 pr-3 font-normal">
                    {head}
                  </th>
                  {cells.map((cell, cellIndex) => (
                    <td key={cellIndex} className="py-1.5 pl-3 text-right">
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

/** The tooltip box of every chart (tap a bar or a point on a phone). */
export function TooltipBox({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <div className="rounded-control border border-border bg-surface px-3 py-2 text-xs shadow-float">
      <p className="font-semibold">{title}</p>
      <div className="mt-0.5 tabular text-muted">{children}</div>
    </div>
  );
}

/** A chart block with nothing to draw: a quiet line in the chart's own box. */
export function ChartEmpty({ children, height = CHART_HEIGHT }: { children: ReactNode; height?: number }) {
  return (
    <div style={{ height }} className="grid place-items-center rounded-control border border-dashed border-border px-6 text-center text-sm text-muted">
      {children}
    </div>
  );
}

/** How a series is drawn, so that the legend shows the same mark: never colour alone. */
export type LegendMark = "dot" | "ring" | "line" | "dash" | "bar";

const MARK_CLASS: Record<LegendMark, string> = {
  dot: "size-2 rounded-full",
  ring: "size-2.5 rounded-full border-2",
  line: "h-0.5 w-4 rounded-full",
  dash: "w-4 border-t-2 border-dashed",
  bar: "size-2.5 rounded-sm",
};

export interface LegendItem {
  mark: LegendMark;
  label: ReactNode;
  /** A CSS colour (`var(--chart-1)`). */
  color: string;
}

/** The legend of a chart: each series with the mark it is drawn with. */
export function ChartLegend({ items }: { items: readonly LegendItem[] }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
      {items.map((item, index) => {
        const filled = item.mark === "dot" || item.mark === "line" || item.mark === "bar";
        return (
          <li key={index} className="flex items-center gap-1.5" data-mark={item.mark}>
            <span
              aria-hidden
              className={MARK_CLASS[item.mark]}
              style={filled ? { background: item.color } : { borderColor: item.color }}
            />
            {item.label}
          </li>
        );
      })}
    </ul>
  );
}

/** The colour of a goal's line: the text colour, so it reads in both themes beside every series. */
export const GOAL_COLOR = "var(--text)";
const GOAL_DASH = "6 4";

/**
 * A goal's legend item: "Goal 75 kg", its projected date while it is on its way, and, when its
 * target is too far from the values to draw, that it is not drawn.
 */
export function useGoalLegend(): (goal: ChartGoal, amount: string, drawn: boolean) => LegendItem {
  const t = useTranslations("progress.goalLine");
  const locale = useLocale();
  return (goal, amount, drawn) => {
    const parts = [t("goal", { target: amount })];
    if (goal.projected) parts.push(t("projection", { date: formatDay(locale, goal.projected, { day: "numeric", month: "short", year: "numeric" }) }));
    if (!drawn) parts.push(t("notDrawn"));
    return { mark: "dash", label: parts.join(" · "), color: GOAL_COLOR };
  };
}

/** Whether a goal is drawn on a chart of `values` (see `goalInView`). */
export function goalDrawn(goal: ChartGoal | null, values: readonly number[], pad: number): goal is ChartGoal {
  return goal !== null && goalInView(values, goal.target, pad);
}

/** The goal's dashed line, for a chart's children (a plain element: Recharts reads its own children). */
export function goalLine(goal: ChartGoal | null) {
  if (!goal) return null;
  return <ReferenceLine y={goal.target} stroke={GOAL_COLOR} strokeDasharray={GOAL_DASH} strokeWidth={1.5} ifOverflow="extendDomain" />;
}
