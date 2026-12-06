/**
 * @jest-environment node
 */
// BACKLOG-4274 P4 (MF2): the persisted coverage mark `email_sync_state.last_reconciled_at`.
//
// Real schema on a real database (`openTestDb`: the production driver in CI,
// node:sqlite where that cannot load). The two properties under test are about
// rows — "no row is ever created" and "the value only moves forward" — so a
// mocked `dbRun` could not separate a correct UPDATE from an UPSERT.

import * as nodePath from "path";
import * as fs from "fs";
import { openTestDb, type TestDb } from "../../__tests__/helpers/syncSqliteDriver";

let db: TestDb;

jest.mock("../core/dbConnection", () => ({
  dbGet: (sql: string, params: unknown[] = []) => db.prepare(sql).get(...params),
  dbAll: (sql: string, params: unknown[] = []) => db.prepare(sql).all(...params),
  dbRun: (sql: string, params: unknown[] = []) => db.prepare(sql).run(...params),
}));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

import { advanceReconciledMark, getReconciledMark } from "../emailSyncStateService";
import { getEmailFloor } from "../../auditCoverageService";

const SCHEMA = nodePath.join(__dirname, "..", "..", "..", "database", "schema.sql");
const USER = "user-4274";
const ACCT = "acct-outlook";

const rowCount = (): number =>
  (db.prepare(`SELECT COUNT(*) AS n FROM email_sync_state`).get() as { n: number }).n;

beforeEach(() => {
  db = openTestDb();
  db.exec("PRAGMA foreign_keys = OFF");
  db.exec(fs.readFileSync(SCHEMA, "utf8"));
  db.exec("PRAGMA foreign_keys = ON");
  db.prepare(
    `INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, 'agent@example.com', 'microsoft', 'oid-4274')`,
  ).run(USER);
});

afterEach(() => db.close());

describe("advanceReconciledMark", () => {
  it("never creates a row: an account with no state row stays without one, and audit coverage is unchanged", () => {
    const floorBefore = getEmailFloor(USER);

    expect(advanceReconciledMark(USER, ACCT, "2026-07-01T10:00:00.000Z")).toBe(false);

    expect(rowCount()).toBe(0);
    expect(getReconciledMark(USER, ACCT)).toBeNull();
    expect(getEmailFloor(USER)).toEqual(floorBefore);
  });

  it("writes the first value onto an existing row and leaves its other columns alone", () => {
    db.prepare(
      `INSERT INTO email_sync_state (user_id, account_id, provider, oldest_cached_at, newest_cached_at)
       VALUES (?, ?, 'microsoft', '2026-05-01T00:00:00.000Z', '2026-06-01T00:00:00.000Z')`,
    ).run(USER, ACCT);

    expect(advanceReconciledMark(USER, ACCT, "2026-07-01T10:00:00.000Z")).toBe(true);

    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01T10:00:00.000Z");
    expect(
      db.prepare(`SELECT oldest_cached_at, newest_cached_at FROM email_sync_state`).get(),
    ).toEqual({ oldest_cached_at: "2026-05-01T00:00:00.000Z", newest_cached_at: "2026-06-01T00:00:00.000Z" });
  });

  it("only moves forward — an equal or older value is refused, including across text formats", () => {
    db.prepare(
      `INSERT INTO email_sync_state (user_id, account_id, provider, last_reconciled_at)
       VALUES (?, ?, 'microsoft', '2026-07-01 10:00:00')`,
    ).run(USER, ACCT);

    // Older (as text '2026-07-01T09…' sorts AFTER '2026-07-01 10…').
    expect(advanceReconciledMark(USER, ACCT, "2026-07-01T09:00:00.000Z")).toBe(false);
    // Equal instant, other format.
    expect(advanceReconciledMark(USER, ACCT, "2026-07-01T10:00:00.000Z")).toBe(false);
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01 10:00:00");

    expect(advanceReconciledMark(USER, ACCT, "2026-07-01T10:00:00.001Z")).toBe(true);
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01T10:00:00.001Z");
  });

  it("is keyed by (user, account): another account's row is not touched", () => {
    db.prepare(
      `INSERT INTO email_sync_state (user_id, account_id, provider) VALUES (?, 'acct-other', 'google')`,
    ).run(USER);

    expect(advanceReconciledMark(USER, ACCT, "2026-07-01T10:00:00.000Z")).toBe(false);
    expect(getReconciledMark(USER, "acct-other")).toBeNull();
  });
});

describe("two Keepr users on one Mac", () => {
  // Account ids are per-user token ids in practice; the SAME id string under
  // two users is used here so that a statement keyed without the user is seen.
  const OTHER = "user-4274-b";
  beforeEach(() => {
    db.prepare(
      `INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, 'second@example.org', 'google', 'oid-4274-b')`,
    ).run(OTHER);
    db.prepare(
      `INSERT INTO email_sync_state (user_id, account_id, provider, last_reconciled_at) VALUES (?, ?, 'microsoft', '2026-07-01T08:00:00.000Z')`,
    ).run(USER, ACCT);
    db.prepare(
      `INSERT INTO email_sync_state (user_id, account_id, provider, last_reconciled_at) VALUES (?, ?, 'microsoft', '2026-07-01T06:00:00.000Z')`,
    ).run(OTHER, ACCT);
  });

  it("user B never reads user A's mark", () => {
    expect(getReconciledMark(OTHER, ACCT)).toBe("2026-07-01T06:00:00.000Z");
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01T08:00:00.000Z");
  });

  it("user B's advance never moves user A's mark", () => {
    expect(advanceReconciledMark(OTHER, ACCT, "2026-07-01T12:00:00.000Z")).toBe(true);
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01T08:00:00.000Z");
    expect(getReconciledMark(OTHER, ACCT)).toBe("2026-07-01T12:00:00.000Z");
  });
});
