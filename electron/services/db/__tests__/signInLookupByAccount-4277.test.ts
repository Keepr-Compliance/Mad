/**
 * @jest-environment node
 */
/*
 * BACKLOG-4277 — which local user a browser sign-in is provisioned on.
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
import { createUserSync } from "../userDbService";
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
import { placeholderLocalEmail, serverSetEmail, signInEmails } from "../../accountIdentity";
import { normalizeOAuthProvider } from "../../../utils/normalizeOAuthProvider";

const SCHEMA = fs.readFileSync(nodePath.join(__dirname, "..", "..", "..", "database", "schema.sql"), "utf8");
const MAIN_TS = fs.readFileSync(nodePath.join(__dirname, "..", "..", "..", "main.ts"), "utf8");

// Invented ids and addresses.
const V = "42770000-0000-4000-8000-0000000000a1"; // pii-allow-uuid: invented fixture id (the local user already on this computer)
const N = "42770000-0000-4000-8000-0000000000b1"; // pii-allow-uuid: invented fixture id (the incoming account)
const M = "42770000-0000-4000-8000-0000000000b2"; // pii-allow-uuid: invented fixture id (a second incoming account)
const LEGACY = "42770000-0000-4000-8000-0000000000c9"; // pii-allow-uuid: invented fixture id (pre-1507G local id)
const V_EMAIL = "existing-4277@example.com";
const N_EMAIL = "incoming-4277@example.com";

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

function seedLocalUser(id: string, email: string, oauthId = id): void {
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
  createSessionSync(id);
  raw.prepare("INSERT INTO transactions (id, user_id, property_address) VALUES (?, ?, ?)").run("tx-" + id.slice(-2), id, "1 Fixture Way");
  raw.prepare("INSERT INTO contacts (id, user_id, display_name, source, is_imported) VALUES (?, ?, 'Fixture Contact', 'manual', 1)").run("ct-" + id.slice(-2), id);
}

const users = () =>
  raw.prepare("SELECT id, email, oauth_id FROM users_local ORDER BY id").all() as Array<{ id: string; email: string; oauth_id: string }>;
const owned = (uid: string) =>
  ["transactions", "contacts", "sessions"].map(
    (t) => (raw.prepare(`SELECT count(*) AS n FROM ${t} WHERE user_id = ?`).get(uid) as { n: number }).n,
  );
const audit = (action: string) =>
  (raw.prepare("SELECT user_id FROM audit_logs WHERE action = ? ORDER BY user_id").all(action) as Array<{ user_id: string }>).map((r) => r.user_id);

describe("BACKLOG-4277 signInEmails: only the auth user's own email identifies", () => {
  it("E1 server e-mail set: identity and display are the server e-mail, metadata ignored", () => {
    const u = tokenUser(N, N_EMAIL, { email: V_EMAIL });
    expect(signInEmails(u)).toEqual({ identityEmail: N_EMAIL, displayEmail: N_EMAIL });
  });

  it("E2 server e-mail empty, missing or blank: identity is empty, display falls back to metadata", () => {
    for (const email of ["", undefined, "   ", "\t"]) {
      const u = tokenUser(N, email, { email: V_EMAIL });
      expect(signInEmails(u)).toEqual({ identityEmail: "", displayEmail: V_EMAIL });
      expect(serverSetEmail(u)).toBeNull();
    }
  });

  it("E3 identities[].identity_data.email is never read", () => {
    const u = tokenUser(N, "", {});
    u.identities![0].identity_data = { email: V_EMAIL };
    expect(signInEmails(u)).toEqual({ identityEmail: "", displayEmail: "" });
  });

  it("E4 main.ts builds the pending sign-in and the failure identity from identityEmail", () => {
    expect(MAIN_TS).toMatch(/const \{ identityEmail, displayEmail: userEmail \} = signInEmails\(user\);/);
    expect(MAIN_TS).toMatch(/const signInIdentity = \{ supabaseId: user\.id, email: identityEmail, provider \};/);
    expect(MAIN_TS).toMatch(/supabaseId: user\.id,\s*\n\s*email: identityEmail,/);
    expect(MAIN_TS).not.toMatch(/user\.email \|\| user\.user_metadata\?\.email/);
  });
});

describe("BACKLOG-4277 provisioning: no server e-mail never selects another local user", () => {
  it("P1 empty server e-mail, metadata e-mail = another local user's: that user is not re-pointed or used", async () => {
    seedLocalUser(V, V_EMAIL);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", { email: V_EMAIL })));
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(users()).toEqual([
      { id: V, email: V_EMAIL, oauth_id: V },
      { id: N, email: placeholderLocalEmail(N), oauth_id: N },
    ]);
    expect(r.user.id).toBe(N);
    expect(r.isNewUser).toBe(true);
    expect(r.user.email).toBe(placeholderLocalEmail(N));
    expect(owned(N)).toEqual([0, 0, 1]);
    const tokenRow = raw.prepare("SELECT user_id FROM sessions WHERE session_token = ?").get(r.sessionToken) as { user_id: string };
    expect(tokenRow.user_id).toBe(N);
    expect(audit("LOGIN")).toEqual([N]);
  });

  it("P2 whitespace-only server e-mail behaves as empty", async () => {
    seedLocalUser(V, V_EMAIL);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "  ", { email: V_EMAIL })));
    expect(r.user.id).toBe(N);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(users().map((u) => u.id)).toEqual([V, N]);
    expect(audit("LOGIN")).toEqual([N]);
  });

  it("P3 metadata e-mail differing only by case and spaces: not used either", async () => {
    seedLocalUser(V, V_EMAIL);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", { email: ` ${V_EMAIL.toUpperCase()} ` })));
    expect(r.user.id).toBe(N);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(users().map((u) => u.id)).toEqual([V, N]);
  });

  it("P4 server e-mail set and metadata e-mail = another local user's: the server e-mail decides", async () => {
    seedLocalUser(V, V_EMAIL);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, { email: V_EMAIL })));
    expect(r.user.id).toBe(N);
    expect(r.user.email).toBe(N_EMAIL);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(users().map((u) => u.id)).toEqual([V, N]);
  });

  it("P5 two accounts with no server e-mail and no metadata e-mail: each gets its own local user", async () => {
    const a = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", {})));
    const b = await provisionDeepLinkSignIn(pendingFrom(tokenUser(M, "", {})));
    expect([a.user.id, b.user.id]).toEqual([N, M]);
    expect(users().map((u) => u.id)).toEqual([N, M]);
    expect(audit("LOGIN")).toEqual([N, M]);
  });

  it("P6 a failed sign-in with no server e-mail is recorded against its own user, never the metadata address's", () => {
    seedLocalUser(V, V_EMAIL);
    const u = tokenUser(N, "", { email: V_EMAIL });
    const { identityEmail } = signInEmails(u);
    recordDeepLinkSignInFailure({ supabaseId: N, email: identityEmail, provider: "microsoft" }, "license_blocked");
    expect(audit("LOGIN_FAILED")).toEqual([]);
  });

  it("P8 a local user stored with an empty e-mail is not selected by another account with no server e-mail", async () => {
    seedLocalUser(V, "");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", {})));
    expect(r.user.id).toBe(N);
    expect(users()).toEqual([
      { id: V, email: "", oauth_id: V },
      { id: N, email: placeholderLocalEmail(N), oauth_id: N },
    ]);
    expect(owned(V)).toEqual([1, 1, 1]);
    expect(owned(N)).toEqual([0, 0, 1]);
    expect(audit("LOGIN")).toEqual([N]);
  });

  it("P9 the same, through the sign-in failure record: nothing is written against that user", () => {
    seedLocalUser(V, "");
    recordDeepLinkSignInFailure({ supabaseId: N, email: "", provider: "microsoft" }, "license_blocked");
    recordDeepLinkSignInFailure({ supabaseId: N, email: "  ", provider: "microsoft" }, "license_blocked");
    expect(audit("LOGIN_FAILED")).toEqual([]);
  });

  it("P7 a failed sign-in with no server e-mail, own user present: recorded against it", async () => {
    await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", {})));
    seedLocalUser(V, V_EMAIL);
    recordDeepLinkSignInFailure({ supabaseId: N, email: "", provider: "microsoft" }, "device_limit");
    expect(audit("LOGIN_FAILED")).toEqual([N]);
  });
});

describe("BACKLOG-4277 provisioning: the same account still finds its own local user", () => {
  it("S1 returning account with no server e-mail, row created earlier with its metadata e-mail: found by account id", async () => {
    seedLocalUser(N, "metadata-era-4277@example.com");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", { email: "metadata-era-4277@example.com" })));
    expect(r.isNewUser).toBe(false);
    expect(r.user.id).toBe(N);
    expect(users()).toEqual([{ id: N, email: "metadata-era-4277@example.com", oauth_id: N }]);
    expect(owned(N)).toEqual([1, 1, 2]);
  });

  it("S2 returning account with no server e-mail whose row has another oauth_id: found by users_local.id", async () => {
    seedLocalUser(N, placeholderLocalEmail(N), "provider-sub-other");
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", {})));
    expect(r.isNewUser).toBe(false);
    expect(r.user.id).toBe(N);
    expect(users().map((u) => u.id)).toEqual([N]);
  });

  it("S3 older local id with oauth_id = account id, no server e-mail: not used; the account gets its own user", async () => {
    seedLocalUser(LEGACY, "legacy-4277@example.com", N);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, "", { email: "legacy-4277@example.com" })));
    expect(r.user.id).toBe(N);
    expect(r.isNewUser).toBe(true);
    expect(users().map((u) => u.id)).toEqual([N, LEGACY]);
    expect(owned(N)).toEqual([0, 0, 1]);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
  });

  it("S4 older local id with oauth_id = account id, server e-mail set: not used; the account gets its own user with the placeholder e-mail", async () => {
    seedLocalUser(LEGACY, N_EMAIL, N);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, {})));
    expect(r.user.id).toBe(N);
    expect(r.user.email).toBe(placeholderLocalEmail(N));
    expect(users().map((u) => u.id)).toEqual([N, LEGACY]);
    expect(owned(N)).toEqual([0, 0, 1]);
    expect(owned(LEGACY)).toEqual([1, 1, 1]);
  });

  it("S5 returning account with the server e-mail set: same row, not new", async () => {
    seedLocalUser(N, N_EMAIL);
    const r = await provisionDeepLinkSignIn(pendingFrom(tokenUser(N, N_EMAIL, { email: V_EMAIL })));
    expect(r.isNewUser).toBe(false);
    expect(users()).toEqual([{ id: N, email: N_EMAIL, oauth_id: N }]);
  });
});
