import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GoalsPage from "@/app/(app)/progress/goals/page";
import { progressApi } from "@/features/progress/api";
import { GoalRow } from "@/features/progress/components/goal-row";
import { GoalsBlock } from "@/features/progress/components/goals-block";
import { GoalsManager } from "@/features/progress/components/goals-manager";
import {
  type Goal,
  type GoalCard,
  type GoalKind,
  type GoalProgress,
  activeTwin,
  goalErrorKey,
  goalState,
  targetError,
} from "@/features/progress/goals";
import { trainingApi } from "@/features/training/api";
import type { Locale } from "@/i18n/config";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { renderWithIntl } from "./support/intl";
import { BENCH, CURL } from "./support/training-fixtures";

const locale = vi.hoisted(() => ({ current: "en" as "en" | "tr" }));
const refresh = vi.hoisted(() => vi.fn());
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace) };
});
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh, replace: vi.fn() }),
  usePathname: () => "/progress/goals",
}));

const fetchMock = vi.fn<typeof fetch>();

function json(body: unknown, status = 200): Response {
  return new Response(body === null ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function calls(): string[] {
  return fetchMock.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${String(url)} ${init?.body ?? ""}`.trim());
}

/** The answer of `GET /v1/goals/{id}/progress`: the bot's test fixture (`test_bot_weekly.py`). */
function progress(kind: GoalKind = "weight", changes: Partial<GoalProgress> = {}): GoalProgress {
  return {
    goal_id: 7,
    kind,
    unit: kind === "body_fat_pct" ? "%" : kind === "running_km" ? "km" : "kg",
    as_of: "2026-12-14",
    status: "ok",
    target: 75,
    target_date: null,
    start: 83.31,
    current: 79.42,
    progress_pct: 46.8,
    rate_per_week: -0.3,
    projected_value: null,
    projected_date: null,
    on_track: null,
    points: [{ date: "2026-12-14", value: 79.42 }],
    ...changes,
  };
}

const BENCH_WAY = { start: 88, current: 92.5, target: 100, progress_pct: 37.5 };
const RUNNING_WAY = { start: 20.02, current: 24.3, target: 30, progress_pct: 42.9 };

function goal(id: number, kind: GoalKind = "weight", changes: Partial<Goal> = {}): Goal {
  return {
    id,
    kind,
    unit: kind === "body_fat_pct" ? "%" : kind === "running_km" ? "km" : "kg",
    target: 75,
    target_date: null,
    exercise_id: kind === "e1rm" ? BENCH.id : null,
    active: true,
    created_at: "2026-11-01T08:00:00Z",
    updated_at: "2026-11-01T08:00:00Z",
    ...changes,
  };
}

function card(g: Goal, p: GoalProgress | null = progress(g.kind, { goal_id: g.id, target: g.target })): GoalCard {
  return { goal: g, progress: p === null ? null : { ok: true, data: p }, exercise: g.kind === "e1rm" ? "Bench Press" : null };
}

beforeEach(() => {
  locale.current = "en";
  refresh.mockClear();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce"), addEventListener: () => undefined, removeEventListener: () => undefined }));
});

describe("goalState: the bot's rule for a goal's line (chat/weekly.py, P9.9)", () => {
  it.each<[string, GoalProgress, ReturnType<typeof goalState>]>([
    ["the scale", progress(), { state: "part", percent: 46 }],
    ["a lift", progress("e1rm", BENCH_WAY), { state: "part", percent: 37 }],
    ["running", progress("running_km", RUNNING_WAY), { state: "part", percent: 42 }],
    ["reached", progress("weight", { status: "achieved", current: 74.9, progress_pct: 101.2 }), { state: "reached" }],
    ["100.0 by rounding, not reached", progress("weight", { current: 75, progress_pct: 100 }), { state: "part", percent: 99 }],
    ["at the start", progress("weight", { progress_pct: 0 }), { state: "part", percent: 0 }],
    ["behind the start", progress("weight", { progress_pct: -0.1 }), { state: "plain" }],
    ["without a start", progress("weight", { status: "insufficient_data", start: null, progress_pct: null }), { state: "plain" }],
  ])("%s", (_name, p, expected) => {
    expect(goalState(p)).toEqual(expected);
  });

  // A target below the start of a lift, volume or running goal: never a bar, never "reached".
  it.each<GoalKind>(["e1rm", "weekly_volume", "running_km"])("less than before is no way to a goal of more: %s", (kind) => {
    const below = { start: 30, target: 25 };
    expect(goalState(progress(kind, { ...below, status: "achieved", current: 5, progress_pct: 500 }))).toEqual({ state: "plain" });
    expect(goalState(progress(kind, { ...below, current: 28, progress_pct: 40 }))).toEqual({ state: "plain" });
    expect(goalState(progress(kind, { start: 25, target: 25, status: "achieved", current: 26, progress_pct: null }))).toEqual({ state: "reached" });
  });

  // Set before the first value: reached from its target on, whatever the API's status says.
  it.each<GoalKind>(["e1rm", "weekly_volume", "running_km"])("a goal of more without a start: %s", (kind) => {
    const of = (current: number, status: GoalProgress["status"]) =>
      goalState(progress(kind, { start: null, progress_pct: null, target: 100, current, status }));
    expect(of(116.67, "ok")).toEqual({ state: "reached" });
    expect(of(116.67, "insufficient_data")).toEqual({ state: "reached" });
    expect(of(100, "achieved")).toEqual({ state: "reached" });
    expect(of(100, "ok")).toEqual({ state: "reached" });
    expect(of(99.4, "ok")).toEqual({ state: "plain" });
    expect(of(99.4, "achieved")).toEqual({ state: "plain" });
  });

  it.each<GoalKind>(["weight", "body_fat_pct"])("a goal that can go down is not reached above its target: %s", (kind) => {
    expect(goalState(progress(kind, { start: null, progress_pct: null, status: "ok", current: 79.5, target: 75 }))).toEqual({ state: "plain" });
  });

  it.each<[string, GoalProgress]>([
    ["carried forward", progress("weight", { points: [] })],
    ["no value", progress("weight", { status: "insufficient_data", current: null })],
    ["reached long ago", progress("weight", { points: [], status: "achieved", current: 74 })],
  ])("a goal without a value of the last weeks has none: %s", (_name, p) => {
    expect(goalState(p)).toEqual({ state: "none" });
  });
});

describe("the form's checks", () => {
  it.each<[GoalKind, string, ReturnType<typeof targetError>]>([
    ["weight", "", "missing"],
    ["weight", "  ", "missing"],
    ["weight", "75", null],
    ["weight", "74,5", null],
    ["weight", "499.99", null],
    ["weight", "500", "range"],
    ["weight", "0", "range"],
    ["weight", "-3", "range"],
    ["weight", "75.125", "range"],
    ["weight", "1e2", "range"],
    ["body_fat_pct", "99.9", null],
    ["body_fat_pct", "100", "range"],
    ["e1rm", "999", null],
    ["e1rm", "1000", "range"],
    ["weekly_volume", "999999", null],
    ["weekly_volume", "1000000", "range"],
    ["running_km", "999.5", null],
    ["running_km", "1000", "range"],
  ])("%s %j → %s", (kind, raw, expected) => {
    expect(targetError(kind, raw)).toBe(expected);
  });

  it("one active goal per kind, and per lift for e1RM", () => {
    const goals = [goal(1, "weight"), goal(2, "e1rm", { exercise_id: BENCH.id }), goal(3, "running_km", { active: false })];
    expect(activeTwin(goals, "weight", null)?.id).toBe(1);
    expect(activeTwin(goals, "e1rm", BENCH.id)?.id).toBe(2);
    expect(activeTwin(goals, "e1rm", CURL.id)).toBeUndefined();
    expect(activeTwin(goals, "running_km", null)).toBeUndefined();
    expect(activeTwin(goals, "weight", null, 1)).toBeUndefined();
  });

  it.each<[number, string, ReturnType<typeof goalErrorKey>]>([
    [409, "an active goal of this kind exists", "activeExists"],
    [400, "exercise not found", "exerciseNotFound"],
    [404, "goal not found", "notFound"],
    [0, "network error", "backendDown"],
    [502, "The trainsync backend is not answering", "backendDown"],
    [504, "gateway", "backendDown"],
    [422, "invalid request parameters", "failed"],
  ])("%i %s → %s", (status, error, key) => {
    expect(goalErrorKey({ status, error })).toBe(key);
  });
});

function renderRow(c: GoalCard, lang: Locale = "en") {
  return renderWithIntl(
    <ul>
      <GoalRow card={c} />
    </ul>,
    lang,
  );
}

describe("a goal's row", () => {
  it("on the way: the API's numbers, a bar at the floored share, the projection and the date", () => {
    const g = goal(7, "weight", { target_date: "2027-03-31" });
    renderRow(card(g, progress("weight", { projected_date: "2027-03-03" })));
    expect(screen.getByRole("heading", { name: "Scale trend" })).toBeInTheDocument();
    expect(screen.getByText("79.42 kg → 75 kg")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Scale trend: share of the way" });
    expect(bar).toHaveAttribute("aria-valuenow", "46");
    expect(bar).toHaveAttribute("data-state", "part");
    expect(screen.getByText("46% of the way")).toBeInTheDocument();
    expect(screen.getByTestId("goal-projection")).toHaveTextContent("On this line about Mar 3, 2027");
    expect(screen.getByText("Target date Mar 31, 2027")).toBeInTheDocument();
  });

  it("in Turkish, with the share of fat as the bot writes it", () => {
    const g = goal(7, "body_fat_pct", { target: 15 });
    renderRow(card(g, progress("body_fat_pct", { current: 18.5, target: 15 })), "tr");
    expect(screen.getByRole("heading", { name: "Yağ oranı eğilimi" })).toBeInTheDocument();
    expect(screen.getByText("%18,5 → %15")).toBeInTheDocument();
    expect(screen.getByText("yolun %46 kadarı")).toBeInTheDocument();
  });

  it("a lift goal below its start: no bar, no reached, no projection", () => {
    const g = goal(7, "e1rm", { target: 25 });
    renderRow(card(g, progress("e1rm", { start: 30, target: 25, status: "achieved", current: 5, progress_pct: 500, projected_date: "2027-01-10" })));
    expect(screen.getByRole("heading", { name: "Bench Press, estimated 1RM" })).toBeInTheDocument();
    expect(screen.getByText("5 kg → 25 kg")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.queryByText(/reached/)).toBeNull();
    expect(screen.queryByTestId("goal-projection")).toBeNull();
  });

  it("reached: a full bar and the words, no projection", () => {
    const g = goal(7, "running_km", { target: 100 });
    renderRow(card(g, progress("running_km", { start: null, progress_pct: null, target: 100, current: 116.67, status: "ok", projected_date: "2027-01-10" })));
    expect(screen.getByText("116.67 km, goal of 100 km reached")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar");
    expect(bar).toHaveAttribute("aria-valuenow", "100");
    expect(bar).toHaveAttribute("data-state", "reached");
    expect(screen.queryByTestId("goal-projection")).toBeNull();
  });

  it("weekly volume in whole kilograms", () => {
    const g = goal(7, "weekly_volume", { target: 25_000 });
    renderRow(card(g, progress("weekly_volume", { current: 21_480, target: 25_000 })));
    expect(screen.getByText("21,480 kg → 25,000 kg")).toBeInTheDocument();
  });

  it("a value carried forward: no value of the window, no bar", () => {
    const g = goal(7, "weight");
    renderRow(card(g, progress("weight", { points: [], status: "achieved", current: 74, projected_date: "2027-01-10" })));
    expect(screen.getByTestId("goal-none")).toHaveTextContent("No value in the last 28 days. Target 75 kg");
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.queryByText(/74/)).toBeNull();
    expect(screen.queryByTestId("goal-projection")).toBeNull();
  });

  it("a weekly kind without a value names its 8 weeks", () => {
    const g = goal(7, "running_km", { target: 30 });
    renderRow(card(g, progress("running_km", { points: [], current: null, status: "insufficient_data" })), "tr");
    expect(screen.getByTestId("goal-none")).toHaveTextContent("Son 8 haftada değer yok.");
  });

  it("not enough values for a line says so", () => {
    renderRow(card(goal(7), progress("weight", { status: "insufficient_data", start: null, progress_pct: null })));
    expect(screen.getByText("Not enough values yet for a line.")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("an ended goal shows its target, and a failed progress its error", () => {
    renderRow(card(goal(7, "weight", { active: false }), null));
    expect(screen.getByText("Ended")).toBeInTheDocument();
    expect(screen.getByText("Target 75 kg")).toBeInTheDocument();
    cleanup();
    renderRow({ goal: goal(8), progress: { ok: false, status: 502, error: "down" }, exercise: null });
    expect(screen.getByText("Could not load this goal's progress.")).toBeInTheDocument();
  });
});

describe("the goals block on /progress", () => {
  it("without an active goal: a link to set one", () => {
    renderWithIntl(<GoalsBlock goals={{ ok: true, data: [card(goal(3, "weight", { active: false }), null)] }} period="month" />);
    expect(screen.getByTestId("goals-empty")).toHaveTextContent("No active goal yet.");
    expect(screen.getByRole("link", { name: "Set a goal" })).toHaveAttribute("href", "/progress/goals");
  });

  it("with goals: each active one and the link to all of them", () => {
    renderWithIntl(<GoalsBlock goals={{ ok: true, data: [card(goal(1)), card(goal(2, "e1rm", { target: 100 }), progress("e1rm", { ...BENCH_WAY, goal_id: 2 }))] }} period="month" />);
    expect(screen.getAllByTestId("goal")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "All goals" })).toHaveAttribute("href", "/progress/goals");
    expect(screen.getByText("92.5 kg → 100 kg")).toBeInTheDocument();
  });

  it("a failed list is the block's error", () => {
    renderWithIntl(<GoalsBlock goals={{ ok: false, status: 502, error: "goals down" }} period="month" />);
    expect(screen.getByRole("alert")).toHaveTextContent("goals down");
  });
});

function renderManager(cards: GoalCard[], exercises = [BENCH, CURL]) {
  return renderWithIntl(<GoalsManager cards={cards} exercises={exercises} />);
}

async function openNew() {
  fireEvent.click(screen.getByRole("button", { name: "New goal" }));
  return screen.findByRole("dialog");
}

describe("the goals page: make, change, end, delete", () => {
  it("makes a weight goal with a date, and reads the page again", async () => {
    fetchMock.mockResolvedValue(json(goal(9), 201));
    renderManager([]);
    const dialog = await openNew();
    fireEvent.change(within(dialog).getByLabelText("Target (kg)"), { target: { value: "74,5" } });
    fireEvent.change(within(dialog).getByLabelText("Target date (optional)"), { target: { value: "2027-04-01" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Set goal" }));
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
    expect(calls()).toEqual([
      `POST /api/ts/v1/goals {"kind":"weight","target":74.5,"target_date":"2027-04-01","exercise_id":null}`,
    ]);
  });

  it("a lift goal needs a lift, and sends its id", async () => {
    fetchMock.mockResolvedValue(json(goal(9, "e1rm"), 201));
    renderManager([]);
    const dialog = await openNew();
    fireEvent.change(within(dialog).getByLabelText("Kind"), { target: { value: "e1rm" } });
    fireEvent.change(within(dialog).getByLabelText("Target (kg)"), { target: { value: "120" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Set goal" }));
    expect(await within(dialog).findByText("Pick a lift first.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Pick a lift" }));
    fireEvent.click(within(dialog).getByRole("button", { name: /Dumbbell Curl/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Set goal" }));
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
    expect(calls()).toEqual([`POST /api/ts/v1/goals {"kind":"e1rm","target":120,"target_date":null,"exercise_id":${CURL.id}}`]);
  });

  it("refuses a target out of the kind's bounds before it sends", async () => {
    renderManager([]);
    const dialog = await openNew();
    fireEvent.change(within(dialog).getByLabelText("Kind"), { target: { value: "body_fat_pct" } });
    fireEvent.change(within(dialog).getByLabelText("Target (%)"), { target: { value: "100" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Set goal" }));
    expect(await within(dialog).findByText("Enter a number above 0 and below 100%, with two decimals at most.")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Target (%)"), { target: { value: "" } });
    expect(within(dialog).getByText("Enter a target.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("says that an active goal of the kind exists before it sends", async () => {
    renderManager([card(goal(1, "weight"))]);
    const dialog = await openNew();
    expect(within(dialog).getByRole("alert")).toHaveTextContent("You have an active goal of this kind already. End it first.");
    expect(within(dialog).getByRole("button", { name: "Set goal" })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Kind"), { target: { value: "running_km" } });
    expect(within(dialog).queryByRole("alert")).toBeNull();
  });

  it("gives the API's refusal in words", async () => {
    fetchMock.mockResolvedValue(json({ error: "an active goal of this kind exists", detail: "an active goal of this kind exists" }, 409));
    renderManager([]);
    const dialog = await openNew();
    fireEvent.change(within(dialog).getByLabelText("Target (kg)"), { target: { value: "75" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Set goal" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("You have an active goal of this kind already. End it first.");
    expect(refresh).not.toHaveBeenCalled();
  });

  it("changes a goal's target and clears its date", async () => {
    fetchMock.mockResolvedValue(json(goal(4)));
    renderManager([card(goal(4, "weight", { target: 75, target_date: "2027-01-01" }))]);
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByLabelText("Kind")).toBeNull();
    expect(within(dialog).getByLabelText("Target (kg)")).toHaveValue("75");
    fireEvent.change(within(dialog).getByLabelText("Target (kg)"), { target: { value: "73" } });
    fireEvent.change(within(dialog).getByLabelText("Target date (optional)"), { target: { value: "" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
    expect(calls()).toEqual([`PATCH /api/ts/v1/goals/4 {"target":73,"target_date":null}`]);
  });

  it("ends a goal", async () => {
    fetchMock.mockResolvedValue(json(goal(4, "weight", { active: false })));
    renderManager([card(goal(4))]);
    fireEvent.click(screen.getByRole("button", { name: "End" }));
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
    expect(calls()).toEqual([`PATCH /api/ts/v1/goals/4 {"active":false}`]);
  });

  it("deletes a goal only after the confirmation", async () => {
    fetchMock.mockResolvedValue(json(null, 204));
    renderManager([card(goal(4, "weight", { active: false }), null)]);
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    expect(screen.queryByRole("button", { name: "End" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog");
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
    expect(calls()).toEqual(["DELETE /api/ts/v1/goals/4"]);
  });

  it("a delete the API refuses stays open with its words", async () => {
    fetchMock.mockResolvedValue(json({ error: "goal not found", detail: "goal not found" }, 404));
    renderManager([card(goal(4))]);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("This goal is not there any more. Reload the page.");
    expect(refresh).not.toHaveBeenCalled();
  });
});

describe("the goals route", () => {
  it("reads every goal, the progress of the active ones only, and the lifts' names", async () => {
    vi.spyOn(progressApi, "goals").mockResolvedValue({ items: [goal(2, "e1rm", { target: 100 }), goal(1, "weight", { active: false }), goal(3, "running_km", { target: 30 })] });
    const progressOf = vi.spyOn(progressApi, "goalProgress").mockImplementation(async (id) =>
      id === 2 ? progress("e1rm", { ...BENCH_WAY, goal_id: 2 }) : progress("running_km", { ...RUNNING_WAY, goal_id: 3 }),
    );
    vi.spyOn(trainingApi, "exercises").mockResolvedValue({ items: [BENCH, CURL] });
    renderWithIntl(await GoalsPage());
    expect(progressApi.goals).toHaveBeenCalledWith(undefined);
    expect(progressOf.mock.calls.map(([id]) => id).sort()).toEqual([2, 3]);
    const rows = screen.getAllByTestId("goal");
    expect(rows.map((r) => r.getAttribute("data-goal-id"))).toEqual(["2", "3", "1"]);
    expect(within(rows[0]!).getByText("Bench Press, estimated 1RM")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("24.3 km → 30 km")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Progress" })).toHaveAttribute("href", "/progress");
  });

  it("one failing progress is that goal's error; a failing list is the page's", async () => {
    vi.spyOn(progressApi, "goals").mockResolvedValue({ items: [goal(1), goal(3, "running_km", { target: 30 })] });
    vi.spyOn(progressApi, "goalProgress").mockImplementation(async (id) => {
      if (id === 1) throw new ApiError(502, "down");
      return progress("running_km", { ...RUNNING_WAY, goal_id: 3 });
    });
    vi.spyOn(trainingApi, "exercises").mockResolvedValue({ items: [BENCH] });
    renderWithIntl(await GoalsPage());
    expect(screen.getByText("Could not load this goal's progress.")).toBeInTheDocument();
    expect(screen.getByText("24.3 km → 30 km")).toBeInTheDocument();
    cleanup();
    vi.mocked(progressApi.goals).mockRejectedValue(new ApiError(502, "goals down"));
    renderWithIntl(await GoalsPage());
    expect(screen.getByRole("alert")).toHaveTextContent("goals down");
  });
});

describe("accessibility (axe)", () => {
  const cards = [card(goal(1)), card(goal(2, "e1rm", { target: 100 }), progress("e1rm", BENCH_WAY)), card(goal(3, "running_km", { active: false }), null)];
  it.each<[string, ReactElement]>([
    ["block", <GoalsBlock key="b" goals={{ ok: true, data: cards }} period="month" />],
    ["manager", <GoalsManager key="m" cards={cards} exercises={[BENCH]} />],
  ])("%s", async (_name, ui) => {
    expect(await violations(ui)).toEqual([]);
    cleanup();
    expect(await violations(ui, "tr")).toEqual([]);
  });
});
