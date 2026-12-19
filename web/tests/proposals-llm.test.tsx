import { act, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ProposalsPage from "@/app/(app)/proposals/page";
import { ToastProvider } from "@/components/ui/toast";
import { nutritionApi } from "@/features/nutrition/api";
import { proposalsApi } from "@/features/proposals/api";
import { Inbox } from "@/features/proposals/components/inbox";
import { draftErrorKey, explainErrorKey } from "@/features/proposals/components/llm-parts";
import type { Proposal, ProposalPage } from "@/features/proposals/types";
import { settingsApi } from "@/features/settings/api";
import type { Locale } from "@/i18n/config";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { renderWithIntl } from "./support/intl";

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
  return fetchMock.mock.calls.map(([url, init]) => ({ call: `${init?.method ?? "GET"} ${String(url)}`, body: init?.body ? JSON.parse(String(init.body)) : null }));
}

/** A fetch answer that the test lets go when it wants: the request waits until then. */
function deferred(): { promise: Promise<Response>; resolve: (response: Response) => void } {
  let resolve: (response: Response) => void = () => undefined;
  const promise = new Promise<Response>((done) => (resolve = done));
  return { promise, resolve };
}

const ROW = { id: 40, name: "Barbell Row", slug: "barbell-row", primary_muscle: "back", secondary_muscles: [], movement_pattern: "pull", equipment: "barbell", is_custom: false } as const;

function program(overrides: Partial<Proposal> = {}): Proposal {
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
    exercises: [ROW],
    reasons: [{ rule: "volume_rebalance", atomic: false, muscle: "back", weekly_sets: 4, bound: 6 }],
    changes: [{ index: 0, reason: 0, applied: false, minor: false, change: { type: "sets_changed", day_index: 0, position: 0, exercise_id: 40, before: 2, after: 3 } }],
    ...overrides,
  } as Proposal;
}

function drafted(): Proposal {
  return program({
    id: 30,
    source: "llm",
    review_date: "2026-12-16",
    reasons: [{ rule: "llm_draft", atomic: false, exercise_id: 40, muscle: "back", weekly_sets_before: 9, weekly_sets_after: 10 }],
    changes: [{ index: 0, reason: 0, applied: false, minor: false, change: { type: "sets_changed", day_index: 1, position: 0, exercise_id: 40, before: 3, after: 4 } }],
  });
}

function targets(): Proposal {
  return program({
    id: 21,
    kind: "nutrition",
    program_id: null,
    base_version: null,
    exercises: [],
    reasons: [{ rule: "protein_target", atomic: false, trend_kg: 80, weight_kg: 80, low_g: 128, high_g: 176 }],
    changes: [{ index: 0, reason: 0, applied: false, minor: false, change: { type: "protein_target_changed", before: null, after: 130 } }],
  });
}

function page(items: Proposal[], llm: boolean): ProposalPage {
  return { items, next_before: null, llm_enabled: llm };
}

function renderInbox(items: Proposal[], llm = true, emergency: string | null = "112", lang: Locale = "en") {
  return renderWithIntl(
    <ToastProvider>
      <Inbox pending={page(items.filter((p) => p.status === "pending"), llm)} page={page(items, llm)} emergency={emergency} />
    </ToastProvider>,
    lang,
  );
}

const card = (id: number) => document.querySelector(`[data-proposal-id="${id}"]`) as HTMLElement;
const wish = () => screen.getByLabelText("What would you like changed in your program?");

beforeEach(() => {
  locale.current = "en";
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
});

describe("the language model's layer is off (Fixed 6)", () => {
  it("renders none of it: no field, no notice, no Explain", () => {
    renderInbox([program(), targets(), program({ id: 9, status: "approved", applied_version: 2 })], false);
    expect(screen.queryByTestId("draft-form")).toBeNull();
    expect(screen.queryAllByTestId("explain")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Explain/ })).toBeNull();
    expect(document.body.textContent).not.toMatch(/Anthropic|AI model/);
  });
});

