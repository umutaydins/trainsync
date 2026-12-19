import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import NutritionPage from "@/app/(app)/nutrition/page";
import ProposalsPage from "@/app/(app)/proposals/page";
import { ToastProvider } from "@/components/ui/toast";
import { nutritionApi } from "@/features/nutrition/api";
import { ProfileForm } from "@/features/nutrition/components/profile-form";
import { TargetsCard } from "@/features/nutrition/components/targets-card";
import { mergeTargets, restartTargets, profileValues, type Targets } from "@/features/nutrition/profile";
import type { Profile, ProfileIn, Tdee } from "@/features/nutrition/types";
import { ProfileStep } from "@/features/onboarding/components/profile-step";
import { proposalsApi } from "@/features/proposals/api";
import { settingsApi } from "@/features/settings/api";
import { Inbox } from "@/features/proposals/components/inbox";
import { weeklyLossKg } from "@/features/proposals/components/target-parts";
import type { Proposal, ProposalPage } from "@/features/proposals/types";
import type { Locale } from "@/i18n/config";
import { ApiError } from "@/lib/api";
import { violations } from "./support/axe";
import { renderWithIntl } from "./support/intl";
import { CHICKEN, OATS, daySummary, entry, profile, weekly } from "./support/nutrition-fixtures";

const locale = vi.hoisted(() => ({ current: "en" as Locale }));
vi.mock("next-intl/server", async () => {
  const { translatorFor } = await import("./support/intl");
  return { getTranslations: (namespace?: string) => translatorFor(locale.current)(namespace), getTimeZone: async () => "Europe/Berlin" };
});
const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/nutrition" }));

const fetchMock = vi.fn<typeof fetch>();

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function calls(): { call: string; body: unknown }[] {
  return fetchMock.mock.calls.map(([url, init]) => ({ call: `${init?.method ?? "GET"} ${String(url)}`, body: init?.body ? JSON.parse(String(init.body)) : null }));
}

const PROFILE = "/api/ts/v1/nutrition/profile";

beforeEach(() => {
  locale.current = "en";
  fetchMock.mockReset();
  router.refresh.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
});

const body = (kcal: number | null, protein: number | null): ProfileIn => ({ sex: "male", birth_year: 1990, height_cm: 180, activity_baseline: "light", kcal_target: kcal, protein_target_g: protein });
const targets = (kcal: number | null, protein: number | null): Targets => ({ kcal_target: kcal, protein_target_g: protein });

