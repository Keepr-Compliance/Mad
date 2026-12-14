/**
 * @jest-environment node
 */
/*
 * BACKLOG-4277 (second part) — a browser sign-in is matched to a local user by
 * account id only: the row stored under the account id, else the row whose
 * (oauth_provider, oauth_id) is the account id. Never by e-mail.
 *
 * REAL `loginProvisioningService` (`provisionDeepLinkSignIn`, the one call the
 * sign-in callback in main.ts and the deferred drain in systemHandlers.ts both
 * make; the unlock sign-in is that same callback), REAL `userDbService`,
 * `sessionDbService`, `auditService` and `auditLogDbService`, on a real SQLite
 * database carrying the shipped `schema.sql`. Only logging and Sentry are
 * doubles.
 *
 * Engine: `openTestDb` (helpers/syncSqliteDriver.ts) — the production driver
 * where it loads (CI), `node:sqlite` where it cannot (a machine whose shared
 * binary is the Electron build). `pragma` and `inTransaction` are added here:
 * `migrateUserIdForUnification` calls `db.pragma`, and `auditService` reads
 * `inTransaction` through `getRawDatabase()`.
 *
 * The incoming account is an auth-js `User` (`@supabase/auth-js`
 * lib/types.d.ts `interface User`, the type `setSession` returns), and the
 * pending sign-in is built from it the way main.ts builds `deepLinkUserData`:
 * `signInEmails(user).identityEmail` for `email`, `normalizeOAuthProvider` for
 * `provider`.
 *
 * Every assertion reads raw SQL.
 */

import * as nodePath from "path";
import * as fs from "fs";
import type { User as AuthUser } from "@supabase/supabase-js";

jest.mock("electron", () => ({
  app: { getPath: jest.fn(() => "/mock/user/data"), getVersion: jest.fn(() => "0.0.0-test") },
}));
jest.mock("../../databaseService", () => ({ __esModule: true, default: {} }));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), error: jest.fn(), warn: jest.fn(), debug: jest.fn() },
}));
jest.mock("@sentry/electron/main", () => ({
  captureMessage: jest.fn(),
  captureException: jest.fn(),
  addBreadcrumb: jest.fn(),
}));

import { openTestDb, type TestDb } from "../../__tests__/helpers/syncSqliteDriver";
import { getRawDatabase, setDb } from "../core/dbConnection";
import { createSessionSync } from "../sessionDbService";
import { createUserSync, getUserByIdSync, getUserByOAuthIdSync, migrateUserIdForUnification } from "../userDbService";
import {
  getUnsyncedAuditLogs,
  insertAuditLogSync,
  markAuditLogsSynced,
} from "../auditLogDbService";
import type { PendingDeepLinkUser } from "../../signInState";
import {
  provisionDeepLinkSignIn,
  recordDeepLinkSignInFailure,
} from "../../loginProvisioningService";
import { auditService, type AuditLogEntry } from "../../auditService";
import { placeholderLocalEmail, signInEmails } from "../../accountIdentity";
import { normalizeOAuthProvider } from "../../../utils/normalizeOAuthProvider";

const SCHEMA = fs.readFileSync(nodePath.join(__dirname, "..", "..", "..", "database", "schema.sql"), "utf8");

// Invented ids and addresses.
const V = "42770000-0000-4000-8000-0000000000a1"; // pii-allow-uuid: invented fixture id (the local user already on this computer)
const N = "42770000-0000-4000-8000-0000000000b1"; // pii-allow-uuid: invented fixture id (the incoming account)
const A = "42770000-0000-4000-8000-0000000000f1"; // pii-allow-uuid: invented fixture id (an earlier account on this computer)
const LEGACY = "42770000-0000-4000-8000-0000000000c9"; // pii-allow-uuid: invented fixture id (pre-1507G local id)
const V_EMAIL = "existing-4277@example.com";
const N_EMAIL = "incoming-4277@example.com";
const P_EMAIL = "person-v-4277@example.com";
const A_EMAIL = "earlier-4277@example.com";

let raw: TestDb;
let txDepth = 0;

