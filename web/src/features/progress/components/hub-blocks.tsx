"use client";

import Link from "next/link";
import { useFormatter, useLocale, useTranslations } from "next-intl";

import { Block, BlockEmpty, BlockFailure } from "@/features/progress/components/block";
import { CategoryBars } from "@/features/progress/components/category-bars";
import { ChartEmpty, ChartLegend, type LegendItem, goalDrawn, useGoalLegend } from "@/features/progress/components/chart-kit";
import { BarsChart, DotsChart } from "@/features/progress/components/time-charts";
import { type ChartGoal, type DailyTotals, type LeanMass, type Samples, type Trend, goalInView, relativeStrength } from "@/features/progress/body";
import { formatDay, formatNumber, km } from "@/features/progress/format";
import type { GoalCard } from "@/features/progress/goals";
import type { ExerciseStats, Period, Series } from "@/features/progress/types";
import type { Loaded } from "@/lib/api";

const FAT_COLOR = "var(--chart-3)";
const LEAN_COLOR = "var(--chart-2)";
const HR_COLOR = "var(--chart-4)";
const STEPS_COLOR = "var(--chart-5)";
const RUN_COLOR = "var(--chart-2)";
const LIFT_COLOR = "var(--chart-1)";
/** Head room of the body fat (%) and lean mass (kg) charts, and of the goal check. */
const PCT_PAD = 1;
const KG_PAD = 1;
const HR_PAD = 3;

const time = (iso: string) => Date.parse(iso);

