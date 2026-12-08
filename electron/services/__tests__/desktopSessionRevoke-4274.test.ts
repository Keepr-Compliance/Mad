/**
 * @jest-environment node
 */
/*
 * BACKLOG-4274 (L3p): revokeOtherDesktopSessionsAfterSave.
 * The request: POST to the allowed portal origin + /api/desktop/revoke-other-sessions, Bearer
 * token, no body, 5 s bound. Answers 200 / 404 / 409 / other / error / time bound, each logged
 * without the token. Never throws.
 */
const mockFetch = jest.fn();
const mockIsOnline = jest.fn();
let mockNet: unknown;
jest.mock("electron", () => ({
  get net() {
    return mockNet;
  },
}));
const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../logService", () => ({ __esModule: true, default: mockLog }));
const mockCapture = jest.fn();
jest.mock("@sentry/electron/main", () => ({ captureMessage: (...a: unknown[]) => mockCapture(...a), captureException: jest.fn() }));

import {
  REVOKE_OTHER_SESSIONS_PATH,
  REVOKE_TIMEOUT_MS,
  revokeOtherDesktopSessionsAfterSave,
} from "../desktopSessionRevoke";

const TOKEN = "saved-access-token-value";
const ORIGIN = "https://app.keeprcompliance.com";

function response(status: number, body: unknown): Response {
  return {
    status,
    json: async () => {
      if (typeof body === "string") throw new SyntaxError("Unexpected token <");
      return body;
    },
  } as unknown as Response;
}

/** Every argument passed to the log and the error report, as one string. */
function everythingLogged(): string {
  return JSON.stringify([
    mockLog.info.mock.calls,
    mockLog.warn.mock.calls,
    mockLog.error.mock.calls,
    mockLog.debug.mock.calls,
    mockCapture.mock.calls,
  ]);
}

const savedEnv = process.env.BROKER_PORTAL_URL;
beforeEach(() => {
  jest.clearAllMocks();
  jest.useRealTimers();
  delete process.env.BROKER_PORTAL_URL;
  mockNet = { fetch: mockFetch, isOnline: mockIsOnline };
  mockIsOnline.mockReturnValue(true);
});
afterAll(() => {
  if (savedEnv === undefined) delete process.env.BROKER_PORTAL_URL;
  else process.env.BROKER_PORTAL_URL = savedEnv;
});

