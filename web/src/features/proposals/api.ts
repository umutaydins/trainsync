import "server-only";

import { PAGE_SIZE, PENDING_LIMIT, PROPOSALS, type ProposalPage } from "@/features/proposals/types";
import { getJson } from "@/lib/api";

/** Reads of the proposals as the signed-in user (wrap in `load()`). */
export const proposalsApi = {
  pending: () => getJson<ProposalPage>(PROPOSALS, { status: "pending", limit: PENDING_LIMIT }),
  page: () => getJson<ProposalPage>(PROPOSALS, { limit: PAGE_SIZE }),
};
