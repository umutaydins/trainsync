/**
 * The nutrition profile form's values and checks, shared by Food and the onboarding (one form,
 * one set of rules: the API's bounds of `ProfileIn`). Pure, so it is tested without React.
 */

import type { ActivityBaseline, Profile, ProfileIn } from "@/features/nutrition/types";

export const LIMITS = {
  birthYear: { min: 1900, max: 2100 },
  height: { min: 100, max: 250 },
  kcalTarget: { min: 1, max: 10000 },
  proteinTarget: { min: 0, max: 1000 },
} as const;

export const BASELINES: readonly ActivityBaseline[] = ["sedentary", "light", "moderate"];

export type ProfileValues = {
  sex: ProfileIn["sex"];
  birthYear: string;
  height: string;
  baseline: ActivityBaseline;
  kcalTarget: string;
  proteinTarget: string;
};
export type ProfileField = keyof typeof LIMITS;

export function profileValues(profile: Profile | null): ProfileValues {
  return {
    sex: profile?.sex ?? "male",
    birthYear: profile ? String(profile.birth_year) : "",
    height: profile ? String(profile.height_cm) : "",
    baseline: profile?.activity_baseline ?? "light",
    kcalTarget: profile?.kcal_target != null ? String(profile.kcal_target) : "",
    proteinTarget: profile?.protein_target_g != null ? String(profile.protein_target_g) : "",
  };
}

function inRange(value: number, key: ProfileField): boolean {
  return Number.isFinite(value) && value >= LIMITS[key].min && value <= LIMITS[key].max;
}

/** Optional whole number: null when empty, NaN when not a whole number. */
function optionalInt(text: string): number | null {
  if (text.trim() === "") return null;
  const n = Number(text);
  return Number.isInteger(n) ? n : Number.NaN;
}

/** The form's values as a `ProfileIn`, or the first field that is out of range. */
export function toProfile(values: ProfileValues): { ok: true; body: ProfileIn } | { ok: false; field: ProfileField } {
  const birthYear = Number(values.birthYear);
  const height = Number(values.height.replace(",", "."));
  const kcal = optionalInt(values.kcalTarget);
  const protein = optionalInt(values.proteinTarget);
  if (!Number.isInteger(birthYear) || !inRange(birthYear, "birthYear")) return { ok: false, field: "birthYear" };
  if (!inRange(height, "height")) return { ok: false, field: "height" };
  if (kcal !== null && !inRange(kcal, "kcalTarget")) return { ok: false, field: "kcalTarget" };
  if (protein !== null && !inRange(protein, "proteinTarget")) return { ok: false, field: "proteinTarget" };
  return {
    ok: true,
    body: {
      sex: values.sex,
      birth_year: birthYear,
      height_cm: height,
      activity_baseline: values.baseline,
      kcal_target: kcal,
      protein_target_g: protein,
    },
  };
}

/** The two targets of a profile: what the weekly review proposes and an approval writes (ADR 0046). */
export type Targets = Pick<Profile, "kcal_target" | "protein_target_g">;
export type TargetKey = keyof Targets;
export const TARGET_KEYS: readonly TargetKey[] = ["kcal_target", "protein_target_g"];
export const NO_TARGETS: Targets = { kcal_target: null, protein_target_g: null };

export function targetsOf(profile: Profile | null): Targets {
  return profile ? { kcal_target: profile.kcal_target ?? null, protein_target_g: profile.protein_target_g ?? null } : NO_TARGETS;
}

/**
 * A profile form's body against what the server holds now (P9.21, Q5): `PUT /v1/nutrition/profile`
 * replaces the whole profile, so a form opened before an approval would write the old target back.
 * Per target: left as opened, it takes the server's value; changed while the server's value stayed,
 * the form's; changed while the server's value moved too (an approval in between), a conflict, and
 * nothing is sent.
 */
export function mergeTargets(body: ProfileIn, opened: Targets, current: Targets): { ok: true; body: ProfileIn } | { ok: false; conflicts: TargetKey[] } {
  const merged = { ...body };
  const conflicts: TargetKey[] = [];
  for (const key of TARGET_KEYS) {
    const touched = (body[key] ?? null) !== opened[key];
    const moved = current[key] !== opened[key];
    if (!touched) merged[key] = current[key];
    else if (moved) conflicts.push(key);
  }
  return conflicts.length > 0 ? { ok: false, conflicts } : { ok: true, body: merged };
}

/** The profile as `PUT` takes it back. */
export function profileIn(profile: Profile): ProfileIn {
  return {
    sex: profile.sex,
    birth_year: profile.birth_year,
    height_cm: profile.height_cm,
    activity_baseline: profile.activity_baseline,
    kcal_target: profile.kcal_target,
    protein_target_g: profile.protein_target_g,
  };
}

const FIELD_OF: Record<TargetKey, "kcalTarget" | "proteinTarget"> = { kcal_target: "kcalTarget", protein_target_g: "proteinTarget" };

/**
 * After a conflict the form starts again from the server's targets: a target the user changed while
 * the server's stayed keeps the user's value, every other one shows the server's.
 */
export function restartTargets(values: ProfileValues, body: ProfileIn, opened: Targets, current: Targets): ProfileValues {
  const next = { ...values };
  for (const key of TARGET_KEYS) {
    const keep = (body[key] ?? null) !== opened[key] && current[key] === opened[key];
    if (!keep) next[FIELD_OF[key]] = current[key] != null ? String(current[key]) : "";
  }
  return next;
}
