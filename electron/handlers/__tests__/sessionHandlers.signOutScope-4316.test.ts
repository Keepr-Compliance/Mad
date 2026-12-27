/**
 * @jest-environment node
 *
 * BACKLOG-4316 — which Supabase sign-out scope each desktop sign-out channel
 * uses. The handlers AND supabaseService are the real ones; only the client
 * returned by `createClient` is a mock, so the assertion is on the argument the
 * library itself receives. (Harness from session-handlers-openInBrowserLock-4274.)
 */
const mockIpcHandle = jest.fn();
jest.mock("electron", () => ({
  ipcMain: { handle: mockIpcHandle },
  shell: { openExternal: jest.fn() },
}));

const mockClientSignOut = jest.fn();
jest.mock("@supabase/supabase-js", () => ({
  createClient: jest.fn(() => ({
    auth: {
      signOut: mockClientSignOut,
      onAuthStateChange: jest.fn(() => ({
        data: { subscription: { unsubscribe: jest.fn() } },
      })),
    },
  })),
}));

const mockValidateSession = jest.fn();
const mockDeleteSession = jest.fn();
const mockClearAllSessions = jest.fn();
jest.mock("../../services/databaseService", () => ({
  __esModule: true,
  default: {
    isInitialized: jest.fn(() => true),
    validateSession: mockValidateSession,
    deleteSession: mockDeleteSession,
    clearAllSessions: mockClearAllSessions,
  },
}));

const mockClearSession = jest.fn();
jest.mock("../../services/sessionService", () => ({
  __esModule: true,
  default: { loadSession: jest.fn(), clearSession: mockClearSession, updateSession: jest.fn() },
}));

jest.mock("../../services/sessionSecurityService", () => ({
  __esModule: true,
  default: { checkSessionValidity: jest.fn(), recordActivity: jest.fn(), cleanupSession: jest.fn() },
}));
jest.mock("../../services/auditService", () => ({ __esModule: true, default: { log: jest.fn() } }));
jest.mock("../../services/logService", () => ({
  __esModule: true,
  default: { debug: jest.fn(), info: jest.fn(), warn: jest.fn(), error: jest.fn() },
}));
jest.mock("../../services/failureLogService", () => ({
  __esModule: true,
  default: { logFailure: jest.fn() },
}));
jest.mock("../../services/deviceService", () => ({
  getDeviceId: jest.fn(),
  registerDevice: jest.fn(),
}));
jest.mock("../syncHandlers", () => ({ setSyncUserId: jest.fn() }));
jest.mock("@sentry/electron/main", () => ({ captureException: jest.fn(), setUser: jest.fn() }));

// The per-user resets are loaded dynamically by every sign-out path.
jest.mock("../../services/shadowDeltaSyncService", () => ({
  __esModule: true,
  default: { stop: jest.fn() },
}));
jest.mock("../contactHandlers", () => ({ resetContactSessionState: jest.fn() }));
jest.mock("../../services/featureGateService", () => ({
  __esModule: true,
  default: { invalidateCache: jest.fn() },
}));
jest.mock("../../services/checklistTemplateService", () => ({
  __esModule: true,
  default: { invalidate: jest.fn() },
}));
jest.mock("../../services/connectionStatusService", () => ({
  __esModule: true,
  default: { resetUnreachableStreaks: jest.fn() },
}));

import { registerSessionHandlers } from "../sessionHandlers";
import supabaseService from "../../services/supabaseService";

describe("BACKLOG-4316: sign-out scope per channel", () => {
  const handlers: Record<string, (...args: unknown[]) => Promise<unknown>> = {};
  const savedEnv = { url: process.env.SUPABASE_URL, key: process.env.SUPABASE_ANON_KEY };

  beforeAll(() => {
    process.env.SUPABASE_URL = "https://test.supabase.co";
    process.env.SUPABASE_ANON_KEY = "test-anon-key";
    supabaseService.initialize();
    registerSessionHandlers();
    for (const [channel, handler] of mockIpcHandle.mock.calls) handlers[channel] = handler;
  });

  afterAll(() => {
    supabaseService.destroy();
    if (savedEnv.url === undefined) delete process.env.SUPABASE_URL;
    else process.env.SUPABASE_URL = savedEnv.url;
    if (savedEnv.key === undefined) delete process.env.SUPABASE_ANON_KEY;
    else process.env.SUPABASE_ANON_KEY = savedEnv.key;
  });

  beforeEach(() => {
    jest.clearAllMocks();
    mockClientSignOut.mockResolvedValue({ error: null });
  });

  it("auth:force-logout ends this computer's session only, then clears the stored sessions", async () => {
    await expect(handlers["auth:force-logout"]({})).resolves.toEqual({ success: true });

    expect(mockClientSignOut.mock.calls).toEqual([[{ scope: "local" }]]);
    expect(mockClearSession).toHaveBeenCalledTimes(1);
    expect(mockClearAllSessions).toHaveBeenCalledTimes(1);
  });

  it("the all-devices channel still passes { scope: 'global' }", async () => {
    await expect(handlers["session:sign-out-all-devices"]({})).resolves.toEqual({ success: true });

    expect(mockClientSignOut.mock.calls).toEqual([[{ scope: "global" }]]);
  });

  it("auth:logout clears the stored session and makes no Supabase sign-out call", async () => {
    mockValidateSession.mockResolvedValue({ user_id: "user-1" });

    await expect(handlers["auth:logout"]({}, "session-token-1234567890")).resolves.toEqual({
      success: true,
    });

    expect(mockDeleteSession).toHaveBeenCalledWith("session-token-1234567890");
    expect(mockClearSession).toHaveBeenCalledTimes(1);
    expect(mockClientSignOut).not.toHaveBeenCalled();
  });
});
