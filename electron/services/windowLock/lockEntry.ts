/**
 * BACKLOG-4274 (L3b): what the lock-trigger piece (L2a) calls right after it
 * sets the lock (`setWindowLocked(true)`). Production caller: `lockWindow()` in
 * `lockWindow.ts` (imported at :29, called at :110).
 *
 * It reports, never blocks: the lock is always set (refusing to lock would
 * leave a signed-in window showing data). Two states are reported:
 *   - sign-out only: the last sign-in's session was not saved (the
 *     awaiting-write flag), so no sign-in can unlock; `lock:get-state` then
 *     answers `signOutOnly: true` and the lock screen offers sign-out only.
 *     Logged at warn and sent to Sentry as a warning (no user data).
 *   - sign-in callbacks in flight: each finishes by the lock state it read
 *     when it began (`signInCallbackLock.ts`). Logged at info.
 */
import * as Sentry from "@sentry/electron/main";
import logService from "../logService";
import { lockedSignOutOnly } from "./unlockSignIn";
import { signInCallbacksInFlight } from "./signInCallbackLock";

export interface LockEntryReport {
  signOutOnly: boolean;
  signInCallbacksInFlight: number;
}

/** Report the state the window was locked in. Never throws. */
export function reportWindowLockEntry(): LockEntryReport {
  const report: LockEntryReport = {
    signOutOnly: lockedSignOutOnly(),
    signInCallbacksInFlight: signInCallbacksInFlight(),
  };
  try {
    if (report.signOutOnly) {
      void logService.warn(
        "[WindowLock] locked while the last sign-in's session was not saved: the lock screen offers sign-out only",
        "WindowLock",
      );
      Sentry.captureMessage("Window locked with sign-out only", {
        level: "warning",
        tags: { component: "windowLock" },
      });
    }
    if (report.signInCallbacksInFlight > 0) {
      void logService.info("[WindowLock] locked while a sign-in callback was running", "WindowLock", {
        inFlight: report.signInCallbacksInFlight,
      });
    }
  } catch {
    // Reporting never changes the lock.
  }
  return report;
}
