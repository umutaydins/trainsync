import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import WorkoutPage from "@/app/(app)/training/workout/[id]/page";
import { trainingApi } from "@/features/training/api";
import { HistoryList } from "@/features/training/components/history-list";
import { WorkoutScreen } from "@/features/training/components/workout-screen";
import { WorkoutSummaryCard } from "@/features/training/components/workout-summary";
import type { WorkoutDetail, WorkoutSummary } from "@/features/training/types";
import type { MutationResult } from "@/lib/mutate";
import { renderWithIntl } from "./support/intl";
import { BENCH, CURL, idSequence, memoryStore, workout } from "./support/training-fixtures";

const locale = vi.hoisted(() => ({ current: "en" as "en" | "tr" }));
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace) };
});
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/training",
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

function summary(id: number, overrides: Partial<WorkoutSummary> = {}): WorkoutSummary {
  const detail: Partial<WorkoutDetail> = workout({ id, ended_at: "2026-10-18T18:30:00Z", set_count: 5, volume_kg: 1200 });
  delete detail.planned;
  delete detail.sets;
  delete detail.records;
  return { ...(detail as WorkoutSummary), ...overrides };
}

const HEVY: Partial<WorkoutDetail> = {
  source: "hevy",
  planned: [],
  ended_at: null,
  set_count: 4,
  skipped_sets: { untracked: 1, not_projected_type: 3 },
};

beforeEach(() => {
  locale.current = "en";
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("min-width"), addEventListener: () => undefined, removeEventListener: () => undefined }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Hevy workouts in the history (scope item 3, P9.14's A23)", () => {
  it("badges only a workout whose source is hevy, and opens a Hevy workout's detail even without an end", () => {
    renderWithIntl(
      <HistoryList
        initial={{
          items: [summary(1, { source: "hevy", ended_at: null }), summary(2, { source: "app" }), summary(3), summary(4, { source: "app", ended_at: null })],
          next_cursor: null,
        }}
      />,
    );
    const item = (id: number) => document.querySelector<HTMLElement>(`[data-workout-id="${id}"]`)!;
    expect(within(item(1)).getByTestId("hevy-badge")).toHaveTextContent("Imported from Hevy");
    expect(within(item(1)).getByRole("link")).toHaveAttribute("href", "/training/history/1");
    expect(within(item(2)).queryByTestId("hevy-badge")).toBeNull();
    // No `source` in the answer means `app`.
    expect(within(item(3)).queryByTestId("hevy-badge")).toBeNull();
    expect(item(3).dataset.source).toBe("app");
    expect(within(item(4)).getByRole("link")).toHaveAttribute("href", "/training/workout/4");
    expect(screen.getAllByTestId("hevy-badge")).toHaveLength(1);
  });

  it("says a Hevy workout is changed in Hevy and lists the sets not imported by reason", () => {
    renderWithIntl(<WorkoutSummaryCard workout={workout(HEVY)} />);
    const card = screen.getByTestId("workout-summary");
    expect(within(card).getByTestId("hevy-badge")).toBeInTheDocument();
    expect(within(card).getByTestId("hevy-workout-note")).toHaveTextContent(
      "This workout comes from Hevy and is read-only here. Change it in Hevy; the change comes in with the next sync.",
    );
    const skipped = within(card).getByTestId("hevy-skipped");
    expect(skipped).toHaveTextContent("Some sets of this workout were not imported");
    expect([...skipped.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "Timed or distance sets, not stored here3",
      "The exercise is set to not tracked1",
    ]);
  });

  it("gives an app workout neither the badge nor the note", () => {
    renderWithIntl(<WorkoutSummaryCard workout={workout({ ended_at: "2026-10-18T18:30:00Z" })} />);
    expect(screen.queryByTestId("hevy-badge")).toBeNull();
    expect(screen.queryByTestId("hevy-workout-note")).toBeNull();
  });

  it("shows a Hevy workout without skipped sets with the note only", () => {
    renderWithIntl(<WorkoutSummaryCard workout={workout({ ...HEVY, skipped_sets: {} })} />, "tr");
    expect(screen.getByTestId("hevy-workout-note")).toHaveTextContent("Bu antrenman Hevy'den geliyor ve burada salt okunur.");
    expect(screen.queryByTestId("hevy-skipped")).toBeNull();
  });
});

describe("the workout page with a Hevy workout", () => {
  it("renders the summary, never the workout screen, even with no end time", async () => {
    vi.spyOn(trainingApi, "workout").mockResolvedValue(workout({ ...HEVY, planned: [] }));
    vi.spyOn(trainingApi, "exercises").mockResolvedValue({ items: [BENCH, CURL] });
    renderWithIntl(await WorkoutPage({ params: Promise.resolve({ id: "42" }) }));
    expect(screen.getByTestId("workout-summary")).toHaveAttribute("data-source", "hevy");
    expect(screen.queryByTestId("workout-screen")).toBeNull();
    expect(screen.queryByRole("button", { name: /Set done/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add exercise" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Finish workout" })).toBeNull();
  });
});

describe("a 409 managed_by_hevy on the workout screen (R3, P9.14)", () => {
  type Send = (path: string, body: unknown) => Promise<MutationResult<unknown>>;
  const refused = { ok: false as const, status: 409, error: "managed_by_hevy", detail: "managed_by_hevy" };

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse("2026-10-18T17:35:00Z"));
  });
  afterEach(() => vi.useRealTimers());

  function setup(send: Send, finish: () => Promise<MutationResult<WorkoutDetail>>) {
    return renderWithIntl(
      <WorkoutScreen initial={workout()} exercises={[BENCH, CURL]} store={memoryStore()} send={vi.fn(send)} finish={vi.fn(finish)} newId={idSequence()} />,
    );
  }

  async function flush() {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }

  it("says so for a set", async () => {
    setup(() => Promise.resolve(refused), () => Promise.resolve(refused));
    fireEvent.click(screen.getByRole("button", { name: "Set done, Bench Press set 1" }));
    await flush();
    const row = screen.getAllByTestId("set-row")[0]!;
    expect(row).toHaveAttribute("data-status", "error");
    expect(row).toHaveTextContent("This workout comes from Hevy. Change it in Hevy.");
  });

  it("says so for a finish", async () => {
    setup(() => Promise.resolve({ ok: true, status: 201, data: null }), () => Promise.resolve(refused));
    fireEvent.click(screen.getByRole("button", { name: "Finish workout" }));
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("Could not finish the workout");
    expect(screen.getByRole("alert")).toHaveTextContent("This workout comes from Hevy. Change it in Hevy.");
  });

  it("keeps the generic text for another 409", async () => {
    setup(() => Promise.resolve({ ok: false, status: 409, error: "client_id used in another workout" }), () => Promise.resolve(refused));
    fireEvent.click(screen.getByRole("button", { name: "Set done, Bench Press set 1" }));
    await flush();
    expect(screen.getAllByTestId("set-row")[0]).toHaveTextContent("The server did not take this set.");
  });
});
