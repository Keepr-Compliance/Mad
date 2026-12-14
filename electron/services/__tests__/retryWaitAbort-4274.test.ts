/**
 * BACKLOG-4274 — a wait between retries ends as soon as the run's signal
 * aborts, and is never shortened while it is live.
 *
 * - `withRetry` (`utils/apiRateLimit.ts`): the rate-limit (`Retry-After`) wait
 *   and the backoff wait between provider request attempts.
 * - `retryOnNetwork` (`networkResilience.ts`): the wait between attempts of a
 *   whole provider block after a network error.
 *
 * With no signal both behave exactly as before. The provider-level halves drive
 * the REAL `outlookFetchService.searchEmails` (axios mocked) and
 * `gmailFetchService.searchEmails` (googleapis mocked), with error shapes
 * transcribed from what `isRateLimitError` / `extractRetryAfter` read: a 429
 * `response.status` and a `retry-after` header in seconds.
 */
import { withRetry, waitUnlessAborted } from "../../utils/apiRateLimit";
import { retryOnNetwork, DEFAULT_NETWORK_RETRY_CONFIG } from "../networkResilience";
import outlookFetchService from "../outlookFetchService";
import gmailFetchService from "../gmailFetchService";
import databaseService from "../databaseService";
import axios from "axios";
import { google } from "googleapis";
import type { OAuthToken } from "../../types/models";

jest.mock("../databaseService");
jest.mock("../microsoftAuthService");
jest.mock("axios");
jest.mock("googleapis");
jest.mock("google-auth-library");
jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureException: jest.fn(),
  captureMessage: jest.fn(),
}));
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
// The request throttlers are not under test; the retry waits are.
jest.mock("../../utils/apiRateLimit", () => {
  const actual = jest.requireActual("../../utils/apiRateLimit");
  return {
    ...actual,
    apiThrottlers: {
      microsoftGraph: { throttle: () => Promise.resolve() },
      gmail: { throttle: () => Promise.resolve() },
    },
  };
});

const mockAxios = axios as unknown as jest.Mock;
const mockDatabaseService = databaseService as jest.Mocked<typeof databaseService>;

/** A 429 as axios and gaxios expose it (`response.status`, `retry-after` in seconds). */
function rateLimited(seconds: number): Error {
  return Object.assign(new Error("Request failed with status code 429"), {
    response: { status: 429, headers: { "retry-after": String(seconds) } },
  });
}
/** A Node socket reset, as `isNetworkError` and `isRetryableError` read it. */
function socketReset(): Error {
  return Object.assign(new Error("socket hang up"), { code: "ECONNRESET" });
}

/** Let promise continuations run without moving the fake clock. */
async function settle(): Promise<void> {
  for (let i = 0; i < 10; i++) await Promise.resolve();
}

function track<T>(p: Promise<T>) {
  const state: { done: boolean; value?: T; error?: unknown } = { done: false };
  p.then(
    (value) => Object.assign(state, { done: true, value }),
    (error) => Object.assign(state, { done: true, error }),
  );
  return state;
}

beforeEach(() => {
  jest.useFakeTimers();
});
afterEach(() => {
  jest.useRealTimers();
});

