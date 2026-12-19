import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];

export type Proposal = Schemas["ProposalOut"];
export type ProposalPage = Schemas["ProposalPage"];
export type ProposedChange = Schemas["ProposedChangeOut"];
export type ProposalReason = Proposal["reasons"][number];
export type ProposalStatus = Schemas["ProposalStatus"];
export type TargetChange = Schemas["KcalTargetChanged"] | Schemas["ProteinTargetChanged"];
export type ProgramChange = Exclude<ProposedChange["change"], TargetChange>;

export const PROPOSALS = "/v1/proposals";
/** Waiting proposals are read in one page: one a week per program and one for the targets. */
export const PENDING_LIMIT = 100;
/** A page of decided proposals. */
export const PAGE_SIZE = 20;
/** `RejectIn.note`: 1 to 500 characters. */
export const NOTE_MAX = 500;

export function isTargetChange(change: ProposedChange["change"]): change is TargetChange {
  return change.type === "kcal_target_changed" || change.type === "protein_target_changed";
}

/** A proposal that can still be decided: it waits and nothing it rests on has changed. */
export function isOpen(proposal: Proposal): boolean {
  return proposal.status === "pending" && !proposal.stale;
}
