/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3): the sign-in checks used while the window is locked, the
 * end of a sign-in at the lock screen, the lock screen's sign-out, and
 * `lock:get-state`.
 *
 * Fixture provenance: the stored session is the `SessionData` shape main.ts
 * writes through saveSignInSession (`user` = the local users_local row with
 * `id`, `email`, `oauth_id`; `sessionToken`; `supabaseTokens`), as read by
 * `sessionService.peekSession()` (`{ status: "ok", session }` / `none` /
 * `unreadable`, sessionService.ts). A pre-1507G file keeps a local id that
 * differs from the Supabase id; the same-email rule covers it
 * (accountIdentity.ts, as the token write-back uses it).
 */
const mockPeek = jest.fn();
const mockClearSession = jest.fn();
const mockGetAuthSession = jest.fn();
const mockSetSession = jest.fn();
const mockSignOutLocal = jest.fn();

jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: (...a: unknown[]) => mockPeek(...a),
    clearSession: (...a: unknown[]) => mockClearSession(...a),
  },
}));
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: {
    getAuthSession: (...a: unknown[]) => mockGetAuthSession(...a),
    getClient: () => ({ auth: { setSession: (...a: unknown[]) => mockSetSession(...a) } }),
  },
}));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../../../windowRegistry", () => ({ getMainWindow: () => null }));
jest.mock("../../../handlers/sessionSignOut", () => ({
  signOutLocalSession: (...a: unknown[]) => mockSignOutLocal(...a),
}));

import {
  accountFromAccessToken,
  finishLockedSignIn,
  lockStateForWindow,
  lockedSignInError,
  refuseUnlockFor,
  refusesLegacyCallback,
  restoreLockedSdkSession,
  signOutFromLockScreen,
  snapshotLockedSdkSession,
  LOCK_SCREEN_SHOWS_ACCOUNT,
} from "../unlockSignIn";
import { isWindowLocked, setWindowLocked } from "../lockState";
import * as gate from "../ipcLockGate";
import * as guards from "../mainWindowGuards";

const USER_A = { id: "local-a", email: "a@example.com", oauth_id: "oauth-a", display_name: "Person A" };
const SESSION_A = {
  user: USER_A,
  sessionToken: "session-token-a",
  provider: "google",
  expiresAt: Date.now() + 1000,
  createdAt: Date.now(),
  supabaseTokens: { access_token: "stored-at-a", refresh_token: "stored-rt-a" },
};

function jwt(payload: Record<string, unknown>): string {
  const b64 = (o: unknown) => Buffer.from(JSON.stringify(o)).toString("base64url");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
}

beforeEach(() => {
  jest.clearAllMocks();
  setWindowLocked(false);
  mockPeek.mockResolvedValue({ status: "ok", session: SESSION_A });
  mockClearSession.mockResolvedValue(true);
  mockSetSession.mockResolvedValue({ data: {}, error: null });
  mockSignOutLocal.mockResolvedValue(undefined);
});

afterAll(() => setWindowLocked(false));

