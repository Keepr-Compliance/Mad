/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3b): the window locked while the awaiting-write flag is set.
 *
 * The state (senior review of PR 3700, "Check 4 and the awaiting-write flag"):
 * a NORMAL sign-in whose session save failed every retry leaves the flag set
 * until a later good save or a restart. If the lock is then set, no sign-in
 * can unlock (the stored account reads as unreadable) and sign-out works.
 *
 * E1  the state is produced by the real `saveSignInSession` (every write
 *     false, no keepPrevious option = a normal sign-in), then the lock is set;
 * E2  `lock:get-state` answers `signOutOnly: true` (only while locked, only
 *     while the flag is set; reads no session);
 * E3  `reportWindowLockEntry()` reports it at warn and to Sentry — the state
 *     cannot be entered silently; nothing is reported in the ordinary case;
 * E4  every sign-in is refused in that state (account_unknown), the same
 *     account included;
 * E5  a later good save clears the flag: the lock screen offers sign-in again.
 *
 * `peekSession` is mocked with the real rule it applies first
 * (sessionService.ts `peekSession`: `if (isSessionFileAwaitingWrite()) return
 * { status: "unreadable" }`), then the stored session.
 */
import { isSessionFileAwaitingWrite } from "../../sessionFileState";

const mockSave = jest.fn();
const STORED_A = { id: "supabase-a", email: "a@example.com", oauth_id: "supabase-a" };
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    saveSession: (...a: unknown[]) => mockSave(...a),
    peekSession: jest.fn(async () =>
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      require("../../sessionFileState").isSessionFileAwaitingWrite()
        ? { status: "unreadable" }
        : { status: "ok", session: { user: STORED_A, sessionToken: "t" } },
    ),
    clearSession: jest.fn(),
  },
}));
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: { getAuthSession: jest.fn(async () => ({ userId: "supabase-a", accessToken: "a1", refreshToken: "r1" })) },
}));
const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../../logService", () => ({ __esModule: true, default: mockLog }));
const mockCapture = jest.fn();
jest.mock("@sentry/electron/main", () => ({ captureMessage: (...a: unknown[]) => mockCapture(...a), captureException: jest.fn() }));
jest.mock("../../../windowRegistry", () => ({ getMainWindow: () => null }));
jest.mock("../../../handlers/sessionSignOut", () => ({ signOutLocalSession: jest.fn() }));

import * as st from "../../signInState";
import { setWindowLocked } from "../lockState";
import { lockStateForWindow, lockedSignOutOnly } from "../unlockSignIn";
import { reportWindowLockEntry } from "../lockEntry";
import { beginSignInCallback, refuseLockedSignIn } from "../signInCallbackLock";

// Shape transcribed from main.ts saveSignInSession call (as in signInSaveRetry-3322).
const DATA = {
  user: { id: "supabase-a", email: "a@example.com" }, sessionToken: "tok", provider: "google",
  subscription: { tier: "free", status: "trial", isActive: true, isTrial: true, trialEnded: false, trialDaysRemaining: 0 },
  expiresAt: 1, createdAt: 1, supabaseTokens: { access_token: "a0", refresh_token: "r0" },
} as never;

/** `lock:get-state` for a locked window whose stored account is STORED_A. */
const LOCKED_ON_A = { locked: true, account: { name: "a***@example.com" } };

/** A normal (unlocked) sign-in whose save fails every retry: the flag stays set. */
async function failedNormalSignInSave(): Promise<void> {
  mockSave.mockResolvedValue(false);
  const p = st.saveSignInSession(DATA);
  await jest.advanceTimersByTimeAsync(10_000);
  await expect(p).resolves.toBe(false);
}

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  st.markSignInSessionWritten();
  setWindowLocked(false);
});
afterEach(() => {
  st.markSignInSessionWritten();
  setWindowLocked(false);
  jest.useRealTimers();
});

it("E1 the state: a normal sign-in's failed save leaves the flag set, then the window locks", async () => {
  await failedNormalSignInSave();
  expect(isSessionFileAwaitingWrite()).toBe(true);
  setWindowLocked(true);
  expect(lockedSignOutOnly()).toBe(true);
});

it("E2 lock:get-state answers signOutOnly only while locked and only while the flag is set", async () => {
  expect(await lockStateForWindow()).toEqual({ locked: false });
  setWindowLocked(true);
  expect(await lockStateForWindow()).toEqual(LOCKED_ON_A);
  setWindowLocked(false);
  await failedNormalSignInSave();
  expect(await lockStateForWindow()).toEqual({ locked: false }); // never shown to an unlocked window
  setWindowLocked(true);
  expect(await lockStateForWindow()).toEqual({ locked: true, signOutOnly: true });
});

it("E3 entering the state is reported (warn + Sentry); the ordinary lock reports nothing", async () => {
  setWindowLocked(true);
  expect(reportWindowLockEntry()).toEqual({ signOutOnly: false, signInCallbacksInFlight: 0 });
  expect(mockLog.warn).not.toHaveBeenCalled();
  expect(mockCapture).not.toHaveBeenCalled();

  setWindowLocked(false);
  await failedNormalSignInSave();
  mockLog.warn.mockClear();
  mockCapture.mockClear();
  setWindowLocked(true);
  expect(reportWindowLockEntry()).toEqual({ signOutOnly: true, signInCallbacksInFlight: 0 });
  expect(mockLog.warn).toHaveBeenCalledWith(expect.stringContaining("sign-out only"), "WindowLock");
  expect(mockCapture).toHaveBeenCalledWith("Window locked with sign-out only", expect.objectContaining({ level: "warning" }));
});

it("E3 a sign-in callback in flight at lock time is reported", () => {
  const lock = beginSignInCallback();
  setWindowLocked(true);
  expect(reportWindowLockEntry().signInCallbacksInFlight).toBe(1);
  expect(mockLog.info).toHaveBeenCalledWith(expect.stringContaining("sign-in callback"), "WindowLock", { inFlight: 1 });
  lock.end();
});

it("E4 in that state every sign-in is refused, the locked account included", async () => {
  await failedNormalSignInSave();
  setWindowLocked(true);
  expect(await refuseLockedSignIn(true, { id: "supabase-a" })).toBe("account_unknown");
  expect(await refuseLockedSignIn(true, { id: "supabase-b" })).toBe("account_unknown");
});

it("E5 a later good save clears the flag: sign-in is offered again", async () => {
  await failedNormalSignInSave();
  setWindowLocked(true);
  expect(await lockStateForWindow()).toEqual({ locked: true, signOutOnly: true });
  mockSave.mockResolvedValue(true);
  await expect(st.saveSignInSession(DATA)).resolves.toBe(true);
  expect(await lockStateForWindow()).toEqual(LOCKED_ON_A);
  expect(await refuseLockedSignIn(true, { id: "supabase-a" })).toBeNull();
});
