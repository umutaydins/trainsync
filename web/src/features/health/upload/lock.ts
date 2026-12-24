/**
 * One sender at a time across the tabs of one browser (P9.20, brief Fixed 2): the Web Locks API.
 * A tab that sends holds the import's lock for the whole send and lets it go when the send ends or
 * the document goes; another tab, window or worker of the origin that asks meanwhile gets nothing
 * and sends nothing. Without the API (an older browser, or a page outside a secure context) the
 * page does not send at all (Gate 1, A6).
 */

/** The part of `navigator.locks` the page uses. */
export type Locks = Pick<LockManager, "request" | "query">;

export type Held<T> = { held: true; value: T } | { held: false };

const PREFIX = "trainsync-health-import-";

/** The lock of import `id`; one import of a user is open at a time, and its id names it. */
export function lockName(id: number): string {
  return `${PREFIX}${id}`;
}

/** The browser's lock manager, or null without the Web Locks API. */
export function locksOf(navigatorLike: Navigator | undefined = globalThis.navigator): Locks | null {
  const locks = (navigatorLike as { locks?: Partial<Locks> } | undefined)?.locks;
  return locks && typeof locks.request === "function" && typeof locks.query === "function"
    ? (locks as Locks)
    : null;
}

/**
 * Runs `task` while this tab holds import `id`'s lock, or answers `{ held: false }` at once when
 * another holder has it (`ifAvailable`: no waiting in line). The lock goes when `task` settles; a
 * rejection of `task` is passed on after that.
 */
export async function withImportLock<T>(locks: Locks, id: number, task: () => Promise<T>): Promise<Held<T>> {
  return locks.request(lockName(id), { ifAvailable: true }, async (lock): Promise<Held<T>> => {
    if (lock === null) return { held: false };
    return { held: true, value: await task() };
  });
}

/** Whether a tab, window or worker of this origin holds import `id`'s lock now. */
export async function lockHeld(locks: Locks, id: number): Promise<boolean> {
  const snapshot = await locks.query();
  const name = lockName(id);
  return (snapshot.held ?? []).some((lock) => lock.name === name);
}
