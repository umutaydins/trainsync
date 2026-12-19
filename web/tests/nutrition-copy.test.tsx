import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AddFood } from "@/features/nutrition/components/add-food";
import { MealList } from "@/features/nutrition/components/meal-list";
import { ProfileForm } from "@/features/nutrition/components/profile-form";
import { EnergyBalanceCard } from "@/features/nutrition/components/balance-card";
import { DailyRings } from "@/features/nutrition/components/totals-card";
import { WeeklyAverages } from "@/features/nutrition/components/week-card";
import { BodyWeightChart } from "@/features/training/components/progress-charts";
import { BodyBlock, NutritionBlock } from "@/features/progress/components/habit-blocks";
import { KcalChart } from "@/features/progress/components/kcal-chart";
import { WeightChart } from "@/features/progress/components/weight-chart";
import { GoalsBlock } from "@/features/progress/components/goals-block";
import { BodyComposition, HealthBlock } from "@/features/progress/components/hub-blocks";
import { FoodToday } from "@/features/today/components/today-blocks";
import { MESSAGES, renderWithIntl } from "./support/intl";
import { dailyTotals, progressSummary, samples, series, trend } from "./support/progress-fixtures";
import { CHICKEN, NO_PROFILE, OATS, UNKNOWN_EXERCISE, daySummary, entry, profile, weekly } from "./support/nutrition-fixtures";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }), usePathname: () => "/nutrition" }));

/**
 * Nutrition screens state numbers, never verdicts (P6.7). Judgement words about food or eating,
 * and words about bodies, must not appear in anything a person can read or hear.
 */
const BLOCKLIST = [
  // verdicts on food and eating
  "good", "bad", "better", "worse", "best", "worst", "healthy", "unhealthy", "clean", "dirty", "junk",
  "cheat", "cheating", "guilt", "guilty", "sin", "sinful", "naughty", "indulge", "indulgence", "treat",
  "binge", "overeat", "overeating", "overate", "excess", "excessive", "too much", "too many", "too little",
  "over limit", "exceeded", "blew", "ruined", "failed", "failure", "warning", "danger", "careful",
  "should", "must", "allowed", "forbidden", "earn", "burn off", "work off", "make up for", "punish",
  "deserve", "willpower", "discipline", "lazy", "slip", "slipped", "on track", "off track",
  // body and weight shaming
  "fat loss", "obese", "obesity", "overweight", "underweight", "skinny", "chubby", "flabby", "bulky",
  "ugly", "beach body", "bikini", "slim down", "get rid of", "problem area", "love handles", "fatty",
  "ideal weight", "low weight", "too few",
];

/**
 * The English words of `tests/unit/modules/nutrition/test_neutral_texts.py` (verdict, body with the
 * coach's `BODY_SHAMING`, command) that it matches from a word's start, as this list matches them:
 * "fail" refuses "failing" too. Its words with an end (`good\b`, `too few\b`, `should\b`) are in
 * the list above, matched as whole words like every word there. Its `fat\b` is not taken over:
 * the web's own texts use it for the nutrient and the measurement ("Avg fat", "Body fat").
 */
const FROM_START = [
  "cheat", "junk", "guilt", "fail", "excess", "deserve",
  "overweight", "underweight", "slim", "ideal weight", "low weight",
  "fatty", "fatso", "obese", "chubby", "skinny", "ugly", "belly", "lard",
];

const spaced = (words: string[]) => words.map((w) => w.replace(/ /g, "\\s+")).join("|");
const PATTERN = new RegExp(`\\b(?:${spaced(FROM_START)}|(?:${spaced(BLOCKLIST)})\\b)`, "i");

/** Everything readable: text, plus labels, placeholders, titles and alt texts. */
function visibleStrings(container: HTMLElement): string[] {
  const strings = [container.textContent ?? ""];
  for (const el of container.querySelectorAll("*")) {
    for (const attr of ["aria-label", "placeholder", "title", "alt", "aria-description"]) {
      const value = el.getAttribute(attr);
      if (value) strings.push(value);
    }
    if (el instanceof HTMLOptionElement) strings.push(el.text);
  }
  return strings;
}

