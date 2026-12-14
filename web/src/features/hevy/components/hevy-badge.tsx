import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";

/** Where a workout came from: "Hevy", spoken as "Imported from Hevy" (scope item 3). */
export function HevyBadge() {
  const t = useTranslations("hevy.workout");
  return (
    <Badge tone="accent" data-testid="hevy-badge">
      <span aria-hidden>{t("badge")}</span>
      <span className="sr-only">{t("badgeLabel")}</span>
    </Badge>
  );
}