describe("refuseUnlockFor", () => {
  it("not locked: always goes on, and never reads the stored session", async () => {
    expect(await refuseUnlockFor({ id: "someone-else", email: "b@example.com" })).toBeNull();
    expect(await refuseUnlockFor(null)).toBeNull();
    expect(await refuseUnlockFor({ id: "x" }, { databaseOpen: false })).toBeNull();
    expect(mockPeek).not.toHaveBeenCalled();
  });

  it("locked: the locked account goes on (same id, or same email under a legacy local id)", async () => {
    setWindowLocked(true);
    expect(await refuseUnlockFor({ id: "local-a" })).toBeNull();
    expect(await refuseUnlockFor({ id: "supabase-a", email: " A@Example.com " })).toBeNull();
  });

  it("locked: any other account is refused", async () => {
    setWindowLocked(true);
    expect(await refuseUnlockFor({ id: "supabase-b", email: "b@example.com" })).toBe("other_account");
    expect(await refuseUnlockFor({ id: "supabase-b", email: null })).toBe("other_account");
    expect(await refuseUnlockFor(null)).toBe("other_account");
  });

  it("locked: an unreadable or missing stored session refuses every account", async () => {
    setWindowLocked(true);
    mockPeek.mockResolvedValueOnce({ status: "unreadable" });
    expect(await refuseUnlockFor({ id: "local-a", email: "a@example.com" })).toBe("account_unknown");
    mockPeek.mockResolvedValueOnce({ status: "none" });
    expect(await refuseUnlockFor({ id: "local-a", email: "a@example.com" })).toBe("account_unknown");
    mockPeek.mockRejectedValueOnce(new Error("read failed"));
    expect(await refuseUnlockFor({ id: "local-a", email: "a@example.com" })).toBe("account_unknown");
  });

  it("locked with the database closed: refused, other account first", async () => {
    setWindowLocked(true);
    expect(await refuseUnlockFor({ id: "local-a" }, { databaseOpen: false })).toBe("database_closed");
    expect(await refuseUnlockFor({ id: "b", email: "b@example.com" }, { databaseOpen: false })).toBe("other_account");
  });
});

describe("accountFromAccessToken", () => {
  it("reads sub and email from the payload", () => {
    expect(accountFromAccessToken(jwt({ sub: "supabase-a", email: "a@example.com" }))).toEqual({
      id: "supabase-a",
      email: "a@example.com",
    });
    expect(accountFromAccessToken(jwt({ sub: "supabase-a" }))).toEqual({ id: "supabase-a", email: null });
  });

  it("anything else is no account (which a locked window refuses)", () => {
    for (const bad of ["", "junk", "a.b.c", jwt({ email: "a@example.com" }), jwt({ sub: "" }), null, undefined]) {
      expect(accountFromAccessToken(bad as string)).toBeNull();
    }
  });
});

describe("error payloads and the legacy format", () => {
  it("codes", () => {
    expect(lockedSignInError("other_account").code).toBe("LOCKED_OTHER_ACCOUNT");
    for (const r of ["account_unknown", "database_closed", "not_finished", "legacy_format"] as const) {
      expect(lockedSignInError(r).code).toBe("LOCKED_UNLOCK_FAILED");
    }
  });

  it("the legacy callback is refused only while locked", () => {
    expect(refusesLegacyCallback()).toBe(false);
    setWindowLocked(true);
    expect(refusesLegacyCallback()).toBe(true);
  });
});

describe("finishLockedSignIn", () => {
  it("a saved sign-in clears the lock, resets the refusal logs, then reloads the window", () => {
    setWindowLocked(true);
    const resetGate = jest.spyOn(gate, "resetIpcLockRefusalLog");
    const resetPush = jest.spyOn(guards, "resetDroppedPushLog");
    const lockedWhenReloaded: boolean[] = [];
    const send = jest.fn();
    finishLockedSignIn(true, send, { reloadWindow: () => lockedWhenReloaded.push(isWindowLocked()) });
    expect(isWindowLocked()).toBe(false);
    expect(lockedWhenReloaded).toEqual([false]);
    expect(resetGate).toHaveBeenCalledTimes(1);
    expect(resetPush).toHaveBeenCalledTimes(1);
    expect(send).not.toHaveBeenCalled();
  });

  it("a sign-in that was not saved leaves the window locked and the stored session alone", () => {
    setWindowLocked(true);
    const reload = jest.fn();
    const send = jest.fn();
    finishLockedSignIn(false, send, { reloadWindow: reload });
    expect(isWindowLocked()).toBe(true);
    expect(reload).not.toHaveBeenCalled();
    expect(send).toHaveBeenCalledWith("auth:deep-link-error", expect.objectContaining({ code: "LOCKED_UNLOCK_FAILED" }));
    expect(mockClearSession).not.toHaveBeenCalled();
    expect(mockSignOutLocal).not.toHaveBeenCalled();
    expect(mockSetSession).not.toHaveBeenCalled();
  });
});

