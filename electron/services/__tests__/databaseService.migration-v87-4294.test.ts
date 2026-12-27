/**
 * @jest-environment node
 *
 * BACKLOG-4294: migration v87 (edits of deals between computers: five local tables), run through the real chain runner
 * on the SQLite handle of the Keepr Cloud suites (the suite title says which driver ran).
 *
 *   V87a  a v86 profile with rows opens to v87: the five tables, empty; every existing catalog entry and row unchanged
 *   V87b  a fresh install and an upgraded profile carry the same catalog text for the new tables
 *   V87c  a second run changes nothing; on a fresh install the migration is a no-op
 *   V87d  an interrupted v87 leaves version 86 and none of the tables, and the next open completes it
 *   V87e  no trigger is made by the migration or by the trigger rule: nothing is tracked yet
 *   V87f  an older build opens the file: its trigger rule drops the trigger it does not know, writes go on; back on this
 *         build the trigger is made again and every tracked account reads the feed from 0
 */
import crypto from "crypto";
import fs from "fs";
import path from "path";

jest.mock("electron", () => ({
  app: {
    getPath: jest.fn(() => "/tmp/unset-4294-v87"),
    isPackaged: true,
    isReady: jest.fn(() => true),
    whenReady: jest.fn(() => Promise.resolve()),
    quit: jest.fn(),
  },
  dialog: { showMessageBox: jest.fn().mockResolvedValue({ response: 0 }) },
  BrowserWindow: { getAllWindows: jest.fn(() => []) },
}));
jest.mock("@sentry/electron/main", () => ({
  captureException: jest.fn(),
  setUser: jest.fn(),
  addBreadcrumb: jest.fn(),
  flush: jest.fn().mockResolvedValue(true),
}));

import { DRIVER, openTestDb, type TestDb } from "../cloudSync/__tests__/helpers/sqlite";
import { dealId, enableUser, insertDeal, seedUser, USER_A, PROJECT } from "../cloudSync/__tests__/helpers/fixtures";

import { CLOUD_SYNC_DEAL_TABLES } from "../db/cloudSyncDealSql";
import { applyCloudSyncTriggerRule } from "../db/cloudSyncTriggers";
import { getDealCursor, startDealTracking } from "../db/cloudSyncDealDbService";

const SCHEMA = fs.readFileSync(path.join(__dirname, "..", "..", "database", "schema.sql"), "utf8");
/** `git show a94d2a44f:electron/database/schema.sql | shasum -a 256` (the last v86 build). */
const V86_SCHEMA_SHA256 = "aab0d083e4c08ba7801f92fce73d487905968ae3afdcd114517ecb1d986e7871";
const NEW_TABLES = [...CLOUD_SYNC_DEAL_TABLES].sort();

function v86Schema(): string {
  const lines = SCHEMA.split("\n");
  const start = lines.findIndex((l) => l.includes("BACKLOG-4294 D1 (migration v87"));
  const end = lines.findIndex((l) => l.includes("BACKLOG-4294 D1 END"));
  if (start < 0 || end < start) throw new Error("v87 block not found in schema.sql");
  return [...lines.slice(0, start), ...lines.slice(end + 1)].join("\n");
}