/** The schema on a fresh handle, published through setDb as production does. */
function openDb(): void {
  raw = openTestDb();
  raw.exec(SCHEMA);
  txDepth = 0;
  const handle = {
    prepare: (s: string) => raw.prepare(s),
    exec: (s: string) => raw.exec(s),
    close: () => raw.close(),
    pragma: (s: string) => {
      raw.exec(`PRAGMA ${s}`);
    },
    transaction: <A extends unknown[], T>(fn: (...a: A) => T) =>
      raw.transaction((...a: A) => {
        txDepth++;
        try {
          return fn(...a);
        } finally {
          txDepth--;
        }
      }),
    get inTransaction() {
      return txDepth > 0;
    },
  };
  setDb(handle as never);
}

const realAuditDb = {
  insertAuditLog: async (entry: AuditLogEntry): Promise<void> => {
    insertAuditLogSync(entry);
  },
  insertAuditLogSync,
  getUnsyncedAuditLogs,
  markAuditLogsSynced,
  isInitialized: () => true,
  isInTransaction: () => (getRawDatabase() as unknown as { inTransaction: boolean }).inTransaction,
};
const fakeCloud = { getAuthSession: async () => null, batchInsertAuditLogs: async () => undefined };

beforeEach(() => {
  openDb();
  const svc = auditService as unknown as Record<string, unknown>;
  svc.pendingSyncQueue = [];
  svc.pendingLocalWrites = [];
  svc.localInsertFailing = false;
  svc.kickScheduled = false;
  svc.initialized = false;
  auditService.initialize(realAuditDb as never, fakeCloud as never);
  auditService.stopSyncInterval();
});

afterEach(async () => {
  auditService.stopSyncInterval();
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
  raw.close();
});

/** auth-js `User` as `setSession` returns it for an OAuth sign-in. */
function tokenUser(
  id: string,
  email: string | undefined,
  meta: Record<string, unknown>,
  provider = "azure",
): AuthUser {
  return {
    id,
    aud: "authenticated",
    role: "authenticated",
    email,
    app_metadata: { provider, providers: [provider] },
    user_metadata: { full_name: "Fixture Person", ...meta },
    identities: [
      {
        id: "provider-sub-" + id.slice(-2),
        identity_id: "42770000-0000-4000-8000-0000000000e" + id.slice(-1), // pii-allow-uuid: invented fixture id
        user_id: id,
        provider,
        identity_data: { sub: "provider-sub-" + id.slice(-2), ...meta },
      },
    ],
    created_at: "2026-01-01T00:00:00Z",
  } as AuthUser;
}

/** The pending sign-in main.ts builds from the token user (deepLinkUserData). */
function pendingFrom(user: AuthUser): PendingDeepLinkUser {
  return {
    supabaseId: user.id,
    email: signInEmails(user).identityEmail,
    displayName: user.user_metadata?.full_name,
    avatarUrl: user.user_metadata?.avatar_url,
    provider: normalizeOAuthProvider(user.app_metadata?.provider) || "google",
    subscriptionTier: "free",
    subscriptionStatus: "trial",
  } as PendingDeepLinkUser;
}

function seedLocalUser(id: string, email: string, oauthId = id, provider = "microsoft"): void {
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
  createSessionSync(id);
  raw.prepare("INSERT INTO transactions (id, user_id, property_address) VALUES (?, ?, ?)").run("tx-" + id.slice(-2), id, "1 Fixture Way");
  raw.prepare("INSERT INTO contacts (id, user_id, display_name, source, is_imported) VALUES (?, ?, 'Fixture Contact', 'manual', 1)").run("ct-" + id.slice(-2), id);
}

const users = () =>
  raw.prepare("SELECT id, email, oauth_provider, oauth_id FROM users_local ORDER BY id").all() as Array<{ id: string; email: string; oauth_provider: string; oauth_id: string }>;
const owned = (uid: string) =>
  ["transactions", "contacts", "sessions"].map(
    (t) => (raw.prepare(`SELECT count(*) AS n FROM ${t} WHERE user_id = ?`).get(uid) as { n: number }).n,
  );
