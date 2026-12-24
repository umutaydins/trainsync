/**
 * The import's credential in the browser (P9.20, brief Fixed 3): the `authorization` of the open's or
 * of a new token's answer, held in memory for the upload alone. It is never React state, a prop, an
 * attribute, a URL, a cookie, storage or a log line; only the two requests to the upload's own
 * address read it. `clear()` runs on every end of the upload. The value sits in a closure, so the
 * holder shows nothing when it is printed, serialised or walked.
 */
export interface SecretHolder {
  set(value: string): void;
  get(): string | null;
  clear(): void;
}

export function createSecret(): SecretHolder {
  let value: string | null = null;
  return Object.freeze({
    set(next: string): void {
      value = next;
    },
    get(): string | null {
      return value;
    },
    clear(): void {
      value = null;
    },
  });
}
