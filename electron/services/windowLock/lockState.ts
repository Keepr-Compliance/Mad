/**
 * BACKLOG-4274 (L1): the window-lock state, in memory.
 *
 * L1 shipped the state and its readers. BACKLOG-4274 (L2a): the lock is set
 * by `lockWindow.ts` only, and cleared by `clearWindowLock` (unlockSignIn.ts).
 *
 * The state starts "not locked" and there is no "unknown" state: a start
 * never refuses requests while something is still being read.
 */

export interface WindowLockState {
  locked: boolean;
}

type Listener = (state: WindowLockState) => void;

let locked = false;
let lockCount = 0;
const listeners = new Set<Listener>();

/**
 * BACKLOG-4274 (L2a): how many times the window has been locked in this
 * process. A handler that waited on a native dialog compares it before and
 * after: a lock (even one already ended) while the dialog was open discards
 * the dialog's result.
 */
export function windowLockCount(): number {
  return lockCount;
}

/** Whether the window is locked right now. */
export function isWindowLocked(): boolean {
  return locked;
}

/** A snapshot of the state. */
export function windowLockState(): WindowLockState {
  return { locked };
}

/**
 * Subscribe to changes. Returns an unsubscribe function. A listener that
 * throws does not stop the others.
 */
export function onWindowLockChange(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * BACKLOG-4274 (L3): end the lock. The only lock-state write production code
 * makes before the lock-trigger piece exists; it can never set the lock.
 * Callers: `unlockSignIn.ts` only (a saved same-account sign-in at the lock
 * screen, and the lock screen's sign-out). Pinned by `unlockWiring-4274.test.ts`.
 */
export function clearWindowLock(): void {
  setWindowLocked(false);
}

/**
 * Set the state. BACKLOG-4274 (L2a): the only production caller is
 * `lockWindow.ts` (pinned by `ipcLockWiring-4274.test.ts`).
 */
export function setWindowLocked(next: boolean): void {
  if (next === locked) return;
  locked = next;
  if (next) lockCount++;
  const snapshot = windowLockState();
  listeners.forEach((listener) => {
    try {
      listener(snapshot);
    } catch {
      // A listener's failure must not change the state or stop the others.
    }
  });
}