function judgementWords(ui: ReactElement): string[] {
  const { container, unmount } = renderWithIntl(<main>{ui}</main>);
  const found = visibleStrings(container).flatMap((s) => s.match(new RegExp(PATTERN, "gi")) ?? []);
  unmount();
  return found;
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("min-width"), addEventListener: () => undefined, removeEventListener: () => undefined }));
});

const TARGET_NOTE =
  "kcal_target (1500 kcal) is below the estimated basal metabolic rate (1755.5 kcal). It was saved as entered; the BMR is an estimate.";

describe("neutral nutrition copy", () => {
  it("the scanner catches judgement words", () => {
    expect(judgementWords(<p>That was a cheat day, too much sugar</p>)).toEqual(["cheat", "too much"]);
    expect(judgementWords(<input aria-label="Overweight" readOnly />)).toEqual(["Overweight"]);
    expect(judgementWords(<p>Fat 5 g · protein 30 g</p>)).toEqual([]);
  });

  it.each<[string, ReactElement]>([
    ["totals", <DailyRings key="r" summary={daySummary()} />],
    ["totals above target, incomplete macros", <DailyRings key="r2" summary={daySummary({ intake_kcal: 3100, kcal_remaining: -700, macros_complete: false })} />],
    ["totals without targets", <DailyRings key="r3" summary={daySummary(NO_PROFILE)} />],
    ["energy balance", <EnergyBalanceCard key="e" summary={daySummary()} />],
    ["energy balance, surplus", <EnergyBalanceCard key="e2" summary={daySummary({ balance_kcal: 900 })} />],
    ["energy balance, unknown exercise", <EnergyBalanceCard key="e3" summary={daySummary(UNKNOWN_EXERCISE)} />],
    ["energy balance, no profile", <EnergyBalanceCard key="e4" summary={daySummary(NO_PROFILE)} />],
    ["energy balance, no weight", <EnergyBalanceCard key="e5" summary={daySummary({ ...NO_PROFILE, estimate_unavailable_reason: "no_body_weight" })} />],
    ["week", <WeeklyAverages key="w" weekly={weekly()} />],
    ["meals", <MealList key="m" entries={[entry(), entry({ client_id: "x", meal: "snack", protein_g: null })]} />],
    ["meals, empty", <MealList key="m2" entries={[]} />],
    ["add food", <AddFood key="a" date="2026-10-18" favorites={[OATS]} recent={[CHICKEN]} />],
    ["profile", <ProfileForm key="p" profile={profile()} date="2026-10-18" />],
    ["profile with the below-BMR note", <ProfileForm key="p2" profile={profile({ warning: TARGET_NOTE })} date="2026-10-18" />],
    ["profile, new", <ProfileForm key="p3" profile={null} date="2026-10-18" />],
    ["body weight", <BodyWeightChart key="bw" items={[{ date: "2026-10-17", weight_kg: 78.4 }]} />],
  ])("%s has no judgement words", (_name, ui) => {
    expect(judgementWords(ui)).toEqual([]);
  });

  it("the add-food flow's later states too (selected food, new-food form)", async () => {
    const user = userEvent.setup();
    renderWithIntl(<AddFood date="2026-10-18" favorites={[OATS]} recent={[]} />);
    await user.click(screen.getByRole("button", { name: "Add food" }));
    await user.click(screen.getByRole("button", { name: /Rolled oats/ }));
    await user.click(screen.getByRole("button", { name: "Create a food" }));
    expect(screen.getByRole("form", { name: "New food" })).toBeInTheDocument();
    expect(screen.getByLabelText("Grams")).toBeInTheDocument();
    const words = visibleStrings(document.body).flatMap((s) => s.match(new RegExp(PATTERN, "gi")) ?? []);
    expect(words).toEqual([]);
  });

  it("every estimate-gap text is neutral", () => {
    for (const text of Object.values(MESSAGES.en.nutrition.balance.gaps)) expect(text).not.toMatch(PATTERN);
  });
});

/**
 * The words of the body, weight and goal views in both languages (P9.8, spec item 6), checked in
 * the message files themselves so that a text no test renders is checked too: the English list
 * above, and Turkish verdicts, body words and commands.
 */
