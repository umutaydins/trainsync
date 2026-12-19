"use client";

import { Check, X } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { useId, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmSheet } from "@/components/ui/confirm-sheet";
import { useProposalError } from "@/features/proposals/errors";
import { approveBody, choices } from "@/features/proposals/selection";
import { NOTE_MAX, PROPOSALS, isOpen, type Proposal, type ProposedChange } from "@/features/proposals/types";
import { useProposalWords } from "@/features/proposals/components/proposal-words";
import { Explain, LeftOutList, type LeftOutChange } from "@/features/proposals/components/llm-parts";
import { TargetNotes, WayBack } from "@/features/proposals/components/target-parts";
import type { Profile } from "@/features/nutrition/types";
import { post } from "@/lib/mutate";

const TONE = { pending: "accent", approved: "ok", applied: "ok", rejected: "neutral", expired: "neutral" } as const;

/**
 * One proposal of the weekly review (ADR 0045): its title and state, each reason's sentence with what
 * the rule saw and its changes. While it is open, a checkbox per change (one for the changes of an
 * `atomic` reason), "Approve all", "Approve selected" and "Reject" with an optional note; a stale one
 * can only be rejected. Once decided, what became of it, and for a program the version it made; a
 * proposal of targets says why each is proposed and, once approved, has the way back.
 */
