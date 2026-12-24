import "server-only";

import { APPLE_HEALTH, HEALTH_IMPORTS, type AppleHealth, type HealthImportList } from "@/features/health/types";
import { getJson } from "@/lib/api";

/** The health page's reads as the signed-in user (wrap in `load()`). Neither holds a token. */
export const healthApi = {
  status: () => getJson<AppleHealth>(APPLE_HEALTH),
  /** The imports of a Health export, newest first (P9.20): no credential, no value of the file. */
  imports: () => getJson<HealthImportList>(HEALTH_IMPORTS),
};
