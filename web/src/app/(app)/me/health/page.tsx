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
 * `/me/health` (P9.21, spec item 5; P9.20): the iOS Shortcut that sends Apple Health data, its token
 * (made and shown once, replaced, removed) and when it last sent; and the import of the Health app's
 * export. The page reads the status and the list of imports, neither of which ever holds a token
 * (P9.21's brief Fixed 5, P9.20's brief Fixed 3); a list that cannot be read leaves the other cards.
 */
export default async function HealthPage() {
  const t = await getTranslations("settings.sections.health");
  const text = await getTranslations("health");
  const [status, imports] = await Promise.all([load(healthApi.status), load(healthApi.imports)]);
  return (
    <SettingsPage title={t("title")} subtitle={t("hint")}>
      {status.ok ? (
        <HealthView status={status.data} imports={imports.ok ? imports.data : null} />
      ) : (
        <Failure title={text("loadFailed")} />
      )}
    </SettingsPage>
  );
}
