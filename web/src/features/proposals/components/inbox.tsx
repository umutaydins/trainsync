"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import type { Profile } from "@/features/nutrition/types";
import { DraftForm, type DraftOut, LeftOutList } from "@/features/proposals/components/llm-parts";
import { ProposalCard } from "@/features/proposals/components/proposal-card";
import { PAGE_SIZE, PENDING_LIMIT, PROPOSALS, type Proposal, type ProposalPage } from "@/features/proposals/types";
import { bffGet } from "@/lib/bff-get";

/**
 * `/proposals`: what waits first, then what was decided, newest first, with older ones by `before`.
 * A decision moves its card from the first list to the top of the second with the API's answer.
 */
export function Inbox({
  pending,
  page,
  profile: initialProfile = null,
  emergency = null,
}: {
  pending: ProposalPage;
  page: ProposalPage;
  profile?: Profile | null;
  /** The emergency number of `/v1/me/settings`, for the calm text of a draft that speaks of distress. */
  emergency?: string | null;
}) {
  const t = useTranslations("proposals");
  const [waiting, setWaiting] = useState(pending.items);
  const [decided, setDecided] = useState(page.items.filter((p) => p.status !== "pending"));
  const [next, setNext] = useState(page.next_before ?? null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [profile, setProfile] = useState(initialProfile);
  const [drafted, setDrafted] = useState<DraftOut | null>(null);
  // The layer is on for the server (`llm_enabled`); with it off, nothing of it is rendered (Fixed 6).
  const llm = page.llm_enabled;

  function onDraft(answer: DraftOut) {
    setDrafted(answer);
    const made = answer.proposal;
    if (made) setWaiting((items) => [made, ...items.filter((p) => p.id !== made.id)]);
  }

  function onDecided(proposal: Proposal) {
    setWaiting((items) => items.filter((p) => p.id !== proposal.id));
    setDecided((items) => [proposal, ...items.filter((p) => p.id !== proposal.id)]);
  }

  async function reload(text: string) {
    setNotice(text);
    const [open, first] = await Promise.all([
      bffGet<ProposalPage>(PROPOSALS, { status: "pending", limit: PENDING_LIMIT }),
      bffGet<ProposalPage>(PROPOSALS, { limit: PAGE_SIZE }),
    ]);
    if (open.ok && open.data && first.ok && first.data) {
      setWaiting(open.data.items);
      setDecided(first.data.items.filter((p) => p.status !== "pending"));
      setNext(first.data.next_before ?? null);
    }
  }

  async function older() {
    if (next == null) return;
    setBusy(true);
    setFailed(false);
    const result = await bffGet<ProposalPage>(PROPOSALS, { limit: PAGE_SIZE, before: next });
    setBusy(false);
    if (!result.ok || !result.data) return setFailed(true);
    const more = result.data.items.filter((p) => p.status !== "pending");
    setDecided((items) => [...items, ...more.filter((p) => !items.some((i) => i.id === p.id))]);
    setNext(result.data.next_before ?? null);
  }

  return (
    <div className="flex flex-col gap-6">
      <p className="text-sm text-muted">
        {t("minorHint")}{" "}
        <Link href="/me/coach#coach-review" className="font-semibold text-accent-ink hover:underline">
          {t("minorLink")}
        </Link>
      </p>
      {llm ? <DraftForm emergency={emergency} onDrafted={onDraft} /> : null}
      {drafted && !drafted.proposal ? (
        <div className="flex flex-col gap-2 rounded-control border border-dashed border-border p-4" data-testid="draft-nothing">
          <p className="text-sm font-medium">{t("llm.draftNone")}</p>
          <LeftOutList items={drafted.left_out} />
        </div>
      ) : null}
      {notice ? (
        <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 text-sm font-medium text-bad">
          {notice}
        </p>
      ) : null}
      <section aria-labelledby="proposals-waiting" className="flex flex-col gap-3">
        <h2 id="proposals-waiting" className="text-sm font-bold tracking-wide text-muted uppercase">
          {t("waiting")}
        </h2>
        {waiting.length === 0 ? (
          <p className="rounded-control border border-dashed border-border px-4 py-6 text-center text-sm text-muted" data-testid="proposals-none-waiting">
            {t("noneWaiting")}
          </p>
        ) : (
          waiting.map((proposal) => <ProposalCard key={proposal.id} proposal={proposal} profile={profile} llm={llm} leftOut={drafted?.proposal?.id === proposal.id ? drafted.left_out : undefined} onDecided={onDecided} onReload={(text) => void reload(text)} onProfile={setProfile} />)
        )}
      </section>
      <section aria-labelledby="proposals-decided" className="flex flex-col gap-3">
        <h2 id="proposals-decided" className="text-sm font-bold tracking-wide text-muted uppercase">
          {t("decided")}
        </h2>
        {decided.length === 0 && next == null ? (
          <p className="text-sm text-muted">{t("noneDecided")}</p>
        ) : (
          decided.map((proposal) => <ProposalCard key={proposal.id} proposal={proposal} profile={profile} llm={llm} onDecided={onDecided} onReload={(text) => void reload(text)} onProfile={setProfile} />)
        )}
        {next != null ? (
          <Button type="button" variant="outline" className="self-start" disabled={busy} onClick={() => void older()}>
            {t("older")}
          </Button>
        ) : null}
        {failed ? (
          <p role="alert" className="text-sm font-medium text-bad">
            {t("olderFailed")}
          </p>
        ) : null}
      </section>
    </div>
  );
}
