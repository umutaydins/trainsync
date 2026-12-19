import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ProgramHistoryPage from "@/app/(app)/training/programs/[id]/history/page";
import { ToastProvider } from "@/components/ui/toast";
import { trainingApi } from "@/features/training/api";
import { ProgramChanges } from "@/features/training/components/program-changes";
import { ProgramHistory, versionErrorKey } from "@/features/training/components/program-history";
import { changeLines, reasonParts } from "@/features/training/program-changes";
import type { DiffEntry, ProgramDiff, ProgramVersion, ProgramVersionPage } from "@/features/training/types";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { renderWithIntl } from "./support/intl";
import { program } from "./support/progress-fixtures";
import { BENCH, CURL, exercise } from "./support/training-fixtures";

const locale = vi.hoisted(() => ({ current: "en" as "en" | "tr" }));
const NOT_FOUND = "NEXT_NOT_FOUND";
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace) };
});
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/training/programs/7/history",
  notFound: () => {
    throw new Error(NOT_FOUND);
  },
}));

const fetchMock = vi.fn<typeof fetch>();

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function calls(): string[] {
  return fetchMock.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${String(url)} ${init?.body ?? ""}`.trim());
}

const ROW = exercise(40, { name: "Cable Row" });
const snap = (id: number, sets = 3, rep_min = 8, rep_max = 12) => ({ exercise_id: id, sets, rep_min, rep_max, rest_seconds: 90, start_weight_kg: null, progression: "double" as const });
const day = (name: string, ids: number[]) => ({ name, weekday: 0, start_time: null, exercises: ids.map((id) => snap(id)) });

/** One of each of the sixteen kinds of a diff (ADR 0043), with the words the bot gives them. */
const EVERY_KIND: [DiffEntry, string, string][] = [
  [{ type: "program_renamed", before: "Upper/Lower", after: "Upper/Lower B" }, "Name: Upper/Lower → Upper/Lower B", "Ad: Upper/Lower → Upper/Lower B"],
  [{ type: "goal_changed", before: "hypertrophy", after: "strength" }, "Goal: muscle growth → strength", "Amaç: kas gelişimi → kuvvet"],
  [{ type: "weeks_changed", before: 8, after: 10 }, "Weeks: 8 → 10", "Hafta: 8 → 10"],
  [{ type: "day_added", day_index: 2, day: day("Legs", [BENCH.id, CURL.id]) }, "Day 3: new day, Legs, exercises: 2", "3. gün: yeni gün, Legs, egzersiz: 2"],
  [{ type: "day_removed", day_index: 3, day: day("Arms", [CURL.id]) }, "Day 4: the day goes, Arms", "4. gün: gün kalkıyor, Arms"],
  [{ type: "day_renamed", day_index: 0, before: "Upper", after: "Push" }, "Day 1: Upper → Push", "1. gün: Upper → Push"],
  [{ type: "day_rescheduled", day_index: 1, before: { weekday: 1, start_time: null }, after: { weekday: 2, start_time: "18:00:00" } }, "Day 2: another weekday or start time", "2. gün: haftanın günü ya da başlama saati değişiyor"],
  [{ type: "exercise_added", day_index: 0, position: 3, exercise: snap(CURL.id, 2, 10, 15) }, "Day 1: new: Dumbbell Curl, 2 x 10-15", "1. gün: yeni: Dumbbell Curl, 2 x 10-15"],
  [{ type: "exercise_removed", day_index: 0, position: 4, exercise: snap(ROW.id) }, "Day 1: out: Cable Row", "1. gün: çıkıyor: Cable Row"],
  [{ type: "exercise_swapped", day_index: 1, position: 0, before: snap(BENCH.id), after: snap(ROW.id, 4, 6, 6) }, "Day 2: Bench Press → Cable Row, 4 x 6", "2. gün: Bench Press → Cable Row, 4 x 6"],
  [{ type: "exercises_reordered", day_index: 1, before: [1, 2], after: [2, 1] }, "Day 2: another order of the exercises", "2. gün: egzersizlerin sırası değişiyor"],
  [{ type: "sets_changed", day_index: 0, position: 0, exercise_id: BENCH.id, before: 3, after: 4 }, "Bench Press, day 1: sets 3 → 4", "Bench Press, 1. gün: set 3 → 4"],
  [{ type: "reps_changed", day_index: 0, position: 1, exercise_id: CURL.id, before: { rep_min: 8, rep_max: 12 }, after: { rep_min: 10, rep_max: 10 } }, "Dumbbell Curl, day 1: reps 8-12 → 10", "Dumbbell Curl, 1. gün: tekrar 8-12 → 10"],
  [{ type: "rest_changed", day_index: 0, position: 2, exercise_id: ROW.id, before: 90, after: 120 }, "Cable Row, day 1: rest 90 → 120 s", "Cable Row, 1. gün: dinlenme 90 → 120 sn"],
  [{ type: "weight_changed", day_index: 1, position: 1, exercise_id: BENCH.id, before: 80, after: 82.5 }, "Bench Press, day 2: load 80 kg → 82.5 kg", "Bench Press, 2. gün: yük 80 kg → 82,5 kg"],
  [{ type: "progression_changed", day_index: 1, position: 2, exercise_id: CURL.id, before: "double", after: "none" }, "Dumbbell Curl, day 2: the other kind of progression", "Dumbbell Curl, 2. gün: öteki ilerleme türü"],
];

function diff(changes: DiffEntry[], from = 1, to = 2): ProgramDiff {
  return { program_id: 7, from_version: from, to_version: to, changes, exercises: [BENCH, CURL, ROW] };
}

function version(n: number, changes: Partial<ProgramVersion> = {}): ProgramVersion {
  return { version: n, change_source: "user", created_at: `2026-11-${String(n).padStart(2, "0")}T18:00:00Z`, reason: null, restored_version: null, ...changes };
}

function page(items: ProgramVersion[], current = items[0]?.version ?? 1, next: number | null = null): ProgramVersionPage {
  return { program_id: 7, current_version: current, items, next_before: next };
}

const VERSIONS = [
  version(4, { change_source: "user", restored_version: 2, reason: "back to the old split" }),
  version(3, { change_source: "engine", reason: "deload, stalled_lift" }),
  version(2, { change_source: "llm", reason: "llm_draft" }),
  version(1),
];

beforeEach(() => {
  locale.current = "en";
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce"), addEventListener: () => undefined, removeEventListener: () => undefined }));
});

describe("a diff in words (spec item 3)", () => {
  it.each(EVERY_KIND)("%j", (entry, en, tr) => {
    renderWithIntl(<ProgramChanges diff={diff([entry])} />);
    expect(screen.getByTestId("program-changes")).toHaveTextContent(en);
    cleanup();
    renderWithIntl(<ProgramChanges diff={diff([entry])} />, "tr");
    expect(screen.getByTestId("program-changes")).toHaveTextContent(tr);
  });

  it("puts what changes in one planned exercise on one line, as the bot does", () => {
    const changes: DiffEntry[] = [
      { type: "sets_changed", day_index: 0, position: 0, exercise_id: BENCH.id, before: 3, after: 4 },
      { type: "rest_changed", day_index: 0, position: 0, exercise_id: BENCH.id, before: 90, after: 120 },
      { type: "weight_changed", day_index: 0, position: 0, exercise_id: BENCH.id, before: null, after: 60 },
      { type: "sets_changed", day_index: 1, position: 0, exercise_id: BENCH.id, before: 3, after: 2 },
      { type: "weight_changed", day_index: 1, position: 0, exercise_id: BENCH.id, before: 60, after: null },
    ];
    expect(changeLines(changes).map((l) => (l.kind === "place" ? l.entries.length : 0))).toEqual([3, 2]);
    renderWithIntl(<ProgramChanges diff={diff(changes)} />);
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Bench Press, day 1: sets 3 → 4 · rest 90 → 120 s · load 60 kg",
      "Bench Press, day 2: sets 3 → 2 · no start load",
    ]);
  });

  it("says when a version changed nothing", () => {
    renderWithIntl(<ProgramChanges diff={diff([])} />);
    expect(screen.getByText("No change of the content.")).toBeInTheDocument();
  });
});

describe("a version's reason in words (spec item 7)", () => {
  it.each<[Pick<ProgramVersion, "change_source" | "reason">, ReturnType<typeof reasonParts>]>([
    [{ change_source: "engine", reason: "deload, stalled_lift" }, [{ rule: "deload" }, { rule: "stalled_lift" }]],
    [{ change_source: "engine", reason: "volume_rebalance" }, [{ rule: "volume_rebalance" }]],
    [{ change_source: "engine", reason: "deload, new_rule" }, [{ rule: "deload" }, { text: "new_rule" }]],
    [{ change_source: "llm", reason: "llm_draft" }, [{ rule: "llm_draft" }]],
    [{ change_source: "user", reason: "deload, my own words" }, [{ text: "deload, my own words" }]],
    [{ change_source: "engine", reason: null }, []],
    [{ change_source: "user", reason: "  " }, []],
  ])("%j", (v, parts) => {
    expect(reasonParts(v)).toEqual(parts);
  });

  it.each<[number, string, ReturnType<typeof versionErrorKey>]>([
    [400, "unknown exercise ids: [9]", "cannotRevert"],
    [400, "version has no days", "cannotRevert"],
    [404, "version not found", "notFound"],
    [0, "network error", "backendDown"],
    [504, "gateway", "backendDown"],
    [500, "boom", "failed"],
  ])("%i %s → %s", (status, error, key) => {
    expect(versionErrorKey({ status, error })).toBe(key);
  });
});

function renderHistory(initial = page(VERSIONS), lang: "en" | "tr" = "en") {
  return renderWithIntl(
    <ToastProvider>
      <ProgramHistory program={{ id: 7, name: "Upper/Lower" }} initial={initial} />
    </ToastProvider>,
    lang,
  );
}

const item = (n: number) => document.querySelector(`[data-version="${n}"]`) as HTMLElement;

describe("the version history", () => {
  it("lists each version with who made it and why, newest first", () => {
    renderHistory();
    expect([...document.querySelectorAll("[data-version]")].map((el) => el.getAttribute("data-version"))).toEqual(["4", "3", "2", "1"]);
    expect(item(4)).toHaveTextContent("Now");
    expect(item(4)).toHaveTextContent("You");
    expect(item(4)).toHaveTextContent("Back to version 2");
    expect(within(item(4)).getByTestId("version-reason")).toHaveTextContent("Why: “back to the old split”");
    expect(item(3)).toHaveTextContent("Weekly review");
    expect(within(item(3)).getByTestId("version-reason")).toHaveTextContent("Why: lighter after harder sessions, a lift that stopped moving");
    expect(item(2)).toHaveTextContent("A draft you asked for and approved");
    expect(within(item(2)).getByTestId("version-reason")).toHaveTextContent("Why: changes you asked for");
    expect(item(1)).toHaveTextContent("Created");
    expect(within(item(1)).queryByRole("button", { name: "Show changes" })).toBeNull();
    // Every version but the current one can be brought back. The button's name is its visible text
    // (axe's label-content-name-mismatch: a label that differs from the text hides it from voice control).
    expect(within(item(4)).queryByRole("button", { name: /Go back/ })).toBeNull();
    const back = screen.getAllByRole("button", { name: /Go back to version/ });
    expect(back.map((b) => b.textContent)).toEqual(["Go back to version 3", "Go back to version 2", "Go back to version 1"]);
    expect(back.map((b) => b.getAttribute("aria-label"))).toEqual([null, null, null]);
  });

  it("in Turkish, the rules as words too", () => {
    renderHistory(page(VERSIONS), "tr");
    expect(within(item(3)).getByTestId("version-reason")).toHaveTextContent("Neden: zorlaşan antrenmanlardan sonra daha hafif, ilerlemesi duran bir kaldırış");
    expect(item(3)).toHaveTextContent("Haftalık değerlendirme");
  });

  it("shows a version's changes against the version before it", async () => {
    fetchMock.mockResolvedValue(json(diff([EVERY_KIND[11]![0]], 2, 3)));
    renderHistory();
    fireEvent.click(within(item(3)).getByRole("button", { name: "Show changes" }));
    expect(await within(item(3)).findByText("Bench Press, day 1: sets 3 → 4")).toBeInTheDocument();
    expect(calls()).toEqual(["GET /api/ts/v1/training/programs/7/diff?from=2&to=3"]);
    // Read once: closing and opening again asks nothing.
    fireEvent.click(within(item(3)).getByRole("button", { name: "Hide changes" }));
    fireEvent.click(within(item(3)).getByRole("button", { name: "Show changes" }));
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("goes back to a version only after the confirmation, and lists the new version", async () => {
    fetchMock.mockResolvedValueOnce(json({ ...program(), id: 7, version: 5 }));
    fetchMock.mockResolvedValueOnce(json(page([version(5, { restored_version: 2 }), ...VERSIONS], 5)));
    renderHistory();
    fireEvent.click(screen.getByRole("button", { name: "Go back to version 2" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("Your program becomes what it was in version 2, as a new version; the history keeps everything.");
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Go back to this version" }));
    await waitFor(() => expect(item(5)).toBeTruthy());
    expect(calls()).toEqual([`POST /api/ts/v1/training/programs/7/revert {"version":2}`, "GET /api/ts/v1/training/programs/7/versions"]);
    expect(item(5)).toHaveTextContent("Now");
    expect(item(5)).toHaveTextContent("Back to version 2");
    expect(screen.getByText("Your program is at version 5. Every change is a new version; going back to one is a new version too.")).toBeInTheDocument();
    expect(await screen.findByText("Your program is like version 2 again, as version 5.")).toBeInTheDocument();
  });

  it("a revert that writes nothing says the program is like that version already", async () => {
    fetchMock.mockResolvedValueOnce(json({ ...program(), id: 7, version: 4 }));
    fetchMock.mockResolvedValueOnce(json(page(VERSIONS, 4)));
    renderHistory();
    fireEvent.click(screen.getByRole("button", { name: "Go back to version 2" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Go back to this version" }));
    expect(await screen.findByText("Your program is already like version 2.")).toBeInTheDocument();
    expect(calls()).toEqual([`POST /api/ts/v1/training/programs/7/revert {"version":2}`, "GET /api/ts/v1/training/programs/7/versions"]);
    expect(item(4)).toHaveTextContent("Now");
    expect(document.querySelectorAll("[data-version]")).toHaveLength(4);
  });

  it("a refused revert keeps the sheet open with its words", async () => {
    fetchMock.mockResolvedValueOnce(json({ error: "unknown exercise ids: [40]", detail: "unknown exercise ids: [40]" }, 400));
    renderHistory();
    fireEvent.click(screen.getByRole("button", { name: "Go back to version 1" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Go back to this version" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("This version cannot be brought back: an exercise of it is gone, or it has no days.");
  });

  it("reads older versions by `before`", async () => {
    fetchMock.mockResolvedValueOnce(json(page([version(1)], 2, null)));
    renderHistory(page([version(2, { change_source: "engine", reason: "deload" })], 2, 2));
    fireEvent.click(screen.getByRole("button", { name: "Older versions" }));
    await waitFor(() => expect(item(1)).toBeTruthy());
    expect(calls()).toEqual(["GET /api/ts/v1/training/programs/7/versions?before=2"]);
    expect(screen.queryByRole("button", { name: "Older versions" })).toBeNull();
  });
});

describe("the history route", () => {
  it("reads the program and its versions", async () => {
    vi.spyOn(trainingApi, "program").mockResolvedValue({ ...program(), id: 7, name: "Upper/Lower" });
    vi.spyOn(trainingApi, "versions").mockResolvedValue(page(VERSIONS));
    renderWithIntl(<ToastProvider>{await ProgramHistoryPage({ params: Promise.resolve({ id: "7" }) })}</ToastProvider>);
    expect(trainingApi.program).toHaveBeenCalledWith(7);
    expect(trainingApi.versions).toHaveBeenCalledWith(7);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Version history");
    expect(screen.getByRole("link", { name: "Programs" })).toHaveAttribute("href", "/training/programs");
    expect(document.querySelectorAll("[data-version]")).toHaveLength(4);
  });

  it("is not found for another user's program, or an id that is none", async () => {
    vi.spyOn(trainingApi, "program").mockRejectedValue(new ApiError(404, "program not found"));
    vi.spyOn(trainingApi, "versions").mockRejectedValue(new ApiError(404, "program not found"));
    await expect(ProgramHistoryPage({ params: Promise.resolve({ id: "8" }) })).rejects.toThrow(NOT_FOUND);
    await expect(ProgramHistoryPage({ params: Promise.resolve({ id: "x1" }) })).rejects.toThrow(NOT_FOUND);
  });
});

describe("accessibility (axe)", () => {
  it("the history", async () => {
    const ui = (
      <ToastProvider>
        <ProgramHistory program={{ id: 7, name: "Upper/Lower" }} initial={page(VERSIONS, 4, 1)} />
      </ToastProvider>
    );
    expect(await violations(ui)).toEqual([]);
    cleanup();
    expect(await violations(ui, "tr")).toEqual([]);
  });
});
