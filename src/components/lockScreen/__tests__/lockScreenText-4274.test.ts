/**
 * BACKLOG-4274 (L3): the lock screen's sentences are approved wording. A change
 * here is a wording change.
 * Also: the renderer's copy of the error codes equals main's.
 */
import { LOCK_SCREEN_TEXT, LOCKED_SIGN_IN_ERROR_CODES, lockScreenErrorText } from "../lockScreenText";
import { LOCKED_SIGN_IN_ERROR_CODES as MAIN_CODES } from "../../../../electron/types/ipc/window-api-lock";

it("sentences", () => {
  expect(LOCK_SCREEN_TEXT).toEqual({
    heading: "Keepr is locked",
    reason: "Sign in again to see your deals. Keepr Cloud keeps saving in the background.",
    signOut: "Sign out",
    lockedAccount: "This Mac is locked on {account}.",
    otherAccount: "That is a different account. Sign in with the account this Mac is locked on, or sign out.",
    unlockFailed: "Sign-in did not finish. Try again.",
    signOutFailed: "Sign-out did not finish. Try again.",
    // BACKLOG-4274 (L3b)
    signOutOnly: "Keepr could not save your last sign-in. Sign out, then sign in again.",
  });
});

it("error codes match main's", () => {
  expect(LOCKED_SIGN_IN_ERROR_CODES).toEqual(MAIN_CODES);
});

it("only the two lock codes map to lock text", () => {
  expect(lockScreenErrorText("LOCKED_OTHER_ACCOUNT")).toBe(LOCK_SCREEN_TEXT.otherAccount);
  expect(lockScreenErrorText("LOCKED_UNLOCK_FAILED")).toBe(LOCK_SCREEN_TEXT.unlockFailed);
  for (const other of ["CLAIM_FAILED", "MISSING_TOKENS", "INVALID_TOKENS", "CONNECTION_FAILED", "UNKNOWN_ERROR", ""]) {
    expect(lockScreenErrorText(other)).toBeUndefined();
  }
});
