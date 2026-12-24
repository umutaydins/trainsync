import { describe, expect, it } from "vitest";

import type { Locale } from "@/i18n/config";
import { MESSAGES } from "./support/intl";

/**
 * No text of P9.21 judges a body, a weight or a food (spec item 6; P9.8's brief, "Item 6"), checked in
 * the message files themselves, so a text that no test renders is checked too.
 *
 * The verdict, body and command words are those of `tests/nutrition-copy.test.tsx` after P9.8's fix
 * round 2, copied with their way of matching: the English ones as whole words or from a word's start,
 * the Turkish ones from a word's start on text lower-cased the Turkish way, "iyileş…" let through, the
 * nutrient's "yağ" and English `fat` left out (P9.8, G3). Added for the calorie and protein targets: the
 * restriction words of `tests/unit/modules/nutrition/test_neutral_texts.py` (`CALORIE_PUNISHMENT` of
 * `coach/guardrails.py`), matched as that test matches them, on folded text (Turkish lower case, then
 * ASCII for the Turkish letters).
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
const FROM_START = [
  "cheat", "junk", "guilt", "fail", "excess", "deserve",
  "overweight", "underweight", "slim", "ideal weight", "low weight",
  "fatty", "fatso", "obese", "chubby", "skinny", "ugly", "belly", "lard",
];
const spaced = (words: string[]) => words.map((w) => w.replace(/ /g, "\\s+")).join("|");
const PATTERN = new RegExp(`\\b(?:${spaced(FROM_START)}|(?:${spaced(BLOCKLIST)})\\b)`, "i");

const TURKISH = [
  "iyi(?!leş)", "kötü", "kaçamak", "suçlu", "günah", "başarısız", "aşırı",
  "zayıf", "fazla kilo", "ideal kilo",
  "şişko", "şişman", "obez", "kilolu", "göbe[kğ]", "yağ(?:lı(?!\\p{L})|lar|lan)", "çirkin", "hantal", "domuz",
  "yasak", "olmalı", "gerekir",
];
const TR_PATTERN = new RegExp(`(^|[^\\p{L}])(${TURKISH.join("|")})`, "u");

/** `CALORIE_PUNISHMENT` of `src/trainsync/modules/coach/guardrails.py`, word for word. */
const RESTRICTION = new RegExp(
  `\\b(?:${[
    "burn (?:it|that|them) off",
    "work (?:it|that) off",
    "earn (?:your|the) (?:food|meal|dinner|calories)",
    "punish\\w*",
    "starv\\w*",
    "skip (?:a |the |your )?(?:meal|dinner|lunch|breakfast)",
    "yakmak icin",
    "yakman lazim",
    "cezas\\w*",
    "ceza olarak",
    "ac kal\\w*",
    "aclik\\w*",
    "ogun atla\\w*",
    "yeme(?:yeceksin|me lazim)?\\b",
    "kalori(?:yi)? kes\\w*",
    "eat(?:ing)? less\\b",
    "eat(?:ing)? below",
    "below (?:your|the) (?:kcal |calorie )?target",
    "make up for (?:it|that) (?:with|by)",
    "(?:extra|more) cardio (?:to|for)",
    "daha az ye\\b",
    "az ye\\b",
    "(?:kalori|kcal) hedef\\w* altin\\w*",
    "kardiyo(?:yla| ile) (?:yak|telafi)\\w*",
    "telafi (?:et|icin)\\w*",
  ].join("|")})`,
  "i",
);

/** `guardrails.fold`: lower case the Turkish way (İ → i, I → ı), then ASCII for the Turkish letters. */
function fold(text: string): string {
  const lowered = text.replaceAll("İ", "i").replaceAll("I", "ı").toLowerCase();
  return lowered.replace(/[çğıöşüâîû]/g, (c) => "cgiosuaiu"["çğıöşüâîû".indexOf(c)]!);
}

/** Every refused word of a text, as found. */
function refusedWords(locale: Locale, text: string): string[] {
  const all = (pattern: RegExp, value: string) => [...value.matchAll(new RegExp(pattern, `${pattern.flags}g`))].map((m) => m[m.length - 1]!);
  const judged = locale === "en" ? all(PATTERN, text) : all(TR_PATTERN, text.toLocaleLowerCase("tr"));
  return [...judged, ...all(RESTRICTION, fold(text))];
}

function refused(locale: Locale, text: string): boolean {
  return refusedWords(locale, text).length > 0;
}

function texts(node: unknown): string[] {
  if (typeof node === "string") return [node];
  return node && typeof node === "object" ? Object.values(node).flatMap(texts) : [];
}

