import type { DiffEntry, ProgramVersion } from "@/features/training/types";

/** A change of the dose of one planned exercise: its sets, reps, rest, start weight or progression. */
export type Dosed = Extract<DiffEntry, { type: "sets_changed" | "reps_changed" | "rest_changed" | "weight_changed" | "progression_changed" }>;

const DOSED: ReadonlySet<DiffEntry["type"]> = new Set(["sets_changed", "reps_changed", "rest_changed", "weight_changed", "progression_changed"]);

export function isDosed(entry: DiffEntry): entry is Dosed {
  return DOSED.has(entry.type);
}

/**
 * The lines of a diff as the bot writes them (`lines` in `chat/proposal_messages.py`): what changes
 * in the dose of one planned exercise stands in one line; every other change has a line of its own.
 */
export type ChangeLine = { kind: "place"; day: number; exerciseId: number; entries: Dosed[] } | { kind: "other"; entry: Exclude<DiffEntry, Dosed> };

export function changeLines(changes: readonly DiffEntry[]): ChangeLine[] {
  const lines: ChangeLine[] = [];
  for (const entry of changes) {
    const last = lines[lines.length - 1];
    if (!isDosed(entry)) {
      lines.push({ kind: "other", entry: entry as Exclude<DiffEntry, Dosed> });
    } else if (last?.kind === "place" && last.day === entry.day_index && last.exerciseId === entry.exercise_id && last.entries[0]?.position === entry.position) {
      last.entries.push(entry);
    } else {
      lines.push({ kind: "place", day: entry.day_index, exerciseId: entry.exercise_id, entries: [entry] });
    }
  }
  return lines;
}

/** The rules of the weekly review, whose ids an engine version's reason holds (`version_reason`). */
export const RULE_IDS = [
  "deload",
  "deload_end",
  "stalled_lift",
  "overperformance",
  "low_adherence",
  "goal_volume_cut",
  "template_switch",
  "volume_rebalance",
  "llm_draft",
] as const;
export type RuleId = (typeof RULE_IDS)[number];

/**
 * A version's reason as parts: for a version of the weekly review or of a draft, its rule ids (`,
 * `-joined by `version_reason` in `proposals/changes.py`), each a known id or an unknown one shown
 * as it is; for the user's own version, the text they gave.
 */
export type ReasonPart = { rule: RuleId } | { text: string };

export function reasonParts(version: Pick<ProgramVersion, "change_source" | "reason">): ReasonPart[] {
  const reason = version.reason?.trim();
  if (!reason) return [];
  if (version.change_source === "user") return [{ text: reason }];
  return reason
    .split(",")
    .map((id) => id.trim())
    .filter(Boolean)
    .map((id) => ((RULE_IDS as readonly string[]).includes(id) ? { rule: id as RuleId } : { text: id }));
}
