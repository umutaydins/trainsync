import "server-only";

import { progressApi } from "@/features/progress/api";
import type { GoalCard } from "@/features/progress/goals";
import { sortGoals } from "@/features/progress/goals";
import { trainingApi } from "@/features/training/api";
import { type Loaded, load } from "@/lib/api";

/**
 * The goals (`active` only, or all) with the progress of each active one, read in parallel, each
 * on its own: one failing progress is one goal's error state. The exercise library is read only
 * when a lift goal needs a name.
 */
export async function loadGoals(activeOnly: boolean): Promise<Loaded<GoalCard[]>> {
  const list = await load(() => progressApi.goals(activeOnly ? true : undefined));
  if (!list.ok) return list;
  const goals = sortGoals(list.data.items);
  const needsNames = goals.some((g) => g.kind === "e1rm");
  const [names, progress] = await Promise.all([
    needsNames ? load(() => trainingApi.exercises()) : null,
    Promise.all(goals.map((g) => (g.active ? load(() => progressApi.goalProgress(g.id)) : null))),
  ]);
  const byId = new Map(names?.ok ? names.data.items.map((e) => [e.id, e.name]) : []);
  return {
    ok: true,
    data: goals.map((goal, i) => ({
      goal,
      progress: progress[i] ?? null,
      exercise: goal.exercise_id != null ? (byId.get(goal.exercise_id) ?? null) : null,
    })),
  };
}