describe("a profile form opened before an approval (Q5)", () => {
  it.each([
    ["left as opened, moved on the server: the server's", body(2300, 140), targets(2300, 140), targets(2150, 140), { ok: true, kcal: 2150, protein: 140 }],
    ["changed, not moved: the form's", body(2500, 140), targets(2300, 140), targets(2300, 140), { ok: true, kcal: 2500, protein: 140 }],
    ["changed and moved: a conflict", body(2500, 140), targets(2300, 140), targets(2150, 140), { ok: false, conflicts: ["kcal_target"] }],
    ["neither: as it was", body(2300, 140), targets(2300, 140), targets(2300, 140), { ok: true, kcal: 2300, protein: 140 }],
    ["none when opened, one approved since: the server's", body(null, null), targets(null, null), targets(2150, 150), { ok: true, kcal: 2150, protein: 150 }],
    ["taken back to none since: none", body(2150, 150), targets(2150, 150), targets(null, 150), { ok: true, kcal: null, protein: 150 }],
    ["cleared by the user while moved: a conflict", body(2300, null), targets(2300, 140), targets(2300, 150), { ok: false, conflicts: ["protein_target_g"] }],
  ] as const)("%s", (_name, sent, opened, current, expected) => {
    const merged = mergeTargets(sent, opened, current);
    if (expected.ok) expect(merged).toEqual({ ok: true, body: { ...sent, kcal_target: expected.kcal, protein_target_g: expected.protein } });
    else expect(merged).toEqual({ ok: false, conflicts: expected.conflicts });
  });

  it("starts again from the server's targets, keeping a change the server did not move", () => {
    const values = { ...profileValues(profile()), kcalTarget: "2500", proteinTarget: "160" };
    // Calories changed by the user and by an approval; protein changed by the user alone.
    expect(restartTargets(values, body(2500, 160), targets(2400, 140), targets(2150, 140))).toMatchObject({ kcalTarget: "2150", proteinTarget: "160" });
    // Protein left as opened shows the server's, removed: empty.
    expect(restartTargets({ ...values, proteinTarget: "140" }, body(2500, 140), targets(2400, 140), targets(2150, null))).toMatchObject({ kcalTarget: "2150", proteinTarget: "" });
  });

  it("Food: a form left as it was sends the target approved meanwhile", async () => {
    fetchMock.mockResolvedValueOnce(json(profile({ kcal_target: 2150 }))).mockResolvedValueOnce(json(profile({ kcal_target: 2150 })));
    renderWithIntl(<ProfileForm profile={profile({ kcal_target: 2300 })} date="2026-10-18" />);
    await userEvent.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Profile saved. Estimated basal rate today: 1,756 kcal.")).toBeInTheDocument();
    expect(calls()).toEqual([
      { call: `GET ${PROFILE}`, body: null },
      { call: `PUT ${PROFILE}`, body: { ...body(2150, 140) } },
    ]);
  });

  it("Food: a target typed while an approval changed it sends nothing, says so and starts from the server's", async () => {
    fetchMock.mockResolvedValueOnce(json(profile({ kcal_target: 2150 })));
    renderWithIntl(<ProfileForm profile={profile({ kcal_target: 2300 })} date="2026-10-18" />);
    const field = screen.getByLabelText("Daily kcal target (optional)");
    await userEvent.clear(field);
    await userEvent.type(field, "2500");
    await userEvent.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByTestId("profile-conflict")).toHaveTextContent("Your calorie target was changed to 2,150 kcal since you opened this form. Check it and save again.");
    expect(calls().map((c) => c.call)).toEqual([`GET ${PROFILE}`]);
    expect(field).toHaveValue("2150");
    // Saved again, it measures against the server's value it took over.
    fetchMock.mockResolvedValueOnce(json(profile({ kcal_target: 2150 }))).mockResolvedValueOnce(json(profile({ kcal_target: 2150 })));
    await userEvent.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText(/^Profile saved/)).toBeInTheDocument();
    expect(calls()[2]).toEqual({ call: `PUT ${PROFILE}`, body: body(2150, 140) });
  });

  it("Food: a removed target, in Turkish", async () => {
    fetchMock.mockResolvedValueOnce(json(profile({ protein_target_g: null })));
    renderWithIntl(<ProfileForm profile={profile()} date="2026-10-18" />, "tr");
    const field = screen.getByLabelText("Protein hedefi, g (isteğe bağlı)");
    await userEvent.clear(field);
    await userEvent.type(field, "150");
    await userEvent.click(screen.getByRole("button", { name: "Profili kaydet" }));
    expect(await screen.findByTestId("profile-conflict")).toHaveTextContent("Bu formu açtığından beri protein hedefin kaldırıldı. Kontrol edip yeniden kaydet.");
    expect(field).toHaveValue("");
  });

  it("the onboarding's profile step (Set up again) saves the same way", async () => {
    const onNext = vi.fn();
    fetchMock.mockResolvedValueOnce(json(profile({ kcal_target: 2150 })));
    renderWithIntl(<ProfileStep onNext={onNext} profile={profile({ kcal_target: 2300 })} />);
    const field = screen.getByLabelText("Daily kcal target (optional)");
    await userEvent.clear(field);
    await userEvent.type(field, "2500");
    await userEvent.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(await screen.findByTestId("profile-conflict")).toHaveTextContent("Your calorie target was changed to 2,150 kcal since you opened this form.");
    expect(onNext).not.toHaveBeenCalled();
    expect(calls().map((c) => c.call)).toEqual([`GET ${PROFILE}`]);
    fetchMock.mockResolvedValueOnce(json(profile({ kcal_target: 2150 }))).mockResolvedValueOnce(json(profile({ kcal_target: 2150 })));
    await userEvent.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(calls()[2]).toEqual({ call: `PUT ${PROFILE}`, body: body(2150, 140) });
    expect(onNext).toHaveBeenCalled();
  });
});

