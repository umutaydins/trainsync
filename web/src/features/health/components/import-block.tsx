"use client";

import { ExternalLink, FileUp, Play, X } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useId, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmSheet } from "@/components/ui/confirm-sheet";
import { ImportResult } from "@/features/health/components/import-result";
import { IMPORT_GUIDE_URL, type HealthImport } from "@/features/health/types";
import { pieceCount } from "@/features/health/upload/pieces";
import type { SecretHolder } from "@/features/health/upload/secret";
import { hasEnded } from "@/features/health/upload/words";
import { useImportUpload, type ImportUpload, type Notice } from "@/features/health/use-import-upload";

const PERCENT = 100;

type View =
  | "form"
  | "ended"
  | "sending"
  | "tokening"
  | "broken"
  | "takenOver"
  | "ranOut"
  | "queued"
  | "reading"
  | "noLocks"
  | "otherTab"
  | "noAddress"
  | "resume";

/** What the card shows; `formFor` is the ended import after which the user asked to import another file. */
function viewOf(up: ImportUpload, formFor: number | null): View {
  const imp = up.imp;
  if (up.local.kind === "opening" || imp === null) return "form";
  if (hasEnded(imp.state)) return formFor === imp.id ? "form" : "ended";
  if (up.local.kind === "sending") return "sending";
  if (up.local.kind === "tokening") return "tokening";
  if (up.local.kind === "broken") return "broken";
  if (up.local.kind === "takenOver" || up.local.kind === "ranOut") return up.local.kind;
  if (imp.state === "queued") return "queued";
  if (imp.state === "reading") return "reading";
  if (up.supported === false) return "noLocks";
  if (up.otherTab) return "otherTab";
  if (up.address === null) return "noAddress";
  return "resume";
}

type Scale = readonly [divisor: number, unit: string];

function scaleOf(bytes: number): Scale {
  return bytes >= 1e9 ? [1e9, "gigabyte"] : bytes >= 1e6 ? [1e6, "megabyte"] : [1e3, "kilobyte"];
}

interface Sizes {
  /** A size as the Files app shows it: decimal kB, MB or GB with one decimal, in the user's language. */
  size(bytes: number): string;
  /** Two different sizes for one sentence: rounded, or in bytes where the rounded ones are the same. */
  apart(one: number, other: number): [string, string];
}

