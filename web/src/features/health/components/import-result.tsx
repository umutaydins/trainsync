import { useFormatter, useTranslations } from "next-intl";

import type { HealthImport, ImportCounts } from "@/features/health/types";
import {
  FAULT_KEEPS,
  LEFT_OUT_CODES,
  MAX_SAMPLES,
  MAX_SOURCES,
  SAMPLE_KINDS,
  TOTAL_KINDS,
  faultKey,
  leftOutKey,
} from "@/features/health/upload/words";

/** Whether a read stored or left out anything that the counts say. */
export function hasCounts(counts: ImportCounts | undefined): boolean {
  if (!counts) return false;
  return (
    Object.keys(counts.samples ?? {}).length > 0 ||
    Object.keys(counts.totals ?? {}).length > 0 ||
    counts.repeats > 0 ||
    Object.values(counts.left_out ?? {}).some((count) => count > 0)
  );
}

/**
 * How an import ended (P9.20, plan section 6): the state's words, a fault's words and what it keeps
 * (brief Fixed 5), and the counts: per kind of sample new and already there, per kind of a day's total
 * the days, new and raised, the repeats, and what was left out by code, with what the totals can get
 * wrong beside them (Fixed 6). Only the kinds and codes the answer holds, in the API's order.
 */
export function ImportResult({ imp }: { imp: HealthImport }) {
  const t = useTranslations("health.import");
  const format = useFormatter();
  const when = (iso: string | null | undefined) =>
    iso ? format.dateTime(new Date(iso), { dateStyle: "medium", timeStyle: "short" }) : "";
  const showCounts = imp.state === "done" || ((imp.state === "failed" || imp.state === "cancelled") && hasCounts(imp.counts));

  return (
    <div className="flex flex-col gap-3 text-sm" data-testid="health-import-result" data-state={imp.state}>
      {imp.state === "done" ? <p className="font-semibold">{t("state.done", { time: when(imp.finished_at) })}</p> : null}
      {imp.state === "failed" ? (
        <div className="flex flex-col gap-1 rounded-control bg-surface-2 p-3" data-testid="health-import-fault">
          <p className="font-semibold">{t("state.failed")}</p>
          {imp.error ? (
            <>
              <p>{t(faultKey(imp.error))}</p>
              <p className="text-muted">{t(`keeps.${FAULT_KEEPS[imp.error]}`)}</p>
            </>
          ) : null}
        </div>
      ) : null}
      {imp.state === "cancelled" ? <p className="font-semibold">{t("state.cancelled")}</p> : null}
      {imp.state === "expired" ? <p className="font-semibold">{t("state.expired")}</p> : null}
      {showCounts ? <Counts counts={imp.counts} /> : null}
    </div>
  );
}

function Counts({ counts }: { counts: ImportCounts | undefined }) {
  const t = useTranslations("health.import");
  const samples = SAMPLE_KINDS.flatMap((kind) => {
    const value = counts?.samples?.[kind];
    return value ? [{ kind, ...value }] : [];
  });
  const totals = TOTAL_KINDS.flatMap((kind) => {
    const value = counts?.totals?.[kind];
    return value ? [{ kind, ...value }] : [];
  });
  const leftOut = LEFT_OUT_CODES.flatMap((code) => {
    const count = counts?.left_out?.[code] ?? 0;
    return count > 0 ? [{ code, count }] : [];
  });
  const leftOutTotal = leftOut.reduce((sum, item) => sum + item.count, 0);
  const repeats = counts?.repeats ?? 0;
  const max = { too_many_sources: MAX_SOURCES, too_many_samples: MAX_SAMPLES } as Record<string, number>;

  return (
    <div className="flex flex-col gap-2" data-testid="health-import-counts">
      <h3 className="font-semibold">
        {t("counts.title")}
      </h3>
      {samples.length + totals.length > 0 ? (
        <ul className="flex flex-col gap-1" data-testid="health-import-kinds">
          {samples.map((item) => (
            <li key={item.kind}>{t("counts.sample", { kind: t(`kinds.${item.kind}`), inserted: item.inserted, known: item.known })}</li>
          ))}
          {totals.map((item) => (
            <li key={item.kind}>
              {t("counts.total", { kind: t(`kinds.${item.kind}`), days: item.days, inserted: item.inserted, updated: item.updated })}
            </li>
          ))}
        </ul>
      ) : (
        <p>{t("counts.none")}</p>
      )}
      {totals.length > 0 ? (
        <p className="text-muted" data-testid="health-import-totals-note">
          {t("totalsNote")}
        </p>
      ) : null}
      {repeats > 0 ? <p>{t("counts.repeats", { count: repeats })}</p> : null}
      {leftOutTotal > 0 ? (
        <div data-testid="health-import-left-out">
          <p>{t("counts.leftOut", { count: leftOutTotal })}</p>
          <ul className="mt-1 flex list-disc flex-col gap-1 pl-5">
            {leftOut.map((item) => (
              <li key={item.code}>{t(leftOutKey(item.code), { count: item.count, max: max[item.code] ?? 0 })}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