describe("withRetry: the wait before the next attempt", () => {
  it("an abort 1 s into a 60 s Retry-After wait ends it at that tick, with a cancel and no second attempt", async () => {
    const fn = jest.fn().mockRejectedValue(rateLimited(60));
    const ctl = new AbortController();
    const s = track(withRetry(fn, { signal: ctl.signal, context: "T" }));
    await settle();
    jest.advanceTimersByTime(1000);
    expect(s.done).toBe(false);
    ctl.abort();
    await settle();
    expect(s.done).toBe(true);
    expect(s.error).toMatchObject({ name: "FetchCancelledError" });
    expect(fn).toHaveBeenCalledTimes(1);
    expect(jest.getTimerCount()).toBe(0);
  });

  for (const withSignal of [false, true] as const) {
    it(`a 120 s Retry-After is waited in full (${withSignal ? "a live signal" : "no signal"}): no attempt before 120 s, one at 120 s`, async () => {
      const fn = jest.fn().mockRejectedValueOnce(rateLimited(120)).mockResolvedValueOnce("ok");
      const s = track(withRetry(fn, withSignal ? { signal: new AbortController().signal } : {}));
      await settle();
      jest.advanceTimersByTime(119_999);
      await settle();
      expect(fn).toHaveBeenCalledTimes(1);
      jest.advanceTimersByTime(1);
      await settle();
      expect(fn).toHaveBeenCalledTimes(2);
      expect(s.value).toBe("ok");
    });
  }

  it("a signal already aborted when the wait starts: no wait, no second attempt", async () => {
    const ctl = new AbortController();
    const fn = jest.fn().mockImplementation(async () => {
      ctl.abort();
      throw rateLimited(60);
    });
    const s = track(withRetry(fn, { signal: ctl.signal }));
    await settle();
    expect(s.error).toMatchObject({ name: "FetchCancelledError" });
    expect(fn).toHaveBeenCalledTimes(1);
    expect(jest.getTimerCount()).toBe(0);
  });

  for (const order of ["the abort is queued first", "the wait's timer is queued first"] as const) {
    it(`an abort landing exactly at the end of the wait (${order}): no second attempt`, async () => {
      const ctl = new AbortController();
      const fn = jest.fn().mockRejectedValue(rateLimited(60));
      if (order === "the abort is queued first") setTimeout(() => ctl.abort(), 60_000);
      const s = track(withRetry(fn, { signal: ctl.signal }));
      await settle();
      if (order === "the wait's timer is queued first") setTimeout(() => ctl.abort(), 60_000);
      jest.advanceTimersByTime(60_000);
      await settle();
      expect(s.error).toMatchObject({ name: "FetchCancelledError" });
      expect(fn).toHaveBeenCalledTimes(1);
    });
  }

  it("the backoff wait after a server error ends on abort too", async () => {
    const fn = jest.fn().mockRejectedValue(Object.assign(new Error("unavailable"), { response: { status: 503 } }));
    const ctl = new AbortController();
    const s = track(withRetry(fn, { signal: ctl.signal }));
    await settle();
    jest.advanceTimersByTime(100);
    ctl.abort();
    await settle();
    expect(s.error).toMatchObject({ name: "FetchCancelledError" });
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("a wait that runs its full length removes its abort listener", async () => {
    const ctl = new AbortController();
    const removed = jest.spyOn(ctl.signal, "removeEventListener");
    const p = track(waitUnlessAborted(5000, ctl.signal));
    jest.advanceTimersByTime(5000);
    await settle();
    expect(p.done).toBe(true);
    expect(removed).toHaveBeenCalledWith("abort", expect.any(Function));
  });
});

describe("retryOnNetwork: the wait between attempts of a provider block", () => {
  it("an abort during the wait ends it at that tick with the last network error; no further attempt", async () => {
    const op = jest.fn().mockRejectedValue(socketReset());
    const ctl = new AbortController();
    const s = track(retryOnNetwork(op, DEFAULT_NETWORK_RETRY_CONFIG, "T", ctl.signal));
    await settle();
    jest.advanceTimersByTime(500); // the first wait is 1 s
    expect(s.done).toBe(false);
    ctl.abort();
    await settle();
    expect(s.error).toMatchObject({ code: "ECONNRESET" });
    expect(op).toHaveBeenCalledTimes(1);
    expect(jest.getTimerCount()).toBe(0);
  });

  it("a signal already aborted when the wait starts: no wait, no further attempt", async () => {
    const ctl = new AbortController();
    const op = jest.fn().mockImplementation(async () => {
      ctl.abort();
      throw socketReset();
    });
    const s = track(retryOnNetwork(op, DEFAULT_NETWORK_RETRY_CONFIG, "T", ctl.signal));
    await settle();
    expect(s.error).toMatchObject({ code: "ECONNRESET" });
    expect(op).toHaveBeenCalledTimes(1);
  });

  for (const withSignal of [false, true] as const) {
    it(`without an abort (${withSignal ? "a live signal" : "no signal"}) the waits run 1 s then 2 s, as before`, async () => {
      const op = jest.fn().mockRejectedValueOnce(socketReset()).mockRejectedValueOnce(socketReset()).mockResolvedValueOnce("ok");
      const s = track(
        withSignal
          ? retryOnNetwork(op, DEFAULT_NETWORK_RETRY_CONFIG, "T", new AbortController().signal)
          : retryOnNetwork(op, DEFAULT_NETWORK_RETRY_CONFIG, "T"),
      );
      await settle();
      jest.advanceTimersByTime(999);
      await settle();
      expect(op).toHaveBeenCalledTimes(1);
      jest.advanceTimersByTime(1);
      await settle();
      expect(op).toHaveBeenCalledTimes(2);
      jest.advanceTimersByTime(1999);
      await settle();
      expect(op).toHaveBeenCalledTimes(2);
      jest.advanceTimersByTime(1);
      await settle();
      expect(s.value).toBe("ok");
    });
  }
});

const OUTLOOK_TOKEN = {
  id: "token-outlook",
  user_id: "user-wait",
  provider: "microsoft" as const,
  purpose: "mailbox" as const,
  access_token: "at",
  refresh_token: "rt",
  token_expires_at: "2099-01-01T00:00:00.000Z",
  connected_email_address: "me@example.com",
  is_active: true,
  created_at: "2026-01-01T00:00:00.000Z",
  updated_at: "2026-01-01T00:00:00.000Z",
} as OAuthToken;
const GMAIL_TOKEN = { ...OUTLOOK_TOKEN, id: "token-gmail", provider: "google" as const } as OAuthToken;

describe("the provider fetch: an abort during a Retry-After wait returns what it has, as a cancel does", () => {
  it("Outlook searchEmails: no request after the abort; it resolves (no provider error) and reports more available", async () => {
    jest.useRealTimers();
    mockDatabaseService.getOAuthToken.mockResolvedValue(OUTLOOK_TOKEN);
    await outlookFetchService.initialize("user-wait");
    jest.useFakeTimers();
    mockAxios.mockReset();
    mockAxios.mockRejectedValue(rateLimited(60));
    const ctl = new AbortController();
    const paging: boolean[] = [];
    const s = track(
      outlookFetchService.searchEmails({
        after: new Date("2026-06-01T00:00:00Z"),
        maxResults: 1000,
        signal: ctl.signal,
        onPagingEnd: (end: { moreAvailable: boolean }) => paging.push(end.moreAvailable),
      }),
    );
    await settle();
    const callsBeforeAbort = mockAxios.mock.calls.length;
    expect(callsBeforeAbort).toBeGreaterThan(0);
    jest.advanceTimersByTime(1000);
    ctl.abort();
    for (let i = 0; i < 5; i++) await settle();
    expect(s.done).toBe(true);
    expect(s.error).toBeUndefined();
    expect(s.value).toEqual([]);
    expect(mockAxios.mock.calls.length).toBe(callsBeforeAbort);
    expect(paging).toEqual([true]);
  });

  it("Gmail searchEmails: no request after the abort; it resolves with nothing (no provider error)", async () => {
    const list = jest.fn().mockRejectedValue(rateLimited(60));
    (google.auth.OAuth2 as unknown as jest.Mock).mockImplementation(() => ({ setCredentials: jest.fn(), on: jest.fn() }));
    (google.gmail as unknown as jest.Mock).mockReturnValue({
      users: { messages: { list, get: jest.fn() }, labels: { list: jest.fn() }, getProfile: jest.fn() },
    });
    jest.useRealTimers();
    mockDatabaseService.getOAuthToken.mockResolvedValue(GMAIL_TOKEN);
    await gmailFetchService.initialize("user-wait");
    jest.useFakeTimers();
    const ctl = new AbortController();
    const s = track(gmailFetchService.searchEmails({ after: new Date("2026-06-01T00:00:00Z"), maxResults: 2000, signal: ctl.signal }));
    await settle();
    expect(list).toHaveBeenCalledTimes(1);
    jest.advanceTimersByTime(1000);
    ctl.abort();
    for (let i = 0; i < 5; i++) await settle();
    expect(s.done).toBe(true);
    expect(s.error).toBeUndefined();
    expect(s.value).toEqual([]);
    expect(list).toHaveBeenCalledTimes(1);
  });
});
