/**
 * BACKLOG-4274 (L2a): `auth:get-current-user` for a hold session (Keepr Cloud
 * on, a Mac) locks the window instead of deleting the session, through the
 * REAL handler. Harness copied from session-handlers-auth-validation.test.ts
 * (sessionSecurityService is mocked there; the hold arms that need no idle
 * clock are driven: the stored lock marker and the 24-hour row expiry).
 *
 * G1  stored lockedAt (a restart whose start read did not answer): locked;
 *     validateSession, clearSession, deleteSession never called.
 * G2  row expired (24 h), hold: locked, nothing deleted.
 * G3  the same session, Keepr Cloud off: today's path (validateSession runs).
 * G4  Windows, Keepr Cloud on, lockedAt stored: today's path.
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
const mockGetUser = jest.fn();
const mockSetSession = jest.fn();
// BACKLOG-2149: the DB-not-ready fallback reads the Supabase session directly.
const mockGetSession = jest.fn().mockResolvedValue({ data: { session: null } });
const mockGetClient = jest.fn(() => ({
  auth: {
    getUser: mockGetUser,
    setSession: mockSetSession,
    getSession: mockGetSession,
  },
}));
const mockGetAuthUserId = jest.fn();
const mockGetUserById = jest.fn();

jest.mock("../services/supabaseService", () => ({
  __esModule: true,
  default: {
    getClient: mockGetClient,
    signOut: jest.fn(),
    signOutGlobal: jest.fn(),
    getAuthUserId: mockGetAuthUserId,
    getUserById: mockGetUserById,
    syncTermsAcceptance: jest.fn(),
    completeEmailOnboarding: jest.fn(),
  },
}));

// Mock deviceService
jest.mock("../services/deviceService", () => ({
  getDeviceId: jest.fn().mockReturnValue("test-device-id"),
  registerDevice: jest.fn().mockResolvedValue({ success: true }),
}));

// Mock databaseService
const mockDbIsInitialized = jest.fn().mockReturnValue(true);
const mockDbValidateSession = jest.fn();
const mockDbDeleteSession = jest.fn();
const mockDbGetUserById = jest.fn();
const mockDbGetUserByEmail = jest.fn();
const mockDbGetUserByOAuthId = jest.fn();
const mockDbCreateUser = jest.fn();
const mockDbUpdateUser = jest.fn();
const mockDbGetSessionTimes = jest.fn();

jest.mock("../services/databaseService", () => ({
  __esModule: true,
  default: {
    isInitialized: mockDbIsInitialized,
    validateSession: mockDbValidateSession,
    getSessionTimes: mockDbGetSessionTimes,
    deleteSession: mockDbDeleteSession,
    getUserById: mockDbGetUserById,
    getUserByEmail: mockDbGetUserByEmail,
    getUserByOAuthId: mockDbGetUserByOAuthId,
    createUser: mockDbCreateUser,
    updateUser: mockDbUpdateUser,
    acceptTerms: jest.fn(),
    completeEmailOnboarding: jest.fn(),
    hasCompletedEmailOnboarding: jest.fn(),
    getOAuthToken: jest.fn(),
    clearAllSessions: jest.fn(),
    getRawDatabase: jest.fn(),
  },
}));

// BACKLOG-2149: handleGetCurrentUser now awaits the db-ready signal when the DB
// is not yet initialized. Mock it; default to "timed out, not ready" so the
// not-initialized path resolves quickly instead of on the real 30s bound.
const mockWhenDbReady = jest.fn().mockResolvedValue({ ready: false, timedOut: true });
jest.mock("../services/initializationBroadcaster", () => ({
  initializationBroadcaster: {
    whenDbReady: mockWhenDbReady,
    broadcast: jest.fn(),
    getCurrentStage: jest.fn().mockReturnValue({ stage: "idle" }),
    setWindow: jest.fn(),
    reset: jest.fn(),
  },
}));

// Mock sessionService
const mockLoadSession = jest.fn();
const mockClearSession = jest.fn();
const mockUpdateSession = jest.fn();
const mockPeekSession = jest.fn();

jest.mock("../services/sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: mockPeekSession,
    loadSession: mockLoadSession,
    clearSession: mockClearSession,
    updateSession: mockUpdateSession,
  },
}));

// Mock sessionSecurityService
const mockCheckSessionValidity = jest.fn();
const mockCleanupSession = jest.fn();

jest.mock("../services/sessionSecurityService", () => ({
  __esModule: true,
  default: {
    checkSessionValidity: mockCheckSessionValidity,
    recordActivity: jest.fn(),
    cleanupSession: mockCleanupSession,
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
const mockLogInfo = jest.fn();
const mockLogWarn = jest.fn();

jest.mock("../services/logService", () => ({
  __esModule: true,
  default: {
    debug: jest.fn(),
    info: mockLogInfo,
    warn: mockLogWarn,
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
  setUser: jest.fn(),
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

import { registerSessionHandlers, resetUserActivityThrottleForTests } from "../handlers/sessionHandlers";

// Helper to create a mock session object
function createMockSession(overrides: Record<string, unknown> = {}) {
  return {
    sessionToken: "test-session-token",
    user: {
      id: "user-123",
      email: "test@example.com",
      first_name: "Test",
      last_name: "User",
      display_name: "Test User",
      avatar_url: null,
      oauth_provider: "google",
      oauth_id: "oauth-123",
      subscription_tier: "free",
      subscription_status: "trial",
      trial_ends_at: null,
      terms_accepted_at: "2024-01-01T00:00:00Z",
      terms_version_accepted: "1.0",
      privacy_policy_accepted_at: "2024-01-01T00:00:00Z",
      privacy_policy_version_accepted: "1.0",
    },
    subscription: null,
    provider: "google",
    supabaseTokens: {
      access_token: "test-access-token",
      refresh_token: "test-refresh-token",
    },
    ...overrides,
  };
}

// Helper to create a mock DB user
function createMockDbUser(overrides: Record<string, unknown> = {}) {
  return {
    id: "user-123",
    email: "test@example.com",
    first_name: "Test",
    last_name: "User",
    display_name: "Test User",
    avatar_url: null,
    oauth_provider: "google",
    oauth_id: "oauth-123",
    subscription_tier: "free",
    subscription_status: "trial",
    trial_ends_at: null,
    terms_accepted_at: "2024-01-01T00:00:00Z",
    terms_version_accepted: "1.0",
    privacy_policy_accepted_at: "2024-01-01T00:00:00Z",
    privacy_policy_version_accepted: "1.0",
    created_at: "2024-01-01T00:00:00Z",
    last_login_at: "2024-01-01T00:00:00Z",
    ...overrides,
  };
}

/**
 * Sets up the standard mocks for a returning user with a cached session.
 * This mimics Phase 3 (loading-auth) of the LoadingOrchestrator.
 */
