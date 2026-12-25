/**
 * Window-lock service — BACKLOG-4274 (L3).
 *
 * The renderer's abstraction over `window.api.lock` and the two database-open
 * calls a locked start makes. Every call here is allowed while the window is
 * locked (`electron/services/windowLock/ipcLockRegistry.json`).
 *
 * A missing bridge or a failed call reads as NOT locked: the main process
 * refuses every data request while locked, so the renderer never has to fail
 * closed — and a start must never be refused because the answer was unknown.
 *
 * BACKLOG-4274 (L3b): the start waits for main's answer at most
 * LOCK_STATE_START_TIMEOUT_MS, then starts as not locked. Two things then
 * still turn the window into the lock screen: a late answer that says locked,
 * and main's `lock:refused` push (a request refused because main is locked).
 */
import type { WindowLockView } from "../../electron/types/ipc/window-api-lock";

export type { WindowLockView };

const NOT_LOCKED: WindowLockView = { locked: false };

/** A locked answer, keeping only the account name and the exact `signOutOnly: true`. */
function lockedView(view: WindowLockView): WindowLockView {
  const name = view.account?.name;
  const locked: WindowLockView =
    typeof name === "string" && name.length > 0 ? { locked: true, account: { name } } : { locked: true };
  // BACKLOG-4274 (L3b): only the exact value true turns the sign-in off.
  return view.signOutOnly === true ? { ...locked, signOutOnly: true } : locked;
}

/**
 * How long the start waits for `lock:get-state`. While locked, main reads the
 * stored account first and waits at most 1 s for it
 * (`LOCK_ACCOUNT_READ_TIMEOUT_MS`); LoadingOrchestrator bounds each of its own
 * start calls at 2 s.
 */
export const LOCK_STATE_START_TIMEOUT_MS = 3_000;

export interface StartLockState {
  /** What the start goes on with: main's answer, or not locked when there was none in time. */
  view: WindowLockView;
  /** True when main did not answer within the bound; `lateAnswer` then settles with its answer. */
  timedOut: boolean;
  /** Main's answer when it comes after the bound; null when it came in time. Never rejects. */
  lateAnswer: Promise<WindowLockView> | null;
}

export const windowLockService = {
  /** `{ locked: false }` unless main answered `locked: true`. */
  async getState(): Promise<WindowLockView> {
    const bridge = typeof window !== "undefined" ? window.api?.lock : undefined;
    if (!bridge || typeof bridge.getState !== "function") return NOT_LOCKED;
    try {
      const view = await bridge.getState();
      if (!view || view.locked !== true) return NOT_LOCKED;
      return lockedView(view);
    } catch {
      return NOT_LOCKED;
    }
  },

  /**
   * The start's read: `getState()`, waiting at most `timeoutMs`. On time-out
   * the start goes on as not locked and `lateAnswer` carries the answer.
   */
  async getStartState(timeoutMs: number = LOCK_STATE_START_TIMEOUT_MS): Promise<StartLockState> {
    const answer = windowLockService.getState();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const timedOut = new Promise<"timed-out">((resolve) => {
      timer = setTimeout(() => resolve("timed-out"), timeoutMs);
    });
    const first = await Promise.race([answer, timedOut]);
    if (timer !== undefined) clearTimeout(timer);
    if (first === "timed-out") return { view: NOT_LOCKED, timedOut: true, lateAnswer: answer };
    return { view: first, timedOut: false, lateAnswer: null };
  },

  /**
   * BACKLOG-4274 (L2a): main's answer, or null when there is none (no bridge,
   * a failed call, or no answer within `timeoutMs`). Unlike `getState`, a
   * failure is not read as "not locked": the re-read after a refusal trusts
   * only a real answer.
   */
  async readStateBounded(timeoutMs: number = LOCK_STATE_START_TIMEOUT_MS): Promise<WindowLockView | null> {
    const bridge = typeof window !== "undefined" ? window.api?.lock : undefined;
    if (!bridge || typeof bridge.getState !== "function") return null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const timedOut = new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), timeoutMs);
    });
    const answer = (async (): Promise<WindowLockView | null> => {
      try {
        const view = await bridge.getState();
        if (!view || typeof view.locked !== "boolean") return null;
        return view.locked === true ? lockedView(view) : NOT_LOCKED;
      } catch {
        return null;
      }
    })();
    const first = await Promise.race([answer, timedOut]);
    if (timer !== undefined) clearTimeout(timer);
    return first;
  },

  /**
   * Subscribe to main's `lock:refused` push. Returns the unsubscribe; a
   * missing bridge subscribes nothing.
   */
  onRefused(callback: () => void): () => void {
    const bridge = typeof window !== "undefined" ? window.api?.lock : undefined;
    if (!bridge || typeof bridge.onRefused !== "function") return () => undefined;
    try {
      const unsubscribe = bridge.onRefused(callback);
      return typeof unsubscribe === "function" ? unsubscribe : () => undefined;
    } catch {
      return () => undefined;
    }
  },

  /** Sign out from the lock screen. Main ends the lock and reloads the window on success. */
  async signOut(): Promise<boolean> {
    const bridge = typeof window !== "undefined" ? window.api?.lock : undefined;
    if (!bridge || typeof bridge.signOut !== "function") return false;
    try {
      const result = await bridge.signOut();
      return result?.success === true;
    } catch {
      return false;
    }
  },

  /**
   * A locked start still opens the database (key store check, then the open),
   * so work that runs while the window is locked has it. Never throws: a
   * failure leaves the lock screen up with sign-out available.
   */
  async openDatabaseForLockedStart(): Promise<void> {
    const system = typeof window !== "undefined" ? window.api?.system : undefined;
    if (!system) return;
    try {
      const store = await system.hasEncryptionKeyStore();
      if (!store?.hasKeyStore) return;
      await system.initializeSecureStorage();
    } catch {
      // The lock screen shows either way.
    }
  },
};