const audit = (action: string) =>
  (raw.prepare("SELECT user_id FROM audit_logs WHERE action = ? ORDER BY user_id").all(action) as Array<{ user_id: string }>).map((r) => r.user_id);

/** The local user row a pre-fix build wrote for account A signing in with no server e-mail and P_EMAIL in metadata (base a57fff73e, reproduced). */
function seedPreFixRow(): void {
  seedLocalUser(A, P_EMAIL, A, "microsoft");
}
const ownerOf = (txId: string) => (raw.prepare("SELECT user_id FROM transactions WHERE id = ?").get(txId) as { user_id: string }).user_id;
const sessionOwner = (token: string) =>
  (raw.prepare("SELECT user_id FROM sessions WHERE session_token = ?").get(token) as { user_id: string }).user_id;
const fkOn = () => (raw.prepare("PRAGMA foreign_keys").get() as { foreign_keys: number }).foreign_keys;

describe("BACKLOG-4277 sign-in: a local user under another id is used only when it carries the account id", () => {
  it("X1 row written for A with P_EMAIL; the account holding P_EMAIL signs in, then A signs in again: each on its own row", async () => {
    seedPreFixRow();
    const v = await provisionDeepLinkSignIn(pendingFrom(tokenUser(V, P_EMAIL, {})));
    expect(v.user.id).toBe(V);
    expect(v.isNewUser).toBe(true);
    expect(sessionOwner(v.sessionToken)).toBe(V);
    expect(users()).toEqual([
      { id: V, email: placeholderLocalEmail(V), oauth_provider: "microsoft", oauth_id: V },
      { id: A, email: P_EMAIL, oauth_provider: "microsoft", oauth_id: A },
    ]);
    expect(owned(A)).toEqual([1, 1, 1]);
    expect(owned(V)).toEqual([0, 0, 1]);
    raw.prepare("INSERT INTO transactions (id, user_id, property_address) VALUES ('tx-v-own', ?, '2 Fixture Rd')").run(V);

    const a = await provisionDeepLinkSignIn(pendingFrom(tokenUser(A, "", { email: P_EMAIL })));
    expect(a.user.id).toBe(A);
    expect(a.isNewUser).toBe(false);
    expect(sessionOwner(a.sessionToken)).toBe(A);
    expect(ownerOf("tx-v-own")).toBe(V);
    expect(users().map((u) => [u.id, u.oauth_id])).toEqual([[V, V], [A, A]]);
    expect(owned(V)).toEqual([1, 0, 1]);
    expect(owned(A)).toEqual([1, 1, 2]);
    expect(audit("LOGIN")).toEqual([V, A]);
  });

  it("X1b the same, A returns with its own server e-mail", async () => {
    seedPreFixRow();
    await provisionDeepLinkSignIn(pendingFrom(tokenUser(V, P_EMAIL, {})));
    raw.prepare("INSERT INTO transactions (id, user_id, property_address) VALUES ('tx-v-own', ?, '2 Fixture Rd')").run(V);
    const a = await provisionDeepLinkSignIn(pendingFrom(tokenUser(A, A_EMAIL, {})));
    expect(a.user.id).toBe(A);
    expect(ownerOf("tx-v-own")).toBe(V);
    expect(users().map((u) => [u.id, u.email, u.oauth_id])).toEqual([
      [V, placeholderLocalEmail(V), V],
      [A, P_EMAIL, A],
    ]);
    expect(owned(V)).toEqual([1, 0, 1]);
  });

  it("X2 two accounts with the same server e-mail, different providers: the second gets its own user and session", async () => {
    seedLocalUser(V, V_EMAIL);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, V_EMAIL, {}, "google")));
    expect(r.user.id).toBe(N);
    expect(r.isNewUser).toBe(true);
    expect(sessionOwner(r.sessionToken)).toBe(N);
    expect(users()).toEqual([
      { id: V, email: V_EMAIL, oauth_provider: "microsoft", oauth_id: V },
      { id: N, email: placeholderLocalEmail(N), oauth_provider: "google", oauth_id: N },
    ]);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(owned(N)).toEqual([0, 0, 1]);
    expect(audit("LOGIN")).toEqual([N]);
  });

  it("X2f the same account's failed sign-in is not recorded against the other user", () => {
    seedLocalUser(V, V_EMAIL);
    recordDeepLinkSignInFailure({ supabaseId: N, email: V_EMAIL, provider: "google" }, "license_blocked");
    recordDeepLinkSignInFailure({ supabaseId: N, email: V_EMAIL, provider: "microsoft" }, "device_limit");
    expect(audit("LOGIN_FAILED")).toEqual([]);
  });

  it("K1 three sign-ins on this build (A without server e-mail, then the P_EMAIL account, then A): each keeps its own user", async () => {
    await provisionDeepLinkSignIn(pendingFrom(tokenUser(A, "", { email: P_EMAIL })));
    const v = await provisionDeepLinkSignIn(pendingFrom(tokenUser(V, P_EMAIL, {})));
    raw.prepare("INSERT INTO transactions (id, user_id, property_address) VALUES ('tx-v-own', ?, '2 Fixture Rd')").run(V);
    const a = await provisionDeepLinkSignIn(pendingFrom(tokenUser(A, "", { email: P_EMAIL })));
    expect([v.user.id, a.user.id]).toEqual([V, A]);
    expect(users()).toEqual([
      { id: V, email: P_EMAIL, oauth_provider: "microsoft", oauth_id: V },
      { id: A, email: placeholderLocalEmail(A), oauth_provider: "microsoft", oauth_id: A },
    ]);
    expect(ownerOf("tx-v-own")).toBe(V);
    expect(audit("LOGIN")).toEqual([V, A, A]);
  });

  it("K2 two accounts, same server e-mail, alternating sign-ins: two users, each sign-in on its own", async () => {
    const v1 = await provisionDeepLinkSignIn(pendingFrom(tokenUser(V, V_EMAIL, {})));
    const n1 = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, V_EMAIL, {}, "google")));
    const v2 = await provisionDeepLinkSignIn(pendingFrom(tokenUser(V, V_EMAIL, {})));
    const n2 = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, V_EMAIL, {}, "google")));
    expect([v1, n1, v2, n2].map((r) => [r.user.id, r.isNewUser])).toEqual([[V, true], [N, true], [V, false], [N, false]]);
    expect(users().map((u) => [u.id, u.email])).toEqual([[V, V_EMAIL], [N, placeholderLocalEmail(N)]]);
    expect(owned(V)).toEqual([0, 0, 2]);
    expect(owned(N)).toEqual([0, 0, 2]);
  });
});

