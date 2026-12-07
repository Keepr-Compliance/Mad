/**
 * @jest-environment node
 */
/**
 * BACKLOG-4274 R1 — the Outlook token refresh is bounded and an abort is
 * honoured right after it, never as "reconnect".
 *
 * Harness copied from refreshClassification-3799: the real axios installed on
 * the net.fetch seam, the real microsoftAuthService refresh code and the real
 * outlookFetchService 401 -> refresh path. Only the network answer is staged.
 * Fixtures transcribed from that suite (Graph 401 body, invalid_grant body) and
 * from microsoftAuthService's `TokenResponse` type (the 200 body).
 *
 * Fake timers: axios's own timeout timer (composeSignals) and the throttler run
 * on them, so the 15 s bound is measured, not waited for.
 */

import axios from "axios";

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

import databaseService from "../databaseService";
import { installMainNetAxios } from "../mainNetFetch";
import outlookFetchService from "../outlookFetchService";
import { isTokenExpiryError } from "../emailSyncService";
import {
  isTransientRefreshFailure,
  MAILBOX_TOKEN_REFRESH_TIMEOUT_MS,
} from "../oauthRefreshFailure";
import { isFetchCancelledError } from "../../utils/fetchCancellation";
import { apiThrottlers } from "../../utils/apiRateLimit";
import * as Sentry from "@sentry/electron/main";

const mockDb = databaseService as jest.Mocked<typeof databaseService>;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const GRAPH_401 = { error: { code: "InvalidAuthenticationToken" } };
const INVALID_GRANT = {
  error: "invalid_grant",
  error_description: "AADSTS70008: refresh token expired",
};
const TOKEN_OK = {
  access_token: "new-at",
  refresh_token: "new-rt",
  expires_in: 3600,
  scope: "Mail.Read",
};

type Svc = {
  accessToken: string;
  refreshToken: string | null;
  userId: string | null;
  tokenId: string | null;
  _graphRequest: (...a: unknown[]) => Promise<unknown>;
};
const svc = outlookFetchService as unknown as Svc;

let savedAdapter: unknown;
let savedEnv: unknown;

beforeAll(() => {
  Object.defineProperty(process.versions, "electron", {
    value: "38.8.6",
    configurable: true,
    enumerable: true,
  });
  process.env.MICROSOFT_CLIENT_ID = "test-ms-client";
  savedAdapter = axios.defaults.adapter;
  savedEnv = axios.defaults.env;
  installMainNetAxios(axios);
});

afterAll(() => {
  delete (process.versions as Record<string, string | undefined>).electron;
  axios.defaults.adapter = savedAdapter as typeof axios.defaults.adapter;
  axios.defaults.env = savedEnv as typeof axios.defaults.env;
});

/** When set, aborted 100 ms after the token POST starts. */
let abortDuringRefresh: AbortController | null = null;

/** Every staged request, with the signal the transport received. */
let calls: Array<{ url: string; signal: AbortSignal | undefined }>;

function signalOf(input: unknown, init?: RequestInit): AbortSignal | undefined {
  return (init?.signal ?? (input as Request | undefined)?.signal ?? undefined) as
    | AbortSignal
    | undefined;
}

/** A request that never answers; it rejects only when its own signal fires. */
function hang(signal: AbortSignal | undefined): Promise<Response> {
  return new Promise((_res, rej) => {
    signal?.addEventListener(
      "abort",
      () => rej(Object.assign(new Error("The operation was aborted."), { name: "AbortError" })),
      { once: true },
    );
  });
}

/** Graph answers 401; the token endpoint answers with `token`. */
function stage(token: (signal: AbortSignal | undefined) => Promise<Response>): void {
  mockNetFetch.mockImplementation(async (input: unknown, init?: RequestInit) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    const signal = signalOf(input, init);
    calls.push({ url, signal });
    if (url.includes("graph.microsoft.com")) return json(GRAPH_401, 401);
    // The caller's abort lands 100 ms after the refresh POST went out.
    if (abortDuringRefresh) setTimeout(() => abortDuringRefresh?.abort(), 100);
    return token(signal);
  });
}

const tokenCalls = () => calls.filter((c) => !c.url.includes("graph.microsoft.com"));
const graphCalls = () => calls.filter((c) => c.url.includes("graph.microsoft.com"));

