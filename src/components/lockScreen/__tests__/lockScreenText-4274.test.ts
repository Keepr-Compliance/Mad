/**
 * BACKLOG-4274 (L3): the lock screen's sentences are the owner's; until he
 * gives them they are these placeholders. A change here is a wording change.
 * Also: the renderer's copy of the error codes equals main's.
 */
import { LOCK_SCREEN_TEXT, LOCKED_SIGN_IN_ERROR_CODES, lockScreenErrorText } from "../lockScreenText";
import { LOCKED_SIGN_IN_ERROR_CODES as MAIN_CODES } from "../../../../electron/types/ipc/window-api-lock";

it("placeholders", () => {
  expect(LOCK_SCREEN_TEXT).toEqual({
    heading: "[LOCK-S1 lock screen heading]",
    reason: "[LOCK-S2 lock reason line]",
    signOut: "[LOCK-S3 sign-out button label]",
    otherAccount: "[LOCK-S4 notice after an account other than the locked one signed in]",
    unlockFailed: "[LOCK-S7 notice after a sign-in at the lock screen did not finish]",
    signOutFailed: "[LOCK-S8 notice after the lock screen's sign-out did not finish]",
    // BACKLOG-4274 (L3b)
    signOutOnly: "[LOCK-S9 notice when the lock screen offers sign-out only because the last sign-in was not saved]",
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
