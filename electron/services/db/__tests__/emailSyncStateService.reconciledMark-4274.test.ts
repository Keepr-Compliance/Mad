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

// The deal path's planner is imported for control (iii); its service
// neighbours are not under test here.
jest.mock("../../transactionService", () => ({ __esModule: true, default: {} }));
jest.mock("../../emailSyncService", () => ({ __esModule: true, default: {}, EMAIL_CACHE_FRESHNESS_MS: 0 }));
jest.mock("../../autoLinkService", () => ({ autoLinkCommunicationsForContact: jest.fn() }));
jest.mock("@sentry/electron/main", () => ({ addBreadcrumb: jest.fn(), captureException: jest.fn(), captureMessage: jest.fn() }));

import { advanceReconciledMark, getReconciledMark, getSyncState, ensureSyncStateRow } from "../emailSyncStateService";
import { getEmailFloor } from "../../auditCoverageService";
import { planFetchWindows } from "../../transactionSyncTrigger";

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
  // Ruling after run A: the mark is written for EVERY account (insert or
  // update). Before, this test asserted that no row was created (UPDATE only).
  // It now asserts the row that IS created holds only the mark, and that audit
  // coverage reads it exactly as it read "no row".
  it("an account with no state row gets a mark-only row, and audit coverage is the same as with no row", () => {
    const floorBefore = getEmailFloor(USER);

    expect(advanceReconciledMark(USER, ACCT, "microsoft", "2026-07-01T10:00:00.000Z")).toBe(true);

    expect(rowCount()).toBe(1);
    expect(
      db.prepare(
        `SELECT provider, phase, oldest_cached_at, newest_cached_at, cursor, failure_count, last_error, last_reconciled_at FROM email_sync_state`,
      ).get(),
    ).toEqual({
      provider: "microsoft",
      phase: "active",
      oldest_cached_at: null,
      newest_cached_at: null,
      cursor: null,
      failure_count: 0,
      last_error: null,
      last_reconciled_at: "2026-07-01T10:00:00.000Z",
    });
    expect(getEmailFloor(USER)).toEqual(floorBefore);
  });

  it("writes the first value onto an existing row and leaves its other columns alone", () => {
    db.prepare(
      `INSERT INTO email_sync_state (user_id, account_id, provider, oldest_cached_at, newest_cached_at)
       VALUES (?, ?, 'microsoft', '2026-05-01T00:00:00.000Z', '2026-06-01T00:00:00.000Z')`,
    ).run(USER, ACCT);

    expect(advanceReconciledMark(USER, ACCT, "microsoft", "2026-07-01T10:00:00.000Z")).toBe(true);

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
    expect(advanceReconciledMark(USER, ACCT, "microsoft", "2026-07-01T09:00:00.000Z")).toBe(false);
    // Equal instant, other format.
    expect(advanceReconciledMark(USER, ACCT, "microsoft", "2026-07-01T10:00:00.000Z")).toBe(false);
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01 10:00:00");

    expect(advanceReconciledMark(USER, ACCT, "microsoft", "2026-07-01T10:00:00.001Z")).toBe(true);
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01T10:00:00.001Z");
  });

  it("is keyed by (user, account): another account's row is not touched", () => {
    db.prepare(
      `INSERT INTO email_sync_state (user_id, account_id, provider) VALUES (?, 'acct-other', 'google')`,
    ).run(USER);

    expect(advanceReconciledMark(USER, ACCT, "microsoft", "2026-07-01T10:00:00.000Z")).toBe(true);
    expect(getReconciledMark(USER, "acct-other")).toBeNull();
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01T10:00:00.000Z");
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
    expect(advanceReconciledMark(OTHER, ACCT, "microsoft", "2026-07-01T12:00:00.000Z")).toBe(true);
    expect(getReconciledMark(USER, ACCT)).toBe("2026-07-01T08:00:00.000Z");
    expect(getReconciledMark(OTHER, ACCT)).toBe("2026-07-01T12:00:00.000Z");
  });
});