/** Runs the request on fake timers until it settles; returns the error and when. */
async function settle(signal?: AbortSignal) {
  const t0 = Date.now();
  let settledAt: number | null = null;
  let outcome: unknown;
  const p = svc
    ._graphRequest("/me/messages", "GET", null, false, undefined, signal)
    .then(
      (v) => {
        outcome = { resolved: v };
      },
      (e: unknown) => {
        outcome = e;
      },
    )
    .finally(() => {
      settledAt = Date.now() - t0;
    });
  for (let i = 0; i < 120 && settledAt === null; i += 1) {
    await jest.advanceTimersByTimeAsync(250);
  }
  await p;
  return { err: outcome, ms: settledAt as unknown as number };
}

beforeEach(() => {
  jest.useFakeTimers();
  // The throttler keeps its last-request time in module state; a fake clock
  // restarts near real time, so without this a case waits on the one before it.
  apiThrottlers.microsoftGraph.reset();
  (Sentry.captureException as jest.Mock).mockClear();
  calls = [];
  abortDuringRefresh = null;
  mockNetFetch.mockReset();
  mockDb.updateOAuthToken.mockReset();
  mockDb.updateOAuthToken.mockResolvedValue(undefined as never);
  svc.accessToken = "old-at";
  svc.refreshToken = "old-rt";
  svc.userId = "user-4274";
  svc.tokenId = "tok-1";
});

afterEach(() => {
  jest.useRealTimers();
});

describe("BACKLOG-4274 R1 — Outlook token refresh bound", () => {
  it("the bound is 15 s", () => {
    expect(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS).toBe(15_000);
  });

  it("C-R1-TO-OUT: a token endpoint that never answers settles at the bound as can't-reach, not reconnect; no token write", async () => {
    stage((s) => hang(s));
    const { err, ms } = await settle(new AbortController().signal);
    expect(ms).toBeGreaterThanOrEqual(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS);
    expect(ms).toBeLessThan(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS + 1_000);
    expect((err as Error).message).toBe("Can't reach Microsoft. Keepr will keep trying.");
    expect(isTokenExpiryError(err)).toBe(false);
    expect(isTransientRefreshFailure((err as { cause?: unknown }).cause)).toBe(true);
    expect(tokenCalls()).toHaveLength(1);
    expect(mockDb.updateOAuthToken).not.toHaveBeenCalled();
  });

  it("C-R1-ABORT-OUT (a): abort during a refresh that then times out -> a cancel, not reconnect; the POST was not aborted by it", async () => {
    stage((s) => hang(s));
    const ctrl = new AbortController();
    abortDuringRefresh = ctrl;
    const { err, ms } = await settle(ctrl.signal);
    // The POST carries no caller signal: the abort at 100 ms did not end it.
    expect(tokenCalls()).toHaveLength(1);
    expect(ms).toBeGreaterThanOrEqual(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS);
    expect(ms).toBeLessThan(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS + 1_000);
    expect(isFetchCancelledError(err)).toBe(true);
    expect(isTokenExpiryError(err)).toBe(false);
    expect(mockDb.updateOAuthToken).not.toHaveBeenCalled();
  });

  it("C-R1-ABORT-OUT (b): abort during a refresh the endpoint then REJECTS -> a cancel, not reconnect", async () => {
    let tokenSignalAbortedAtAnswer: boolean | null = null;
    stage(async (s) => {
      await new Promise((r) => setTimeout(r, 2_000));
      tokenSignalAbortedAtAnswer = s?.aborted ?? false;
      return json(INVALID_GRANT, 400);
    });
    const ctrl = new AbortController();
    abortDuringRefresh = ctrl;
    const { err, ms } = await settle(ctrl.signal);
    expect(tokenSignalAbortedAtAnswer).toBe(false);
    expect(ms).toBeLessThan(3_000);
    expect(isFetchCancelledError(err)).toBe(true);
    expect(isTokenExpiryError(err)).toBe(false);
    expect(mockDb.updateOAuthToken).not.toHaveBeenCalled();
  });

  it("C-R1-ABORT-OUT (c): abort during a refresh that then SUCCEEDS -> the new tokens are stored, no further Graph request, a cancel", async () => {
    stage(async () => {
      await new Promise((r) => setTimeout(r, 2_000));
      return json(TOKEN_OK, 200);
    });
    const ctrl = new AbortController();
    abortDuringRefresh = ctrl;
    const { err } = await settle(ctrl.signal);
    expect(isFetchCancelledError(err)).toBe(true);
    expect(isTokenExpiryError(err)).toBe(false);
    expect((err as Error).message).not.toMatch(/reconnect/i);
    expect(graphCalls()).toHaveLength(1);
    expect(mockDb.updateOAuthToken).toHaveBeenCalledTimes(1);
    expect(mockDb.updateOAuthToken).toHaveBeenCalledWith(
      "tok-1",
      expect.objectContaining({ access_token: "new-at", refresh_token: "new-rt" }),
    );
  });

  it("no abort: a refresh that succeeds retries the request once with the new token (unchanged behaviour)", async () => {
    let graphN = 0;
    mockNetFetch.mockImplementation(async (input: unknown, init?: RequestInit) => {
      const url = typeof input === "string" ? input : (input as Request).url;
      calls.push({ url, signal: signalOf(input, init) });
      if (url.includes("graph.microsoft.com")) {
        graphN += 1;
        return graphN === 1 ? json(GRAPH_401, 401) : json({ value: [] }, 200);
      }
      return json(TOKEN_OK, 200);
    });
    const { err } = await settle(new AbortController().signal);
    expect(err).toEqual({ resolved: { value: [] } });
    expect(graphCalls()).toHaveLength(2);
    expect(mockDb.updateOAuthToken).toHaveBeenCalledTimes(1);
  });
});