const ENERGY = {
  rule: "energy_target",
  atomic: false,
  goal_id: 4,
  goal_kg: 75,
  goal_date: null,
  trend_kg: 86,
  weight_kg: 86.4,
  bmr_kcal: 1755.5,
  tdee_kcal: 2400.4,
  mean_intake_kcal: 2310.6,
  aimed_kcal: 1987,
  planned_kg_per_week: -0.23,
  limits: ["bmr", "step"],
} as const;
const PROTEIN = { rule: "protein_target", atomic: false, trend_kg: 86, weight_kg: 80.5, low_g: 128.8, high_g: 177.1 } as const;

function targetsProposal(overrides: Partial<Proposal> = {}): Proposal {
  return {
    id: 21,
    kind: "nutrition",
    source: "rules",
    status: "pending",
    review_date: "2026-12-13",
    created_at: "2026-12-13T17:37:05Z",
    stale: false,
    program_id: null,
    base_version: null,
    exercises: [],
    reasons: [ENERGY, PROTEIN],
    changes: [
      { index: 0, reason: 0, applied: false, minor: false, change: { type: "kcal_target_changed", before: 2300, after: 2150 } },
      { index: 1, reason: 1, applied: false, minor: false, change: { type: "protein_target_changed", before: null, after: 130 } },
    ],
    ...overrides,
  } as Proposal;
}

const approved = (overrides: Partial<Proposal> = {}) =>
  targetsProposal({ status: "approved", decided_at: "2026-12-14T08:00:00Z", changes: targetsProposal().changes.map((c) => ({ ...c, applied: true })), ...overrides });

function page(items: Proposal[]): ProposalPage {
  return { items, next_before: null, llm_enabled: false };
}

function renderInbox(proposals: Proposal[], current: Profile | null, lang: Locale = "en") {
  const waiting = proposals.filter((p) => p.status === "pending");
  return renderWithIntl(
    <ToastProvider>
      <Inbox pending={page(waiting)} page={page(proposals)} profile={current} />
    </ToastProvider>,
    lang,
  );
}

const card = () => screen.getByTestId("proposal");

