/**
 * BACKLOG-4274 (L1): the window-lock state, in memory.
 *
 * L1 ships the state and its readers only. NOTHING in production sets it:
 * `setWindowLocked` is called by tests and, later, by the lock trigger piece.
 * `windowLockNoProductionSetter-4274` fails if a production file imports it.
 *
 * The state starts "not locked" and there is no "unknown" state: a start
 * never refuses requests while something is still being read.
 */

export interface WindowLockState {
  locked: boolean;
}

type Listener = (state: WindowLockState) => void;

let locked = false;
const listeners = new Set<Listener>();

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

/** Set the state. Not called by production code in L1. */
export function setWindowLocked(next: boolean): void {
  if (next === locked) return;
  locked = next;
  const snapshot = windowLockState();
  listeners.forEach((listener) => {
    try {
      listener(snapshot);
    } catch {
      // A listener's failure must not change the state or stop the others.
    }
  });
}
