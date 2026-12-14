import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { Failure } from "@/components/ui/states";
import { hevyApi } from "@/features/hevy/api";
import { HevyCard } from "@/features/hevy/components/hevy-card";
import { connectionState } from "@/features/hevy/state";
import { stravaReturnFrom } from "@/features/onboarding/steps";
import { settingsApi } from "@/features/settings/api";
import { StravaCard, TelegramCard } from "@/features/settings/components/connection-cards";
import { SettingsPage } from "@/features/settings/components/settings-page";
import { api, load } from "@/lib/api";

export const dynamic = "force-dynamic";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("settings.sections.connections");
  return { title: t("title") };
}

/**
 * `/me/connections`: Strava, Hevy (only while the server has Hevy on, spec item 7 of P9.18) and
 * Telegram. Strava's OAuth comes back here (`?connected=1`). The sync status is read only for a
 * Hevy connection: its import pages, workouts and skipped sets.
 */
export default async function ConnectionsPage({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("settings");
  const hevyText = await getTranslations("hevy.card");
  const [strava, telegram, hevyLoaded] = await Promise.all([
    load(settingsApi.strava),
    load(settingsApi.telegram),
    load(hevyApi.connection),
  ]);
  const hevy = connectionState(hevyLoaded);
  const status = hevy.kind === "connected" ? await load(api.syncStatus) : null;
  const returned = stravaReturnFrom(await searchParams);
  return (
    <SettingsPage title={t("sections.connections.title")} subtitle={t("sections.connections.hint")}>
      {strava.ok ? (
        <StravaCard initial={strava.data} returned={returned} />
      ) : (
        <Failure title={t("connections.loadFailed", { name: t("connections.strava") })} />
      )}
      {hevy.kind === "failed" ? (
        <Failure title={hevyText("loadFailed")} />
      ) : hevy.kind === "off" ? null : (
        <HevyCard
          initial={hevy.kind === "connected" ? hevy.connection : null}
          sync={status?.ok ? (status.data.hevy ?? null) : null}
        />
      )}
      {telegram.ok ? (
        <TelegramCard initial={telegram.data} />
      ) : (
        <Failure title={t("connections.loadFailed", { name: t("connections.telegram") })} />
      )}
    </SettingsPage>
  );
}