describe("a proposal of targets (spec item 10, the bot's words)", () => {
  it("says why each target is proposed, with each limit, and never what the goal alone asks for", () => {
    renderInbox([targetsProposal()], profile());
    const notes = within(card()).getByTestId("target-notes");
    expect(notes).toHaveTextContent(
      "The calories are worked out from your food log, your scale readings and the goal you set for the scale. You burn an estimated 2400 kcal a day. The proposed target is 2150 kcal a day, 250 kcal below that estimate. It is not below 1756 kcal, about what you burn at rest. A target moves by at most 150 kcal at a time, and it was 2300 kcal. When food is missing from the log, the estimate is too low, and so is the target. If you begin to log more completely, wait some weeks before you follow a target.",
    );
    expect(notes).toHaveTextContent("The proposed protein target is 130 g a day. That is the low end of the range the app uses for 80.5 kg, 128.8 g to 177.1 g, rounded up.");
    expect(card()).toHaveTextContent("Calories a day: 2300 kcal → 2150 kcal");
    expect(card()).toHaveTextContent("Protein a day: 130 g (none is set)");
    expect(card().textContent).not.toContain("1987");
  });

  it("before the approval: who talks to a doctor or a dietitian first, beside the calories and the protein, and what a target does not know", () => {
    renderInbox([targetsProposal()], profile());
    expect(within(card()).getByTestId("target-health-kcal_target")).toHaveTextContent(
      "These numbers are estimates for healthy adults. If you are pregnant or breastfeeding, have or had an eating disorder, or have a medical condition, talk to a doctor or a dietitian before you follow them.",
    );
    expect(within(card()).getByTestId("target-health-protein_target_g")).toHaveTextContent(
      "The protein range is for healthy adults who train. With a kidney disease, one kidney or a raised risk of kidney disease, let a doctor or a dietitian set the amount.",
    );
    expect(card()).toHaveTextContent("The estimate takes about four weeks to follow a lasting change.");
    expect(card()).toHaveTextContent("A target you approve stays as it is when you stop using the scale or logging, or end the goal.");
  });

  it("after the approval the health texts are gone, the reasons stay", () => {
    renderInbox([approved()], profile({ kcal_target: 2150, protein_target_g: 130 }));
    expect(within(card()).queryByTestId("target-health-kcal_target")).toBeNull();
    expect(within(card()).queryByTestId("target-health-protein_target_g")).toBeNull();
    expect(within(card()).getByTestId("target-notes")).toHaveTextContent("The proposed target is 2150 kcal a day");
  });

  it.each<[string, Partial<typeof ENERGY> | Record<string, unknown>, number | null, number, string]>([
    ["least_intake", { limits: ["least_intake"] }, 2300, 2150, "It is not below the least the app proposes for a day."],
    ["deficit", { limits: ["deficit"] }, 2300, 2150, "It is at most 25% below that estimate."],
    ["weekly_loss, half up", { limits: ["weekly_loss"], trend_kg: 86 }, 2300, 2150, "The app plans no loss of more than 0.65 kg a week."],
    ["no_deficit", { limits: ["no_deficit"] }, 2300, 2400, "It is not below that estimate."],
    ["surplus", { limits: ["surplus"] }, 2300, 2500, "It is at most 15% above that estimate."],
    ["first_step", { limits: ["step"] }, null, 2200, "A first target lies at most 150 kcal from what you logged, 2311 kcal a day on average."],
    ["step_passed", { limits: ["step"] }, 2500, 2150, "A target moves by at most 150 kcal at a time, but another of these limits asked for a larger change."],
    ["the same as the estimate", { limits: [] }, 2300, 2400, "The proposed target is 2400 kcal a day, the same as that estimate."],
    ["above", { limits: [] }, 2300, 2450, "The proposed target is 2450 kcal a day, 50 kcal above that estimate."],
  ])("a limit in words: %s", (_name, reason, before, after, text) => {
    const proposal = targetsProposal({
      reasons: [{ ...ENERGY, ...reason } as unknown as Proposal["reasons"][number]],
      changes: [{ index: 0, reason: 0, applied: false, minor: false, change: { type: "kcal_target_changed", before, after } }],
    });
    renderInbox([proposal], profile());
    expect(within(card()).getByTestId("target-notes")).toHaveTextContent(text);
  });

  it("in Turkish, with the language's decimal mark", () => {
    const proposal = targetsProposal({ reasons: [{ ...ENERGY, limits: ["weekly_loss"] }, PROTEIN] as Proposal["reasons"] });
    renderInbox([proposal], profile(), "tr");
    const notes = within(card()).getByTestId("target-notes");
    expect(notes).toHaveTextContent("Uygulama haftada 0,65 kg üstünde bir kayıp planlamaz.");
    expect(notes).toHaveTextContent("Bu, uygulamanın 80,5 kg için kullandığı 128,8 g ile 177,1 g aralığının yukarı yuvarlanmış alt ucudur.");
    expect(card()).toHaveTextContent("Günlük kalori: 2300 kcal → 2150 kcal");
  });

  it("the weekly loss is rounded as the API rounds it: half up to 0.01 kg", () => {
    expect(weeklyLossKg(86)).toBe(0.65);
    expect(weeklyLossKg(80)).toBe(0.6);
    expect(weeklyLossKg(82.5)).toBe(0.62);
    expect(weeklyLossKg(100.67)).toBe(0.76);
  });
});

