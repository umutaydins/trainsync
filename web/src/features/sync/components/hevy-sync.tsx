import { useTranslations } from "next-intl";
import Link from "next/link";

import { Badge, type Tone } from "@/components/ui/badge";
import { SkippedSets } from "@/features/hevy/components/skipped-sets";
import type { HevyStatus, HevySync } from "@/features/hevy/types";
import { BREAKER_TONES, Block, UsageBar, useSyncFormat } from "@/features/sync/components/sync-cards";

const STATUS_TONES: Record<HevyStatus, Tone> = { active: "ok", invalid: "bad", disconnecting: "warn" };

/**
 * The `hevy` block of `GET /v1/sync/status` (P9.14, flow 1d): the first import, the incremental sync,
 * the workouts and the sets that were not imported, Hevy's request budget (shared by every user of
 * the server) and the Hevy client's breaker.
 */
export function HevySyncBlock({ hevy }: { hevy: HevySync }) {
  const t = useTranslations("sync.hevy");
  const circuit = useTranslations("sync.circuit");
  const fmt = useSyncFormat();
  const pages = hevy.first_import;
  return (
    <Block id="hevy-sync-title" title={t("title")} action={<Badge tone={STATUS_TONES[hevy.status]}>{t(`status.${hevy.status}`)}</Badge>}>
      <div className="flex flex-col gap-4 text-sm" data-testid="hevy-sync" data-status={hevy.status}>
        {hevy.last_error === "invalid_key" ? (
          <div className="flex flex-col gap-2 rounded-control border border-bad/30 bg-bad-soft p-3" data-testid="hevy-sync-error">
            <p className="font-semibold text-bad">{t("invalidKey")}</p>
            <Link href="/me/connections" className="self-start font-semibold text-text underline underline-offset-2">
              {t("fixKey")}
            </Link>
          </div>
        ) : null}
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
          <dt className="text-muted">{t("firstImport")}</dt>
          <dd className="text-right tabular" data-testid="hevy-sync-import">
            {pages.finished_at
              ? t("importFinished", { time: fmt.dateTime(pages.finished_at) })
              : pages.page_count
                ? t("importPages", { read: pages.pages_read, count: pages.page_count })
                : pages.started_at
                  ? t("importStarted")
                  : t("never")}
          </dd>
          <dt className="text-muted">{t("lastSynced")}</dt>
          <dd className="text-right tabular">{hevy.last_synced_at ? fmt.dateTime(hevy.last_synced_at) : t("never")}</dd>
          <dt className="text-muted">{t("workouts")}</dt>
          <dd className="text-right tabular" data-testid="hevy-sync-workouts">
            {fmt.count(hevy.workouts)}
          </dd>
          <dt className="text-muted">{t("breaker")}</dt>
          <dd className="text-right">
            <Badge tone={BREAKER_TONES[hevy.circuit.state]}>{circuit(`states.${hevy.circuit.state}`)}</Badge>
          </dd>
        </dl>
        <SkippedSets counts={hevy.skipped_sets} />
        <UsageBar label={t("budget")} ratio={hevy.budget.used_ratio} />
        {hevy.budget.blocked_until ? (
          <p className="text-xs text-bad">{t("blocked", { time: fmt.dateTime(hevy.budget.blocked_until) })}</p>
        ) : (
          <p className="text-xs text-muted">{t("budgetHint")}</p>
        )}
      </div>
    </Block>
  );
}
