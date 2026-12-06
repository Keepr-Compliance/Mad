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
 *   take the lock while the click waits), aborts a held "full" or "email" run, waits at most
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
  /** How long an interactive caller waits for a background run (default 30 s). */
  waitMs?: number;
  /** How long a lease lives without a release (default 10 min). */
  leaseMaxMs?: number;
  log?: { warn(message: string): void };
}

export const INTERACTIVE_WAIT_MS = 30_000;
export const LEASE_MAX_MS = 10 * 60_000;
export const LEASE_EXPIRED_LOG = "[BackgroundSync] interactive lease expired";

interface HeldRun {
  kind: BackgroundKind;
  controller: AbortController;
  done: Promise<void>;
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
   * Aborts the held background run's signal when its kind is "full" or "email"; waits at most `waitMs` for it to
   * end. The caller holds the lease until its own run has finished (try/finally) — P3 wires it.
   *
   * A "fast" run is bounded (2,000 rows) and finishes, so it is waited for, not aborted. An "email" run is
   * network-bound, so it is aborted like a full walk (Q4); the email check stops at its next safe point. Aborting
   * an "email" run also cancels that tick's fast texts check, which the next tick runs again.
   */
  async beforeInteractive(): Promise<{ result: "ok"; lease: InteractiveLease } | { result: "busy" }> {
    // Counted at entry: from here no background run can start, during the wait included.
    this.leases++;
    const held = this.held;
    if (held) {
      if (held.kind === "full" || held.kind === "email") held.controller.abort();
      let timer: unknown = null;
      const timedOut = new Promise<"timeout">((resolve) => {
        timer = this.deps.setTimeout(() => resolve("timeout"), this.deps.waitMs ?? INTERACTIVE_WAIT_MS);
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
