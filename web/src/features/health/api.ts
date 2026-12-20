import "server-only";

import { APPLE_HEALTH, type AppleHealth } from "@/features/health/types";
import { getJson } from "@/lib/api";

/** The health page's read as the signed-in user (wrap in `load()`). It never holds the token. */
export const healthApi = {
  status: () => getJson<AppleHealth>(APPLE_HEALTH),
};
