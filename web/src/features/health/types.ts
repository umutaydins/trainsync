import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];

/** Whether a health token is set and when it was last used; never the token itself. */
export type AppleHealth = Schemas["AppleHealthOut"];
/** The address and the `Authorization` value for the Shortcut, answered once. */
export type HealthToken = Schemas["HealthTokenOut"];

export const APPLE_HEALTH = "/v1/me/apple-health";
export const HEALTH_TOKEN = "/v1/me/apple-health/token";

/**
 * The guide to the Shortcut, in the public repository (P9.8's brief, L6 and A8): the web serves no
 * document, and the guide's steps rendered here would copy it.
 */
export const GUIDE_URL = "https://github.com/umutaydins/trainsync/blob/main/docs/apple-health-shortcut.md";
