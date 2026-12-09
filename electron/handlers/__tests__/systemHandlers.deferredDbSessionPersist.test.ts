/**
 * @jest-environment node
 *
 * System Handlers — deferred-DB deep-link session persistence (BACKLOG-2173b)
 *
 * LAUNCH BLOCKER root cause: on a fresh macOS profile, the deep-link OAuth
 * callback in main.ts fires BEFORE the local DB is initialized (onboarding
 * order is login -> phone-type -> secure-storage[DB init] -> ... ->
 * permissions). main.ts's session-save block only runs in the
 * `databaseService.isInitialized()` branch; the deferred branch just calls
 * setPendingDeepLinkUser() and never persists a session. When the DB later
 * initializes, this file's pending-deep-link-user handler creates the SQLite
 * user but (pre-fix) never called sessionService.saveSession() -- so
 * session.json was never written. The session lived ONLY in the Supabase
 * SDK's in-memory storage adapter and was lost the instant BACKLOG-2173's
 * app.relaunch() restarted the process for the FDA grant, dumping the user
 * to a failed login screen instead of the dashboard.
 *
 * This pins the fix: once the pending deep-link user is created/confirmed in
 * the now-initialized DB, the handler persists a durable session (SQLite
 * session row + encrypted session.json with supabaseTokens) using the
 * Supabase auth session already established by main.ts's setSession() call.
 *
 * systemHandlers.ts has module-level isInitializing/initializationComplete
 * guards, so each test isolates the module fresh via jest.isolateModules().
 *
 * BACKLOG-3322: the user row and the session row are now provisioned by
 * `provisionDeepLinkSignIn` (one transaction; its own real-driver controls are
 * deepLinkProvisioningAtomicity-3322). Here it is mocked to resolve the user
 * and its session token, and the facade's createUser/createSession THROW, so a
 * regression back to inline facade writes goes red rather than passing.
 */

const mockDeferredDbLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };

interface RegisteredHandlers {
  [channel: string]: (...args: unknown[]) => unknown;
}

const TEST_USER_ID = "550e8400-e29b-41d4-a716-446655440000";

