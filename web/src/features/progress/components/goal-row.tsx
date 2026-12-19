import { useLocale, useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { formatDay, formatNumber } from "@/features/progress/format";
import { type GoalCard, type GoalKind, WEEKLY_KINDS, goalState } from "@/features/progress/goals";

/** A goal's value in its unit: `82.4 kg`, `18.5%` (`%18,5` in Turkish), `12,400 kg`, `21.5 km`. */
export function useGoalAmount(): (kind: GoalKind, value: number) => string {
  const t = useTranslations("progress.goals.amount");
  const locale = useLocale();
  return (kind, value) => {
    const number = formatNumber(locale, value, kind === "weekly_volume" ? 0 : 2);
    if (kind === "body_fat_pct") return t("pct", { value: number });
    return kind === "running_km" ? t("km", { value: number }) : t("kg", { value: number });
  };
}

/** The goal's name as the bot's weekly message gives it (`GOAL_SCALE`, `GOAL_E1RM`, …). */
export function useGoalName(): (card: Pick<GoalCard, "goal" | "exercise">) => string {
  const t = useTranslations("progress.goals.name");
  return ({ goal, exercise }) => (goal.kind === "e1rm" ? t("e1rm", { name: exercise ?? "?" }) : t(goal.kind));
}

/**
 * One goal: its name, where it stands against its target, the bar of the way (or why there is
 * none), the projection and the target date. The state follows the bot's rule (`goalState`).
 */
export function GoalRow({ card, actions }: { card: GoalCard; actions?: ReactNode }) {
  const t = useTranslations("progress.goals");
  const locale = useLocale();
  const amount = useGoalAmount();
  const name = useGoalName()(card);
  const { goal, progress } = card;
  const day = (value: string) => formatDay(locale, value, { day: "numeric", month: "short", year: "numeric" });

  let body: ReactNode;
  if (!goal.active) {
    body = <p className="text-sm text-muted">{t("target", { target: amount(goal.kind, goal.target) })}</p>;
  } else if (progress === null || !progress.ok) {
    body = <p className="text-sm text-muted">{t("failed")}</p>;
  } else {
    const p = progress.data;
    const state = goalState(p);
    const share = state.state === "reached" ? 100 : state.state === "part" ? state.percent : null;
    body = (
      <>
        {state.state === "none" ? (
          <p className="text-sm text-muted" data-testid="goal-none">
            {t(WEEKLY_KINDS.has(goal.kind) ? "noneWeekly" : "none")} {t("target", { target: amount(goal.kind, p.target) })}
          </p>
        ) : (
          <p className="text-sm tabular-nums">
            {state.state === "reached"
              ? t("reached", { current: amount(goal.kind, p.current ?? 0), target: amount(goal.kind, p.target) })
              : t("value", { current: amount(goal.kind, p.current ?? 0), target: amount(goal.kind, p.target) })}
          </p>
        )}
        {share !== null ? (
          <div className="flex items-center gap-3">
            <div
              role="progressbar"
              aria-label={t("barLabel", { name })}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={share}
              data-state={state.state}
              className="h-2 flex-1 overflow-hidden rounded-full bg-surface-2"
            >
              <div className="h-full rounded-full bg-accent" style={{ width: `${share}%` }} />
            </div>
            {state.state === "part" ? (
              <span className="shrink-0 text-xs font-semibold tabular-nums">{t("part", { percent: state.percent })}</span>
            ) : null}
          </div>
        ) : null}
        {state.state === "part" && p.projected_date ? (
          <p className="text-xs text-muted" data-testid="goal-projection">
            {t("projection", { date: day(p.projected_date) })}
          </p>
        ) : null}
        {state.state !== "none" && state.state !== "reached" && p.status === "insufficient_data" ? (
          <p className="text-xs text-muted">{t("insufficient")}</p>
        ) : null}
      </>
    );
  }

  return (
    <li className="flex flex-col gap-2 py-3 first:pt-0 last:pb-0" data-testid="goal" data-goal-id={goal.id}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">{name}</h3>
        {goal.active ? null : <Badge>{t("ended")}</Badge>}
      </div>
      {body}
      {goal.target_date ? (
        <p className="text-xs text-muted">{t("by", { date: day(goal.target_date) })}</p>
      ) : null}
      {actions}
    </li>
  );
}
