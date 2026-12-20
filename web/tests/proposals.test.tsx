import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ProposalsPage from "@/app/(app)/proposals/page";
import { ToastProvider } from "@/components/ui/toast";
import { nutritionApi } from "@/features/nutrition/api";
import { proposalsApi } from "@/features/proposals/api";
import { settingsApi } from "@/features/settings/api";
import { Inbox } from "@/features/proposals/components/inbox";
import { ReviewCard } from "@/features/proposals/components/review-card";
import { proposalErrorKey } from "@/features/proposals/errors";
import { approveBody, choices } from "@/features/proposals/selection";
import type { Proposal, ProposalPage } from "@/features/proposals/types";
import { ProgramBuilder } from "@/features/training/components/program-builder";
import type { Locale } from "@/i18n/config";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { MESSAGES, renderWithIntl } from "./support/intl";

const locale = vi.hoisted(() => ({ current: "en" as Locale }));
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace) };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }), usePathname: () => "/proposals" }));

const fetchMock = vi.fn<typeof fetch>();

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

/** The BFF's answer for a refused request: `{error, detail}` with the API's detail. */
function refused(detail: string, status: number): Response {
  return json({ error: detail, detail }, status);
}

function writes(): { call: string; body: unknown }[] {
  return fetchMock.mock.calls
    .filter(([, init]) => init?.method && init.method !== "GET")
    .map(([url, init]) => ({ call: `${init?.method} ${String(url)}`, body: init?.body ? JSON.parse(String(init.body)) : null }));
}

const CURL = { id: 31, name: "Biceps Curl", slug: "biceps-curl", primary_muscle: "biceps", secondary_muscles: [], movement_pattern: "isolation", equipment: "dumbbell", is_custom: false } as const;
const PUSHDOWN = { ...CURL, id: 32, name: "Triceps Pushdown", slug: "triceps-pushdown", primary_muscle: "triceps", equipment: "cable" } as const;
const RAISE = { ...CURL, id: 33, name: "Calf Raise", slug: "calf-raise", primary_muscle: "calves", equipment: "machine" } as const;
const SQUAT = { ...CURL, id: 20, name: "Back Squat", slug: "back-squat", primary_muscle: "quads", movement_pattern: "squat", equipment: "barbell" } as const;

function sets(index: number, exercise: number, position: number, reason: number): Proposal["changes"][number] {
  return { index, reason, applied: false, minor: false, change: { type: "sets_changed", day_index: 0, position, exercise_id: exercise, before: 2, after: 3 } };
}

/** The e2e's proposal: three accessories of three muscles at two sets each, one set more each. */
function rebalance(overrides: Partial<Proposal> = {}): Proposal {
  return {
    id: 12,
    kind: "program",
    source: "rules",
    status: "pending",
    review_date: "2026-12-13",
    created_at: "2026-12-13T17:37:05Z",
    stale: false,
    program_id: 3,
    base_version: 1,
    exercises: [CURL, PUSHDOWN, RAISE],
    reasons: [
      { rule: "volume_rebalance", atomic: false, muscle: "biceps", weekly_sets: 2, bound: 6 },
      { rule: "volume_rebalance", atomic: false, muscle: "triceps", weekly_sets: 2, bound: 6 },
      { rule: "volume_rebalance", atomic: false, muscle: "calves", weekly_sets: 2, bound: 6 },
    ],
    changes: [sets(0, 31, 0, 0), sets(1, 32, 1, 1), sets(2, 33, 2, 2)],
    ...overrides,
  } as Proposal;
}

/** A stalled lift with an atomic pair: a higher rep range and the weight that goes with it. */
function stalled(overrides: Partial<Proposal> = {}): Proposal {
  return {
    ...rebalance(),
    id: 14,
    exercises: [SQUAT],
    reasons: [{ rule: "stalled_lift", atomic: true, exercise_id: 20, weight_kg: 100, reps: [[5, 5, 5], [5, 5, 4]], action: "reps", to_kg: 87.5 }],
    changes: [
      { index: 0, reason: 0, applied: false, minor: false, change: { type: "reps_changed", day_index: 1, position: 0, exercise_id: 20, before: { rep_min: 5, rep_max: 5 }, after: { rep_min: 8, rep_max: 8 } } },
      { index: 1, reason: 0, applied: false, minor: false, change: { type: "weight_changed", day_index: 1, position: 0, exercise_id: 20, before: 60, after: 87.5 } },
    ],
    ...overrides,
  } as Proposal;
}

