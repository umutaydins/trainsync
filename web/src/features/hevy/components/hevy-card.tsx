"use client";

import { ChevronRight, CircleAlert, CircleCheck, CircleDashed, LoaderCircle, Unlink } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { useEffect, useId, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmSheet } from "@/components/ui/confirm-sheet";
import { useToast } from "@/components/ui/toast";
import { ConnectForm } from "@/features/hevy/components/connect-form";
import { PushSwitch } from "@/features/hevy/components/push-switch";
import { SkippedSets } from "@/features/hevy/components/skipped-sets";
import { WebhookBlock } from "@/features/hevy/components/webhook-block";
import { useHevyError } from "@/features/hevy/errors";
import { NOT_CONNECTED, connectionState } from "@/features/hevy/state";
import type { HevyConnection, HevyDisconnect, HevySync } from "@/features/hevy/types";
import { SettingsCard } from "@/features/settings/components/settings-page";
import { bffGet } from "@/lib/bff-get";
import { del } from "@/lib/mutate";
import type { SyncStatus } from "@/lib/types";

/** How often the card asks again while the first import runs or the connection is being removed. */
export const POLL_MS = 5_000;
export const LINKS_PAGE = "/me/connections/hevy/exercises";
const PERCENT = 100;

type Phase = "none" | "importing" | "ready" | "invalid" | "disconnecting";

function phaseOf(connection: HevyConnection | null): Phase {
  if (!connection) return "none";
  if (connection.status === "disconnecting") return "disconnecting";
  if (connection.status === "invalid") return "invalid";
  return connection.backfill_finished_at ? "ready" : "importing";
}

/**
 * Me → Connections, Hevy (P9.18, scope item 1): connect with an API key, the import's progress, the
 * counts, the routine push, the webhook, disconnect. Rendered only while the server has Hevy on; a
 * poll that finds it off hides the card (spec item 7).
 */
export function HevyCard({
  initial,
  sync: initialSync,
  pollMs = POLL_MS,
}: {
  initial: HevyConnection | null;
  sync: HevySync | null;
  pollMs?: number;
}) {
  const t = useTranslations("hevy.card");
  const toast = useToast();
  const [connection, setConnection] = useState(initial);
  const [sync, setSync] = useState(initialSync);
  const [off, setOff] = useState(false);
  const [tick, setTick] = useState(0);
  const phase = phaseOf(connection);
  const polling = phase === "importing" || phase === "disconnecting";

  useEffect(() => {
    if (!polling) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      const state = connectionState(await bffGet<HevyConnection>("/v1/me/hevy"));
      if (cancelled) return;
      if (state.kind === "off") return setOff(true);
      if (state.kind === "none") {
        setConnection(null);
        setSync(null);
        if (phase === "disconnecting") toast(t("disconnected"), "ok");
        return;
      }
      if (state.kind === "connected" && state.connection.status !== "disconnecting") {
        const status = await bffGet<SyncStatus>("/v1/sync/status");
        if (cancelled) return;
        if (status.ok && status.data) setSync(status.data.hevy ?? null);
      }
      if (state.kind === "connected") setConnection(state.connection);
      setTick((value) => value + 1);
    }, pollMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [polling, phase, tick, pollMs, toast, t]);

  if (off) return null;

  function connected(next: HevyConnection, created: boolean) {
    setConnection(next);
    toast(created ? t("connected") : t("keySaved"), "ok");
  }

  return (
    <SettingsCard id="connections-hevy" title={t("title")} body={t("body")}>
      {connection === null ? (
        <>
          <NotConnected />
          <ConnectForm onConnected={connected} />
        </>
      ) : phase === "disconnecting" ? (
        <div role="status" className="flex items-start gap-3 rounded-control bg-surface-2 p-4 text-sm" data-testid="hevy-disconnecting">
          <LoaderCircle aria-hidden className="mt-0.5 size-5 shrink-0 animate-spin text-muted motion-reduce:animate-none" />
          <p className="font-semibold">{t("disconnecting")}</p>
        </div>
      ) : (
        <Connected
          connection={connection}
          sync={sync}
          phase={phase}
          onChange={setConnection}
          onKey={connected}
          onDisconnecting={(next) => setConnection(next)}
          onGone={() => {
            setConnection(null);
            setSync(null);
            toast(t("disconnected"), "ok");
          }}
        />
      )}
    </SettingsCard>
  );
}

