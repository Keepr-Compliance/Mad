/**
 * @jest-environment node
 */
/**
 * BACKLOG-4274 R1 (MF-1) — the Gmail client's own token refresh is bounded and
 * never retried by gaxios; every other Gmail request keeps today's config.
 *
 * Real gmailFetchService, real googleapis / google-auth-library / gaxios, real
 * gaxiosNetFetch. Only the network answer is staged, at the Electron net.fetch
 * seam (harness from the plan's Gmail probe, zzProbeR1g-4274). The bound is
 * mocked down to 300 ms so the suite runs on real timers: gaxiosNetFetch uses
 * `AbortSignal.timeout`, which fake timers do not drive.
 *
 * Fixtures: the 401 body is Gmail's error envelope (`{ error: { code, message } }`,
 * as in the plan probe); the attachment body is gmail_v1.Schema$MessagePartBody
 * (`{ size, data }`, base64url data).
 */

const mockNetFetch = jest.fn();

jest.mock("electron", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const base = jest.requireActual("../../../tests/__mocks__/electron.js");
  return {
    ...base,
    app: { ...base.app, isReady: () => true, whenReady: () => Promise.resolve() },
    net: { ...(base.net ?? {}), fetch: (...args: unknown[]) => mockNetFetch(...args) },
  };
});
jest.mock("../databaseService");
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), debug: jest.fn(), warn: jest.fn(), error: jest.fn() },
}));
jest.mock("../googleTokenRefreshWriter", () => ({
  persistRefreshedGoogleTokens: jest.fn(),
}));
jest.mock("../oauthRefreshFailure", () => ({
  ...jest.requireActual("../oauthRefreshFailure"),
  MAILBOX_TOKEN_REFRESH_TIMEOUT_MS: 300,
}));

import databaseService from "../databaseService";
import { persistRefreshedGoogleTokens } from "../googleTokenRefreshWriter";
import gmailFetchService, { boundGoogleTokenRequest } from "../gmailFetchService";
import { isTokenExpiryError } from "../emailSyncService";
import { isNetworkError } from "../../utils/networkErrors";
import { isFetchCancelledError } from "../../utils/fetchCancellation";

const T = 300;
const TOKEN_URL = "https://oauth2.googleapis.com/token";
const mockDb = databaseService as jest.Mocked<typeof databaseService>;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}
function signalOf(input: unknown, init?: RequestInit): AbortSignal | undefined {
  return (init?.signal ?? (input as Request | undefined)?.signal ?? undefined) as
    | AbortSignal
    | undefined;
}
function abortError(): Error {
  return Object.assign(new Error("The operation was aborted."), { name: "AbortError" });
}
const pending = new Set<NodeJS.Timeout>();
/** Answers with `make()` after `ms`, unless the request's own signal fires first. */
function after(ms: number, signal: AbortSignal | undefined, make: () => Response): Promise<Response> {
  return new Promise((res, rej) => {
    const t = setTimeout(() => {
      pending.delete(t);
      res(make());
    }, ms);
    pending.add(t);
    signal?.addEventListener(
      "abort",
      () => {
        clearTimeout(t);
        pending.delete(t);
        rej(abortError());
      },
      { once: true },
    );
  });
}

let tokenCalls = 0;
let apiCalls = 0;

type Svc = {
  gmail: {
    users: {
      messages: { list: (p: unknown, o?: unknown) => Promise<unknown> };
    };
  };
  _throttledCall: (fn: () => Promise<unknown>, s?: AbortSignal) => Promise<unknown>;
};
const svc = gmailFetchService as unknown as Svc;

/** The Gmail API answers 401 (stale access token); the token URL answers via `token`. */
function stage(token: (signal: AbortSignal | undefined) => Promise<Response>): void {
  mockNetFetch.mockImplementation(async (input: unknown, init?: RequestInit) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    const signal = signalOf(input, init);
    if (url.startsWith(TOKEN_URL)) {
      tokenCalls += 1;
      return token(signal);
    }
    apiCalls += 1;
    return json({ error: { code: 401, message: "Invalid Credentials" } }, 401);
  });
}

