import "server-only";

import { LINKS_PAGE_SIZE, type HevyConnection, type HevyLinkPage, type LinkState } from "@/features/hevy/types";
import { getJson } from "@/lib/api";

/** Reads of the Hevy screens as the signed-in user (wrap in `load()`; `connectionState` reads a 404). */
export const hevyApi = {
  connection: () => getJson<HevyConnection>("/v1/me/hevy"),
  links: (state: LinkState) => getJson<HevyLinkPage>("/v1/me/hevy/exercises", { state, limit: LINKS_PAGE_SIZE }),
};
