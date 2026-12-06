/**
 * @jest-environment node
 *
 * BACKLOG-2292 unit test for messagesSyncTrigger.ensureTransactionMessagesSynced
 * against a REAL in-memory better-sqlite3 DB (setDb). The macOS importer,
 * auto-link, expansion, and importer-availability probe are mocked so the test
 * asserts the trigger's POLICY (SR-corrections a/d/g + the per-user coalescer):
 *   - start < floor + importer available → ONE global import with the correct
 *     auditPeriodStart, then expansion, then last_import_at/last_expansion_at set
 *   - start >= floor → NO import, expansion still runs
 *   - importer unavailable → NO import, NO throw, expansion still runs
 *   - throttle bypass for date-change vs throttled "open"
 *   - concurrent same-user calls COALESCE onto ONE import
 */
import path from "path";
// eslint-disable-next-line @typescript-eslint/no-require-imports
const Database = require(
  path.join(__dirname, "..", "..", "..", "node_modules", "better-sqlite3-multiple-ciphers"),
) as typeof import("better-sqlite3-multiple-ciphers");
import type { Database as DatabaseType } from "better-sqlite3";

jest.mock("@sentry/electron/main", () => ({ captureException: jest.fn(), addBreadcrumb: jest.fn() }));
jest.mock("../logService", () => {
  const noop = jest.fn().mockResolvedValue(undefined);
  return { __esModule: true, default: { info: noop, warn: noop, error: noop, debug: noop } };
});
jest.mock("../macOSMessagesImportService", () => ({
  __esModule: true,
  default: { importMessages: jest.fn() },
}));
// BACKLOG-2772: the announcement that gives a main-initiated import a queue
// item, and therefore a Cancel button. Mocked so the trigger's contract with it
// is asserted directly rather than through a BrowserWindow broadcast.
jest.mock("../messagesBackgroundImportSignal", () => ({
  __esModule: true,
  emitBackgroundImportStarted: jest.fn(),
  emitBackgroundImportFinished: jest.fn(),
}));
// BACKLOG-3892 W1: the Mac end-of-sync marker, written only by a COMPLETED import.
// BACKLOG-4066: the READER is the real one, so the marker the trigger sees is the
// row in message_source_coverage below.
jest.mock("../macImportMarker", () => ({
  ...jest.requireActual<typeof import("../macImportMarker")>("../macImportMarker"),
  recordMacImportRun: jest.fn(),
}));
jest.mock("../autoLinkService", () => ({
  __esModule: true,
  expandAttachedThreadsForUser: jest.fn().mockResolvedValue({ messagesLinked: 0, errors: 0 }),
  autoLinkNewMessagesForUser: jest.fn().mockResolvedValue(undefined),
}));
jest.mock("../auditCoverageService", () => {
  const actual = jest.requireActual<typeof import("../auditCoverageService")>("../auditCoverageService");
  return {
    __esModule: true,
    ...actual,
    isMessagesImporterAvailable: jest.fn().mockResolvedValue(true),
  };
});

// BACKLOG-4274 P3: the trigger's one preferences read, stubbed with what the real
// read returns for a bag with no stored filters and no source (the Mac default,
// on). The resolver's documented defaults then apply, as they did when this
// suite's unconfigured preferences read failed and fell back to them. The
// platform is pinned so the Windows shards exercise the same path.
jest.mock("../messagesTriggerSource", () => ({
  isMacPlatform: () => true,
  readTriggerTextsPrefs: jest.fn(async () => ({
    prefs: { filters: null, source: undefined, origin: "cloud" },
    outcome: "cloud",
  })),
}));

import { setDb } from "../db/core/dbConnection";
import { SOURCE_COVERAGE_UPSERT_SQL } from "../db/auditCoverageSql";
import { recordMacImportRun } from "../macImportMarker";
import macOSMessagesImportService from "../macOSMessagesImportService";
import { expandAttachedThreadsForUser } from "../autoLinkService";
import {
  emitBackgroundImportStarted,
  emitBackgroundImportFinished,
} from "../messagesBackgroundImportSignal";
import { isMessagesImporterAvailable } from "../auditCoverageService";
import { getState } from "../db/messageImportStateService";
import {
  ensureTransactionMessagesSynced,
  __resetMessagesSyncStateForTests,
} from "../messagesSyncTrigger";

