"use client";

import { Plus } from "lucide-react";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmSheet } from "@/components/ui/confirm-sheet";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { ResponsiveSheet } from "@/components/ui/sheet";
import { Empty } from "@/components/ui/states";
import { useToast } from "@/components/ui/toast";
import { GoalRow, useGoalAmount } from "@/features/progress/components/goal-row";
import {
  GOAL_KINDS,
  GOAL_LIMITS,
  type Goal,
  type GoalCard,
  type GoalIn,
  type GoalKind,
  type GoalPatch,
  activeTwin,
  goalErrorKey,
  parseTarget,
  targetError,
} from "@/features/progress/goals";
import { ExercisePicker } from "@/features/training/components/exercise-picker";
import type { Exercise } from "@/features/training/types";
import { del, patch, post } from "@/lib/mutate";

type Failure = { status: number; error: string };

/** The message of a failed goal request, in the user's language. */
function useGoalError(): (failure: Failure) => string {
  const t = useTranslations("progress.goals.errors");
  const states = useTranslations("common.states");
  return (failure) => {
    const key = goalErrorKey(failure);
    return key === "backendDown" ? states("backendDown") : t(key);
  };
}

/**
 * `/progress/goals`: every goal (active first) with its bar; make one, change its target or date,
 * end it, delete it. Each write reads the page again from the server (`router.refresh`).
 */
export function GoalsManager({ cards, exercises }: { cards: GoalCard[]; exercises: Exercise[] | null }) {
  const t = useTranslations("progress.goals");
  const common = useTranslations("common.actions");
  const router = useRouter();
  const toast = useToast();
  const errorOf = useGoalError();
  const goals = cards.map((c) => c.goal);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Goal | null>(null);
  const [deleting, setDeleting] = useState<Goal | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function end(goal: Goal) {
    setBusy(true);
    const result = await patch<Goal>(`/v1/goals/${goal.id}`, { active: false } satisfies GoalPatch);
    setBusy(false);
    if (!result.ok) return toast(errorOf(result), "bad");
    toast(t("toast.ended"), "ok");
    router.refresh();
  }

  async function remove(goal: Goal) {
    setBusy(true);
    setError(null);
    const result = await del(`/v1/goals/${goal.id}`);
    setBusy(false);
    if (!result.ok) return setError(errorOf(result));
    setDeleting(null);
    toast(t("toast.deleted"), "ok");
    router.refresh();
  }

  return (
    <div className="flex flex-col gap-4">
      <Button className="self-start" onClick={() => setCreating(true)}>
        <Plus aria-hidden />
        {t("new")}
      </Button>
      {cards.length === 0 ? (
        <Empty title={t("empty")} />
      ) : (
        <ul className="flex flex-col divide-y divide-border rounded-card border border-border bg-surface px-4 py-4">
          {cards.map((card) => (
            <GoalRow
              key={card.goal.id}
              card={card}
              actions={
                <div className="flex flex-wrap gap-2">
                  {card.goal.active ? (
                    <>
                      <Button variant="secondary" onClick={() => setEditing(card.goal)}>
                        {t("change")}
                      </Button>
                      <Button variant="secondary" disabled={busy} onClick={() => void end(card.goal)}>
                        {t("end")}
                      </Button>
                    </>
                  ) : null}
                  <Button variant="ghost" onClick={() => setDeleting(card.goal)}>
                    {t("delete")}
                  </Button>
                </div>
              }
            />
          ))}
        </ul>
      )}
      <ResponsiveSheet open={creating} onOpenChange={setCreating} title={t("form.newTitle")} closeLabel={common("close")}>
        {creating ? (
          <GoalForm
            goals={goals}
            exercises={exercises}
            onDone={() => {
              setCreating(false);
              toast(t("toast.created"), "ok");
              router.refresh();
            }}
          />
        ) : null}
      </ResponsiveSheet>
      <ResponsiveSheet open={editing !== null} onOpenChange={(open) => !open && setEditing(null)} title={t("form.changeTitle")} closeLabel={common("close")}>
        {editing ? (
          <GoalForm
            goals={goals}
            exercises={exercises}
            editing={editing}
            onDone={() => {
              setEditing(null);
              toast(t("toast.saved"), "ok");
              router.refresh();
            }}
          />
        ) : null}
      </ResponsiveSheet>
      <ConfirmSheet
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
          setError(null);
        }}
        title={t("deleteTitle")}
        description={t("deleteBody")}
        confirmLabel={t("delete")}
        cancelLabel={common("cancel")}
        closeLabel={common("close")}
        busy={busy}
        error={error ?? undefined}
        onConfirm={() => {
          if (deleting) void remove(deleting);
        }}
      />
    </div>
  );
}