function page(items: Proposal[], next: number | null = null, llm = false): ProposalPage {
  return { items, next_before: next, llm_enabled: llm };
}

function renderInbox(pending: Proposal[], decided: Proposal[] = [], next: number | null = null, lang: Locale = "en") {
  return renderWithIntl(
    <ToastProvider>
      <Inbox pending={page(pending)} page={page([...pending, ...decided], next)} />
    </ToastProvider>,
    lang,
  );
}

function card(id: number): HTMLElement {
  return document.querySelector(`[data-proposal-id="${id}"]`) as HTMLElement;
}

beforeEach(() => {
  locale.current = "en";
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  vi.spyOn(nutritionApi, "profile").mockRejectedValue(new ApiError(404, "profile not set"));
  vi.spyOn(settingsApi, "settings").mockRejectedValue(new ApiError(502, "down"));
});

describe("proposals inbox: what a card says (spec item 4, the bot's words)", () => {
  it("lists what waits first, then what was decided, each with its state", () => {
    const approved = rebalance({ id: 9, status: "approved", applied_version: 2, decided_at: "2026-12-07T09:00:00Z", review_date: "2026-12-06", changes: rebalance().changes.map((c) => ({ ...c, applied: c.index !== 1 })) });
    const rejected = rebalance({ id: 8, status: "rejected", note: "Not this week", decided_at: "2026-11-30T09:00:00Z" });
    const expired = rebalance({ id: 7, status: "expired" });
    const applied = rebalance({ id: 6, status: "applied", applied_version: 1 });
    renderInbox([rebalance()], [approved, rejected, expired, applied]);
    const waiting = screen.getByRole("region", { name: "Waiting for you" });
    const decided = screen.getByRole("region", { name: "Decided" });
    expect(within(waiting).getAllByTestId("proposal").map((c) => c.dataset.proposalId)).toEqual(["12"]);
    expect(within(decided).getAllByTestId("proposal").map((c) => c.dataset.proposalId)).toEqual(["9", "8", "7", "6"]);
    expect(card(12)).toHaveTextContent("Waits for you");
    expect(within(card(12)).getByRole("heading")).toHaveTextContent("Your program: weekly review of December 13, 2026");
    expect(card(9)).toHaveTextContent("Approved");
    expect(card(8)).toHaveTextContent("Rejected");
    expect(card(8)).toHaveTextContent("Your note: Not this week");
    expect(card(7)).toHaveTextContent("Expired; nothing was changed");
    expect(card(6)).toHaveTextContent("Applied by itself: small changes");
    // An approved subset marks what it left out, and links the version it made.
    expect(within(card(9)).getAllByRole("listitem").map((li) => li.textContent?.includes("left out"))).toEqual([false, true, false]);
    expect(within(card(9)).getByRole("link", { name: "Version 2" })).toHaveAttribute("href", "/training/programs/3/history");
    expect(within(card(6)).getByRole("link", { name: "Version 1" })).toHaveAttribute("href", "/training/programs/3/history");
    expect(within(card(8)).queryByRole("link")).toBeNull();
    // Only an open proposal can be decided.
    for (const id of [9, 8, 7, 6]) expect(within(card(id)).queryByRole("button")).toBeNull();
  });

  it("writes one sentence for reasons that share it, what each rule saw and a line per change", () => {
    renderInbox([rebalance()]);
    const reasons = within(card(12)).getAllByTestId("proposal-reason");
    expect(reasons).toHaveLength(1);
    expect(reasons[0]).toHaveTextContent("Under the 6 planned sets a week that the app plans for a muscle at least. One set more:");
    expect(within(card(12)).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)).toEqual([
      "Biceps Curl, day 1: sets 2 → 3 (Biceps: 2 sets a week)",
      "Triceps Pushdown, day 1: sets 2 → 3 (Triceps: 2 sets a week)",
      "Calf Raise, day 1: sets 2 → 3 (Calves: 2 sets a week)",
    ]);
  });

  it("says a load from the weight last lifted, as the bot does, and the Turkish words", () => {
    renderInbox([stalled()], [], null, "tr");
    expect(card(14)).toHaveTextContent(
      "En ağır yükü aynı olan üç tam antrenmanda ne bu yükle bir sette yapılan en çok tekrar ne de planlanan setlerin toplam tekrarı arttı. Daha yüksek bir tekrar aralığı yeni bir yol açar:",
    );
    expect(card(14)).toHaveTextContent("Bu değişiklikler birlikte gelir: ya hepsi ya hiçbiri.");
    expect(card(14)).toHaveTextContent("Back Squat, 2. gün: tekrar 5 → 8 (en çok 100 kg: 5, 5, 5 · 5, 5, 4)");
    // 100 kg lifted, not the stored start weight of 60 kg.
    expect(card(14)).toHaveTextContent("Back Squat, 2. gün: yük 100 kg → 87,5 kg");
    expect(within(card(14)).getByRole("heading")).toHaveTextContent("Programın: 13 Aralık 2026 haftalık değerlendirmesi");
  });

  it("a stale proposal can only be rejected, and says why", () => {
    renderInbox([rebalance({ stale: true }), stalled({ id: 15, kind: "nutrition", stale: true, exercises: [], reasons: [], changes: [] })]);
    expect(within(card(12)).getByTestId("proposal-stale")).toHaveTextContent("Out of date: your program has changed since. It can only be rejected.");
    expect(within(card(15)).getByTestId("proposal-stale")).toHaveTextContent("Out of date: what it was worked out from has changed, or it is more than a week old. It can only be rejected.");
    expect(within(card(12)).queryAllByRole("checkbox")).toHaveLength(0);
    expect(within(card(12)).getAllByRole("button").map((b) => b.textContent)).toEqual(["Reject"]);
  });

  it("says nothing of why none waits", () => {
    renderInbox([]);
    expect(screen.getByTestId("proposals-none-waiting")).toHaveTextContent(/^Nothing waits for you\.$/);
    expect(screen.getByRole("link", { name: "Weekly review settings" })).toHaveAttribute("href", "/me/coach#coach-review");
  });

  it.each(["en", "tr"] as const)("is axe-clean (%s)", async (lang) => {
    const ui = (
      <ToastProvider>
        <Inbox pending={page([rebalance(), stalled()])} page={page([rebalance(), stalled(), rebalance({ id: 9, status: "approved", applied_version: 2 })])} />
      </ToastProvider>
    );
    expect(await violations(ui, lang)).toEqual([]);
  });
});