const USER = "user-trigger";
const importMessages = macOSMessagesImportService.importMessages as jest.Mock;
const expandMock = expandAttachedThreadsForUser as jest.Mock;
const importerAvailableMock = isMessagesImporterAvailable as jest.Mock;
const startedMock = emitBackgroundImportStarted as jest.Mock;
const finishedMock = emitBackgroundImportFinished as jest.Mock;

/**
 * The PLAN the trigger handed the import service on call `n` (BACKLOG-2772).
 *
 * The plan is the decision under test: whether this entry point asked the one
 * resolver, or decided for itself. Reading it here is the same discipline the
 * export boundary suite uses (`exportIncludeSet-2771.test.ts`).
 */
const planOf = (n: number) => importMessages.mock.calls[n][2];

let db: DatabaseType;
function makeDb(): DatabaseType {
  const d = new Database(":memory:") as DatabaseType;
  d.exec(`
    CREATE TABLE messages (
      id TEXT PRIMARY KEY, user_id TEXT, channel TEXT, sent_at DATETIME,
      duplicate_of TEXT, associated_message_type INTEGER
    );
    CREATE TABLE transactions (
      id TEXT PRIMARY KEY, user_id TEXT, started_at DATETIME, created_at DATETIME,
      closed_at DATETIME, status TEXT
    );
    CREATE TABLE message_import_state (
      user_id TEXT PRIMARY KEY, last_import_at DATETIME, last_expansion_at DATETIME,
      deepest_import_start DATETIME, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE message_source_coverage (
      user_id TEXT NOT NULL, source TEXT NOT NULL, covered_since DATETIME,
      last_sync_at DATETIME, PRIMARY KEY (user_id, source)
    );
  `);
  return d;
}
function insMsg(id: string, sentAt: string) {
  db.prepare(
    "INSERT INTO messages (id, user_id, channel, sent_at) VALUES (?, ?, 'imessage', ?)",
  ).run(id, USER, sentAt);
}

beforeEach(() => {
  db = makeDb();
  setDb(db);
  importMessages.mockReset().mockResolvedValue({ success: true, messagesImported: 3 });
  expandMock.mockClear();
  importerAvailableMock.mockReset().mockResolvedValue(true);
  startedMock.mockClear();
  finishedMock.mockClear();
  (recordMacImportRun as jest.Mock).mockClear();
  __resetMessagesSyncStateForTests();
});
afterEach(() => db.close());

