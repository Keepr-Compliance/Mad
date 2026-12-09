/**
 * @jest-environment node
 */

/**
 * BACKLOG-4075: unifying a local user id moves EVERY user-owned row.
 *
 * REAL driver, REAL migrated schema (databaseService.runMigrations on a temp
 * file DB), REAL `migrateUserIdForUnification`. Before this item the writer
 * hand-listed 14 tables (3 absent, 3 without `user_id`) and missed 33 of the
 * 41 that reference `users_local`; `foreign_keys = OFF` hid the orphans.
 * The orphan check is SQLite's own `PRAGMA foreign_key_check`, never the
 * code under test.
 */
import fs from "fs";
import os from "os";
import path from "path";
import type { Database as DatabaseType } from "better-sqlite3";

jest.mock("electron", () => ({ app: { getPath: jest.fn(() => "/mock/user/data") } }));
jest.mock("@sentry/electron/main", () => ({
  captureException: jest.fn(),
  captureMessage: jest.fn(),
  setUser: jest.fn(),
  addBreadcrumb: jest.fn(),
  flush: jest.fn().mockResolvedValue(true),
}));
jest.mock("../../logService", () => {
  const m = {
    info: jest.fn().mockResolvedValue(undefined),
    debug: jest.fn().mockResolvedValue(undefined),
    warn: jest.fn().mockResolvedValue(undefined),
    error: jest.fn().mockResolvedValue(undefined),
  };
  return { __esModule: true, default: m, logService: m };
});
jest.mock("../../databaseEncryptionService", () => {
  const m = {
    initialize: jest.fn().mockResolvedValue(undefined),
    getEncryptionKey: jest.fn().mockResolvedValue("k"),
    isDatabaseEncrypted: jest.fn().mockResolvedValue(false),
    getCachedKey: jest.fn(() => "k"),
    getKeyMetadata: jest.fn().mockResolvedValue({}),
  };
  return { __esModule: true, default: m, databaseEncryptionService: m };
});

import { setDb, setDbPath, setEncryptionKey } from "../core/dbConnection";
import { APPEND_ONLY_USER_TABLES, createUserSync, listUserIdColumns, migrateUserIdForUnification } from "../userDbService";
import { createSessionSync } from "../sessionDbService";
import { insertAuditLogSync, markAuditLogsSynced, repairAuditUpdateTrigger } from "../auditLogDbService";

// eslint-disable-next-line @typescript-eslint/no-require-imports
const RealDatabase = require(
  path.join(__dirname, "..", "..", "..", "..", "node_modules", "better-sqlite3-multiple-ciphers"),
) as typeof import("better-sqlite3-multiple-ciphers");

// Invented ids and addresses.
const LEGACY = "40750000-0000-4000-8000-0000000000c9"; // pii-allow-uuid: invented fixture id
const SUPA = "40750000-0000-4000-8000-0000000000a1"; // pii-allow-uuid: invented fixture id
const EMAIL = "agent-4075@example.test";
const OTHER = "40750000-0000-4000-8000-0000000000b1"; // pii-allow-uuid: invented fixture id (an unrelated account on the same Mac)

/** The 8 tables that store the owner's local id in `user_id` with no FK (decided in listUserIdColumns). */
const USER_ID_WITHOUT_FK = [
  // BACKLOG-4243: Keepr Cloud on/off per user on this computer (rows only for session users).
  "cloud_sync_settings",
  "contact_link_proposals",
  "contact_link_verdicts",
  "contact_source_links",
  "mail_folder_names",
  "mail_folder_refs",
  "rcs_cache_staging_chats",
  "rcs_cache_staging_jobs",
  "transaction_unlocks_cache",
];