interface MigrationEntry {
  version: number;
  migrate: (d: unknown) => void;
}
// eslint-disable-next-line @typescript-eslint/no-require-imports
const service = () => require("../databaseService").default as { _runVersionedMigrations: (dry: boolean, db: unknown) => Promise<unknown> };
const v87 = (): MigrationEntry => (service().constructor as unknown as { MIGRATIONS: MigrationEntry[] }).MIGRATIONS.find((m) => m.version === 87)!;
const version = (db: TestDb) => (db.prepare("SELECT version FROM schema_version WHERE id = 1").get() as { version: number }).version;
const catalog = (db: TestDb) => db.prepare("SELECT type, name, tbl_name, rootpage, sql FROM sqlite_master ORDER BY type, name").all() as Array<{ name: string; tbl_name: string; sql: string | null }>;
const newText = (db: TestDb) => catalog(db).filter((c) => NEW_TABLES.includes(c.tbl_name as never) && c.sql !== null).map((c) => [c.name, (c.sql as string).replace(/\r\n/g, "\n")]);
const tables = (db: TestDb) => (db.prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").all() as Array<{ name: string }>).map((r) => r.name);
const rows = (db: TestDb, of: string[]) => Object.fromEntries(of.map((t) => [t, (db.prepare(`SELECT * FROM "${t}"`).all() as object[]).map((r) => JSON.stringify(r)).sort()]));
const triggers = (db: TestDb) => (db.prepare("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'trg_cloud_sync_%' ORDER BY name").all() as Array<{ name: string }>).map((r) => r.name);

function v86Profile(): TestDb {
  const db = openTestDb();
  db.exec(v86Schema());
  db.prepare("UPDATE schema_version SET version = 86 WHERE id = 1").run();
  seedUser(db, USER_A, "a@example.test");
  insertDeal(db, dealId(87001), USER_A, { sale_price: 500000 });
  enableUser(db, USER_A);
  return db;
}

describe(`migration v87: edits of deals between computers, local tables (${DRIVER})`, () => {
  it("V87-FIXTURE: this build's schema.sql without the v87 block is the last v86 build's schema.sql byte for byte", () => {
    expect(crypto.createHash("sha256").update(v86Schema().replace(/\r\n/g, "\n")).digest("hex")).toBe(V86_SCHEMA_SHA256);
  });

  it("V87a a v86 profile with rows opens to v87: the five tables exist and are empty; every existing catalog entry and row is unchanged", async () => {
    const db = v86Profile();
    const before = catalog(db);
    const names = tables(db);
    const data = rows(db, names.filter((n) => n !== "schema_version"));
    expect(names.filter((t) => NEW_TABLES.includes(t as never))).toEqual([]);
    await service()._runVersionedMigrations(false, db);
    expect(version(db)).toBe(87);
    expect(catalog(db).filter((c) => !NEW_TABLES.includes(c.tbl_name as never))).toEqual(before);
    expect(rows(db, Object.keys(data))).toEqual(data);
    expect(rows(db, NEW_TABLES)).toEqual(Object.fromEntries(NEW_TABLES.map((t) => [t, []])));
  });

  it("V87b a fresh install and an upgraded profile carry the same catalog text, chain only and in the real open order", async () => {
    const fresh = openTestDb();
    fresh.exec(SCHEMA);
    const chainOnly = v86Profile();
    v87().migrate(chainOnly);
    const realOrder = v86Profile();
    realOrder.exec(SCHEMA);
    await service()._runVersionedMigrations(false, realOrder);
    expect(newText(fresh).map(([n]) => n)).toEqual(NEW_TABLES);
    expect(newText(chainOnly)).toEqual(newText(fresh));
    expect(newText(realOrder)).toEqual(newText(fresh));
  });

  it("V87c a second run changes nothing; on a fresh install the migration is a no-op", async () => {
    const db = v86Profile();
    await service()._runVersionedMigrations(false, db);
    const once = catalog(db);
    v87().migrate(db);
    await service()._runVersionedMigrations(false, db);
    expect(catalog(db)).toEqual(once);
    const fresh = openTestDb();
    fresh.exec(SCHEMA);
    const was = catalog(fresh);
    v87().migrate(fresh);
    expect(catalog(fresh)).toEqual(was);
  });

  it("V87d an interrupted v87 leaves version 86 and none of the tables; the next open completes it", async () => {
    const db = v86Profile();
    const before = catalog(db);
    const entry = v87();
    const real = entry.migrate;
    entry.migrate = (d) => {
      real(d);
      throw new Error("interrupted after the v87 DDL");
    };
    try {
      await expect(service()._runVersionedMigrations(false, db)).rejects.toThrow(/Migration 87 .*remains at version 86/);
    } finally {
      entry.migrate = real;
    }
    expect(version(db)).toBe(86);
    expect(catalog(db)).toEqual(before);
    await service()._runVersionedMigrations(false, db);
    expect(newText(db).map(([n]) => n)).toEqual(NEW_TABLES);
  });

  it("V87e nothing is tracked after the upgrade: the trigger rule makes the triggers of 2.53.0 and no other", async () => {
    const db = v86Profile();
    await service()._runVersionedMigrations(false, db);
    applyCloudSyncTriggerRule(db);
    expect(triggers(db)).toHaveLength(37);
    expect(triggers(db)).not.toContain("trg_cloud_sync_deal_edit");
  });

  it("V87f an older build drops the trigger it does not know and writes on; back on this build the feed is read from 0", async () => {
    const db = v86Profile();
    await service()._runVersionedMigrations(false, db);
    db.prepare("INSERT INTO cloud_sync_install (project_ref, install_id, machine_hash, created_at) VALUES (?, ?, NULL, '2027-01-01T00:00:00.000Z')").run(PROJECT, dealId(87002));
    startDealTracking(db, PROJECT, USER_A, new Date("2027-01-10T12:00:00.000Z"));
    applyCloudSyncTriggerRule(db);
    expect(triggers(db)).toContain("trg_cloud_sync_deal_edit");
    db.prepare("UPDATE cloud_sync_deal_cursor SET last_seq = 44, horizon = 0, full_pull_owed = 0").run();
    // what ensureCloudSyncTriggers of every released build does with a name it does not know (cloudSyncTriggers.ts)
    db.prepare("DROP TRIGGER trg_cloud_sync_deal_edit").run();
    db.prepare("UPDATE transactions SET sale_price = 470000 WHERE id = ?").run(dealId(87001));
    expect(rows(db, ["cloud_sync_deal_outbox"]).cloud_sync_deal_outbox).toEqual([]);
    applyCloudSyncTriggerRule(db);
    expect(getDealCursor(db, PROJECT, USER_A)).toMatchObject({ last_seq: 0, horizon: null, full_pull_owed: 1, full_pull_kind: null });
    // and an unchanged trigger owes nothing
    db.prepare("UPDATE cloud_sync_deal_cursor SET last_seq = 44, horizon = 0, full_pull_owed = 0").run();
    applyCloudSyncTriggerRule(db);
    expect(getDealCursor(db, PROJECT, USER_A)).toMatchObject({ last_seq: 44, full_pull_owed: 0 });
  });
});
