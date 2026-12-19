import { ExternalLink } from "lucide-react";
import { useTranslations } from "next-intl";

import { TokenBlock } from "@/features/health/components/token-block";
import { GUIDE_URL, type AppleHealth } from "@/features/health/types";
import { SettingsCard } from "@/features/settings/components/settings-page";

/** `/me/health`'s two cards: what the Shortcut does, with the guide, and its token (flow 1h). */
export function HealthView({ status }: { status: AppleHealth }) {
  const t = useTranslations("health");
  return (
    <>
      <SettingsCard id="health-shortcut" title={t("shortcut.title")} body={t("shortcut.body")}>
        <p className="text-sm text-muted">{t("shortcut.kinds")}</p>
        <a
          href={GUIDE_URL}
          target="_blank"
          rel="noreferrer"
          className="inline-flex h-touch items-center gap-1.5 self-start text-sm font-semibold text-accent-ink hover:underline"
        >
          {t("shortcut.guide")}
          <ExternalLink aria-hidden className="size-4" />
        </a>
      </SettingsCard>
      <SettingsCard id="health-token-title" title={t("token.title")}>
        <TokenBlock initial={status} />
      </SettingsCard>
    </>
  );
}
