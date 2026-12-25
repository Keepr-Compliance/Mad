/**
 * BACKLOG-4274 (L3): the lock screen's sentences. The wording is approved; pinned by
 * `lockScreenText-4274.test.ts`.
 *
 * Not here: the sign-in notice after the background hold ends (a later piece) and the
 * menu-bar status line while locked (it is `MENU_BAR_TEXT.locked`).
 */
export const LOCK_SCREEN_TEXT = {
  heading: "Keepr is locked",
  /** One line for now; the later piece that records why the window locked adds the idle / 24-hour variants. */
  reason: "Sign in again to see your deals. Keepr Cloud keeps saving in the background.",
  signOut: "Sign out",
  /** `{account}` is the locked account's e-mail, already masked by main. */
  lockedAccount: "This Mac is locked on {account}.",
  otherAccount: "That is a different account. Sign in with the account this Mac is locked on, or sign out.",
  unlockFailed: "Sign-in did not finish. Try again.",
  signOutFailed: "Sign-out did not finish. Try again.",
  /** BACKLOG-4274 (L3b): the last sign-in was not saved, so only sign-out is offered. */
  signOutOnly: "Keepr could not save your last sign-in. Sign out, then sign in again.",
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
