"use client";

import { CircleSlash, Pencil } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Badge, type Tone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Segmented } from "@/components/ui/segmented";
import { ResponsiveSheet } from "@/components/ui/sheet";
import { Empty } from "@/components/ui/states";
import { useToast } from "@/components/ui/toast";
import { useHevyError } from "@/features/hevy/errors";
import {
  LINK_STATES,
  LINKS_PAGE_SIZE,
  type HevyLink,
  type HevyLinkCounts,
  type HevyLinkIn,
  type HevyLinkPage,
  type LinkOrigin,
  type LinkState,
} from "@/features/hevy/types";
import { LoadFailed } from "@/features/shell/components/load-failed";
import { ExercisePicker } from "@/features/training/components/exercise-picker";
import type { Exercise } from "@/features/training/types";
import { bffGet } from "@/lib/bff-get";
import { put } from "@/lib/mutate";

const ORIGIN_TONES: Record<LinkOrigin, Tone> = {
  builtin: "neutral",
  created: "accent",
  untracked: "warn",
  pending: "neutral",
  manual: "ok",
  pushed: "accent",
};

/** The first filter with links in it, in the order of the filter: the links to review first. */
export function defaultLinkState(counts: HevyLinkCounts): LinkState {
  const count: Record<Exclude<LinkState, "all">, number> = {
    untracked: counts.untracked,
    created: counts.created,
    pending: counts.pending,
  };
  return LINK_STATES.find((state) => state !== "all" && count[state] > 0) ?? "all";
}

/**
 * `/me/connections/hevy/exercises` (scope items 2 and 8): each Hevy exercise template with Hevy's own
 * title, who decided its link (`origin`), and the trainsync exercise it stands for; "Change" opens the
 * existing exercise picker, searched rather than scrolled, with "Not tracked" beside it.
 *
 * A built-in match is trainsync's guess from a map of Hevy's library, so the list says so and shows
 * the title as the user's Hevy list has it (`docs/research/hevy-builtin-template-ids.md`,
 * implication 10).
 */
export function LinksList({
  initialState,
  initial,
  counts,
  exercises,
}: {
  initialState: LinkState;
  initial: HevyLinkPage;
  counts: HevyLinkCounts;
  exercises: Exercise[];
}) {
  const t = useTranslations("hevy.links");
  const common = useTranslations("common.actions");
  const states = useTranslations("common.states");
  const toast = useToast();
  const message = useHevyError();
  const [state, setState] = useState(initialState);
  const [items, setItems] = useState(initial.items);
  const [cursor, setCursor] = useState(initial.next_cursor);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState<number | null>(null);
  const [editing, setEditing] = useState<HevyLink | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const countOf: Record<LinkState, number> = { ...counts, all: counts.total };
  const options = LINK_STATES.map((value) => ({ value, label: t("filter", { name: t(`states.${value}`), count: countOf[value] }) }));

  async function read(next: LinkState, after: string | null) {
    setLoading(true);
    setFailed(null);
    const query = after ? { state: next, limit: LINKS_PAGE_SIZE, cursor: after } : { state: next, limit: LINKS_PAGE_SIZE };
    const result = await bffGet<HevyLinkPage>("/v1/me/hevy/exercises", query);
    setLoading(false);
    if (!result.ok || !result.data) return setFailed(result.status);
    const page = result.data;
    setItems((current) => {
      if (!after) return page.items;
      const seen = new Set(current.map((link) => link.hevy_template_id));
      return [...current, ...page.items.filter((link) => !seen.has(link.hevy_template_id))];
    });
    setCursor(page.next_cursor);
  }

  function choose(next: LinkState) {
    setState(next);
    setItems([]);
    setCursor(null);
    void read(next, null);
  }

  async function relink(link: HevyLink, exerciseId: number | null) {
    setSaving(true);
    setError(null);
    const body: HevyLinkIn = { exercise_id: exerciseId };
    const result = await put<HevyLink>(`/v1/me/hevy/exercises/${encodeURIComponent(link.hevy_template_id)}`, body);
    setSaving(false);
    if (!result.ok) return setError(message(result));
    const saved = result.data;
    if (saved) setItems((current) => current.map((item) => (item.hevy_template_id === saved.hevy_template_id ? saved : item)));
    setEditing(null);
    toast(t("saved"), "ok");
  }

  function onOpenChange(open: boolean) {
    if (!open) setEditing(null);
    setError(null);
  }

  return (
    <div className="flex flex-col gap-4">
      <Segmented value={state} options={options} onChange={choose} label={t("filterLabel")} />
      {items.length === 0 && !loading && failed === null ? (
        <Empty title={t("empty")}>{t("emptyHint")}</Empty>
      ) : (
        <ul className="divide-y divide-border overflow-hidden rounded-card border border-border bg-surface shadow-card" data-testid="hevy-links-list">
          {items.map((link) => (
            <li
              key={link.hevy_template_id}
              data-template-id={link.hevy_template_id}
              data-origin={link.origin}
              className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
            >
              <div className="min-w-0 flex-1">
                <p className="break-words font-semibold">{link.hevy_title}</p>
                <p className="mt-0.5 text-sm">
                  <span className="text-muted">{t("linkedTo")} </span>
                  {link.exercise_name ?? <span className="text-muted">{t("notTracked")}</span>}
                </p>
                <div className="mt-1.5 flex flex-wrap items-center gap-2">
                  <Badge tone={ORIGIN_TONES[link.origin]}>{t(`origins.${link.origin}`)}</Badge>
                  {link.origin === "builtin" ? <span className="text-xs text-muted">{t("builtinGuess")}</span> : null}
                </div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label={t("changeFor", { title: link.hevy_title })}
                onClick={() => {
                  setError(null);
                  setEditing(link);
                }}
              >
                <Pencil aria-hidden />
                {t("change")}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {failed !== null ? <LoadFailed title={t("loadFailed")} status={failed} /> : null}
      <div className="flex justify-center">
        {cursor ? (
          <Button variant="secondary" onClick={() => void read(state, cursor)} disabled={loading}>
            {loading ? states("loading") : failed !== null ? common("retry") : common("loadMore")}
          </Button>
        ) : loading ? (
          <p className="text-sm text-muted">{states("loading")}</p>
        ) : items.length > 0 ? (
          <p className="text-sm text-muted">{common("endOfList")}</p>
        ) : null}
      </div>
      <ResponsiveSheet
        open={editing !== null}
        onOpenChange={onOpenChange}
        title={editing ? t("sheetTitle", { title: editing.hevy_title }) : t("change")}
        description={t("sheetBody")}
        closeLabel={common("close")}
      >
        <div className="flex flex-col gap-4">
          {error ? (
            <p role="alert" className="rounded-control bg-bad-soft px-4 py-3 text-sm font-medium text-bad">
              {error}
            </p>
          ) : null}
          {editing ? (
            <>
              <ExercisePicker exercises={exercises} onPick={(exercise) => void (saving ? undefined : relink(editing, exercise.id))} />
              <Button type="button" variant="secondary" className="self-start" disabled={saving} onClick={() => void relink(editing, null)}>
                <CircleSlash aria-hidden />
                {t("setNotTracked")}
              </Button>
            </>
          ) : null}
        </div>
      </ResponsiveSheet>
    </div>
  );
}
