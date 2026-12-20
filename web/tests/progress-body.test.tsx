import { cleanup, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { HealthBlock, BodyComposition } from "@/features/progress/components/hub-blocks";
import { WeightChart } from "@/features/progress/components/weight-chart";
import { chartGoal, goalInView } from "@/features/progress/body";
import type { GoalCard } from "@/features/progress/goals";
import { renderWithIntl } from "./support/intl";
import { dailyTotals, samples, trend } from "./support/progress-fixtures";

vi.mock("recharts", async (original) => (await import("./support/fixed-charts")).fixedRecharts(await original()));

beforeEach(() => {
  // Reduced motion: charts draw their final state at once.
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce"), addEventListener: () => undefined, removeEventListener: () => undefined }));
});

/**
 * What a chart draws: the stroke of each curve, in order, and the dots of each line that has them
 * (Recharts draws the dots in a layer of their own, one group per line with dots).
 */
function lines(figure: HTMLElement) {
  return {
    curves: [...figure.querySelectorAll("path.recharts-line-curve")].map((path) => path.getAttribute("stroke")),
    dots: [...figure.querySelectorAll(".recharts-line-dots")].map((group) => group.querySelectorAll("circle").length),
    rings: figure.querySelectorAll(".recharts-line-dots circle[data-ring]").length,
  };
}

function goalLines(figure: HTMLElement) {
  return [...figure.querySelectorAll("line.recharts-reference-line-line")].map((l) => l.getAttribute("stroke-dasharray"));
}

const cells = (figure: HTMLElement) => within(figure).getAllByRole("row").map((row) => [...row.children].map((c) => c.textContent));

describe("weight: weigh-ins against the trend weight", () => {
  it("draws the weigh-ins as dots without a line and the trend as a line without dots", () => {
    renderWithIntl(<WeightChart trend={trend()} />);
    const figure = screen.getByTestId("weight-chart");
    // Two curves: the weigh-ins' without a stroke, the trend's stroked; dots only on the weigh-ins.
    expect(lines(figure)).toEqual({ curves: ["none", "var(--chart-1)"], dots: [4], rings: 0 });
    // The legend draws the same two shapes.
    expect(document.querySelector('[data-mark="dot"]')).toHaveTextContent("Weigh-ins");
    expect(document.querySelector('[data-mark="line"]')).toHaveTextContent("Trend weight");
    expect(figure).toHaveAttribute("aria-label", "Weight: 4 weigh-ins, from 81.4 kg to 80.6 kg; trend weight 81 kg.");
    expect(cells(figure)).toEqual([
      ["Day", "Weight (kg)", "Trend weight (kg)"],
      ["Oct 3, 2026", "81.4", "81.4"],
      ["Oct 8, 2026", "81.1", "81.3"],
      ["Oct 13, 2026", "80.9", "81.1"],
      ["Oct 18, 2026", "80.6", "81"],
    ]);
    expect(goalLines(figure)).toEqual([]);
  });

  it("draws a goal near the values as a dashed line, with its projected date in the legend", () => {
    renderWithIntl(<WeightChart trend={trend()} goal={{ target: 78, projected: "2027-03-03" }} />);
    expect(goalLines(screen.getByTestId("weight-chart"))).toEqual(["6 4"]);
    expect(document.querySelector('[data-mark="dash"]')).toHaveTextContent("Goal 78 kg · on this line about Mar 3, 2027");
  });

  it("names a goal far from the values without drawing it", () => {
    renderWithIntl(<WeightChart trend={trend()} goal={{ target: 60, projected: null }} />);
    expect(goalLines(screen.getByTestId("weight-chart"))).toEqual([]);
    expect(document.querySelector('[data-mark="dash"]')).toHaveTextContent("Goal 60 kg · outside the chart's values, not drawn");
  });

  it("says when there is no weigh-in", () => {
    renderWithIntl(<WeightChart trend={trend({ points: [], latest: null })} />);
    expect(screen.getByText("No weigh-ins in this period.")).toBeInTheDocument();
  });
});

describe("goal lines", () => {
  it("are drawn within the values' span (at least the pad) of their edges", () => {
    expect(goalInView([80, 82], 78, 1)).toBe(true);
    expect(goalInView([80, 82], 77.9, 1)).toBe(false);
    expect(goalInView([80, 82], 84, 1)).toBe(true);
    expect(goalInView([80, 82], 84.1, 1)).toBe(false);
    expect(goalInView([80, 80], 76, 4)).toBe(true);
    expect(goalInView([], 76, 4)).toBe(false);
  });

  it("take the active goal of the kind and its projection only while it is on its way", () => {
    const base = { start: 83, current: 80, target: 75, progress_pct: 37.5, projected_date: "2027-03-03", points: [{ date: "2026-10-18", value: 80 }] };
    const card = (id: number, kind: GoalCard["goal"]["kind"], active: boolean, p: Record<string, unknown>, exercise_id: number | null = null): GoalCard => ({
      goal: { id, kind, unit: "kg", target: p.target as number, target_date: null, exercise_id, active, created_at: "", updated_at: "" },
      progress: { ok: true, data: { goal_id: id, kind, unit: "kg", as_of: "2026-10-19", status: "ok", target_date: null, rate_per_week: -0.3, projected_value: null, on_track: null, ...base, ...p } as never },
      exercise: null,
    });
    const cards = [
      card(1, "weight", false, { target: 70 }),
      card(2, "weight", true, { target: 75 }),
      card(3, "e1rm", true, { target: 25, start: 30, current: 28, progress_pct: 40, projected_date: "2027-01-01" }, 20),
      card(4, "e1rm", true, { target: 140, start: 100, current: 120, progress_pct: 50, projected_date: "2027-05-01" }, 31),
    ];
    expect(chartGoal(cards, "weight")).toEqual({ target: 75, projected: "2027-03-03" });
    // A lift goal below its start: the line, but no projection.
    expect(chartGoal(cards, "e1rm", 20)).toEqual({ target: 25, projected: null });
    expect(chartGoal(cards, "e1rm", 31)).toEqual({ target: 140, projected: "2027-05-01" });
    expect(chartGoal(cards, "running_km")).toBeNull();
  });
});

describe("body fat and lean mass", () => {
  const fat = samples("body_fat_pct", [
    ["2026-10-03T07:10:00+02:00", 19.2],
    ["2026-10-10T07:00:00+02:00", 18.9],
    ["2026-10-17T07:05:00+02:00", 18.6],
  ]);

  it("body fat as dots with its goal; lean mass measured filled and worked out as a ring", () => {
    renderWithIntl(<BodyComposition bodyFat={{ ok: true, data: fat }} leanMass={trend().lean_mass} goal={{ target: 17, projected: null }} />);
    const bf = screen.getByTestId("body-fat-chart");
    expect(lines(bf)).toEqual({ curves: ["none"], dots: [3], rings: 0 });
    expect(goalLines(bf)).toEqual(["6 4"]);
    expect(bf).toHaveAttribute("aria-label", "Body fat: 3 measurements, the last 18.6%.");
    expect(cells(bf).slice(1).map((row) => row[1])).toEqual(["19.2", "18.9", "18.6"]);
    const lean = screen.getByTestId("lean-mass-chart");
    expect(lines(lean)).toEqual({ curves: ["none"], dots: [2], rings: 1 });
    expect(cells(lean).slice(1).map((row) => [row[1], row[2]])).toEqual([
      ["64.3", "Measured"],
      ["64.1", "From a body fat and a weight"],
    ]);
    const marks = [...document.querySelectorAll("[data-mark]")].map((m) => `${m.getAttribute("data-mark")} ${m.textContent}`);
    expect(marks).toEqual(["dot Body fat measurements", "dash Goal 17%", "dot Measured", "ring From a body fat and a weight"]);
  });

  it("in Turkish the percent sign goes first", () => {
    renderWithIntl(<BodyComposition bodyFat={{ ok: true, data: fat }} leanMass={[]} goal={null} />, "tr");
    expect(screen.getByTestId("body-fat-chart")).toHaveAttribute("aria-label", "Yağ oranı: 3 ölçüm, sonuncusu %18,6.");
    expect(screen.queryByTestId("lean-mass-chart")).toBeNull();
  });

  it("says when the newest samples alone are shown, and when there are none", () => {
    renderWithIntl(<BodyComposition bodyFat={{ ok: true, data: { ...fat, capped: true } }} leanMass={[]} goal={null} />);
    expect(screen.getByText("Only the newest 3 measurements are shown.")).toBeInTheDocument();
    cleanup();
    renderWithIntl(<BodyComposition bodyFat={{ ok: true, data: samples("body_fat_pct", []) }} leanMass={[]} goal={null} />);
    expect(screen.getByText("No body fat measurement in this period.")).toBeInTheDocument();
    cleanup();
    renderWithIntl(<BodyComposition bodyFat={{ ok: false, status: 502, error: "samples down" }} leanMass={[]} goal={null} />);
    expect(screen.getByRole("alert")).toHaveTextContent("samples down");
  });
});

describe("steps and resting heart rate", () => {
  it("steps as bars, resting heart rate as dots", () => {
    renderWithIntl(
      <HealthBlock
        steps={{ ok: true, data: dailyTotals("steps", [["2026-10-16", 7200], ["2026-10-17", 10450], ["2026-10-18", 8350]]) }}
        restingHr={{ ok: true, data: samples("resting_hr", [["2026-10-17T07:00:00+02:00", 54], ["2026-10-18T07:00:00+02:00", 52]]) }}
        period="month"
      />,
    );
    const steps = screen.getByTestId("steps-chart");
    expect(steps.querySelectorAll(".recharts-bar-rectangle")).toHaveLength(3);
    expect(steps).toHaveAttribute("aria-label", "Steps on 3 days, 8,667 a day on average.");
    expect(cells(steps).slice(1)).toEqual([
      ["Oct 16, 2026", "7,200"],
      ["Oct 17, 2026", "10,450"],
      ["Oct 18, 2026", "8,350"],
    ]);
    const hr = screen.getByTestId("resting-hr-chart");
    expect(lines(hr)).toEqual({ curves: ["none"], dots: [2], rings: 0 });
    expect(hr).toHaveAttribute("aria-label", "Resting heart rate: 2 measurements, the last 52 bpm.");
  });

  it("one kind without the other: its chart alone", () => {
    renderWithIntl(<HealthBlock steps={{ ok: true, data: dailyTotals("steps", [["2026-10-18", 8350]]) }} restingHr={{ ok: true, data: samples("resting_hr", []) }} period="month" />);
    expect(screen.getByTestId("steps-chart")).toBeInTheDocument();
    expect(screen.queryByTestId("resting-hr-chart")).toBeNull();
    expect(screen.queryByTestId("health-empty")).toBeNull();
  });

  it("one line when neither came in", () => {
    renderWithIntl(<HealthBlock steps={{ ok: true, data: dailyTotals("steps", []) }} restingHr={{ ok: true, data: samples("resting_hr", []) }} period="month" />);
    expect(screen.getByTestId("health-empty")).toHaveTextContent("No steps or resting heart rate in this period.");
    // Where they come from: the Apple Health page (P9.21).
    expect(screen.getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")])).toEqual([["Send them from your iPhone", "/me/health"]]);
  });
});
