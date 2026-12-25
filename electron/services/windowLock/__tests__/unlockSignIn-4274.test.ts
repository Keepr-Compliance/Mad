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
 * `unreadable`, sessionService.ts).
 *
 * BACKLOG-4274 (L3b): the account checks and the legacy-format refusal moved
 * to `signInCallbackLock.ts`; their tests are in `signInCallbackLock-4274`.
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
  restoreLockedSdkSession,
  signOutFromLockScreen,
  snapshotLockedSdkSession,
  LOCK_SCREEN_SHOWS_ACCOUNT,
  LOCK_ACCOUNT_READ_TIMEOUT_MS,
} from "../unlockSignIn";
import { setSessionFileAwaitingWrite } from "../../sessionFileState";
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
  it("snapshot: the cloud session main holds (called only by a callback that began locked)", async () => {
    mockGetAuthSession.mockResolvedValue({ userId: "supabase-a", accessToken: "live-at", refreshToken: "live-rt" });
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
  /** What the window receives: the whole IPC answer, not the rendered text. */
  async function lockedPayload(user: Record<string, unknown>) {
    mockPeek.mockResolvedValue({ status: "ok", session: { ...SESSION_A, user } });
    setWindowLocked(true);
    return lockStateForWindow();
  }

  it("the locked account is shown (one constant)", () => {
    expect(LOCK_SCREEN_SHOWS_ACCOUNT).toBe(true);
  });

  it("not locked: the lock flag only, and no session read", async () => {
    expect(await lockStateForWindow()).toEqual({ locked: false });
    expect(mockPeek).not.toHaveBeenCalled();
  });

  it("with the account off: the lock flag only, and no session read", async () => {
    setWindowLocked(true);
    expect(await lockStateForWindow(false)).toEqual({ locked: true });
    expect(mockPeek).not.toHaveBeenCalled();
  });

  it("names the STORED account, never the one signing in or held by the cloud client", async () => {
    mockGetAuthSession.mockResolvedValue({
      userId: "supabase-b",
      userEmail: "b@example.com",
      email: "b@example.com",
      accessToken: jwt({ sub: "supabase-b", email: "b@example.com" }),
      refreshToken: "rt-b",
    });
    const payload = await lockedPayload(USER_A);
    expect(payload).toEqual({ locked: true, account: { name: "a***@example.com" } });
    expect(JSON.stringify(payload)).not.toContain("b@example.com");
    expect(JSON.stringify(payload)).not.toContain("b***");
  });

  it("the answer holds no full address and no display name", async () => {
    const user = { ...USER_A, email: "person.a@example.com", display_name: "Display Name A" };
    const json = JSON.stringify(await lockedPayload(user));
    expect(json).toContain("p***@example.com");
    expect(json).not.toContain("person.a");
    expect(json).not.toContain("Display Name A");
  });

  it.each([
    ["the placeholder form", "local-a@unknown.local"],
    ["the suffixed placeholder form", "local-a.0000@unknown.local"],
    ["no e-mail", ""],
    ["not an address", "person-a"],
  ])("no usable e-mail (%s): no account, and no display name in its place", async (_label, email) => {
    expect(await lockedPayload({ ...USER_A, email })).toEqual({ locked: true });
  });

  it.each(["none", "unreadable"])("stored session %s: no account", async (status) => {
    mockPeek.mockResolvedValue({ status });
    setWindowLocked(true);
    expect(await lockStateForWindow()).toEqual({ locked: true });
  });

  it("a session read that rejects: still locked, no account", async () => {
    mockPeek.mockRejectedValue(new Error("read failed"));
    setWindowLocked(true);
    await expect(lockStateForWindow()).resolves.toEqual({ locked: true });
  });

  it("a session read that throws synchronously: still locked, no account", async () => {
    mockPeek.mockImplementation(() => {
      throw new Error("read threw");
    });
    setWindowLocked(true);
    await expect(lockStateForWindow()).resolves.toEqual({ locked: true });
  });
});

describe("lockStateForWindow: the bound on the session read", () => {
  const PENDING = "no answer yet";
  const ACCOUNT = { name: "a***@example.com" };

  beforeEach(() => jest.useFakeTimers());
  afterEach(() => {
    setSessionFileAwaitingWrite(false);
    jest.useRealTimers();
  });

  /** A locked get-state call whose session read is settled by the test. */
  function ask() {
    let settle!: { resolve: (v: unknown) => void; reject: (e: Error) => void };
    mockPeek.mockReturnValue(new Promise((resolve, reject) => (settle = { resolve, reject })));
    setWindowLocked(true);
    const seen: { answer: unknown; answers: number } = { answer: PENDING, answers: 0 };
    void lockStateForWindow().then((answer) => {
      seen.answer = answer;
      seen.answers += 1;
    });
    return { seen, settle };
  }

  it("a read that never settles: answers at the bound, locked, no account", async () => {
    const { seen } = ask();
    await jest.advanceTimersByTimeAsync(LOCK_ACCOUNT_READ_TIMEOUT_MS - 1);
    expect(seen.answer).toBe(PENDING);
    await jest.advanceTimersByTimeAsync(1);
    expect(seen.answer).toEqual({ locked: true });
    expect(LOCK_ACCOUNT_READ_TIMEOUT_MS).toBe(1000);
  });

  it("the bounded answer keeps signOutOnly", async () => {
    setSessionFileAwaitingWrite(true);
    const { seen } = ask();
    await jest.advanceTimersByTimeAsync(LOCK_ACCOUNT_READ_TIMEOUT_MS);
    expect(seen.answer).toEqual({ locked: true, signOutOnly: true });
  });

  it.each(["resolves", "rejects"])("a read that %s after the bound is ignored", async (how) => {
    const { seen, settle } = ask();
    await jest.advanceTimersByTimeAsync(LOCK_ACCOUNT_READ_TIMEOUT_MS);
    if (how === "resolves") settle.resolve({ status: "ok", session: SESSION_A });
    else settle.reject(new Error("late failure"));
    await jest.advanceTimersByTimeAsync(5_000);
    expect(seen).toEqual({ answer: { locked: true }, answers: 1 });
    expect(jest.getTimerCount()).toBe(0);
  });

  it("a fast read: the account is named at once and no timer is left", async () => {
    const { seen, settle } = ask();
    settle.resolve({ status: "ok", session: SESSION_A });
    await jest.advanceTimersByTimeAsync(0);
    expect(seen.answer).toEqual({ locked: true, account: ACCOUNT });
    expect(jest.getTimerCount()).toBe(0);
  });
});