function setupReturningUserMocks(session = createMockSession()) {
  mockDbIsInitialized.mockReturnValue(true);
  mockLoadSession.mockResolvedValue(session);
  mockDbValidateSession.mockResolvedValue(
    createMockDbUser({ created_at: "2024-01-01T00:00:00Z", last_login_at: "2024-01-01T00:00:00Z" })
  );
  mockCheckSessionValidity.mockResolvedValue({ valid: true });
  mockSetSession.mockResolvedValue({ error: null });
  mockGetAuthUserId.mockReturnValue("user-123");
  mockDbGetUserById.mockResolvedValue(createMockDbUser());
  // Cloud user fetch (TASK-1809) -- return valid user
  mockGetUserById.mockResolvedValue(createMockDbUser());
}


import { installCloudOnHereReader, resetCloudOnHereReaderForTests } from "../services/windowLock/holdRules";
import { isWindowLocked, setWindowLocked } from "../services/windowLock/lockState";
import { resetHoldTriggersForTests } from "../services/windowLock/holdTriggers";

describe("BACKLOG-4274 L2a: get-current-user locks a due hold session", () => {
  const handlers: Record<string, (...args: unknown[]) => Promise<unknown>> = {};
  const realPlatform = process.platform;
  let cloudOn = true;
  const now = Date.now();
  const sqlite = (ms: number) => new Date(ms).toISOString().replace("T", " ").slice(0, 19);
  const freshRow = { user_id: "user-123", created_at: sqlite(now - 3600_000), last_accessed_at: sqlite(now), expires_at: new Date(now + 20 * 3600_000).toISOString() };

  beforeAll(() => {
    registerSessionHandlers();
    for (const [channel, handler] of mockIpcHandle.mock.calls) handlers[channel] = handler;
  });
  beforeEach(() => {
    jest.clearAllMocks();
    Object.defineProperty(process, "platform", { value: "darwin", configurable: true });
    setWindowLocked(false);
    resetHoldTriggersForTests();
    resetCloudOnHereReaderForTests();
    cloudOn = true;
    installCloudOnHereReader(() => cloudOn);
    mockUpdateSession.mockResolvedValue(true);
  });
  afterEach(() => {
    Object.defineProperty(process, "platform", { value: realPlatform, configurable: true });
    setWindowLocked(false);
  });

  const nothingDeleted = () => {
    expect(mockDbValidateSession).not.toHaveBeenCalled();
    expect(mockClearSession).not.toHaveBeenCalled();
    expect(mockDbDeleteSession).not.toHaveBeenCalled();
  };

  it("G1 stored lock marker: locked, nothing validated or deleted", async () => {
    setupReturningUserMocks(createMockSession({ backgroundHold: true, lockedAt: now - 3600_000, lockReason: "idle", windowAuthorizedAt: now - 3600_000, lastInputAt: now - 60_000 }));
    mockDbGetSessionTimes.mockReturnValue(freshRow);
    const result = (await handlers["auth:get-current-user"]()) as { success: boolean };
    expect(result.success).toBe(false);
    expect(isWindowLocked()).toBe(true);
    nothingDeleted();
  });

  it("G2 hold, row expired: locked, nothing deleted", async () => {
    setupReturningUserMocks(createMockSession({ windowAuthorizedAt: now - 3600_000, lastInputAt: now - 60_000 }));
    mockDbGetSessionTimes.mockReturnValue({ ...freshRow, expires_at: new Date(now - 60_000).toISOString() });
    const result = (await handlers["auth:get-current-user"]()) as { success: boolean };
    expect(result.success).toBe(false);
    expect(isWindowLocked()).toBe(true);
    nothingDeleted();
  });

  it("G3 Keepr Cloud off: today's path runs (validateSession), not locked", async () => {
    cloudOn = false;
    setupReturningUserMocks(createMockSession({ lockedAt: now - 3600_000 }));
    mockDbGetSessionTimes.mockReturnValue(freshRow);
    await handlers["auth:get-current-user"]();
    expect(isWindowLocked()).toBe(false);
    expect(mockDbValidateSession).toHaveBeenCalled();
  });

  it("G4 Windows: today's path runs, not locked", async () => {
    Object.defineProperty(process, "platform", { value: "win32", configurable: true });
    setupReturningUserMocks(createMockSession({ backgroundHold: true, lockedAt: now - 3600_000 }));
    mockDbGetSessionTimes.mockReturnValue(freshRow);
    await handlers["auth:get-current-user"]();
    expect(isWindowLocked()).toBe(false);
    expect(mockDbValidateSession).toHaveBeenCalled();
  });
});
