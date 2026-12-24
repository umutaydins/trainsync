import type { Proposal } from "@/features/proposals/types";

/**
 * What can be chosen of a proposal: one choice per change, and one for all the changes of an `atomic`
 * reason, which the API applies together or not at all (`incomplete_group`).
 */
export interface Choice {
  /** The `index` of each change it stands for, in `changes` order. */
  indices: number[];
  reason: number;
  atomic: boolean;
}

export function choices(proposal: Proposal): Choice[] {
  const found: Choice[] = [];
  const groups = new Map<number, Choice>();
  for (const change of proposal.changes) {
    if (proposal.reasons[change.reason]?.atomic) {
      const group = groups.get(change.reason);
      if (group) {
        group.indices.push(change.index);
        continue;
      }
      const choice = { indices: [change.index], reason: change.reason, atomic: true };
      groups.set(change.reason, choice);
      found.push(choice);
    } else {
      found.push({ indices: [change.index], reason: change.reason, atomic: false });
    }
  }
  return found;
}

/** The body of `POST …/approve` for the chosen changes: their indices, sorted, none twice. */
export function approveBody(chosen: Iterable<number>): { changes: number[] } {
  return { changes: [...new Set(chosen)].sort((a, b) => a - b) };
}
