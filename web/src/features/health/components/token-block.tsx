"use client";

import { KeyRound, RefreshCw, Trash2 } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmSheet } from "@/components/ui/confirm-sheet";
import { CopyValue } from "@/features/hevy/components/copy-value";
import { APPLE_HEALTH, HEALTH_TOKEN, type AppleHealth, type HealthToken } from "@/features/health/types";
import { bffGet } from "@/lib/bff-get";
import { del, post } from "@/lib/mutate";

/**
 * The health token (flow 1h, step 1; brief Fixed 5): make one, and the address and the
 * `Authorization` value for the Shortcut are shown once, with a copy button each; then when it was
 * made and last used, "Make a new token" and "Remove".
 *
 * The token lives in this component's state alone, from the answer to "Done". Both buttons render only
 * while nothing is shown, and a new token shows its values the same way. Leaving or reloading the page
 * drops them: the page's own read (`GET /v1/me/apple-health`) never holds the token, and nothing puts
 * it into storage, a URL or a cookie. After a create or a remove the status is read again for its
 * times, which the API starts anew.
 */
export function TokenBlock({ initial }: { initial: AppleHealth }) {
  const t = useTranslations("health.token");
  const common = useTranslations("common.actions");
  const states = useTranslations("common.states");
  const format = useFormatter();
  const [status, setStatus] = useState(initial);
  const [shown, setShown] = useState<HealthToken | null>(null);
  const [confirm, setConfirm] = useState<"rotate" | "remove" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const when = (iso: string | null) =>
    iso ? format.dateTime(new Date(iso), { dateStyle: "medium", timeStyle: "short" }) : t("never");

  function failed(result: { status: number }): string {
    return result.status === 0 || result.status === 502 || result.status === 504 ? states("backendDown") : t("failed");
  }

  async function reread(fallback: Partial<AppleHealth>) {
    const result = await bffGet<AppleHealth>(APPLE_HEALTH);
    setStatus((current) => (result.ok && result.data ? result.data : { ...current, ...fallback }));
  }

  async function create() {
    setBusy(true);
    setError(null);
    const result = await post<HealthToken>(HEALTH_TOKEN);
    if (result.ok && result.data) {
      setShown(result.data);
      setConfirm(null);
      await reread({ token_set: true, token_created_at: new Date().toISOString(), last_request_at: null, last_data_at: null });
    } else if (!result.ok) {
      setError(failed(result));
    }
    setBusy(false);
  }

  async function remove() {
    setBusy(true);
    setError(null);
    const result = await del(HEALTH_TOKEN);
    if (result.ok) {
      setConfirm(null);
      await reread({ token_set: false, token_created_at: null });
    } else {
      setError(failed(result));
    }
    setBusy(false);
  }

  function onOpenChange(open: boolean) {
    if (!open) setConfirm(null);
    setError(null);
  }

  return (
    <div className="flex flex-col gap-3 text-sm" data-testid="health-token">
      <p className="text-muted">{t("body")}</p>
      <p className="text-muted">{t("replaces")}</p>
      {shown ? (
        <div className="flex flex-col gap-3 rounded-control bg-surface-2 p-4" data-testid="health-token-shown">
          <p className="font-medium">{t("onceOnly")}</p>
          <CopyValue label={t("url")} value={shown.url} />
          <CopyValue label={t("header")} value={shown.authorization} />
          <Button type="button" variant="secondary" className="self-start" onClick={() => setShown(null)}>
            {common("done")}
          </Button>
        </div>
      ) : status.token_set ? (
        <>
          <ul className="flex flex-col gap-1" data-testid="health-token-times">
            {status.token_created_at ? <li>{t("made", { date: when(status.token_created_at) })}</li> : null}
            <li>{t("lastRequest", { time: when(status.last_request_at) })}</li>
            <li>{t("lastData", { time: when(status.last_data_at) })}</li>
          </ul>
          <div className="flex flex-wrap gap-2">
            <Button type="button" variant="outline" onClick={() => setConfirm("rotate")}>
              <RefreshCw aria-hidden />
              {t("rotate")}
            </Button>
            <Button type="button" variant="outline" onClick={() => setConfirm("remove")}>
              <Trash2 aria-hidden />
              {t("remove")}
            </Button>
          </div>
        </>
      ) : (
        <>
          <p data-testid="health-token-none">{t("none")}</p>
          <Button type="button" className="self-start" disabled={busy} onClick={() => void create()}>
            <KeyRound aria-hidden />
            {t("create")}
          </Button>
        </>
      )}
      <p className="text-muted">{t("locked")}</p>
      {error && confirm === null ? (
        <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 font-medium text-bad">
          {error}
        </p>
      ) : null}
      <ConfirmSheet
        open={confirm !== null}
        onOpenChange={onOpenChange}
        title={confirm === "remove" ? t("removeTitle") : t("rotateTitle")}
        description={confirm === "remove" ? t("removeBody") : t("rotateBody")}
        confirmLabel={confirm === "remove" ? t("remove") : t("rotate")}
        cancelLabel={common("cancel")}
        closeLabel={common("close")}
        busy={busy}
        error={error ?? undefined}
        onConfirm={() => void (confirm === "remove" ? remove() : create())}
      />
    </div>
  );
}