export function ProposalCard({
  proposal,
  profile = null,
  llm = false,
  leftOut = [],
  onDecided,
  onReload,
  onProfile = () => undefined,
}: {
  proposal: Proposal;
  /** The nutrition profile as last read: a target proposal's way back shows only while it holds what the approval wrote. */
  profile?: Profile | null;
  /** The language model's layer is on (`llm_enabled`): "Explain" under the proposal. */
  llm?: boolean;
  /** What the rules took out of the draft that made this proposal, right after the draft. */
  leftOut?: readonly LeftOutChange[];
  onDecided: (proposal: Proposal) => void;
  onReload: (notice: string) => void;
  onProfile?: (profile: Profile | null) => void;
}) {
  const t = useTranslations("proposals");
  const common = useTranslations("common.actions");
  const format = useFormatter();
  const words = useProposalWords(proposal);
  const message = useProposalError();
  const noteId = useId();
  const open = isOpen(proposal);
  const [chosen, setChosen] = useState<ReadonlySet<number>>(new Set());
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const all = choices(proposal);
  // A choice stands at its first change; the other changes of an atomic reason stand inside it.
  const groups = new Map(all.map((choice) => [choice.indices[0]!, choice]));
  const inside = new Set(all.flatMap((choice) => choice.indices.slice(1)));
  const decided = proposal.status === "approved" || proposal.status === "applied";

  function toggle(indices: number[], on: boolean) {
    setChosen((current) => {
      const next = new Set(current);
      for (const index of indices) {
        if (on) next.add(index);
        else next.delete(index);
      }
      return next;
    });
  }

  async function send(action: "approve" | "reject", body: object) {
    setBusy(true);
    setError(null);
    const result = await post<Proposal>(`${PROPOSALS}/${proposal.id}/${action}`, body);
    setBusy(false);
    if (result.ok && result.data) {
      setRejecting(false);
      onDecided(result.data);
      return;
    }
    if (!result.ok) {
      // Decided or out of date meanwhile (in the bot, another tab): the lists are read again, and the
      // inbox says why, since the card can move to the decided ones.
      if (result.status === 409) {
        setRejecting(false);
        onReload(message(result));
      } else {
        setError(message(result));
      }
    }
  }

  function row(change: ProposedChange, first: boolean, saw: string) {
    const text = words.line(change);
    const shown = first && saw ? `${text} (${saw})` : text;
    const leftOut = decided && !change.applied;
    return (
      <span>
        {shown}
        {leftOut ? <span className="text-muted"> · {t("leftOut")}</span> : null}
      </span>
    );
  }

  return (
    <article aria-labelledby={`proposal-${proposal.id}`} className="flex flex-col gap-4 rounded-card border border-border bg-surface p-4 shadow-card sm:p-5" data-testid="proposal" data-proposal-id={proposal.id}>
      <header className="flex flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={TONE[proposal.status]}>{t(`status.${proposal.status}`)}</Badge>
          {proposal.decided_at ? <span className="text-sm text-muted">{format.dateTime(new Date(proposal.decided_at), { dateStyle: "medium" })}</span> : null}
        </div>
        <h2 id={`proposal-${proposal.id}`} className="text-lg font-bold tracking-tight">
          {words.title()}
        </h2>
        {proposal.status === "pending" && proposal.stale ? (
          <p className="text-sm font-medium text-muted" data-testid="proposal-stale">
            {t(`stale.${proposal.kind}`)}
          </p>
        ) : null}
      </header>

      <div className="flex flex-col gap-4">
        {words.said().map((said, s) => (
          <section key={s} className="flex flex-col gap-2" data-testid="proposal-reason">
            {said.why ? <p className="font-medium">{said.why}</p> : null}
            <ul className="flex flex-col gap-2 text-sm">
              {said.parts.flatMap((part) =>
                part.changes.map((change, c) => {
                  const choice = groups.get(change.index);
                  if (open && choice?.atomic) {
                    const members = part.changes.filter((m) => choice.indices.includes(m.index));
                    return (
                      <li key={change.index}>
                        <label className="flex items-start gap-3">
                          <input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-accent" checked={choice.indices.every((i) => chosen.has(i))} onChange={(event) => toggle(choice.indices, event.target.checked)} disabled={busy} />
                          <span className="flex flex-col gap-1">
                            <span className="font-medium">{t("atomic")}</span>
                            {members.map((member, m) => (
                              <span key={member.index}>{row(member, m === 0, part.saw)}</span>
                            ))}
                          </span>
                        </label>
                      </li>
                    );
                  }
                  if (open && inside.has(change.index)) return [];
                  return (
                    <li key={change.index}>
                      {open ? (
                        <label className="flex items-start gap-3">
                          <input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-accent" checked={chosen.has(change.index)} onChange={(event) => toggle([change.index], event.target.checked)} disabled={busy} />
                          {row(change, c === 0, part.saw)}
                        </label>
                      ) : (
                        <span className="flex gap-2">
                          <span aria-hidden>•</span>
                          {row(change, c === 0, part.saw)}
                        </span>
                      )}
                    </li>
                  );
                }),
              )}
            </ul>
          </section>
        ))}
      </div>

      {proposal.kind === "nutrition" ? <TargetNotes proposal={proposal} /> : null}
      <LeftOutList items={leftOut} />
      <WayBack proposal={proposal} profile={profile} onProfile={onProfile} />
      {proposal.note ? <p className="text-sm text-muted">{t("note", { note: proposal.note })}</p> : null}
      {decided && proposal.kind === "program" && proposal.applied_version != null && proposal.program_id != null ? (
        <Link href={`/training/programs/${proposal.program_id}/history`} className="self-start text-sm font-semibold text-accent-ink hover:underline">
          {t("version", { version: proposal.applied_version })}
        </Link>
      ) : null}

      {proposal.status === "pending" ? (
        <div className="flex flex-wrap gap-2">
          {open ? (
            <>
              <Button type="button" disabled={busy} onClick={() => void send("approve", {})}>
                <Check aria-hidden />
                {t("approveAll")}
              </Button>
              <Button type="button" variant="secondary" disabled={busy || chosen.size === 0} onClick={() => void send("approve", approveBody(chosen))}>
                {t("approveSelected", { count: chosen.size })}
              </Button>
            </>
          ) : null}
          <Button type="button" variant="outline" disabled={busy} onClick={() => setRejecting(true)}>
            <X aria-hidden />
            {t("reject")}
          </Button>
        </div>
      ) : null}
      {llm ? <Explain proposal={proposal} /> : null}
      {error && !rejecting ? (
        <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 text-sm font-medium text-bad">
          {error}
        </p>
      ) : null}
      <ConfirmSheet
        open={rejecting}
        onOpenChange={(value) => {
          setRejecting(value);
          setError(null);
        }}
        title={t("rejectTitle")}
        description={t(`rejectBody.${proposal.kind}`)}
        confirmLabel={t("reject")}
        cancelLabel={common("cancel")}
        closeLabel={common("close")}
        busy={busy}
        error={error ?? undefined}
        onConfirm={() => void send("reject", note.trim() ? { note: note.trim() } : {})}
      >
        <div className="flex flex-col gap-1.5">
          <label htmlFor={noteId} className="text-sm font-medium">
            {t("noteLabel")}
          </label>
          <textarea id={noteId} value={note} maxLength={NOTE_MAX} rows={3} onChange={(event) => setNote(event.target.value)} className="rounded-control border border-border bg-surface px-3 py-2 text-sm" />
          <p className="text-xs text-muted">{t("noteHint", { count: note.length, max: NOTE_MAX })}</p>
        </div>
      </ConfirmSheet>
    </article>
  );
}