function useSizes(): Sizes {
  const format = useFormatter();
  const shown = (bytes: number, [divisor, unit]: Scale): string =>
    format.number(bytes / divisor, { style: "unit", unit, unitDisplay: "short", minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const exact = (bytes: number): string => format.number(bytes, { style: "unit", unit: "byte", unitDisplay: "long" });
  const size = (bytes: number): string => shown(bytes, scaleOf(bytes));
  return {
    size,
    apart: (one, other) => {
      // Compared in one unit, the larger's: "1,000.0 kB" and "1.0 MB" are the same size too.
      const scale = scaleOf(Math.max(one, other));
      return shown(one, scale) === shown(other, scale) ? [exact(one), exact(other)] : [size(one), size(other)];
    },
  };
}

/**
 * The import of a Health export on `/me/health` (P9.20; flow 1i): choose the zip, open an import, send
 * it in pieces straight to the API from this tab alone (brief Fixed 1, 2 and 4), go on after a break or
 * a reload, cancel, and follow the read to its result in words (Fixed 5 and 6). The import's credential
 * lives in the hook's holder alone (Fixed 3): never in this component's state, a prop, an attribute or
 * the page. `pollMs`, `createSecret` and `now` are the tests' seams.
 */
export function ImportBlock({
  initial,
  statusUrl,
  pollMs,
  createSecret,
  now,
}: {
  initial: HealthImport | null;
  statusUrl: string;
  pollMs?: number;
  createSecret?: () => SecretHolder;
  now?: () => number;
}) {
  const t = useTranslations("health.import");
  const common = useTranslations("common.actions");
  const states = useTranslations("common.states");
  const token = useTranslations("health.token");
  const format = useFormatter();
  const { size, apart } = useSizes();
  const up = useImportUpload({ initial, statusUrl, pollMs, makeSecret: createSecret, now });
  const [file, setFile] = useState<File | null>(null);
  const [formFor, setFormFor] = useState<number | null>(null);
  const [confirm, setConfirm] = useState(false);
  const fieldId = useId();
  const progressId = useId();
  const view = viewOf(up, formFor);
  const imp = up.imp;
  const when = (time: number | string) => format.dateTime(new Date(time), { dateStyle: "medium", timeStyle: "short" });

  function words(notice: Notice): string {
    switch (notice.kind) {
      case "refusal":
        return t(`refusal.${notice.key}`, { time: notice.time === undefined ? "" : when(notice.time) });
      case "wrongFile": {
        const [picked, started] = apart(notice.picked, notice.size);
        return t("wrongFile", { picked, size: started });
      }
      case "noAddress":
        return t("noAddress");
      case "backendDown":
        return states("backendDown");
      case "failed":
        return token("failed");
    }
  }

  function progress(done: number, total: number, label: string): ReactNode {
    const percent = total > 0 ? Math.round(Math.min(done / total, 1) * PERCENT) : 0;
    return (
      <div className="flex flex-col gap-1.5">
        <p id={progressId}>{label}</p>
        <div
          role="progressbar"
          aria-labelledby={progressId}
          aria-valuemin={0}
          aria-valuemax={PERCENT}
          aria-valuenow={percent}
          className="h-2 rounded-full bg-surface-3"
        >
          <div className="h-full rounded-full bg-accent" style={{ width: `${percent}%` }} />
        </div>
      </div>
    );
  }

  const fileField = (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={fieldId} className="text-sm font-medium">
        {t("file")}
      </label>
      <input
        id={fieldId}
        type="file"
        accept=".zip,application/zip"
        className="block w-full text-sm text-muted file:mr-3 file:h-touch file:rounded-control file:border-0 file:bg-surface-2 file:px-4 file:text-sm file:font-semibold file:text-text"
        onChange={(event) => setFile(event.target.files?.[0] ?? null)}
      />
      {file ? <p className="text-muted">{t("chosen", { size: size(file.size) })}</p> : null}
    </div>
  );

  const cancelButton = (
    <Button type="button" variant="outline" onClick={() => setConfirm(true)}>
      <X aria-hidden />
      {t("cancel")}
    </Button>
  );

  const goOnButton = (label: string, busy = false) => (
    <Button type="button" disabled={busy || file === null} onClick={() => up.goOn(file)}>
      <Play aria-hidden />
      {label}
    </Button>
  );

  function body(): ReactNode {
    switch (view) {
      case "form":
        return (
          <>
            {imp && hasEnded(imp.state) ? <ImportResult imp={imp} /> : null}
            <p className="text-muted">
              {t("howTo")}{" "}
              <a
                href={IMPORT_GUIDE_URL}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 font-semibold text-accent-ink hover:underline"
              >
                {t("howToLink")}
                <ExternalLink aria-hidden className="size-4" />
              </a>
            </p>
            <p className="text-muted">{t("deleted")}</p>
            {up.supported === false ? (
              <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 font-medium text-bad">
                {t("noLocks")}
              </p>
            ) : null}
            {fileField}
            <Button
              type="button"
              className="self-start"
              disabled={up.supported !== true || file === null || file.size === 0 || up.local.kind === "opening"}
              onClick={() => file && up.start(file)}
            >
              <FileUp aria-hidden />
              {t("start")}
            </Button>
          </>
        );
      case "ended":
        return (
          <>
            {imp ? <ImportResult imp={imp} /> : null}
            <Button
              type="button"
              variant="outline"
              className="self-start"
              onClick={() => {
                up.another();
                setFile(null);
                setFormFor(imp?.id ?? null);
              }}
            >
              {t("another")}
            </Button>
          </>
        );
      case "sending": {
        if (up.local.kind !== "sending" || !imp) return null;
        const { sent, received, piece, retry } = up.local;
        const bytes = up.pieceBytes;
        const n = bytes ? Math.floor((piece?.start ?? received) / bytes) + 1 : 0;
        return (
          <>
            {progress(sent, imp.size, t("sending", { sent: size(sent), size: size(imp.size) }))}
            {bytes ? <p className="text-muted">{t("piece", { n: Math.min(n, pieceCount(imp.size, bytes)), count: pieceCount(imp.size, bytes) })}</p> : null}
            {retry ? (
              <p role="status" className="font-medium">
                {t("retrying", { seconds: Math.round(retry.delayMs / 1_000) })}
              </p>
            ) : null}
            <p className="text-muted">{t("keepOpen")}</p>
            <div className="flex flex-wrap gap-2">{cancelButton}</div>
          </>
        );
      }
      case "broken": {
        if (up.local.kind !== "broken" || !imp) return null;
        const { reason, received, retryAt } = up.local;
        const reasonWords =
          reason === "tries"
            ? t("brokenOff", { sent: size(received), size: size(imp.size) })
            : reason === "unreachable"
              ? t("unreachable")
              : reason === "no_room"
                ? t("refusal.no_room_piece", { time: retryAt === null ? "" : when(retryAt) })
                : reason === "other_sender"
                  ? t("otherSender")
                  : reason === "too_large"
                    ? t("refusal.piece_too_large")
                    : t("refusal.length_required");
        const canGoOn = reason !== "too_large" && reason !== "length_required";
        return (
          <>
            {progress(received, imp.size, t("sending", { sent: size(received), size: size(imp.size) }))}
            <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 font-medium text-bad" data-testid="health-import-broken">
              {reasonWords}
            </p>
            <div className="flex flex-wrap gap-2">
              {canGoOn ? goOnButton(t("goOn")) : null}
              {cancelButton}
            </div>
          </>
        );
      }
      case "takenOver":
      case "ranOut":
        if (!imp) return null;
        return (
          <>
            {progress(imp.received, imp.size, t("sending", { sent: size(imp.received), size: size(imp.size) }))}
            <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 font-medium text-bad">
              {t(view)}
            </p>
            <div className="flex flex-wrap gap-2">
              {/* Past its 24 hours the upload gets no new token: the cancel alone, as for a refused piece. */}
              {view === "takenOver" ? goOnButton(t("goOnHere")) : null}
              {cancelButton}
            </div>
          </>
        );
      case "queued":
        return (
          <>
            <p role="status" className="font-medium">
              {t("state.queued")}
            </p>
            <div className="flex flex-wrap gap-2">{cancelButton}</div>
          </>
        );
      case "reading":
        if (!imp) return null;
        return (
          <>
            {progress(imp.read, imp.size, t("state.reading", { read: size(imp.read), size: size(imp.size) }))}
            <div className="flex flex-wrap gap-2">{cancelButton}</div>
          </>
        );
      case "noLocks":
      case "otherTab":
      case "noAddress":
        if (!imp) return null;
        return (
          <>
            {progress(imp.received, imp.size, t("sending", { sent: size(imp.received), size: size(imp.size) }))}
            <p role={view === "otherTab" ? "status" : "alert"} className="rounded-control bg-surface-2 px-3 py-2 font-medium" data-testid={`health-import-${view}`}>
              {t(view)}
            </p>
            <div className="flex flex-wrap gap-2">{cancelButton}</div>
          </>
        );
      case "resume":
      case "tokening":
        if (!imp) return null;
        return (
          <>
            {progress(imp.received, imp.size, t("resume", { received: size(imp.received), size: size(imp.size), time: when(imp.expires_at) }))}
            {fileField}
            <div className="flex flex-wrap gap-2">
              {goOnButton(t("goOn"), view === "tokening")}
              {cancelButton}
            </div>
          </>
        );
    }
  }

  return (
    <div className="flex flex-col gap-3 text-sm" data-testid="health-import" data-view={view}>
      {up.notice ? (
        <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 font-medium text-bad" data-testid="health-import-notice">
          {words(up.notice)}
        </p>
      ) : null}
      {body()}
      <ConfirmSheet
        open={confirm}
        onOpenChange={(open) => {
          if (!open && !up.cancelling) setConfirm(false);
        }}
        title={t("cancelTitle")}
        description={t("cancelBody")}
        confirmLabel={t("cancel")}
        cancelLabel={t("keep")}
        closeLabel={common("close")}
        busy={up.cancelling}
        error={up.cancelError ? words(up.cancelError) : undefined}
        onConfirm={() => {
          void up.cancel().then((close) => {
            if (close) setConfirm(false);
          });
        }}
      />
    </div>
  );
}