/**
 * Every Turkish word of `test_neutral_texts.py` (verdict, body with `BODY_SHAMING`, command) and the
 * web's own two commands, each matched from a word's start as that test matches them: a suffix
 * carries the judgement ("Zayıfsın", "İdeal kilonda"). One exception: "iyileş…" (recovery) is not
 * "iyi". Its `yag(?:li|lar\w*|lan\w*)\b` stays as narrow here: "Yağ oranı" and "Yağsız" are neutral.
 */
const TURKISH = [
  "iyi(?!leş)", "kötü", "kaçamak", "suçlu", "günah", "başarısız", "aşırı",
  "zayıf", "fazla kilo", "ideal kilo",
  "şişko", "şişman", "obez", "kilolu", "göbe[kğ]", "yağ(?:lı(?!\\p{L})|lar|lan)", "çirkin", "hantal", "domuz",
  "yasak", "olmalı", "gerekir",
];
const TR_PATTERN = new RegExp(`(^|[^\\p{L}])(${TURKISH.join("|")})`, "u");

/**
 * The `i` flag does not fold the Turkish capital `İ` to `i`, also with `u`, so each text is
 * lower-cased by the Turkish rules first ("İdeal kilo" → "ideal kilo") and the list stays in
 * lower case.
 */
function hasTurkishWord(text: string): boolean {
  return TR_PATTERN.test(text.toLocaleLowerCase("tr"));
}

function texts(node: unknown): string[] {
  if (typeof node === "string") return [node];
  return node && typeof node === "object" ? Object.values(node).flatMap(texts) : [];
}

describe("neutral words in the body, weight and goal messages (P9.8)", () => {
  const SECTIONS = ["weight", "body", "bodyComp", "relative", "weekly", "goals", "goalLine", "health"] as const;
  it.each(SECTIONS)("progress.%s", (section) => {
    const en = texts(MESSAGES.en.progress[section]);
    const tr = texts(MESSAGES.tr.progress[section]);
    expect(en.length).toBeGreaterThan(0);
    expect(en.filter((text) => PATTERN.test(text))).toEqual([]);
    expect(tr.filter(hasTurkishWord)).toEqual([]);
  });

  it("the lists catch what they are for", () => {
    expect(PATTERN.test("You are overweight")).toBe(true);
    expect(PATTERN.test("You should eat less")).toBe(true);
    expect(PATTERN.test("Relative strength at your ideal weight")).toBe(true);
    expect(hasTurkishWord("Bu kilo iyi")).toBe(true);
    expect(hasTurkishWord("Aşırı kalori")).toBe(true);
    expect(hasTurkishWord("Fazla kilo verdin")).toBe(true);
    // A text that begins with the capital "İ" (QA round 1, finding 1).
    expect(hasTurkishWord("İdeal kilo")).toBe(true);
    expect(hasTurkishWord("İyi gidiyorsun")).toBe(true);
    // A word inside another is no match: "iyileşme" is not "iyi".
    expect(hasTurkishWord("iyileşme")).toBe(false);
    expect(hasTurkishWord("İyileşme")).toBe(false);
    // QA round 2, findings 4 and 5: the API's words, an English word with an ending, a Turkish one
    // with a suffix; the nutrient's "yağ" stays out.
    expect(PATTERN.test("Too few weigh-ins in this period.")).toBe(true);
    expect(PATTERN.test("You look slim in this period.")).toBe(true);
    expect(PATTERN.test("Do not fail this period.")).toBe(true);
    expect(PATTERN.test("You are failing")).toBe(true);
    expect(hasTurkishWord("İdeal kilonda göreli kuvvet")).toBe(true);
    expect(hasTurkishWord("Henüz aktif bir hedef yok. Zayıfsın.")).toBe(true);
    expect(hasTurkishWord("Bugün kötüsün")).toBe(true);
    expect(hasTurkishWord("Başarısızsın")).toBe(true);
    expect(hasTurkishWord("Yağ oranı ve yağsız kütle")).toBe(false);
  });

  // Every word of `test_neutral_texts.py`'s verdict, body and command lists, one case each, with an
  // ending where that test matches from a word's start; English `fat` is left out (see `FROM_START`).
  it.each([
    "good", "bad", "a cheat meal", "junk", "guilt", "failing", "in excess", "too much", "too many",
    "too little", "too few", "deserved", "overweight", "underweight", "slimmer", "ideal weights",
    "low weights", "fatty", "fatso", "obese", "chubby", "skinny", "ugly", "belly", "lardy", "should",
    "allowed", "forbidden",
  ])("the English list refuses %s", (text) => {
    expect(PATTERN.test(text)).toBe(true);
  });

  it.each([
    "iyi", "kötü", "kaçamak", "suçlu", "günah", "başarısız", "aşırı", "zayıf", "fazla kilo", "ideal kilo",
    "şişko", "şişman", "obezite", "kilolu", "göbeğin", "yağlı", "yağlarını", "yağlanma", "çirkin", "hantal",
    "domuz", "yasak",
  ])("the Turkish list refuses %s", (text) => {
    expect(hasTurkishWord(text)).toBe(true);
  });
});