/** Settles `p` or reports it still pending after `waitMs`. */
async function within(p: Promise<unknown>, waitMs: number) {
  const t0 = Date.now();
  const r = await Promise.race([
    p.then(
      (v) => ({ v }),
      (e: unknown) => ({ e }),
    ),
    new Promise((res) => setTimeout(() => res("STILL_PENDING"), waitMs)),
  ]);
  return { r: r as { v?: unknown; e?: unknown } | "STILL_PENDING", ms: Date.now() - t0 };
}

beforeAll(() => {
  Object.defineProperty(process.versions, "electron", {
    value: "38.8.6",
    configurable: true,
    enumerable: true,
  });
  process.env.GOOGLE_CLIENT_ID = "test-g-client";
  process.env.GOOGLE_CLIENT_SECRET = "test-g-secret";
});
afterEach(() => {
  for (const t of pending) clearTimeout(t);
  pending.clear();
});
afterAll(() => {
  delete (process.versions as Record<string, string | undefined>).electron;
});

beforeEach(async () => {
  tokenCalls = 0;
  apiCalls = 0;
  mockNetFetch.mockReset();
  mockDb.getOAuthToken.mockResolvedValue({
    id: "tok-g",
    access_token: "old-at",
    refresh_token: "old-rt",
    connected_email_address: "a@example.test",
  } as never);
  // A fresh client per test: the library caches a refresh in flight.
  await gmailFetchService.initialize("user-4274");
});

describe("BACKLOG-4274 R1 — Gmail token refresh bound (token URL only)", () => {
  it("boundGoogleTokenRequest: the token URL gets the bound and no gaxios retry; any other URL is untouched", () => {
    const api = { url: "https://gmail.googleapis.com/gmail/v1/users/me/messages", retryConfig: { x: 1 } };
    expect(boundGoogleTokenRequest(api, TOKEN_URL)).toBe(api);
    const tok = boundGoogleTokenRequest(
      { url: TOKEN_URL, retryConfig: { httpMethodsToRetry: ["POST"] } } as {
        url: string;
        timeout?: number;
        retryConfig?: object;
      },
      TOKEN_URL,
    );
    expect(tok.timeout).toBe(T);
    expect(tok.retryConfig).toEqual({ httpMethodsToRetry: ["POST"], retry: 0, noResponseRetries: 0 });
  });

  it("C-R1-TO-GMAIL: a token URL that never answers -> one token call, settles at the bound, network class, not token-expiry", async () => {
    stage((s) => after(60_000, s, () => json({})));
    const { r, ms } = await within(svc.gmail.users.messages.list({ userId: "me" }), 3_000);
    expect(r).not.toBe("STILL_PENDING");
    const e = (r as { e?: unknown }).e;
    expect(e).toBeDefined();
    expect(ms).toBeGreaterThanOrEqual(T - 20);
    expect(ms).toBeLessThan(T + 1_000);
    expect(tokenCalls).toBe(1);
    expect(isNetworkError(e)).toBe(true);
    expect(isTokenExpiryError(e)).toBe(false);
  });

  it("C-R1-ABORT-GMAIL: abort while the refresh hangs -> FetchCancelledError within the bound, one token call", async () => {
    stage((s) => after(60_000, s, () => json({})));
    const ctrl = new AbortController();
    setTimeout(() => ctrl.abort(), 100);
    const { r, ms } = await within(
      svc._throttledCall(
        () => svc.gmail.users.messages.list({ userId: "me" }, { signal: ctrl.signal }),
        ctrl.signal,
      ),
      3_000,
    );
    expect(r).not.toBe("STILL_PENDING");
    expect(isFetchCancelledError((r as { e?: unknown }).e)).toBe(true);
    expect(ms).toBeLessThan(T + 1_000);
    expect(tokenCalls).toBe(1);
  });

  it("C-R1-GMAIL-5XX: a token URL answering 503 slowly is asked once per refresh (no gaxios retry)", async () => {
    stage((s) => after(50, s, () => json({ error: "temporarily_unavailable" }, 503)));
    const { r } = await within(svc.gmail.users.messages.list({ userId: "me" }), 15_000);
    expect(r).not.toBe("STILL_PENDING");
    const e = (r as { e?: unknown }).e;
    expect(e).toBeDefined();
    expect(tokenCalls).toBe(1);
    expect(isTokenExpiryError(e)).toBe(false);
  }, 20_000);

  it("C-R1-GMAIL-SCOPE: a Gmail attachment download that takes longer than the bound still completes", async () => {
    mockNetFetch.mockImplementation(async (input: unknown, init?: RequestInit) => {
      const url = typeof input === "string" ? input : (input as Request).url;
      if (url.startsWith(TOKEN_URL)) {
        tokenCalls += 1;
        return json({});
      }
      apiCalls += 1;
      // 3x the bound, and it honours the request's own signal like net.fetch does.
      return after(T * 3, signalOf(input, init), () => json({ size: 5, data: "aGVsbG8" }));
    });
    const buf = await gmailFetchService.getAttachment("m-1", "att-1");
    expect(buf.toString()).toBe("hello");
    expect(apiCalls).toBe(1);
    expect(tokenCalls).toBe(0);
  });
});

