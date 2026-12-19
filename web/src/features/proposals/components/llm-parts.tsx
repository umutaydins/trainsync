"use client";

import { Sparkles } from "lucide-react";
import { useTranslations } from "next-intl";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { PROPOSALS, type Proposal } from "@/features/proposals/types";
import type { components } from "@/lib/api-types";
import { post } from "@/lib/mutate";

type Schemas = components["schemas"];
export type DraftOut = Schemas["DraftOut"];
export type LeftOutChange = Schemas["LeftOutChange"];
type Explanation = Schemas["ExplanationOut"];

/** `MAX_WISH_LENGTH` of `proposals/llm/schemas.py` (`DraftIn.request`, 1 to 300 characters). */
export const WISH_MAX = 300;

/** The draft's refusals (`proposals/llm/refusals.py`, the router's 404 for no program), by `detail`. */
const DRAFT_CODES = [
  "mentions_pain",
  "mentions_distress",
  "proposal_pending",
  "program_changed",
  "llm_daily_limit",
  "llm_timeout",
  "llm_unavailable",
  "llm_no_answer",
  "llm_disabled",
] as const;
const EXPLAIN_CODES = ["llm_daily_limit", "llm_timeout", "llm_unavailable", "llm_no_answer", "llm_disabled"] as const;

type DraftKey = (typeof DRAFT_CODES)[number] | "noProgram" | "failed";
type ExplainKey = (typeof EXPLAIN_CODES)[number] | "notFound" | "backendDown" | "failed";

const isDown = (status: number) => status === 0 || status === 502 || status === 504;

export function draftErrorKey({ status, error }: { status: number; error: string }): DraftKey | "backendDown" {
  if ((DRAFT_CODES as readonly string[]).includes(error)) return error as DraftKey;
  if (status === 404 && error === "no active program") return "noProgram";
  return isDown(status) ? "backendDown" : "failed";
}

export function explainErrorKey({ status, error }: { status: number; error: string }): ExplainKey {
  if ((EXPLAIN_CODES as readonly string[]).includes(error)) return error as ExplainKey;
  if (status === 404 && error === "proposal not found") return "notFound";
  return isDown(status) ? "backendDown" : "failed";
}

/**
 * Above the inbox while the language model's layer is on (`llm_enabled`, ADR 0047): a wish of 1 to
 * 300 characters, sent with `POST /v1/proposals/draft` after a notice that it goes to Anthropic and
 * that nothing about one's health belongs in it (the server knows only some such words, M6). The
 * call can take up to 25 seconds: the button says that it waits, and a second press does nothing.
 */
export function DraftForm({ emergency, onDrafted }: { emergency: string | null; onDrafted: (answer: DraftOut) => void }) {
  const t = useTranslations("proposals.llm");
  const states = useTranslations("common.states");
  const id = useId();
  const [wish, setWish] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);
  const text = wish.trim();

  async function send() {
    if (sending.current || text.length === 0 || text.length > WISH_MAX) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    const result = await post<DraftOut>(`${PROPOSALS}/draft`, { request: text });
    sending.current = false;
    setBusy(false);
    if (result.ok && result.data) {
      setWish("");
      return onDrafted(result.data);
    }
    if (result.ok) return setError(t("draftErrors.failed"));
    const key = draftErrorKey(result);
    if (key === "backendDown") return setError(states("backendDown"));
    // The emergency number of the user's country (`/v1/me/settings`); without it, no number is guessed.
    if (key === "mentions_distress") return setError(emergency ? t("draftErrors.mentions_distress", { emergency }) : t("draftErrors.mentions_distressNoNumber"));
    setError(t(`draftErrors.${key}`));
  }

  return (
    <section aria-labelledby={`${id}-title`} className="flex flex-col gap-3 rounded-card border border-border bg-surface p-4 shadow-card sm:p-5" data-testid="draft-form">
      <h2 id={`${id}-title`} className="flex items-center gap-2 font-bold">
        <Sparkles aria-hidden className="size-4 text-accent-ink" />
        {t("draftTitle")}
      </h2>
      <p className="text-sm text-muted" id={`${id}-notice`}>
        {t("draftNotice")}
      </p>
      <form
        className="flex flex-col gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        <label htmlFor={`${id}-wish`} className="text-sm font-medium">
          {t("draftLabel")}
        </label>
        <textarea
          id={`${id}-wish`}
          value={wish}
          maxLength={WISH_MAX}
          rows={3}
          aria-describedby={`${id}-notice ${id}-count`}
          onChange={(event) => setWish(event.target.value)}
          className="rounded-control border border-border bg-surface px-3 py-2 text-sm"
        />
        <p id={`${id}-count`} className="text-xs text-muted">
          {t("draftCount", { count: wish.length, max: WISH_MAX })}
        </p>
        <Button type="submit" className="self-start" disabled={busy || text.length === 0} aria-busy={busy}>
          {busy ? t("draftWaiting") : t("draftSend")}
        </Button>
      </form>
      {error ? (
        <p role="alert" className="rounded-control bg-bad-soft px-3 py-2 text-sm font-medium text-bad">
          {error}
        </p>
      ) : null}
    </section>
  );
}