/** A new goal (kind, the lift of an e1RM goal, target, optional date), or a goal's target and date. */
function GoalForm({
  goals,
  exercises,
  editing,
  onDone,
}: {
  goals: Goal[];
  exercises: Exercise[] | null;
  editing?: Goal;
  onDone: () => void;
}) {
  const t = useTranslations("progress.goals");
  const errorOf = useGoalError();
  const amount = useGoalAmount();
  const [kind, setKind] = useState<GoalKind>(editing?.kind ?? "weight");
  const [exercise, setExercise] = useState<Exercise | null>(null);
  const [picking, setPicking] = useState(false);
  const [target, setTarget] = useState(editing ? String(editing.target) : "");
  const [date, setDate] = useState(editing?.target_date ?? "");
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const exerciseId = editing ? editing.exercise_id : (exercise?.id ?? null);
  const targetProblem = targetError(kind, target);
  const twin = editing ? undefined : activeTwin(goals, kind, exerciseId);
  const needsLift = !editing && kind === "e1rm" && exercise === null;
  const unit = t(`unit.${kind}`);

  async function submit() {
    setShown(true);
    if (targetProblem || twin || needsLift) return;
    setBusy(true);
    setFailure(null);
    const result = editing
      ? await patch<Goal>(`/v1/goals/${editing.id}`, { target: parseTarget(target), target_date: date || null } satisfies GoalPatch)
      : await post<Goal>("/v1/goals", {
          kind,
          target: parseTarget(target),
          target_date: date || null,
          exercise_id: kind === "e1rm" ? exerciseId : null,
        } satisfies GoalIn);
    setBusy(false);
    if (!result.ok) return setFailure(errorOf(result));
    onDone();
  }

  if (picking && exercises) {
    return (
      <ExercisePicker
        exercises={exercises}
        onPick={(picked) => {
          setExercise(picked);
          setPicking(false);
        }}
        onCancel={() => setPicking(false)}
      />
    );
  }

  return (
    <form
      className="flex flex-col gap-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      {editing ? null : (
        <Field label={t("form.kind")}>
          <Select value={kind} onChange={(e) => setKind(e.target.value as GoalKind)}>
            {GOAL_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`kind.${k}`)}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {!editing && kind === "e1rm" ? (
        <div className="flex flex-col gap-1.5">
          <p className="text-sm font-medium">{t("form.lift")}</p>
          {exercises ? (
            <Button type="button" variant="secondary" className="self-start" onClick={() => setPicking(true)}>
              {exercise ? exercise.name : t("form.pickLift")}
            </Button>
          ) : (
            <p className="text-sm text-muted">{t("form.liftsFailed")}</p>
          )}
          {shown && needsLift ? <p className="text-sm text-bad">{t("form.needsLift")}</p> : null}
        </div>
      ) : null}
      <Field
        label={t("form.target", { unit })}
        hint={t("form.targetHint", { limit: amount(kind, GOAL_LIMITS[kind]) })}
        error={shown && targetProblem ? t(`form.${targetProblem}`, { limit: amount(kind, GOAL_LIMITS[kind]) }) : undefined}
      >
        <Input inputMode="decimal" autoComplete="off" value={target} onChange={(e) => setTarget(e.target.value)} />
      </Field>
      <Field label={t("form.date")} hint={t("form.dateHint")}>
        <Input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
      </Field>
      {twin ? (
        <p role="alert" className="rounded-control bg-surface-2 px-4 py-3 text-sm font-medium">
          {t(kind === "e1rm" ? "form.twinLift" : "form.twin")}
        </p>
      ) : null}
      {failure ? (
        <p role="alert" className="rounded-control bg-bad-soft px-4 py-3 text-sm font-medium text-bad">
          {failure}
        </p>
      ) : null}
      <Button type="submit" size="lg" disabled={busy || twin !== undefined}>
        {editing ? t("form.save") : t("form.create")}
      </Button>
    </form>
  );
}