describe("BACKLOG-4277 sign-in: a local user under another id is never used, whatever its oauth_id", () => {
  it("RES1 row (V, P_EMAIL, microsoft, oauth_id A) with V's data; A signs in: A gets its own user, V keeps its rows", async () => {
    seedLocalUser(V, P_EMAIL, A, "microsoft");
    const a = await provisionDeepLinkSignIn(pendingFrom(tokenUser(A, "", { email: P_EMAIL })));
    expect(a.user.id).toBe(A);
    expect(a.isNewUser).toBe(true);
    expect(sessionOwner(a.sessionToken)).toBe(A);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(owned(A)).toEqual([0, 0, 1]);
    const rows = users();
    expect(rows[0]).toEqual({ id: V, email: P_EMAIL, oauth_provider: "microsoft", oauth_id: A });
    expect(rows[1].id).toBe(A);
    expect(rows[1].email).toBe(placeholderLocalEmail(A));
    expect(rows[1].oauth_provider).toBe("microsoft");
    expect(rows[1].oauth_id.startsWith(A + ".")).toBe(true);
    expect(audit("LOGIN")).toEqual([A]);
  });

  it("RES1f the same account's failed sign-in is not recorded against that user", () => {
    seedLocalUser(V, P_EMAIL, A, "microsoft");
    recordDeepLinkSignInFailure({ supabaseId: A, email: "", provider: "microsoft" }, "license_blocked");
    expect(audit("LOGIN_FAILED")).toEqual([]);
  });

  it("HEALCOL (provider, account id) held by another user, and (provider, that user's id) held by a third: sign-in completes, neither row changes", async () => {
    seedLocalUser(V, P_EMAIL, A, "microsoft");
    seedLocalUser(LEGACY, N_EMAIL, V, "microsoft");
    const before = users().filter((u) => u.id !== A);
    const a = await provisionDeepLinkSignIn(pendingFrom(tokenUser(A, A_EMAIL, {})));
    expect(a.user.id).toBe(A);
    expect(users().filter((u) => u.id !== A)).toEqual(before);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
  });

  it("E5 an existing user is returned with its stored e-mail, even when the server e-mail differs", async () => {
    seedLocalUser(N, "older-address-4277@example.com");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {})));
    expect(r.isNewUser).toBe(false);
    expect(r.user.email).toBe("older-address-4277@example.com");
  });
});

