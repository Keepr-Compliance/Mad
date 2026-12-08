/**
 * Unit tests for TASK-2062 session handler additions:
 * - session:validate-remote (handleValidateRemoteSession)
 * - session:get-active-devices (handleGetActiveDevices)
 */

// Mock electron
const mockIpcHandle = jest.fn();
jest.mock("electron", () => ({
  ipcMain: {
    handle: mockIpcHandle,
  },
  shell: {
    openExternal: jest.fn(),
  },
}));

// Mock supabaseService
const mockGetClient = jest.fn();
const mockSignOutGlobal = jest.fn();
const mockGetAuthUserId = jest.fn();
const mockGetUserById = jest.fn();
const mockSyncTermsAcceptance = jest.fn();
const mockCompleteEmailOnboarding = jest.fn();

jest.mock("../services/supabaseService", () => ({
  __esModule: true,
  default: {
    getClient: mockGetClient,
    signOut: jest.fn(),
    signOutGlobal: mockSignOutGlobal,
    getAuthUserId: mockGetAuthUserId,
    getUserById: mockGetUserById,
    syncTermsAcceptance: mockSyncTermsAcceptance,
    completeEmailOnboarding: mockCompleteEmailOnboarding,
  },
}));

// Mock deviceService
const mockGetDeviceId = jest.fn();
jest.mock("../services/deviceService", () => ({
  getDeviceId: mockGetDeviceId,
  registerDevice: jest.fn().mockResolvedValue({ success: true }),
}));

// Mock databaseService
jest.mock("../services/databaseService", () => ({
  __esModule: true,
  default: {
    isInitialized: jest.fn().mockReturnValue(true),
    validateSession: jest.fn(),
    deleteSession: jest.fn(),
    getUserById: jest.fn(),
    getUserByEmail: jest.fn(),
    getUserByOAuthId: jest.fn(),
    createUser: jest.fn(),
    updateUser: jest.fn(),
    acceptTerms: jest.fn(),
    completeEmailOnboarding: jest.fn(),
    hasCompletedEmailOnboarding: jest.fn(),
    getOAuthToken: jest.fn(),
    clearAllSessions: jest.fn(),
    getRawDatabase: jest.fn(),
  },
}));

// Mock sessionService
jest.mock("../services/sessionService", () => ({
  __esModule: true,
  default: {
    loadSession: jest.fn(),
    clearSession: jest.fn(),
    updateSession: jest.fn(),
  },
}));

// Mock sessionSecurityService
jest.mock("../services/sessionSecurityService", () => ({
  __esModule: true,
  default: {
    checkSessionValidity: jest.fn(),
    recordActivity: jest.fn(),
    cleanupSession: jest.fn(),
  },
}));

// Mock auditService
jest.mock("../services/auditService", () => ({
  __esModule: true,
  default: {
    log: jest.fn(),
  },
}));

// Mock logService
jest.mock("../services/logService", () => ({
  __esModule: true,
  default: {
    debug: jest.fn(),
    info: jest.fn(),
    warn: jest.fn(),
    error: jest.fn(),
  },
}));

// Mock sync-handlers
jest.mock("../handlers/syncHandlers", () => ({
  setSyncUserId: jest.fn(),
}));

// Mock failureLogService
jest.mock("../services/failureLogService", () => ({
  __esModule: true,
  default: {
    logFailure: jest.fn(),
  },
}));

// Mock @sentry/electron/main
jest.mock("@sentry/electron/main", () => ({
  captureException: jest.fn(),
}));

// Mock validation utilities
jest.mock("../utils/validation", () => ({
  ValidationError: class ValidationError extends Error {
    constructor(message: string) {
      super(message);
      this.name = "ValidationError";
    }
  },
  validateUserId: jest.fn((id: string) => id),
  validateSessionToken: jest.fn((token: string) => token),
}));

// Mock constants
jest.mock("../constants/legalVersions", () => ({
  CURRENT_TERMS_VERSION: "1.0",
  CURRENT_PRIVACY_POLICY_VERSION: "1.0",
}));

import { registerSessionHandlers } from "../handlers/sessionHandlers";
import { setWindowLocked } from "../services/windowLock/lockState";

/*
 * BACKLOG-4274 (L3): auth:open-in-browser while the window is locked tells the
 * portal the sign-in is an unlock (`purpose=unlock`). The value comes from
 * main's lock state; the handler reads no argument. Not locked: the URL is the
 * same string as before. Harness copied from session-handlers-2062.test.ts.
 */
describe("BACKLOG-4274: auth:open-in-browser and the window lock", () => {
  const handlers: Record<string, (...args: unknown[]) => Promise<unknown>> = {};
  const { shell } = jest.requireMock("electron") as { shell: { openExternal: jest.Mock } };

  beforeAll(() => {
    registerSessionHandlers();
    for (const call of mockIpcHandle.mock.calls) {
      const [channel, handler] = call;
      handlers[channel] = handler;
    }
  });

  beforeEach(() => {
    jest.clearAllMocks();
    setWindowLocked(false);
  });
  afterAll(() => setWindowLocked(false));

  it("not locked: exactly the URL used before", async () => {
    const before = process.env.BROKER_PORTAL_URL;
    process.env.BROKER_PORTAL_URL = "https://portal.example.test";
    try {
      await handlers["auth:open-in-browser"]({} as unknown);
    } finally {
      if (before === undefined) delete process.env.BROKER_PORTAL_URL;
      else process.env.BROKER_PORTAL_URL = before;
    }
    expect(shell.openExternal.mock.calls).toEqual([["https://portal.example.test/auth/desktop?from=desktop"]]);
  });

  it("locked: purpose=unlock is added; arguments from the window change nothing", async () => {
    setWindowLocked(true);
    await handlers["auth:open-in-browser"]({} as unknown, "https://evil.example.test", { purpose: "x" });
    expect(shell.openExternal).toHaveBeenCalledTimes(1);
    const opened = new URL(shell.openExternal.mock.calls[0][0] as string);
    expect(opened.pathname).toBe("/auth/desktop");
    expect(opened.searchParams.get("from")).toBe("desktop");
    expect(opened.searchParams.get("purpose")).toBe("unlock");
    expect([...opened.searchParams.keys()].sort()).toEqual(["from", "purpose"]);
  });
});