/** What connecting does, and where the key is made (cited below). */
function NotConnected() {
  const t = useTranslations("hevy.connect");
  const link = (href: string) =>
    function HevyLink(chunks: ReactNode) {
      return (
        <a href={href} target="_blank" rel="noopener noreferrer" className="font-semibold text-accent-ink underline underline-offset-2">
          {chunks}
        </a>
      );
    };
  return (
    <div className="flex flex-col gap-3 text-sm">
      <div role="status" className="flex items-start gap-3 rounded-control bg-surface-2 p-4">
        <CircleDashed aria-hidden className="mt-0.5 size-5 shrink-0 text-muted" />
        <p className="font-semibold">{t("notConnected")}</p>
      </div>
      <ul className="list-disc space-y-1 pl-5 text-muted">
        <li>{t("doesImport")}</li>
        <li>{t("doesLinks")}</li>
        <li>{t("doesBody")}</li>
        <li>{t("doesKey")}</li>
      </ul>
      {/*
        Where the key is made and that it needs Hevy Pro: `docs/research/hevy-key-page-and-webhook-form.md`,
        finding (a) (hevy.com, Settings → Developer, "Generate API Key"; Pro only). Brief A11: link hevy.com
        and Hevy's plans page (which Hevy's own API document links), not the unverified settings URL, and
        name no path in the mobile app.
      */}
      <p>{t.rich("where", { site: link("https://hevy.com"), plans: link("https://hevy.com/plans") })}</p>
    </div>
  );
}

function Connected({
  connection,
  sync,
  phase,
  onChange,
  onKey,
  onDisconnecting,
  onGone,
}: {
  connection: HevyConnection;
  sync: HevySync | null;
  phase: Phase;
  onChange: (next: HevyConnection) => void;
  onKey: (next: HevyConnection, created: boolean) => void;
  onDisconnecting: (next: HevyConnection) => void;
  onGone: () => void;
}) {
  const t = useTranslations("hevy.card");
  const format = useFormatter();
  const dateTime = (iso: string) => format.dateTime(new Date(iso), { dateStyle: "medium", timeStyle: "short" });
  const links = connection.exercise_links;
  const invalid = phase === "invalid";

  return (
    <>
      <div role="status" className="flex items-start gap-3 rounded-control bg-surface-2 p-4 text-sm" data-testid="hevy-status" data-status={connection.status}>
        {invalid ? (
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0 text-bad" />
        ) : (
          <CircleCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-ok" />
        )}
        <div className="flex flex-col gap-0.5">
          <p className="font-semibold">
            {connection.username ? t("connectedAs", { name: connection.username }) : t("connectedPlain")}
          </p>
          <p className="text-muted">{t(`status.${connection.status}`)}</p>
          <p className="text-muted">
            {connection.last_synced_at ? t("lastSync", { time: dateTime(connection.last_synced_at) }) : t("neverSynced")}
          </p>
        </div>
      </div>
      {invalid ? (
        <div className="flex flex-col gap-3">
          <p role="alert" className="rounded-control bg-bad-soft px-4 py-3 text-sm font-medium text-bad">
            {t("invalidKey")}
          </p>
          <ConnectForm replace onConnected={onKey} />
        </div>
      ) : null}
      {phase === "importing" ? (
        <ImportProgress sync={sync} />
      ) : connection.backfill_finished_at ? (
        <p className="text-sm text-muted" data-testid="hevy-imported">
          {t("imported", { date: format.dateTime(new Date(connection.backfill_finished_at), { dateStyle: "medium" }) })}
        </p>
      ) : null}
      {sync ? (
        <div className="flex flex-col gap-2 text-sm">
          <p data-testid="hevy-workouts">{t("workouts", { count: sync.workouts })}</p>
          <SkippedSets counts={sync.skipped_sets} />
        </div>
      ) : null}
      <div className="flex flex-col gap-2 rounded-control bg-surface-2 p-4 text-sm" data-testid="hevy-links">
        <p className="font-semibold">{t("links", { count: links.total })}</p>
        {links.total > 0 ? (
          <p className="text-muted">
            {t("linksCounts", { created: links.created, pending: links.pending, untracked: links.untracked })}
          </p>
        ) : null}
        <Button asChild variant="outline" size="sm" className="self-start">
          <Link href={LINKS_PAGE}>
            {t("reviewLinks")}
            <ChevronRight aria-hidden />
          </Link>
        </Button>
      </div>
      <PushSwitch connection={connection} onChange={onChange} />
      <WebhookBlock connection={connection} onChange={(change) => onChange({ ...connection, ...change })} />
      <Disconnect connection={connection} onDisconnecting={onDisconnecting} onGone={onGone} />
    </>
  );
}