describe("BACKLOG-4277 sign-in: the stored e-mail of a new user never collides", () => {
  it("C1 the placeholder form is held by another local user: a suffixed placeholder is stored, sign-in completes", async () => {
    seedLocalUser(V, placeholderLocalEmail(N));
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", {})));
    expect(r.user.id).toBe(N);
    expect(r.user.email).not.toBe(placeholderLocalEmail(N));
    expect(r.user.email.startsWith(N + ".")).toBe(true);
    expect(r.user.email.endsWith("@unknown.local")).toBe(true);
    expect(users()[0]).toEqual({ id: V, email: placeholderLocalEmail(N), oauth_provider: "microsoft", oauth_id: V });
    expect(owned(V)).toEqual([1, 1, 1]);
  });

  it("C2 server e-mail and placeholder both held by other local users: suffixed placeholder, both rows untouched", async () => {
    seedLocalUser(V, N_EMAIL);
    seedLocalUser(A, placeholderLocalEmail(N));
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {})));
    expect(r.user.id).toBe(N);
    expect(r.user.email.startsWith(N + ".")).toBe(true);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(owned(A)).toEqual([1, 1, 1]);
  });

  it("C3 server e-mail free: stored as given (first sign-in on a computer)", async () => {
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {})));
    expect(r.isNewUser).toBe(true);
    expect(users()).toEqual([{ id: N, email: N_EMAIL, oauth_provider: "microsoft", oauth_id: N }]);
  });

  it("C4 server e-mail held by a row differing only in case: stored as given (the column compares exactly)", async () => {
    seedLocalUser(V, V_EMAIL.toUpperCase());
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, V_EMAIL, {})));
    expect(r.user.id).toBe(N);
    expect(r.user.email).toBe(V_EMAIL);
    expect(owned(V)).toEqual([1, 1, 1]);
  });
});

describe("BACKLOG-4277 sign-in: the same account still finds its own local user", () => {
  it("L1 local user under an older local id carrying the account id (google): not used; the account gets its own user, the older user is unchanged", async () => {
    seedLocalUser(LEGACY, N_EMAIL, N, "google");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {}, "google")));
    expect(r.user.id).toBe(N);
    expect(r.isNewUser).toBe(true);
    const rows = users();
    expect(rows[1]).toEqual({ id: LEGACY, email: N_EMAIL, oauth_provider: "google", oauth_id: N });
    expect(rows[0].id).toBe(N);
    expect(rows[0].email).toBe(placeholderLocalEmail(N));
    expect(rows[0].oauth_id.startsWith(N + ".")).toBe(true);
    expect(owned(N)).toEqual([0, 0, 1]);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
    expect(getUserByOAuthIdSync("google", N)?.id).toBe(LEGACY);
    expect(audit("LOGIN")).toEqual([N]);
  });

  it("L2 own row with the server e-mail set and another oauth_id: found by id, no second user", async () => {
    seedLocalUser(N, N_EMAIL, "provider-sub-other");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {})));
    expect(r.isNewUser).toBe(false);
    expect(users().map((u) => u.id)).toEqual([N]);
    expect(owned(N)).toEqual([1, 1, 2]);
  });

  it("L4 own row with another oauth_id and an older e-mail, server e-mail set: found by id, sign-in completes", async () => {
    seedLocalUser(N, "older-address-4277@example.com", "provider-sub-other");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {})));
    expect(r.user.id).toBe(N);
    expect(r.isNewUser).toBe(false);
    expect(users()).toEqual([{ id: N, email: "older-address-4277@example.com", oauth_provider: "microsoft", oauth_id: "provider-sub-other" }]);
    expect(owned(N)).toEqual([1, 1, 2]);
  });

  it("L3 the same account signs in again after that: its own user is found by id, no third user, the older user unchanged", async () => {
    seedLocalUser(LEGACY, N_EMAIL, N, "google");
    const first = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {}, "google")));
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {}, "google")));
    expect(r.isNewUser).toBe(false);
    expect(r.user.id).toBe(N);
    expect(r.user.oauth_id).toBe(first.user.oauth_id);
    expect(users().map((u) => u.id)).toEqual([N, LEGACY]);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
    expect(owned(N)).toEqual([0, 0, 2]);
  });
});

