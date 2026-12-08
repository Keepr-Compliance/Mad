/**
 * @jest-environment node
 */
/*
 * BACKLOG-4274 (L3p): saveSignInSession starts the portal revoke only AFTER a successful save,
 * with the token that was saved, without waiting for it, at the lock screen or not.
 *
 * Real: signInState, desktopSessionRevoke, portalUrl. Mocked: sessionService.saveSession,
 * supabaseService.getAuthSession, logService, Sentry, electron.net (fetch records its calls).
 * Harness and fixture shape from signInSaveKeepPrevious-4274 / signInSaveRetry-3322.
 */
const order: string[] = [];
const mockSave = jest.fn();
const mockLoad = jest.fn();
jest.mock("../sessionService", () => ({
  __esModule: true,
  default: { saveSession: (...a: unknown[]) => mockSave(...a), loadSession: (...a: unknown[]) => mockLoad(...a) },
}));
const mockAuth = jest.fn();
jest.mock("../supabaseService", () => ({ __esModule: true, default: { getAuthSession: (...a: unknown[]) => mockAuth(...a) } }));
jest.mock("../logService", () => ({ __esModule: true, default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() } }));
jest.mock("@sentry/electron/main", () => ({ captureMessage: jest.fn(), captureException: jest.fn() }));
const mockFetch = jest.fn();
jest.mock("electron", () => ({ net: { fetch: (...a: unknown[]) => mockFetch(...a), isOnline: () => true } }));

import * as st from "../signInState";

/** The session this Mac held before the sign-in; every other token source answers with it. */
const OLD_ACCESS = "old-session-access-token";
/** The session being saved now. */
const SAVED_ACCESS = "new-saved-access-token";
const RETRY_ACCESS = "retry-fresh-access-token";

const DATA = {
  user: { id: "u1", email: "a@example.test" }, sessionToken: "tok", provider: "google",
  subscription: { tier: "free", status: "trial", isActive: true, isTrial: true, trialEnded: false, trialDaysRemaining: 0 },
  expiresAt: 1, createdAt: 1, supabaseTokens: { access_token: SAVED_ACCESS, refresh_token: "r-new" },
} as never;

function bearers(): string[] {
  return mockFetch.mock.calls.map((c) => (c[1] as { headers: Record<string, string> }).headers.Authorization);
}

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  order.length = 0;
  delete process.env.BROKER_PORTAL_URL;
  st.markSignInSessionWritten();
  mockAuth.mockResolvedValue({ userId: "u1", accessToken: OLD_ACCESS, refreshToken: "r-old" });
  mockLoad.mockResolvedValue({ supabaseTokens: { access_token: OLD_ACCESS, refresh_token: "r-old" } });
  mockFetch.mockImplementation(async () => {
    order.push("revoke-request");
    return { status: 200, json: async () => ({ revoked: 1 }) };
  });
});
afterEach(() => {
  st.markSignInSessionWritten();
  jest.useRealTimers();
});

describe("N10 the revoke runs only after a successful save, with the saved token", () => {
  it("save returns true: one request, Bearer = the saved token (not the old one), after the write", async () => {
    mockSave.mockImplementation(async () => {
      order.push("write");
      return true;
    });
    await expect(st.saveSignInSession(DATA)).resolves.toBe(true);
    await jest.advanceTimersByTimeAsync(0);
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(bearers()).toEqual([`Bearer ${SAVED_ACCESS}`]);
    expect(bearers()[0]).not.toContain(OLD_ACCESS);
    expect(order).toEqual(["write", "revoke-request"]);
  });

  it("every write returns false: no request", async () => {
    mockSave.mockResolvedValue(false);
    mockAuth.mockResolvedValue({ userId: "u1", accessToken: RETRY_ACCESS, refreshToken: "r-retry" });
    const p = st.saveSignInSession(DATA);
    await jest.advanceTimersByTimeAsync(10_000);
    await expect(p).resolves.toBe(false);
    expect(mockSave).toHaveBeenCalledTimes(4);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("the write throws: no request", async () => {
    mockSave.mockRejectedValue(new Error("disk full"));
    await expect(st.saveSignInSession(DATA)).rejects.toThrow("disk full");
    await jest.advanceTimersByTimeAsync(10_000);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("saved on a retry: one request, Bearer = the token of the attempt that was saved", async () => {
    mockAuth.mockResolvedValue({ userId: "u1", accessToken: RETRY_ACCESS, refreshToken: "r-retry" });
    mockSave.mockResolvedValueOnce(false).mockImplementationOnce(async () => {
      order.push("write");
      return true;
    });
    const p = st.saveSignInSession(DATA);
    await jest.advanceTimersByTimeAsync(10_000);
    await expect(p).resolves.toBe(true);
    expect(mockSave).toHaveBeenCalledTimes(2);
    expect(mockSave.mock.calls[1][0].supabaseTokens.access_token).toBe(RETRY_ACCESS);
    expect(bearers()).toEqual([`Bearer ${RETRY_ACCESS}`]);
  });
});

describe("N11 the revoke never fails or delays the sign-in", () => {
  async function resolvesWithoutTimers(): Promise<boolean> {
    mockSave.mockResolvedValue(true);
    let result: boolean | undefined;
    void st.saveSignInSession(DATA).then((r) => {
      result = r;
    });
    // Microtasks only: no timer is advanced.
    for (let i = 0; i < 20 && result === undefined; i++) await Promise.resolve();
    return result === true;
  }

  it("a request that never answers", async () => {
    mockFetch.mockImplementation(() => new Promise(() => undefined));
    expect(await resolvesWithoutTimers()).toBe(true);
  });

  it("a rejected request", async () => {
    mockFetch.mockRejectedValue(new Error("offline"));
    expect(await resolvesWithoutTimers()).toBe(true);
  });

  it("a 500 answer", async () => {
    mockFetch.mockResolvedValue({ status: 500, json: async () => ({}) });
    expect(await resolvesWithoutTimers()).toBe(true);
  });

  it("control: a plain successful save resolves within the same microtask budget", async () => {
    mockFetch.mockResolvedValue({ status: 200, json: async () => ({ revoked: 0 }) });
    expect(await resolvesWithoutTimers()).toBe(true);
  });
});

describe("N12 the revoke runs for every sign-in, at the lock screen or not", () => {
  it.each([
    ["not locked (default options)", {}],
    ["locked (keepPreviousFileOnFailure)", { keepPreviousFileOnFailure: true }],
  ])("%s: one request with the saved token", async (_label, opts) => {
    mockSave.mockResolvedValue(true);
    await expect(st.saveSignInSession(DATA, opts)).resolves.toBe(true);
    await jest.advanceTimersByTimeAsync(0);
    expect(bearers()).toEqual([`Bearer ${SAVED_ACCESS}`]);
  });
});