describe("ensureTransactionMessagesSynced (BACKLOG-2292)", () => {
  it("start < floor + importer available → ONE global import with auditPeriodStart, then expansion + state", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z"); // floor
    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-01-01T00:00:00.000Z", // < floor
    });

    expect(importMessages).toHaveBeenCalledTimes(1);
    // BACKLOG-2772: (userId, onProgress, plan). The trigger no longer builds a
    // filter bag of its own — it states its required start and the ONE resolver
    // turns that into the same kind of plan the Settings buttons run. Asserting
    // the plan OBJECT is what makes this a routing test rather than a
    // string-matching one.
    const args = importMessages.mock.calls[0];
    expect(args[0]).toBe(USER);
    expect(planOf(0).mode).toBe("delta");
    expect(planOf(0).fetchStartISO).toBe("2026-01-01T00:00:00.000Z");
    // The defects this closes: the old call passed NO cap and NO attachment
    // preference, so a deal being created started an uncapped, attachment-
    // copying full-device scan regardless of what the user had chosen.
    expect(planOf(0).effectiveCap).toBe(50000);
    expect(planOf(0).fetchAttachments).toBe(true);
    // BACKLOG-3892 W1: the completed run records when it started as Mac's last sync.
    expect(recordMacImportRun).toHaveBeenCalledTimes(1);
    expect(recordMacImportRun).toHaveBeenCalledWith(USER, expect.any(Number));

    expect(expandMock).toHaveBeenCalledTimes(1);
    expect(result.importRan).toBe(true);
    expect(result.expansionRan).toBe(true);

    const state = getState(USER);
    expect(state?.last_import_at).toBeTruthy();
    expect(state?.last_expansion_at).toBeTruthy();
  });

  it("start >= floor → NO import, expansion still runs", async () => {
    insMsg("m1", "2026-01-01T00:00:00.000Z"); // floor older than proposed start
    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-06-01T00:00:00.000Z", // >= floor
    });
    expect(importMessages).not.toHaveBeenCalled();
    expect(expandMock).toHaveBeenCalledTimes(1);
    expect(result.importRan).toBe(false);
    expect(result.expansionRan).toBe(true);
    expect(result.skipped).toBe("covered");
  });

  it("BACKLOG-2305: skips the REDUNDANT device import when a prior import already scanned that deep", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z"); // floor stays above requiredStart → gap true
    // A prior import already reached back to 2026-01-01 (== requiredStart). The
    // live floor can't drop below the oldest device message, so `gap` stays true;
    // without the guard this would redundantly re-scan the same window (0→100%).
    db.prepare(
      "INSERT INTO message_import_state (user_id, deepest_import_start) VALUES (?, '2026-01-01T00:00:00.000Z')",
    ).run(USER);

    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-01-01T00:00:00.000Z", // already scanned this deep
    });

    expect(importMessages).not.toHaveBeenCalled(); // redundant scan suppressed
    expect(expandMock).toHaveBeenCalledTimes(1); // expansion STILL runs
    expect(result.importRan).toBe(false);
    expect(result.expansionRan).toBe(true);
    expect(result.skipped).toBe("covered");
  });

  it("BACKLOG-2305: a DEEPER required start than the recorded scan STILL imports (not over-suppressed)", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z");
    // Prior scan only reached 2026-01-01; a deeper 2025 request must still run.
    db.prepare(
      "INSERT INTO message_import_state (user_id, deepest_import_start) VALUES (?, '2026-01-01T00:00:00.000Z')",
    ).run(USER);

    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2025-01-01T00:00:00.000Z", // deeper than the recorded scan
    });

    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(planOf(0).fetchStartISO).toBe("2025-01-01T00:00:00.000Z");
    expect(result.importRan).toBe(true);
  });

  it("importer unavailable → NO import, NO throw, expansion still runs", async () => {
    importerAvailableMock.mockResolvedValue(false);
    insMsg("m1", "2026-05-01T00:00:00.000Z");
    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-01-01T00:00:00.000Z",
    });
    expect(importMessages).not.toHaveBeenCalled();
    expect(expandMock).toHaveBeenCalledTimes(1);
    expect(result.importRan).toBe(false);
    expect(result.skipped).toBe("no_importer");
    expect(result.error).toBeUndefined();
  });

  it("does NOT record last_import_at when the import returns success:false (degrade)", async () => {
    importMessages.mockResolvedValue({ success: false, messagesImported: 0, error: "Import already in progress" });
    insMsg("m1", "2026-05-01T00:00:00.000Z");
    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-01-01T00:00:00.000Z",
    });
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(result.importRan).toBe(false);
    // expansion still ran (and recorded), but import did NOT record.
    expect(getState(USER)?.last_import_at).toBeNull();
    expect(getState(USER)?.last_expansion_at).toBeTruthy();
    // BACKLOG-3892 W1: a run that did not complete is not a Mac sync.
    expect(recordMacImportRun).not.toHaveBeenCalled();
  });

  it("throttles a second 'open' within the freshness window; 'date-change' bypasses", async () => {
    insMsg("m1", "2026-01-01T00:00:00.000Z"); // no gap either way

    const first = await ensureTransactionMessagesSynced({ userId: USER, reason: "open", proposedStartISO: "2026-06-01T00:00:00.000Z" });
    expect(first.skipped).toBe("covered");
    expect(expandMock).toHaveBeenCalledTimes(1);

    const second = await ensureTransactionMessagesSynced({ userId: USER, reason: "open", proposedStartISO: "2026-06-01T00:00:00.000Z" });
    expect(second.skipped).toBe("throttled");
    expect(expandMock).toHaveBeenCalledTimes(1); // no new work

    const dateChange = await ensureTransactionMessagesSynced({ userId: USER, reason: "date-change", proposedStartISO: "2026-06-01T00:00:00.000Z" });
    expect(dateChange.skipped).toBe("covered");
    expect(expandMock).toHaveBeenCalledTimes(2); // bypassed throttle → ran again
  });

  it("coalesces concurrent same-user calls onto ONE import", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z");
    let resolveImport: (v: unknown) => void = () => {};
    importMessages.mockImplementation(
      () => new Promise((res) => { resolveImport = res; }),
    );

    const p1 = ensureTransactionMessagesSynced({ userId: USER, reason: "date-change", proposedStartISO: "2026-01-01T00:00:00.000Z" });
    const p2 = ensureTransactionMessagesSynced({ userId: USER, reason: "date-change", proposedStartISO: "2026-01-01T00:00:00.000Z" });
    // importMessages runs behind the awaited importer probe — wait until it is
    // actually invoked before resolving it (else resolveImport is still a no-op).
    await new Promise<void>((r) => {
      const check = () => (importMessages.mock.calls.length > 0 ? r() : setTimeout(check, 5));
      check();
    });
    resolveImport({ success: true, messagesImported: 5 });
    const [r1, r2] = await Promise.all([p1, p2]);

    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(r1).toBe(r2); // same coalesced result
  });

  it("SR D1: a DEEPER caller is NOT handed a narrower in-flight scan — it runs its own deeper scan", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z"); // floor; both starts are < floor → gap

    const resolvers: Array<(v: unknown) => void> = [];
    importMessages.mockImplementation(
      () => new Promise((res) => { resolvers.push(res); }),
    );

    // Narrow scan (reaches back to 2023) goes in flight first.
    const pNarrow = ensureTransactionMessagesSynced({
      userId: USER, reason: "date-change", proposedStartISO: "2023-01-01T00:00:00.000Z",
    });
    await new Promise<void>((r) => {
      const check = () => (importMessages.mock.calls.length > 0 ? r() : setTimeout(check, 5));
      check();
    });

    // A DEEPER caller (reaches back to 2015) arrives while the narrow scan runs.
    // It must NOT coalesce onto the narrower scan — it chains after and runs its own.
    const pDeep = ensureTransactionMessagesSynced({
      userId: USER, reason: "export", proposedStartISO: "2015-01-01T00:00:00.000Z",
    });

    resolvers[0]({ success: true, messagesImported: 1 }); // let the narrow scan finish
    await pNarrow;

    await new Promise<void>((r) => {
      const check = () => (importMessages.mock.calls.length > 1 ? r() : setTimeout(check, 5));
      check();
    });
    resolvers[1]({ success: true, messagesImported: 2 });
    await pDeep;

    // TWO device scans — not one — and the deeper caller's scan reached 2015
    // (honored), never handed back the narrower 2023 scan.
    expect(importMessages).toHaveBeenCalledTimes(2);
    expect(planOf(0).fetchStartISO).toBe("2023-01-01T00:00:00.000Z");
    expect(planOf(1).fetchStartISO).toBe("2015-01-01T00:00:00.000Z");
  });

  it("SR D1: a SHALLOWER caller DOES coalesce onto a deeper in-flight scan (superset)", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z");
    let resolveImport: (v: unknown) => void = () => {};
    importMessages.mockImplementation(() => new Promise((res) => { resolveImport = res; }));

    // Deep scan (2015) in flight.
    const pDeep = ensureTransactionMessagesSynced({
      userId: USER, reason: "date-change", proposedStartISO: "2015-01-01T00:00:00.000Z",
    });
    await new Promise<void>((r) => {
      const check = () => (importMessages.mock.calls.length > 0 ? r() : setTimeout(check, 5));
      check();
    });
    // Shallower caller (2020) coalesces onto the deeper in-flight scan.
    const pShallow = ensureTransactionMessagesSynced({
      userId: USER, reason: "export", proposedStartISO: "2020-01-01T00:00:00.000Z",
    });
    resolveImport({ success: true, messagesImported: 1 });
    const [rDeep, rShallow] = await Promise.all([pDeep, pShallow]);

    expect(importMessages).toHaveBeenCalledTimes(1); // ONE scan (the deep one)
    expect(rDeep).toBe(rShallow);
  });

  it("derives the required start from non-rejected transactions when no proposedStart is given", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z"); // floor
    db.prepare(
      "INSERT INTO transactions (id, user_id, started_at, status) VALUES ('t1', ?, '2026-01-01T00:00:00.000Z', 'active')",
    ).run(USER);
    db.prepare(
      "INSERT INTO transactions (id, user_id, started_at, status) VALUES ('t2', ?, '2020-01-01T00:00:00.000Z', 'rejected')",
    ).run(USER); // rejected — must be ignored (dead deal, no audit obligation)

    await ensureTransactionMessagesSynced({ userId: USER, reason: "date-change" });
    expect(importMessages).toHaveBeenCalledTimes(1);
    // earliest NON-rejected start (t1) drives auditPeriodStart, not the rejected t2.
    expect(planOf(0).fetchStartISO).toBe("2026-01-01T00:00:00.000Z");
  });
});

