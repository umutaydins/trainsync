"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import {
  HEALTH_IMPORTS,
  healthImportPath,
  healthImportTokenPath,
  type HealthImport,
  type HealthImportList,
  type ImportOpened,
  type ImportToken,
} from "@/features/health/types";
import { openedAddress, uploadAddress } from "@/features/health/upload/address";
import { lockHeld, locksOf, withImportLock } from "@/features/health/upload/lock";
import type { Piece } from "@/features/health/upload/pieces";
import { createSecret, type SecretHolder } from "@/features/health/upload/secret";
import { sendUpload, type BrokenReason, type Retry, type UploadEnd, type UploadTarget } from "@/features/health/upload/sender";
import { NO_ROOM_RETRY_S, hasEnded, nextOpenAt, refusalOf } from "@/features/health/upload/words";
import { bffGet } from "@/lib/bff-get";
import { del, post, type MutationResult } from "@/lib/mutate";

/** How often the page reads an import that has not ended while this tab sends nothing (plan section 1). */
export const POLL_MS = 5_000;

/** What this tab is doing with the upload; the server's state is the import's. */
export type Local =
  | { kind: "idle" }
  | { kind: "opening" }
  /** Asking a new token through the BFF, after a reload or a refused token. */
  | { kind: "tokening" }
  | { kind: "sending"; received: number; sent: number; piece: Piece | null; retry: Retry | null }
  | {
      kind: "broken";
      /** `unreachable`: the tries ran out and no request to the upload's address was ever answered (C2). */
      reason: BrokenReason | "unreachable";
      received: number;
      retryAt: number | null;
    }
  /** `401`: this tab's token no longer works while the server still takes pieces. */
  | { kind: "takenOver" }
  /** `401` after the upload's 24 hours, before the sweep has ended the import: it takes no more pieces. */
  | { kind: "ranOut" };

/** A refusal or a failure to say above the card; never a value of the file or a credential. */
export type Notice =
  | {
      kind: "refusal";
      key: "too_large" | "import_open" | "too_many_imports" | "too_many_imports_later" | "no_room" | "empty" | "import_ended" | "not_uploading";
      time?: number;
    }
  | { kind: "wrongFile"; picked: number; size: number }
  | { kind: "noAddress" }
  | { kind: "backendDown" }
  | { kind: "failed" };

export interface ImportUpload {
  /** The newest import as the page last read it, or null. No credential. */
  imp: HealthImport | null;
  local: Local;
  notice: Notice | null;
  /** Another tab, window or worker of this browser holds the import's lock. */
  otherTab: boolean;
  /** Whether the browser has the Web Locks API; null before the page runs in the browser. */
  supported: boolean | null;
  /** Where the pieces of the open import go, or null when it cannot be derived (Gate 1, A1). */
  address: string | null;
  /** The bytes of one piece, once an answer named them. */
  pieceBytes: number | null;
  /** A cancel is under way. */
  cancelling: boolean;
  cancelError: Notice | null;
  start(file: File): void;
  goOn(file: File | null): void;
  /** True when the cancel's sheet can close. */
  cancel(): Promise<boolean>;
  another(): void;
}

const IDLE: Local = { kind: "idle" };

/**
 * What the hook keeps outside React's state, for the requests in flight: the credential's holder
 * (brief Fixed 3), whether a run is under way (one at a time, Fixed 2), the abort of the piece in
 * flight, and the counts the loop last saw. Never rendered.
 */
interface Session {
  secret: SecretHolder;
  mounted: boolean;
  running: boolean;
  controller: AbortController | null;
  task: Promise<void> | null;
  /** The upload this tab knows the address of. */
  upload: { id: number; url: string } | null;
  imp: HealthImport | null;
  received: number;
  /** Whether any request to the upload's address got an HTTP answer since this tab took the upload up. */
  answered: boolean;
}

function sessionOf(ref: { current: Session | null }, make: { current: () => SecretHolder }, initial: HealthImport | null): Session {
  if (ref.current === null) {
    ref.current = {
      secret: make.current(),
      mounted: false,
      running: false,
      controller: null,
      task: null,
      upload: null,
      imp: initial,
      received: initial?.received ?? 0,
      answered: false,
    };
  }
  return ref.current;
}

function failure(status: number): Notice {
  return status === 0 || status === 502 || status === 504 ? { kind: "backendDown" } : { kind: "failed" };
}

async function readImport(id: number, signal?: AbortSignal): Promise<HealthImport | null> {
  const read = await bffGet<HealthImport>(healthImportPath(id), {}, { signal });
  return read.ok && read.data ? read.data : null;
}

