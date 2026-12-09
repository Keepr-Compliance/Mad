/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3p) N14: the deferred-database sign-in save (systemHandlers
 * persistSessionForUser) starts the portal revoke too, with the saved token, and only when the
 * save succeeded. Harness copied from systemHandlers.staleWindow-3555.test.ts; the only change is
 * an electron.net whose fetch records its calls.
 */

const mockNetFetch = jest.fn();

// BACKLOG-3555 S1-S3: unlike the session and license 3555 suites, this harness MOCKS the
// initializationBroadcaster (whenDbReady -> ready). The persist path under test never calls
// whenDbReady; the store and saveSignInSession here are the real signInState module.
// BACKLOG-3322: user + session rows come from provisionDeepLinkSignIn (mocked here; real-driver
// controls in deepLinkProvisioningAtomicity-3322). The facade's createUser/createSession throw.
// Makes this file a module: the 2173b harness it is built from declares the same top-level names as a global script.
export {};

interface RegisteredHandlers {
  [channel: string]: (...args: unknown[]) => unknown;
}

// pii-allow-uuid: invented fixture id, not from any live row
const TEST_USER_ID = "00000000-0000-4000-8000-000000000001";

function setup(options: {
  pendingUser: unknown;
  existingLocalUser?: unknown; // returned by getUserByEmail/getUserByOAuthId (pre-creation)
  createdLocalUser?: unknown; // returned by getUserById after createUser
  authSession?: unknown;
}) {
  const registered: RegisteredHandlers = {};

  const mockCreateSession = jest.fn().mockRejectedValue(new Error("facade createSession must not be called"));
  const mockSaveSession = jest.fn().mockResolvedValue(true);
  const mockGetSessionExpirationMs = jest.fn(() => 24 * 60 * 60 * 1000);

  const mockGetUserByEmail = jest.fn().mockResolvedValue(options.existingLocalUser ?? null);
  const mockGetUserByOAuthId = jest.fn().mockResolvedValue(options.existingLocalUser ?? null);
  const mockCreateUser = jest.fn().mockRejectedValue(new Error("facade createUser must not be called"));
  const mockProvisionDeepLinkSignIn = jest.fn().mockResolvedValue({
    user: options.existingLocalUser ?? options.createdLocalUser ?? null,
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
    net: { fetch: (...a: unknown[]) => mockNetFetch(...a), isOnline: () => true },
  }));

  jest.doMock("../../services/logService", () => ({
    __esModule: true,
    default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
  }));

  jest.doMock("../../services/databaseEncryptionService", () => ({
    databaseEncryptionService: { hasKeyStore: jest.fn().mockReturnValue(true) },
  }));

  jest.doMock("../authHandlers", () => ({
    initializeDatabase: jest.fn().mockResolvedValue(undefined),
  }));

  // The REAL store (main.ts re-exports it): a mocked drain could not tell a flag
  // set by setPendingDeepLinkUser from one set by hand.
  jest.doMock("../../main", () => {
    // Resolved NOW, inside the isolated registry: a lazy require at call time would
    // load a second copy of the module and drain a different store.
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    return { getAndClearPendingDeepLinkUser: require("../../services/signInState").getAndClearPendingDeepLinkUser };
  });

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

  jest.doMock("../../services/loginProvisioningService", () => ({
    provisionDeepLinkSignIn: mockProvisionDeepLinkSignIn,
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
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  let gen: any = null;
  jest.isolateModules(() => {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { registerSystemHandlers } = require("../systemHandlersCompat");
    registerSystemHandlers();
    initHandler = registered["system:initialize-secure-storage"] as () => Promise<unknown>;
    gen = require("../../services/signInState");
  });

  return {
    gen,
    initHandler,
    mockCreateSession,
    mockSaveSession,
    mockCreateUser,
    mockGetUserById,
    mockGetAuthSession,
    mockProvisionDeepLinkSignIn,
  };
}

describe("BACKLOG-4274 N14: the deferred persist starts the revoke after a successful save", () => {
  beforeEach(() => {
    jest.resetModules();
    mockNetFetch.mockReset();
    mockNetFetch.mockResolvedValue({ status: 200, json: async () => ({ revoked: 1 }) });
    delete process.env.BROKER_PORTAL_URL;
  });
  const pendingUser = { supabaseId: TEST_USER_ID, email: "new-user@example.com", displayName: "Test", provider: "google", subscriptionTier: "free", subscriptionStatus: "trial" };
  const createdLocalUser = { id: TEST_USER_ID, email: "new-user@example.com", oauth_provider: "google", subscription_tier: "free", subscription_status: "trial" };
  const authSession = { userId: TEST_USER_ID, accessToken: "drained-saved-access-token", refreshToken: "drained-refresh-token" };

  it("session written: one revoke request with the saved token", async () => {
    const s = setup({ pendingUser, existingLocalUser: null, createdLocalUser, authSession });
    s.gen.setPendingDeepLinkUser(pendingUser);
    await s.initHandler();
    expect(s.mockSaveSession).toHaveBeenCalledTimes(1);
    expect(s.mockSaveSession.mock.calls[0][0].supabaseTokens.access_token).toBe("drained-saved-access-token");
    expect(mockNetFetch).toHaveBeenCalledTimes(1);
    expect(mockNetFetch.mock.calls[0][0]).toBe("https://app.keeprcompliance.com/api/desktop/revoke-other-sessions");
    expect(mockNetFetch.mock.calls[0][1].headers).toEqual({ Authorization: "Bearer drained-saved-access-token" });
  });

  it("session not written: no revoke request", async () => {
    const s = setup({ pendingUser, existingLocalUser: null, createdLocalUser, authSession });
    s.mockSaveSession.mockResolvedValue(false);
    s.gen.setPendingDeepLinkUser(pendingUser);
    await s.initHandler();
    expect(s.mockSaveSession).toHaveBeenCalledTimes(4);
    expect(mockNetFetch).not.toHaveBeenCalled();
  });
});
