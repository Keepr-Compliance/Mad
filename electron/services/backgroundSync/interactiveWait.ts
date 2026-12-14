/**
 * BACKLOG-4274 P3 — a click waits for a running background check instead of being refused.
 *
 * One function for every interactive caller (the Settings texts import, the deal trigger,
 * the email precache): `waitForBackground(lane, userId)` takes the import lock's lease. The
 * lock aborts the held background run and waits at most 65 s from that run's first abort
 * (importLock.ts, M1/M2). Results:
 *
 * - `ok` + lease: the caller runs, and releases the lease when its own import returns.
 * - `timeout` (both lanes, review M4 and PR-B review MF1): the run did not stop in time. The
 *   caller calls the importer / precache WITHOUT a lease and the service decides. The held run
 *   may be in a stage of another kind (a tick runs texts, then email): the email service is then
 *   idle and the click runs. The texts service resets a background run that has not stopped 60 s
 *   after its abort (M3 stamp). Only if the service still refuses with a background-owned flag
 *   (`alreadyInProgress` + `heldByBackground`) does the caller report busy.
 * - `cancelled`: the person pressed Cancel (the lane's cancel channel), or signed out / another
 *   user signed in, during the wait. Nothing runs.
 *
 * Waiter registry (§3.5, M10, M11): each wait registers until it settles. The cancel channels
 * call `cancelInteractiveWaiters(lane)` FIRST and, when a waiter was flipped, do not arm the texts
 * service's 10 s pending cancel. A flipped waiter that later receives a lease from the lock
 * releases it at once, so no lease outlives its click.
 *
 * No lock installed (Keepr Cloud never installed this launch): `ok` with a lease that does
 * nothing — today's behaviour. No renderer code here.
 */
import { onSessionChanged } from "../authEvents";
import { installedImportLock, type InteractiveLease } from "./importLock";

export type WaitLane = "texts" | "email";

export type InteractiveWaitResult =
  | { result: "ok"; lease: InteractiveLease }
  | { result: "timeout" }
  | { result: "cancelled" };

interface Waiter {
  lane: WaitLane;
  cancel(): void;
}

const waiters = new Set<Waiter>();

const NOOP_LEASE: InteractiveLease = { release: () => undefined };

/**
 * Flips every waiter of `lane` to `cancelled`. Returns how many were flipped. Called by the
 * lane's cancel channel BEFORE it asks the service to cancel (M11).
 */
export function cancelInteractiveWaiters(lane: WaitLane): number {
  let flipped = 0;
  for (const w of Array.from(waiters)) {
    if (w.lane === lane) {
      w.cancel();
      flipped++;
    }
  }
  return flipped;
}

/** Waiters currently registered (tests and diagnostics). */
export function interactiveWaiterCount(lane?: WaitLane): number {
  let n = 0;
  for (const w of waiters) if (!lane || w.lane === lane) n++;
  return n;
}

export async function waitForBackground(lane: WaitLane, userId: string): Promise<InteractiveWaitResult> {
  const lock = installedImportLock();
  if (!lock) return { result: "ok", lease: NOOP_LEASE };

  let flipped = false;
  let wake: () => void = () => undefined;
  const cancelled = new Promise<"cancelled">((resolve) => {
    wake = () => resolve("cancelled");
  });
  const waiter: Waiter = {
    lane,
    cancel: () => {
      flipped = true;
      wake();
    },
  };
  waiters.add(waiter);
  // Should-fix 5: a sign-out, or another user's sign-in, cancels the wait. A "saved" event for the
  // same user (a token refresh, the preferences-copy write) does not.
  const unsubscribe = onSessionChanged((change) => {
    if (change.kind === "cleared" || (change.userId !== null && change.userId !== userId)) waiter.cancel();
  });
  // Counted from here: no background run can start while this click waits (importLock.ts).
  const pending = lock.beforeInteractive();
  try {
    const first = await Promise.race([pending, cancelled]);
    // `flipped` also covers a cancel that lands after the lock answered but before this line ran.
    if (first === "cancelled" || flipped) {
      // M10: the lease the lock hands over later (or already handed over) is nobody's.
      void pending.then((late) => {
        if (late.result === "ok") late.lease.release();
      });
      return { result: "cancelled" };
    }
    if (first.result === "ok") return first;
    // M4 / MF1: the one timeout rule, both lanes. The caller goes on to its service without a lease.
    return { result: "timeout" };
  } finally {
    waiters.delete(waiter);
    unsubscribe();
  }
}

/** Tests only. */
export function resetInteractiveWaitForTests(): void {
  waiters.clear();
}
