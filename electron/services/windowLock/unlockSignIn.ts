/**
 * BACKLOG-4274 (L3): a browser sign-in made while the window is locked.
 *
 * While the window is locked, a sign-in may only unlock it for the SAME
 * account whose session is stored on this computer. The decisions (checks
 * 1-4, the legacy format, the save option) live in `signInCallbackLock.ts`
 * (BACKLOG-4274 L3b), which reads the lock once per sign-in callback. This
 * file holds the steps those decisions call: the stored account, the cloud
 * session snapshot and restore, the end of a locked sign-in, the lock
 * screen's sign-out and `lock:get-state`.
 *
 * The lock ends (`clearWindowLock`) only here: after a same-account sign-in
 * whose session file was saved, and after the lock screen's sign-out (or the
 * end of the background hold, BACKLOG-4274 L2b) removed the stored session.
 *
 * The locked account is read with `peekSession` (no delete, no rewrite):
 * `loadSession` deletes a file past its expiry time.
 */
import type { User } from "../../types/models";
import sessionService from "../sessionService";
import supabaseService from "../supabaseService";
import logService from "../logService";
import { getMainWindow } from "../../windowRegistry";
import { redactEmail } from "../../utils/redactSensitive";
import { clearWindowLock, isWindowLocked } from "./lockState";
import { resetIpcLockRefusalLog } from "./ipcLockGate";
import { resetDroppedPushLog } from "./mainWindowGuards";
import { LOCKED_SIGN_IN_ERROR_CODES, type WindowLockView } from "../../types/ipc/window-api-lock";
import { isSessionFileAwaitingWrite } from "../sessionFileState";
import { signOutLocalSession } from "../../handlers/sessionSignOut";
import { stopHeldWorkBeforeSignOut } from "./backgroundHold";

/**
 * Whether the lock screen names the locked account. Owner decision F-L8
 * (2026-12-25): yes, as a masked e-mail only. It is the one exception to "no
 * user data while locked": never the display name, never the full address.
 */
export const LOCK_SCREEN_SHOWS_ACCOUNT = true;

export type UnlockRefusal = "other_account" | "account_unknown" | "database_closed";

/** The account a sign-in is for: its user id (BACKLOG-4274 L3b: e-mail addresses are not compared). */
export interface IncomingAccount {
  id: string;
}

/** The account stored on this computer (session.json), or null when it cannot be read. Never deletes. */
export async function lockedAccount(): Promise<User | null> {
  try {
    const peek = await sessionService.peekSession();
    return peek.status === "ok" && peek.session.user ? peek.session.user : null;
  } catch {
    return null;
  }
}

/**
 * The account an access token names (`sub`, and `email` which the decision
 * does not read), read WITHOUT verifying the token. Used only to refuse: a
 * pass is followed by `setSession`, which verifies, and by check 2 on the
 * verified account.
 */