describe("BACKLOG-4277 sign-in: a local user matched only by e-mail is not unified", () => {
  it("U1 older local id whose oauth_id is a provider subject, same server e-mail: the account gets its own user", async () => {
    seedLocalUser(LEGACY, N_EMAIL, "google-sub-n", "google");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {}, "google")));
    expect(r.user.id).toBe(N);
    expect(r.isNewUser).toBe(true);
    expect(users()).toEqual([
      { id: N, email: placeholderLocalEmail(N), oauth_provider: "google", oauth_id: N },
      { id: LEGACY, email: N_EMAIL, oauth_provider: "google", oauth_id: "google-sub-n" },
    ]);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
  });

  it("U2 older local id carrying the account id under another provider: not found, the account gets its own user", async () => {
    seedLocalUser(LEGACY, N_EMAIL, N, "microsoft");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {}, "google")));
    expect(r.user.id).toBe(N);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
    expect(users().map((u) => u.id)).toEqual([N, LEGACY]);
  });
});

describe("BACKLOG-4277 migrateUserIdForUnification moves only a row carrying the target account id", () => {
  it("M1 row whose oauth_id is another id: refused, nothing moves, foreign keys back on", async () => {
    seedLocalUser(LEGACY, N_EMAIL, A);
    await expect(migrateUserIdForUnification(LEGACY, N)).rejects.toThrow(/not migrated/);
    expect(users()).toEqual([{ id: LEGACY, email: N_EMAIL, oauth_provider: "microsoft", oauth_id: A }]);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
    expect(owned(N)).toEqual([0, 0, 0]);
    expect(fkOn()).toBe(1);
  });

  it("M2 row carrying the target id: moved; afterwards found by the new id and oauth id, not by the old id", async () => {
    seedLocalUser(LEGACY, N_EMAIL, N);
    await migrateUserIdForUnification(LEGACY, N);
    expect(users()).toEqual([{ id: N, email: N_EMAIL, oauth_provider: "microsoft", oauth_id: N }]);
    expect(owned(N)).toEqual([1, 1, 1]);
    expect(getUserByIdSync(LEGACY)).toBeNull();
    expect(getUserByOAuthIdSync("microsoft", LEGACY)).toBeNull();
    expect(getUserByOAuthIdSync("microsoft", N)?.id).toBe(N);
  });

  it("M3 another row already holds the target id: refused on the primary key, nothing moves; sign-in uses the row under the account id", async () => {
    seedLocalUser(LEGACY, N_EMAIL, N, "google");
    seedLocalUser(N, placeholderLocalEmail(N), N, "microsoft");
    let err: unknown = null;
    try {
      await migrateUserIdForUnification(LEGACY, N);
    } catch (e) {
      err = e;
    }
    expect(String(err)).toMatch(/UNIQUE constraint failed: users_local\.id|PRIMARY KEY/);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
    expect(fkOn()).toBe(1);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {}, "google")));
    expect(r.user.id).toBe(N);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
    expect(users().map((u) => [u.id, u.oauth_provider, u.oauth_id])).toEqual([
      [N, "microsoft", N],
      [LEGACY, "google", N],
    ]);
  });
});
