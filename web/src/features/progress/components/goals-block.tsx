import { useTranslations } from "next-intl";
import Link from "next/link";

import { Block, BlockEmpty, BlockFailure } from "@/features/progress/components/block";
import { GoalRow } from "@/features/progress/components/goal-row";
import type { GoalCard } from "@/features/progress/goals";
import type { Period } from "@/features/progress/types";
import type { Loaded } from "@/lib/api";

const LINK = "text-sm font-semibold text-accent-ink underline underline-offset-2";

/** `/progress`: the active goals with their bars, and the way to the goals page. */
export function GoalsBlock({ goals, period }: { goals: Loaded<GoalCard[]>; period: Period }) {
  const t = useTranslations("progress.goals");
  const active = goals.ok ? goals.data.filter((c) => c.goal.active) : [];
  return (
    <Block
      id="goals"
      title={t("title")}
      period={period}
      action={
        <Link href="/progress/goals" className={LINK}>
          {active.length > 0 ? t("all") : t("set")}
        </Link>
      }
    >
      {!goals.ok ? (
        <BlockFailure error={goals.error} />
      ) : active.length === 0 ? (
        <BlockEmpty testId="goals-empty">{t("empty")}</BlockEmpty>
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {active.map((card) => (
            <GoalRow key={card.goal.id} card={card} />
          ))}
        </ul>
      )}
    </Block>
  );
}
