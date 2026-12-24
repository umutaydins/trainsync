import { useFormatter, useLocale, useTranslations } from "next-intl";

import { formatNumber } from "@/features/progress/format";
import { isTargetChange, type Proposal, type ProposalReason, type ProposedChange } from "@/features/proposals/types";
import { useChangeWords } from "@/features/training/components/program-changes";

/** `REPS_PAST` of `proposals/rules/exercises.py`: the reps past the plan that make an overperformance. */
export const REPS_PAST = 2;

/** One reason's part under its sentence: what the rule saw, and its changes. */
export interface ReasonPart {
  reason: number;
  saw: string;
  changes: ProposedChange[];
}

/** A sentence and the reasons that stand under it, as `_program` of `chat/proposal_messages.py` groups them. */
export interface Said {
  why: string;
  parts: ReasonPart[];
}

/** `5, 5, 4 · 5, 4, 4`: the sets of each session, the earlier one first. */
function sessions(reps: readonly (readonly number[])[]): string {
  return reps.map((session) => session.join(", ")).join(" · ");
}

/** The load last lifted at the place, for the reasons that propose another one (`working_kg`). */
function workingKg(reason: ProposalReason | undefined): number | null {
  switch (reason?.rule) {
    case "deload":
    case "overperformance":
    case "llm_draft":
      return reason.from_kg ?? null;
    case "stalled_lift":
      return reason.weight_kg;
    default:
      return null;
  }
}

/**
 * The words of a proposal as the bot writes them (`_Words` of `chat/proposal_messages.py`): the
 * title, one sentence per rule (`WHY_*`), what the rule saw (`SAW_*`) and a line per change. A
 * sentence claims what its rule checks and no more.
 */
export function useProposalWords(proposal: Proposal) {
  const t = useTranslations("proposals");
  const locale = useLocale();
  const format = useFormatter();
  const words = useChangeWords(proposal.exercises);
  const names = new Map(proposal.exercises.map((e) => [e.id, e.name]));
  const name = (id: number) => names.get(id) ?? "?";
  const kg = (value: number) => `${formatNumber(locale, value, 2)} kg`;
  const day = format.dateTime(new Date(`${proposal.review_date}T12:00:00Z`), { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

  function title(): string {
    if (proposal.kind === "nutrition") return t("cardTitle.nutrition", { date: day });
    return proposal.source === "llm" ? t("cardTitle.draft", { date: day }) : t("cardTitle.program", { date: day });
  }

  function why(reason: ProposalReason): string {
    switch (reason.rule) {
      case "stalled_lift":
        return reason.action === "reps" ? t("why.stalledReps") : t("why.stalledSwap");
      case "deload":
        return reason.trigger === "rpe" ? t("why.deloadRpe") : t("why.deloadMissed");
      case "deload_end":
        return t("why.deloadEnd");
      case "overperformance":
        return t("why.overperformance", { past: REPS_PAST });
      case "low_adherence": {
        const weeks = reason.weeks.map((week) => `${week.done}/${week.planned}`).join(", ");
        const days = reason.days_per_week;
        return reason.action === "shorter_sessions" ? t("why.shorterSessions", { weeks }) : t("why.fewerDays", { weeks, days, fewer: days - 1 });
      }
      case "goal_volume_cut":
        return t("why.volumeCut", { percent: formatNumber(locale, Math.abs(reason.strength_change_pct), 1) });
      case "template_switch":
        return t("why.templateSwitch", { name: name(reason.exercise_id) });
      case "volume_rebalance":
        return reason.weekly_sets < reason.bound ? t("why.fewSets", { bound: reason.bound }) : t("why.manySets", { bound: reason.bound });
      case "llm_draft":
        return t("why.draft");
      case "energy_target":
      case "protein_target":
        return "";
    }
  }

  /** The numbers of the rule that its sentence does not hold. */
  function saw(reason: ProposalReason): string {
    switch (reason.rule) {
      case "stalled_lift":
        return t("saw.topLoad", { load: kg(reason.weight_kg), reps: sessions(reason.reps) });
      case "deload":
        if (reason.trigger === "rpe" && reason.e1rm_kg && reason.average_rpe != null) {
          const [before = 0, after = 0] = reason.e1rm_kg;
          return t("saw.rpe", { before: kg(before), after: kg(after), rpe: formatNumber(locale, reason.average_rpe, 1) });
        }
        return t("saw.minimum", { minimum: reason.rep_min, reps: sessions(reason.reps) });
      case "overperformance":
        return t("saw.maximum", { maximum: reason.rep_max, reps: sessions(reason.reps) });
      case "volume_rebalance":
        return t("saw.sets", { muscle: t(`muscle.${reason.muscle}`), sets: String(reason.weekly_sets) });
      case "llm_draft":
        return t("saw.sets", { muscle: t(`muscle.${reason.muscle}`), sets: `${reason.weekly_sets_before} → ${reason.weekly_sets_after}` });
      default:
        return "";
    }
  }

  /** One change in one line: a place with its one part, any other change, or a target. */
  function line(change: ProposedChange): string {
    const entry = change.change;
    if (isTargetChange(entry)) {
      const unit = entry.type === "kcal_target_changed" ? "kcal" : "g";
      const key = entry.type === "kcal_target_changed" ? "kcal" : "protein";
      const after = `${entry.after} ${unit}`;
      return entry.before == null ? t(`targets.${key}New`, { after }) : t(`targets.${key}`, { before: `${entry.before} ${unit}`, after });
    }
    return words.line([entry], workingKg(proposal.reasons[change.reason]));
  }

  /** Reasons with the same sentence stand under one, in the order the sentences come up. */
  function said(): Said[] {
    const found = new Map<string, Said>();
    proposal.reasons.forEach((reason, index) => {
      const changes = proposal.changes.filter((change) => change.reason === index);
      const sentence = why(reason);
      const entry = found.get(sentence) ?? { why: sentence, parts: [] };
      entry.parts.push({ reason: index, saw: saw(reason), changes });
      found.set(sentence, entry);
    });
    return [...found.values()];
  }

  return { title, why, saw, line, said };
}
