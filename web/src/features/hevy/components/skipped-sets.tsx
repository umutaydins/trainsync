import { useFormatter, useTranslations } from "next-intl";

import { isSkipReason, SKIP_REASONS } from "@/features/hevy/types";

/** The reasons with a count above zero: the known ones in the import's order, then any new code. */
export function skippedRows(counts: Record<string, number> | undefined): [string, number][] {
  const entries = Object.entries(counts ?? {}).filter(([, count]) => count > 0);
  const order = (reason: string) => (isSkipReason(reason) ? SKIP_REASONS.indexOf(reason) : SKIP_REASONS.length);
  return entries.sort(([a], [b]) => order(a) - order(b) || a.localeCompare(b));
}

/**
 * Hevy sets that were not imported, by reason, each with a text (an unknown reason shows its code).
 * Renders nothing when no set was skipped. Used by the card, the workout summary and the sync page.
 */
export function SkippedSets({ counts, title }: { counts: Record<string, number> | undefined; title?: string }) {
  const t = useTranslations("hevy.skipped");
  const format = useFormatter();
  const rows = skippedRows(counts);
  if (rows.length === 0) return null;
  const total = rows.reduce((sum, [, count]) => sum + count, 0);
  return (
    <details className="rounded-control bg-surface-2 p-3 text-sm" data-testid="hevy-skipped">
      <summary className="cursor-pointer select-none font-medium">{title ?? t("total", { count: total })}</summary>
      <ul className="mt-2 flex flex-col gap-1.5">
        {rows.map(([reason, count]) => (
          <li key={reason} className="flex items-baseline justify-between gap-3" data-reason={reason}>
            <span className="text-muted">{isSkipReason(reason) ? t(`reasons.${reason}`) : reason}</span>
            <span className="tabular font-semibold">{format.number(count)}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
