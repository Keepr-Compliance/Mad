/**
 * @jest-environment node
 */

/**
 * BACKLOG-4277: session restore decides "same account" from the auth user's
 * own e-mail only, never `user_metadata.email`.
 *
 * Same harness as session-restore-identity-4075.test.ts (REAL
 * databaseService / userDbService / sessionDbService and the shipped
 * schema.sql; the SDK, session.json and side services are doubles), on
 * `openTestDb` (helpers/syncSqliteDriver.ts): the production driver where it
 * loads, `node:sqlite` where it cannot. `pragma` is added for
 * `migrateUserIdForUnification`. The SDK user is an auth-js `User`
 * (`@supabase/auth-js` lib/types.d.ts). Every assertion reads raw SQL.
 */

import * as fs from "fs";
import * as nodePath from "path";

const mockIpcHandle = jest.fn();
jest.mock("electron", () => ({
  ipcMain: { handle: mockIpcHandle },
  shell: { openExternal: jest.fn() },
  app: { getPath: jest.fn(() => "/mock/keepr-4277-never-written"), isPackaged: false },
}));

const mockSetSession = jest.fn();
const mockGetUser = jest.fn();
const mockGetSession = jest.fn();
const mockGetAuthUserId = jest.fn();
jest.mock("../services/supabaseService", () => ({
  __esModule: true,
  default: {
    getClient: () => ({ auth: { setSession: mockSetSession, getUser: mockGetUser, getSession: mockGetSession } }),
    getAuthUserId: mockGetAuthUserId,
    getUserById: jest.fn().mockResolvedValue(null),
    signOut: jest.fn(),
    signOutGlobal: jest.fn(),
    syncTermsAcceptance: jest.fn(),
    completeEmailOnboarding: jest.fn(),
    getPreferences: jest.fn(),
    syncPreferences: jest.fn(),
  },
}));

const mockLoadSession = jest.fn();
const mockClearSession = jest.fn().mockResolvedValue(true);
const mockUpdateSession = jest.fn().mockResolvedValue(true);
jest.mock("../services/sessionService", () => ({
  __esModule: true,
  default: {
    loadSession: mockLoadSession,
    clearSession: mockClearSession,
    updateSession: mockUpdateSession,
    getSessionExpirationMs: () => 24 * 60 * 60 * 1000,
  },
}));

jest.mock("../services/sessionSecurityService", () => ({
  __esModule: true,
  default: {
    checkSessionValidity: jest.fn().mockResolvedValue({ valid: true }),
    recordActivity: jest.fn(),
    cleanupSession: jest.fn(),
  },
}));
jest.mock("../services/databaseEncryptionService", () => {
  const m = {
    initialize: jest.fn(),
    getEncryptionKey: jest.fn().mockResolvedValue("k"),
    isDatabaseEncrypted: jest.fn().mockResolvedValue(false),
    getKeyMetadata: jest.fn().mockResolvedValue({}),
  };
  return { __esModule: true, default: m, databaseEncryptionService: m };
});
// recordInTransaction/recordFailure: SR-C11's re-sign-in runs the real provisioning writer.
jest.mock("../services/auditService", () => ({
  __esModule: true,
  default: { log: jest.fn(), recordInTransaction: jest.fn(() => ({})), recordFailure: jest.fn() },
}));
const mockWarn = jest.fn();
const mockError = jest.fn();
jest.mock("../services/logService", () => ({
  __esModule: true,
  default: { debug: jest.fn(), info: jest.fn(), warn: mockWarn, error: mockError },
}));
/** The handler's outer catch (sessionHandlers.ts "trying Supabase session fallback"). */
const fellBack = () =>
  mockError.mock.calls.filter((c) => String(c[0]).startsWith("Get current user failed")).map((c) => JSON.stringify(c[2]));
jest.mock("../handlers/syncHandlers", () => ({ setSyncUserId: jest.fn() }));
jest.mock("../services/failureLogService", () => ({ __esModule: true, default: { logFailure: jest.fn() } }));
jest.mock("../services/shadowDeltaSyncService", () => ({ maybeStartShadowDeltaSync: jest.fn() }));
jest.mock("@sentry/electron/main", () => ({
  captureException: jest.fn(),
  captureMessage: jest.fn(),
  setUser: jest.fn(),
}));
jest.mock("../constants/legalVersions", () => ({
  CURRENT_TERMS_VERSION: "1.0",
  CURRENT_PRIVACY_POLICY_VERSION: "1.0",
}));

