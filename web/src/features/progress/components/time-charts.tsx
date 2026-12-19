"use client";

import { useFormatter, useLocale } from "next-intl";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import {
  CHART_ANIMATION_MS,
  CHART_HEIGHT,
  ChartFrame,
  GRID,
  MARGIN,
  TICK,
  TooltipBox,
  X_TICK_GAP,
  Y_AXIS_WIDTH,
  Y_TICKS,
  goalDrawn,
  goalLine,
  useChartAnimation,
} from "@/features/progress/components/chart-kit";
import type { ChartGoal } from "@/features/progress/body";
import { formatNumber } from "@/features/progress/format";

/** Shared by the dot and bar charts of the body and health blocks. */
interface Frame {
  testId: string;
  summary: string;
  caption: string;
  columns: readonly string[];
  rows: readonly (readonly string[])[];
}

export interface DotPoint {
  time: number;
  value: number;
  /** Drawn as a ring instead of a filled dot (a lean mass worked out from a body fat). */
  ring?: boolean;
  /** The value as the tooltip reads it. */
  text: string;
}

/**
 * Samples over time as dots without a line (a measurement is a point, not a trend): filled, or a
 * ring where `ring` is set; a goal as a dashed line.
 */
export function DotsChart({
  frame,
  points,
  color,
  pad,
  goal = null,
}: {
  frame: Frame;
  points: readonly DotPoint[];
  color: string;
  /** Head room above and below the values, in their unit. */
  pad: number;
  goal?: ChartGoal | null;
}) {
  const locale = useLocale();
  const format = useFormatter();
  const animate = useChartAnimation();
  const date = (time: number, year: "numeric" | "2-digit" = "numeric") => format.dateTime(time, { day: "numeric", month: "short", year });
  const drawn = goalDrawn(goal, points.map((p) => p.value), pad * 4);
  return (
    <ChartFrame {...frame}>
      <ResponsiveContainer width="100%" height={CHART_HEIGHT} initialDimension={{ width: 600, height: CHART_HEIGHT }}>
        <LineChart data={points as DotPoint[]} margin={MARGIN}>
          <CartesianGrid vertical={false} stroke={GRID} />
          <XAxis
            dataKey="time"
            type="number"
            scale="time"
            domain={["dataMin", "dataMax"]}
            tickLine={false}
            axisLine={false}
            tick={TICK}
            minTickGap={X_TICK_GAP}
            tickFormatter={(v: number) => date(v, "2-digit")}
          />
          <YAxis
            tickLine={false}
            axisLine={false}
            tick={TICK}
            width={Y_AXIS_WIDTH}
            tickCount={Y_TICKS}
            domain={[(min: number) => Math.max(0, Math.floor(min - pad)), (max: number) => Math.ceil(max + pad)]}
            tickFormatter={(v: number) => formatNumber(locale, v)}
          />
          <Tooltip
            cursor={{ stroke: "var(--muted)", strokeDasharray: "3 3" }}
            content={({ active, payload }) => {
              const point = active ? (payload?.[0]?.payload as DotPoint | undefined) : undefined;
              return point ? <TooltipBox title={date(point.time)}>{point.text}</TooltipBox> : null;
            }}
          />
          {drawn ? goalLine(goal) : null}
          <Line
            dataKey="value"
            stroke="none"
            isAnimationActive={animate}
            animationDuration={CHART_ANIMATION_MS}
            activeDot={{ r: 5, fill: color, stroke: "var(--surface)", strokeWidth: 2 }}
            dot={(props: { cx?: number; cy?: number; index?: number; payload?: DotPoint }) => {
              const { cx = 0, cy = 0, index = 0, payload } = props;
              return payload?.ring ? (
                <circle key={index} cx={cx} cy={cy} r={3.5} fill="var(--surface)" stroke={color} strokeWidth={2} data-ring="true" />
              ) : (
                <circle key={index} cx={cx} cy={cy} r={3.5} fill={color} stroke="none" />
              );
            }}
          />
        </LineChart>
      </ResponsiveContainer>
    </ChartFrame>
  );
}

export interface BarPoint {
  label: string;
  value: number;
  text: string;
  /** The tooltip's title (the day, or the week). */
  title: string;
}

/** Bars per day or per week, with an optional goal as a dashed line. */
export function BarsChart({
  frame,
  points,
  color,
  goal = null,
}: {
  frame: Frame;
  points: readonly BarPoint[];
  color: string;
  goal?: ChartGoal | null;
}) {
  const locale = useLocale();
  const animate = useChartAnimation();
  const drawn = goalDrawn(goal, [0, ...points.map((p) => p.value)], 0);
  return (
    <ChartFrame {...frame}>
      <ResponsiveContainer width="100%" height={CHART_HEIGHT} initialDimension={{ width: 600, height: CHART_HEIGHT }}>
        <BarChart data={points as BarPoint[]} margin={MARGIN}>
          <CartesianGrid vertical={false} stroke={GRID} />
          <XAxis dataKey="label" tickLine={false} axisLine={false} tick={TICK} minTickGap={X_TICK_GAP} interval="preserveStartEnd" />
          <YAxis
            tickLine={false}
            axisLine={false}
            tick={TICK}
            width={Y_AXIS_WIDTH}
            tickCount={Y_TICKS}
            tickFormatter={(v: number) => new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 }).format(v)}
          />
          <Tooltip
            cursor={{ fill: "var(--surface-2)" }}
            content={({ active, payload }) => {
              const point = active ? (payload?.[0]?.payload as BarPoint | undefined) : undefined;
              return point ? <TooltipBox title={point.title}>{point.text}</TooltipBox> : null;
            }}
          />
          <Bar dataKey="value" fill={color} radius={[4, 4, 0, 0]} isAnimationActive={animate} animationDuration={CHART_ANIMATION_MS} />
          {drawn ? goalLine(goal) : null}
        </BarChart>
      </ResponsiveContainer>
    </ChartFrame>
  );
}
