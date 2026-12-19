import { cleanup, screen } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ProgressPage from "@/app/(app)/progress/page";
import { progressApi } from "@/features/progress/api";
import { BodyBlock, ConsistencyBlock, NutritionBlock } from "@/features/progress/components/habit-blocks";
import { KcalChart } from "@/features/progress/components/kcal-chart";
import { LiftsBlock } from "@/features/progress/components/lifts-block";
import { PeriodSwitcher } from "@/features/progress/components/period-switcher";
import { StrengthBlock } from "@/features/progress/components/strength-block";
import { VolumeChart } from "@/features/progress/components/volume-chart";
import { WeightChart } from "@/features/progress/components/weight-chart";
import { YearHeatmap } from "@/features/progress/components/year-heatmap";
import { EnduranceBlock } from "@/features/progress/components/endurance-block";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { renderWithIntl } from "./support/intl";
import { ALL_RECORDS, heatmap, progressSummary, records, series, weightSeries } from "./support/progress-fixtures";

const locale = vi.hoisted(() => ({ current: "en" as "en" | "tr" }));
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return {
    getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace),
    getTimeZone: async () => "Europe/Berlin",
  };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }), usePathname: () => "/progress" }));

beforeEach(() => {
  locale.current = "en";
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce"), addEventListener: () => undefined, removeEventListener: () => undefined }));
  vi.spyOn(progressApi, "summary").mockResolvedValue(progressSummary());
  vi.spyOn(progressApi, "series").mockImplementation(async (metric) => (metric === "weight_kg" ? weightSeries() : series(metric, [1000, 2000])));
  vi.spyOn(progressApi, "heatmap").mockResolvedValue(heatmap());
  vi.spyOn(progressApi, "prs").mockResolvedValue(records(ALL_RECORDS));
  vi.spyOn(progressApi, "goals").mockResolvedValue({ items: [] });
});

describe("progress route", () => {
  it("reads every block for the URL's period, weight and kcal by day", async () => {
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({ period: "custom", from: "2026-09-01", to: "2026-09-30", year: "2025" }) }));
    expect(progressApi.summary).toHaveBeenCalledWith("custom", "2026-09-01", "2026-09-30");
    expect(progressApi.series).toHaveBeenCalledWith("distance_m", "custom", "2026-09-01", "2026-09-30");
    expect(progressApi.series).toHaveBeenCalledWith("weight_kg", "custom", "2026-09-01", "2026-09-30", "day");
    expect(progressApi.series).toHaveBeenCalledWith("kcal", "custom", "2026-09-01", "2026-09-30", "day");
    expect(progressApi.heatmap).toHaveBeenCalledWith(2025);
    expect(progressApi.prs).toHaveBeenCalledWith("all");
    expect(screen.getByTestId("progress")).toHaveAttribute("data-period", "custom");
  });

  it("reads the active goals, and shows them above the volume", async () => {
    vi.mocked(progressApi.goals).mockResolvedValue({
      items: [{ id: 5, kind: "weight", unit: "kg", target: 75, target_date: null, exercise_id: null, active: true, created_at: "2026-10-01T08:00:00Z", updated_at: "2026-10-01T08:00:00Z" }],
    });
    vi.spyOn(progressApi, "goalProgress").mockResolvedValue({
      goal_id: 5, kind: "weight", unit: "kg", as_of: "2026-10-19", status: "ok", target: 75, target_date: null, start: 80, current: 78,
      progress_pct: 40, rate_per_week: -0.3, projected_value: null, projected_date: null, on_track: null, points: [{ date: "2026-10-19", value: 78 }],
    });
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({}) }));
    expect(progressApi.goals).toHaveBeenCalledWith(true);
    expect(progressApi.goalProgress).toHaveBeenCalledWith(5);
    const block = screen.getByRole("region", { name: "Goals" });
    expect(block).toHaveTextContent("78 kg → 75 kg");
    expect(block.compareDocumentPosition(screen.getByTestId("volume-chart")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("one failing call does not break the page", async () => {
    vi.mocked(progressApi.heatmap).mockRejectedValue(new ApiError(502, "heatmap down"));
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({}) }));
    expect(screen.getByRole("alert")).toHaveTextContent("heatmap down");
    expect(screen.getByTestId("volume-chart")).toBeInTheDocument();
  });

  it("no year, or one still to come, asks for the last 12 months; a past year for that year", async () => {
    await ProgressPage({ searchParams: Promise.resolve({ year: "2099" }) });
    expect(progressApi.heatmap).toHaveBeenLastCalledWith(undefined);
    await ProgressPage({ searchParams: Promise.resolve({}) });
    expect(progressApi.heatmap).toHaveBeenLastCalledWith(undefined);
    await ProgressPage({ searchParams: Promise.resolve({ year: "2025" }) });
    expect(progressApi.heatmap).toHaveBeenLastCalledWith(2025);
  });

});

describe("accessibility (axe)", () => {
  const s = progressSummary();
  it.each<[string, ReactElement]>([
    ["switcher", <PeriodSwitcher key="p" query={{ period: "month" }} today="2026-10-19" />],
    ["endurance", <EnduranceBlock key="e" endurance={s.endurance} period="month" />],
    ["strength", <StrengthBlock key="s" strength={s.strength} period="month" />],
    ["consistency", <ConsistencyBlock key="c" consistency={s.consistency} period="month" />],
    ["nutrition", <NutritionBlock key="n" nutrition={s.nutrition} period="month" />],
    ["body", <BodyBlock key="b" body={s.body} period="month" />],
    ["volume", <VolumeChart key="v" distance={series("distance_m", [1000, 0])} tonnage={series("tonnage_kg", [0, 500])} />],
    ["weight", <WeightChart key="w" series={weightSeries()} />],
    ["kcal", <KcalChart key="k" series={series("kcal", [2000, 2500], { target: 2400 })} />],
    ["heatmap", <YearHeatmap key="h" heatmap={heatmap()} today="2026-10-19" firstYear={2025} query={{ period: "month" }} />],
    [
      "lifts",
      <LiftsBlock key="l" allRecords={{ ok: true, data: records(ALL_RECORDS) }} periodRecords={{ ok: true, data: records(ALL_RECORDS) }} exercises={s.strength.by_exercise} query={{ period: "month" }} />,
    ],
  ])("%s", async (_name, ui) => {
    expect(await violations(ui)).toEqual([]);
    cleanup();
    expect(await violations(ui, "tr")).toEqual([]);
  });
});
