import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { PageTitle } from "@/components/ui/page-header";
import { Failure } from "@/components/ui/states";
import { proposalsApi } from "@/features/proposals/api";
import { Inbox } from "@/features/proposals/components/inbox";
import { load } from "@/lib/api";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("proposals");
  return { title: t("title") };
}

/**
 * `/proposals` (P9.21, spec item 4; the bot's "Review on web" opens it): the weekly review's
 * proposals for the program and the daily targets, to approve all or some, or to reject.
 */
export default async function ProposalsPage() {
  const t = await getTranslations("proposals");
  const [pending, page] = await Promise.all([load(proposalsApi.pending), load(proposalsApi.page)]);
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-5">
      <PageTitle title={t("title")} subtitle={t("subtitle")} />
      {pending.ok && page.ok ? <Inbox pending={pending.data} page={page.data} /> : <Failure title={t("loadFailed")} />}
    </div>
  );
}
