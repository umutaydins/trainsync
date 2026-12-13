import "server-only";

import type { HevyConnection, HevyLinkPage, LinkState } from "@/features/hevy/types";
import { getJson } from "@/lib/api";

/** Links per page of `/me/connections/hevy/exercises`; "Load more" reads the next one. */
export const LINKS_PAGE_SIZE = 100;

/** Reads of the Hevy screens as the signed-in user (wrap in `load()`; `connectionState` reads a 404). */
export const hevyApi = {
  connection: () => getJson<HevyConnection>("/v1/me/hevy"),
  links: (state: LinkState) => getJson<HevyLinkPage>("/v1/me/hevy/exercises", { state, limit: LINKS_PAGE_SIZE }),
};