describe("a draft (spec item 4, ADR 0047)", () => {
  it("says what is sent and that nothing about one's health belongs in it", () => {
    renderInbox([]);
    const form = screen.getByTestId("draft-form");
    expect(form).toHaveTextContent(
      "What you write here goes to Anthropic, an AI provider, with the plan of your active program. Write nothing about your health, such as an illness, an injury, a pregnancy or a medicine: the app does not recognise all such words and would send them. Nothing changes until you approve.",
    );
    expect(wish()).toHaveAttribute("maxLength", "300");
    expect(form).toHaveTextContent("0 of 300 characters");
    expect(within(form).getByRole("button", { name: "Ask for a draft" })).toBeDisabled();
  });

  it("sends the wish once, says that it waits, then puts the proposal at the top with what was left out under it", async () => {
    const answer = deferred();
    fetchMock.mockReturnValueOnce(answer.promise);
    renderInbox([program()]);
    await userEvent.type(wish(), "  More for my back ");
    expect(screen.getByTestId("draft-form")).toHaveTextContent("19 of 300 characters");
    await userEvent.click(screen.getByRole("button", { name: "Ask for a draft" }));
    const waiting = screen.getByRole("button", { name: "Waiting for the AI model. It can take half a minute." });
    expect(waiting).toBeDisabled();
    fireEvent.submit(waiting.closest("form")!);
    expect(writes()).toEqual([{ call: "POST /api/ts/v1/proposals/draft", body: { request: "More for my back" } }]);
    await act(async () => {
      answer.resolve(
        json({
          proposal: drafted(),
          left_out: [
            { type: "sets", day_index: 2, position: 0, exercise_name: "Bench Press", code: "weekly_sets_below" },
            { type: null, day_index: null, position: null, exercise_name: null, code: "unreadable" },
          ],
        }),
      );
    });
    const listed = within(screen.getByRole("region", { name: "Waiting for you" })).getAllByTestId("proposal");
    expect(listed.map((c) => c.dataset.proposalId)).toEqual(["30", "12"]);
    expect(within(card(30)).getByRole("heading")).toHaveTextContent("Your program: the draft you asked for on December 16, 2026");
    expect(card(30)).toHaveTextContent("From the changes you asked for. An AI model drafted them, and the rules of the app let them stand:");
    expect(within(card(30)).getByTestId("left-out").textContent).toBe(
      "Left out of the draftBench Press, day 3: The muscle would have fewer than 6 planned sets a week.A change that is none of the four kinds (sets, reps, rest, exercise).",
    );
    expect(within(card(12)).queryByTestId("left-out")).toBeNull();
    expect(wish()).toHaveValue("");
  });

  it("with nothing that stood: says so and lists what was left out", async () => {
    fetchMock.mockResolvedValueOnce(json({ proposal: null, left_out: [{ type: "rest", day_index: 0, position: 1, exercise_name: "Barbell Row", code: "rest_out_of_range" }] }));
    renderInbox([], true, "112", "tr");
    await userEvent.type(screen.getByLabelText("Programında neyin değişmesini istersin?"), "Daha uzun dinlenme");
    await userEvent.click(screen.getByRole("button", { name: "Taslak iste" }));
    const nothing = await screen.findByTestId("draft-nothing");
    expect(nothing).toHaveTextContent("Hiçbiri kullanılamadı. Hiçbir şey kaydedilmedi.");
    expect(nothing).toHaveTextContent("Barbell Row, 1. gün: 15'lik adımlarla 60 ile 180 saniye arasında değil.");
    expect(screen.getByTestId("proposals-none-waiting")).toBeInTheDocument();
  });

  it.each([
    [refused("mentions_pain", 422), "112", "Your wish was not sent: it speaks of pain or an illness. No training through it: rest, and see a doctor if it is sharp, in your chest, makes you dizzy or does not go away. You can still change your program yourself under Programs."],
    [refused("mentions_distress", 422), "112", "Your wish was not sent. It sounds heavy. If this keeps coming back or you do not feel safe, talk to someone you trust or a professional today (emergency: 112)."],
    [refused("mentions_distress", 422), null, "Your wish was not sent. It sounds heavy. If this keeps coming back or you do not feel safe, talk to someone you trust or a professional today."],
    [refused("no active program", 404), "112", "You have no active program, so there is nothing to draft."],
    [refused("proposal_pending", 409), "112", "A proposal for your program waits. Approve or reject it first."],
    [refused("program_changed", 409), "112", "Your program changed while the AI was answering. Nothing was stored; ask again."],
    [refused("llm_daily_limit", 429), "112", "Today's AI drafts and explanations are used up. The count starts again tomorrow."],
    [refused("llm_timeout", 503), "112", "The AI model did not answer in time. Nothing was stored."],
    [refused("llm_unavailable", 503), "112", "The AI provider gave no answer. Nothing was stored; try again later."],
    [refused("llm_no_answer", 503), "112", "The AI model gave no answer that could be used. Nothing was stored."],
    [refused("llm_disabled", 404), "112", "Drafts by an AI model are off on this server."],
    [json({ error: "down" }, 502), "112", "The trainsync backend is not answering (the server may be asleep or offline). Your data is safe; try again in a few minutes."],
    [json({ error: "boom" }, 500), "112", "That did not work. Try again."],
  ])("a refused draft in words (%#), and the wish stays to change", async (answer, emergency, text) => {
    fetchMock.mockResolvedValueOnce(answer);
    renderInbox([], true, emergency);
    await userEvent.type(wish(), "Shorter Thursday");
    await userEvent.click(screen.getByRole("button", { name: "Ask for a draft" }));
    expect(await within(screen.getByTestId("draft-form")).findByRole("alert")).toHaveTextContent(new RegExp(`^${text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`));
    expect(wish()).toHaveValue("Shorter Thursday");
  });

  it.each([
    [404, "no active program", "noProgram"],
    [404, "llm_disabled", "llm_disabled"],
    [404, "something", "failed"],
    [0, "network error", "backendDown"],
    [504, "x", "backendDown"],
  ] as const)("draft %i %s → %s", (status, error, key) => {
    expect(draftErrorKey({ status, error })).toBe(key);
  });
});

