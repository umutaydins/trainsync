"use client";

import { useLocale, useTranslations } from "next-intl";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import {
  CHART_ANIMATION_MS,
  CHART_HEIGHT,
  ChartEmpty,
  ChartFrame,
  ChartLegend,
  GRID,
  type LegendItem,
  MARGIN,
  TICK,
  TooltipBox,
  X_TICK_GAP,
  Y_AXIS_WIDTH,
  Y_TICKS,
  goalDrawn,
  goalLine,
  useChartAnimation,
  useGoalLegend,
} from "@/features/progress/components/chart-kit";
import type { ChartGoal, Trend } from "@/features/progress/body";
import { formatDay, formatNumber } from "@/features/progress/format";

const KG_DIGITS = 1;
/** Head room above and below the weights, so a flat line is not glued to the frame (kg). */
const DOMAIN_PAD_KG = 1;
const WEIGH_IN_COLOR = "var(--muted)";
const TREND_COLOR = "var(--chart-1)";

interface Point {
  date: string;
  label: string;
  weight: number;
  trend: number;
}

/**
 * The period's weigh-ins as dots without a line, the trend weight as a line without dots (two
 * shapes, so the two never depend on colour), and the weight goal's target as a dashed line.
 */
export function WeightChart({ trend, goal = null }: { trend: Trend; goal?: ChartGoal | null }) {
  const t = useTranslations("progress.weight");
  const locale = useLocale();
  const animate = useChartAnimation();
  const goalLegend = useGoalLegend();
  const points: Point[] = trend.points.map((p) => ({
    date: p.date,
    label: formatDay(locale, p.date),
    weight: p.weight_kg,
    trend: p.trend_kg,
  }));
  const first = points[0];
  const last = points[points.length - 1];
  if (!first || !last) return <ChartEmpty>{t("empty")}</ChartEmpty>;
  const kg = (value: number) => formatNumber(locale, value, KG_DIGITS);
  const day = (date: string) => formatDay(locale, date, { day: "numeric", month: "short", year: "numeric" });
  const drawn = goalDrawn(goal, points.flatMap((p) => [p.weight, p.trend]), DOMAIN_PAD_KG * 4);
  const legend: LegendItem[] = [
    { mark: "dot", label: t("legend.weighIns"), color: WEIGH_IN_COLOR },
    { mark: "line", label: t("legend.trend"), color: TREND_COLOR },
  ];
  if (goal) legend.push(goalLegend(goal, t("kg", { value: kg(goal.target) }), drawn));

  return (
    <div className="flex flex-col gap-2">
      <ChartLegend items={legend} />
      <ChartFrame
        testId="weight-chart"
        summary={t("summary", { count: points.length, first: kg(first.weight), last: kg(last.weight), trend: kg(last.trend) })}
        caption={t("title")}
        columns={[t("columns.day"), t("columns.weight"), t("columns.trend")]}
        rows={points.map((p) => [day(p.date), kg(p.weight), kg(p.trend)])}
      >
        <ResponsiveContainer width="100%" height={CHART_HEIGHT} initialDimension={{ width: 600, height: CHART_HEIGHT }}>
          <LineChart data={points} margin={MARGIN}>
            <CartesianGrid vertical={false} stroke={GRID} />
            <XAxis dataKey="label" tickLine={false} axisLine={false} tick={TICK} minTickGap={X_TICK_GAP} interval="preserveStartEnd" />
            <YAxis
              tickLine={false}
              axisLine={false}
              tick={TICK}
              width={Y_AXIS_WIDTH}
              tickCount={Y_TICKS}
              domain={[(min: number) => Math.floor(min - DOMAIN_PAD_KG), (max: number) => Math.ceil(max + DOMAIN_PAD_KG)]}
              tickFormatter={(v: number) => formatNumber(locale, v)}
            />
            <Tooltip
              cursor={{ stroke: "var(--muted)", strokeDasharray: "3 3" }}
              content={({ active, payload }) => {
                const point = active ? (payload?.[0]?.payload as Point | undefined) : undefined;
                if (!point) return null;
                return (
                  <TooltipBox title={day(point.date)}>
                    <p>{t("tooltip.weight", { value: kg(point.weight) })}</p>
                    <p>{t("tooltip.trend", { value: kg(point.trend) })}</p>
                  </TooltipBox>
                );
              }}
            />
            {drawn ? goalLine(goal) : null}
            <Line
              dataKey="weight"
              stroke="none"
              dot={{ r: 3, fill: WEIGH_IN_COLOR, stroke: "none" }}
              activeDot={{ r: 5, fill: WEIGH_IN_COLOR, stroke: "var(--surface)", strokeWidth: 2 }}
              isAnimationActive={animate}
              animationDuration={CHART_ANIMATION_MS}
            />
            <Line
              dataKey="trend"
              stroke={TREND_COLOR}
              strokeWidth={2}
              dot={false}
              isAnimationActive={animate}
              animationDuration={CHART_ANIMATION_MS}
            />
          </LineChart>
        </ResponsiveContainer>
      </ChartFrame>
    </div>
  );
}
