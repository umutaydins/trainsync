"use client";

import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import type { TargetKey } from "@/features/nutrition/profile";
import { takeBack } from "@/features/nutrition/profile-save";
import type { Profile } from "@/features/nutrition/types";
import { type Proposal, type TargetChange, isTargetChange } from "@/features/proposals/types";

/** `proposals/nutrition/targets.py`: the least share of the estimate, the most, the weekly loss, the step. */
const LEAST_OF_TDEE_PCT = 75;
const MOST_OF_TDEE_PCT = 115;
const MAX_LOSS_PER_10K = 75;
const STEP_KCAL = 150;

const KEY_OF = { kcal_target_changed: "kcal_target", protein_target_changed: "protein_target_g" } as const satisfies Record<TargetChange["type"], TargetKey>;

type Reason = Proposal["reasons"][number];
type EnergyReason = Extract<Reason, { rule: "energy_target" }>;
type ProteinReason = Extract<Reason, { rule: "protein_target" }>;

/** Half up to a whole number, as `_whole` of `proposals/nutrition/explanation.py`. */
const whole = (value: number) => Math.round(value);

/** `round_value(MAX_LOSS * trend_kg)`: 0.75 % of the trend weight, half up to 0.01 kg, in whole hundredths. */
export function weeklyLossKg(trendKg: number): number {
  const hundredths = Math.round(trendKg * 100);
  return Math.floor((MAX_LOSS_PER_10K * hundredths + 5000) / 10000) / 100;
}

/**
 * Why each target of a proposal is proposed, as the bot writes it (`targets_text` of
 * `proposals/nutrition/explanation.py`): the calories with the estimate, each limit that moved the
 * number and the log's gaps; the protein with its range. What the goal alone would ask for
 * (`aimed_kcal`) is never shown (spec item 10).
 */
export function useTargetParagraphs(proposal: Proposal): { key: TargetKey; text: string }[] {
  const t = useTranslations("proposals.targets");
  const general = useTranslations("nutrition.targets");
  const locale = useLocale();
  /** Without zeros at the end, with the language's mark (`_number`). */
  const plain = (value: number) => (locale === "tr" ? String(value).replace(".", ",") : String(value));
  const kcal = (value: number) => `${whole(value)} kcal`;

  function limit(name: EnergyReason["limits"][number], change: TargetChange, reason: EnergyReason): string {
    switch (name) {
      case "bmr":
        return t("limit.bmr", { value: kcal(reason.bmr_kcal) });
      case "least_intake":
        return t("limit.least_intake");
      case "deficit":
        return t("limit.deficit", { percent: 100 - LEAST_OF_TDEE_PCT });
      case "weekly_loss":
        return t("limit.weekly_loss", { value: `${plain(weeklyLossKg(reason.trend_kg))} kg` });
      case "no_deficit":
        return t("limit.no_deficit");
      case "surplus":
        return t("limit.surplus", { percent: MOST_OF_TDEE_PCT - 100 });
      case "step": {
        // The step gives way to a floor or the ceiling, and then the target moved by more.
        const step = `${STEP_KCAL} kcal`;
        const base = change.before ?? reason.mean_intake_kcal;
        if (Math.abs(change.after - base) > STEP_KCAL) return t("limit.step_passed", { step });
        if (change.before == null) return t("limit.first_step", { step, logged: kcal(base) });
        return t("limit.step", { step, before: kcal(base) });
      }
    }
  }

  function calories(change: TargetChange, reason: EnergyReason): string {
    const estimate = whole(reason.tdee_kcal);
    const distance = change.after - estimate;
    const numbers = { estimate: `${estimate} kcal`, target: `${change.after} kcal` };
    const target = distance === 0 ? t("same", numbers) : t(distance < 0 ? "below" : "above", { ...numbers, distance: `${Math.abs(distance)} kcal` });
    return [t("basis"), target, ...reason.limits.map((name) => limit(name, change, reason)), general("logGaps"), general("logMore")].join(" ");
  }

  function protein(change: TargetChange, reason: ProteinReason): string {
    return t("proteinWhy", { target: `${change.after} g`, low: `${plain(reason.low_g)} g`, high: `${plain(reason.high_g)} g`, counted: `${plain(reason.weight_kg)} kg` });
  }

  return proposal.changes.flatMap(({ change, reason: index }): { key: TargetKey; text: string }[] => {
    if (!isTargetChange(change)) return [];
    const reason = proposal.reasons[index];
    if (change.type === "kcal_target_changed" && reason?.rule === "energy_target") return [{ key: KEY_OF[change.type], text: calories(change, reason) }];
    if (change.type === "protein_target_changed" && reason?.rule === "protein_target") return [{ key: KEY_OF[change.type], text: protein(change, reason) }];
    return [];
  });
}

