import { readFileSync } from "node:fs";
import { join } from "node:path";

import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import type { Locale } from "@/i18n/config";
import { MESSAGES } from "./support/intl";

/**
 * The web says what the bot says (P9.8's brief, Fixed 4; P9.21): every text of the bot's neutral pack
 * (`src/trainsync/modules/coach/packs/neutral.py`) that the web shows too is compared with the web's
 * message, both filled with the same values, in both languages, so the two cannot drift apart.
 */
const NEUTRAL = readFileSync(join(process.cwd(), "..", "src", "trainsync", "modules", "coach", "packs", "neutral.py"), "utf8");

/** One Python string literal from `at`: its text and where it ends. */
function literal(source: string, at: number): [string, number] {
  const quote = source[at]!;
  let text = "";
  let i = at + 1;
  while (source[i] !== quote) {
    if (source[i] === "\\") {
      const next = source[i + 1]!;
      text += next === "n" ? "\n" : next;
      i += 2;
    } else {
      text += source[i];
      i += 1;
    }
  }
  return [text, i + 1];
}

/** The texts of one language's mapping (`_EN` or `_TR`), by the key's name: literals side by side are one text. */
function pack(name: "_EN" | "_TR"): Map<string, string> {
  const start = NEUTRAL.indexOf(`\n${name}: Mapping[NeutralKey, str] = {`);
  const end = NEUTRAL.indexOf("\n}\n", start);
  expect(start).toBeGreaterThan(0);
  const body = NEUTRAL.slice(start, end);
  const texts = new Map<string, string>();
  for (const match of body.matchAll(/^ {4}NeutralKey\.([A-Z0-9_]+): /gm)) {
    let i = match.index + match[0].length;
    let text = "";
    for (;;) {
      while (/[\s(]/.test(body[i]!)) i += 1;
      if (body[i] === "#") {
        i = body.indexOf("\n", i);
        continue;
      }
      if (body[i] !== '"' && body[i] !== "'") break;
      const [part, next] = literal(body, i);
      text += part;
      i = next;
    }
    texts.set(match[1]!, text);
  }
  return texts;
}

const BOT = { en: pack("_EN"), tr: pack("_TR") } as const;

/** The bot's template filled: every `{field}` becomes `«field»`. */
function bot(locale: Locale, key: string): string {
  const text = BOT[locale].get(key);
  expect(text, `${key} in neutral.py`).toBeDefined();
  return text!.replace(/\{(\w+)\}/g, "«$1»");
}

/** The web's message filled with the same `«field»` values. */
function web(locale: Locale, path: string, fields: readonly string[]): string {
  const t = createTranslator({ locale, messages: MESSAGES[locale] });
  return t(path as never, Object.fromEntries(fields.map((field) => [field, `«${field}»`])) as never);
}

function fieldsOf(key: string): string[] {
  return [...new Set([...BOT.en.get(key)!.matchAll(/\{(\w+)\}/g)].map((m) => m[1]!))];
}

/** [the bot's key, the web's message]: the same text. */
const SAME: readonly (readonly [string, string])[] = [
  // a program's proposal: one sentence per rule, what the rule saw, the muscles (P9.21, part 6)
  ["WHY_STALLED_REPS", "proposals.why.stalledReps"],
  ["WHY_STALLED_SWAP", "proposals.why.stalledSwap"],
  ["WHY_DELOAD_RPE", "proposals.why.deloadRpe"],
  ["WHY_DELOAD_MISSED", "proposals.why.deloadMissed"],
  ["WHY_DELOAD_END", "proposals.why.deloadEnd"],
  ["WHY_OVERPERFORMANCE", "proposals.why.overperformance"],
  ["WHY_FEWER_DAYS", "proposals.why.fewerDays"],
  ["WHY_SHORTER_SESSIONS", "proposals.why.shorterSessions"],
  ["WHY_VOLUME_CUT", "proposals.why.volumeCut"],
  ["WHY_TEMPLATE_SWITCH", "proposals.why.templateSwitch"],
  ["WHY_FEW_SETS", "proposals.why.fewSets"],
  ["WHY_MANY_SETS", "proposals.why.manySets"],
  ["WHY_DRAFT", "proposals.why.draft"],
  ["SAW_TOP_LOAD", "proposals.saw.topLoad"],
  ["SAW_MINIMUM", "proposals.saw.minimum"],
  ["SAW_MAXIMUM", "proposals.saw.maximum"],
  ["SAW_SETS", "proposals.saw.sets"],
  ...(["chest", "back", "shoulders", "biceps", "triceps", "forearms", "quads", "hamstrings", "glutes", "calves", "core"] as const).map(
    (muscle) => [`MUSCLE_${muscle.toUpperCase()}`, `proposals.muscle.${muscle}`] as const,
  ),
  // a change of a program, in the inbox and the version history (P9.8, part 5)
  ["CHANGE_PLACE", "training.changes.place"],
  ["CHANGE_DAY", "training.changes.day"],
  ["CHANGE_SETS", "training.changes.sets"],
  ["CHANGE_REPS", "training.changes.reps"],
  ["CHANGE_REST", "training.changes.rest"],
  ["CHANGE_LOAD", "training.changes.load"],
  ["CHANGE_LOAD_NEW", "training.changes.loadNew"],
  ["CHANGE_LOAD_NONE", "training.changes.loadNone"],
  ["CHANGE_PROGRESSION", "training.changes.progression"],
  ["CHANGE_SWAP", "training.changes.swap"],
  ["CHANGE_ADD", "training.changes.add"],
  ["CHANGE_REMOVE", "training.changes.remove"],
  ["CHANGE_ORDER", "training.changes.order"],
  ["CHANGE_DAY_ADD", "training.changes.dayAdd"],
  ["CHANGE_DAY_REMOVE", "training.changes.dayRemove"],
  ["CHANGE_DAY_NAME", "training.changes.dayName"],
  ["CHANGE_DAY_TIME", "training.changes.dayTime"],
  ["CHANGE_NAME", "training.changes.name"],
  ["CHANGE_GOAL", "training.changes.goal"],
  ["CHANGE_WEEKS", "training.changes.weeks"],
  ["AIM_STRENGTH", "training.changes.aim.strength"],
  ["AIM_HYPERTROPHY", "training.changes.aim.hypertrophy"],
  ["AIM_GENERAL", "training.changes.aim.general"],
  // a target's change, and why an approval was refused (P9.21, part 6)
  ["TARGETS_KCAL", "proposals.targets.kcal"],
  ["TARGETS_KCAL_NEW", "proposals.targets.kcalNew"],
  ["TARGETS_PROTEIN", "proposals.targets.protein"],
  ["TARGETS_PROTEIN_NEW", "proposals.targets.proteinNew"],
  ["PROPOSAL_STALE", "proposals.errors.stale"],
  ["PROPOSAL_NO_FIT", "proposals.errors.noFit"],
  // why a target is proposed, its limits, and what a target does not know (P9.21, part 7)
  ["TARGET_BASIS", "proposals.targets.basis"],
  ["TARGET_BELOW", "proposals.targets.below"],
  ["TARGET_ABOVE", "proposals.targets.above"],
  ["TARGET_SAME", "proposals.targets.same"],
  ...(["bmr", "least_intake", "deficit", "weekly_loss", "no_deficit", "surplus", "step", "first_step", "step_passed"] as const).map(
    (limit) => [`TARGET_LIMIT_${limit.toUpperCase()}`, `proposals.targets.limit.${limit}`] as const,
  ),
  ["TARGET_PROTEIN", "proposals.targets.proteinWhy"],
  ["TARGET_HEALTH_CALORIES", "proposals.targets.healthCalories"],
  ["TARGET_HEALTH_PROTEIN", "proposals.targets.healthProtein"],
  ["TARGET_LOG_GAPS", "nutrition.targets.logGaps"],
  ["TARGET_LAG", "nutrition.targets.lag"],
  ["TARGET_STAYS", "nutrition.targets.stays"],
  // a goal's name (P9.8, part 3)
  ["GOAL_SCALE", "progress.goals.name.weight"],
  ["GOAL_FAT_SHARE", "progress.goals.name.body_fat_pct"],
  ["GOAL_E1RM", "progress.goals.name.e1rm"],
  ["GOAL_VOLUME", "progress.goals.name.weekly_volume"],
  ["GOAL_RUNNING", "progress.goals.name.running_km"],
];

describe("the web says what the bot says (neutral.py)", () => {
  it("reads the bot's texts in both languages", () => {
    expect(BOT.en.size).toBeGreaterThan(150);
    expect([...BOT.en.keys()].sort()).toEqual([...BOT.tr.keys()].sort());
    // Literals side by side are one text, an escaped quote is the quote.
    expect(BOT.en.get("SAFETY_PAIN")).toBe(
      "That sounds like pain or illness. No training through it: rest, and see a doctor if it is sharp, in your chest, makes you dizzy or does not go away.",
    );
    expect(BOT.en.get("EAT_NOT_FOUND")).toBe('No food matches "{query}". Add it on the web, then try again.');
    expect(BOT.tr.get("EAT_NOT_FOUND")).toBe(`"{query}" ile eşleşen yiyecek yok. Önce web'de ekle, sonra tekrar dene.`);
    expect(BOT.en.get("HELP_NUTRITION")).toContain("e.g. /eat oats 60\n/kcal: today's intake and macros\n");
  });

  it.each(SAME.flatMap(([key, path]) => (["en", "tr"] as const).map((locale) => [locale, key, path] as const)))("%s %s = %s", (locale, key, path) => {
    expect(web(locale, path, fieldsOf(key))).toBe(bot(locale, key));
  });

  it.each(["en", "tr"] as const)("a goal's line as the bot writes it, without its emoji (%s)", (locale) => {
    const name = "«name»: ";
    const goal = (path: string, fields: string[]) => web(locale, `progress.goals.${path}`, fields);
    expect(`🎯 ${name}${goal("value", ["current", "target"])}`).toBe(bot(locale, "GOAL"));
    expect(`🎯 ${name}${goal("value", ["current", "target"])}, ${goal("part", ["percent"])}`).toBe(bot(locale, "GOAL_PART"));
    expect(`🎯 ${name}${goal("reached", ["current", "target"])}`).toBe(bot(locale, "GOAL_REACHED"));
  });
});