describe("the way back of an approved target (spec item 10)", () => {
  it("one button per applied change while the profile holds what the approval wrote; a tap sends `before` and the profile as read", async () => {
    const read = profile({ kcal_target: 2150, protein_target_g: 130, birth_year: 1985 });
    fetchMock.mockResolvedValueOnce(json(read)).mockResolvedValueOnce(json({ ...read, kcal_target: 2300 }));
    renderInbox([approved()], profile({ kcal_target: 2150, protein_target_g: 130 }));
    const way = within(card()).getByTestId("way-back");
    expect(within(way).getAllByRole("button").map((b) => b.textContent)).toEqual(["Go back to 2300 kcal", "Remove the protein target"]);
    await userEvent.click(within(way).getByRole("button", { name: "Go back to 2300 kcal" }));
    expect(await within(way).findByRole("status")).toHaveTextContent("Done: your target is what it was before this proposal.");
    expect(calls()).toEqual([
      { call: `GET ${PROFILE}`, body: null },
      { call: `PUT ${PROFILE}`, body: { ...body(2300, 130), birth_year: 1985 } },
    ]);
    expect(within(way).getAllByRole("button").map((b) => b.textContent)).toEqual(["Remove the protein target"]);
  });

  it("a `before` of none clears the target", async () => {
    const read = profile({ kcal_target: 2150, protein_target_g: 130 });
    fetchMock.mockResolvedValueOnce(json(read)).mockResolvedValueOnce(json({ ...read, protein_target_g: null }));
    renderInbox([approved()], read);
    await userEvent.click(screen.getByRole("button", { name: "Remove the protein target" }));
    expect(await screen.findByText("Done: your target is what it was before this proposal.")).toBeInTheDocument();
    expect(calls()[1]).toEqual({ call: `PUT ${PROFILE}`, body: body(2150, null) });
  });

  it("a target changed since is left as it is", async () => {
    fetchMock.mockResolvedValueOnce(json(profile({ kcal_target: 2000, protein_target_g: 130 })));
    renderInbox([approved()], profile({ kcal_target: 2150, protein_target_g: 130 }));
    await userEvent.click(screen.getByRole("button", { name: "Go back to 2300 kcal" }));
    expect(await screen.findByText("Your target has changed since; nothing was changed.")).toBeInTheDocument();
    expect(calls().map((c) => c.call)).toEqual([`GET ${PROFILE}`]);
    expect(screen.queryByRole("button", { name: "Go back to 2300 kcal" })).toBeNull();
  });

  it("is not there while the profile holds another target, nor before the approval or after a rejection", () => {
    renderInbox([approved()], profile({ kcal_target: 2000, protein_target_g: 140 }));
    expect(within(card()).queryByTestId("way-back")).toBeNull();
  });

  it.each(["pending", "rejected", "expired"] as const)("not on a %s proposal", (status) => {
    renderInbox([targetsProposal({ status, changes: targetsProposal().changes.map((c) => ({ ...c, applied: true })) })], profile({ kcal_target: 2150, protein_target_g: 130 }));
    expect(within(card()).queryByTestId("way-back")).toBeNull();
  });

  it("says when the backend does not answer, and changes nothing", async () => {
    fetchMock.mockResolvedValueOnce(json({ error: "down" }, 502));
    renderInbox([approved()], profile({ kcal_target: 2150, protein_target_g: 130 }));
    await userEvent.click(screen.getByRole("button", { name: "Go back to 2300 kcal" }));
    expect(await screen.findByText(/The trainsync backend is not answering/)).toBeInTheDocument();
    expect(calls().map((c) => c.call)).toEqual([`GET ${PROFILE}`]);
  });

  it.each(["en", "tr"] as const)("is axe-clean (%s)", async (lang) => {
    const ui = (
      <ToastProvider>
        <Inbox pending={page([targetsProposal()])} page={page([targetsProposal(), approved({ id: 22 })])} profile={profile({ kcal_target: 2150, protein_target_g: 130 })} />
      </ToastProvider>
    );
    expect(await violations(ui, lang)).toEqual([]);
  });
});

