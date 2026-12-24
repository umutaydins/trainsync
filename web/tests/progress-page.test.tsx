import { cleanup, screen, within } from "@testing-library/react";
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
import { proposalsApi } from "@/features/proposals/api";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { renderWithIntl } from "./support/intl";
import { ALL_RECORDS, dailyTotals, heatmap, progressSummary, records, samples, series, trend } from "./support/progress-fixtures";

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
  vi.spyOn(progressApi, "series").mockImplementation(async (metric) => series(metric, [1000, 2000]));
  vi.spyOn(progressApi, "heatmap").mockResolvedValue(heatmap());
  vi.spyOn(progressApi, "prs").mockResolvedValue(records(ALL_RECORDS));
  vi.spyOn(progressApi, "goals").mockResolvedValue({ items: [] });
  vi.spyOn(progressApi, "trend").mockResolvedValue(trend());
  vi.spyOn(progressApi, "measurements").mockImplementation(async (kind) => ({ items: samples(kind, [["2026-10-18T07:00:00+02:00", kind === "resting_hr" ? 52 : 18.4]]).items, next_cursor: null }));
  vi.spyOn(progressApi, "dailyTotals").mockResolvedValue(dailyTotals("steps", [["2026-10-18", 8400]]));
  vi.spyOn(proposalsApi, "pending").mockResolvedValue({ items: [], next_before: null, llm_enabled: false });
});

describe("progress route", () => {
  it("puts the Weekly review card at the top, with what waits (P9.21)", async () => {
    vi.mocked(proposalsApi.pending).mockResolvedValue({ items: [{ id: 1 }, { id: 2 }] as never, next_before: null, llm_enabled: false });
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({}) }));
    const card = screen.getByTestId("review-card");
    expect(card).toHaveTextContent("2 proposals wait for you.");
    expect(card.compareDocumentPosition(screen.getByTestId("period-switcher"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("reads every block for the URL's period, kcal by day, the body in the summary's window", async () => {
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({ period: "custom", from: "2026-09-01", to: "2026-09-30", year: "2025" }) }));
    expect(progressApi.summary).toHaveBeenCalledWith("custom", "2026-09-01", "2026-09-30");
    expect(progressApi.series).toHaveBeenCalledWith("distance_m", "custom", "2026-09-01", "2026-09-30");
    // The summary's window (the fixture's 1-19 Oct), not a period worked out by the web.
    expect(progressApi.trend).toHaveBeenCalledWith("2026-10-01", "2026-10-19");
    expect(progressApi.measurements).toHaveBeenCalledWith("body_fat_pct", "2026-10-01", "2026-10-19", undefined);
    expect(progressApi.measurements).toHaveBeenCalledWith("resting_hr", "2026-10-01", "2026-10-19", undefined);
    expect(progressApi.dailyTotals).toHaveBeenCalledWith("steps", "2026-10-01", "2026-10-19");
    expect(progressApi.series).toHaveBeenCalledWith("distance_m", "custom", "2026-09-01", "2026-09-30", "week", "run");
    expect(progressApi.series).toHaveBeenCalledWith("tonnage_kg", "custom", "2026-09-01", "2026-09-30", "week");
    expect(progressApi.series).not.toHaveBeenCalledWith("weight_kg", expect.anything(), expect.anything(), expect.anything(), expect.anything());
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

  it("follows the samples' pages, and stops after ten", async () => {
    const page = (n: number, last: boolean) => ({
      // The newest at 00:30 in Berlin, still 18 Oct in UTC: the card names the user's day.
      items: samples("body_fat_pct", [[n === 0 ? "2026-10-18T22:30:00Z" : `2026-10-${String(19 - n).padStart(2, "0")}T07:00:00+02:00`, 20 - n / 10]]).items,
      next_cursor: last ? null : `c${n + 1}`,
    });
    vi.mocked(progressApi.measurements).mockImplementation(async (kind, _f, _t, cursor) =>
      kind === "resting_hr" ? { items: [], next_cursor: null } : page(cursor ? Number(cursor.slice(1)) : 0, cursor === "c2"),
    );
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({}) }));
    expect(vi.mocked(progressApi.measurements).mock.calls.filter(([kind]) => kind === "body_fat_pct").map(([, , , c]) => c)).toEqual([undefined, "c1", "c2"]);
    // Oldest first: the last of the newest-first pages is the first point, the card shows the newest.
    expect(screen.getByTestId("body-fat-chart")).toHaveAttribute("aria-label", "Body fat: 3 measurements, the last 20%.");
    expect(screen.getByTestId("stat-body-fat")).toHaveTextContent("20");
    expect(screen.getByTestId("stat-body-fat")).toHaveTextContent("on Oct 19");

    vi.mocked(progressApi.measurements).mockClear();
    vi.mocked(progressApi.measurements).mockImplementation(async (kind, _f, _t, cursor) =>
      kind === "resting_hr" ? { items: [], next_cursor: null } : page(cursor ? Number(cursor.slice(1)) : 0, false),
    );
    cleanup();
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({}) }));
    expect(vi.mocked(progressApi.measurements).mock.calls.filter(([kind]) => kind === "body_fat_pct")).toHaveLength(10);
    expect(screen.getByText("Only the newest 10 measurements are shown.")).toBeInTheDocument();
  });

  it("draws each active goal on the chart of its kind", async () => {
    const goal = (id: number, kind: "weight" | "running_km", target: number) => ({
      id, kind, unit: kind === "weight" ? "kg" : "km", target, target_date: null, exercise_id: null, active: true, created_at: "2026-10-01T08:00:00Z", updated_at: "2026-10-01T08:00:00Z",
    });
    vi.mocked(progressApi.goals).mockResolvedValue({ items: [goal(5, "weight", 79), goal(6, "running_km", 25)] });
    vi.spyOn(progressApi, "goalProgress").mockRejectedValue(new ApiError(502, "progress down"));
    vi.mocked(progressApi.series).mockImplementation(async (metric, _p, _f, _t, bucket) => series(metric, [12_000, 21_500], { bucket: bucket ?? "day" }));
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({}) }));
    const dash = (block: string) => [...document.querySelectorAll(`[data-block='${block}'] [data-mark='dash']`)].map((m) => m.textContent);
    expect(dash("body")).toEqual(["Goal 79 kg"]);
    expect(dash("weekly")).toEqual(["Goal 25 km"]);
  });

  it("without the summary the body blocks share its error and read nothing", async () => {
    vi.mocked(progressApi.summary).mockRejectedValue(new ApiError(502, "summary down"));
    renderWithIntl(await ProgressPage({ searchParams: Promise.resolve({}) }));
    expect(progressApi.trend).not.toHaveBeenCalled();
    expect(progressApi.measurements).not.toHaveBeenCalled();
    expect(progressApi.dailyTotals).not.toHaveBeenCalled();
    expect(within(document.querySelector("[data-block='health']") as HTMLElement).getAllByRole("alert")[0]).toHaveTextContent("summary down");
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
    ["weight", <WeightChart key="w" trend={trend()} />],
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
