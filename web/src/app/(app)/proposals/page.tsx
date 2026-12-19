import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { PageTitle } from "@/components/ui/page-header";
import { nutritionApi } from "@/features/nutrition/api";
import { settingsApi } from "@/features/settings/api";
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
  // The nutrition profile decides whether an approved target can still be taken back (spec item 10).
  const [pending, page, profile, settings] = await Promise.all([
    load(proposalsApi.pending),
    load(proposalsApi.page),
    load(() => nutritionApi.profile()),
    // The emergency number for the calm text of a draft that speaks of distress (spec item 4).
    load(() => settingsApi.settings()),
  ]);
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-5">
      <PageTitle title={t("title")} subtitle={t("subtitle")} />
      {pending.ok && page.ok ? <Inbox pending={pending.data} page={page.data} profile={profile.ok ? profile.data : null} emergency={settings.ok ? settings.data.emergency_number : null} /> : <Failure title={t("loadFailed")} />}
    </div>
  );
}
