/**
 * @jest-environment node
 *
 * BACKLOG-4271 S3-C — migration v86 (the "all" upload level: cloud_sync_scope_dirty, cloud_sync_scope_state and its
 * index, cloud_sync_scope_seen).
 *
 * Runs on the SQLite handle of the Keepr Cloud suites (cloudSync/__tests__/helpers/sqlite.ts): the bundled driver
 * when it loads under jest (CI's Test & Lint job, where `npm test` flips the native module), else Node's built-in
 * `node:sqlite` (the suite title says which ran).
 *
 * The v85 side is this build's schema.sql with the v86 block removed; V86-FIXTURE pins that the result is
 * byte-for-byte the schema.sql of int-portal/cloud-messages-1 at c67c4664d (the last v85 build). The migration is
 * run through the real chain runner (`_runVersionedMigrations`: one transaction per migration, the version written
 * inside it), so V86a and V86d exercise the same transaction the app uses.
 *
 *   V86a (C-UP-1)  a v85 profile with rows opens to v86 with the three tables and the index, empty; every existing
 *                  catalog entry (type, name, table, root page, SQL) and every existing row is unchanged
 *   V86b           a fresh install and an upgraded v85 profile carry the same catalog text for the new objects
 *                  (chain only, and in the real open order: schema.sql, then the chain)
 *   V86c           a second run changes nothing; on a fresh install the migration is a no-op
 *   V86d           an interrupted v86 (its migrate throws after its DDL) leaves version 85 and none of the new objects
 *   V86e           v86 follows v85 and the chain has no gap
 */
import crypto from "crypto";
import fs from "fs";
import path from "path";

