/**
 * BACKLOG-4274 (L3): the lock screen's sentences. Placeholders until the owner
 * gives the wording; pinned by `lockScreenText-4274.test.ts`.
 *
 * Not here: [LOCK-S5 …] (the sign-in notice after the background hold ends,
 * a later piece) and [LOCK-S6 …] (the menu-bar status line, the menu-bar piece).
 */
export const LOCK_SCREEN_TEXT = {
  heading: "[LOCK-S1 lock screen heading]",
  /** One line for now; the later piece that records why the window locked adds the idle / 24-hour variants. */
  reason: "[LOCK-S2 lock reason line]",
  signOut: "[LOCK-S3 sign-out button label]",
  otherAccount: "[LOCK-S4 notice after an account other than the locked one signed in]",
  unlockFailed: "[LOCK-S7 notice after a sign-in at the lock screen did not finish]",
  signOutFailed: "[LOCK-S8 notice after the lock screen's sign-out did not finish]",
  /** BACKLOG-4274 (L3b): the last sign-in was not saved, so only sign-out is offered. */
  signOutOnly: "[LOCK-S9 notice when the lock screen offers sign-out only because the last sign-in was not saved]",
} as const;

/** Copy of `LOCKED_SIGN_IN_ERROR_CODES` in electron/types/ipc/window-api-lock.ts (values cannot be imported from electron/). */
export const LOCKED_SIGN_IN_ERROR_CODES = {
  otherAccount: "LOCKED_OTHER_ACCOUNT",
  unlockFailed: "LOCKED_UNLOCK_FAILED",
} as const;

/** The lock screen's text for an `auth:deep-link-error` code it owns; undefined for every other code. */
export function lockScreenErrorText(code: string): string | undefined {
  if (code === LOCKED_SIGN_IN_ERROR_CODES.otherAccount) return LOCK_SCREEN_TEXT.otherAccount;
  if (code === LOCKED_SIGN_IN_ERROR_CODES.unlockFailed) return LOCK_SCREEN_TEXT.unlockFailed;
  return undefined;
}
