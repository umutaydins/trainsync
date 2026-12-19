import { useLocale, useTranslations } from "next-intl";

import { formatNumber } from "@/features/progress/format";
import { type ChangeLine, type Dosed, changeLines, isDosed } from "@/features/training/program-changes";
import type { DiffEntry, ProgramDiff } from "@/features/training/types";

type Snapshot = Extract<DiffEntry, { type: "exercise_added" }>["exercise"];

/** A rep range as the bot writes it: `8` or `8-12`. */
function reps(low: number, high: number): string {
  return low === high ? String(low) : `${low}-${high}`;
}

/** What a change line needs: the names of the exercises it plans. */
type Named = { id: number; name: string };
type Other = Extract<ChangeLine, { kind: "other" }>["entry"];

/**
 * The words of a diff's changes, as the bot writes them (`CHANGE_*` of `coach/packs/neutral.py`):
 * a dose's part, a place's line and every other change. `fromKg` is the load last lifted where a
 * proposal's reason holds it (`working_kg` in `proposals/build.py`): the stored start weight acts
 * only until the first session.
 */
export function useChangeWords(exercises: readonly Named[]) {
  const t = useTranslations("training.changes");
  const locale = useLocale();
  const names = new Map(exercises.map((e) => [e.id, e.name]));
  const name = (id: number) => names.get(id) ?? "?";
  const kg = (value: number) => `${formatNumber(locale, value, 2)} kg`;
  const plan = (e: Snapshot) => `${e.sets} x ${reps(e.rep_min, e.rep_max)}`;

  function dose(entry: Dosed, fromKg?: number | null): string {
    switch (entry.type) {
      case "sets_changed":
        return t("sets", { before: entry.before, after: entry.after });
      case "reps_changed":
        return t("reps", { before: reps(entry.before.rep_min, entry.before.rep_max), after: reps(entry.after.rep_min, entry.after.rep_max) });
      case "rest_changed":
        return t("rest", { before: entry.before, after: entry.after });
      case "weight_changed": {
        if (entry.after == null) return t("loadNone");
        const before = fromKg ?? entry.before;
        return before == null || before === entry.after ? t("loadNew", { after: kg(entry.after) }) : t("load", { before: kg(before), after: kg(entry.after) });
      }
      case "progression_changed":
        return t("progression");
    }
  }

  function other(entry: Other): string {
    const day = (what: string) => t("day", { day: entry.type === "program_renamed" || entry.type === "goal_changed" || entry.type === "weeks_changed" ? 0 : entry.day_index + 1, what });
    switch (entry.type) {
      case "program_renamed":
        return t("name", { before: entry.before, after: entry.after });
      case "goal_changed":
        return t("goal", { before: t(`aim.${entry.before}`), after: t(`aim.${entry.after}`) });
      case "weeks_changed":
        return t("weeks", { before: entry.before, after: entry.after });
      case "day_added":
        return day(t("dayAdd", { name: entry.day.name, count: entry.day.exercises.length }));
      case "day_removed":
        return day(t("dayRemove", { name: entry.day.name }));
      case "day_renamed":
        return day(t("dayName", { before: entry.before, after: entry.after }));
      case "day_rescheduled":
        return day(t("dayTime"));
      case "exercise_added":
        return day(t("add", { name: name(entry.exercise.exercise_id), plan: plan(entry.exercise) }));
      case "exercise_removed":
        return day(t("remove", { name: name(entry.exercise.exercise_id) }));
      case "exercise_swapped":
        return day(t("swap", { before: name(entry.before.exercise_id), after: name(entry.after.exercise_id), plan: plan(entry.after) }));
      case "exercises_reordered":
        return day(t("order"));
    }
  }

  /** One line: a place with the parts of its dose, or any other change. */
  function line(entries: readonly DiffEntry[], fromKg?: number | null): string {
    const first = entries[0];
    if (!first) return "";
    if (!isDosed(first)) return other(first as Other);
    const parts = entries.filter(isDosed).map((entry) => dose(entry, fromKg));
    return t("place", { name: name(first.exercise_id), day: first.day_index + 1, parts: parts.join(" · ") });
  }

  return { dose, other, line };
}

/**
 * The changes of a diff, one line per place, in the bot's words: the version history shows them.
 */
export function ProgramChanges({ diff }: { diff: ProgramDiff }) {
  const t = useTranslations("training.changes");
  const words = useChangeWords(diff.exercises);
  const lines = changeLines(diff.changes);
  if (lines.length === 0) return <p className="text-sm text-muted">{t("none")}</p>;
  return (
    <ul className="flex list-disc flex-col gap-1 pl-5 text-sm" data-testid="program-changes">
      {lines.map((line, index) => (
        <li key={index}>{line.kind === "place" ? words.line(line.entries) : words.other(line.entry)}</li>
      ))}
    </ul>
  );
}
