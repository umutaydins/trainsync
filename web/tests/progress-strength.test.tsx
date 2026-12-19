import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { E1rmChart } from "@/features/progress/components/e1rm-chart";
import { RelativeStrengthBlock, WeeklyBlock } from "@/features/progress/components/hub-blocks";
import { MAX_LIFTS, relativeStrength } from "@/features/progress/body";
import type { GoalCard } from "@/features/progress/goals";
import type { ExerciseStats } from "@/features/progress/types";
import { renderWithIntl } from "./support/intl";
import { ALL_RECORDS, change, series, trend } from "./support/progress-fixtures";

vi.mock("recharts", async (original) => (await import("./support/fixed-charts")).fixedRecharts(await original()));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }), usePathname: () => "/progress" }));

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce"), addEventListener: () => undefined, removeEventListener: () => undefined }));
});

function lift(id: number, name: string, e1rm: number | null): ExerciseStats {
  return { exercise_id: id, name, muscle: "chest", sets: 9, reps: 45, tonnage_kg: 3200, best_e1rm_kg: change(e1rm, null) };
}

const LIFTS = [
  lift(20, "Bench Press", 120),
  lift(21, "Back Squat", 150),
  lift(22, "Deadlift", 180),
  lift(23, "Overhead Press", 70),
  lift(24, "Barbell Row", 100),
  lift(25, "Dumbbell Curl", 40),
  lift(26, "Plank", null),
];

function e1rmGoal(id: number, exercise: number): GoalCard {
  return { goal: { id, kind: "e1rm", unit: "kg", target: 130, target_date: null, exercise_id: exercise, active: true, created_at: "", updated_at: "" }, progress: null, exercise: null };
}

const goalLines = (el: HTMLElement) => [...el.querySelectorAll("line.recharts-reference-line-line")].map((l) => l.getAttribute("stroke-dasharray"));

describe("relative strength", () => {
  it("divides each best e1RM by the trend weight: goal lifts first, then the heaviest, five at most", () => {
    const got = relativeStrength(LIFTS, 80, [e1rmGoal(1, 25)]);
    expect(got.map((l) => l.name)).toEqual(["Dumbbell Curl", "Deadlift", "Back Squat", "Bench Press", "Barbell Row"]);
    expect(got).toHaveLength(MAX_LIFTS);
    expect(got.map((l) => l.ratio)).toEqual([0.5, 2.25, 1.875, 1.5, 1.25]);
  });

  it("draws direct labels with the ratio and the e1RM, and names the trend weight it divides by", () => {
    renderWithIntl(<RelativeStrengthBlock exercises={LIFTS.slice(0, 2)} trend={{ ok: true, data: trend() }} goals={[]} period="month" />);
    const figure = screen.getByTestId("relative-strength");
    expect(figure).toHaveAttribute("aria-label", "Estimated 1RM per kg of trend weight (81 kg): Back Squat 1.85, Bench Press 1.48.");
    expect(figure.querySelectorAll(".recharts-bar-rectangle")).toHaveLength(2);
    expect(within(figure).getAllByRole("row").slice(1).map((r) => [...r.children].map((c) => c.textContent))).toEqual([
      ["Back Squat", "1.85 × · e1RM 150 kg"],
      ["Bench Press", "1.48 × · e1RM 120 kg"],
    ]);
    expect(screen.getByText("Estimated 1RM per kg of trend weight: 81 kg on Oct 18, 2026.")).toBeInTheDocument();
  });

  it("needs a weigh-in", () => {
    renderWithIntl(<RelativeStrengthBlock exercises={LIFTS} trend={{ ok: true, data: trend({ latest: null, points: [] }) }} goals={[]} period="month" />);
    expect(screen.getByTestId("relative-empty")).toHaveTextContent("Relative strength needs a weigh-in on or before the end of this period.");
    expect(screen.queryByTestId("relative-strength")).toBeNull();
  });
});

describe("running and lifting per week", () => {
  const run = series("distance_m", [12_000, 0, 21_500], { bucket: "week", sport: "run", points: [] });
  run.points = [
    { start: "2026-09-28", value: 12_000, moving_average: null },
    { start: "2026-10-05", value: 0, moving_average: null },
    { start: "2026-10-12", value: 21_500, moving_average: null },
  ];
  const lifted = series("tonnage_kg", [], { bucket: "week" });
  lifted.points = [
    { start: "2026-09-28", value: 8200, moving_average: null },
    { start: "2026-10-05", value: 9100, moving_average: null },
    { start: "2026-10-12", value: 0, moving_average: null },
  ];

  it("the same weeks side by side, in km and kg, with each kind's goal", () => {
    renderWithIntl(
      <WeeklyBlock
        run={{ ok: true, data: run }}
        lift={{ ok: true, data: lifted }}
        runGoal={{ target: 25, projected: null }}
        liftGoal={{ target: 1_000_000 - 1, projected: null }}
        period="month"
      />,
    );
    const runChart = screen.getByTestId("weekly-run");
    expect(runChart).toHaveAttribute("aria-label", "Running: 33.5 km over 3 weeks.");
    expect(runChart.querySelectorAll(".recharts-bar-rectangle")).toHaveLength(2);
    expect(within(runChart).getAllByRole("row").slice(1).map((r) => [...r.children].map((c) => c.textContent))).toEqual([
      ["Week of Sep 28", "12"],
      ["Week of Oct 5", "0"],
      ["Week of Oct 12", "21.5"],
    ]);
    expect(goalLines(runChart)).toEqual(["6 4"]);
    const liftChart = screen.getByTestId("weekly-lift");
    expect(liftChart).toHaveAttribute("aria-label", "Lifting: 17,300 kg over 3 weeks.");
    // A target far above every week is named, not drawn.
    expect(goalLines(liftChart)).toEqual([]);
    const dashes = [...document.querySelectorAll('[data-mark="dash"]')].map((m) => m.textContent);
    expect(dashes).toEqual(["Goal 25 km", "Goal 999,999 kg · outside the chart's values, not drawn"]);
  });

  it("an empty kind says so; a failed one is its error", () => {
    renderWithIntl(<WeeklyBlock run={{ ok: true, data: { ...run, points: [] } }} lift={{ ok: false, status: 502, error: "weeks down" }} runGoal={null} liftGoal={null} period="month" />);
    expect(screen.getByText("No running in this period.")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("weeks down");
  });
});

describe("the e1RM chart's goal", () => {
  it("draws the lift's goal as a dashed line and names it", () => {
    const bench = { id: ALL_RECORDS[0]!.exercise_id, name: ALL_RECORDS[0]!.name };
    renderWithIntl(<E1rmChart lifts={[bench]} lift={bench} records={ALL_RECORDS} query={{ period: "month" }} goal={{ target: 105, projected: "2027-02-01" }} />);
    expect(goalLines(screen.getByTestId("e1rm-chart"))).toEqual(["6 4"]);
    expect(document.querySelector('[data-mark="dash"]')).toHaveTextContent("Goal 105 kg · on this line about Feb 1, 2027");
  });
});