export function accountFromAccessToken(
  token: string | null | undefined,
): (IncomingAccount & { email: string | null }) | null {
  if (typeof token !== "string") return null;
  const parts = token.split(".");
  if (parts.length < 2) return null;
  try {
    const json = Buffer.from(parts[1].replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf8");
    const payload = JSON.parse(json) as { sub?: unknown; email?: unknown };
    if (typeof payload.sub !== "string" || payload.sub.length === 0) return null;
    return { id: payload.sub, email: typeof payload.email === "string" ? payload.email : null };
  } catch {
    return null;
  }
}

/** The `auth:deep-link-error` payload for a refusal or an unlock that did not finish. */
export function lockedSignInError(refusal: UnlockRefusal | "not_finished" | "legacy_format"): {
  error: string;
  code: string;
} {
  if (refusal === "other_account") {
    return { error: "Signed in with a different account", code: LOCKED_SIGN_IN_ERROR_CODES.otherAccount };
  }
  return { error: "Sign-in did not finish", code: LOCKED_SIGN_IN_ERROR_CODES.unlockFailed };
}

export interface SdkSnapshot {
  accessToken: string;
  refreshToken: string;
}

/**
 * The cloud session main holds now, so a refused sign-in can put it back.
 * Called only by a sign-in callback that began locked (`signInCallbackLock.ts`).
 */
export async function snapshotLockedSdkSession(): Promise<SdkSnapshot | null> {
  try {
    const current = await supabaseService.getAuthSession();
    if (current?.accessToken && current.refreshToken) {
      return { accessToken: current.accessToken, refreshToken: current.refreshToken };
    }
  } catch {
    // Fall through to the stored tokens at restore time.
  }
  return null;
}

/**
 * After a refusal that came AFTER `setSession`: put the locked account's cloud
 * session back (the snapshot; else the tokens stored in session.json). Never
 * clears or writes the session file.
 */
export async function restoreLockedSdkSession(snapshot: SdkSnapshot | null): Promise<void> {
  try {
    let tokens = snapshot;
    if (!tokens) {
      const peek = await sessionService.peekSession();
      const stored = peek.status === "ok" ? peek.session.supabaseTokens : undefined;
      if (stored?.access_token && stored.refresh_token) {
        tokens = { accessToken: stored.access_token, refreshToken: stored.refresh_token };
      }
    }
    if (!tokens) {
      void logService.warn("[WindowLock] refused sign-in: no stored cloud session to restore", "WindowLock");
      return;
    }
    // The locked account's stored session is gone (a hold end signed it out while this
    // sign-in ran): there is no account to put the cloud session back for.
    const gone = async (): Promise<boolean> => (await sessionService.peekSession()).status === "none";
    if (await gone()) {
      void logService.info("[WindowLock] refused sign-in: the locked account was signed out; cloud session not restored", "WindowLock");
      return;
    }
    await supabaseService.getClient().auth.setSession({
      access_token: tokens.accessToken,
      refresh_token: tokens.refreshToken,
    });
    // It may have been signed out while the restore ran: this computer's session only.
    if (await gone()) await supabaseService.getClient().auth.signOut({ scope: "local" });
  } catch (error) {
    void logService.warn("[WindowLock] refused sign-in: restoring the cloud session failed", "WindowLock", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
  }
}

export interface UnlockDeps {
  reloadWindow: () => void;
}

const defaultDeps: UnlockDeps = {
  reloadWindow: () => {
    const win = getMainWindow();
    if (win) win.webContents.reload();
  },
};

/** End the lock and reload the window, which then starts unlocked and restores the saved session. */
function endLock(deps: UnlockDeps): void {
  clearWindowLock();
  resetIpcLockRefusalLog();
  resetDroppedPushLog();
  try {
    deps.reloadWindow();
  } catch (error) {
    void logService.warn("[WindowLock] reload after unlock failed", "WindowLock", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
  }
}

/**
 * The end of a sign-in callback that began locked. `saved` is
 * `saveSignInSession`'s answer: only `true` ends the lock. Anything else
 * leaves the window locked and the stored session as it was, and tells the
 * lock screen. The lock is not read again here (BACKLOG-4274 L3b).
 */
export function finishLockedSignIn(
  saved: boolean,
  send: (channel: string, payload: unknown) => void,
  deps: UnlockDeps = defaultDeps,
): void {
  if (saved === true) {
    void logService.info("[WindowLock] unlocked by sign-in", "WindowLock");
    endLock(deps);
    return;
  }
  void logService.warn("[WindowLock] sign-in at the lock screen did not finish; still locked", "WindowLock");
  send("auth:deep-link-error", lockedSignInError("not_finished"));
}

/**
 * `lock:sign-out`: sign out the account stored on this computer (the same
 * steps as the Sign out button), then end the lock. The lock ends only once
 * no stored session is left; if one is still readable the window stays locked.
 */
export async function signOutFromLockScreen(deps: UnlockDeps = defaultDeps): Promise<{ success: boolean }> {
  if (!isWindowLocked()) return { success: false };
  try {
    // BACKLOG-4274 (L2b): background work stops and this computer's cloud session ends (local scope) before the
    // stored session is removed.
    await stopHeldWorkBeforeSignOut();
    const peek = await sessionService.peekSession();
    if (peek.status === "ok") {
      const { sessionToken, user } = peek.session;
      try {
        await signOutLocalSession({ token: sessionToken, userId: user?.id || "unknown", reason: "user" });
      } catch (error) {
        // The database may be closed (the locked start could not open it).
        void logService.warn("[WindowLock] sign-out step failed; removing the stored session", "WindowLock", {
          error: error instanceof Error ? error.message : "Unknown error",
        });
        await sessionService.clearSession();
      }
    } else if (peek.status === "unreadable") {
      await sessionService.clearSession();
    }
    const after = await sessionService.peekSession();
    if (after.status === "ok") {
      void logService.warn("[WindowLock] sign-out left a stored session; still locked", "WindowLock");
      return { success: false };
    }
    endLock(deps);
    return { success: true };
  } catch (error) {
    void logService.warn("[WindowLock] sign-out from the lock screen failed; still locked", "WindowLock", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
    return { success: false };
  }
}

/**
 * BACKLOG-4274 (L2b): the last step of a background-hold end
 * (`backgroundHold.ts`): the lock ends and the window reloads to the sign-in
 * screen, only once no stored session is left. False (still locked) when the
 * window is not locked or a stored session file is still there (readable or not).
 */
export async function endLockAfterHoldEnd(deps: UnlockDeps = defaultDeps): Promise<boolean> {
  if (!isWindowLocked()) return false;
  try {
    const after = await sessionService.peekSession();
    if (after.status !== "none") {
      void logService.warn("[WindowLock] background hold ended but a stored session is left; still locked", "WindowLock");
      return false;
    }
  } catch {
    return false;
  }
  void logService.info("[WindowLock] background hold ended; lock cleared to the sign-in screen", "WindowLock");
  endLock(deps);
  return true;
}

/**
 * BACKLOG-4274 (L3b): whether a locked window can only be signed out. True
 * while the last sign-in's session file is waiting for a write that failed
 * (`sessionFileState`): every read of the stored account is then refused, so
 * no sign-in can match it. Synchronous; reads no session.
 */
export function lockedSignOutOnly(): boolean {
  return isSessionFileAwaitingWrite() === true;
}

/**
 * The stored account's e-mail, masked here in main so the full address never
 * reaches the window. null when there is no usable address: none, not an
 * address, or a `@unknown.local` placeholder.
 */
function maskedAccountEmail(stored: User | null): string | null {
  const email = stored?.email ?? "";
  if (!/^[^@]+@[^@]+$/.test(email) || email.endsWith("@unknown.local")) return null;
  return redactEmail(email);
}

/** How long `lock:get-state` waits for the stored account before answering without it. */
export const LOCK_ACCOUNT_READ_TIMEOUT_MS = 1_000;

/**
 * `lockedAccount()`, waiting at most `LOCK_ACCOUNT_READ_TIMEOUT_MS`; null after
 * that. The read waits behind every session.json write, so it can be slow. A
 * late result is ignored (`Promise.race` also handles a late rejection).
 */
async function lockedAccountBounded(): Promise<User | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      lockedAccount(),
      new Promise<null>((resolve) => {
        timer = setTimeout(() => resolve(null), LOCK_ACCOUNT_READ_TIMEOUT_MS);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * `lock:get-state`. The only account data is the stored account's masked
 * e-mail (`account.name`), and only while locked. `locked` and `signOutOnly`
 * are decided before the session read and do not depend on it.
 */
export async function lockStateForWindow(showAccount: boolean = LOCK_SCREEN_SHOWS_ACCOUNT): Promise<WindowLockView> {
  const locked = isWindowLocked();
  if (!locked) return { locked };
  const base: WindowLockView = lockedSignOutOnly() ? { locked, signOutOnly: true } : { locked };
  if (!showAccount) return base;
  const name = maskedAccountEmail(await lockedAccountBounded());
  return name ? { ...base, account: { name } } : base;
}
