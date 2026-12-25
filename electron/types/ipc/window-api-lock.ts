/**
 * WindowApi lock sub-interface — BACKLOG-4274 (L3).
 *
 * The renderer's view of `window.api.lock`: whether the window is locked, and
 * the lock screen's sign-out. Both channels are allowed while the window is
 * locked (`ipcLockRegistry.json`). Neither takes an argument.
 */

export const LOCK_GET_STATE_CHANNEL = "lock:get-state";
export const LOCK_SIGN_OUT_CHANNEL = "lock:sign-out";
/**
 * BACKLOG-4274 (L3b): main -> renderer, no payload. Sent when main refused a
 * request because the window is locked, so a window that started as unlocked
 * (its `lock:get-state` failed or was late) shows the lock screen.
 */
export const LOCK_REFUSED_CHANNEL = "lock:refused";

/**
 * `auth:deep-link-error` codes main sends for a sign-in made at the lock
 * screen. The renderer keeps its own copy (it cannot import values from
 * electron/); `lockScreenText-4274.test.ts` checks the two agree.
 */
export const LOCKED_SIGN_IN_ERROR_CODES = {
  /** The browser sign-in was for an account other than the locked one. */
  otherAccount: "LOCKED_OTHER_ACCOUNT",
  /** The sign-in did not finish (not saved, legacy link format, database not open, locked account unreadable). */
  unlockFailed: "LOCKED_UNLOCK_FAILED",
} as const;

export interface WindowLockView {
  locked: boolean;
  /**
   * Present only while locked AND when the stored account has a usable e-mail.
   * `name` is that e-mail masked by main (first letter and domain); no other
   * account data is sent.
   */
  account?: { name: string };
  /**
   * BACKLOG-4274 (L3b): present (true) only while locked AND the last sign-in's
   * session was not saved, so no sign-in can unlock: the lock screen offers
   * sign-out only.
   */
  signOutOnly?: true;
}

export interface WindowApiLock {
  getState(): Promise<WindowLockView>;
  signOut(): Promise<{ success: boolean }>;
  /** BACKLOG-4274 (L3b): called when main refused a request because the window is locked. Returns the unsubscribe. */
  onRefused(callback: () => void): () => void;
}
