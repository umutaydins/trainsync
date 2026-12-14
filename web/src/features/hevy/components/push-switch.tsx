"use client";

import { useFormatter, useTranslations } from "next-intl";
import { useId, useState } from "react";

import { Switch } from "@/components/ui/switch";
import { useHevyError } from "@/features/hevy/errors";
import type { HevyConnection, HevyPushIn } from "@/features/hevy/types";
import { patch } from "@/lib/mutate";

/**
 * "Send my program to Hevy" (`PATCH /v1/me/hevy`, flow 1g). The switch always shows the answer's
 * `push_routines`: a refused request leaves it where it was. Under it the `routines` counts.
 */
export function PushSwitch({ connection, onChange }: { connection: HevyConnection; onChange: (next: HevyConnection) => void }) {
  const t = useTranslations("hevy.push");
  const format = useFormatter();
  const message = useHevyError();
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { routines } = connection;

  async function toggle(next: boolean) {
    setBusy(true);
    setError(null);
    const body: HevyPushIn = { push_routines: next };
    const result = await patch<HevyConnection>("/v1/me/hevy", body);
    setBusy(false);
    if (result.ok && result.data) return onChange(result.data);
    if (!result.ok) setError(message(result));
  }

  return (
    <div className="flex flex-col gap-2 rounded-control bg-surface-2 p-4 text-sm" data-testid="hevy-push">
      <div className="flex items-start justify-between gap-4">
        <div>
          <label htmlFor={id} className="font-semibold">
            {t("label")}
          </label>
          <p className="mt-0.5 text-muted">{t("body")}</p>
        </div>
        <Switch id={id} checked={connection.push_routines} disabled={busy} onCheckedChange={(next) => void toggle(next)} />
      </div>
      {connection.push_routines || routines.pushed_at ? (
        <p data-testid="hevy-push-managed">
          {t("managed", { count: routines.managed })}{" "}
          <span className="text-muted">
            {routines.pushed_at
              ? t("pushedAt", { time: format.dateTime(new Date(routines.pushed_at), { dateStyle: "medium", timeStyle: "short" }) })
              : t("notPushed")}
          </span>
        </p>
      ) : null}
      {routines.unmanaged > 0 ? (
        <p className="text-muted" data-testid="hevy-push-unmanaged">
          {t("unmanaged", { count: routines.unmanaged })}
        </p>
      ) : null}
      {routines.errors > 0 ? (
        <p className="font-medium" data-testid="hevy-push-errors">
          {t("errors", { count: routines.errors })}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 font-medium text-bad">
          {error}
        </p>
      ) : null}
    </div>
  );
}
