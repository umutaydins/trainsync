import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { Failure } from "@/components/ui/states";
import { healthApi } from "@/features/health/api";
import { HealthView } from "@/features/health/components/health-view";
import { SettingsPage } from "@/features/settings/components/settings-page";
import { load } from "@/lib/api";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("settings.sections.health");
  return { title: t("title") };
}

/**
 * `/me/health` (P9.21, spec item 5): the iOS Shortcut that sends Apple Health data, its token (made
 * and shown once, replaced, removed) and when it last sent. The page reads only the status, which
 * never holds the token (brief Fixed 5).
 */
export default async function HealthPage() {
  const t = await getTranslations("settings.sections.health");
  const text = await getTranslations("health");
  const status = await load(healthApi.status);
  return (
    <SettingsPage title={t("title")} subtitle={t("hint")}>
      {status.ok ? <HealthView status={status.data} /> : <Failure title={text("loadFailed")} />}
    </SettingsPage>
  );
}
