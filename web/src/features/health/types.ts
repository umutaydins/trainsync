import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];

/** Whether a health token is set and when it was last used; never the token itself. */
export type AppleHealth = Schemas["AppleHealthOut"];
/** The address and the `Authorization` value for the Shortcut, answered once. */
export type HealthToken = Schemas["HealthTokenOut"];

/** One import of a Health export (P9.3, ADR 0050): where it stands and what it stored. No credential. */
export type HealthImport = Schemas["ImportOut"];
export type HealthImportList = Schemas["ImportListOut"];
export type ImportState = Schemas["ImportState"];
export type ImportCounts = Schemas["ImportCounts"];
export type ImportFault = Schemas["ImportFault"];
export type LeftOutCode = Schemas["LeftOutCode"];
export type RefusalCode = Schemas["RefusalCode"];
/** Why a route of an import refused, as the API answers it; through the BFF only its status is left. */
export type ImportRefusal = Schemas["ImportRefusalOut"];
/** The open's answer, once: the upload's address and the import's own credential (`authorization`). */
export type ImportOpened = Schemas["ImportOpenedOut"];
/** A new credential for the same upload, once; the one before it stops. */
export type ImportToken = Schemas["ImportTokenOut"];
/** How far the upload has come, as the upload's own address answers it. */
export type UploadState = Schemas["UploadStateOut"];

export const APPLE_HEALTH = "/v1/me/apple-health";
export const HEALTH_TOKEN = "/v1/me/apple-health/token";
/** The list of a user's imports (GET) and the open (POST), through the BFF. */
export const HEALTH_IMPORTS = "/v1/me/apple-health/imports";

/** One import: its read (GET) and its cancel (DELETE), through the BFF. */
export function healthImportPath(id: number): string {
  return `${HEALTH_IMPORTS}/${id}`;
}

/** A new credential for an import's upload (POST), through the BFF. */
export function healthImportTokenPath(id: number): string {
  return `${HEALTH_IMPORTS}/${id}/token`;
}

/** The states in which an import has not ended: its file and its credential exist (ADR 0050). */
export const OPEN_STATES: readonly ImportState[] = ["uploading", "queued", "reading"];

/**
 * The guide to the Shortcut, in the public repository (P9.8's brief, L6 and A8): the web serves no
 * document, and the guide's steps rendered here would copy it.
 */
export const GUIDE_URL = "https://github.com/umutaydins/trainsync/blob/main/docs/apple-health-shortcut.md";

/**
 * The guide's section on making the export on the iPhone (P9.20, plan section 6): the page carries no
 * more of the steps than the guide does. Its anchor is held to the guide's heading by a test.
 */
export const IMPORT_GUIDE_URL =
  "https://github.com/umutaydins/trainsync/blob/main/docs/apple-health-import.md#3-make-the-file-on-the-iphone-untried-owner-check-69";