/** What the rules took out of a draft (`left_out`, fifteen codes), each after its place where it has one. */
export function LeftOutList({ items }: { items: readonly LeftOutChange[] }) {
  const t = useTranslations("proposals.llm");
  if (items.length === 0) return null;
  return (
    <div className="flex flex-col gap-1 text-sm" data-testid="left-out">
      <p className="font-medium">{t("leftOutTitle")}</p>
      <ul className="flex list-disc flex-col gap-1 pl-5">
        {items.map((item, index) => {
          const why = t(`leftOut.${item.code}`);
          return (
            <li key={index}>
              {item.day_index != null && item.exercise_name != null ? t("leftOutAt", { exercise: item.exercise_name, day: item.day_index + 1, why }) : why}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/**
 * Under a proposal of any state while the layer is on: what an explanation sends, then the button.
 * A program's proposal is explained by the model (`EXPLAIN_NOTICE`: its reasons and numbers, the
 * exercises and the loads lifted); a proposal of targets by a fixed text, and nothing is sent. The
 * text stands below the proposal's own reasons, never in their place, with who wrote it.
 */
export function Explain({ proposal }: { proposal: Proposal }) {
  const t = useTranslations("proposals.llm");
  const states = useTranslations("common.states");
  const notFound = useTranslations("proposals.errors")("notFound");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Explanation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const targets = proposal.kind === "nutrition";

  async function ask() {
    // The button is disabled while it asks: a second press does nothing.
    setBusy(true);
    setError(null);
    const result = await post<Explanation>(`${PROPOSALS}/${proposal.id}/explanation`, {});
    setBusy(false);
    if (result.ok && result.data) return setAnswer(result.data);
    if (result.ok) return setError(t("draftErrors.failed"));
    const key = explainErrorKey(result);
    setError(key === "backendDown" ? states("backendDown") : key === "notFound" ? notFound : key === "failed" ? t("draftErrors.failed") : t(`explainErrors.${key}`));
  }

  return (
    <div className="flex flex-col gap-2 border-t border-border pt-3 text-sm" data-testid="explain">
      {answer ? (
        <div className="flex flex-col gap-2 rounded-control bg-surface-2 p-3" data-testid="explanation" lang={answer.lang}>
          <p className="text-xs font-semibold text-muted">{answer.source === "llm" ? t("byModel") : t("byRules")}</p>
          {answer.text.split(/\n\s*\n/).map((paragraph, index) => (
            <p key={index}>{paragraph}</p>
          ))}
        </div>
      ) : (
        <>
          <p className="text-muted">{targets ? t("explainTargetsNotice") : t("explainNotice")}</p>
          <Button type="button" variant="outline" className="self-start" disabled={busy} aria-busy={busy} onClick={() => void ask()}>
            {busy ? t("explainAsked") : targets ? t("explainTargets") : t("explain")}
          </Button>
        </>
      )}
      {error ? (
        <p role="alert" className="text-sm font-medium text-bad">
          {error}
        </p>
      ) : null}
    </div>
  );
}