import databaseService from "../services/databaseService";
import { setDb } from "../services/db/core/dbConnection";
import { createUserSync } from "../services/db/userDbService";
import { createSessionSync } from "../services/db/sessionDbService";
import { registerSessionHandlers } from "../handlers/sessionHandlers";
import { markSignInSessionWritten } from "../services/signInState";
import { initializationBroadcaster } from "../services/initializationBroadcaster";
import { openTestDb, type TestDb } from "../services/__tests__/helpers/syncSqliteDriver";

const SCHEMA = fs.readFileSync(nodePath.join(__dirname, "..", "database", "schema.sql"), "utf8");

// Invented ids and addresses.
const V = "42770000-0000-4000-8000-0000000000a1"; // pii-allow-uuid: invented fixture id (the account whose file is on disk)
const N = "42770000-0000-4000-8000-0000000000b1"; // pii-allow-uuid: invented fixture id (the account the SDK holds)
const LEGACY = "42770000-0000-4000-8000-0000000000c9"; // pii-allow-uuid: invented fixture id (pre-1507G local id)
const V_EMAIL = "existing-4277@example.com";
const N_EMAIL = "incoming-4277@example.com";

let db: TestDb;
const handlers: Record<string, () => Promise<{ success: boolean; user?: { id: string }; error?: string }>> = {};

/** auth-js User as the SDK holds it after setSession. */
function sdkUser(id: string, email: string | undefined, metaEmail?: string) {
  return {
    id,
    aud: "authenticated",
    role: "authenticated",
    email,
    app_metadata: { provider: "azure", providers: ["azure"] },
    user_metadata: { full_name: "Fixture Person", ...(metaEmail === undefined ? {} : { email: metaEmail }) },
    identities: [],
    created_at: "2026-01-01T00:00:00Z",
  };
}

function sdkHolds(user: ReturnType<typeof sdkUser> | null) {
  mockGetAuthUserId.mockReturnValue(user ? user.id : null);
  mockGetSession.mockResolvedValue({ data: { session: user ? { user, access_token: "at", refresh_token: "rt" } : null }, error: null });
  mockGetUser.mockResolvedValue(user ? { data: { user }, error: null } : { data: { user: null }, error: null });
}

/** Cold start: the SDK holds nothing until setSession(file tokens), then the account those tokens belong to. */
function coldStartRestoresTo(user: ReturnType<typeof sdkUser>) {
  sdkHolds(null);
  mockSetSession.mockImplementation(async () => {
    sdkHolds(user);
    return { data: { session: {}, user: {} }, error: null };
  });
}

function provision(id: string, email: string, oauthId = id): string {
  createUserSync({
    id,
    email,
    display_name: email.split("@")[0],
    oauth_provider: "microsoft",
    oauth_id: oauthId,
    subscription_tier: "free",
    subscription_status: "trial",
    is_active: true,
  } as never);
  return createSessionSync(id);
}

function seedRows(userId: string): void {
  db.prepare("INSERT INTO transactions (id, user_id, property_address) VALUES (?, ?, ?)").run("tx-" + userId.slice(-2), userId, "1 Fixture Way");
  db.prepare("INSERT INTO contacts (id, user_id, display_name, source, is_imported) VALUES (?, ?, 'Fixture Contact', 'manual', 1)").run("ct-" + userId.slice(-2), userId);
}

/** SessionData as main.ts saveSignInSession writes it. */
async function sessionFile(userId: string, token: string) {
  const user = await databaseService.getUserById(userId);
  const now = Date.now();
  return {
    user,
    sessionToken: token,
    provider: "microsoft",
    subscription: { tier: "free", status: "trial", isActive: true, isTrial: true, trialEnded: false, trialDaysRemaining: 14 },
    expiresAt: now + 24 * 60 * 60 * 1000,
    createdAt: now,
    savedAt: now,
    supabaseTokens: { access_token: "file-at", refresh_token: "file-rt" },
  };
}