/**
 * Under a proposal of targets: why each is proposed and, before the approval, who should talk to a
 * doctor or a dietitian first, beside the calories and beside the protein (research
 * `energy-deficit-limits.md` and `weight-change-rate-and-protein.md`, item 9), and what a target does
 * not know (ADR 0046). The bot's words (`TARGET_*` of `coach/packs/neutral.py`).
 */
export function TargetNotes({ proposal }: { proposal: Proposal }) {
  const t = useTranslations("proposals.targets");
  const general = useTranslations("nutrition.targets");
  const paragraphs = useTargetParagraphs(proposal);
  const pending = proposal.status === "pending";
  const calories = paragraphs.some((p) => p.key === "kcal_target");
  return (
    <div className="flex flex-col gap-3 text-sm" data-testid="target-notes">
      {paragraphs.map(({ key, text }) => (
        <div key={key} className="flex flex-col gap-2">
          <p>{text}</p>
          {pending ? (
            <p role="note" className="rounded-control border border-border bg-surface-2 p-3" data-testid={`target-health-${key}`}>
              {key === "kcal_target" ? t("healthCalories") : t("healthProtein")}
            </p>
          ) : null}
        </div>
      ))}
      {pending && calories ? (
        <>
          <p className="text-muted">{general("lag")}</p>
          <p className="text-muted">{general("stays")}</p>
        </>
      ) : null}
    </div>
  );
}

/**
 * The way back of an approved target proposal (spec item 10): one button per change it applied,
 * shown while the profile's target is still what the approval wrote. One tap sends the change's
 * `before` (`takeBack`); a target changed since is left as it is.
 */
export function WayBack({ proposal, profile, onProfile }: { proposal: Proposal; profile: Profile | null; onProfile: (profile: Profile | null) => void }) {
  const t = useTranslations("proposals.targets");
  const states = useTranslations("common.states");
  const failedText = useTranslations("proposals.errors")("failed");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  if (proposal.kind !== "nutrition" || proposal.status !== "approved") return null;
  const changes = proposal.changes.flatMap(({ change, applied }) => (applied && isTargetChange(change) && profile?.[KEY_OF[change.type]] === change.after ? [change] : []));

  async function back(change: TargetChange) {
    setBusy(true);
    setNotice(null);
    const result = await takeBack(KEY_OF[change.type], change.after, change.before ?? null);
    setBusy(false);
    if (result.kind === "failed") return setNotice(result.status === 0 || result.status === 502 || result.status === 504 ? states("backendDown") : failedText);
    onProfile(result.profile);
    setNotice(result.kind === "done" ? t("backDone") : t("moved"));
  }

  const label = (change: TargetChange) => {
    const kcal = change.type === "kcal_target_changed";
    if (change.before == null) return kcal ? t("removeKcal") : t("removeProtein");
    return t("back", { before: `${change.before} ${kcal ? "kcal" : "g"}` });
  };

  if (changes.length === 0 && notice === null) return null;
  return (
    <div className="flex flex-col gap-2" data-testid="way-back">
      {changes.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {changes.map((change) => (
            <Button key={change.type} type="button" variant="outline" disabled={busy} onClick={() => void back(change)}>
              {label(change)}
            </Button>
          ))}
        </div>
      ) : null}
      <p role="status" className="text-sm font-medium">
        {notice}
      </p>
    </div>
  );
}