// ==========================================
// BACKLOG-2308: import floor status filter.
//
// The floor spans pending/active/closed (all carry an audit-completeness
// obligation) and EXCLUDES rejected (dead deals). Verified through the caller
// (getNonRejectedTxnDates → computeEarliestAuditStart → auditPeriodStart), which
// is where the `status != 'rejected'` SQL filter actually lives.
// ==========================================
describe("import floor status filter (BACKLOG-2308)", () => {
  function insTxn(id: string, startedAt: string, status: string) {
    db.prepare(
      "INSERT INTO transactions (id, user_id, started_at, status) VALUES (?, ?, ?, ?)",
    ).run(id, USER, startedAt, status);
  }

  it("a rejected transaction with a very old start does NOT lower the floor", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z"); // floor
    insTxn("active1", "2026-02-01T00:00:00.000Z", "active");
    insTxn("rejected1", "2019-01-01T00:00:00.000Z", "rejected"); // much older — must be ignored

    await ensureTransactionMessagesSynced({ userId: USER, reason: "date-change" });
    expect(importMessages).toHaveBeenCalledTimes(1);
    // The rejected 2019 start is ignored; the active 2026-02 start drives the floor.
    expect(planOf(0).fetchStartISO).toBe("2026-02-01T00:00:00.000Z");
  });

  it.each(["pending", "active", "closed"])(
    "a %s transaction DOES drive the floor back",
    async (status) => {
      insMsg("m1", "2026-05-01T00:00:00.000Z"); // floor above the txn start → gap
      insTxn("t1", "2021-03-01T00:00:00.000Z", status);

      await ensureTransactionMessagesSynced({ userId: USER, reason: "date-change" });
      expect(importMessages).toHaveBeenCalledTimes(1);
      expect(planOf(0).fetchStartISO).toBe("2021-03-01T00:00:00.000Z");
    },
  );

  it("mixed set → floor is the earliest start among non-rejected transactions only", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z"); // floor
    insTxn("p", "2023-01-01T00:00:00.000Z", "pending");
    insTxn("a", "2022-06-01T00:00:00.000Z", "active"); // earliest NON-rejected
    insTxn("c", "2024-01-01T00:00:00.000Z", "closed");
    insTxn("r", "2018-01-01T00:00:00.000Z", "rejected"); // oldest overall, but ignored

    await ensureTransactionMessagesSynced({ userId: USER, reason: "date-change" });
    expect(importMessages).toHaveBeenCalledTimes(1);
    // Earliest non-rejected start (active, 2022-06) wins; the 2018 rejected is excluded.
    expect(planOf(0).fetchStartISO).toBe("2022-06-01T00:00:00.000Z");
  });
});

