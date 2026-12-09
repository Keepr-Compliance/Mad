/**
 * @jest-environment node
 */

/**
 * BACKLOG-4277 (second part): session restore treats a local user under
 * another id as the signed-in account only when that user carries the
 * account id (`oauth_id`), never by e-mail; a placeholder e-mail is returned
 * as the account's own e-mail.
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
import { placeholderLocalEmail } from "../services/accountIdentity";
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
const A = "42770000-0000-4000-8000-0000000000f1"; // pii-allow-uuid: invented fixture id (an earlier account on this computer)
const P_EMAIL = "person-v-4277@example.com";

let db: TestDb;
const handlers: Record<string, () => Promise<{ success: boolean; user?: { id: string; email?: string }; error?: string }>> = {};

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

function provision(id: string, email: string, oauthId = id, provider = "microsoft"): string {
  createUserSync({
    id,
    email,
    display_name: email.split("@")[0],
    oauth_provider: provider,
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

const rowOf = (id: string) =>
  db.prepare("SELECT id, email, oauth_provider, oauth_id FROM users_local WHERE id = ?").get(id) as
    | { id: string; email: string; oauth_provider: string; oauth_id: string }
    | undefined;

describe("BACKLOG-4277: session restore matches a local user to the account by account id only", () => {
  it("RA1 file = V; SDK account N has V's address as its server e-mail: no row moves, signed out", async () => {
    const tok = provision(V, V_EMAIL);
    seedRows(V);
    mockLoadSession.mockResolvedValue(await sessionFile(V, tok));
    coldStartRestoresTo(sdkUser(N, V_EMAIL));
    const r = await run();
    expect(r.success).toBe(false);
    expect(usersIds()).toEqual([V]);
    expect(ownedBy(V).slice(0, 2)).toEqual([1, 1]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
    expect(mockClearSession).toHaveBeenCalledTimes(1);
    expect(fellBack()).toEqual([]);
  });

  it("RA2 file = the row written for A with P_EMAIL; SDK account holds P_EMAIL as its server e-mail: no row moves, signed out", async () => {
    const tok = provision(A, P_EMAIL, A);
    seedRows(A);
    mockLoadSession.mockResolvedValue(await sessionFile(A, tok));
    coldStartRestoresTo(sdkUser(V, P_EMAIL));
    const r = await run();
    expect(r.success).toBe(false);
    expect(rowOf(A)).toEqual({ id: A, email: P_EMAIL, oauth_provider: "microsoft", oauth_id: A });
    expect(ownedBy(A).slice(0, 2)).toEqual([1, 1]);
    expect(ownedBy(V)).toEqual([0, 0, 0]);
    expect(mockClearSession).toHaveBeenCalledTimes(1);
  });

  it("RA3 IN-PROCESS: SDK already holds N with V's address; file = V: not restored, nothing moves", async () => {
    const tok = provision(V, V_EMAIL);
    seedRows(V);
    mockLoadSession.mockResolvedValue(await sessionFile(V, tok));
    sdkHolds(sdkUser(N, V_EMAIL));
    const r = await run();
    expect(r.success).toBe(false);
    expect(mockSetSession).not.toHaveBeenCalled();
    expect(ownedBy(V)).toEqual([1, 1, 1]);
    expect(usersIds()).toEqual([V]);
  });

  it("RA4 file has an older local id whose oauth_id is the SDK account's id, server e-mail set: signed out, the row is not moved", async () => {
    const tok = provision(LEGACY, N_EMAIL, N);
    seedRows(LEGACY);
    mockLoadSession.mockResolvedValue(await sessionFile(LEGACY, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.success).toBe(false);
    expect(usersIds()).toEqual([LEGACY]);
    expect(rowOf(LEGACY)).toEqual({ id: LEGACY, email: N_EMAIL, oauth_provider: "microsoft", oauth_id: N });
    expect(ownedBy(LEGACY).slice(0, 2)).toEqual([1, 1]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
    expect(mockClearSession).toHaveBeenCalledTimes(1);
    expect(fellBack()).toEqual([]);
  });

  it("RA5 the same with no server e-mail: signed out, the row is not moved", async () => {
    const tok = provision(LEGACY, "legacy-4277@example.com", N);
    seedRows(LEGACY);
    mockLoadSession.mockResolvedValue(await sessionFile(LEGACY, tok));
    coldStartRestoresTo(sdkUser(N, ""));
    const r = await run();
    expect(r.success).toBe(false);
    expect(usersIds()).toEqual([LEGACY]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
  });

  it("RA6 IN-PROCESS: SDK holds N, file has an older local id whose oauth_id is N: not restored, nothing moves", async () => {
    const tok = provision(LEGACY, N_EMAIL, N);
    seedRows(LEGACY);
    mockLoadSession.mockResolvedValue(await sessionFile(LEGACY, tok));
    sdkHolds(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.success).toBe(false);
    expect(mockSetSession).not.toHaveBeenCalled();
    expect(usersIds()).toEqual([LEGACY]);
    expect(ownedBy(LEGACY)).toEqual([1, 1, 1]);
  });

  it("RA7 older local id whose oauth_id is a provider subject, same server e-mail: not migrated, signed out, rows kept", async () => {
    const tok = provision(LEGACY, N_EMAIL, "google-sub-n", "google");
    seedRows(LEGACY);
    mockLoadSession.mockResolvedValue(await sessionFile(LEGACY, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.success).toBe(false);
    expect(usersIds()).toEqual([LEGACY]);
    expect(ownedBy(LEGACY).slice(0, 2)).toEqual([1, 1]);
    expect(ownedBy(N)).toEqual([0, 0, 0]);
  });
});

describe("BACKLOG-4277: session restore never moves a local user to another account id", () => {
  it("RRES file = V's row carrying oauth_id A; tokens restore to A: signed out, V keeps its rows", async () => {
    const tok = provision(V, P_EMAIL, A);
    seedRows(V);
    mockLoadSession.mockResolvedValue(await sessionFile(V, tok));
    coldStartRestoresTo(sdkUser(A, ""));
    const r = await run();
    expect(r.success).toBe(false);
    expect(usersIds()).toEqual([V]);
    expect(rowOf(V)).toEqual({ id: V, email: P_EMAIL, oauth_provider: "microsoft", oauth_id: A });
    expect(ownedBy(V).slice(0, 2)).toEqual([1, 1]);
    expect(ownedBy(A)).toEqual([0, 0, 0]);
  });
});

describe("BACKLOG-4277: session restore returns the account's own e-mail for a placeholder", () => {
  it("RE1 row stored with the placeholder, SDK account has a server e-mail: returned with it, row unchanged", async () => {
    const tok = provision(N, placeholderLocalEmail(N));
    mockLoadSession.mockResolvedValue(await sessionFile(N, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.success).toBe(true);
    expect(r.user?.email).toBe(N_EMAIL);
    expect(rowOf(N)?.email).toBe(placeholderLocalEmail(N));
  });

  it("RE2 suffixed placeholder: returned with the server e-mail", async () => {
    const stored = placeholderLocalEmail(`${N}.42770000-0000-4000-8000-0000000000d1`); // pii-allow-uuid: invented fixture suffix
    const tok = provision(N, stored);
    mockLoadSession.mockResolvedValue(await sessionFile(N, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.user?.email).toBe(N_EMAIL);
    expect(rowOf(N)?.email).toBe(stored);
  });

  it("RE3 placeholder and no server e-mail: the placeholder is returned", async () => {
    const tok = provision(N, placeholderLocalEmail(N));
    mockLoadSession.mockResolvedValue(await sessionFile(N, tok));
    coldStartRestoresTo(sdkUser(N, "", N_EMAIL));
    const r = await run();
    expect(r.user?.email).toBe(placeholderLocalEmail(N));
  });

  it("RE4 a real stored e-mail is returned as stored, not replaced by the server e-mail", async () => {
    const tok = provision(N, V_EMAIL);
    mockLoadSession.mockResolvedValue(await sessionFile(N, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.user?.email).toBe(V_EMAIL);
  });

  it("RE5 another account's placeholder-form e-mail is not replaced", async () => {
    const tok = provision(N, placeholderLocalEmail(V));
    mockLoadSession.mockResolvedValue(await sessionFile(N, tok));
    coldStartRestoresTo(sdkUser(N, N_EMAIL));
    const r = await run();
    expect(r.user?.email).toBe(placeholderLocalEmail(V));
  });
});