describe("BACKLOG-4274 R1 — Outlook requests after the store take the run's signal", () => {
  type Src = {
    getAttachments: (id: string, s?: AbortSignal) => Promise<unknown>;
    listFolderCatalogSource: (maxAgeMs: number, s?: AbortSignal) => Promise<unknown>;
  };
  const src = outlookFetchService as unknown as Src;

  it("getAttachments on an aborted signal: a cancel, no request, no error log, no Sentry event", async () => {
    stage((s) => hang(s));
    const ctrl = new AbortController();
    ctrl.abort();
    const err = await src.getAttachments("m-1", ctrl.signal).catch((e: unknown) => e);
    expect(isFetchCancelledError(err)).toBe(true);
    expect(calls).toHaveLength(0);
    expect(Sentry.captureException).not.toHaveBeenCalled();
  });

  it("listFolderCatalogSource on an aborted signal: a cancel, no folder walk and no $batch request", async () => {
    stage((s) => hang(s));
    (outlookFetchService as unknown as { lastDiscoveredFolders: unknown }).lastDiscoveredFolders = null;
    const ctrl = new AbortController();
    ctrl.abort();
    const err = await src.listFolderCatalogSource(0, ctrl.signal).catch((e: unknown) => e);
    expect(isFetchCancelledError(err)).toBe(true);
    expect(calls).toHaveLength(0);
  });
});