describe("snapshot and restore of the locked account's cloud session", () => {
  it("snapshot only while locked", async () => {
    mockGetAuthSession.mockResolvedValue({ userId: "supabase-a", accessToken: "live-at", refreshToken: "live-rt" });
    expect(await snapshotLockedSdkSession()).toBeNull();
    setWindowLocked(true);
    expect(await snapshotLockedSdkSession()).toEqual({ accessToken: "live-at", refreshToken: "live-rt" });
  });

  it("restore puts the snapshot back; without one, the stored tokens", async () => {
    await restoreLockedSdkSession({ accessToken: "live-at", refreshToken: "live-rt" });
    expect(mockSetSession).toHaveBeenLastCalledWith({ access_token: "live-at", refresh_token: "live-rt" });
    await restoreLockedSdkSession(null);
    expect(mockSetSession).toHaveBeenLastCalledWith({ access_token: "stored-at-a", refresh_token: "stored-rt-a" });
    expect(mockClearSession).not.toHaveBeenCalled();
  });
});

describe("signOutFromLockScreen (lock:sign-out)", () => {
  it("not locked: does nothing", async () => {
    expect(await signOutFromLockScreen({ reloadWindow: jest.fn() })).toEqual({ success: false });
    expect(mockSignOutLocal).not.toHaveBeenCalled();
  });

  it("signs out the stored session with the Sign out steps, then clears the lock and reloads", async () => {
    setWindowLocked(true);
    mockPeek.mockResolvedValueOnce({ status: "ok", session: SESSION_A }).mockResolvedValueOnce({ status: "none" });
    const reload = jest.fn();
    expect(await signOutFromLockScreen({ reloadWindow: reload })).toEqual({ success: true });
    expect(mockSignOutLocal).toHaveBeenCalledWith({ token: "session-token-a", userId: "local-a", reason: "user" });
    expect(isWindowLocked()).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("a failed sign-out step (database closed) still removes the stored session, then unlocks", async () => {
    setWindowLocked(true);
    mockSignOutLocal.mockRejectedValueOnce(new Error("Database is not initialized"));
    mockPeek.mockResolvedValueOnce({ status: "ok", session: SESSION_A }).mockResolvedValueOnce({ status: "none" });
    const reload = jest.fn();
    expect(await signOutFromLockScreen({ reloadWindow: reload })).toEqual({ success: true });
    expect(mockClearSession).toHaveBeenCalledTimes(1);
    expect(isWindowLocked()).toBe(false);
  });

  it("if a stored session is still readable afterwards, the window stays locked", async () => {
    setWindowLocked(true);
    const reload = jest.fn();
    expect(await signOutFromLockScreen({ reloadWindow: reload })).toEqual({ success: false });
    expect(isWindowLocked()).toBe(true);
    expect(reload).not.toHaveBeenCalled();
  });
});

describe("lockStateForWindow (lock:get-state)", () => {
  it("the account is not shown by default (one constant)", () => {
    expect(LOCK_SCREEN_SHOWS_ACCOUNT).toBe(false);
  });

  it("returns only the lock flag, and reads no session, unless the constant is on", async () => {
    expect(await lockStateForWindow()).toEqual({ locked: false });
    setWindowLocked(true);
    expect(await lockStateForWindow()).toEqual({ locked: true });
    expect(mockPeek).not.toHaveBeenCalled();
  });

  it("with the constant on: the display name, only while locked", async () => {
    expect(await lockStateForWindow(true)).toEqual({ locked: false });
    setWindowLocked(true);
    expect(await lockStateForWindow(true)).toEqual({ locked: true, account: { name: "Person A" } });
  });
});
