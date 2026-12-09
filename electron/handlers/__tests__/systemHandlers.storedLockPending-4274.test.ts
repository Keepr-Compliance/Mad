/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): a sign-in that waited for the database (pending) is
 * drained when the database opens. On a Mac, the session stored on disk is
 * read first — past the pending sign-in's wait — and its window-lock state
 * applied BEFORE the drain.
 *
 * Q1  A stored with a lock marker, B pending, the window not locked in memory:
 *     B dropped, nothing provisioned or written, A's file untouched, locked.
 * Q2  the same with the stored read failing: B dropped.
 * Q3  A stored as a hold session whose idle limit passed, no marker: B dropped, locked.
 * Q4  A stored as a hold session whose 24 h passed, no marker: B dropped, locked.
 * Q5  A stored, not locked and not due: B provisioned and written as today.
 * Q6  A stored without the hold flag (not a Keepr Cloud session): B as today.
 * Q7  Windows, A stored with a lock marker: B as today.
 * Q8  the stored state is read before the drain (call order).
 * Harness copied from systemHandlers.lockedPendingUser-4274.test.ts.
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
  /** BACKLOG-4274 (L2a): what the read past the sign-in wait answers (the previous session on disk). */
  previous?: { status: string; session?: Record<string, unknown> } | "throws";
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
  const mockPeekPrevious = jest.fn(async () => {
    if (options.previous === "throws") throw new Error("read failed");
    return options.previous ?? { status: "none" };
  });
  const mockUpdateSession = jest.fn().mockResolvedValue(true);
  const mockClearSession = jest.fn().mockResolvedValue(true);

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
      peekPreviousSessionForLockDecision: mockPeekPrevious,
      updateSession: mockUpdateSession,
      clearSession: mockClearSession,
      peekSession: jest.fn().mockResolvedValue(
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
    mockPeekPrevious,
    mockUpdateSession,
    mockClearSession,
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


const NOW = Date.now();
const HOLD_A = {
  user: STORED_A,
  sessionToken: "t-a",
  backgroundHold: true,
  windowAuthorizedAt: NOW - 60 * 60 * 1000,
  createdAt: NOW - 60 * 60 * 1000,
  lastInputAt: NOW - 60 * 1000,
};
const realPlatform = process.platform;

describe("BACKLOG-4274 L2a: the stored lock state is applied before a pending sign-in drains", () => {
  beforeEach(() => {
    jest.resetModules();
    Object.defineProperty(process, "platform", { value: "darwin", configurable: true });
  });
  afterAll(() => Object.defineProperty(process, "platform", { value: realPlatform, configurable: true }));

  function dropped(h: ReturnType<typeof setup>) {
    expect(h.mockProvisionDeepLinkSignIn).not.toHaveBeenCalled();
    expect(h.mockSaveSession).not.toHaveBeenCalled();
    expect(h.mockClearSession).not.toHaveBeenCalled();
    expect(h.mockUpdateSession.mock.calls.filter((c) => !("lockedAt" in (c[0] as object)))).toEqual([]);
  }

  it("Q1 stored lock marker, B pending, memory unlocked: B dropped, A untouched, locked", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true,
      previous: { status: "ok", session: { ...HOLD_A, lockedAt: NOW - 1000, lockReason: "idle" } } });
    await h.initHandler();
    dropped(h);
    expect(h.isLocked()).toBe(true);
  });

  it("Q2 the stored read fails: B dropped", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true, previous: "throws" });
    await h.initHandler();
    dropped(h);
  });

  it("Q3 stored hold session, idle limit passed, no marker: B dropped, locked", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true,
      previous: { status: "ok", session: { ...HOLD_A, lastInputAt: NOW - 2 * 60 * 60 * 1000 } } });
    await h.initHandler();
    dropped(h);
    expect(h.isLocked()).toBe(true);
  });

  it("Q4 stored hold session, 24 h passed, no marker: B dropped, locked", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true,
      previous: { status: "ok", session: { ...HOLD_A, windowAuthorizedAt: NOW - 25 * 60 * 60 * 1000 } } });
    await h.initHandler();
    dropped(h);
    expect(h.isLocked()).toBe(true);
  });

  it("Q5 stored hold session not locked and not due: B provisioned and written as today", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true,
      previous: { status: "ok", session: HOLD_A } });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(PENDING_B);
    expect(h.mockSaveSession).toHaveBeenCalledTimes(1);
    expect(h.isLocked()).toBe(false);
  });

  it("Q6 stored session without the hold flag, even with old times: B as today", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true,
      previous: { status: "ok", session: { user: STORED_A, sessionToken: "t-a", createdAt: NOW - 30 * 60 * 60 * 1000 } } });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(PENDING_B);
    expect(h.isLocked()).toBe(false);
  });

  it("Q7 Windows, stored lock marker: B as today, the stored file is not read", async () => {
    Object.defineProperty(process, "platform", { value: "win32", configurable: true });
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true,
      previous: { status: "ok", session: { ...HOLD_A, lockedAt: NOW } } });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(PENDING_B);
    expect(h.mockPeekPrevious).not.toHaveBeenCalled();
    expect(h.isLocked()).toBe(false);
  });

  it("Q8 the stored state is read before the drain", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true,
      previous: { status: "ok", session: HOLD_A } });
    await h.initHandler();
    expect(h.mockPeekPrevious).toHaveBeenCalledTimes(1);
    expect(h.mockPeekPrevious.mock.invocationCallOrder[0]).toBeLessThan(h.mockProvisionDeepLinkSignIn.mock.invocationCallOrder[0]);
  });

  // Security review finding 3: every answer of the read past the wait.
  it("Q9 stored file unreadable, B pending: B dropped, nothing written, locked", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, storedUnreadable: true, previous: { status: "unreadable" } });
    await h.initHandler();
    dropped(h);
    expect(h.isLocked()).toBe(true);
  });

  it("Q10 stored file unreadable, the same account pending: dropped too (the stored account cannot be read)", async () => {
    const h = setup({ pendingUser: PENDING_A, createdLocalUser: LOCAL_A, authSession: { ...AUTH, userId: "supabase-a" }, storedUnreadable: true, previous: { status: "unreadable" } });
    await h.initHandler();
    dropped(h);
    expect(h.isLocked()).toBe(true);
  });

  it("Q11 no stored file (never signed in, or signed out), B pending: B provisioned and written as today", async () => {
    const h = setup({ pendingUser: PENDING_B, createdLocalUser: LOCAL_B, authSession: AUTH, previous: { status: "none" } });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(PENDING_B);
    expect(h.mockSaveSession).toHaveBeenCalledTimes(1);
    expect(h.isLocked()).toBe(false);
  });

  it("Q12 stored file unreadable, nothing pending: no lock (today's start: the file is removed at the first read)", async () => {
    const h = setup({ pendingUser: null, previous: { status: "unreadable" } });
    await h.initHandler();
    expect(h.isLocked()).toBe(false);
    expect(h.mockProvisionDeepLinkSignIn).not.toHaveBeenCalled();
  });

  // BACKLOG-4277 merged: the locked account is matched by the stored user's id only. Stored user V keeps
  // the account id A in oauth_id (a local id that never became the account id). The stored file carries a
  // lock marker; memory is unlocked, so the stored-state decision locks before the drain.
  const STORED_V = { id: "local-v", email: "v@example.com", oauth_id: "supabase-a" };
  const HOLD_V_LOCKED = { ...HOLD_A, user: STORED_V, lockedAt: NOW - 1000, lockReason: "idle" };
  const refusalLogged = () =>
    mockDeferredDbLog.warn.mock.calls.filter((c) => c[0] === "Pending deep link user dropped: the window is locked").map((c) => (c[2] as { refusal: string }).refusal);

  it("Q13 stored V locked, V's account readable, pending account = V's oauth_id only: dropped as another account", async () => {
    mockDeferredDbLog.warn.mockClear();
    const h = setup({ pendingUser: PENDING_A, createdLocalUser: LOCAL_A, authSession: { ...AUTH, userId: "supabase-a" },
      storedUser: STORED_V, previous: { status: "ok", session: HOLD_V_LOCKED } });
    await h.initHandler();
    dropped(h);
    expect(h.isLocked()).toBe(true);
    expect(refusalLogged()).toEqual(["other_account"]);
  });

  it("Q14 the same while the sign-in wait makes the stored account unreadable (production drain): dropped, account unknown", async () => {
    mockDeferredDbLog.warn.mockClear();
    const h = setup({ pendingUser: PENDING_A, createdLocalUser: LOCAL_A, authSession: { ...AUTH, userId: "supabase-a" },
      storedUnreadable: true, previous: { status: "ok", session: HOLD_V_LOCKED } });
    await h.initHandler();
    dropped(h);
    expect(h.isLocked()).toBe(true);
    expect(refusalLogged()).toEqual(["account_unknown"]);
  });

  it("Q15 control: stored V locked and readable, pending V's own id: goes on (provisioned), still locked", async () => {
    mockDeferredDbLog.warn.mockClear();
    const pendingV = { ...PENDING_A, supabaseId: "local-v", email: "v@example.com" };
    const h = setup({ pendingUser: pendingV, createdLocalUser: { ...LOCAL_A, id: "local-v" }, authSession: { ...AUTH, userId: "local-v" },
      storedUser: STORED_V, previous: { status: "ok", session: HOLD_V_LOCKED } });
    await h.initHandler();
    expect(h.mockProvisionDeepLinkSignIn).toHaveBeenCalledWith(pendingV);
    expect(h.isLocked()).toBe(true);
    expect(refusalLogged()).toEqual([]);
  });
});

export {};