describe("BACKLOG-4274 R1 (MF-4) — the address repair in Outlook initialize takes the run's signal", () => {
  const ROW_NO_ADDRESS = {
    id: "tok-1",
    access_token: "old-at",
    refresh_token: "old-rt",
    token_expires_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
    connected_email_address: null,
    scopes_granted: "[]",
  };

  /** `/me` answers via `me(n)` (n = 1 for the first call); the token URL via `token`. */
  function stageRepair(
    ctrl: AbortController,
    me: (n: number, signal: AbortSignal | undefined) => Promise<Response>,
    token: (signal: AbortSignal | undefined) => Promise<Response>,
  ): void {
    let meN = 0;
    mockNetFetch.mockImplementation(async (input: unknown, init?: RequestInit) => {
      const url = typeof input === "string" ? input : (input as Request).url;
      const signal = signalOf(input, init);
      calls.push({ url, signal });
      if (url.includes("graph.microsoft.com")) {
        meN += 1;
        // The click lands 100 ms after the repair's first request went out.
        if (meN === 1) setTimeout(() => ctrl.abort(), 100);
        return me(meN, signal);
      }
      return token(signal);
    });
  }

  async function initSettle(ctrl: AbortController) {
    const t0 = Date.now();
    let settledAt: number | null = null;
    let outcome: unknown;
    const p = outlookFetchService
      .initialize("user-4274", ctrl.signal)
      .then(
        (v) => {
          outcome = v;
        },
        (e: unknown) => {
          outcome = e;
        },
      )
      .finally(() => {
        settledAt = Date.now() - t0;
      });
    for (let i = 0; i < 200 && settledAt === null; i += 1) {
      await jest.advanceTimersByTimeAsync(250);
    }
    await p;
    return { outcome, ms: settledAt as unknown as number };
  }

  beforeEach(() => {
    mockDb.getOAuthToken.mockResolvedValue(ROW_NO_ADDRESS as never);
  });

  it("C-R1-REPAIR (a): /me hangs, abort at +100 ms -> initialize returns at once, no address written", async () => {
    const ctrl = new AbortController();
    stageRepair(ctrl, (_n, s) => hang(s), (s) => hang(s));
    const { outcome, ms } = await initSettle(ctrl);
    expect(outcome).toBe(true);
    expect(ms).toBeLessThan(1_000);
    expect(mockDb.updateOAuthToken).not.toHaveBeenCalled();
  });

  it("C-R1-REPAIR (b): /me 401, the refresh answers at 2 s -> token stored, the retried /me is not sent", async () => {
    const ctrl = new AbortController();
    stageRepair(
      ctrl,
      (n, s) => (n === 1 ? Promise.resolve(json(GRAPH_401, 401)) : hang(s)),
      async () => {
        await new Promise((r) => setTimeout(r, 2_000));
        return json(TOKEN_OK, 200);
      },
    );
    const { outcome, ms } = await initSettle(ctrl);
    expect(outcome).toBe(true);
    expect(ms).toBeLessThan(3_000);
    expect(graphCalls()).toHaveLength(1);
    expect(mockDb.updateOAuthToken).toHaveBeenCalledTimes(1);
    expect(mockDb.updateOAuthToken).toHaveBeenCalledWith(
      "tok-1",
      expect.objectContaining({ access_token: "new-at", refresh_token: "new-rt" }),
    );
  });

  it("C-R1-REPAIR (c), the worst case: /me 401, the refresh never answers -> initialize returns at the refresh bound", async () => {
    const ctrl = new AbortController();
    stageRepair(
      ctrl,
      (n, s) => (n === 1 ? Promise.resolve(json(GRAPH_401, 401)) : hang(s)),
      (s) => hang(s),
    );
    const { outcome, ms } = await initSettle(ctrl);
    expect(outcome).toBe(true);
    expect(ms).toBeGreaterThanOrEqual(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS);
    expect(ms).toBeLessThan(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS + 1_000);
    expect(graphCalls()).toHaveLength(1);
    expect(mockDb.updateOAuthToken).not.toHaveBeenCalled();
  });

  it("no abort: the repair writes the address from /me (unchanged)", async () => {
    const ctrl = new AbortController();
    mockNetFetch.mockImplementation(async (input: unknown, init?: RequestInit) => {
      const url = typeof input === "string" ? input : (input as Request).url;
      calls.push({ url, signal: signalOf(input, init) });
      return json({ mail: "agent@example.test", userPrincipalName: "agent@example.test" }, 200);
    });
    const { outcome } = await initSettle(ctrl);
    expect(outcome).toBe(true);
    expect(mockDb.updateOAuthToken).toHaveBeenCalledWith("tok-1", {
      connected_email_address: "agent@example.test",
    });
  });
});

describe("BACKLOG-4274 R1 — the health poll's refresh is bounded too", () => {
  it("a token endpoint that never answers: the connection check settles at the bound, still connected, can't-reach", async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const connectionStatusService = require("../connectionStatusService").default as {
      clearCache: () => void;
      checkMicrosoftConnection: (u: string) => Promise<{ connected: boolean; error?: { type?: string } }>;
    };
    connectionStatusService.clearCache();
    mockDb.getOAuthToken.mockResolvedValue({
      id: "tok-1",
      access_token: "old-at",
      refresh_token: "old-rt",
      token_expires_at: new Date(Date.now() - 60 * 60 * 1000).toISOString(),
      connected_email_address: "a@example.test",
      scopes_granted: "[]",
    } as never);
    mockDb.getOAuthTokenSyncTime.mockResolvedValue(null as never);
    stage((s) => hang(s));
    const t0 = Date.now();
    let settledAt: number | null = null;
    const p = connectionStatusService.checkMicrosoftConnection("user-4274").finally(() => {
      settledAt = Date.now() - t0;
    });
    for (let i = 0; i < 120 && settledAt === null; i += 1) await jest.advanceTimersByTimeAsync(250);
    const s = await p;
    expect(settledAt as unknown as number).toBeGreaterThanOrEqual(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS);
    expect(settledAt as unknown as number).toBeLessThan(MAILBOX_TOKEN_REFRESH_TIMEOUT_MS + 1_000);
    expect(s.connected).toBe(true);
    expect(s.error?.type).toBe("PROVIDER_UNREACHABLE");
    expect(mockDb.updateOAuthToken).not.toHaveBeenCalled();
  });
});
