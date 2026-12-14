/**
 * BACKLOG-4274 contract C3: one main-process lock between background checks and
 * interactive imports (plan B4, MF6).
 *
 * An ADDITION: the four existing in-process flags (isImporting, precacheInProgress,
 * inflightByUser, the iPhone otherWork check) stay as they are. P2 and P4 probe
 * the flags their own runs can collide with, inside their checks.
 *
 * - `runBackground` never waits: it is refused while another background run or
 *   any interactive lease is held. The run gets its own AbortSignal.
 * - `beforeInteractive` is counted from the moment it is called (so no tick can
 *   take the lock while the click waits), aborts the held run of any kind, waits at most
 *   `waitMs`, and returns a LEASE the caller holds until its own run has finished
 *   (try/finally; P3 wires the callers). Leases are counted: a second interactive
 *   caller while one is held also gets "ok"; the services' own flags keep today's
 *   coalescing between two interactive runs. A lease never released expires after
 *   `leaseMaxMs` (the importer's own 10-minute stuck reset is the precedent) and
 *   logs one line.
 */

export type BackgroundKind = "fast" | "full" | "email";

export interface InteractiveLease {
  release(): void;
}

export interface ImportLockDeps {
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (handle: unknown) => void;
  /** How long an interactive caller waits for a background run (default 65 s). */
  waitMs?: number;
  /** How long a lease lives without a release (default 10 min). */
  leaseMaxMs?: number;
  log?: { warn(message: string): void };
  /** Clock for `abortedAt` (default Date.now). */
  now?: () => number;
}

/**
 * BACKLOG-4274 P3 (review M2): 65 s. The texts service resets a background run that has not
 * stopped 60 s after it was aborted (macOSMessagesImportService BACKGROUND_ABORT_GRACE_MS),
 * so a click that waited this long finds that reset available. Under the renderer's 180 s
 * idle watchdog for "Update now".
 */
export const INTERACTIVE_WAIT_MS = 65_000;
export const LEASE_MAX_MS = 10 * 60_000;
export const LEASE_EXPIRED_LOG = "[BackgroundSync] interactive lease expired";

interface HeldRun {
  kind: BackgroundKind;
  controller: AbortController;
  done: Promise<void>;
  /**
   * BACKLOG-4274 P3 (review M1): when a click first aborted this run (epoch ms), or null. Every
   * click waits until `abortedAt + waitMs` at most, never a fresh full bound: a run that ignored
   * its abort is not waited on twice.
   */
  abortedAt: number | null;
}

export type BackgroundRunResult<T> =
  | { ran: true; value: T }
  | { ran: false; reason: "background_busy" | "interactive_held" };

export class ImportLock {
  private held: HeldRun | null = null;
  private leases = 0;

  constructor(private readonly deps: ImportLockDeps) {}

  /** Never waits. Not run when a background run or an interactive lease is held. */
  async runBackground<T>(kind: BackgroundKind, fn: (signal: AbortSignal) => Promise<T>): Promise<BackgroundRunResult<T>> {
    if (this.leases > 0) return { ran: false, reason: "interactive_held" };
    if (this.held) return { ran: false, reason: "background_busy" };
    let finish: () => void = () => undefined;
    const held: HeldRun = {
      kind,
      controller: new AbortController(),
      done: new Promise<void>((resolve) => {
        finish = resolve;
      }),
      abortedAt: null,
    };
    this.held = held;
    try {
      const value = await fn(held.controller.signal);
      return { ran: true, value };
    } finally {
      if (this.held === held) this.held = null;
      finish();
    }
  }

  /**
   * Aborts the held background run's signal, whatever its kind; waits at most `waitMs` for it to end. The caller
   * holds the lease until its own run has finished (try/finally).
   *
   * BACKLOG-4274 P3 (O2): a "fast" run is aborted too. A cancelled fast run leaves its mark unchanged and the next
   * tick repeats it (C-FAST-19). Cost: when the stopped fast run had stored rows, the next tick is a "full" one and
   * runs the full link (`fullLinkOwed`). An "email" run is network-bound and stops at its next safe point; aborting
   * it also cancels that tick's fast texts check, which the next tick runs again.
   */
  async beforeInteractive(): Promise<{ result: "ok"; lease: InteractiveLease } | { result: "busy" }> {
    // Counted at entry: from here no background run can start, during the wait included.
    this.leases++;
    const held = this.held;
    if (held) {
      const now = (this.deps.now ?? Date.now)();
      if (held.abortedAt === null) held.abortedAt = now;
      held.controller.abort();
      // M1: the bound runs from the FIRST abort of this run. A click after it has passed does not wait.
      const remainingMs = held.abortedAt + (this.deps.waitMs ?? INTERACTIVE_WAIT_MS) - now;
      if (remainingMs <= 0) {
        this.leases--;
        return { result: "busy" };
      }
      let timer: unknown = null;
      const timedOut = new Promise<"timeout">((resolve) => {
        timer = this.deps.setTimeout(() => resolve("timeout"), remainingMs);
      });
      const r = await Promise.race([held.done.then(() => "done" as const), timedOut]);
      if (timer !== null) this.deps.clearTimeout(timer);
      if (r === "timeout" && this.held === held) {
        this.leases--;
        return { result: "busy" };
      }
    }
    return { result: "ok", lease: this.newLease() };
  }

  /** This lock only: a background run or an interactive lease is held. */
  isBusy(): boolean {
    return this.held !== null || this.leases > 0;
  }

  private newLease(): InteractiveLease {
    let released = false;
    const end = () => {
      if (released) return false;
      released = true;
      this.leases--;
      return true;
    };
    const timer = this.deps.setTimeout(() => {
      if (end()) this.deps.log?.warn(LEASE_EXPIRED_LOG);
    }, this.deps.leaseMaxMs ?? LEASE_MAX_MS);
    (timer as { unref?: () => void } | null)?.unref?.();
    return {
      release: () => {
        if (end()) this.deps.clearTimeout(timer);
      },
    };
  }
}

/**
 * BACKLOG-4274 P3: the lock installed for this launch (cloudSyncHandlers sets it beside its own
 * `getImportLock`), or null. Read by `interactiveWait.ts`, which must not load the cloud-sync graph.
 */
let installedLock: ImportLock | null = null;

export function installImportLock(lock: ImportLock | null): void {
  installedLock = lock;
}

export function installedImportLock(): ImportLock | null {
  return installedLock;
}
