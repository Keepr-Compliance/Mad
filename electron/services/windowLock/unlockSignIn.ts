/**
 * BACKLOG-4274 (L3): a browser sign-in made while the window is locked.
 *
 * While the window is locked, a sign-in may only unlock it for the SAME
 * account whose session is stored on this computer. The checks below are
 * called from four places on the sign-in path:
 *   1. `handleDeepLinkCallback` (main.ts), before `noteSignIn` / `setSession`,
 *      with the account named in the incoming access token;
 *   2. the same function, before provisioning and `saveSignInSession`, with
 *      the account `setSession` verified;
 *   3. the same function, before `setPendingDeepLinkUser` (database closed);
 *   4. `system:initialize-secure-storage` (systemHandlers.ts), before a
 *      pending deep-link user is provisioned.
 * When the window is not locked every check answers "go on" and the sign-in
 * path runs exactly as before.
 *
 * The lock ends (`clearWindowLock`) only here: after a same-account sign-in
 * whose session file was saved, and after the lock screen's sign-out removed
 * the stored session.
 *
 * The locked account is read with `peekSession` (no delete, no rewrite):
 * `loadSession` deletes a file past its expiry time.
 */
import type { User } from "../../types/models";
import { isSameAccount } from "../accountIdentity";
import sessionService from "../sessionService";
import supabaseService from "../supabaseService";
import logService from "../logService";
import { getMainWindow } from "../../windowRegistry";
import { clearWindowLock, isWindowLocked } from "./lockState";
import { resetIpcLockRefusalLog } from "./ipcLockGate";
import { resetDroppedPushLog } from "./mainWindowGuards";
import { LOCKED_SIGN_IN_ERROR_CODES } from "../../types/ipc/window-api-lock";
import { signOutLocalSession } from "../../handlers/sessionSignOut";

/** Whether the lock screen names whose Keepr it is. Owner decision F-L8; default: not shown. */
export const LOCK_SCREEN_SHOWS_ACCOUNT = false;

export type UnlockRefusal = "other_account" | "account_unknown" | "database_closed";

export interface IncomingAccount {
  id: string;
  email?: string | null;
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

function sameAccount(stored: User, incoming: IncomingAccount): boolean {
  if (stored.id && stored.id === incoming.id) return true;
  return isSameAccount(stored, { id: incoming.id, email: incoming.email ?? null });
}

/**
 * The account an access token names (`sub`, `email`), read WITHOUT verifying
 * the token. Used only to refuse: a pass is followed by `setSession`, which
 * verifies, and by check 2 on the verified account.
 */
export function accountFromAccessToken(token: string | null | undefined): IncomingAccount | null {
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

/**
 * null = go on. While NOT locked: always null. While locked: null only for
 * the locked account (and, when `databaseOpen` is false, never: an unlock
 * needs the open database, which the locked start opens before the lock
 * screen shows).
 */
export async function refuseUnlockFor(
  incoming: IncomingAccount | null,
  opts: { databaseOpen?: boolean } = {},
): Promise<UnlockRefusal | null> {
  if (!isWindowLocked()) return null;
  const stored = await lockedAccount();
  if (!stored) return "account_unknown";
  if (!incoming || !sameAccount(stored, incoming)) return "other_account";
  if (opts.databaseOpen === false) return "database_closed";
  return null;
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

/** The callback format that carries tokens in the URL is refused while the window is locked (claim code only). */
export function refusesLegacyCallback(): boolean {
  return isWindowLocked();
}

export interface SdkSnapshot {
  accessToken: string;
  refreshToken: string;
}

/** While locked: the cloud session main holds now, so a refused sign-in can put it back. null when not locked. */
export async function snapshotLockedSdkSession(): Promise<SdkSnapshot | null> {
  if (!isWindowLocked()) return null;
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
    await supabaseService.getClient().auth.setSession({
      access_token: tokens.accessToken,
      refresh_token: tokens.refreshToken,
    });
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
 * The end of a sign-in made while locked. `saved` is `saveSignInSession`'s
 * answer: only `true` ends the lock. Anything else leaves the window locked
 * and the stored session as it was, and tells the lock screen.
 */
export function finishLockedSignIn(
  saved: boolean,
  send: (channel: string, payload: unknown) => void,
  deps: UnlockDeps = defaultDeps,
): void {
  if (saved && isWindowLocked()) {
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

/** `lock:get-state`. No account data unless LOCK_SCREEN_SHOWS_ACCOUNT. */
export async function lockStateForWindow(
  showAccount: boolean = LOCK_SCREEN_SHOWS_ACCOUNT,
): Promise<{ locked: boolean; account?: { name: string } }> {
  const locked = isWindowLocked();
  if (!locked || !showAccount) return { locked };
  const stored = await lockedAccount();
  const name = stored?.display_name || stored?.email || "";
  return name ? { locked, account: { name } } : { locked };
}