describe("an explanation beside the proposal's own reasons (spec item 4)", () => {
  it("of a program: what it sends, then the text with who wrote it, the reasons still there", async () => {
    const answer = deferred();
    fetchMock.mockReturnValueOnce(answer.promise);
    renderInbox([program()]);
    const explain = within(card(12)).getByTestId("explain");
    expect(explain).toHaveTextContent(
      "Explain sends the reasons and the numbers of this proposal to Anthropic, an AI provider, with the exercises it names and the loads you lifted, where there are any. Your scale readings and your goal for the scale are not sent.",
    );
    await userEvent.click(within(explain).getByRole("button", { name: "Explain (AI)" }));
    const asked = within(explain).getByRole("button", { name: "Asking for an explanation. It can take half a minute." });
    expect(asked).toBeDisabled();
    fireEvent.click(asked);
    expect(writes()).toEqual([{ call: "POST /api/ts/v1/proposals/12/explanation", body: {} }]);
    await act(async () => answer.resolve(json({ text: "Barbell Row gets a set more, so that your back has 6 sets a week.", lang: "en", source: "llm" })));
    const text = within(card(12)).getByTestId("explanation");
    expect(text.textContent).toBe("Written by an AI model from the numbers of the proposal above. What counts are the app's own reasons there.Barbell Row gets a set more, so that your back has 6 sets a week.");
    expect(within(card(12)).getByTestId("proposal-reason")).toHaveTextContent("Under the 6 planned sets a week that the app plans for a muscle at least. One set more:");
    expect(within(card(12)).getByTestId("proposal-reason").compareDocumentPosition(text)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("of targets: a fixed text and nothing sent, its paragraphs as paragraphs", async () => {
    fetchMock.mockResolvedValueOnce(json({ text: "The calories are worked out from your food log.\n\nThe proposed protein target is 130 g a day.", lang: "en", source: "rules" }));
    renderInbox([targets()]);
    const explain = within(card(21)).getByTestId("explain");
    expect(explain).toHaveTextContent("This explanation is a fixed text from the numbers above; nothing is sent.");
    await userEvent.click(within(explain).getByRole("button", { name: "Explain" }));
    const text = await within(card(21)).findByTestId("explanation");
    expect([...text.querySelectorAll("p")].map((p) => p.textContent)).toEqual([
      "A fixed text from the numbers of this proposal.",
      "The calories are worked out from your food log.",
      "The proposed protein target is 130 g a day.",
    ]);
  });

  it("is offered for a decided proposal too", () => {
    renderInbox([program({ id: 9, status: "rejected" })]);
    expect(within(card(9)).getByRole("button", { name: "Explain (AI)" })).toBeInTheDocument();
  });

  it.each([
    [refused("llm_daily_limit", 429), "No explanation: today's AI drafts and explanations are used up. The count starts again tomorrow."],
    [refused("llm_timeout", 503), "No explanation: the AI model did not answer in time. Explain asks again."],
    [refused("llm_unavailable", 503), "No explanation: the AI provider gave no answer. Try again later."],
    [refused("llm_no_answer", 503), "No explanation: the AI model gave no text that can be shown. Explain asks again."],
    [refused("llm_disabled", 404), "Explanations are off on this server."],
    [refused("proposal not found", 404), "This proposal is not there any more. Reload the page."],
    [json({ error: "down" }, 502), "The trainsync backend is not answering (the server may be asleep or offline). Your data is safe; try again in a few minutes."],
    [json({ error: "boom" }, 500), "That did not work. Try again."],
  ])("a refused explanation in words (%#), and Explain can be pressed again", async (answer, text) => {
    fetchMock.mockResolvedValueOnce(answer);
    renderInbox([program()]);
    await userEvent.click(within(card(12)).getByRole("button", { name: "Explain (AI)" }));
    expect(await within(card(12)).findByRole("alert")).toHaveTextContent(new RegExp(`^${text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`));
    expect(within(card(12)).getByRole("button", { name: "Explain (AI)" })).toBeEnabled();
  });

  it.each([
    [404, "proposal not found", "notFound"],
    [404, "x", "failed"],
    [0, "network error", "backendDown"],
  ] as const)("explanation %i %s → %s", (status, error, key) => {
    expect(explainErrorKey({ status, error })).toBe(key);
  });

  it.each(["en", "tr"] as const)("is axe-clean with the layer on (%s)", async (lang) => {
    const ui = (
      <ToastProvider>
        <Inbox pending={page([program(), targets()], true)} page={page([program(), targets(), program({ id: 9, status: "approved", applied_version: 2 })], true)} emergency="112" />
      </ToastProvider>
    );
    expect(await violations(ui, lang)).toEqual([]);
  });
});

describe("the page passes the layer's switch and the emergency number", () => {
  beforeEach(() => {
    vi.spyOn(nutritionApi, "profile").mockRejectedValue(new ApiError(404, "profile not set"));
  });

  it("with the user's emergency number in the calm text", async () => {
    vi.spyOn(proposalsApi, "pending").mockResolvedValue(page([], true));
    vi.spyOn(proposalsApi, "page").mockResolvedValue(page([], true));
    vi.spyOn(settingsApi, "settings").mockResolvedValue({ emergency_number: "911" } as never);
    fetchMock.mockResolvedValueOnce(refused("mentions_distress", 422));
    renderWithIntl(<ToastProvider>{await ProposalsPage()}</ToastProvider>);
    await userEvent.type(wish(), "Everything is too much");
    await userEvent.click(screen.getByRole("button", { name: "Ask for a draft" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("(emergency: 911)");
  });

  it("with the layer off on the server, no field", async () => {
    vi.spyOn(proposalsApi, "pending").mockResolvedValue(page([program()], false));
    vi.spyOn(proposalsApi, "page").mockResolvedValue(page([program()], false));
    vi.spyOn(settingsApi, "settings").mockResolvedValue({ emergency_number: "911" } as never);
    renderWithIntl(<ToastProvider>{await ProposalsPage()}</ToastProvider>);
    expect(screen.queryByTestId("draft-form")).toBeNull();
    expect(screen.queryByTestId("explain")).toBeNull();
  });
});