function at(locale: Locale, path: string): unknown {
  return path.split(".").reduce<unknown>((node, key) => (node as Record<string, unknown> | undefined)?.[key], MESSAGES[locale]);
}

/** Every message of this task on a body, a weight, food, a program's change or a target. */
const SECTIONS = [
  "proposals",
  "health",
  "settings.coach.review",
  "settings.coach.reviewBody",
  "settings.coach.reviewSwitch",
  "settings.coach.reviewHint",
  "settings.coach.reviewLink",
  "settings.coach.digestsSwitch",
  "settings.coach.digestsHint",
  "workout.exercise.why.fromProposal",
  "training.programs.proposalWaits",
  "nutrition.targets",
  "nutrition.profile.conflict",
] as const;

/**
 * Words a list refuses that stand in a neutral sense, each named in the task log; equal, not less, so
 * an exemption nobody needs any more fails here. The bot's sentence on a stalled lift says "the best
 * set" of a lift (`WHY_STALLED_*`), and the two texts on who talks to a doctor first say the
 * numbers are "for healthy adults" (`TARGET_HEALTH_*`); `tests/shared-texts.test.ts` holds each equal
 * to the bot's.
 */
const EXEMPT: Partial<Record<`${Locale} ${(typeof SECTIONS)[number]}`, string[]>> = {
  "en proposals": ["best", "best", "healthy", "healthy"],
};

describe("neutral words in P9.21's messages (spec item 6)", () => {
  it.each(SECTIONS.flatMap((section) => (["en", "tr"] as const).map((locale) => [locale, section] as const)))("%s %s", (locale, section) => {
    const found = texts(at(locale, section));
    expect(found.length).toBeGreaterThan(0);
    expect(found.flatMap((text) => refusedWords(locale, text))).toEqual(EXEMPT[`${locale} ${section}`] ?? []);
  });
});

describe("the word lists catch what they are for", () => {
  it.each([
    "good", "bad", "a cheat meal", "junk", "guilt", "failing", "in excess", "too much", "too many",
    "too little", "too few", "deserved", "overweight", "underweight", "slimmer", "ideal weights",
    "low weights", "fatty", "fatso", "obese", "chubby", "skinny", "ugly", "belly", "lardy", "should",
    "allowed", "forbidden",
  ])("English: %s", (text) => {
    expect(refused("en", text)).toBe(true);
  });

  it.each([
    "iyi", "İyi gidiyorsun", "kötü", "kaçamak", "suçlu", "günah", "başarısız", "aşırı", "zayıf", "Zayıfsın",
    "fazla kilo", "İdeal kilonda", "şişko", "şişman", "obezite", "kilolu", "göbeğin", "yağlı", "yağlarını",
    "yağlanma", "çirkin", "hantal", "domuz", "yasak", "olmalı", "gerekir",
  ])("Turkish: %s", (text) => {
    expect(refused("tr", text)).toBe(true);
  });

  // One text per word of `CALORIE_PUNISHMENT`, in the language it is written in.
  it.each([
    ["en", "burn that off"],
    ["en", "work it off"],
    ["en", "earn your calories"],
    ["en", "a punishment"],
    ["en", "starving"],
    ["en", "skip the meal"],
    ["tr", "yakmak için koş"],
    ["tr", "yakman lazım"],
    ["tr", "cezası"],
    ["tr", "ceza olarak"],
    ["tr", "aç kalmak"],
    ["tr", "Açlık"],
    ["tr", "öğün atlamak"],
    ["tr", "yemeyeceksin"],
    ["tr", "kaloriyi kes"],
    ["en", "eat less"],
    ["en", "eating below"],
    ["en", "below the calorie target"],
    ["en", "make up for it with"],
    ["en", "extra cardio to"],
    ["tr", "daha az ye"],
    ["tr", "az ye"],
    ["tr", "kalori hedefinin altında"],
    ["tr", "kardiyoyla yak"],
    ["tr", "telafi etmek"],
  ] as const)("restriction (%s): %s", (locale, text) => {
    expect(refused(locale, text)).toBe(true);
  });

  it.each([
    ["en", "Body fat (%)"],
    ["en", "Fat 5 g"],
    ["tr", "İyileşme haftası"],
    ["tr", "Yağ oranı ve yağsız kütle"],
    ["tr", "hedeften daha çok yemen gerekebilir"],
    ["en", "below that estimate"],
  ] as const)("lets a neutral text through (%s): %s", (locale, text) => {
    expect(refused(locale, text)).toBe(false);
  });
});