function tdee(overrides: Partial<Tdee> = {}): Tdee {
  return {
    as_of: "2026-12-12",
    status: "ok",
    gap: null,
    tdee_kcal: 2400,
    bmr_kcal: 1755.5,
    logged_day_kcal: 1404.4,
    trend_kg: 80.2,
    windows: [{ days: 21, first_day: "2026-11-22", last_day: "2026-12-12", logged_days: 19, partly_logged_days: 2, mean_intake_kcal: 2290, tdee_kcal: 2400, weight_change_kg_per_week: -0.1, weights: 10 }],
    ...overrides,
  };
}

describe("the targets card on /nutrition (spec item 10)", () => {
  it("the estimate, the days left out, what a target does not know, and the way to the proposals", () => {
    renderWithIntl(<TargetsCard tdee={{ ok: true, data: tdee() }} waiting={false} />);
    const cardEl = screen.getByTestId("targets-card");
    expect(screen.getByTestId("targets-estimate")).toHaveTextContent("You burn about 2,400 kcal a day, estimated from your food log and your weights of the last weeks.");
    expect(cardEl).toHaveTextContent("2 days left out: their entries stayed under about 1,404 kcal.");
    expect(cardEl).toHaveTextContent("The estimate takes about four weeks to follow a lasting change.");
    expect(cardEl).toHaveTextContent("When food is missing from the log, the estimate is too low, and so is the target. If you begin to log more completely, wait some weeks before you follow a target.");
    expect(cardEl).toHaveTextContent("A target you approve stays as it is when you stop using the scale or logging, or end the goal.");
    expect(cardEl).toHaveTextContent("The app does not propose a target to everybody. Anyone can type one in the profile.");
    expect(screen.getByRole("link", { name: "Your proposals" })).toHaveAttribute("href", "/proposals");
    expect(cardEl).not.toHaveTextContent("A proposal for your targets waits.");
  });

  it.each([
    ["no_profile", "No estimate yet: it needs your nutrition profile."],
    ["no_body_weight", "No estimate yet: it needs your weight."],
    ["not_enough_logged_days", "No estimate yet: it needs more days with your food logged, 8 of every 10 days of two to three weeks."],
    ["not_enough_weights", "No estimate yet: it needs six weigh-ins or more, the first and the last at least twelve days apart."],
    ["out_of_range", "No estimate: the food log and the weights do not fit together yet, so no target is worked out from them."],
  ] as const)("says what the estimate still needs: %s", (gap, text) => {
    renderWithIntl(<TargetsCard tdee={{ ok: true, data: tdee({ status: "insufficient_data", gap, tdee_kcal: null }) }} waiting={false} />);
    expect(screen.getByTestId("targets-estimate")).toHaveTextContent(new RegExp(`^${text.replace(/[.,:]/g, "\\$&")}$`));
  });

  it("a waiting proposal of targets, a failed read, and Turkish", () => {
    const { rerender } = renderWithIntl(<TargetsCard tdee={{ ok: false, status: 502, error: "down" }} waiting />);
    expect(screen.getByTestId("targets-estimate")).toHaveTextContent("Could not load the estimate.");
    expect(screen.getByTestId("targets-card")).toHaveTextContent("A proposal for your targets waits. Your proposals");
    rerender(<TargetsCard tdee={{ ok: true, data: tdee({ windows: [] }) }} waiting={false} />);
    expect(screen.getByTestId("targets-card")).not.toHaveTextContent("left out");
  });

  it("speaks Turkish", () => {
    renderWithIntl(<TargetsCard tdee={{ ok: true, data: tdee() }} waiting />, "tr");
    expect(screen.getByTestId("targets-estimate")).toHaveTextContent("Yiyecek kaydına ve son haftalardaki tartılarına göre günde yaklaşık 2.400 kcal yakıyorsun.");
    expect(screen.getByTestId("targets-card")).toHaveTextContent("Hedeflerin için bekleyen bir öneri var.");
  });

  it.each(["en", "tr"] as const)("is axe-clean (%s)", async (lang) => {
    expect(await violations(<TargetsCard tdee={{ ok: true, data: tdee() }} waiting />, lang)).toEqual([]);
  });
});

