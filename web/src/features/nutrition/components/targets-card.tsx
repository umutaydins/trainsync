import Link from "next/link";
import { useTranslations } from "next-intl";

import { Card, CardHeader, CardTitle } from "@/components/ui/card";
import type { Tdee } from "@/features/nutrition/types";
import { useNutritionFormat } from "@/features/nutrition/use-nutrition-format";
import type { Loaded } from "@/lib/api";

/**
 * The calorie and protein targets card of `/nutrition`, for everybody (P9.21, spec item 10): the
 * estimate of `GET /v1/nutrition/tdee` or what it still needs (never a judgement), and what any target
 * does not know, in the bot's words (`TARGET_*` of `coach/packs/neutral.py`). It never says why this
 * user got no proposal (ADR 0046, "No reason is given for silence").
 */
export function TargetsCard({ tdee, waiting }: { tdee: Loaded<Tdee>; waiting: boolean }) {
  const t = useTranslations("nutrition.targets");
  const fmt = useNutritionFormat();
  const latest = tdee.ok ? tdee.data.windows[0] : undefined;
  return (
    <Card aria-labelledby="targets-title" data-testid="targets-card">
      <CardHeader>
        <CardTitle id="targets-title">{t("title")}</CardTitle>
      </CardHeader>
      <div className="flex flex-col gap-3 text-sm">
        <p className="font-medium" data-testid="targets-estimate">
          {/* `tdee_kcal` is null unless `status` is `ok` (TdeeOut). */}
          {!tdee.ok
            ? t("failed")
            : tdee.data.tdee_kcal != null
              ? t("estimate", { tdee: fmt.kcal(tdee.data.tdee_kcal) })
              : t(`gaps.${tdee.data.gap ?? "out_of_range"}`)}
        </p>
        {tdee.ok && latest && latest.partly_logged_days > 0 && tdee.data.logged_day_kcal != null ? (
          <p className="text-muted">{t("partly", { count: latest.partly_logged_days, value: fmt.kcal(tdee.data.logged_day_kcal) })}</p>
        ) : null}
        <p className="text-muted">{t("lag")}</p>
        <p className="text-muted">
          {t("logGaps")} {t("logMore")}
        </p>
        <p className="text-muted">{t("stays")}</p>
        <p className="text-muted">{t("notEverybody")}</p>
        <p>
          {waiting ? <span className="font-medium">{t("waits")} </span> : null}
          <Link href="/proposals" className="font-semibold text-accent-ink hover:underline">
            {t("proposals")}
          </Link>
        </p>
      </div>
    </Card>
  );
}