function ImportProgress({ sync }: { sync: HevySync | null }) {
  const t = useTranslations("hevy.card");
  const id = useId();
  const pages = sync?.first_import;
  if (!pages?.page_count) {
    return (
      <p className="text-sm text-muted" data-testid="hevy-importing">
        {t("importStarting")}
      </p>
    );
  }
  const percent = Math.round(Math.min(pages.pages_read / pages.page_count, 1) * PERCENT);
  return (
    <div className="flex flex-col gap-1.5 text-sm" data-testid="hevy-importing">
      <p id={id}>{t("importing", { read: pages.pages_read, count: pages.page_count })}</p>
      <div role="progressbar" aria-labelledby={id} aria-valuemin={0} aria-valuemax={PERCENT} aria-valuenow={percent} className="h-2 rounded-full bg-surface-3">
        <div className="h-full rounded-full bg-accent" style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}

/** Disconnect behind a confirm sheet that says what is deleted here and what stays (ADR 0040, "Leaving"). */
function Disconnect({
  connection,
  onDisconnecting,
  onGone,
}: {
  connection: HevyConnection;
  onDisconnecting: (next: HevyConnection) => void;
  onGone: () => void;
}) {
  const t = useTranslations("hevy.disconnect");
  const common = useTranslations("common.actions");
  const message = useHevyError();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    setBusy(true);
    setError(null);
    const result = await del<HevyDisconnect>("/v1/me/hevy");
    setBusy(false);
    if (result.ok) {
      setOpen(false);
      return onDisconnecting({ ...connection, status: "disconnecting" });
    }
    // Already gone (removed in another tab, or the worker finished): that is what was asked.
    if (result.status === 404 && result.error === NOT_CONNECTED) {
      setOpen(false);
      return onGone();
    }
    setError(message(result));
  }

  return (
    <>
      <Button type="button" variant="outline" className="self-start" onClick={() => setOpen(true)}>
        <Unlink aria-hidden />
        {t("action")}
      </Button>
      <ConfirmSheet
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          setError(null);
        }}
        title={t("title")}
        description={t("body")}
        confirmLabel={t("action")}
        cancelLabel={common("cancel")}
        closeLabel={common("close")}
        busy={busy}
        error={error ?? undefined}
        onConfirm={() => void confirm()}
      >
        <div className="flex flex-col gap-3 text-sm" data-testid="hevy-disconnect-details">
          <div>
            <p className="font-semibold">{t("deletedTitle")}</p>
            <p className="text-muted">{t("deleted")}</p>
          </div>
          <div>
            <p className="font-semibold">{t("staysHereTitle")}</p>
            <p className="text-muted">{t("staysHere")}</p>
          </div>
          <div>
            <p className="font-semibold">{t("staysAtHevyTitle")}</p>
            <p className="text-muted">{t("staysAtHevy")}</p>
          </div>
        </div>
      </ConfirmSheet>
    </>
  );
}
