/**
 * Where the pieces of an import go (P9.20, Gate 1 A1). The open answers the address once
 * (`upload_url`). After a reload no answer of an import holds it, so the page takes the API's
 * public base from `GET /v1/me/apple-health`'s `url`: the API builds both from one setting,
 * `PUBLIC_API_BASE_URL` (the status `+ /v1/health/ingest`, the upload `+ /v1/health/imports/<id>`).
 * An address the page cannot vouch for gets no credential: the caller offers the cancel alone.
 */

/** The path of the Shortcut's ingest, which ends the status's `url`. */
export const INGEST_PATH = "/v1/health/ingest";
/** The path of an import's upload, after the API's public base. */
export const UPLOAD_PATH = "/v1/health/imports";

function isId(id: number): boolean {
  return Number.isSafeInteger(id) && id > 0;
}

/** An `http` or `https` URL with a host and nothing after its path, as the API's setting is. */
function isBase(url: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  return (
    (parsed.protocol === "http:" || parsed.protocol === "https:") &&
    parsed.hostname !== "" &&
    parsed.search === "" &&
    parsed.hash === "" &&
    parsed.username === "" &&
    parsed.password === "" &&
    !url.includes("?") &&
    !url.includes("#")
  );
}

/** The upload's address of import `id` from the status's `url`, or null when it cannot be derived. */
export function uploadAddress(statusUrl: string | null | undefined, id: number): string | null {
  if (typeof statusUrl !== "string" || !isId(id) || !statusUrl.endsWith(INGEST_PATH)) return null;
  const base = statusUrl.slice(0, -INGEST_PATH.length);
  if (base.endsWith("/") || !isBase(base)) return null;
  return `${base}${UPLOAD_PATH}/${id}`;
}

/** The open's `upload_url`, if it is an upload address of import `id`; null otherwise. */
export function openedAddress(uploadUrl: string | null | undefined, id: number): string | null {
  if (typeof uploadUrl !== "string" || !isId(id)) return null;
  const suffix = `${UPLOAD_PATH}/${id}`;
  if (!uploadUrl.endsWith(suffix)) return null;
  const base = uploadUrl.slice(0, -suffix.length);
  return base.endsWith("/") || !isBase(base) ? null : uploadUrl;
}

/** Where the piece that starts at byte `start` goes. */
export function pieceAddress(uploadUrl: string, start: number): string {
  return `${uploadUrl}/pieces/${start}`;
}