describe("revokeOtherDesktopSessionsAfterSave", () => {
  it("POSTs to the portal route with the Bearer token and no body", async () => {
    mockFetch.mockResolvedValue(response(200, { revoked: 1 }));
    await revokeOtherDesktopSessionsAfterSave(TOKEN);
    expect(mockFetch).toHaveBeenCalledTimes(1);
    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe(`${ORIGIN}${REVOKE_OTHER_SESSIONS_PATH}`);
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({ Authorization: `Bearer ${TOKEN}` });
    expect(init.body).toBeUndefined();
    expect(init.signal).toBeDefined();
    expect(mockLog.info).toHaveBeenCalledWith(expect.any(String), "DesktopSessionRevoke", { status: 200, revoked: 1 });
    expect(mockCapture).not.toHaveBeenCalled();
  });

  it("404 (a portal without the route): info log, no warning, no error report", async () => {
    mockFetch.mockResolvedValue(response(404, "<html>not found</html>"));
    await expect(revokeOtherDesktopSessionsAfterSave(TOKEN)).resolves.toBeUndefined();
    expect(mockLog.info).toHaveBeenCalledWith(expect.any(String), "DesktopSessionRevoke", { status: 404 });
    expect(mockLog.warn).not.toHaveBeenCalled();
    expect(mockCapture).not.toHaveBeenCalled();
  });

  it("MF4 409: warning with the reason code and exactly one error report; no retry", async () => {
    mockFetch.mockResolvedValue(response(409, { error: "conflict", reason: "not_tracked_desktop", revoked: 0 }));
    await revokeOtherDesktopSessionsAfterSave(TOKEN);
    expect(mockLog.warn).toHaveBeenCalledWith(expect.any(String), "DesktopSessionRevoke", {
      status: 409,
      reason: "not_tracked_desktop",
    });
    expect(mockCapture).toHaveBeenCalledTimes(1);
    expect(mockCapture.mock.calls[0][1]).toMatchObject({
      level: "error",
      extra: { status: 409, reason: "not_tracked_desktop" },
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it("409 with a body that is not JSON: reason 'unknown', still reported once", async () => {
    mockFetch.mockResolvedValue(response(409, "<html/>"));
    await revokeOtherDesktopSessionsAfterSave(TOKEN);
    expect(mockLog.warn).toHaveBeenCalledWith(expect.any(String), "DesktopSessionRevoke", { status: 409, reason: "unknown" });
    expect(mockCapture).toHaveBeenCalledTimes(1);
  });

  it.each([401, 500, 503])("%i: warning with the status, no error report, no retry", async (status) => {
    mockFetch.mockResolvedValue(response(status, { error: "x" }));
    await revokeOtherDesktopSessionsAfterSave(TOKEN);
    expect(mockLog.warn).toHaveBeenCalledWith(expect.any(String), "DesktopSessionRevoke", { status });
    expect(mockCapture).not.toHaveBeenCalled();
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it("a rejected request: resolves, warning with the error class only", async () => {
    mockFetch.mockRejectedValue(new TypeError(`fetch failed for Bearer ${TOKEN}`));
    await expect(revokeOtherDesktopSessionsAfterSave(TOKEN)).resolves.toBeUndefined();
    expect(mockLog.warn).toHaveBeenCalledWith(expect.any(String), "DesktopSessionRevoke", { error: "TypeError" });
  });

  it("a request that never answers: resolves at the 5 s bound and aborts", async () => {
    jest.useFakeTimers();
    let signal: AbortSignal | undefined;
    mockFetch.mockImplementation((_u: string, init: { signal: AbortSignal }) => {
      signal = init.signal;
      return new Promise(() => undefined);
    });
    let done = false;
    const p = revokeOtherDesktopSessionsAfterSave(TOKEN).then(() => {
      done = true;
    });
    await jest.advanceTimersByTimeAsync(REVOKE_TIMEOUT_MS - 1);
    expect(done).toBe(false);
    await jest.advanceTimersByTimeAsync(1);
    await p;
    expect(done).toBe(true);
    expect(signal?.aborted).toBe(true);
    expect(mockLog.warn).toHaveBeenCalledWith(expect.any(String), "DesktopSessionRevoke", { error: "TimeoutError" });
    expect(REVOKE_TIMEOUT_MS).toBe(5000);
  });

  it.each([
    ["no token", () => "", undefined],
    ["offline", () => { mockIsOnline.mockReturnValue(false); return TOKEN; }, undefined],
    ["a portal address outside the allow-list", () => { process.env.BROKER_PORTAL_URL = "https://portal.example.invalid"; return TOKEN; }, undefined],
    ["no network client", () => { mockNet = undefined; return TOKEN; }, undefined],
  ])("%s: no request, resolves", async (_label, arrange) => {
    const token = arrange();
    await expect(revokeOtherDesktopSessionsAfterSave(token)).resolves.toBeUndefined();
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("N13 nothing logged or reported contains the token or 'Bearer', on any answer", async () => {
    const answers = [
      () => mockFetch.mockResolvedValue(response(200, { revoked: 2 })),
      () => mockFetch.mockResolvedValue(response(404, "<html/>")),
      () => mockFetch.mockResolvedValue(response(409, { reason: "not_tracked_desktop" })),
      () => mockFetch.mockResolvedValue(response(500, {})),
      () => mockFetch.mockRejectedValue(new Error(`boom Bearer ${TOKEN}`)),
    ];
    for (const arrange of answers) {
      arrange();
      await revokeOtherDesktopSessionsAfterSave(TOKEN);
    }
    expect(mockFetch).toHaveBeenCalledTimes(answers.length);
    const logged = everythingLogged();
    expect(logged.length).toBeGreaterThan(50);
    expect(logged).not.toContain(TOKEN);
    expect(logged).not.toContain("Bearer");
    expect(logged).not.toContain(REVOKE_OTHER_SESSIONS_PATH);
  });
});
