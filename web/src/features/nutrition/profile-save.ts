import { type TargetKey, type Targets, NO_TARGETS, mergeTargets, profileIn, targetsOf } from "@/features/nutrition/profile";
import type { Profile, ProfileIn } from "@/features/nutrition/types";
import { bffGet } from "@/lib/bff-get";
import { put } from "@/lib/mutate";

export const PROFILE = "/v1/nutrition/profile";

export type SaveResult =
  | { kind: "saved"; profile: Profile }
  | { kind: "conflict"; conflicts: TargetKey[]; current: Targets }
  | { kind: "failed"; status: number };

/** The profile the server holds now; `profile` null when there is none (`404`). */
async function currentProfile(): Promise<{ ok: true; profile: Profile | null } | { ok: false; status: number }> {
  const read = await bffGet<Profile>(PROFILE);
  if (read.ok) return { ok: true, profile: read.data };
  return read.status === 404 ? { ok: true, profile: null } : { ok: false, status: read.status };
}

/**
 * Saves a profile form (Food, the onboarding) without writing an old target back (P9.21, Q5): the
 * profile is read right before the `PUT`, and `mergeTargets` decides each target. One round trip
 * between the read and the write is left, in which an approval can still land (accepted, P9.8's
 * Gate 1, A5).
 */
export async function saveProfile(body: ProfileIn, opened: Targets): Promise<SaveResult> {
  const read = await currentProfile();
  if (!read.ok) return { kind: "failed", status: read.status };
  const current = read.profile ? targetsOf(read.profile) : NO_TARGETS;
  const merged = mergeTargets(body, opened, current);
  if (!merged.ok) return { kind: "conflict", conflicts: merged.conflicts, current };
  const result = await put<Profile>(PROFILE, merged.body);
  if (!result.ok || !result.data) return { kind: "failed", status: result.status };
  return { kind: "saved", profile: result.data };
}

/** `moved` carries the profile as read, so the screen can show it. */
export type TakeBackResult = { kind: "done"; profile: Profile } | { kind: "moved"; profile: Profile | null } | { kind: "failed"; status: number };

/**
 * The way back of an approved target (P9.21, spec item 10): the profile is read again and, while the
 * target still holds what the approval wrote, sent as read with that one target set to its `before`
 * (null clears it, which is what "no target" was). Otherwise nothing is sent.
 */
export async function takeBack(key: TargetKey, after: number, before: number | null): Promise<TakeBackResult> {
  const read = await currentProfile();
  if (!read.ok) return { kind: "failed", status: read.status };
  if (!read.profile || read.profile[key] !== after) return { kind: "moved", profile: read.profile };
  const result = await put<Profile>(PROFILE, { ...profileIn(read.profile), [key]: before });
  if (!result.ok || !result.data) return { kind: "failed", status: result.status };
  return { kind: "done", profile: result.data };
}