describe("BACKLOG-4075: migrateUserIdForUnification on the migrated schema", () => {
  jest.setTimeout(120000);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  let service: any;
  let db: DatabaseType;
  let tmp: string;
  let template: string;

  beforeAll(async () => {
    tmp = fs.mkdtempSync(path.join(os.tmpdir(), "keepr-4075-unify-"));
    template = path.join(tmp, "template.db");
    db = new RealDatabase(template) as DatabaseType;
    db.pragma("foreign_keys = ON");
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    service = require("../../databaseService").default;
    service.db = db;
    service.dbPath = template;
    service.encryptionKey = "k";
    setDb(db);
    setDbPath(template);
    setEncryptionKey("k");
    await service.runMigrations();
    (service.db as DatabaseType).close();
    service.db = null;
  });

  beforeEach(() => {
    const f = path.join(tmp, `case-${Date.now()}-${Math.random().toString(36).slice(2)}.db`);
    fs.copyFileSync(template, f);
    db = new RealDatabase(f) as DatabaseType;
    db.pragma("foreign_keys = ON");
    setDb(db);
  });

  afterEach(() => {
    db.close();
  });

  afterAll(() => {
    setDb(null as never);
    fs.rmSync(tmp, { recursive: true, force: true });
  });

  /** A legacy local user by the real producer, with rows in tables the old hand list missed. */
  function seedLegacy(): void {
    createUserSync({
      id: LEGACY,
      email: EMAIL,
      display_name: "agent",
      oauth_provider: "google",
      // BACKLOG-4277: the row carries the account id (a pre-1507G deep-link row); only such a row is moved.
      oauth_id: SUPA,
      subscription_tier: "free",
      subscription_status: "trial",
      is_active: true,
    } as never);
    createSessionSync(LEGACY);
    db.prepare("INSERT INTO transactions (id, user_id, property_address) VALUES ('tx-1', ?, '1 Fixture Way')").run(LEGACY);
    db.prepare("INSERT INTO contacts (id, user_id, display_name, source, is_imported) VALUES ('ct-1', ?, 'Fixture Contact', 'manual', 1)").run(LEGACY);
    db.prepare("INSERT INTO llm_settings (id, user_id) VALUES ('llm-1', ?)").run(LEGACY);
    db.prepare("INSERT INTO learn_mode_settings (id, user_id, enabled, created_at, updated_at) VALUES ('lm-1', ?, 1, 'x', 'x')").run(LEGACY);
  }

  const owned = (uid: string) =>
    ["transactions", "contacts", "sessions", "llm_settings", "learn_mode_settings"].map(
      (t) => (db.prepare(`SELECT count(*) AS n FROM ${t} WHERE user_id = ?`).get(uid) as { n: number }).n,
    );
  const fkViolations = () => (db.prepare("PRAGMA foreign_key_check").all() as Array<{ table: string }>).map((r) => r.table);

  it("U1 every user-owned row moves: no foreign-key orphans, nothing left under the old id", async () => {
    seedLegacy();
    expect(fkViolations()).toEqual([]);
    await migrateUserIdForUnification(LEGACY, SUPA);
    expect((db.prepare("SELECT id FROM users_local").all() as Array<{ id: string }>).map((r) => r.id)).toEqual([SUPA]);
    expect(owned(SUPA)).toEqual([1, 1, 1, 1, 1]);
    expect(owned(LEGACY)).toEqual([0, 0, 0, 0, 0]);
    expect(fkViolations()).toEqual([]);
    expect(db.pragma("foreign_keys", { simple: true })).toBe(1);
  });

  it("U2 the derived list is every FK to users_local plus exactly the 9 user_id tables without one", () => {
    const fkTables = (db.prepare(
      "SELECT DISTINCT m.name AS t FROM sqlite_master m, pragma_foreign_key_list(m.name) f WHERE m.type = 'table' AND f.\"table\" = 'users_local' ORDER BY 1",
    ).all() as Array<{ t: string }>).map((r) => r.t);
    expect(fkTables.length).toBeGreaterThan(30);
    const derived = listUserIdColumns(db);
    // BACKLOG-4263 PR-4c: the deal archive's owner column is the one FK to users_local not named user_id; it moves
    // with the user like every other (a restore maps the ids inside its payload to the current owner).
    expect(derived.filter((d) => d.column !== "user_id")).toEqual([{ table: "cloud_sync_deal_archive", column: "owner_user_id" }]);
    expect(derived.map((d) => d.table).sort()).toEqual([...fkTables, ...USER_ID_WITHOUT_FK].sort());
  });

  /**
   * One unsynced and one already-synced audit row for the legacy id (by the real
   * producer, then marked synced by the real writer), plus one unsynced row of an
   * unrelated account on the same Mac, which a unification must not touch.
   */
  async function seedAudit(): Promise<void> {
    createUserSync({
      id: OTHER,
      email: "agent-other-4075@example.test",
      display_name: "other",
      oauth_provider: "google",
      oauth_id: "google-sub-other",
      subscription_tier: "free",
      subscription_status: "trial",
      is_active: true,
    } as never);
    for (const id of ["al-unsynced", "al-synced"]) {
      insertAuditLogSync({ id, timestamp: new Date("2026-01-10T00:00:00Z"), userId: LEGACY, action: "LOGIN", resourceType: "SESSION", success: true } as never);
    }
    insertAuditLogSync({ id: "al-other", timestamp: new Date("2026-01-10T00:00:00Z"), userId: OTHER, action: "LOGIN", resourceType: "SESSION", success: true } as never);
    await markAuditLogsSynced(["al-synced"]);
  }
  const auditOwner = () =>
    Object.fromEntries((db.prepare("SELECT id, user_id FROM audit_logs ORDER BY id").all() as Array<{ id: string; user_id: string }>).map((r) => [r.id, r.user_id]));
  const triggerSql = () =>
    (db.prepare("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = 'prevent_audit_update'").get() as { sql: string } | undefined)?.sql ?? null;
  const tamper = (): string => {
    try {
      db.prepare("UPDATE audit_logs SET resource_id = 'tampered', synced_at = 'x' WHERE id = 'al-unsynced'").run();
      return "allowed";
    } catch (e) {
      return String(e);
    }
  };

  it("U4 a legacy user with audit history: unification commits; UNSYNCED audit rows move to the new id, SYNCED rows keep the old id (as their cloud copy)", async () => {
    seedLegacy();
    await seedAudit();
    const strictBefore = triggerSql();
    await migrateUserIdForUnification(LEGACY, SUPA);
    expect(owned(SUPA)).toEqual([1, 1, 1, 1, 1]);
    expect(auditOwner()).toEqual({ "al-other": OTHER, "al-synced": LEGACY, "al-unsynced": SUPA });
    expect(fkViolations()).toEqual(["audit_logs"]);
    // A1: the strict trigger is back, byte-for-byte, and still refuses a tamper.
    expect(triggerSql()).toBe(strictBefore);
    expect(tamper()).toMatch(/Audit logs cannot be modified/);
  });

  it("A1 after unification BACKLOG-3023's launch check finds the trigger strict (no false repair, no report)", async () => {
    seedLegacy();
    await seedAudit();
    await migrateUserIdForUnification(LEGACY, SUPA);
    const seen: Array<string | null> = [];
    expect(repairAuditUpdateTrigger(db, (prev) => seen.push(prev))).toBe("strict");
    expect(seen).toEqual([]);
  });

  it("A2 a mid-loop failure after the audit re-key rolls the re-key back too; trigger strict", async () => {
    seedLegacy();
    await seedAudit();
    const order = listUserIdColumns(db).map((d) => d.table);
    expect(order.indexOf("audit_logs")).toBeLessThan(order.indexOf("llm_settings"));
    db.exec("CREATE TRIGGER t4075_fail_a2 BEFORE UPDATE OF user_id ON llm_settings BEGIN SELECT RAISE(ABORT, 'injected-4075-a2'); END");
    let err: unknown = null;
    try {
      await migrateUserIdForUnification(LEGACY, SUPA);
    } catch (e) {
      err = e;
    }
    expect(String(err)).toMatch(/injected-4075-a2/);
    expect(auditOwner()).toEqual({ "al-other": OTHER, "al-synced": LEGACY, "al-unsynced": LEGACY });
    expect(repairAuditUpdateTrigger(db)).toBe("strict");
    expect(tamper()).toMatch(/Audit logs cannot be modified/);
  });

  it("U5 the only user-owned table with an update-refusing trigger is the append-only list", () => {
    const owners = new Set(listUserIdColumns(db).map((d) => d.table));
    const refusing = (db.prepare(
      "SELECT DISTINCT tbl_name AS t FROM sqlite_master WHERE type = 'trigger' AND sql LIKE '%BEFORE UPDATE%' AND sql LIKE '%RAISE%'",
    ).all() as Array<{ t: string }>).map((r) => r.t).filter((t) => owners.has(t));
    expect(refusing.sort()).toEqual([...APPEND_ONLY_USER_TABLES].sort());
  });

  it("U3 a failure on the first statement (users_local primary key) changes nothing and leaves foreign keys ON; does not prove rollback", async () => {
    seedLegacy();
    // A second local row already holding the target id: the users_local UPDATE collides on the primary key.
    createUserSync({ id: SUPA, email: "other-4075@example.test", oauth_provider: "microsoft", oauth_id: SUPA, is_active: true } as never);
    expect((db.prepare("SELECT id FROM users_local ORDER BY id").all() as Array<{ id: string }>).map((r) => r.id)).toEqual([SUPA, LEGACY]);
    // Not `.rejects.toThrow`: the native driver's SqliteError can come from another
    // test file's realm in the same worker, so `instanceof Error` (which toThrow
    // relies on) is false and jest reports "did not throw". Match the message.
    let err: unknown = null;
    try {
      await migrateUserIdForUnification(LEGACY, SUPA);
    } catch (e) {
      err = e;
    }
    expect(String(err)).toMatch(/UNIQUE constraint failed: users_local\.id/);
    expect(owned(LEGACY)).toEqual([1, 1, 1, 1, 1]);
    expect(fkViolations()).toEqual([]);
    expect(db.pragma("foreign_keys", { simple: true })).toBe(1);
  });

  it("U6 a child-table UPDATE that fails mid-loop rolls back every earlier statement and leaves foreign keys ON", async () => {
    seedLegacy();
    // The failing table must sit in the MIDDLE of the real processing order, with
    // seeded rows in tables processed before AND after it. (`transactions` is the
    // last table the writer visits, so it cannot be the failing one.)
    const order = listUserIdColumns(db).map((d) => d.table);
    const failing = "llm_settings";
    const before = ["contacts", "learn_mode_settings"];
    const after = ["sessions", "transactions"];
    for (const t of before) expect(order.indexOf(t)).toBeLessThan(order.indexOf(failing));
    for (const t of after) expect(order.indexOf(t)).toBeGreaterThan(order.indexOf(failing));
    db.exec(
      `CREATE TRIGGER t4075_fail_mid_loop BEFORE UPDATE OF user_id ON ${failing} BEGIN SELECT RAISE(ABORT, 'injected-4075-mid-loop'); END`,
    );
    let err: unknown = null;
    try {
      await migrateUserIdForUnification(LEGACY, SUPA);
    } catch (e) {
      err = e;
    }
    // Message match, not `.rejects.toThrow` (cross-realm SqliteError, see U3).
    expect(String(err)).toMatch(/injected-4075-mid-loop/);
    expect((db.prepare("SELECT id FROM users_local").all() as Array<{ id: string }>).map((r) => r.id)).toEqual([LEGACY]);
    for (const t of [...before, failing, ...after]) {
      const n = (uid: string) => (db.prepare(`SELECT count(*) AS n FROM ${t} WHERE user_id = ?`).get(uid) as { n: number }).n;
      expect([t, n(LEGACY), n(SUPA)]).toEqual([t, 1, 0]);
    }
    expect(owned(LEGACY)).toEqual([1, 1, 1, 1, 1]);
    expect(owned(SUPA)).toEqual([0, 0, 0, 0, 0]);
    expect(fkViolations()).toEqual([]);
    expect(db.pragma("foreign_keys", { simple: true })).toBe(1);
  });
});