function setup(options: {
  pendingUser: unknown;
  existingLocalUser?: unknown; // returned by getUserByEmail/getUserByOAuthId (pre-creation)
  createdLocalUser?: unknown; // returned by getUserById after createUser
  authSession?: unknown;
  saveResult?: boolean;
}) {
  const registered: RegisteredHandlers = {};

  // BACKLOG-3322: the drain must not write through the facade any more.
  const mockCreateSession = jest.fn().mockRejectedValue(new Error("facade createSession must not be called"));
  const mockSaveSession = jest.fn().mockResolvedValue((options as { saveResult?: boolean }).saveResult ?? true);
  const mockGetSessionExpirationMs = jest.fn(() => 24 * 60 * 60 * 1000);

  const mockGetUserByEmail = jest.fn().mockResolvedValue(options.existingLocalUser ?? null);
  const mockGetUserByOAuthId = jest.fn().mockResolvedValue(options.existingLocalUser ?? null);
  const mockCreateUser = jest.fn().mockRejectedValue(new Error("facade createUser must not be called"));
  const provisionedUser = options.existingLocalUser ?? options.createdLocalUser ?? null;
  const mockProvisionDeepLinkSignIn = jest.fn().mockResolvedValue({
    user: provisionedUser,
    sessionToken: "sqlite-session-token-abc",
    isNewUser: !options.existingLocalUser,
  });
  const mockGetUserById = jest
    .fn()
    .mockResolvedValue(options.createdLocalUser ?? options.existingLocalUser ?? null);

  const mockGetAuthSession = jest.fn().mockResolvedValue(options.authSession ?? null);

  jest.doMock("electron", () => ({
    ipcMain: {
      handle: (channel: string, handler: (...a: unknown[]) => unknown) => {
        registered[channel] = handler;
      },
      on: jest.fn(),
    },
    shell: { openExternal: jest.fn() },
    BrowserWindow: jest.fn(),
  }));

  jest.doMock("../../services/logService", () => ({
    __esModule: true,
    default: mockDeferredDbLog,
  }));

  jest.doMock("../../services/databaseEncryptionService", () => ({
    databaseEncryptionService: { hasKeyStore: jest.fn().mockReturnValue(true) },
  }));

  jest.doMock("../authHandlers", () => ({
    initializeDatabase: jest.fn().mockResolvedValue(undefined),
  }));

  jest.doMock("../../main", () => ({
    getAndClearPendingDeepLinkUser: jest.fn().mockReturnValue(options.pendingUser),
  }));

  jest.doMock("../../workers/contactWorkerPool", () => ({
    initializePool: jest.fn().mockResolvedValue(undefined),
  }));

  jest.doMock("../../services/db/core/dbConnection", () => ({
    getDbPath: jest.fn().mockReturnValue(null),
    getEncryptionKey: jest.fn().mockReturnValue(null),
  }));

  jest.doMock("../../services/initializationBroadcaster", () => ({
    initializationBroadcaster: {
      broadcast: jest.fn(),
      getCurrentStage: jest.fn().mockReturnValue({ stage: "idle" }),
      whenDbReady: jest.fn().mockResolvedValue({ ready: true, timedOut: false }),
      setWindow: jest.fn(),
      reset: jest.fn(),
    },
  }));

  jest.doMock("../../services/permissionService", () => ({ default: {} }));
  jest.doMock("../../services/connectionStatusService", () => ({ default: {} }));
  jest.doMock("../../services/macOSPermissionHelper", () => ({ default: {} }));
  jest.doMock("../../services/failureLogService", () => ({
    __esModule: true,
    // BACKLOG-3319: a successful init now schedules initialize() via setImmediate.
    default: { log: jest.fn(), initialize: jest.fn().mockResolvedValue(undefined) },
  }));

  jest.doMock("../../services/databaseService", () => ({
    __esModule: true,
    default: {
      isInitialized: jest.fn().mockReturnValue(true),
      getUserByEmail: mockGetUserByEmail,
      getUserByOAuthId: mockGetUserByOAuthId,
      createUser: mockCreateUser,
      getUserById: mockGetUserById,
      createSession: mockCreateSession,
    },
  }));

  const mockRecordDeepLinkSignInFailure = jest.fn();
  jest.doMock("../../services/loginProvisioningService", () => ({
    provisionDeepLinkSignIn: mockProvisionDeepLinkSignIn,
    recordDeepLinkSignInFailure: mockRecordDeepLinkSignInFailure,
  }));

  jest.doMock("../../services/supabaseService", () => ({
    __esModule: true,
    default: {
      getAuthSession: mockGetAuthSession,
      getUserById: jest.fn().mockResolvedValue(null),
    },
  }));

  jest.doMock("../../services/sessionService", () => ({
    __esModule: true,
    default: {
      saveSession: mockSaveSession,
      getSessionExpirationMs: mockGetSessionExpirationMs,
      // BACKLOG-4274 (L2b): the stored-lock read at database open (no stored session).
      peekPreviousSessionForLockDecision: jest.fn().mockResolvedValue({ status: "none" }),
    },
  }));

  let initHandler!: () => Promise<unknown>;
  jest.isolateModules(() => {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { registerSystemHandlers } = require("../systemHandlersCompat");
    registerSystemHandlers();
    initHandler = registered["system:initialize-secure-storage"] as () => Promise<unknown>;
  });

  return {
    initHandler,
    mockCreateSession,
    mockSaveSession,
    mockCreateUser,
    mockGetUserById,
    mockGetAuthSession,
    mockProvisionDeepLinkSignIn,
    mockRecordDeepLinkSignInFailure,
  };
}