describe("the pages read what the targets need", () => {
  beforeEach(() => {
    vi.spyOn(nutritionApi, "summary").mockResolvedValue(daySummary());
    vi.spyOn(nutritionApi, "log").mockResolvedValue({ date: "2026-10-18", entries: [entry()] });
    vi.spyOn(nutritionApi, "weekly").mockResolvedValue(weekly());
    vi.spyOn(nutritionApi, "favorites").mockResolvedValue({ items: [OATS, CHICKEN] } as never);
    vi.spyOn(nutritionApi, "profile").mockResolvedValue(profile());
    vi.spyOn(nutritionApi, "tdee").mockResolvedValue(tdee());
    vi.spyOn(settingsApi, "settings").mockRejectedValue(new ApiError(502, "down"));
  });

  it("/nutrition shows the estimate and says when a proposal of targets waits", async () => {
    vi.spyOn(proposalsApi, "pending").mockResolvedValue(page([targetsProposal()]));
    renderWithIntl(<ToastProvider>{await NutritionPage({ searchParams: Promise.resolve({}) })}</ToastProvider>);
    expect(nutritionApi.tdee).toHaveBeenCalled();
    expect(screen.getByTestId("targets-estimate")).toHaveTextContent("You burn about 2,400 kcal a day");
    expect(screen.getByTestId("targets-card")).toHaveTextContent("A proposal for your targets waits.");
  });

  it("/nutrition: a waiting proposal for the program is not one for the targets", async () => {
    vi.spyOn(proposalsApi, "pending").mockResolvedValue(page([targetsProposal({ kind: "program" })]));
    renderWithIntl(<ToastProvider>{await NutritionPage({ searchParams: Promise.resolve({}) })}</ToastProvider>);
    expect(screen.getByTestId("targets-card")).not.toHaveTextContent("A proposal for your targets waits.");
  });

  it("/proposals reads the profile for the way back", async () => {
    vi.spyOn(proposalsApi, "pending").mockResolvedValue(page([]));
    vi.spyOn(proposalsApi, "page").mockResolvedValue(page([approved()]));
    vi.mocked(nutritionApi.profile).mockResolvedValue(profile({ kcal_target: 2150, protein_target_g: 130 }));
    renderWithIntl(<ToastProvider>{await ProposalsPage()}</ToastProvider>);
    expect(screen.getByRole("button", { name: "Go back to 2300 kcal" })).toBeInTheDocument();
  });

  it("/proposals without a profile has no way back", async () => {
    vi.spyOn(proposalsApi, "pending").mockResolvedValue(page([]));
    vi.spyOn(proposalsApi, "page").mockResolvedValue(page([approved()]));
    vi.mocked(nutritionApi.profile).mockRejectedValue(new ApiError(404, "profile not set"));
    renderWithIntl(<ToastProvider>{await ProposalsPage()}</ToastProvider>);
    expect(screen.queryByTestId("way-back")).toBeNull();
    expect(screen.getByTestId("proposal")).toHaveTextContent("Approved");
  });
});
