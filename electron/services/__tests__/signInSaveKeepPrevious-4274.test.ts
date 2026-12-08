/**
 * @jest-environment node
 */
/*
 * BACKLOG-4274 (L3): saveSignInSession's keepPreviousFileOnFailure option, used
 * by a sign-in at the lock screen (same account as the stored file).
 *
 * K1 a failed save (every attempt false) leaves session.json readable: the
 *    awaiting-write flag is never set.
 * K2 a save that throws: same.
 * K3 control (today's behaviour, option absent): the first failure sets the flag.
 * K4 a successful save is unchanged by the option.
 * Harness and fixture copied from signInSaveRetry-3322.test.ts.
 */
const mockSave = jest.fn();
jest.mock("../sessionService", () => ({ __esModule: true, default: { saveSession: (...a: unknown[]) => mockSave(...a) } }));
const mockAuth = jest.fn();
jest.mock("../supabaseService", () => ({ __esModule: true, default: { getAuthSession: (...a: unknown[]) => mockAuth(...a) } }));
jest.mock("../logService", () => ({ __esModule: true, default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() } }));
jest.mock("@sentry/electron/main", () => ({ captureMessage: jest.fn(), captureException: jest.fn() }));

import * as st from "../signInState";

// Shape transcribed from main.ts saveSignInSession call (as in signInSaveRetry-3322).
const DATA = {
  user: { id: "u1", email: "a@example.test" }, sessionToken: "tok", provider: "google",
  subscription: { tier: "free", status: "trial", isActive: true, isTrial: true, trialEnded: false, trialDaysRemaining: 0 },
  expiresAt: 1, createdAt: 1, supabaseTokens: { access_token: "a0", refresh_token: "r0" },
} as never;
const tokens = { userId: "u1", accessToken: "a1", refreshToken: "r1" };

/** Record the flag the moment each write attempt starts, and after it. */
const seen: boolean[] = [];
beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  seen.length = 0;
  st.markSignInSessionWritten();
  mockAuth.mockResolvedValue(tokens);
});
afterEach(() => {
  st.markSignInSessionWritten();
  jest.useRealTimers();
});

it("K1 every write fails with the option: false, and the stored file stays readable throughout", async () => {
  mockSave.mockImplementation(async () => {
    seen.push(st.isSignInAwaitingSessionWrite());
    return false;
  });
  const p = st.saveSignInSession(DATA, { keepPreviousFileOnFailure: true });
  await jest.advanceTimersByTimeAsync(10_000);
  await expect(p).resolves.toBe(false);
  expect(mockSave).toHaveBeenCalledTimes(4);
  expect(seen).toEqual([false, false, false, false]);
  expect(st.isSignInAwaitingSessionWrite()).toBe(false);
});

it("K2 a write that throws with the option: rejects, the stored file stays readable", async () => {
  mockSave.mockRejectedValue(new Error("disk full"));
  await expect(st.saveSignInSession(DATA, { keepPreviousFileOnFailure: true })).rejects.toThrow("disk full");
  expect(st.isSignInAwaitingSessionWrite()).toBe(false);
});

it("K3 control: without the option the first failure makes the file unreadable (today)", async () => {
  mockSave.mockResolvedValue(false);
  const p = st.saveSignInSession(DATA);
  await jest.advanceTimersByTimeAsync(10_000);
  await expect(p).resolves.toBe(false);
  expect(st.isSignInAwaitingSessionWrite()).toBe(true);
});

it("K4 a successful save with the option: true, flag clear", async () => {
  mockSave.mockResolvedValue(true);
  await expect(st.saveSignInSession(DATA, { keepPreviousFileOnFailure: true })).resolves.toBe(true);
  expect(st.isSignInAwaitingSessionWrite()).toBe(false);
});
