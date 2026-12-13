import type { components, operations } from "@/lib/api-types";

type Schemas = components["schemas"];

export type HevyConnection = Schemas["HevyConnectionOut"];
export type HevyStatus = Schemas["HevyStatus"];
export type HevyRoutineCounts = Schemas["HevyRoutineCounts"];
export type HevyLinkCounts = Schemas["HevyLinkCounts"];
export type HevyLink = Schemas["HevyExerciseLinkOut"];
export type HevyLinkPage = Schemas["HevyExerciseLinkPage"];
export type HevyLinkIn = Schemas["HevyExerciseLinkIn"];
export type HevyKeyIn = Schemas["HevyKeyIn"];
export type HevyPushIn = Schemas["HevyPushIn"];
export type HevyWebhookSecret = Schemas["HevyWebhookSecretOut"];
export type HevyDisconnect = Schemas["HevyDisconnectOut"];
export type HevySync = Schemas["HevySyncOut"];
export type LinkOrigin = Schemas["LinkOrigin"];

type LinksQuery = NonNullable<operations["exercise_links_v1_me_hevy_exercises_get"]["parameters"]["query"]>;
export type LinkState = NonNullable<LinksQuery["state"]>;

/** Links per page of `/me/connections/hevy/exercises`; "Load more" reads the next one. */
export const LINKS_PAGE_SIZE = 100;

/** The links page's filter, in its order: the links to review first (scope item 2). */
export const LINK_STATES = ["untracked", "created", "pending", "all"] as const satisfies readonly LinkState[];

export function isLinkState(value: unknown): value is LinkState {
  return typeof value === "string" && (LINK_STATES as readonly string[]).includes(value);
}

/**
 * The first filter with links in it, in the order of the filter: the links to review first. Here and
 * not in the links list, a client module: the page calls it on the server.
 */
export function defaultLinkState(counts: HevyLinkCounts): LinkState {
  const count: Record<Exclude<LinkState, "all">, number> = {
    untracked: counts.untracked,
    created: counts.created,
    pending: counts.pending,
  };
  return LINK_STATES.find((state) => state !== "all" && count[state] > 0) ?? "all";
}

/**
 * Why a Hevy set was not imported: the keys of `skipped_sets`, in the order the import tests a set
 * (ADR 0040, "Workout import, in detail"). A reason the API adds later is shown by its code.
 */
export const SKIP_REASONS = [
  "no_link",
  "unknown_type",
  "not_projected_type",
  "no_reps",
  "reps_out_of_range",
  "weight_out_of_range",
  "untracked",
] as const;
export type SkipReason = (typeof SKIP_REASONS)[number];

export function isSkipReason(value: string): value is SkipReason {
  return (SKIP_REASONS as readonly string[]).includes(value);
}

/**
 * A workout imported from Hevy: read-only here, its four writes answer `409 managed_by_hevy`. The
 * API's `source` is optional in the generated types and a missing one means `app` (P9.14, A23).
 */
export function isHevyWorkout(workout: { source?: "app" | "hevy" }): boolean {
  return workout.source === "hevy";
}

/** The API's answer to a write on a Hevy workout (set PUT or DELETE, finish, delete). */
export const MANAGED_BY_HEVY = "managed_by_hevy";
