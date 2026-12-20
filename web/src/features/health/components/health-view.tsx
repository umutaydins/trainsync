import { ExternalLink } from "lucide-react";
import { useTranslations } from "next-intl";

import { ImportBlock } from "@/features/health/components/import-block";
import { TokenBlock } from "@/features/health/components/token-block";
import { GUIDE_URL, type AppleHealth, type HealthImportList } from "@/features/health/types";
import { SettingsCard } from "@/features/settings/components/settings-page";

/**
 * `/me/health`'s three cards: what the Shortcut does, with the guide, and its token (flow 1h); and the
 * import of the Health app's export (flow 1i, P9.20). The import's card gets the newest import, which
 * is the one that has not ended if there is one (one at a time, ids rise), and the status's `url`, from
 * which the upload's address is taken after a reload (Gate 1, A1). Neither holds a credential.
 */
export function HealthView({ status, imports }: { status: AppleHealth; imports: HealthImportList | null }) {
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
      <SettingsCard id="health-import" title={t("import.title")} body={t("import.body")}>
        {imports ? (
          <ImportBlock initial={imports.imports[0] ?? null} statusUrl={status.url} />
        ) : (
          <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 text-sm font-medium text-bad" data-testid="health-import-failed">
            {t("import.loadFailed")}
          </p>
        )}
      </SettingsCard>
    </>
  );
}