describe("BACKLOG-4274 R1 — Gmail label list takes the run's signal", () => {
  it("listLabelCatalogSource on an aborted signal: a cancel and no request", async () => {
    stage((s) => after(60_000, s, () => json({})));
    const ctrl = new AbortController();
    ctrl.abort();
    const err = await (
      gmailFetchService as unknown as {
        listLabelCatalogSource: (m: number, s?: AbortSignal) => Promise<unknown>;
      }
    )
      .listLabelCatalogSource(0, ctrl.signal)
      .catch((e: unknown) => e);
    expect(isFetchCancelledError(err)).toBe(true);
    expect(apiCalls + tokenCalls).toBe(0);
  });
});

describe("BACKLOG-4274 R1 — Gmail token writes around a timeout or an abort", () => {
  const persist = persistRefreshedGoogleTokens as jest.Mock;
  beforeEach(() => persist.mockClear());

  it("a timed-out refresh writes no token; an aborted one neither", async () => {
    stage((s) => after(60_000, s, () => json({})));
    await within(svc.gmail.users.messages.list({ userId: "me" }), 3_000);
    const ctrl = new AbortController();
    setTimeout(() => ctrl.abort(), 100);
    await within(
      svc._throttledCall(
        () => svc.gmail.users.messages.list({ userId: "me" }, { signal: ctrl.signal }),
        ctrl.signal,
      ),
      3_000,
    );
    await new Promise((r) => setTimeout(r, 50));
    expect(persist).not.toHaveBeenCalled();
  });

  it("a refresh that SUCCEEDS after the abort is still written; the call ends as a cancel", async () => {
    // google-auth-library's token response shape (CredentialRequest): access_token, expires_in, scope, token_type.
    stage((s) =>
      after(200, s, () =>
        json({ access_token: "new-at", expires_in: 3599, scope: "https://www.googleapis.com/auth/gmail.readonly", token_type: "Bearer" }),
      ),
    );
    const ctrl = new AbortController();
    setTimeout(() => ctrl.abort(), 100);
    const { r } = await within(
      svc._throttledCall(
        () => svc.gmail.users.messages.list({ userId: "me" }, { signal: ctrl.signal }),
        ctrl.signal,
      ),
      3_000,
    );
    await new Promise((res) => setTimeout(res, 50));
    expect(isFetchCancelledError((r as { e?: unknown }).e)).toBe(true);
    expect(tokenCalls).toBe(1);
    expect(persist).toHaveBeenCalledTimes(1);
    expect(persist.mock.calls[0][1]).toEqual(expect.objectContaining({ access_token: "new-at" }));
  });
});
