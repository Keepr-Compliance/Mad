/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3) check 4: `system:initialize-secure-storage` drains a
 * pending deep-link sign-in (one that arrived before the database opened).
 * While the window is locked, a pending sign-in for an account other than the
 * locked one is dropped: nothing is provisioned and no session is written.
 * Not locked: exactly as before (the deferredDbSessionPersist suite).
 *
 * Harness copied from systemHandlers.deferredDbSessionPersist.test.ts (same
 * mocks), plus `sessionService.peekSession` (the stored account) and the real
 * lockState module, set inside the same isolated module registry.
 */

const mockDeferredDbLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };

interface RegisteredHandlers {
  [channel: string]: (...args: unknown[]) => unknown;
}


function setup(options: {
  pendingUser: unknown;
  existingLocalUser?: unknown; // returned by getUserByEmail/getUserByOAuthId (pre-creation)
  createdLocalUser?: unknown; // returned by getUserById after createUser
  authSession?: unknown;
  saveResult?: boolean;
  /** BACKLOG-4274: lock the window before the handler runs, as this stored account. */
  locked?: boolean;
  storedUser?: { id: string; email: string; oauth_id?: string };
  /** peekSession answers "unreadable" — what setPendingDeepLinkUser's awaiting-write flag makes it answer. */
  storedUnreadable?: boolean;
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
      // BACKLOG-4274: the locked account, read by the lock check (peek never deletes).
      peekSession: jest.fn().mockResolvedValue(
        options.storedUnreadable
          ? { status: "unreadable" }
          : options.storedUser
            ? { status: "ok", session: { user: options.storedUser, sessionToken: "t" } }
            : { status: "none" },
      ),
      // BACKLOG-4274 (L2b): the stored-lock read at database open answers what the stored file holds.
      peekPreviousSessionForLockDecision: jest.fn().mockResolvedValue(
        options.storedUnreadable
          ? { status: "unreadable" }
          : options.storedUser
            ? { status: "ok", session: { user: options.storedUser, sessionToken: "t" } }
            : { status: "none" },
      ),
    },
  }));

  let initHandler!: () => Promise<unknown>;
  let isLocked: () => boolean = () => false;
  jest.isolateModules(() => {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { registerSystemHandlers } = require("../systemHandlersCompat");
    registerSystemHandlers();
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const lockState = require("../../services/windowLock/lockState");
    lockState.setWindowLocked(options.locked === true);
    isLocked = () => lockState.isWindowLocked();
    initHandler = registered["system:initialize-secure-storage"] as () => Promise<unknown>;
  });

  return {
    isLocked: () => isLocked(),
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


const PENDING_B = {
  supabaseId: "supabase-b",
  email: "b@example.com",
  provider: "google",
  subscriptionTier: "free",
  subscriptionStatus: "trial",
};
const PENDING_A = { ...PENDING_B, supabaseId: "supabase-a", email: "a@example.com" };
// BACKLOG-4274 (L3b): the users_local row provisionDeepLinkLogin writes (id and oauth_id = the Supabase id).
const STORED_A = { id: "supabase-a", email: "a@example.com", oauth_id: "supabase-a" };
const LOCAL_B = { id: "supabase-b", email: "b@example.com", oauth_provider: "google", subscription_tier: "free", subscription_status: "trial" };
const LOCAL_A = { ...LOCAL_B, id: "local-a", email: "a@example.com" };
const AUTH = { userId: "supabase-b", accessToken: "at", refreshToken: "rt" };

describe("BACKLOG-4274 check 4: a pending sign-in drained while the window is locked", () => {
  beforeEach(() => {
    jest.resetModules();
  });

  it("locked as A, pending B: nothing is provisioned or written; still locked", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, locked: true, storedUser: STORED_A });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).not.toHaveBeenCalled();
    expect(h.mockSaveSession).not.toHaveBeenCalled();
    expect(h.isLocked()).toBe(true);
  });

  it("locked as A, pending A, stored account readable: provisioned and written as before (no unlock here)", async () => {
    const h = setup({ pendingUser: PENDING_A, createdLocalUser: LOCAL_A, authSession: { ...AUTH, userId: "supabase-a" }, locked: true, storedUser: STORED_A });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(PENDING_A);
    expect(h.mockSaveSession).toHaveBeenCalledTimes(1);
    expect(h.isLocked()).toBe(true);
  });

  it("BACKLOG-4274 (L3b): locked as A, pending user with another id but A's e-mail: dropped", async () => {
    const sameEmail = { ...PENDING_B, email: "a@example.com" };
    const h = setup({ pendingUser: sameEmail, createdLocalUser: LOCAL_B, authSession: AUTH, locked: true, storedUser: STORED_A });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).not.toHaveBeenCalled();
    expect(h.mockSaveSession).not.toHaveBeenCalled();
    expect(h.isLocked()).toBe(true);
  });

  it("locked, stored account unreadable (the awaiting-write flag a pending sign-in sets): dropped, fail closed", async () => {
    const h = setup({ pendingUser: PENDING_A, createdLocalUser: LOCAL_A, authSession: { ...AUTH, userId: "supabase-a" }, locked: true, storedUnreadable: true });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).not.toHaveBeenCalled();
    expect(h.mockSaveSession).not.toHaveBeenCalled();
  });

  it("control: not locked, pending B is provisioned and written (today's behaviour)", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, locked: false, storedUser: STORED_A });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(PENDING_B);
    expect(h.mockSaveSession).toHaveBeenCalledTimes(1);
  });
});

export {};
