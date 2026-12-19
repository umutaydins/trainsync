"use client";

import { ChevronDown, History, RotateCcw } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmSheet } from "@/components/ui/confirm-sheet";
import { useToast } from "@/components/ui/toast";
import { ProgramChanges } from "@/features/training/components/program-changes";
import { reasonParts } from "@/features/training/program-changes";
import type { ProgramDiff, ProgramOut, ProgramVersion, ProgramVersionPage } from "@/features/training/types";
import { bffGet } from "@/lib/bff-get";
import { post } from "@/lib/mutate";

type Failure = { status: number; error: string };

/** The revert and diff routes' refusals (`training/` routes), as message keys under `training.versions.errors`. */
export function versionErrorKey({ status }: Failure): "cannotRevert" | "notFound" | "backendDown" | "failed" {
  if (status === 400) return "cannotRevert";
  if (status === 404) return "notFound";
  if (status === 0 || status === 502 || status === 504) return "backendDown";
  return "failed";
}

function useVersionError(): (failure: Failure) => string {
  const t = useTranslations("training.versions.errors");
  const states = useTranslations("common.states");
  return (failure) => {
    const key = versionErrorKey(failure);
    return key === "backendDown" ? states("backendDown") : t(key);
  };
}

/**
 * `/training/programs/[id]/history` (P9.8, spec items 3 and 7): every version of a program, newest
 * first, with who made it, why (a weekly review's rules as words), its changes against the version
 * before, and the way back to it as a new version.
 */
export function ProgramHistory({ program, initial }: { program: Pick<ProgramOut, "id" | "name">; initial: ProgramVersionPage }) {
  const t = useTranslations("training.versions");
  const common = useTranslations("common.actions");
  const toast = useToast();
  const errorOf = useVersionError();
  const [current, setCurrent] = useState(initial.current_version);
  const [versions, setVersions] = useState(initial.items);
  const [next, setNext] = useState(initial.next_before);
  const [target, setTarget] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const path = `/v1/training/programs/${program.id}`;

  async function older() {
    if (next == null) return;
    setBusy(true);
    const result = await bffGet<ProgramVersionPage>(`${path}/versions`, { before: next });
    setBusy(false);
    if (!result.ok || !result.data) return setLoadError(errorOf(result.ok ? { status: 500, error: "" } : result));
    const page = result.data;
    setLoadError(null);
    setVersions((list) => [...list, ...page.items]);
    setNext(page.next_before);
  }

  async function revert(version: number) {
    setBusy(true);
    setError(null);
    const result = await post<ProgramOut>(`${path}/revert`, { version });
    if (!result.ok || !result.data) {
      setBusy(false);
      return setError(errorOf(result.ok ? { status: 500, error: "" } : result));
    }
    // The list read again says which version the program is at now: a revert to the content it
    // has already writes nothing (the answer is then the current version).
    const fresh = await bffGet<ProgramVersionPage>(`${path}/versions`);
    setBusy(false);
    setTarget(null);
    if (!fresh.ok || !fresh.data) return setLoadError(errorOf(fresh.ok ? { status: 500, error: "" } : fresh));
    const now = fresh.data.current_version;
    if (now === current) return toast(t("already", { version }), "neutral");
    setCurrent(now);
    setVersions(fresh.data.items);
    setNext(fresh.data.next_before);
    toast(t("reverted", { version, now }), "ok");
  }

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted">{t("current", { version: current })}</p>
      <ol className="flex flex-col gap-3" aria-label={t("list", { name: program.name })}>
        {versions.map((v) => (
          <VersionItem
            key={v.version}
            programId={program.id}
            version={v}
            current={v.version === current}
            busy={busy}
            onRevert={() => {
              setError(null);
              setTarget(v.version);
            }}
          />
        ))}
      </ol>
      {loadError ? (
        <p role="alert" className="text-sm text-bad">
          {loadError}
        </p>
      ) : null}
      {next != null ? (
        <Button variant="secondary" className="self-start" disabled={busy} onClick={() => void older()}>
          {t("older")}
        </Button>
      ) : null}
      <ConfirmSheet
        open={target !== null}
        onOpenChange={(open) => {
          if (!open) setTarget(null);
          setError(null);
        }}
        title={t("revertTitle", { version: target ?? 0 })}
        description={t("revertBody", { version: target ?? 0 })}
        confirmLabel={t("revert")}
        cancelLabel={common("cancel")}
        closeLabel={common("close")}
        busy={busy}
        error={error ?? undefined}
        onConfirm={() => {
          if (target !== null) void revert(target);
        }}
      />
    </div>
  );
}

function VersionItem({
  programId,
  version,
  current,
  busy,
  onRevert,
}: {
  programId: number;
  version: ProgramVersion;
  current: boolean;
  busy: boolean;
  onRevert: () => void;
}) {
  const t = useTranslations("training.versions");
  const format = useFormatter();
  const errorOf = useVersionError();
  const [open, setOpen] = useState(false);
  const [diff, setDiff] = useState<ProgramDiff | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const first = version.version === 1;
  const who =
    version.change_source === "engine"
      ? t("by.engine")
      : version.change_source === "llm"
        ? t("by.llm")
        : first
          ? t("by.created")
          : t("by.user");
  const parts = reasonParts(version);

  async function toggle() {
    const opening = !open;
    setOpen(opening);
    if (!opening || diff || first) return;
    const result = await bffGet<ProgramDiff>(`/v1/training/programs/${programId}/diff`, { from: version.version - 1, to: version.version });
    if (result.ok && result.data) {
      setDiff(result.data);
      setFailed(null);
    } else {
      setFailed(errorOf(result.ok ? { status: 500, error: "" } : result));
    }
  }

  return (
    <li className="rounded-card border border-border bg-surface p-4" data-version={version.version}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-semibold">
            <History aria-hidden className="size-4 text-muted" />
            {t("version", { version: version.version })}
            {current ? <Badge tone="accent">{t("now")}</Badge> : null}
          </p>
          <p className="text-sm text-muted">
            {format.dateTime(new Date(version.created_at), { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })} · {who}
          </p>
          {version.restored_version != null ? <p className="text-sm">{t("restored", { version: version.restored_version })}</p> : null}
          {parts.length > 0 ? (
            <p className="text-sm" data-testid="version-reason">
              {t("why")}{" "}
              {parts.map((part, index) => (
                <span key={index}>
                  {index > 0 ? ", " : null}
                  {"rule" in part ? t(`rules.${part.rule}`) : version.change_source === "user" ? `“${part.text}”` : part.text}
                </span>
              ))}
            </p>
          ) : null}
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        {first ? null : (
          <Button variant="ghost" aria-expanded={open} onClick={() => void toggle()}>
            <ChevronDown aria-hidden className={open ? "rotate-180" : undefined} />
            {open ? t("hideChanges") : t("showChanges")}
          </Button>
        )}
        {current ? null : (
          <Button variant="secondary" disabled={busy} onClick={onRevert} aria-label={t("revertLabel", { version: version.version })}>
            <RotateCcw aria-hidden />
            {t("revert")}
          </Button>
        )}
      </div>
      {open && !first ? (
        <div className="mt-3 border-t border-border pt-3">
          {failed ? (
            <p role="alert" className="text-sm text-bad">
              {failed}
            </p>
          ) : diff ? (
            <ProgramChanges diff={diff} />
          ) : (
            <p className="text-sm text-muted">{t("loadingChanges")}</p>
          )}
        </div>
      ) : null}
    </li>
  );
}