const usersIds = () => (db.prepare("SELECT id FROM users_local ORDER BY id").all() as { id: string }[]).map((r) => r.id);
const ownedBy = (uid: string) =>
  ["transactions", "contacts", "sessions"].map(
    (t) => (db.prepare(`SELECT count(*) AS n FROM ${t} WHERE user_id = ?`).get(uid) as { n: number }).n,
  );

beforeAll(() => {
  registerSessionHandlers();
  for (const [channel, handler] of mockIpcHandle.mock.calls) handlers[channel] = handler;
});

beforeEach(() => {
  jest.clearAllMocks();
  markSignInSessionWritten();
  initializationBroadcaster.reset();
  db = openTestDb();
  db.exec(SCHEMA);
  const handle = Object.assign(Object.create(null), {
    prepare: (s: string) => db.prepare(s),
    exec: (s: string) => db.exec(s),
    close: () => db.close(),
    transaction: db.transaction.bind(db),
    pragma: (s: string) => {
      db.exec(`PRAGMA ${s}`);
    },
  });
  setDb(handle as never);
  jest.spyOn(databaseService, "getRawDatabase").mockImplementation(() => handle as never);
  jest.spyOn(databaseService, "isInitialized").mockImplementation(() => true);
  mockSetSession.mockResolvedValue({ data: { session: {}, user: {} }, error: null });
});

afterEach(() => {
  jest.restoreAllMocks();
  db.close();
});

const run = () => handlers["auth:get-current-user"]();

describe("BACKLOG-4277: session restore ignores user_metadata.email", () => {
  it("R1 file = V; SDK account N has an empty e-mail and V's address in metadata: no row moves, signed out", async () => {
    const tok = provision(V, V_EMAIL);
    seedRows(V);
    mockLoadSession.mockResolvedValue(await sessionFile(V, tok));
    coldStartRestoresTo(sdkUser(N, "", V_EMAIL));
    const r = await run();
    expect(usersIds()).toEqual([V]);
    expect(ownedBy(V).slice(0, 2)).toEqual([1, 1]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
    expect(r.success).toBe(false);
    expect(r.user?.id).toBeUndefined();
    expect(mockClearSession).toHaveBeenCalledTimes(1);
    expect(fellBack()).toEqual([]);
  });

  it("R2 the same with a whitespace-only e-mail and the metadata address in another case", async () => {
    const tok = provision(V, V_EMAIL);
    seedRows(V);
    mockLoadSession.mockResolvedValue(await sessionFile(V, tok));
    coldStartRestoresTo(sdkUser(N, "  ", ` ${V_EMAIL.toUpperCase()}`));
    const r = await run();
    expect(usersIds()).toEqual([V]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
    expect(r.success).toBe(false);
  });

  it("R3 SDK account has its own server e-mail and V's address in metadata: the server e-mail decides, no row moves", async () => {
    const tok = provision(V, V_EMAIL);
    seedRows(V);
    mockLoadSession.mockResolvedValue(await sessionFile(V, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL, V_EMAIL));
    const r = await run();
    expect(usersIds()).toEqual([V]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
    expect(r.success).toBe(false);
  });

  it("R4 older local id, oauth_id = the account id, server e-mail set: not moved, signed out", async () => {
    const tok = provision(LEGACY, N_EMAIL, N);
    seedRows(LEGACY);
    mockLoadSession.mockResolvedValue(await sessionFile(LEGACY, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.success).toBe(false);
    expect(usersIds()).toEqual([LEGACY]);
    expect(ownedBy(LEGACY).slice(0, 2)).toEqual([1, 1]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
    expect(fellBack()).toEqual([]);
  });

  it("R5 ordinary restore, ids equal, no server e-mail: restored, nothing moves", async () => {
    const tok = provision(N, "n-4277@unknown.local");
    seedRows(N);
    mockLoadSession.mockResolvedValue(await sessionFile(N, tok));
    coldStartRestoresTo(sdkUser(N, "", "n-4277@example.com"));
    const r = await run();
    expect(r.success).toBe(true);
    expect(r.user?.id).toBe(N);
    expect(ownedBy(N)).toEqual([1, 1, 1]);
    expect(mockClearSession).not.toHaveBeenCalled();
  });
});