/**
 * BACKLOG-2772 — the trigger's run is announced, so the renderer can give it a
 * queue item and therefore a Cancel button.
 *
 * This path called `importMessages()` directly: no queue item, no cancel
 * surface of any kind. The cancel MECHANISM already reached it —
 * `requestCancellation` is global to the import service — but nothing ever
 * offered the user the button, so creating a deal on a large library started a
 * full-device scan escapable only by force-quitting the app.
 *
 * The queue lives in the renderer and main cannot enqueue on it, so the routing
 * is an announcement the orchestrator mirrors (the iPhone sync's shape). These
 * tests pin main's half of that contract.
 */
describe("BACKLOG-2772: a main-initiated import announces itself", () => {
  it("brackets the import with exactly one started and one finished", async () => {
    insMsg("m1", "2026-05-01T00:00:00.000Z");

    await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-01-01T00:00:00.000Z",
    });

    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(startedMock).toHaveBeenCalledTimes(1);
    expect(finishedMock).toHaveBeenCalledTimes(1);
    expect(startedMock).toHaveBeenCalledWith(USER, "date-change");
    expect(finishedMock).toHaveBeenCalledWith(USER, "date-change");
  });

  it("still announces the finish when the import THROWS", async () => {
    // The `finally` is the load-bearing part. A start with no finish leaves a
    // queue item spinning forever, with a Cancel button that stops nothing —
    // strictly worse than the no-surface state this replaced.
    insMsg("m1", "2026-05-01T00:00:00.000Z");
    importMessages.mockRejectedValueOnce(new Error("chat.db unreadable"));

    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-01-01T00:00:00.000Z",
    });

    expect(startedMock).toHaveBeenCalledTimes(1);
    expect(finishedMock).toHaveBeenCalledTimes(1);
    // And the trigger still degrades rather than throwing at its caller.
    expect(result.importRan).toBe(false);
  });

  it("announces NOTHING when no import runs", async () => {
    // Anti-vacuity: a queue item that appears when nothing is importing is a
    // spinner the user cannot explain and cannot dismiss. Floor already covers
    // the required start, so the trigger skips the import entirely.
    insMsg("m1", "2020-01-01T00:00:00.000Z");

    await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-01-01T00:00:00.000Z",
    });

    expect(importMessages).not.toHaveBeenCalled();
    expect(startedMock).not.toHaveBeenCalled();
    expect(finishedMock).not.toHaveBeenCalled();
  });
});