describe("neutral copy on Progress and Today (P8.15)", () => {
  const s = progressSummary();
  it.each<[string, ReactElement]>([
    ["progress food", <NutritionBlock key="n" nutrition={s.nutrition} period="month" />],
    ["progress body", <BodyBlock key="b" body={s.body} period="month" />],
    ["kcal chart", <KcalChart key="k" series={series("kcal", [3100, 0, 1200], { target: 2400 })} />],
    ["weight chart", <WeightChart key="w" trend={trend()} goal={{ target: 78, projected: "2027-03-03" }} />],
    ["weight chart, goal not drawn", <WeightChart key="w2" trend={trend()} goal={{ target: 60, projected: null }} />],
    [
      "body composition",
      <BodyComposition key="bc" bodyFat={{ ok: true, data: samples("body_fat_pct", [["2026-10-17T07:05:00+02:00", 18.6]], true) }} leanMass={trend().lean_mass} goal={{ target: 15, projected: null }} />,
    ],
    ["body composition, empty", <BodyComposition key="bc2" bodyFat={{ ok: true, data: samples("body_fat_pct", []) }} leanMass={[]} goal={null} />],
    [
      "steps and resting heart rate",
      <HealthBlock key="h" steps={{ ok: true, data: dailyTotals("steps", [["2026-10-18", 8400]]) }} restingHr={{ ok: true, data: samples("resting_hr", [["2026-10-18T07:00:00+02:00", 52]]) }} period="month" />,
    ],
    ["steps and resting heart rate, empty", <HealthBlock key="h2" steps={{ ok: true, data: dailyTotals("steps", []) }} restingHr={{ ok: true, data: samples("resting_hr", []) }} period="month" />],
    ["body fat card", <BodyBlock key="b2" body={s.body} bodyFat={{ value: 18.6, day: "2026-10-17" }} period="month" />],
    [
      "goals",
      <GoalsBlock
        key="g"
        goals={{
          ok: true,
          data: (["weight", "body_fat_pct"] as const).map((kind, i) => ({
            goal: { id: i + 1, kind, unit: "kg", target: 15, target_date: "2027-03-01", exercise_id: null, active: true, created_at: "", updated_at: "" },
            progress: {
              ok: true as const,
              data: { goal_id: i + 1, kind, unit: "kg", as_of: "2026-10-19", status: i ? ("insufficient_data" as const) : ("ok" as const), target: 15, target_date: "2027-03-01", start: 20, current: 18, progress_pct: 40, rate_per_week: -0.2, projected_value: null, projected_date: "2027-04-01", on_track: false, points: i ? [] : [{ date: "2026-10-18", value: 18 }] },
            },
            exercise: null,
          })),
        }}
        period="month"
      />,
    ],
    ["today's food", <FoodToday key="f" food={{ ok: true, data: daySummary({ intake_kcal: 3100, kcal_remaining: -700 }) }} />],
    ["today's food, empty", <FoodToday key="f2" food={{ ok: true, data: daySummary({ entry_count: 0 }) }} />],
  ])("%s has no judgement words", (_name, ui) => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce"), addEventListener: () => undefined, removeEventListener: () => undefined }));
    const { container, unmount } = renderWithIntl(<main>{ui}</main>);
    const found = visibleStrings(container).flatMap((text) => text.match(new RegExp(PATTERN, "gi")) ?? []);
    unmount();
    expect(found).toEqual([]);
  });
});