// ===========================================================================
// Ruling after run A, point 2. A row holding ONLY the mark counts as no row:
// (i) for audit coverage, swept over every row shape that exists today;
// (iii) for the deal path's fetch planner.
// ===========================================================================
describe("a mark-only row is invisible to audit coverage and to the deal path", () => {
  const OTHER_ACCT = "acct-gmail";
  type Shape = { name: string; today: { hasUnboundedActive: boolean; activeAccountCount: number }; insert: () => void };
  const row = (cols: Record<string, unknown>) => {
    const names = ["user_id", "account_id", "provider", ...Object.keys(cols)];
    db.prepare(`INSERT INTO email_sync_state (${names.join(", ")}) VALUES (${names.map(() => "?").join(", ")})`).run(
      USER,
      ACCT,
      "microsoft",
      ...Object.values(cols),
    );
  };
  const B = "2026-05-01T00:00:00.000Z";
  const N = "2026-06-01T00:00:00.000Z";
  const MARK = "2026-07-01T10:00:00.000Z";
  // Every shape a row of this table can have today (writers: updateCachedBounds,
  // recordSyncFailure / recordSyncSuccess, ensureSyncStateRow + setCursor, the
  // Clear phases), plus the shapes this change adds.
  const SHAPES: Shape[] = [
    { name: "no row", today: { hasUnboundedActive: false, activeAccountCount: 0 }, insert: () => undefined },
    { name: "bounded row", today: { hasUnboundedActive: false, activeAccountCount: 1 }, insert: () => row({ oldest_cached_at: B, newest_cached_at: N }) },
    { name: "no-bounds failure row", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => row({ failure_count: 1, last_error: "timeout" }) },
    { name: "error row, count reset", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => row({ failure_count: 0, last_error: "timeout" }) },
    { name: "bounded failure row", today: { hasUnboundedActive: false, activeAccountCount: 1 }, insert: () => row({ oldest_cached_at: B, newest_cached_at: N, failure_count: 2, last_error: "timeout" }) },
    { name: "bare row (shadow engine ensure)", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => ensureSyncStateRow(USER, ACCT, "microsoft") },
    { name: "bare row with a cursor", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => row({ cursor: "{}" }) },
    { name: "bare row with a cursor and a mark", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => row({ cursor: "{}", last_reconciled_at: MARK }) },
    // A mark-only row on which a deal sync then failed (recordSyncFailure's upsert).
    { name: "failure row with a mark", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => row({ failure_count: 1, last_error: "timeout", last_reconciled_at: MARK }) },
    { name: "error row with a mark, count reset", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => row({ failure_count: 0, last_error: "timeout", last_reconciled_at: MARK }) },
    { name: "bounded row with a mark", today: { hasUnboundedActive: false, activeAccountCount: 1 }, insert: () => row({ oldest_cached_at: B, newest_cached_at: N, last_reconciled_at: MARK }) },
    { name: "only the newest bound", today: { hasUnboundedActive: true, activeAccountCount: 1 }, insert: () => row({ newest_cached_at: N }) },
    { name: "cleared phase, bounded", today: { hasUnboundedActive: false, activeAccountCount: 0 }, insert: () => row({ phase: "cleared", oldest_cached_at: B, newest_cached_at: N }) },
    { name: "mark-only row (written by advanceReconciledMark)", today: { hasUnboundedActive: false, activeAccountCount: 0 }, insert: () => advanceReconciledMark(USER, ACCT, "microsoft", MARK) },
  ];

  for (const shape of SHAPES) {
    it(`(i) floor: "${shape.name}" reads the same with and without another account's mark-only row`, () => {
      shape.insert();
      const alone = getEmailFloor(USER);
      // Absolute: what the floor reads for this shape today (the mark-only
      // shape reads as "no row").
      expect(alone).toMatchObject(shape.today);
      advanceReconciledMark(USER, OTHER_ACCT, "google", MARK);
      expect(getEmailFloor(USER)).toEqual(alone);
    });
  }

  it("(i) floor: a mark-only row alone reads exactly as no row", () => {
    const none = getEmailFloor(USER);
    advanceReconciledMark(USER, ACCT, "microsoft", MARK);
    expect(getEmailFloor(USER)).toEqual(none);
    expect(none).toEqual({ floorISO: null, hasUnboundedActive: false, activeAccountCount: 0 });
  });

  it("(iii) deal path: planFetchWindows with a mark-only row returns the same windows as with no row", () => {
    const start = new Date("2026-03-01T00:00:00.000Z");
    const end = new Date("2026-07-15T00:00:00.000Z");
    advanceReconciledMark(USER, ACCT, "microsoft", MARK);
    const state = getSyncState(USER, ACCT);
    expect(state?.last_reconciled_at).toBe(MARK);

    const withMarkOnly = planFetchWindows([{ provider: "microsoft", accountId: ACCT, state }], start, end);
    const withNoRow = planFetchWindows([{ provider: "microsoft", accountId: ACCT, state: undefined }], start, end);

    expect(withMarkOnly).toEqual(withNoRow);
    expect(withNoRow).toEqual([{ after: start, before: end }]);
  });
});