describe("systemHandlers — deferred-DB deep-link session persistence (BACKLOG-2173b)", () => {
  beforeEach(() => {
    jest.resetModules();
  });

  it("new pending user (first login on fresh profile): creates local user AND persists session with Supabase tokens", async () => {
    const pendingUser = {
      supabaseId: TEST_USER_ID,
      email: "new-user@example.com",
      displayName: "New User",
      provider: "google",
      subscriptionTier: "free",
      subscriptionStatus: "trial",
    };
    const createdLocalUser = {
      id: TEST_USER_ID,
      email: "new-user@example.com",
      oauth_provider: "google",
      subscription_tier: "free",
      subscription_status: "trial",
    };
    const authSession = {
      userId: TEST_USER_ID,
      accessToken: "supabase-access-token",
      refreshToken: "supabase-refresh-token",
    };

    const {
      initHandler,
      mockCreateUser,
      mockCreateSession,
      mockSaveSession,
      mockProvisionDeepLinkSignIn,
      mockRecordDeepLinkSignInFailure,
    } = setup({
      pendingUser,
      existingLocalUser: null,
      createdLocalUser,
      authSession,
    });

    await initHandler();

    // BACKLOG-3340: a drained sign-in that provisions records no failure.
    expect(mockRecordDeepLinkSignInFailure).not.toHaveBeenCalled();

    // BACKLOG-3322: user + session rows come from the one provisioning call.
    expect(mockProvisionDeepLinkSignIn).toHaveBeenCalledTimes(1);
    expect(mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(pendingUser);
    expect(mockCreateUser).not.toHaveBeenCalled();
    expect(mockCreateSession).not.toHaveBeenCalled();
    expect(mockSaveSession).toHaveBeenCalledTimes(1);
    const savedSession = mockSaveSession.mock.calls[0][0];
    expect(savedSession.supabaseTokens).toEqual({
      access_token: "supabase-access-token",
      refresh_token: "supabase-refresh-token",
    });
    expect(savedSession.sessionToken).toBe("sqlite-session-token-abc");
    expect(savedSession.provider).toBe("google");
  });

  it("pending user that already exists locally: still persists a session (idempotent re-login case)", async () => {
    const pendingUser = {
      supabaseId: TEST_USER_ID,
      email: "existing-user@example.com",
      provider: "microsoft",
      subscriptionTier: "pro",
      subscriptionStatus: "active",
    };
    const existingLocalUser = {
      id: TEST_USER_ID,
      email: "existing-user@example.com",
      oauth_provider: "microsoft",
      subscription_tier: "pro",
      subscription_status: "active",
    };
    const authSession = {
      userId: TEST_USER_ID,
      accessToken: "at-2",
      refreshToken: "rt-2",
    };

    const { initHandler, mockCreateUser, mockSaveSession, mockProvisionDeepLinkSignIn } = setup({
      pendingUser,
      existingLocalUser,
      authSession,
    });

    await initHandler();

    expect(mockProvisionDeepLinkSignIn).toHaveBeenCalledTimes(1);
    expect(mockCreateUser).not.toHaveBeenCalled();
    expect(mockSaveSession).toHaveBeenCalledTimes(1);
    expect(mockSaveSession.mock.calls[0][0].supabaseTokens).toEqual({
      access_token: "at-2",
      refresh_token: "rt-2",
    });
  });

  it("no Supabase auth session available: does NOT throw, provisions nothing, does NOT save a session (BACKLOG-3322 Fork D)", async () => {
    const pendingUser = {
      supabaseId: TEST_USER_ID,
      email: "no-session@example.com",
      provider: "google",
    };
    const createdLocalUser = { id: TEST_USER_ID, email: "no-session@example.com", oauth_provider: "google" };

    const { initHandler, mockSaveSession, mockProvisionDeepLinkSignIn, mockCreateUser, mockRecordDeepLinkSignInFailure } = setup({
      pendingUser,
      existingLocalUser: null,
      createdLocalUser,
      authSession: null,
    });

    await expect(initHandler()).resolves.toBeDefined();
    // BACKLOG-3340: the sign-in never completes; one failure entry, for this user.
    expect(mockRecordDeepLinkSignInFailure).toHaveBeenCalledTimes(1);
    expect(mockRecordDeepLinkSignInFailure).toHaveBeenCalledWith(pendingUser, "no_auth_session");
    // No tokens -> no durable session possible -> no user row written either.
    expect(mockProvisionDeepLinkSignIn).not.toHaveBeenCalled();
    expect(mockCreateUser).not.toHaveBeenCalled();
    expect(mockSaveSession).not.toHaveBeenCalled();
  });

  it("no pending user (normal launch, not a deep-link login): does not attempt session persistence via this path", async () => {
    const { initHandler, mockSaveSession, mockCreateUser } = setup({
      pendingUser: null,
    });

    await initHandler();

    expect(mockCreateUser).not.toHaveBeenCalled();
    expect(mockSaveSession).not.toHaveBeenCalled();
  });
});

describe("BACKLOG-3299: persistSessionForUser honours saveSession's boolean", () => {
  const pendingUser = { supabaseId: TEST_USER_ID, email: "p@example.com", provider: "google", subscriptionTier: "free", subscriptionStatus: "trial" };
  const createdLocalUser = { id: TEST_USER_ID, email: "p@example.com", oauth_provider: "google", subscription_tier: "free", subscription_status: "trial" };
  const authSession = { userId: TEST_USER_ID, accessToken: "a", refreshToken: "r" };
  beforeEach(() => { jest.resetModules(); Object.values(mockDeferredDbLog).forEach((f) => f.mockClear()); });
  const msgs = (f: jest.Mock) => f.mock.calls.map((c) => String(c[0]));

  it("P1: write returns false -> no 'Session persisted' line, one error line, IPC still answers", async () => {
    const { initHandler, mockSaveSession } = setup({ pendingUser, existingLocalUser: null, createdLocalUser, authSession, saveResult: false });
    const res = await initHandler();
    // BACKLOG-3322: every write fails here, so 1 attempt + 3 silent retries.
    expect(mockSaveSession).toHaveBeenCalledTimes(4);
    expect(msgs(mockDeferredDbLog.info).filter((m) => m.includes("Session persisted"))).toEqual([]);
    expect(msgs(mockDeferredDbLog.error).filter((m) => /session/i.test(m) && /deferred-DB/.test(m))).toHaveLength(1);
    expect(res).toEqual(expect.objectContaining({ success: true }));
  });

  it("K1: write returns true -> 'Session persisted' once, no persist error", async () => {
    const { initHandler } = setup({ pendingUser, existingLocalUser: null, createdLocalUser, authSession, saveResult: true });
    await initHandler();
    expect(msgs(mockDeferredDbLog.info).filter((m) => m.includes("Session persisted"))).toHaveLength(1);
    expect(msgs(mockDeferredDbLog.error).filter((m) => /deferred-DB/.test(m))).toEqual([]);
  });
});
