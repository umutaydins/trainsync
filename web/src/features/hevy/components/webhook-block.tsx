"use client";

import { RefreshCw, Trash2, Webhook } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmSheet } from "@/components/ui/confirm-sheet";
import { CopyValue } from "@/features/hevy/components/copy-value";
import { useHevyError } from "@/features/hevy/errors";
import type { HevyConnection, HevyWebhookSecret } from "@/features/hevy/types";
import { del, post } from "@/lib/mutate";

const WEBHOOK_SECRET = "/v1/me/hevy/webhook-secret";

/**
 * Hevy's webhook (flow 1e): make a secret, and the URL and the header value to paste at Hevy are
 * shown once, with a copy button each; then the last delivery, Rotate and Remove.
 *
 * The secret lives in this component's state alone, from the answer to "Done". "Done" drops the shown
 * values before Rotate or Remove can be pressed: both render only while nothing is shown, and a Rotate
 * shows its new values the same way. A Disconnect unmounts the block, and leaving or reloading the
 * page drops them too; the API cannot show the secret again (only its SHA-256 is kept). The
 * connection only learns `webhook_secret_set`.
 *
 * Hevy's webhook form is described by no public source, so the steps name no field label
 * (`docs/research/hevy-key-page-and-webhook-form.md`, finding (b); brief A11). The value is pasted
 * exactly as the API answers it (`Bearer ` and the secret).
 */
export function WebhookBlock({
  connection,
  onChange,
}: {
  connection: HevyConnection;
  onChange: (change: Partial<HevyConnection>) => void;
}) {
  const t = useTranslations("hevy.webhook");
  const common = useTranslations("common.actions");
  const format = useFormatter();
  const message = useHevyError();
  const [shown, setShown] = useState<HevyWebhookSecret | null>(null);
  const [confirm, setConfirm] = useState<"rotate" | "remove" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function create() {
    setBusy(true);
    setError(null);
    const result = await post<HevyWebhookSecret>(WEBHOOK_SECRET);
    setBusy(false);
    if (result.ok && result.data) {
      setShown(result.data);
      setConfirm(null);
      onChange({ webhook_secret_set: true });
    } else if (!result.ok) {
      setError(message(result));
    }
  }

  async function remove() {
    setBusy(true);
    setError(null);
    const result = await del(WEBHOOK_SECRET);
    setBusy(false);
    if (!result.ok) return setError(message(result));
    setConfirm(null);
    onChange({ webhook_secret_set: false });
  }

  function onOpenChange(open: boolean) {
    if (!open) setConfirm(null);
    setError(null);
  }

  return (
    <div className="flex flex-col gap-3 rounded-control bg-surface-2 p-4 text-sm" data-testid="hevy-webhook">
      <div>
        <h3 className="font-semibold">{t("title")}</h3>
        <p className="mt-0.5 text-muted">{t("body")}</p>
      </div>
      {shown ? (
        <div className="flex flex-col gap-3" data-testid="hevy-webhook-shown">
          <p className="font-medium">{t("onceOnly")}</p>
          <CopyValue label={t("url")} value={shown.url} />
          <CopyValue label={t("header")} value={shown.authorization} />
          <ol className="list-decimal space-y-1 pl-5 text-muted">
            <li>{t("stepUrl")}</li>
            <li>{t("stepHeader")}</li>
          </ol>
          <Button type="button" variant="secondary" className="self-start" onClick={() => setShown(null)}>
            {common("done")}
          </Button>
        </div>
      ) : connection.webhook_secret_set ? (
        <>
          <p data-testid="hevy-webhook-last">
            {connection.last_webhook_at
              ? t("lastDelivery", { time: format.dateTime(new Date(connection.last_webhook_at), { dateStyle: "medium", timeStyle: "short" }) })
              : t("noDelivery")}
          </p>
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
        <Button type="button" variant="outline" className="self-start" disabled={busy} onClick={() => void create()}>
          <Webhook aria-hidden />
          {t("create")}
        </Button>
      )}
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
