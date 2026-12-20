import type { Locks } from "@/features/health/upload/lock";

/**
 * An in-memory lock manager with the Web Locks API's rules as the page uses them (P9.20): an
 * exclusive lock per name, held while the callback's promise is pending and let go when it settles;
 * `ifAvailable` answers `null` at once when the name is held, and without it a request waits in line.
 * One instance stands for one browser: every tab of it shares the instance.
 */
export class FakeLocks {
  private readonly held = new Map<string, Lock>();
  private readonly waiting = new Map<string, (() => void)[]>();

  async request<T>(
    name: string,
    options: LockOptions | LockGrantedCallback<T>,
    maybeCallback?: LockGrantedCallback<T>,
  ): Promise<Awaited<T>> {
    const [settings, callback] =
      typeof options === "function" ? [{} as LockOptions, options] : [options, maybeCallback as LockGrantedCallback<T>];
    if (this.held.has(name)) {
      if (settings.ifAvailable) return await callback(null);
      await new Promise<void>((resolve) => this.waiting.set(name, [...(this.waiting.get(name) ?? []), resolve]));
    }
    const lock = { name, mode: settings.mode ?? "exclusive" } as Lock;
    this.held.set(name, lock);
    try {
      return await callback(lock);
    } finally {
      this.held.delete(name);
      const next = this.waiting.get(name)?.shift();
      next?.();
    }
  }

  async query(): Promise<LockManagerSnapshot> {
    return {
      held: [...this.held.values()].map((lock) => ({ name: lock.name, mode: lock.mode, clientId: "fake" })),
      pending: [],
    };
  }

  /** Whether a lock of that name is held now, for the tests' own assertions. */
  holds(name: string): boolean {
    return this.held.has(name);
  }

  asLocks(): Locks {
    return this as unknown as Locks;
  }
}