async function readList(): Promise<HealthImportList | null> {
  const read = await bffGet<HealthImportList>(HEALTH_IMPORTS);
  return read.ok && read.data ? read.data : null;
}

const never = () => () => undefined;

/**
 * The upload of a Health export from this tab (P9.20, plan sections 1 to 4): open, the import's lock,
 * the send loop of `upload/sender.ts`, "Go on" after a break or a reload with a new token, cancel, and
 * reading the import while the server reads it. The open's and the new token's `authorization` go into
 * the holder where they arrive and nowhere else; it is cleared on every end, and when the page is left.
 */
export function useImportUpload({
  initial,
  statusUrl,
  pollMs = POLL_MS,
  makeSecret = createSecret,
  now = Date.now,
}: {
  initial: HealthImport | null;
  statusUrl: string;
  pollMs?: number;
  makeSecret?: () => SecretHolder;
  /** The clock of every time the page computes and of the send loop's (`CLAUDE.md`). */
  now?: () => number;
}): ImportUpload {
  const [imp, setImp] = useState<HealthImport | null>(initial);
  const [local, setLocal] = useState<Local>(IDLE);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [otherTab, setOtherTab] = useState(false);
  const [active, setActive] = useState(false);
  const [upload, setUpload] = useState<{ id: number; url: string } | null>(null);
  const [pieceBytes, setPieceBytes] = useState<number | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState<Notice | null>(null);
  const [tick, setTick] = useState(0);
  const supported = useSyncExternalStore(
    never,
    () => locksOf() !== null,
    () => null,
  );
  const session = useRef<Session | null>(null);
  const maker = useRef(makeSecret);
  const first = useRef(initial);

  const impId = imp?.id ?? null;
  const impState = imp?.state ?? null;
  const address = imp === null ? null : upload?.id === imp.id ? upload.url : uploadAddress(statusUrl, imp.id);

  // The page left (a link, or the tab closed by React's unmount): the piece in flight is aborted and
  // the credential goes; the lock goes with the loop.
  useEffect(() => {
    const s = sessionOf(session, maker, first.current);
    s.mounted = true;
    return () => {
      s.mounted = false;
      s.controller?.abort();
      s.secret.clear();
    };
  }, []);

  // An upload this tab is not sending: does another tab of this browser send it (plan section 2)?
  useEffect(() => {
    if (impId === null || impState !== "uploading" || active) return;
    const locks = locksOf();
    if (!locks) return;
    let cancelled = false;
    void lockHeld(locks, impId).then((held) => {
      if (!cancelled) setOtherTab(held);
    });
    return () => {
      cancelled = true;
    };
  }, [impId, impState, active]);

  // An import that has not ended, while this tab runs nothing: read it every `pollMs` (plan section 1).
  const polling = impId !== null && impState !== null && !hasEnded(impState) && !active;
  useEffect(() => {
    if (!polling || impId === null) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      const s = sessionOf(session, maker, first.current);
      const next = await readImport(impId);
      if (cancelled) return;
      if (next) {
        if (next.state !== "uploading") {
          // Queued, read or ended: no piece goes any more, from anyone.
          s.secret.clear();
          if (hasEnded(next.state)) s.upload = null;
          setLocal(IDLE);
          setOtherTab(false);
        } else {
          const locks = locksOf();
          const held = locks ? await lockHeld(locks, impId) : false;
          if (cancelled) return;
          if (held) {
            // Another tab sends: it took a new token, so the one held here is dead.
            s.secret.clear();
            setLocal(IDLE);
          }
          setOtherTab(held);
        }
        s.imp = next;
        setImp(next);
      }
      setTick((value) => value + 1);
    }, pollMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [polling, impId, tick, pollMs]);

  const live = (): Session => sessionOf(session, maker, first.current);

  function show(next: HealthImport | null): void {
    live().imp = next;
    setImp(next);
  }

  function keepUpload(next: { id: number; url: string } | null): void {
    live().upload = next;
    setUpload(next);
  }

  /** One action at a time: a second click while one runs does nothing (plan section 2). */
  function act(work: () => Promise<void>): void {
    const s = live();
    if (s.running) return;
    s.running = true;
    setActive(true);
    setNotice(null);
    const task = work()
      .catch(() => {
        if (s.mounted) {
          setLocal(IDLE);
          setNotice({ kind: "failed" });
        }
      })
      .finally(() => {
        s.running = false;
        s.task = null;
        if (s.mounted) setActive(false);
      });
    s.task = task;
  }

  /** Runs `task` while this tab holds the import's lock; another holder: "sent from another tab". */
  async function locked(id: number, task: (signal: AbortSignal) => Promise<void>): Promise<void> {
    const s = live();
    const locks = locksOf();
    if (!locks) return;
    const controller = new AbortController();
    s.controller = controller;
    const held = await withImportLock(locks, id, () => task(controller.signal));
    if (s.controller === controller) s.controller = null;
    if (!held.held && s.mounted) {
      s.secret.clear();
      setLocal(IDLE);
      setOtherTab(true);
    }
  }

  async function loop(file: File, target: UploadTarget, signal: AbortSignal): Promise<void> {
    const s = live();
    if (!s.mounted || signal.aborted) return;
    s.received = target.received;
    setLocal({ kind: "sending", received: target.received, sent: target.received, piece: null, retry: null });
    const end = await sendUpload(file, target, s.secret, signal, {
      now,
      onProgress: (progress) => {
        s.received = progress.received;
        if (!s.mounted) return;
        if (progress.piece.end < progress.size) setPieceBytes(progress.piece.end - progress.piece.start);
        setLocal({ kind: "sending", received: progress.received, sent: progress.sent, piece: progress.piece, retry: null });
      },
      onRetry: (retry) => {
        if (s.mounted) setLocal((current) => (current.kind === "sending" ? { ...current, retry } : current));
      },
    });
    if (s.mounted) await ended(end, target.size);
  }

  /** What the loop's end means for the page. */
  async function ended(end: UploadEnd, size: number): Promise<void> {
    const s = live();
    const current = s.imp;
    if (current === null) return;
    switch (end.kind) {
      case "queued":
        keepUpload(null);
        show({ ...current, state: "queued", received: size });
        setLocal(IDLE);
        return;
      case "refused": {
        const read = await readImport(current.id);
        if (!s.mounted) return;
        if (read) show(read);
        if (read && read.state !== "uploading") {
          keepUpload(null);
          setLocal(IDLE);
        } else {
          // The token stops at `expires_at` too, up to ten minutes before the sweep says `expired`.
          setLocal({ kind: now() >= Date.parse((read ?? current).expires_at) ? "ranOut" : "takenOver" });
        }
        return;
      }
      case "ended": {
        keepUpload(null);
        const read = await readImport(current.id);
        if (!s.mounted) return;
        show(read ?? { ...current, state: end.state });
        setLocal(IDLE);
        return;
      }
      case "broken": {
        s.answered = s.answered || end.answered;
        s.received = end.received;
        const retryAt = end.reason === "no_room" ? (end.retryAt ?? now() + NO_ROOM_RETRY_S * 1_000) : end.retryAt;
        show({ ...current, received: end.received });
        setLocal({ kind: "broken", reason: s.answered ? end.reason : "unreachable", received: end.received, retryAt });
        return;
      }
      case "aborted":
        // A cancel (which says what came of it) or the page left.
        return;
    }
  }

  async function refusedOpen(result: MutationResult<ImportOpened>): Promise<void> {
    const s = live();
    const code = result.ok ? null : refusalOf("open", result.status);
    if (code === "import_open") {
      const list = await readList();
      if (!s.mounted) return;
      if (list) show(list.imports[0] ?? null);
      setNotice({ kind: "refusal", key: "import_open" });
    } else if (code === "too_many_imports") {
      const list = await readList();
      if (!s.mounted) return;
      const at = list ? nextOpenAt(list.imports.map((item) => item.created_at), now()) : null;
      setNotice(at === null ? { kind: "refusal", key: "too_many_imports_later" } : { kind: "refusal", key: "too_many_imports", time: at });
    } else if (code === "no_room") {
      setNotice({ kind: "refusal", key: "no_room", time: now() + NO_ROOM_RETRY_S * 1_000 });
    } else if (code === "too_large") {
      setNotice({ kind: "refusal", key: "too_large" });
    } else if (result.status === 422) {
      setNotice({ kind: "refusal", key: "empty" });
    } else {
      setNotice(failure(result.status));
    }
  }

  function start(file: File): void {
    act(async () => {
      const s = live();
      if (!locksOf()) return;
      if (file.size <= 0) {
        setNotice({ kind: "refusal", key: "empty" });
        return;
      }
      setLocal({ kind: "opening" });
      s.answered = false;
      const result = await post<ImportOpened>(HEALTH_IMPORTS, { size: file.size });
      // The page was left meanwhile: nothing of the answer is kept.
      if (!s.mounted) return;
      if (!result.ok || !result.data) {
        setLocal(IDLE);
        await refusedOpen(result);
        return;
      }
      // Taken apart where it arrives: the credential into the holder, the rest into state.
      const { id, size, received, piece_bytes: bytes, upload_url: uploadUrl, expires_at: expiresAt } = result.data;
      const url = openedAddress(uploadUrl, id);
      show({ id, state: "uploading", size, received, read: 0, attempts: 0, created_at: new Date(now()).toISOString(), expires_at: expiresAt });
      setPieceBytes(bytes);
      if (url === null) {
        setLocal(IDLE);
        setNotice({ kind: "noAddress" });
        return;
      }
      s.secret.set(result.data.authorization);
      keepUpload({ id, url });
      await locked(id, (signal) => loop(file, { url, size, pieceBytes: bytes, received }, signal));
    });
  }

  async function refusedToken(result: MutationResult<ImportToken>, id: number, before: Local): Promise<void> {
    const s = live();
    const code = result.ok ? null : refusalOf("token", result.status);
    if (code === "not_uploading") {
      keepUpload(null);
      const read = await readImport(id);
      if (!s.mounted) return;
      if (read) show(read);
      setLocal(IDLE);
      setNotice({ kind: "refusal", key: "not_uploading" });
    } else if (result.status === 404) {
      keepUpload(null);
      const list = await readList();
      if (!s.mounted) return;
      show(list?.imports[0] ?? null);
      setLocal(IDLE);
    } else {
      setLocal(before.kind === "takenOver" ? before : IDLE);
      setNotice(failure(result.status));
    }
  }

  function goOn(file: File | null): void {
    const before = local;
    act(async () => {
      const s = live();
      const current = s.imp;
      if (!current || current.state !== "uploading" || !locksOf() || !file) return;
      if (file.size !== current.size) {
        setNotice({ kind: "wrongFile", picked: file.size, size: current.size });
        return;
      }
      const known = s.upload?.id === current.id ? s.upload.url : null;
      // After a break with the credential still held: read where the server stands first, as the count
      // last seen may be behind (C2).
      if (before.kind === "broken" && known !== null && s.secret.get() !== null) {
        await locked(current.id, (signal) =>
          loop(file, { url: known, size: current.size, pieceBytes: 0, received: s.received, readFirst: true }, signal),
        );
        return;
      }
      const url = known ?? uploadAddress(statusUrl, current.id);
      if (url === null) {
        setNotice({ kind: "noAddress" });
        return;
      }
      if (known === null) s.answered = false;
      keepUpload({ id: current.id, url });
      await locked(current.id, async (signal) => {
        if (!s.mounted) return;
        setLocal({ kind: "tokening" });
        const result = await post<ImportToken>(healthImportTokenPath(current.id), undefined, { signal });
        // Left or cancelled meanwhile: the new credential is not kept.
        if (!s.mounted || signal.aborted) return;
        if (!result.ok || !result.data) {
          await refusedToken(result, current.id, before);
          return;
        }
        s.secret.set(result.data.authorization);
        // No answer through the BFF names `piece_bytes`: the loop reads the upload's state before the
        // first piece, which names it and the count (`readFirst`), so the 0 here cuts no piece.
        await loop(file, { url, size: current.size, pieceBytes: 0, received: result.data.received, readFirst: true }, signal);
      });
    });
  }

  async function cancel(): Promise<boolean> {
    const s = live();
    const current = s.imp;
    if (current === null) return true;
    const wasSending = local.kind === "sending" || local.kind === "tokening";
    setCancelling(true);
    setCancelError(null);
    setNotice(null);
    s.controller?.abort();
    if (s.task) await s.task;
    s.running = true;
    setActive(true);
    try {
      const result = await del(healthImportPath(current.id));
      if (!s.mounted) return true;
      if (result.ok || refusalOf("cancel", result.status) === "import_ended") {
        s.secret.clear();
        keepUpload(null);
        const read = await readImport(current.id);
        if (!s.mounted) return true;
        show(read ?? (result.ok ? { ...current, state: "cancelled" } : current));
        setLocal(IDLE);
        setOtherTab(false);
        if (!result.ok) setNotice({ kind: "refusal", key: "import_ended" });
        return true;
      }
      if (result.status === 404) {
        s.secret.clear();
        keepUpload(null);
        const list = await readList();
        if (!s.mounted) return true;
        show(list?.imports[0] ?? null);
        setLocal(IDLE);
        setOtherTab(false);
        return true;
      }
      if (wasSending) setLocal({ kind: "broken", reason: s.answered ? "tries" : "unreachable", received: s.received, retryAt: null });
      setCancelError(failure(result.status));
      return false;
    } finally {
      s.running = false;
      if (s.mounted) {
        setActive(false);
        setCancelling(false);
      }
    }
  }

  function another(): void {
    const s = live();
    s.secret.clear();
    keepUpload(null);
    setNotice(null);
  }

  return {
    imp,
    local,
    notice,
    otherTab,
    supported,
    address,
    pieceBytes,
    cancelling,
    cancelError,
    start,
    goOn,
    cancel,
    another,
  };
}
