import { ClipboardCheck } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import type { ProposalPage } from "@/features/proposals/types";
import type { Loaded } from "@/lib/api";

/**
 * The "Weekly review" card at the top of `/progress` (P9.21): how many proposals wait, always with
 * the way to the inbox. It says nothing of why there is none (ADR 0046).
 */
export function ReviewCard({ pending }: { pending: Loaded<ProposalPage> }) {
  const t = useTranslations("proposals.review");
  const count = pending.ok ? pending.data.items.length : 0;
  return (
    <section aria-labelledby="review-card" className="flex items-center gap-4 rounded-card border border-border bg-surface p-4 shadow-card" data-testid="review-card">
      <span aria-hidden className="grid size-11 shrink-0 place-items-center rounded-control bg-surface-2 text-accent-ink">
        <ClipboardCheck className="size-5" />
      </span>
      <div className="min-w-0 flex-1">
        <h2 id="review-card" className="font-bold">
          {t("title")}
        </h2>
        <p className="text-sm text-muted">{!pending.ok ? t("failed") : count > 0 ? t("waiting", { count }) : t("none")}</p>
      </div>
      <Link href="/proposals" className="inline-flex h-touch shrink-0 items-center text-sm font-semibold text-accent-ink hover:underline">
        {count > 0 ? t("open") : t("past")}
      </Link>
    </section>
  );
}
