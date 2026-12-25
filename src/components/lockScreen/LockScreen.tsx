/**
 * BACKLOG-4274 (L3): the window lock screen.
 *
 * The sign-in screen (`Login`) with the lock screen's heading, notice and a
 * sign-out button; no new layout. Unlocking is the browser sign-in, as on the
 * sign-in screen: main accepts it only for the locked account, ends the lock
 * and reloads the window. Sign-out signs out the stored account; main then
 * ends the lock and reloads the window, which shows the sign-in screen.
 *
 * What it calls: `auth:open-in-browser` (Login's button), `lock:sign-out`,
 * and Login's deep-link listeners. All are allowed while locked.
 */
import { useCallback, useState } from "react";
import Login from "../Login";
import { windowLockService } from "../../services/windowLockService";
import { LOCK_SCREEN_TEXT, lockScreenErrorText } from "./lockScreenText";

interface LockScreenProps {
  /** The locked account's masked e-mail; absent when there is no usable one. */
  accountName?: string;
  /** BACKLOG-4274 (L3b): no sign-in can unlock (the last sign-in was not saved); offer sign-out only. */
  signOutOnly?: boolean;
}

const noop = (): void => undefined;

export function LockScreen({ accountName, signOutOnly = false }: LockScreenProps): React.ReactElement {
  const [signingOut, setSigningOut] = useState(false);
  const [signOutFailed, setSignOutFailed] = useState(false);

  const handleSignOut = useCallback(async () => {
    setSigningOut(true);
    setSignOutFailed(false);
    const ok = await windowLockService.signOut();
    // On success main reloads the window; nothing to do here.
    if (!ok) {
      setSignOutFailed(true);
      setSigningOut(false);
    }
  }, []);

  return (
    <Login
      onLoginSuccess={noop}
      lockScreen={{
        heading: LOCK_SCREEN_TEXT.heading,
        accountName: accountName
          ? LOCK_SCREEN_TEXT.lockedAccount.replace("{account}", () => accountName)
          : undefined,
        notice: signOutFailed
          ? LOCK_SCREEN_TEXT.signOutFailed
          : signOutOnly
            ? LOCK_SCREEN_TEXT.signOutOnly
            : LOCK_SCREEN_TEXT.reason,
        signInHidden: signOutOnly,
        errorTextForCode: lockScreenErrorText,
        secondaryAction: (
          <button
            type="button"
            onClick={handleSignOut}
            disabled={signingOut}
            data-testid="lock-screen-sign-out"
            className="w-full px-4 py-2 border border-gray-300 text-gray-700 text-sm font-medium rounded-lg hover:bg-gray-50 transition-colors disabled:opacity-60"
          >
            {LOCK_SCREEN_TEXT.signOut}
          </button>
        ),
      }}
    />
  );
}