/** Body fat samples as dots with the body fat goal, then lean masses: measured filled, worked out a ring. */
export function BodyComposition({ bodyFat, leanMass, goal }: { bodyFat: Loaded<Samples>; leanMass: LeanMass[]; goal: ChartGoal | null }) {
  const t = useTranslations("progress.bodyComp");
  const locale = useLocale();
  const format = useFormatter();
  const goalLegend = useGoalLegend();
  const when = (iso: string) => format.dateTime(new Date(iso), { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  const n = (value: number) => formatNumber(locale, value, 1);

  let fat;
  if (!bodyFat.ok) {
    fat = <BlockFailure error={bodyFat.error} />;
  } else if (bodyFat.data.items.length === 0) {
    fat = <ChartEmpty>{t("fatEmpty")}</ChartEmpty>;
  } else {
    const items = bodyFat.data.items;
    const values = items.map((s) => s.value);
    const legend: LegendItem[] = [{ mark: "dot", label: t("fatLegend"), color: FAT_COLOR }];
    if (goal) legend.push(goalLegend(goal, t("pct", { value: n(goal.target) }), goalDrawn(goal, values, PCT_PAD * 4)));
    fat = (
      <div className="flex flex-col gap-2">
        <ChartLegend items={legend} />
        <DotsChart
          frame={{
            testId: "body-fat-chart",
            summary: t("fatSummary", { count: items.length, last: n(items[items.length - 1]!.value) }),
            caption: t("fatTitle"),
            columns: [t("columns.when"), t("columns.fat")],
            rows: items.map((s) => [when(s.measured_at), n(s.value)]),
          }}
          points={items.map((s) => ({ time: time(s.measured_at), value: s.value, text: t("pct", { value: n(s.value) }) }))}
          color={FAT_COLOR}
          pad={PCT_PAD}
          goal={goal}
        />
        {bodyFat.data.capped ? <p className="text-xs text-muted">{t("capped", { count: items.length })}</p> : null}
      </div>
    );
  }

  const lean =
    leanMass.length === 0 ? null : (
      <div className="flex flex-col gap-2">
        <h3 className="text-sm font-semibold">{t("leanTitle")}</h3>
        <ChartLegend
          items={[
            { mark: "dot", label: t("measured"), color: LEAN_COLOR },
            { mark: "ring", label: t("derived"), color: LEAN_COLOR },
          ]}
        />
        <DotsChart
          frame={{
            testId: "lean-mass-chart",
            summary: t("leanSummary", { count: leanMass.length, last: n(leanMass[leanMass.length - 1]!.lean_mass_kg) }),
            caption: t("leanTitle"),
            columns: [t("columns.when"), t("columns.lean"), t("columns.how")],
            rows: leanMass.map((l) => [when(l.measured_at), n(l.lean_mass_kg), l.derived ? t("derived") : t("measured")]),
          }}
          points={leanMass.map((l) => ({ time: time(l.measured_at), value: l.lean_mass_kg, ring: l.derived, text: `${t("kg", { value: n(l.lean_mass_kg) })} · ${l.derived ? t("derived") : t("measured")}` }))}
          color={LEAN_COLOR}
          pad={KG_PAD}
        />
      </div>
    );

  return (
    <section aria-label={t("title")} className="flex flex-col gap-4 border-t border-border pt-4">
      <h3 className="text-sm font-semibold">{t("fatTitle")}</h3>
      {fat}
      {lean}
    </section>
  );
}

/** The period's best e1RM of up to five lifts divided by the trend weight, with direct labels. */
export function RelativeStrengthBlock({
  exercises,
  trend,
  goals,
  period,
}: {
  exercises: ExerciseStats[];
  trend: Loaded<Trend>;
  goals: GoalCard[];
  period: Period;
}) {
  const t = useTranslations("progress.relative");
  const locale = useLocale();
  let body;
  if (!trend.ok) {
    body = <BlockFailure error={trend.error} />;
  } else if (!trend.data.latest) {
    body = <BlockEmpty testId="relative-empty">{t("needsWeight")}</BlockEmpty>;
  } else {
    const latest = trend.data.latest;
    const lifts = relativeStrength(exercises, latest.trend_kg, goals);
    const ratio = (value: number) => formatNumber(locale, value, 2);
    const kg = (value: number) => formatNumber(locale, value, 1);
    const day = formatDay(locale, latest.date, { day: "numeric", month: "short", year: "numeric" });
    body =
      lifts.length === 0 ? (
        <BlockEmpty testId="relative-empty">{t("empty")}</BlockEmpty>
      ) : (
        <>
          <p className="text-xs text-muted">{t("basis", { trend: kg(latest.trend_kg), date: day })}</p>
          <CategoryBars
            testId="relative-strength"
            summary={t("summary", { trend: kg(latest.trend_kg), lifts: lifts.map((l) => `${l.name} ${ratio(l.ratio)}`).join(", ") })}
            caption={t("title")}
            columns={[t("columns.lift"), t("columns.ratio")]}
            items={lifts.map((l) => ({
              key: String(l.id),
              label: l.name,
              value: l.ratio,
              text: t("item", { ratio: ratio(l.ratio), e1rm: kg(l.e1rm) }),
              fill: LIFT_COLOR,
            }))}
          />
        </>
      );
  }
  return (
    <Block id="relative-strength" title={t("title")} period={period}>
      {body}
    </Block>
  );
}

/** Running km and lifting tonnage per week, the same weeks side by side (one above the other on a phone). */
export function WeeklyBlock({
  run,
  lift,
  runGoal,
  liftGoal,
  period,
}: {
  run: Loaded<Series>;
  lift: Loaded<Series>;
  runGoal: ChartGoal | null;
  liftGoal: ChartGoal | null;
  period: Period;
}) {
  const t = useTranslations("progress.weekly");
  const locale = useLocale();
  const goalLegend = useGoalLegend();

  function part(kind: "run" | "lift", series: Loaded<Series>, goal: ChartGoal | null) {
    if (!series.ok) return <BlockFailure error={series.error} />;
    const toValue = (raw: number) => (kind === "run" ? km(raw) : raw);
    const digits = kind === "run" ? 1 : 0;
    const points = series.data.points.map((p) => {
      const value = toValue(p.value ?? 0);
      const week = t("week", { start: formatDay(locale, p.start) });
      const text = t(kind === "run" ? "km" : "kg", { value: formatNumber(locale, value, digits) });
      return { label: formatDay(locale, p.start), value, text, title: week };
    });
    const total = points.reduce((sum, p) => sum + p.value, 0);
    if (total === 0) return <ChartEmpty>{t(kind === "run" ? "runEmpty" : "liftEmpty")}</ChartEmpty>;
    const color = kind === "run" ? RUN_COLOR : LIFT_COLOR;
    const legend: LegendItem[] = [{ mark: "bar", label: t(kind), color }];
    if (goal) {
      const amount = t(kind === "run" ? "km" : "kg", { value: formatNumber(locale, goal.target, digits) });
      legend.push(goalLegend(goal, amount, goalInView([0, ...points.map((p) => p.value)], goal.target, 0)));
    }
    return (
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <h3 className="text-sm font-semibold">{t(kind)}</h3>
        <ChartLegend items={legend} />
        <BarsChart
          frame={{
            testId: `weekly-${kind}`,
            summary: t(kind === "run" ? "runSummary" : "liftSummary", { total: formatNumber(locale, total, digits), count: points.length }),
            caption: t(kind),
            columns: [t("columns.week"), t(kind === "run" ? "columns.km" : "columns.kg")],
            rows: points.map((p) => [p.title, formatNumber(locale, p.value, digits)]),
          }}
          points={points}
          color={color}
          goal={goal}
        />
      </div>
    );
  }

  return (
    <Block id="weekly" title={t("title")} period={period}>
      <div className="flex flex-col gap-6 md:flex-row">
        {part("run", run, runGoal)}
        {part("lift", lift, liftGoal)}
      </div>
    </Block>
  );
}

/** Steps per day as bars and resting heart rate samples as dots. */
export function HealthBlock({ steps, restingHr, period }: { steps: Loaded<DailyTotals>; restingHr: Loaded<Samples>; period: Period }) {
  const t = useTranslations("progress.health");
  const locale = useLocale();
  const format = useFormatter();
  const when = (iso: string) => format.dateTime(new Date(iso), { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  const n = (value: number) => formatNumber(locale, value, 0);
  const noSteps = steps.ok && steps.data.days.length === 0;
  const noHr = restingHr.ok && restingHr.data.items.length === 0;

  let stepsPart = null;
  if (!steps.ok) stepsPart = <BlockFailure error={steps.error} />;
  else if (!noSteps) {
    const days = steps.data.days;
    const average = days.reduce((sum, d) => sum + d.value, 0) / days.length;
    stepsPart = (
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <h3 className="text-sm font-semibold">{t("steps")}</h3>
        <ChartLegend items={[{ mark: "bar", label: t("stepsLegend"), color: STEPS_COLOR }]} />
        <BarsChart
          frame={{
            testId: "steps-chart",
            summary: t("stepsSummary", { count: days.length, average: n(average) }),
            caption: t("steps"),
            columns: [t("columns.day"), t("columns.steps")],
            rows: days.map((d) => [formatDay(locale, d.date, { day: "numeric", month: "short", year: "numeric" }), n(d.value)]),
          }}
          points={days.map((d) => ({ label: formatDay(locale, d.date), value: d.value, text: t("stepsValue", { value: n(d.value) }), title: formatDay(locale, d.date, { day: "numeric", month: "short", year: "numeric" }) }))}
          color={STEPS_COLOR}
        />
      </div>
    );
  }

  let hrPart = null;
  if (!restingHr.ok) hrPart = <BlockFailure error={restingHr.error} />;
  else if (!noHr) {
    const items = restingHr.data.items;
    hrPart = (
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <h3 className="text-sm font-semibold">{t("hr")}</h3>
        <ChartLegend items={[{ mark: "dot", label: t("hrLegend"), color: HR_COLOR }]} />
        <DotsChart
          frame={{
            testId: "resting-hr-chart",
            summary: t("hrSummary", { count: items.length, last: n(items[items.length - 1]!.value) }),
            caption: t("hr"),
            columns: [t("columns.when"), t("columns.bpm")],
            rows: items.map((s) => [when(s.measured_at), n(s.value)]),
          }}
          points={items.map((s) => ({ time: time(s.measured_at), value: s.value, text: t("bpm", { value: n(s.value) }) }))}
          color={HR_COLOR}
          pad={HR_PAD}
        />
      </div>
    );
  }

  return (
    <Block id="health" title={t("title")} period={period}>
      {noSteps && noHr ? (
        <BlockEmpty testId="health-empty">
          {t("empty")}{" "}
          <Link href="/me/health" className="font-semibold text-accent-ink hover:underline">
            {t("setUp")}
          </Link>
        </BlockEmpty>
      ) : (
        <div className="flex flex-col gap-6 md:flex-row">
          {stepsPart}
          {hrPart}
        </div>
      )}
    </Block>
  );
}