jest.mock("electron", () => ({
  app: {
    getPath: jest.fn(() => "/tmp/unset-4271-v86"),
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
import { dealId, enableUser, insertDeal, seedUser, USER_A, USER_B, PROJECT } from "../cloudSync/__tests__/helpers/fixtures";
import { addEmail, addText, fz } from "../cloudSync/__tests__/helpers/messageFixtures";

const SCHEMA = fs.readFileSync(path.join(__dirname, "..", "..", "database", "schema.sql"), "utf8");

/** `git show c67c4664d:electron/database/schema.sql | shasum -a 256` (the last v85 build). */
const V85_SCHEMA_SHA256 = "de7927d6c4ccbd21fe3fdfbbae098a7cd8e413a1c2286bf963193dd06c43377b";

const NEW_TABLES = ["cloud_sync_scope_dirty", "cloud_sync_scope_seen", "cloud_sync_scope_state"];
const NEW_OBJECTS = [...NEW_TABLES, "idx_cloud_sync_scope_state_age"].sort();

/** This build's schema.sql without the v86 block (its three comment lines through its END line). */
function v85Schema(): string {
  const lines = SCHEMA.split("\n");
  const start = lines.findIndex((l) => l.includes("BACKLOG-4271 S3-C (migration v86"));
  const end = lines.findIndex((l) => l.includes("BACKLOG-4271 S3-C END"));
  if (start < 0 || end < start) throw new Error("v86 block not found in schema.sql");
  // BACKLOG-4294: the v87 block follows it and is not in that file either
  const s87 = lines.findIndex((l) => l.includes("BACKLOG-4294 D1 (migration v87"));
  const e87 = lines.findIndex((l) => l.includes("BACKLOG-4294 D1 END"));
  if (s87 !== end + 1 || e87 < s87) throw new Error("v87 block not found after the v86 block in schema.sql");
  return [...lines.slice(0, start), ...lines.slice(e87 + 1)].join("\n");
}

interface MigrationEntry {
  version: number;
  migrate: (d: unknown) => void;
}
// eslint-disable-next-line @typescript-eslint/no-require-imports
const service = () => require("../databaseService").default as { _runVersionedMigrations: (dry: boolean, db: unknown) => Promise<unknown> };
const migrations = (): MigrationEntry[] => (service().constructor as unknown as { MIGRATIONS: MigrationEntry[] }).MIGRATIONS;
const v86 = (): MigrationEntry => migrations().find((m) => m.version === 86)!;

const version = (db: TestDb) => (db.prepare("SELECT version FROM schema_version WHERE id = 1").get() as { version: number }).version;

interface CatalogRow {
  type: string;
  name: string;
  tbl_name: string;
  rootpage: number;
  sql: string | null;
}
const catalog = (db: TestDb): CatalogRow[] =>
  db.prepare("SELECT type, name, tbl_name, rootpage, sql FROM sqlite_master ORDER BY type, name").all() as CatalogRow[];
const newObjectText = (db: TestDb) =>
  (db.prepare(`SELECT name, sql FROM sqlite_master WHERE name IN (${NEW_OBJECTS.map(() => "?").join(", ")}) ORDER BY name`).all(...NEW_OBJECTS) as Array<{ name: string; sql: string }>)
    // a Windows checkout may give schema.sql CRLF line ends; SQLite keeps the text as written
    .map((o) => ({ name: o.name, sql: o.sql.replace(/\r\n/g, "\n") }));

/** Every row of every table, as sorted JSON (a table's row order is not part of the claim). */
function rows(db: TestDb, tables: string[]): Record<string, string[]> {
  return Object.fromEntries(tables.map((t) => [t, (db.prepare(`SELECT * FROM "${t}"`).all() as object[]).map((r) => JSON.stringify(r)).sort()]));
}
const tableNames = (db: TestDb) =>
  (db.prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").all() as Array<{ name: string }>).map((r) => r.name);

/** A v85 profile as the app leaves it: v85's schema.sql, the chain recorded at 85, a user with Keepr Cloud on. */
function v85Profile(): TestDb {
  const db = openTestDb();
  db.exec(v85Schema());
  db.prepare("UPDATE schema_version SET version = 85 WHERE id = 1").run();
  seedUser(db, USER_A, "a@example.test");
  seedUser(db, USER_B, "b@example.test");
  const deal = dealId(86001);
  insertDeal(db, deal, USER_A);
  addText(db, fz(86, 1));
  addEmail(db, fz(86, 2));
  addText(db, fz(86, 3), { user: USER_B, externalId: "guid-86-b" });
  enableUser(db, USER_A);
  db.prepare(
    "INSERT INTO cloud_sync_state (project_ref, owner_user_id, entity, local_id, transaction_id, cloud_id, content_hash, hash_version, updated_at) VALUES (?, ?, 'deal', ?, ?, 'cloud-1', 'h1', 1, '2026-12-01T00:00:00.000Z')",
  ).run(PROJECT, USER_A, deal, deal);
  db.prepare("INSERT INTO cloud_sync_dirty (transaction_id, generation, marked_at) VALUES (?, 3, '2026-12-01T00:00:00.000Z')").run(deal);
  return db;
}

describe(`migration v86: the "all" upload level's local tables (${DRIVER})`, () => {
  // BACKLOG-4294: the list as v86 shipped, without v87 (which only adds tables of its own: migration-v87-4294.test.ts)
  let later: MigrationEntry[] = [];
  beforeAll(() => {
    later = migrations().splice(migrations().findIndex((m) => m.version === 87));
    expect(later.map((m) => m.version)).toEqual([87]);
  });
  afterAll(() => void migrations().push(...later));

  it("V86-FIXTURE: this build's schema.sql without the v86 block is c67c4664d's schema.sql byte-for-byte", () => {
    // compared with LF line ends, as git stores the file (a Windows checkout may convert them)
    expect(crypto.createHash("sha256").update(v85Schema().replace(/\r\n/g, "\n")).digest("hex")).toBe(V85_SCHEMA_SHA256);
  });

  it("V86a (C-UP-1) a v85 profile with rows opens to v86 through the chain runner: the three tables and the index exist and are empty; every existing catalog entry and every existing row is unchanged", async () => {
    const db = v85Profile();
    const beforeCatalog = catalog(db);
    const beforeTables = tableNames(db);
    const beforeRows = rows(db, beforeTables);
    expect(beforeTables.filter((t) => NEW_TABLES.includes(t))).toEqual([]);
    expect(beforeRows.cloud_sync_state).toHaveLength(1);
    expect(beforeRows.messages).toHaveLength(2);

    await service()._runVersionedMigrations(false, db);

    expect(version(db)).toBe(86);
    const after = catalog(db);
    // new objects = the three tables and every index on them (the named one and their primary-key autoindexes)
    expect(after.filter((c) => !NEW_TABLES.includes(c.tbl_name))).toEqual(beforeCatalog);
    expect(after.filter((c) => NEW_TABLES.includes(c.tbl_name) && c.sql !== null).map((c) => c.name).sort()).toEqual(NEW_OBJECTS);
    expect(rows(db, beforeTables)).toEqual({ ...beforeRows, schema_version: rows(db, ["schema_version"]).schema_version });
    // the version row changed only in its version and its stamps
    expect(rows(db, NEW_TABLES)).toEqual(Object.fromEntries(NEW_TABLES.map((t) => [t, []])));
    db.close();
  });

  it("V86b a fresh install and an upgraded v85 profile carry the same catalog text for the new objects (chain only, and schema.sql then the chain)", async () => {
    const fresh = openTestDb();
    fresh.exec(SCHEMA);
    const chainOnly = v85Profile();
    v86().migrate(chainOnly);
    const realOrder = v85Profile();
    realOrder.exec(SCHEMA); // the real open order: schema.sql on every open, then the chain
    await service()._runVersionedMigrations(false, realOrder);
    expect(newObjectText(fresh).map((o) => o.name)).toEqual(NEW_OBJECTS);
    expect(newObjectText(chainOnly)).toEqual(newObjectText(fresh));
    expect(newObjectText(realOrder)).toEqual(newObjectText(fresh));
    for (const t of NEW_TABLES) {
      expect([t, chainOnly.prepare(`PRAGMA table_info(${t})`).all()]).toEqual([t, fresh.prepare(`PRAGMA table_info(${t})`).all()]);
    }
    fresh.close();
    chainOnly.close();
    realOrder.close();
  });

  it("V86c a second run changes nothing; on a fresh install the migration is a no-op", async () => {
    const db = v85Profile();
    await service()._runVersionedMigrations(false, db);
    const cat = catalog(db);
    const all = rows(db, tableNames(db));
    v86().migrate(db);
    await service()._runVersionedMigrations(false, db);
    expect(catalog(db)).toEqual(cat);
    expect(rows(db, tableNames(db))).toEqual(all);
    const fresh = openTestDb();
    fresh.exec(SCHEMA);
    const freshCat = catalog(fresh);
    v86().migrate(fresh);
    expect(catalog(fresh)).toEqual(freshCat);
    db.close();
    fresh.close();
  });

  it("V86d an interrupted v86 (its migrate throws after its DDL ran) leaves version 85, none of the new objects, and every existing catalog entry and row unchanged", async () => {
    const db = v85Profile();
    const beforeCatalog = catalog(db);
    const beforeRows = rows(db, tableNames(db));
    const entry = v86();
    const real = entry.migrate;
    entry.migrate = (d) => {
      real(d);
      throw new Error("interrupted after the v86 DDL");
    };
    try {
      await expect(service()._runVersionedMigrations(false, db)).rejects.toThrow(/Migration 86 .*interrupted after the v86 DDL.*remains at version 85/);
    } finally {
      entry.migrate = real;
    }
    expect(version(db)).toBe(85);
    expect(catalog(db)).toEqual(beforeCatalog);
    expect(rows(db, tableNames(db))).toEqual(beforeRows);
    // and the next open completes it
    await service()._runVersionedMigrations(false, db);
    expect(version(db)).toBe(86);
    expect(newObjectText(db).map((o) => o.name)).toEqual(NEW_OBJECTS);
    db.close();
  });

  it("V86e v86 follows v85 and the chain has no gap", () => {
    const versions = migrations().map((m) => m.version);
    expect(versions.indexOf(86)).toBe(versions.indexOf(85) + 1);
    expect(Math.max(...versions)).toBe(86);
  });
});
