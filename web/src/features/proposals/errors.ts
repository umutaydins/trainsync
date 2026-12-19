import { useTranslations } from "next-intl";

/**
 * The approve and reject routes' answers (`detail`, passed on by the BFF as `error`) and their message
 * keys under `proposals.errors`. The source is `src/trainsync/modules/proposals/approval.py`.
 */
const CODES = {
  proposal_decided: "decided",
  proposal_stale: "stale",
  unknown_change: "noFit",
  incomplete_group: "noFit",
  selection_not_applicable: "noFit",
  "proposal not found": "notFound",
} as const;

/** `400 unknown exercise ids: [...]`: an exercise of the proposal is gone. */
const EXERCISE_GONE = "unknown exercise ids";

export type ProposalErrorKey = (typeof CODES)[keyof typeof CODES] | "exerciseGone" | "backendDown" | "failed";

export function proposalErrorKey({ status, error }: { status: number; error: string }): ProposalErrorKey {
  if (Object.hasOwn(CODES, error)) return CODES[error as keyof typeof CODES];
  if (status === 400 && error.startsWith(EXERCISE_GONE)) return "exerciseGone";
  if (status === 0 || status === 502 || status === 504) return "backendDown";
  return "failed";
}

/** The message of a failed approval or rejection, in the user's language. */
export function useProposalError(): (failure: { status: number; error: string }) => string {
  const t = useTranslations("proposals.errors");
  const states = useTranslations("common.states");
  return (failure) => {
    const key = proposalErrorKey(failure);
    return key === "backendDown" ? states("backendDown") : t(key);
  };
}