describe("BACKLOG-4066: an Update click fetches newer texts (real marker row)", () => {
  /** The marker as the real import writes it: SOURCE_COVERAGE_UPSERT_SQL, Mac row. */
  function writeMacMarker(lastSyncISO: string) {
    db.prepare(SOURCE_COVERAGE_UPSERT_SQL).run(USER, "mac", null, lastSyncISO);
  }
  const daysAgo = (n: number) => new Date(Date.now() - n * 24 * 60 * 60 * 1000).toISOString();

  it("'update', start covered, marker 20 days old -> ONE delta import, skipped undefined", async () => {
    insMsg("m1", "2026-01-01T00:00:00.000Z"); // floor, before the start
    writeMacMarker(daysAgo(20));
    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "update",
      proposedStartISO: "2026-06-01T00:00:00.000Z",
    });
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(planOf(0).mode).toBe("delta");
    expect(recordMacImportRun).toHaveBeenCalledTimes(1);
    expect(result.importRan).toBe(true);
    expect(result.skipped).toBeUndefined();
  });

  it("CONTROL: 'date-change' with the same stale marker -> NO import", async () => {
    insMsg("m1", "2026-01-01T00:00:00.000Z");
    writeMacMarker(daysAgo(20));
    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "date-change",
      proposedStartISO: "2026-06-01T00:00:00.000Z",
    });
    expect(importMessages).not.toHaveBeenCalled();
    expect(result.skipped).toBe("covered");
  });

  it("CONTROL: 'update' with a marker 2 hours old -> NO import", async () => {
    insMsg("m1", "2026-01-01T00:00:00.000Z");
    writeMacMarker(new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString());
    const result = await ensureTransactionMessagesSynced({
      userId: USER,
      reason: "update",
      proposedStartISO: "2026-06-01T00:00:00.000Z",
    });
    expect(importMessages).not.toHaveBeenCalled();
    expect(result.skipped).toBe("covered");
  });
});