describe("proposals inbox: approve all, some or reject (ADR 0045)", () => {
  it("approves the chosen changes as one request and moves the card to the decided ones", async () => {
    const answer = rebalance({ status: "approved", applied_version: 2, changes: rebalance().changes.map((c) => ({ ...c, applied: c.index !== 1 })) });
    fetchMock.mockResolvedValueOnce(json(answer));
    renderInbox([rebalance()]);
    const selected = within(card(12)).getByRole("button", { name: "Approve selected (0)" });
    expect(selected).toBeDisabled();
    const boxes = within(card(12)).getAllByRole("checkbox");
    await userEvent.click(boxes[2]!);
    await userEvent.click(boxes[0]!);
    await userEvent.click(within(card(12)).getByRole("button", { name: "Approve selected (2)" }));
    expect(writes()).toEqual([{ call: "POST /api/ts/v1/proposals/12/approve", body: { changes: [0, 2] } }]);
    expect(within(screen.getByRole("region", { name: "Waiting for you" })).queryByTestId("proposal")).toBeNull();
    const decided = within(screen.getByRole("region", { name: "Decided" })).getByTestId("proposal");
    expect(decided).toHaveTextContent("Approved");
    expect(within(decided).getByRole("link", { name: "Version 2" })).toHaveAttribute("href", "/training/programs/3/history");
  });

  it("approves all with an empty body", async () => {
    fetchMock.mockResolvedValueOnce(json(rebalance({ status: "approved", applied_version: 2 })));
    renderInbox([rebalance()]);
    await userEvent.click(within(card(12)).getByRole("button", { name: "Approve all" }));
    expect(writes()).toEqual([{ call: "POST /api/ts/v1/proposals/12/approve", body: {} }]);
  });

  it("an atomic reason is one choice for all of its changes", async () => {
    fetchMock.mockResolvedValueOnce(json(stalled({ status: "approved", applied_version: 2 })));
    renderInbox([stalled()]);
    const boxes = within(card(14)).getAllByRole("checkbox");
    expect(boxes).toHaveLength(1);
    await userEvent.click(boxes[0]!);
    await userEvent.click(within(card(14)).getByRole("button", { name: "Approve selected (2)" }));
    expect(writes()).toEqual([{ call: "POST /api/ts/v1/proposals/14/approve", body: { changes: [0, 1] } }]);
  });

  it("rejects with the note written, or with an empty body", async () => {
    fetchMock.mockResolvedValueOnce(json(rebalance({ status: "rejected", note: "Busy week" }))).mockResolvedValueOnce(json(stalled({ status: "rejected" })));
    renderInbox([rebalance(), stalled()]);
    await userEvent.click(within(card(12)).getByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog", { name: "Reject this proposal?" });
    expect(dialog).toHaveTextContent("Nothing in your program changes.");
    expect(fetchMock).not.toHaveBeenCalled();
    await userEvent.type(within(dialog).getByLabelText("Why (optional)"), "  Busy week ");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    expect(await screen.findByText("Your note: Busy week")).toBeInTheDocument();
    await userEvent.click(within(card(14)).getByRole("button", { name: "Reject" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reject" }));
    expect(writes()).toEqual([
      { call: "POST /api/ts/v1/proposals/12/reject", body: { note: "Busy week" } },
      { call: "POST /api/ts/v1/proposals/14/reject", body: {} },
    ]);
  });

  it.each([
    [refused("proposal_stale", 409), "Not approved: what this proposal was worked out from has changed since, or it is more than a week old. A later weekly review can bring a new one.", true],
    [refused("selection_not_applicable", 422), "Not approved: these changes do not fit your program any more.", false],
    [refused("unknown exercise ids: [31]", 400), "An exercise of this proposal does not exist any more. Nothing was changed.", false],
    [refused("proposal not found", 404), "This proposal is not there any more. Reload the page.", false],
    [json({ error: "boom" }, 502), "The trainsync backend is not answering (the server may be asleep or offline). Your data is safe; try again in a few minutes.", false],
  ])("says why an approval was refused (%#)", async (answer, text, reads) => {
    // A 409 reads the lists again: the proposal comes back as it is now.
    fetchMock.mockResolvedValueOnce(answer).mockImplementation(async () => json(page([rebalance({ stale: true })])));
    renderInbox([rebalance()]);
    await userEvent.click(within(card(12)).getByRole("button", { name: "Approve all" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    const reads_ = fetchMock.mock.calls.filter(([, init]) => (init?.method ?? "GET") === "GET").map(([url]) => String(url));
    expect(reads_).toEqual(reads ? ["/api/ts/v1/proposals?status=pending&limit=100", "/api/ts/v1/proposals?limit=20"] : []);
  });

  it("reads the lists again when it was decided elsewhere, and shows its state", async () => {
    const decided = rebalance({ status: "approved", applied_version: 2 });
    fetchMock
      .mockResolvedValueOnce(refused("proposal_decided", 409))
      .mockResolvedValueOnce(json(page([])))
      .mockResolvedValueOnce(json(page([decided])));
    renderInbox([rebalance()]);
    await userEvent.click(within(card(12)).getByRole("button", { name: "Approve all" }));
    expect(await screen.findByText("Version 2")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("This proposal was decided already. Its state is shown now.");
    expect(within(screen.getByRole("region", { name: "Waiting for you" })).queryByTestId("proposal")).toBeNull();
  });

  it("loads older decided proposals by `before`", async () => {
    fetchMock.mockResolvedValueOnce(json(page([rebalance({ id: 5, status: "rejected" }), rebalance({ id: 4, status: "pending" })], null)));
    renderInbox([], [rebalance({ id: 9, status: "expired" })], 9);
    fireEvent.click(screen.getByRole("button", { name: "Older proposals" }));
    expect(await screen.findByText("Rejected")).toBeInTheDocument();
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("/api/ts/v1/proposals?limit=20&before=9");
    expect(within(screen.getByRole("region", { name: "Decided" })).getAllByTestId("proposal").map((c) => c.dataset.proposalId)).toEqual(["9", "5"]);
    expect(screen.queryByRole("button", { name: "Older proposals" })).toBeNull();
  });
});

describe("proposals: the selection and the error words", () => {
  it("one choice per change, one per atomic reason, and a sorted body", () => {
    expect(choices(rebalance()).map((c) => c.indices)).toEqual([[0], [1], [2]]);
    expect(choices(stalled()).map((c) => [c.indices, c.atomic])).toEqual([[[0, 1], true]]);
    expect(approveBody([2, 0, 2])).toEqual({ changes: [0, 2] });
  });

  it.each([
    [409, "proposal_decided", "decided"],
    [409, "proposal_stale", "stale"],
    [422, "unknown_change", "noFit"],
    [422, "incomplete_group", "noFit"],
    [422, "selection_not_applicable", "noFit"],
    [400, "unknown exercise ids: [999]", "exerciseGone"],
    [404, "proposal not found", "notFound"],
    [0, "network error", "backendDown"],
    [502, "x", "backendDown"],
    [504, "x", "backendDown"],
    [500, "x", "failed"],
    [400, "something else", "failed"],
  ] as const)("%i %s → %s, in both languages", (status, error, key) => {
    expect(proposalErrorKey({ status, error })).toBe(key);
    if (key !== "backendDown") {
      expect(MESSAGES.en.proposals.errors[key]).toBeTruthy();
      expect(MESSAGES.tr.proposals.errors[key]).toBeTruthy();
    }
  });
});

describe("proposals: the ways to the inbox", () => {
  it("the Weekly review card says how many wait, or that none does, and always links /proposals", () => {
    const { rerender } = renderWithIntl(<ReviewCard pending={{ ok: true, data: page([rebalance(), stalled()]) }} />);
    expect(screen.getByTestId("review-card")).toHaveTextContent("2 proposals wait for you.");
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute("href", "/proposals");
    rerender(<ReviewCard pending={{ ok: true, data: page([]) }} />);
    expect(screen.getByTestId("review-card")).toHaveTextContent("Nothing waits for you.");
    expect(screen.getByRole("link", { name: "Past proposals" })).toHaveAttribute("href", "/proposals");
    rerender(<ReviewCard pending={{ ok: false, status: 502, error: "down" }} />);
    expect(screen.getByTestId("review-card")).toHaveTextContent("Could not load your proposals.");
    expect(screen.getByRole("link", { name: "Past proposals" })).toHaveAttribute("href", "/proposals");
  });

  it("a program a proposal waits for says so on /training/programs", () => {
    const program = (id: number, name: string) => ({ id, name, goal: "hypertrophy", days_per_week: 3, weeks: 8, active: id === 3, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z" });
    renderWithIntl(<ProgramBuilder initial={[program(3, "Upper lower"), program(4, "Old")] as never} exercises={[]} waiting={[3]} />);
    const rows = screen.getAllByRole("listitem");
    expect(within(rows[0]!).getByRole("link", { name: "A proposal of the weekly review waits" })).toHaveAttribute("href", "/proposals");
    expect(within(rows[1]!).queryByTestId("proposal-waits")).toBeNull();
  });

  it("the page shows a failure when the proposals cannot be read", async () => {
    vi.spyOn(proposalsApi, "pending").mockRejectedValue(new ApiError(502, "down"));
    vi.spyOn(proposalsApi, "page").mockResolvedValue(page([]));
    renderWithIntl(<>{await ProposalsPage()}</>);
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load your proposals");
  });

  it("the page reads what waits and the first page", async () => {
    vi.spyOn(proposalsApi, "pending").mockResolvedValue(page([rebalance()]));
    vi.spyOn(proposalsApi, "page").mockResolvedValue(page([rebalance(), rebalance({ id: 9, status: "rejected" })]));
    renderWithIntl(<ToastProvider>{await ProposalsPage()}</ToastProvider>);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Proposals");
    expect(screen.getAllByTestId("proposal").map((c) => c.dataset.proposalId)).toEqual(["12", "9"]);
  });
});
