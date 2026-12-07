/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2 — the macOS texts import, service level.
 *
 * This file starts with the store's atomicity (the store half of C-ACID-2): the
 * fast path reuses `storeMessages` unchanged, so a batch is all-or-nothing on
 * the path it will take before any fast-path code exists.
 *
 * DRIVER. The app database is `openTestDb()` from `helpers/syncSqliteDriver`:
 * the bundled driver in CI, node:sqlite locally when the shared binary is the
 * Electron build. Its `transaction(fn)` forwards the callable's arguments since
 * BACKLOG-4274 MF5; before that `msgs` arrived `undefined`, the batch threw
 * "not iterable" before any insert, and "0 rows after a throw" was green
 * whether or not the batch was atomic. The schema is the real `schema.sql`.
 *
 * Errors are matched on message (never `instanceof`): under jest node:sqlite's
 * errors are created in another realm (BACKLOG-4274 SR delta, point 4).
 *
 * Fixture values are invented: guids `p2-acid-NNN`, handle +1 202-555-01xx.
 */
import fs from "fs";
import path from "path";

import { openTestDb, currentEngine, type TestDb } from "./helpers/syncSqliteDriver";

let mockDb: TestDb | null = null;
jest.mock("../databaseService", () => ({
  __esModule: true,
  default: {
    getRawDatabase: () => mockDb,
  },
}));

jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

import macOSMessagesImportService from "../macOSMessagesImportService/macOSMessagesImportService";
import type { RawMacMessage } from "../macOSMessagesImportService/types";
import { BATCH_SIZE } from "../macOSMessagesImportService/types";

const SCHEMA_SQL = fs.readFileSync(path.join(__dirname, "..", "..", "database", "schema.sql"), "utf8");
const USER = "user-p2-4274";

interface StoreInternals {
  storeMessages(
    userId: string,
    messages: RawMacMessage[],
    chatMembersMap: Map<number, string[]>,
    chatAccountMap: Map<number, string>,
  ): Promise<{ stored: number; skipped: number; messageIdMap: Map<string, string> }>;
}
const internals = macOSMessagesImportService as unknown as StoreInternals;

function rawMessage(n: number): RawMacMessage {
  return {
    id: n,
    guid: `p2-acid-${String(n).padStart(3, "0")}`,
    text: `fixture text ${n}`,
    attributedBody: null,
    date: 800_000_000_000_000_000 + n * 1_000_000_000,
    is_from_me: 0,
    handle_id: "+12025550142",
    service: "iMessage",
    chat_id: 1,
    cache_has_attachments: 0,
    associated_message_type: null,
    associated_message_guid: null,
  };
}

function storedGuids(db: TestDb): string[] {
  return (
    db.prepare("SELECT external_id FROM messages WHERE user_id = ? ORDER BY external_id").all(USER) as Array<{
      external_id: string;
    }>
  ).map((r) => r.external_id);
}

/** A disk-full raised by SQLite itself on one guid: the only error the per-row catch rethrows. */
function failInsertOf(db: TestDb, guid: string): void {
  db.exec(
    `CREATE TRIGGER p2_fail_one BEFORE INSERT ON messages WHEN NEW.external_id = '${guid}'
     BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END`,
  );
}

async function store(messages: RawMacMessage[]): Promise<unknown> {
  try {
    await internals.storeMessages(USER, messages, new Map([[1, ["+12025550142"]]]), new Map());
    return null;
  } catch (e) {
    return e;
  }
}

beforeEach(() => {
  mockDb = openTestDb();
  mockDb.exec(SCHEMA_SQL);
  mockDb
    .prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'google', 'oauth-p2')`)
    .run(USER, "agent@example.com");
});

afterEach(() => {
  mockDb?.close();
  mockDb = null;
});

describe("C-ACID-2 (store half): a batch is all-or-nothing", () => {
  it("runs on a known engine", () => {
    expect(["better-sqlite3", "node:sqlite"]).toContain(currentEngine());
  });

  it("control: with no fault every row is stored", async () => {
    const err = await store([1, 2, 3].map(rawMessage));
    expect(err).toBeNull();
    expect(storedGuids(mockDb!)).toEqual(["p2-acid-001", "p2-acid-002", "p2-acid-003"]);
  });

  it("a disk-full on row 2 of a 3-row batch: the run throws and 0 rows of that batch remain", async () => {
    failInsertOf(mockDb!, "p2-acid-002");
    const err = await store([1, 2, 3].map(rawMessage));
    // The batch ran (its own error, not "not iterable").
    expect(String((err as { message?: unknown })?.message)).toContain("database or disk is full");
    expect(storedGuids(mockDb!)).toEqual([]);
  });

  it("a disk-full in the second batch keeps the whole first batch and none of the second", async () => {
    expect(BATCH_SIZE).toBe(100);
    const rows = Array.from({ length: 150 }, (_, i) => rawMessage(i + 1));
    failInsertOf(mockDb!, "p2-acid-102");
    const err = await store(rows);
    expect(String((err as { message?: unknown })?.message)).toContain("database or disk is full");
    const got = storedGuids(mockDb!);
    expect(got).toHaveLength(100);
    expect(got[0]).toBe("p2-acid-001");
    expect(got[99]).toBe("p2-acid-100");
  });
});

// ============================================================================
// C-FAST-10: cancel is run-scoped (BACKLOG-4274 X3)
// ============================================================================
//
// chat.db is a real SQLite file in a temp HOME, written with the real `sqlite3`
// driver (the cap.test.ts pattern); HOME is redirected before any import call,
// so the owner's Messages database is never opened. Storage is stubbed with a
// gate so a run can be held "in flight" while the test cancels.

jest.mock("sqlite3", () =>
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require(require("path").join(__dirname, "..", "..", "..", "node_modules", "sqlite3")),
);
jest.mock("../permissionService", () => ({
  __esModule: true,
  default: { checkFullDiskAccess: jest.fn(async () => ({ hasPermission: true })) },
}));
jest.mock("../supportAccess/trace", () => ({ __esModule: true, supportTrace: jest.fn() }));

import os from "os";
import { testImportPlan } from "./helpers/importPlanFixture";
import { MAC_EPOCH } from "../../constants";

interface CancelInternals {
  storeMessages: (...args: unknown[]) => Promise<unknown>;
  storeAttachments: (...args: unknown[]) => Promise<unknown>;
  pendingCancellationAt: number | null;
  isImporting: boolean;
}
const svc = macOSMessagesImportService as unknown as CancelInternals;

async function writeChatDb(file: string, count: number): Promise<void> {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const sqlite3 = require("sqlite3");
  const h = await new Promise<{
    run: (sql: string, p: unknown[], cb: (e: Error | null) => void) => void;
    close: (cb: (e: Error | null) => void) => void;
  }>((res, rej) => {
    const d = new sqlite3.Database(file, sqlite3.OPEN_READWRITE | sqlite3.OPEN_CREATE, (e: Error | null) => (e ? rej(e) : res(d)));
  });
  const run = (sql: string, p: unknown[] = []) => new Promise<void>((res, rej) => h.run(sql, p, (e) => (e ? rej(e) : res())));
  for (const ddl of [
    `CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB, date INTEGER,
       is_from_me INTEGER, handle_id INTEGER, service TEXT, cache_has_attachments INTEGER,
       associated_message_type INTEGER, associated_message_guid TEXT)`,
    `CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)`,
    `CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, account_login TEXT, display_name TEXT)`,
    `CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER)`,
    `CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER)`,
    `CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT, mime_type TEXT,
       transfer_name TEXT, total_bytes INTEGER, is_outgoing INTEGER)`,
    `CREATE TABLE message_attachment_join (attachment_id INTEGER, message_id INTEGER)`,
  ]) {
    await run(ddl);
  }
  await run(`INSERT INTO handle (ROWID, id) VALUES (1, '+12025550142')`);
  await run(`INSERT INTO chat (ROWID, account_login, display_name) VALUES (1, 'E:agent@example.com', NULL)`);
  await run(`INSERT INTO chat_handle_join (chat_id, handle_id) VALUES (1, 1)`);
  const nowSec = Math.floor((Date.now() - MAC_EPOCH) / 1000);
  for (let n = 1; n <= count; n++) {
    await run(
      `INSERT INTO message VALUES (?, ?, ?, NULL, ?, 0, 1, 'iMessage', 0, NULL, NULL)`,
      [n, `p2-cancel-${n}`, `fixture ${n}`, (nowSec - n * 60) * 1_000_000_000],
    );
    await run(`INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, ?)`, [n]);
  }
  await new Promise<void>((res, rej) => h.close((e) => (e ? rej(e) : res())));
}

/** The run reported itself as cancelled (query-phase or after it). */
const wasCancelled = (r: { cancelled?: boolean }): boolean => r.cancelled === true;

const macOnly = process.platform === "darwin" ? describe : describe.skip;

macOnly("C-FAST-10: cancel is run-scoped", () => {
  let tmpHome: string;
  let realHome: string | undefined;
  let storeGate: Promise<void> | null = null;
  let storeEntered: (() => void) | null = null;
  let storeCalls = 0;

  beforeAll(async () => {
    tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "p2-cancel-4274-"));
    fs.mkdirSync(path.join(tmpHome, "Library", "Messages"), { recursive: true });
    await writeChatDb(path.join(tmpHome, "Library", "Messages", "chat.db"), 5);
    realHome = process.env.HOME;
    process.env.HOME = tmpHome;
  });
  afterAll(() => {
    if (realHome === undefined) delete process.env.HOME;
    else process.env.HOME = realHome;
    fs.rmSync(tmpHome, { recursive: true, force: true });
  });

  let storeSpy: jest.SpyInstance;
  let attSpy: jest.SpyInstance;
  beforeEach(() => {
    // Never the owner's Messages database: the service builds the path from
    // process.env.HOME (macOSMessagesImportService.ts, the chat.db path join).
    expect(process.env.HOME).toBe(tmpHome);
    svc.pendingCancellationAt = null;
    storeGate = null;
    storeEntered = null;
    storeCalls = 0;
    storeSpy = jest.spyOn(svc, "storeMessages").mockImplementation(async () => {
      storeCalls++;
      storeEntered?.();
      // Each gate holds exactly one run (the next run to reach storage).
      const gate = storeGate;
      storeGate = null;
      if (gate) await gate;
      return { stored: 0, skipped: 0, retagged: 0, nullThreadIdCount: 0, messageIdMap: new Map() };
    });
    attSpy = jest.spyOn(svc, "storeAttachments").mockImplementation(async () => ({ stored: 0, updated: 0, skipped: 0 }));
  });
  afterEach(() => {
    storeSpy.mockRestore();
    attSpy.mockRestore();
    expect(svc.isImporting).toBe(false);
  });

  const plan = () => testImportPlan({ storedFilters: { lookbackMonths: null, maxMessages: null } });

  it("control: an uncancelled interactive run reaches storage and is not cancelled", async () => {
    const r = await macOSMessagesImportService.importMessages("u1", undefined, plan());
    expect(r.success).toBe(true);
    expect(wasCancelled(r)).toBe(false);
    expect(storeCalls).toBe(1);
  });

  it("pin: a cancel armed before an INTERACTIVE run is consumed by it (BACKLOG-2776)", async () => {
    macOSMessagesImportService.requestCancellation();
    expect(svc.pendingCancellationAt).not.toBeNull();
    const r = await macOSMessagesImportService.importMessages("u1", undefined, plan());
    expect(wasCancelled(r)).toBe(true);
    expect(svc.pendingCancellationAt).toBeNull();
    const next = await macOSMessagesImportService.importMessages("u1", undefined, plan());
    expect(wasCancelled(next)).toBe(false);
  });

  it("pin: requestCancellation() during a run cancels that run and arms nothing for the next", async () => {
    let entered!: () => void;
    const inStore = new Promise<void>((r) => (entered = r));
    storeEntered = entered;
    let release!: () => void;
    storeGate = new Promise<void>((r) => (release = r));
    const running = macOSMessagesImportService.importMessages("u1", undefined, plan());
    await inStore;
    macOSMessagesImportService.requestCancellation();
    expect(svc.pendingCancellationAt).toBeNull();
    release();
    expect(wasCancelled(await running)).toBe(true);
    storeGate = null;
    storeEntered = null;
    expect(wasCancelled(await macOSMessagesImportService.importMessages("u1", undefined, plan()))).toBe(false);
  });

  it("M11 (BACKLOG-4274 P3, service half): a cancel that already stopped a waiting click (armIfIdle false) arms nothing; a re-click within 10 s imports", async () => {
    macOSMessagesImportService.requestCancellation({ armIfIdle: false });
    expect(svc.pendingCancellationAt).toBeNull();
    const reclick = await macOSMessagesImportService.importMessages("u1", undefined, plan());
    expect(reclick.success).toBe(true);
    expect(wasCancelled(reclick)).toBe(false);
    expect(storeCalls).toBe(1);
  });

  it("M11 (service half): armIfIdle false still stops a run in flight", async () => {
    const { running, release } = await startHeld();
    macOSMessagesImportService.requestCancellation({ armIfIdle: false });
    release();
    expect(wasCancelled(await running)).toBe(true);
    expect(svc.pendingCancellationAt).toBeNull();
  });

  /** Start a run and resolve once it is inside storage (in flight). */
  async function startHeld(
    options?: { background?: boolean; signal?: AbortSignal },
  ): Promise<{ running: Promise<{ cancelled?: boolean; success: boolean }>; release: () => void }> {
    let entered!: () => void;
    const inStore = new Promise<void>((r) => (entered = r));
    storeEntered = entered;
    let release!: () => void;
    storeGate = new Promise<void>((r) => (release = r));
    const running = macOSMessagesImportService.importMessages("u1", undefined, plan(), options);
    await inStore;
    storeEntered = null;
    return {
      running,
      release: () => {
        storeGate = null;
        release();
      },
    };
  }

  it("(b) a cancel the person armed survives a background run, which is NOT cancelled by it; their next import is", async () => {
    macOSMessagesImportService.requestCancellation();
    const armed = svc.pendingCancellationAt;
    expect(armed).not.toBeNull();
    const bg = await macOSMessagesImportService.importMessages("u1", undefined, plan(), {
      background: true,
      signal: new AbortController().signal,
    });
    expect(bg.success).toBe(true);
    expect(wasCancelled(bg)).toBe(false);
    expect(svc.pendingCancellationAt).toBe(armed);
    const mine = await macOSMessagesImportService.importMessages("u1", undefined, plan());
    expect(wasCancelled(mine)).toBe(true);
    expect(svc.pendingCancellationAt).toBeNull();
  });

  it("(a) the lock's signal aborted DURING a background run cancels that run", async () => {
    const lock = new AbortController();
    const { running, release } = await startHeld({ background: true, signal: lock.signal });
    lock.abort();
    release();
    expect(wasCancelled(await running)).toBe(true);
  });

  it("(a) a signal already aborted at entry cancels the run, and leaves the person's armed cancel alone", async () => {
    macOSMessagesImportService.requestCancellation();
    const armed = svc.pendingCancellationAt;
    const lock = new AbortController();
    lock.abort();
    const bg = await macOSMessagesImportService.importMessages("u1", undefined, plan(), { background: true, signal: lock.signal });
    expect(wasCancelled(bg)).toBe(true);
    expect(storeCalls).toBe(0);
    expect(svc.pendingCancellationAt).toBe(armed);
  });

  it("(a) the lock's signal aborted AFTER the background run returned does not cancel the next interactive import", async () => {
    const lock = new AbortController();
    const bg = await macOSMessagesImportService.importMessages("u1", undefined, plan(), { background: true, signal: lock.signal });
    expect(wasCancelled(bg)).toBe(false);
    lock.abort();
    expect(svc.pendingCancellationAt).toBeNull();
    expect(wasCancelled(await macOSMessagesImportService.importMessages("u1", undefined, plan()))).toBe(false);
  });

  it("(a) an old run's signal aborted WHILE a later interactive run is in flight does not cancel the later run", async () => {
    const lock = new AbortController();
    await macOSMessagesImportService.importMessages("u1", undefined, plan(), { background: true, signal: lock.signal });
    const { running, release } = await startHeld();
    lock.abort();
    release();
    expect(wasCancelled(await running)).toBe(false);
  });

  it("(a) the lock's abort never reports a force re-import, waiting for the background run to stop, as cancelled", async () => {
    const lock = new AbortController();
    const { running, release } = await startHeld({ background: true, signal: lock.signal });
    // The person's re-import aborts the background run's controller and waits for it to settle.
    const force = macOSMessagesImportService.importMessages("u1", undefined, testImportPlan({ mode: "reprocess" }));
    await new Promise((r) => setImmediate(r));
    lock.abort();
    release();
    expect(wasCancelled(await running)).toBe(true);
    const forced = await force;
    expect(wasCancelled(forced)).toBe(false);
  });

  it("(c) requestCancellation() during a background run cancels it, arms nothing, and the next interactive import runs", async () => {
    const { running, release } = await startHeld({ background: true, signal: new AbortController().signal });
    macOSMessagesImportService.requestCancellation();
    expect(svc.pendingCancellationAt).toBeNull();
    release();
    expect(wasCancelled(await running)).toBe(true);
    expect(wasCancelled(await macOSMessagesImportService.importMessages("u1", undefined, plan()))).toBe(false);
  });
  // ==========================================================================
  // S4 (PR #3681 review): the 3 GB import preflight on a Mac with little free disk
  // ==========================================================================
  //
  // The free-space reading and the Time Machine snapshot count are faked: the test never reads the real disk and
  // never spawns `tmutil`.
  describe("S4: the import preflight under 3 GB free", () => {
    let diskSpy: jest.SpyInstance;
    let snapSpy: jest.SpyInstance;
    const AVAILABLE = 1_000_000_000;
    beforeEach(() => {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      diskSpy = jest.spyOn(require("../../utils/diskSpace"), "getAvailableDiskBytes").mockResolvedValue(AVAILABLE);
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      snapSpy = jest.spyOn(require("../../utils/localSnapshots"), "readLocalSnapshotCount").mockResolvedValue(4);
      const log = logOf();
      log.warn.mockClear();
      log.debug.mockClear();
    });
    afterEach(() => {
      diskSpy.mockRestore();
      snapSpy.mockRestore();
    });
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const logOf = () => require("../logService").default as { warn: jest.Mock; debug: jest.Mock };
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const required = (): number => require("../diagnostics/diskSpaceDiagnostics").DISK_SPACE_THRESHOLDS.messagesImport * 1024 * 1024;
    const refusalLine = () =>
      `Refusing macOS Messages import for disk space: needs ${required()} bytes, ${AVAILABLE} available. Nothing was written.`;
    const meta = (snapshotCount: number | null) => ({ requiredBytes: required(), availableBytes: AVAILABLE, snapshotCount, forceReimport: false });

    it("pin: an interactive import is refused every time with the snapshot count, the person's message and a warning", async () => {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const { describeDiskShortfall } = require("../../utils/diskSpace");
      const message = describeDiskShortfall({ requiredBytes: required(), availableBytes: AVAILABLE, snapshotCount: 4, phase: "before" });
      for (let i = 0; i < 2; i++) {
        const r = await macOSMessagesImportService.importMessages("u1", undefined, plan());
        expect(r).toMatchObject({
          success: false,
          error: message,
          refusedForDiskSpace: { requiredBytes: required(), availableBytes: AVAILABLE, snapshotCount: 4, phase: "before" },
        });
      }
      expect(storeCalls).toBe(0);
      expect(snapSpy).toHaveBeenCalledTimes(2);
      expect(logOf().warn.mock.calls.filter((c) => c[0] === refusalLine())).toEqual([
        [refusalLine(), "MacOSMessagesImportService", meta(4)],
        [refusalLine(), "MacOSMessagesImportService", meta(4)],
      ]);
    });

    it("a background run is refused the same way, without the snapshot subprocess and below warn level", async () => {
      const r = await macOSMessagesImportService.importMessages("u1", undefined, plan(), {
        background: true,
        signal: new AbortController().signal,
      });
      expect(r).toMatchObject({
        success: false,
        refusedForDiskSpace: { requiredBytes: required(), availableBytes: AVAILABLE, snapshotCount: null, phase: "before" },
      });
      expect(storeCalls).toBe(0);
      expect(snapSpy).not.toHaveBeenCalled();
      expect(logOf().warn.mock.calls.filter((c) => c[0] === refusalLine())).toHaveLength(0);
      expect(logOf().debug.mock.calls.filter((c) => c[0] === refusalLine())).toEqual([[refusalLine(), "MacOSMessagesImportService", meta(null)]]);
    });
  });

  // ==========================================================================
  // C-FAST-18, C-FLAG-1…3 (BACKLOG-4274 X9, MF4b): the import flag has an owner
  // ==========================================================================
  //
  // Fake wall clock on `Date.now` only: the chat.db reads and the service's
  // event-loop yields stay real.
  describe("the import flag's owner (X9, MF4b)", () => {
    let clock = 0;
    let nowSpy: jest.SpyInstance;
    const MIN = 60_000;
    beforeEach(() => {
      clock = Date.UTC(2026, 11, 6, 12, 0, 0);
      nowSpy = jest.spyOn(Date, "now").mockImplementation(() => clock);
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      (require("../logService").default.warn as jest.Mock).mockClear();
    });
    afterEach(() => nowSpy.mockRestore());

    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const warns = (): string[] => (require("../logService").default.warn as jest.Mock).mock.calls.map((c) => String(c[0]));

    it("C-FAST-18: an interactive run in flight for 11 min; a background call is refused, takes no reset, starts nothing", async () => {
      const { running, release } = await startHeld();
      clock += 11 * MIN;
      const bg = await macOSMessagesImportService.importMessages("u1", undefined, plan(), {
        background: true,
        signal: new AbortController().signal,
      });
      expect(bg.alreadyInProgress).toBe(true);
      expect(svc.isImporting).toBe(true);
      expect(storeCalls).toBe(1);
      release();
      const mine = await running;
      expect(mine.success).toBe(true);
      expect(wasCancelled(mine)).toBe(false);
    });

    it("C-FAST-16 family: a background call meeting a running import logs 'already in progress' at debug, never warn; a second click still warns", async () => {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const log = require("../logService").default;
      (log.debug as jest.Mock).mockClear();
      const LINE = "Import already in progress, skipping duplicate request";
      const { running, release } = await startHeld();
      // Released in `finally`: a failed expectation must not leave the import flag set for the next test.
      try {
        const bg = await macOSMessagesImportService.importMessages("u1", undefined, plan(), {
          background: true,
          signal: new AbortController().signal,
        });
        expect(bg.alreadyInProgress).toBe(true);
        expect(warns().filter((w) => w === LINE)).toHaveLength(0);
        expect((log.debug as jest.Mock).mock.calls.filter((c) => c[0] === LINE)).toHaveLength(1);
        const click = await macOSMessagesImportService.importMessages("u1", undefined, plan());
        expect(click.alreadyInProgress).toBe(true);
        expect(warns().filter((w) => w === LINE)).toHaveLength(1);
      } finally {
        release();
        await running;
      }
    });

    it("C-FAST-18: a background-owned flag 11 min old; another BACKGROUND call is refused and does not abort the run", async () => {
      const { running, release } = await startHeld({ background: true, signal: new AbortController().signal });
      clock += 11 * MIN;
      const again = await macOSMessagesImportService.importMessages("u1", undefined, plan(), {
        background: true,
        signal: new AbortController().signal,
      });
      expect(again.alreadyInProgress).toBe(true);
      expect(storeCalls).toBe(1);
      release();
      expect(wasCancelled(await running)).toBe(false);
    });

    it("C-FLAG-1: background run alive 11 min; the first click is refused, aborts the background run, starts no second run", async () => {
      const { running, release } = await startHeld({ background: true, signal: new AbortController().signal });
      clock += 11 * MIN;
      const click = await macOSMessagesImportService.importMessages("u1", undefined, plan());
      expect(click.alreadyInProgress).toBe(true);
      expect(storeCalls).toBe(1);
      expect(svc.isImporting).toBe(true);
      release();
      expect(wasCancelled(await running)).toBe(true);
    });

    it("C-FLAG-2: background run hung; click 1 aborts and is refused; click 2 at +61 s resets the flag and the import runs", async () => {
      const { running, release } = await startHeld({ background: true, signal: new AbortController().signal });
      clock += 11 * MIN;
      expect((await macOSMessagesImportService.importMessages("u1", undefined, plan())).alreadyInProgress).toBe(true);
      clock += 61_000;
      const second = await macOSMessagesImportService.importMessages("u1", undefined, plan());
      expect(second.alreadyInProgress).toBeUndefined();
      expect(second.success).toBe(true);
      expect(wasCancelled(second)).toBe(false);
      expect(storeCalls).toBe(2);
      expect(warns().some((w) => w.includes("did not stop"))).toBe(true);
      release();
      expect(wasCancelled(await running)).toBe(true);
    });

    it("C-FLAG-2: the hung run ending later does not clear the flag of the import that replaced it", async () => {
      const hung = await startHeld({ background: true, signal: new AbortController().signal });
      clock += 11 * MIN;
      await macOSMessagesImportService.importMessages("u1", undefined, plan());
      clock += 61_000;
      const replacement = await startHeld();
      expect(storeCalls).toBe(2);
      hung.release();
      expect(wasCancelled(await hung.running)).toBe(true);
      // The replacement is still in flight: its flag must still be set.
      expect(svc.isImporting).toBe(true);
      const bg = await macOSMessagesImportService.importMessages("u1", undefined, plan(), {
        background: true,
        signal: new AbortController().signal,
      });
      expect(bg.alreadyInProgress).toBe(true);
      expect(storeCalls).toBe(2);
      replacement.release();
      expect(wasCancelled(await replacement.running)).toBe(false);
    });

    it("C-FLAG-3: an aborted background run still stopping; a click 30 s after the abort is refused; once it returns the next click runs", async () => {
      const { running, release } = await startHeld({ background: true, signal: new AbortController().signal });
      clock += 11 * MIN;
      expect((await macOSMessagesImportService.importMessages("u1", undefined, plan())).alreadyInProgress).toBe(true);
      clock += 30_000;
      const during = await macOSMessagesImportService.importMessages("u1", undefined, plan());
      expect(during.alreadyInProgress).toBe(true);
      expect(storeCalls).toBe(1);
      release();
      expect(wasCancelled(await running)).toBe(true);
      expect(svc.isImporting).toBe(false);
      const next = await macOSMessagesImportService.importMessages("u1", undefined, plan());
      expect(next.success).toBe(true);
      expect(wasCancelled(next)).toBe(false);
      expect(storeCalls).toBe(2);
      expect(warns().some((w) => w.includes("did not stop"))).toBe(false);
    });

    it("C-STAMP (BACKLOG-4274 P3 M3): the lock's signal aborts a background run that never stops; a click 30 s later is refused, a click 61 s later resets and imports", async () => {
      const lock = new AbortController();
      const { running, release } = await startHeld({ background: true, signal: lock.signal });
      let later: { success: boolean; alreadyInProgress?: boolean; cancelled?: boolean } | null = null;
      // Released in `finally`: a failed expectation must not leave the hung run's flag set for the next test.
      try {
        clock += 2 * MIN; // well inside the 10-minute path: only the signal's stamp can make the reset reachable
        lock.abort();
        clock += 30_000;
        const early = await macOSMessagesImportService.importMessages("u1", undefined, plan());
        expect(early.alreadyInProgress).toBe(true);
        expect(storeCalls).toBe(1);
        clock += 31_000;
        later = await macOSMessagesImportService.importMessages("u1", undefined, plan());
      } finally {
        release();
      }
      expect(later!.alreadyInProgress).toBeUndefined();
      expect(later!.success).toBe(true);
      expect(wasCancelled(later!)).toBe(false);
      expect(storeCalls).toBe(2);
      expect(warns().some((w) => w.includes("did not stop"))).toBe(true);
      expect(wasCancelled(await running)).toBe(true);
    });

    it("C-STAMP: a signal already aborted when the background run starts stamps it too (the other branch)", async () => {
      const lock = new AbortController();
      lock.abort();
      // The run stops at its first check, so the stamp is read where the run body starts.
      const stamps: Array<number | null> = [];
      const internals = macOSMessagesImportService as unknown as { backgroundAbortedAt: number | null };
      const queryStamp = jest.spyOn(macOSMessagesImportService as unknown as { doImport: (...a: unknown[]) => Promise<unknown> }, "doImport");
      queryStamp.mockImplementation(async () => {
        stamps.push(internals.backgroundAbortedAt);
        return { success: true, messagesImported: 0, messagesSkipped: 0, attachmentsImported: 0, attachmentsUpdated: 0, attachmentsSkipped: 0, duration: 0, cancelled: true };
      });
      try {
        await macOSMessagesImportService.importMessages("u1", undefined, plan(), { background: true, signal: lock.signal });
      } finally {
        queryStamp.mockRestore();
      }
      expect(stamps).toEqual([clock]);
    });

    it("M12 (BACKLOG-4274 P3): a background run aborted by the lock's signal never stops; a Force re-import 65 s later resets it and the reprocess runs", async () => {
      const internals = macOSMessagesImportService as unknown as { forceSupersedeWaitMs: number };
      const savedWait = internals.forceSupersedeWaitMs;
      // Short real wait so the wrong order (supersede first) fails in milliseconds, not 30 s.
      internals.forceSupersedeWaitMs = 50;
      const lock = new AbortController();
      const { running, release } = await startHeld({ background: true, signal: lock.signal });
      let force: { success: boolean; error?: string; cancelled?: boolean } | null = null;
      let bodyModes: string[] = [];
      // The reprocess body itself (clear phase) needs the bundled driver; this control is about
      // the gate in front of it, so the body is stubbed for the Force call only.
      const body = jest
        .spyOn(macOSMessagesImportService as unknown as { doImport: (...a: unknown[]) => Promise<unknown> }, "doImport")
        .mockResolvedValueOnce({
          success: true, messagesImported: 0, messagesSkipped: 0, attachmentsImported: 0,
          attachmentsUpdated: 0, attachmentsSkipped: 0, duration: 0,
        });
      try {
        lock.abort(); // t0
        clock += 65_000;
        force = await macOSMessagesImportService.importMessages(
          "u1",
          undefined,
          testImportPlan({ mode: "reprocess", storedFilters: { lookbackMonths: null, maxMessages: null } }),
        );
      } finally {
        internals.forceSupersedeWaitMs = savedWait;
        bodyModes = body.mock.calls.map((c) => (c[3] as { mode: string }).mode);
        body.mockRestore();
        release();
      }
      expect(force!.error).toBeUndefined();
      expect(force!.success).toBe(true);
      expect(bodyModes).toEqual(["reprocess"]);
      expect(warns().some((w) => w.includes("auto-resetting before the force re-import"))).toBe(true);
      expect(wasCancelled(await running)).toBe(true);
    });

    it("M12 pin: a background run aborted only 30 s ago is still superseded (waited for), not reset", async () => {
      const internals = macOSMessagesImportService as unknown as { forceSupersedeWaitMs: number };
      const savedWait = internals.forceSupersedeWaitMs;
      internals.forceSupersedeWaitMs = 50;
      const lock = new AbortController();
      const { running, release } = await startHeld({ background: true, signal: lock.signal });
      let force: { success: boolean; error?: string } | null = null;
      try {
        lock.abort();
        clock += 30_000;
        force = await macOSMessagesImportService.importMessages(
          "u1",
          undefined,
          testImportPlan({ mode: "reprocess", storedFilters: { lookbackMonths: null, maxMessages: null } }),
        );
      } finally {
        internals.forceSupersedeWaitMs = savedWait;
        release();
      }
      expect(force!.success).toBe(false);
      expect(force!.error).toBe("The previous import is still stopping. Try the re-import again in a minute.");
      expect(storeCalls).toBe(1);
      await running;
    });

    it("pin: an INTERACTIVE-owned flag older than 10 min is still reset by the next click, as before", async () => {
      const { running, release } = await startHeld();
      clock += 11 * MIN;
      const second = await macOSMessagesImportService.importMessages("u1", undefined, plan());
      expect(second.success).toBe(true);
      expect(storeCalls).toBe(2);
      release();
      await running;
    });
  });
});

// ============================================================================
// Real store, real chat.db: the missing-thread repair (S1), C-PIN-1
// ============================================================================
//
// The app database is `mockDb` (openTestDb + the real schema.sql, beforeEach
// above). chat.db is rebuilt from a row list before each import, in a temp HOME.
// `storeAttachments` is spied: its INPUTS are compared, no file is copied.

const FIXTURE_NOW_SEC = Math.floor((Date.now() - MAC_EPOCH) / 1000);

interface FxRow {
  rowid: number;
  guid: string;
  text: string | null;
  fromMe?: 0 | 1;
  handle?: number;
  service?: string;
  chat: number | null;
  att?: 0 | 1;
  assocType?: number | null;
  assocGuid?: string | null;
  minutesAgo?: number;
  /** A second chat join for the same ROWID. */
  extraChat?: number;
}

const FX_HANDLES: Array<[number, string]> = [
  [1, "+12025550101"],
  [2, "+12025550102"],
  [3, "+12025550103"],
];
/** chat 1: one-to-one with handle 1; chat 2: a group of handles 1–3. */
const FX_CHATS: Array<[number, string, number[]]> = [
  [1, "E:agent@example.com", [1]],
  [2, "P:+12025550109", [1, 2, 3]],
];

async function writeFixtureChatDb(file: string, rows: FxRow[]): Promise<void> {
  fs.rmSync(file, { force: true });
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const sqlite3 = require("sqlite3");
  const h = await new Promise<{
    run: (sql: string, p: unknown[], cb: (e: Error | null) => void) => void;
    exec: (sql: string, cb: (e: Error | null) => void) => void;
    close: (cb: (e: Error | null) => void) => void;
  }>((res, rej) => {
    const d = new sqlite3.Database(file, sqlite3.OPEN_READWRITE | sqlite3.OPEN_CREATE, (e: Error | null) => (e ? rej(e) : res(d)));
  });
  const run = (sql: string, p: unknown[] = []) => new Promise<void>((res, rej) => h.run(sql, p, (e) => (e ? rej(e) : res())));
  await new Promise<void>((res, rej) => h.exec("BEGIN", (e) => (e ? rej(e) : res())));
  for (const ddl of [
    `CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB, date INTEGER,
       is_from_me INTEGER, handle_id INTEGER, service TEXT, cache_has_attachments INTEGER,
       associated_message_type INTEGER, associated_message_guid TEXT)`,
    `CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)`,
    `CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, account_login TEXT, display_name TEXT)`,
    `CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER)`,
    `CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER)`,
    `CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT, mime_type TEXT,
       transfer_name TEXT, total_bytes INTEGER, is_outgoing INTEGER)`,
    `CREATE TABLE message_attachment_join (attachment_id INTEGER, message_id INTEGER)`,
  ]) {
    await run(ddl);
  }
  for (const [id, v] of FX_HANDLES) await run(`INSERT INTO handle (ROWID, id) VALUES (?, ?)`, [id, v]);
  for (const [id, login, members] of FX_CHATS) {
    await run(`INSERT INTO chat (ROWID, account_login, display_name) VALUES (?, ?, NULL)`, [id, login]);
    for (const m of members) await run(`INSERT INTO chat_handle_join (chat_id, handle_id) VALUES (?, ?)`, [id, m]);
  }
  // One clock for every fixture write in this file: two chat.db files written a second apart must
  // describe the same messages (C-FAST-11 compares stored rows column by column).
  const nowSec = FIXTURE_NOW_SEC;
  for (const r of rows) {
    await run(`INSERT INTO message VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)`, [
      r.rowid,
      r.guid,
      r.text,
      (nowSec - (r.minutesAgo ?? 1000 - r.rowid) * 60) * 1_000_000_000,
      r.fromMe ?? 0,
      r.handle ?? 1,
      r.service ?? "iMessage",
      r.att ?? 0,
      r.assocType ?? null,
      r.assocGuid ?? null,
    ]);
    if (r.chat !== null) await run(`INSERT INTO chat_message_join (chat_id, message_id) VALUES (?, ?)`, [r.chat, r.rowid]);
    if (r.extraChat) await run(`INSERT INTO chat_message_join (chat_id, message_id) VALUES (?, ?)`, [r.extraChat, r.rowid]);
    if (r.att) {
      await run(
        `INSERT INTO attachment (ROWID, guid, filename, mime_type, transfer_name, total_bytes, is_outgoing) VALUES (?, ?, ?, 'image/jpeg', ?, 1000, 0)`,
        [r.rowid, `att-${r.guid}`, `~/Library/Messages/Attachments/fx/${r.guid}.jpg`, `${r.guid}.jpg`],
      );
      await run(`INSERT INTO message_attachment_join (attachment_id, message_id) VALUES (?, ?)`, [r.rowid, r.rowid]);
    }
  }
  await new Promise<void>((res, rej) => h.exec("COMMIT", (e) => (e ? rej(e) : res())));
  await new Promise<void>((res, rej) => h.close((e) => (e ? rej(e) : res())));
}

/** The ≥ 40-row corpus: 1:1 and group texts, own-account sends, reactions, a retention skip, attachments, no-join rows. */
function corpus(): FxRow[] {
  const rows: FxRow[] = [];
  for (let n = 1; n <= 44; n++) {
    const guid = `p2-fx-${String(n).padStart(3, "0")}`;
    const r: FxRow = { rowid: n, guid, text: `fixture text ${n}`, chat: n % 3 === 0 ? 2 : 1, handle: (n % 3) + 1, fromMe: (n % 4 === 0 ? 1 : 0) as 0 | 1 };
    if (n % 11 === 0) Object.assign(r, { text: null, assocType: 2000, assocGuid: `p:0/p2-fx-${String(n - 1).padStart(3, "0")}` });
    if (n === 17) Object.assign(r, { text: "" }); // no text, no attachment: skipped by rule
    if (n % 9 === 0) r.att = 1;
    if (n === 20 || n === 31) r.chat = null; // no chat join (yet)
    rows.push(r);
  }
  return rows;
}

interface StoredRow {
  external_id: string;
  thread_id: string | null;
  channel: string;
  direction: string;
  body_text: string | null;
  participants: string | null;
  participants_flat: string | null;
  sent_at: string;
  has_attachments: number;
  message_type: string | null;
  metadata: string | null;
  associated_message_type: number | null;
  associated_message_guid: string | null;
}
function storedRows(db: TestDb, user = USER): StoredRow[] {
  return db
    .prepare(
      `SELECT external_id, thread_id, channel, direction, body_text, participants, participants_flat, sent_at,
              has_attachments, message_type, metadata, associated_message_type, associated_message_guid
         FROM messages WHERE user_id = ? ORDER BY external_id`,
    )
    .all(user) as StoredRow[];
}

macOnly("real store over a real chat.db (S1 repair, C-PIN-1)", () => {
  let tmpHome: string;
  let realHome: string | undefined;
  let chatDb: string;
  let attSpy: jest.SpyInstance;
  const attCalls: unknown[][] = [];

  beforeAll(() => {
    tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "p2-store-4274-"));
    fs.mkdirSync(path.join(tmpHome, "Library", "Messages"), { recursive: true });
    chatDb = path.join(tmpHome, "Library", "Messages", "chat.db");
    realHome = process.env.HOME;
    process.env.HOME = tmpHome;
  });
  afterAll(() => {
    if (realHome === undefined) delete process.env.HOME;
    else process.env.HOME = realHome;
    fs.rmSync(tmpHome, { recursive: true, force: true });
  });
  beforeEach(() => {
    // Never the owner's Messages database: the service builds the path from process.env.HOME.
    expect(process.env.HOME).toBe(tmpHome);
    expect(chatDb.startsWith(tmpHome)).toBe(true);
    svc.pendingCancellationAt = null;
    attCalls.length = 0;
    attSpy = jest.spyOn(svc, "storeAttachments").mockImplementation(async (...args: unknown[]) => {
      attCalls.push(args);
      return { stored: 0, updated: 0, skipped: 0 };
    });
  });
  afterEach(() => {
    attSpy.mockRestore();
    expect(svc.isImporting).toBe(false);
  });

  const walkPlan = () => testImportPlan({ storedFilters: { lookbackMonths: null, maxMessages: null } });
  const walk = async (rows: FxRow[]) => {
    await writeFixtureChatDb(chatDb, rows);
    expect(process.env.HOME).toBe(tmpHome);
    const r = await macOSMessagesImportService.importMessages(USER, undefined, walkPlan());
    expect(r.success).toBe(true);
    return r;
  };
  const withJoins = (rows: FxRow[]): FxRow[] => rows.map((r) => (r.chat === null ? { ...r, chat: 1 } : r));

  it("C-PIN-1: the interactive walk stores the corpus; a second walk after the joins appear changes ONLY the thread-less rows' thread", async () => {
    const first = await walk(corpus());
    const before = storedRows(mockDb!);
    expect(before.length).toBeGreaterThanOrEqual(40);
    const nulls = before.filter((r) => r.thread_id === null).map((r) => r.external_id);
    expect(nulls).toEqual(["p2-fx-020", "p2-fx-031"]);
    expect(first.threadsRepaired ?? 0).toBe(0);

    const second = await walk(withJoins(corpus()));
    const after = storedRows(mockDb!);
    expect(second.messagesImported).toBe(0);
    expect(second.threadsRepaired).toBe(2);
    expect(after.map((r) => r.external_id)).toEqual(before.map((r) => r.external_id));
    for (let i = 0; i < before.length; i++) {
      if (nulls.includes(before[i].external_id)) {
        expect(after[i]).toEqual({ ...before[i], thread_id: "macos-chat-1" });
      } else {
        expect(after[i]).toEqual(before[i]);
      }
    }
    // A third walk changes nothing at all.
    const third = await walk(withJoins(corpus()));
    expect(third.threadsRepaired).toBe(0);
    expect(storedRows(mockDb!)).toEqual(after);
  });

  it("C-FAST-6 (full walk): a repaired row marks the deal its conversation is linked to (Keepr Cloud on)", async () => {
    await walk(corpus());
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { ensureCloudSyncTriggers } = require("../db/cloudSyncTriggers");
    expect(ensureCloudSyncTriggers(mockDb!).ok).toBe(true);
    const deal = "p2-deal-0001";
    mockDb!.prepare(`INSERT INTO transactions (id, user_id, property_address, status) VALUES (?, ?, '1 Fixture Way', 'active')`).run(deal, USER);
    mockDb!
      .prepare(
        `INSERT INTO cloud_sync_settings (project_ref, user_id, enabled, local_confirmed_at, notice_version, accepted_at, last_state_at)
         VALUES ('test-project.supabase.co', ?, 1, '2026-11-01T00:00:00.000Z', 1, '2026-11-01T00:00:00.000Z', '2026-11-01T00:00:00.000Z')`,
      )
      .run(USER);
    mockDb!
      .prepare(`INSERT INTO communications (id, user_id, transaction_id, thread_id, link_source) VALUES ('p2-comm-1', ?, ?, 'macos-chat-1', 'auto')`)
      .run(USER, deal);
    mockDb!.exec("DELETE FROM cloud_sync_dirty");
    await walk(withJoins(corpus()));
    const dirty = mockDb!.prepare("SELECT transaction_id FROM cloud_sync_dirty").all() as Array<{ transaction_id: string }>;
    expect(dirty.map((d) => d.transaction_id)).toEqual([deal]);
  });

  it("C-FAST-17: an iPhone-origin row with the same GUID and no thread is never repaired", async () => {
    mockDb!
      .prepare(
        `INSERT INTO messages (id, user_id, channel, external_id, direction, body_text, thread_id, sent_at, metadata)
         VALUES ('p2-ios-1', ?, 'imessage', 'p2-fx-020', 'inbound', 'x', NULL, '2026-01-01T00:00:00.000Z', '{"source":"iphone_sync"}')`,
      )
      .run(USER);
    await walk(corpus().filter((r) => r.rowid !== 20));
    const r = await walk(withJoins(corpus()));
    expect(r.threadsRepaired).toBe(1); // p2-fx-031 only
    const ios = mockDb!.prepare("SELECT thread_id FROM messages WHERE id = 'p2-ios-1'").get() as { thread_id: string | null };
    expect(ios.thread_id).toBeNull();
  });

  it("Q8: a stored row without the importer's source tag stays as it is", async () => {
    await walk(corpus());
    mockDb!.prepare(`UPDATE messages SET metadata = '{}' WHERE external_id = 'p2-fx-020'`).run();
    const r = await walk(withJoins(corpus()));
    expect(r.threadsRepaired).toBe(1);
    const row = mockDb!.prepare("SELECT thread_id FROM messages WHERE external_id = 'p2-fx-020'").get() as { thread_id: string | null };
    expect(row.thread_id).toBeNull();
  });

  it("a database the repair read cannot run on (no checklist-member table) still imports; nothing is repaired", async () => {
    await walk(corpus());
    mockDb!.exec("DROP TABLE transaction_checklist_link_members");
    const r = await walk(withJoins(corpus()));
    expect(r.threadsRepaired).toBe(0);
    expect(storedRows(mockDb!).filter((x) => x.thread_id === null)).toHaveLength(2);
  });

  it("another user's thread-less row with the same GUID is not repaired by this user's walk", async () => {
    mockDb!.prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES ('user-p2-other', 'other@example.org', 'google', 'oauth-p2-o')`).run();
    mockDb!
      .prepare(
        `INSERT INTO messages (id, user_id, channel, external_id, direction, body_text, thread_id, sent_at, metadata)
         VALUES ('p2-other-1', 'user-p2-other', 'imessage', 'p2-fx-020', 'inbound', 'x', NULL, '2026-01-01T00:00:00.000Z', '{"source":"macos_messages"}')`,
      )
      .run();
    await walk(corpus());
    await walk(withJoins(corpus()));
    const other = mockDb!.prepare("SELECT thread_id FROM messages WHERE id = 'p2-other-1'").get() as { thread_id: string | null };
    expect(other.thread_id).toBeNull();
    const mine = mockDb!.prepare("SELECT thread_id FROM messages WHERE user_id = ? AND external_id = 'p2-fx-020'").get(USER) as { thread_id: string | null };
    expect(mine.thread_id).toBe("macos-chat-1");
  });
});

// ============================================================================
// The fast run (BACKLOG-4274 P2 commit 9): selection, row states, mark, sink
// ============================================================================

const sw = (n: number, over: Partial<FxRow> = {}): FxRow => ({
  rowid: n,
  guid: `p2-sw-${String(n).padStart(4, "0")}`,
  text: `sweep ${n}`,
  chat: 1,
  ...over,
});
const range = (a: number, b: number, over: (n: number) => Partial<FxRow> = () => ({})): FxRow[] =>
  Array.from({ length: b - a + 1 }, (_, i) => sw(a + i, over(a + i)));

macOnly("the fast run over a real chat.db (selection sweep, states, mark, sink)", () => {
  let tmpHome: string;
  let realHome: string | undefined;
  let chatDb: string;
  let attSpy: jest.SpyInstance;
  const attCalls: unknown[][] = [];

  beforeAll(() => {
    tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "p2-fast-4274-"));
    fs.mkdirSync(path.join(tmpHome, "Library", "Messages"), { recursive: true });
    chatDb = path.join(tmpHome, "Library", "Messages", "chat.db");
    realHome = process.env.HOME;
    process.env.HOME = tmpHome;
  });
  afterAll(() => {
    if (realHome === undefined) delete process.env.HOME;
    else process.env.HOME = realHome;
    fs.rmSync(tmpHome, { recursive: true, force: true });
  });
  beforeEach(() => {
    // Never the owner's Messages database: the service builds the path from process.env.HOME.
    expect(process.env.HOME).toBe(tmpHome);
    svc.pendingCancellationAt = null;
    attCalls.length = 0;
    attSpy = jest.spyOn(svc, "storeAttachments").mockImplementation(async (...args: unknown[]) => {
      attCalls.push(args);
      return { stored: 0, updated: 0, skipped: 0 };
    });
  });
  afterEach(() => {
    attSpy.mockRestore();
    expect(svc.isImporting).toBe(false);
  });

  const allTime = () => testImportPlan({ storedFilters: { lookbackMonths: null, maxMessages: null } });
  const guidsOf = (db: TestDb) =>
    (db.prepare("SELECT external_id FROM messages WHERE user_id = ? ORDER BY external_id").all(USER) as Array<{ external_id: string }>).map(
      (r) => r.external_id,
    );
  async function walk(rows: FxRow[], plan = allTime()) {
    await writeFixtureChatDb(chatDb, rows);
    expect(process.env.HOME).toBe(tmpHome);
    const r = await macOSMessagesImportService.importMessages(USER, undefined, plan);
    expect(r.success).toBe(true);
    return r;
  }
  async function fastRun(
    rows: FxRow[] | null,
    mark: number,
    o: { plan?: ReturnType<typeof allTime>; released?: Set<number>; signal?: AbortSignal; onSink?: (ids: string[]) => void } = {},
  ) {
    if (rows) await writeFixtureChatDb(chatDb, rows);
    expect(process.env.HOME).toBe(tmpHome);
    const sinks: string[][] = [];
    const r = await macOSMessagesImportService.importMessages(USER, undefined, o.plan ?? allTime(), {
      background: true,
      signal: o.signal ?? new AbortController().signal,
      fast: { afterRowId: mark, releasedRowIds: o.released },
      sink: (b) => {
        sinks.push(b.messageIds);
        o.onSink?.(b.messageIds);
      },
    });
    return { r, sinks, fp: r.fastPath! };
  }

  interface SweepCase {
    name: string;
    seed?: FxRow[];
    mark: number;
    rows: FxRow[];
    plan?: () => ReturnType<typeof allTime>;
    setup?: (db: TestDb) => void;
    expectNew: string[];
    expectNext: number;
    filled?: boolean;
    shrunk?: boolean;
    rowsRead?: number;
  }
  const g = (...ns: number[]) => ns.map((n) => sw(n).guid);
  const gr = (a: number, b: number) => range(a, b).map((r) => r.guid);
  const twoYears = 60 * 24 * 730;

  const SWEEP: SweepCase[] = [
    { name: "M < 200: cursor 0, never negative", seed: range(1, 50), mark: 50, rows: range(1, 60), expectNew: gr(51, 60), expectNext: 60, rowsRead: 60 },
    { name: "X = M, nothing new: overlap re-read only", seed: range(1, 30), mark: 30, rows: range(1, 30), expectNew: [], expectNext: 30, rowsRead: 30 },
    {
      name: "X = M, ROWID M deleted and reused by a new message: the new GUID is stored",
      seed: range(1, 30),
      mark: 30,
      rows: [...range(1, 29), sw(30, { guid: "p2-sw-0030-reused" })],
      expectNew: ["p2-sw-0030-reused"],
      expectNext: 30,
    },
    { name: "X < M (shrunk or restored): mark := X, nothing stored, full walk asked", seed: range(1, 30), mark: 30, rows: range(1, 25), expectNew: [], expectNext: 25, filled: true, shrunk: true },
    { name: "1,999 new rows from 0: not filled, mark X", mark: 0, rows: range(1, 1999), expectNew: gr(1, 1999), expectNext: 1999, filled: false },
    { name: "2,000 new rows from 0: filled, mark at the last ROWID read", mark: 0, rows: range(1, 2000), expectNew: gr(1, 2000), expectNext: 2000, filled: true },
    { name: "2,001 new rows from 0: filled, row 2,001 left for later", mark: 0, rows: range(1, 2001), expectNew: gr(1, 2000), expectNext: 2000, filled: true },
    {
      name: "two join rows of one ROWID straddling the limit: filled, stored once",
      mark: 0,
      rows: [...range(1, 1999), sw(2000, { extraChat: 2 })],
      expectNew: gr(1, 2000),
      expectNext: 2000,
      filled: true,
    },
    { name: "held at the first new ROWID (11)", seed: range(1, 10), mark: 10, rows: range(1, 20, (n) => (n === 11 ? { chat: null } : {})), expectNew: gr(12, 20), expectNext: 10 },
    {
      name: "held in the middle (13): rows 14–20 stored, mark 12",
      seed: range(1, 10),
      mark: 10,
      rows: range(1, 20, (n) => (n === 13 ? { chat: null } : {})),
      expectNew: [...g(11, 12), ...gr(14, 20)],
      expectNext: 12,
    },
    { name: "held at the last new ROWID (20)", seed: range(1, 10), mark: 10, rows: range(1, 20, (n) => (n === 20 ? { chat: null } : {})), expectNew: gr(11, 19), expectNext: 19 },
    {
      name: "a held row already present: present, the mark passes it",
      seed: range(1, 13, (n) => (n === 13 ? { chat: null } : {})),
      mark: 10,
      rows: range(1, 20, (n) => (n === 13 ? { chat: null } : {})),
      expectNew: gr(14, 20),
      expectNext: 20,
    },
    {
      name: "a held row released by D1: skipped by rule, the mark passes it, it is not stored",
      seed: range(1, 10),
      mark: 10,
      rows: range(1, 20, (n) => (n === 13 ? { chat: null } : {})),
      expectNew: [...g(11, 12), ...gr(14, 20)],
      expectNext: 20,
    },
    {
      name: "a row with no chat link at or below the mark (re-read in the overlap, never stored): it holds nothing; new rows advance the mark",
      seed: range(1, 20).filter((r) => r.rowid !== 13),
      mark: 20,
      rows: range(1, 25, (n) => (n === 13 ? { chat: null } : {})),
      expectNew: gr(21, 25),
      expectNext: 25,
    },
    { name: "300 skipped-by-rule rows (no text, no attachment) above M: mark X", seed: range(1, 10), mark: 10, rows: [...range(1, 10), ...range(11, 310, () => ({ text: "" }))], expectNew: [], expectNext: 310 },
    {
      name: "only rows outside the window (dated two years ago) above M: mark X",
      seed: range(1, 10),
      mark: 10,
      rows: [...range(1, 10), ...range(11, 20, () => ({ minutesAgo: twoYears }))],
      plan: () => testImportPlan({ storedFilters: { lookbackMonths: 1, maxMessages: null }, now: new Date() }),
      expectNew: [],
      expectNext: 20,
    },
    {
      name: "insert throws (not UNIQUE): failed = held, mark stops below it",
      seed: range(1, 10),
      mark: 10,
      rows: range(1, 20),
      setup: (db) => db.exec(`CREATE TRIGGER p2_fault BEFORE INSERT ON messages WHEN NEW.external_id = 'p2-sw-0015' BEGIN SELECT RAISE(ABORT, 'p2 injected fault'); END`),
      expectNew: [...gr(11, 14), ...gr(16, 20)],
      expectNext: 14,
    },
    {
      name: "the insert changed nothing (another writer won): present, the mark passes it",
      seed: range(1, 10),
      mark: 10,
      rows: range(1, 20),
      setup: (db) => db.exec(`CREATE TRIGGER p2_ignore BEFORE INSERT ON messages WHEN NEW.external_id = 'p2-sw-0015' BEGIN SELECT RAISE(IGNORE); END`),
      expectNew: [...gr(11, 14), ...gr(16, 20)],
      expectNext: 20,
    },
    {
      name: "out-of-order arrival (older date, newer ROWID): stored",
      seed: range(1, 10),
      mark: 10,
      rows: range(1, 20, (n) => (n === 15 ? { minutesAgo: 5000 } : {})),
      expectNew: gr(11, 20),
      expectNext: 20,
    },
    {
      name: "a tapback is a new row: stored as a reaction",
      seed: range(1, 10),
      mark: 10,
      rows: range(1, 12, (n) => (n === 12 ? { text: null, assocType: 2000, assocGuid: "p:0/p2-sw-0011" } : {})),
      expectNew: gr(11, 12),
      expectNext: 12,
    },
    {
      name: "an edit or unsend changes an existing row: read as present, the stored row is unchanged",
      seed: range(1, 20),
      mark: 20,
      rows: range(1, 20, (n) => (n === 18 ? { text: "edited later" } : {})),
      expectNew: [],
      expectNext: 20,
    },
    {
      name: "a restored Messages database with X >= M: new GUIDs below M - 200 wait for the full walk",
      seed: range(1, 400),
      mark: 400,
      rows: range(1, 400, (n) => (n <= 150 ? { guid: `p2-rs-${n}` } : {})),
      expectNew: [],
      expectNext: 400,
      rowsRead: 200,
    },
  ];

  it.each(SWEEP.map((c) => [c.name, c] as const))("sweep: %s", async (_name, c) => {
    if (c.seed) await walk(c.seed, c.plan ? c.plan() : allTime());
    const before = new Set(guidsOf(mockDb!));
    c.setup?.(mockDb!);
    const released = c.name.includes("released by D1") ? new Set([13]) : undefined;
    const { r, fp } = await fastRun(c.rows, c.mark, { plan: c.plan ? c.plan() : allTime(), released });
    expect(r.success).toBe(true);
    expect(r.cancelled).toBeFalsy();
    const added = guidsOf(mockDb!).filter((x) => !before.has(x));
    expect(added).toEqual([...c.expectNew].sort());
    expect(fp.nextMark).toBe(c.expectNext);
    if (c.filled !== undefined) expect(fp.batchFilled).toBe(c.filled);
    if (c.shrunk !== undefined) expect(fp.shrunk).toBe(c.shrunk);
    if (c.rowsRead !== undefined) expect(fp.rowsRead).toBe(c.rowsRead);
  });

  it("sweep: 300 skipped rows → the NEXT tick from the new mark reads at most 200 rows", async () => {
    await walk(range(1, 10));
    const rows = [...range(1, 10), ...range(11, 310, () => ({ text: "" }))];
    const first = await fastRun(rows, 10);
    expect(first.fp.nextMark).toBe(310);
    const second = await fastRun(null, first.fp.nextMark);
    expect(second.fp.rowsRead).toBe(200);
  });

  it("sweep: a row committed after the MAX read (ROWID > X) is dropped this tick and stored the next", async () => {
    await walk(range(1, 10));
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const windowSql = require("../db/macosMessageWindowSql");
    const spy = jest.spyOn(windowSql, "selectMaxMessageRowId").mockResolvedValueOnce(15);
    const first = await fastRun(range(1, 20), 10);
    spy.mockRestore();
    expect(guidsOf(mockDb!)).toEqual(gr(1, 15));
    expect(first.fp.nextMark).toBe(15);
    await fastRun(null, first.fp.nextMark);
    expect(guidsOf(mockDb!)).toEqual(gr(1, 20));
  });

  it("sweep: a FULL page whose last rows were committed after the MAX read → the mark stops at MAX, those rows wait", async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const windowSql = require("../db/macosMessageWindowSql");
    const spy = jest.spyOn(windowSql, "selectMaxMessageRowId").mockResolvedValueOnce(1990);
    const first = await fastRun(range(1, 2000), 0);
    spy.mockRestore();
    expect(first.fp.batchFilled).toBe(true);
    expect(first.fp.rowsRead).toBe(2000);
    expect(first.fp.nextMark).toBe(1990);
    expect(guidsOf(mockDb!)).toEqual(gr(1, 1990));
  });

  it("S3: a fast run reads only its page — no whole-user dedup read, no whole-user repair read, attachments scoped to the page; a walk reads each once", async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const sql = require("../db/messageImportForceSql");
    const dedupAll = jest.spyOn(sql, "selectExistingExternalIds");
    const repairRead = jest.spyOn(sql, "selectNullThreadMacTexts");
    try {
      const rows = range(1, 30, (n) => (n % 5 === 0 ? { att: 1 } : {}));
      // Control: the walk reads the whole user's ids and thread-less rows once, and scopes no attachment read.
      await walk(rows.filter((r) => r.rowid <= 20));
      expect(dedupAll).toHaveBeenCalledTimes(1);
      expect(repairRead.mock.calls.map((c) => c[2])).toEqual([null]);
      expect(attCalls).toHaveLength(1);
      expect((attCalls[0][5] as { existingScope?: string[] } | undefined)?.existingScope).toBeUndefined();
      dedupAll.mockClear();
      repairRead.mockClear();
      attCalls.length = 0;

      await fastRun(rows, 20);
      expect(dedupAll).not.toHaveBeenCalled();
      // The repair read is scoped to the page's GUIDs (the overlap 1–20 and the new rows 21–30), never the user.
      expect(repairRead).toHaveBeenCalledTimes(1);
      expect([...(repairRead.mock.calls[0][2] as string[])].sort()).toEqual(gr(1, 30));
      // storeAttachments is stubbed here (it copies files); its whole-table message lookup is replaced by the
      // page-scoped one exactly when `existingScope` is passed (macOSMessagesImportService.ts, storeAttachments).
      expect(attCalls).toHaveLength(1);
      expect([...((attCalls[0][5] as { existingScope: string[] }).existingScope)].sort()).toEqual(gr(1, 30));
    } finally {
      dedupAll.mockRestore();
      repairRead.mockRestore();
    }
  });

  it("FLAG-8: a background walk hung in its store, its flag reset by a second click → once released it commits at most the batch it was preparing", async () => {
    let clock = Date.UTC(2026, 11, 6, 12, 0, 0);
    const nowSpy = jest.spyOn(Date, "now").mockImplementation(() => clock);
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const parser = require("../../utils/messageParser");
    const realText = parser.getMessageText;
    const gates: Array<{ guid: string; entered: () => void; wait: Promise<void>; release: () => void; used: boolean }> = [];
    const gate = (guid: string) => {
      let entered!: () => void;
      let release!: () => void;
      const inside = new Promise<void>((r) => (entered = r));
      const wait = new Promise<void>((r) => (release = r));
      const g = { guid, entered, wait, release, used: false };
      gates.push(g);
      return { inside, release: () => release() };
    };
    const textSpy = jest.spyOn(parser, "getMessageText").mockImplementation(async (m: unknown) => {
      const msg = m as { text: string | null };
      const g = gates.find((x) => !x.used && msg.text === `sweep ${x.guid}`);
      if (g) {
        g.used = true;
        g.entered();
        await g.wait;
      }
      return realText(m);
    });
    const count = () => (mockDb!.prepare("SELECT COUNT(*) AS n FROM messages WHERE user_id = ?").get(USER) as { n: number }).n;
    try {
      await writeFixtureChatDb(chatDb, range(1, 500));
      expect(process.env.HOME).toBe(tmpHome);
      // The background walk hangs while preparing batch 2 (row 150); batch 1 (rows 1–100) is committed.
      const hung = gate("150");
      const bg = macOSMessagesImportService.importMessages(USER, undefined, allTime(), {
        background: true,
        signal: new AbortController().signal,
      });
      await hung.inside;
      expect(count()).toBe(100);
      clock += 11 * 60_000;
      // Click 1 aborts the background run's own controller and is refused.
      expect((await macOSMessagesImportService.importMessages(USER, undefined, allTime())).alreadyInProgress).toBe(true);
      clock += 61_000;
      // Click 2 resets the flag and starts its own import; it is held before its first insert (row 101).
      const clickHeld = gate("101");
      const click = macOSMessagesImportService.importMessages(USER, undefined, allTime());
      await clickHeld.inside;
      hung.release();
      expect((await bg).cancelled).toBe(true);
      // At most the batch the hung run was preparing (101–200); never the remaining 300 beside the click's import.
      expect(count()).toBeLessThanOrEqual(200);
      clickHeld.release();
      const r = await click;
      expect(r.success).toBe(true);
      expect(count()).toBe(500);
    } finally {
      for (const g of gates) g.release();
      textSpy.mockRestore();
      nowSpy.mockRestore();
    }
  });

  it("sweep: the wall clock moved back a day changes nothing in the selection", async () => {
    await walk(range(1, 10));
    const real = Date.now();
    const nowSpy = jest.spyOn(Date, "now").mockImplementation(() => real - 24 * 3600 * 1000);
    try {
      const { fp } = await fastRun(range(1, 20), 10);
      expect(fp.nextMark).toBe(20);
      expect(guidsOf(mockDb!)).toEqual(gr(1, 20));
    } finally {
      nowSpy.mockRestore();
    }
  });

  it("C-FAST-4: a row with no chat link is never stored over 5 ticks, rows above it are; once its join appears it is stored in its conversation", async () => {
    await walk(range(1, 10));
    let mark = 10;
    const held = range(1, 20, (n) => (n === 13 ? { chat: null } : {}));
    for (let t = 0; t < 5; t++) {
      const { fp } = await fastRun(held, mark);
      expect(fp.blockedRowIds).toEqual([13]);
      mark = fp.nextMark;
      expect(mark).toBe(12);
      expect(guidsOf(mockDb!)).not.toContain("p2-sw-0013");
    }
    expect(guidsOf(mockDb!)).toEqual([...gr(1, 12), ...gr(14, 20)]);
    const { fp } = await fastRun(range(1, 20), mark);
    expect(fp.nextMark).toBe(20);
    const row = mockDb!.prepare("SELECT thread_id FROM messages WHERE external_id = 'p2-sw-0013'").get() as { thread_id: string };
    expect(row.thread_id).toBe("macos-chat-1");
  });

  it("C-FAST-6 (fast path): a thread-less stored row in the page is put into its conversation and reported to the sink", async () => {
    await walk(range(1, 20, (n) => (n === 15 ? { chat: null } : {})));
    const id15 = (mockDb!.prepare("SELECT id FROM messages WHERE external_id = 'p2-sw-0015'").get() as { id: string }).id;
    const { r, sinks } = await fastRun(range(1, 20), 20);
    expect(r.threadsRepaired).toBe(1);
    expect(sinks.flat()).toEqual([id15]);
    const row = mockDb!.prepare("SELECT thread_id FROM messages WHERE id = ?").get(id15) as { thread_id: string };
    expect(row.thread_id).toBe("macos-chat-1");
  });

  it("C-FAST-9: the fast run never touches thread names", async () => {
    await walk(range(1, 10));
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const helpers = require("../macOSMessagesImportService/importHelpers");
    const spy = jest.spyOn(helpers, "syncMacChatThreadNames");
    try {
      await fastRun(range(1, 20), 10);
      expect(spy).not.toHaveBeenCalled();
    } finally {
      spy.mockRestore();
    }
  });

  it("C-FAST-15: ids of committed batches reach the sink when batch 3 of 5 throws (the run fails)", async () => {
    mockDb!.exec(`CREATE TRIGGER p2_full BEFORE INSERT ON messages WHEN NEW.external_id = 'p2-sw-0250' BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END`);
    const { r, sinks } = await fastRun(range(1, 500), 0);
    expect(r.success).toBe(false);
    expect(sinks).toHaveLength(2);
    const stored = (mockDb!.prepare("SELECT id FROM messages WHERE user_id = ? ORDER BY id").all(USER) as Array<{ id: string }>).map((x) => x.id);
    expect(stored).toHaveLength(200);
    expect([...sinks.flat()].sort()).toEqual(stored);
  });

  it("C-FAST-16: a nothing-new fast tick writes 0 info lines and never enters the attachment stage", async () => {
    await walk(range(1, 30, (n) => (n % 5 === 0 ? { att: 1 } : {})));
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const log = require("../logService").default;
    (log.info as jest.Mock).mockClear();
    attCalls.length = 0;
    const { fp } = await fastRun(range(1, 30, (n) => (n % 5 === 0 ? { att: 1 } : {})), 30);
    expect(fp.stored).toBe(0);
    expect((log.info as jest.Mock).mock.calls.map((c) => String(c[0]))).toEqual([]);
    expect(attCalls).toHaveLength(0);
  });

  it("the attachment stage gets the new rows' attachments only, with the page's messages", async () => {
    await walk(range(1, 30, (n) => (n % 5 === 0 ? { att: 1 } : {})));
    attCalls.length = 0;
    await fastRun(range(1, 40, (n) => (n % 5 === 0 ? { att: 1 } : {})), 30);
    expect(attCalls).toHaveLength(1);
    const atts = attCalls[0][1] as Array<{ message_id: number }>;
    expect(atts.map((a) => a.message_id)).toEqual([35, 40]);
  });

  it("C-PREF-P2-1 (service half): a plan without attachments reads none and offers none", async () => {
    await walk(range(1, 10));
    attCalls.length = 0;
    const plan = testImportPlan({ storedFilters: { lookbackMonths: null, maxMessages: null, skipAttachments: true } });
    expect(plan.fetchAttachments).toBe(false);
    await fastRun(range(1, 20, (n) => (n % 5 === 0 ? { att: 1 } : {})), 10, { plan });
    expect(attCalls).toHaveLength(0);
  });

  it("C-ACID-1: a row the fast run stores in a linked conversation is marked in the same statement (deal and 'all' level)", async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { ensureCloudSyncTriggers } = require("../db/cloudSyncTriggers");
    expect(ensureCloudSyncTriggers(mockDb!).ok).toBe(true);
    const deal = "p2-deal-0002";
    mockDb!.prepare(`INSERT INTO transactions (id, user_id, property_address, status) VALUES (?, ?, '2 Fixture Way', 'active')`).run(deal, USER);
    mockDb!
      .prepare(
        `INSERT INTO cloud_sync_settings (project_ref, user_id, enabled, local_confirmed_at, notice_version, accepted_at, last_state_at)
         VALUES ('test-project.supabase.co', ?, 1, '2026-11-01T00:00:00.000Z', 1, '2026-11-01T00:00:00.000Z', '2026-11-01T00:00:00.000Z')`,
      )
      .run(USER);
    mockDb!.prepare(`INSERT INTO cloud_sync_scope_seen (project_ref, owner_user_id, seen_at) VALUES ('test-project.supabase.co', ?, '2026-12-06T00:00:00.000Z')`).run(USER);
    mockDb!
      .prepare(`INSERT INTO communications (id, user_id, transaction_id, thread_id, link_source) VALUES ('p2-comm-2', ?, ?, 'macos-chat-1', 'auto')`)
      .run(USER, deal);
    mockDb!.exec("DELETE FROM cloud_sync_dirty; DELETE FROM cloud_sync_scope_dirty;");
    await fastRun(range(1, 3), 0);
    const dirty = mockDb!.prepare("SELECT transaction_id FROM cloud_sync_dirty").all() as Array<{ transaction_id: string }>;
    expect(dirty.map((d) => d.transaction_id)).toEqual([deal]);
    const scope = mockDb!.prepare("SELECT COUNT(*) AS n FROM cloud_sync_scope_dirty WHERE source_table = 'messages'").get() as { n: number };
    expect(scope.n).toBe(3);
  });

  it("C-FAST-11: parity — a full walk to ROWID k then the fast run stores the same rows as one full walk", async () => {
    const rows = corpus().map((r) => (r.chat === null ? { ...r, chat: 2 } : r));
    // DB A: one full walk.
    await walk(rows);
    const a = storedRows(mockDb!);
    const aAtt = attCalls.map((c) => (c[1] as Array<{ message_guid: string }>).map((x) => x.message_guid)).flat();
    // DB B: a full walk to ROWID 25, then the fast run from 25.
    mockDb!.close();
    mockDb = openTestDb();
    mockDb.exec(SCHEMA_SQL);
    mockDb.prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'google', 'oauth-p2')`).run(USER, "agent@example.com");
    attCalls.length = 0;
    await walk(rows.filter((r) => r.rowid <= 25));
    const bWalkAtt = attCalls.map((c) => (c[1] as Array<{ message_guid: string }>).map((x) => x.message_guid)).flat();
    attCalls.length = 0;
    const { fp } = await fastRun(rows, 25);
    expect(fp.nextMark).toBe(44);
    const bFastAtt = attCalls.map((c) => (c[1] as Array<{ message_guid: string }>).map((x) => x.message_guid)).flat();
    expect(storedRows(mockDb!)).toEqual(a);
    expect([...bWalkAtt, ...bFastAtt].sort()).toEqual([...aAtt].sort());
  });

  // ==========================================================================
  // BACKLOG-4274 PR-C (M9, should-fix 4): the seed of a person's delta walk
  // ==========================================================================
  /** Rows written into the SAME chat.db file (never a new file: the walk's open handle must see them). */
  async function appendRows(rows: FxRow[]): Promise<void> {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const sqlite3 = require("sqlite3");
    const h = await new Promise<{
      run: (sql: string, p: unknown[], cb: (e: Error | null) => void) => void;
      close: (cb: (e: Error | null) => void) => void;
    }>((res, rej) => {
      const d = new sqlite3.Database(chatDb, sqlite3.OPEN_READWRITE, (e: Error | null) => (e ? rej(e) : res(d)));
    });
    const run = (sql: string, p: unknown[]) => new Promise<void>((res, rej) => h.run(sql, p, (e) => (e ? rej(e) : res())));
    for (const r of rows) {
      await run(`INSERT INTO message VALUES (?, ?, ?, NULL, ?, 0, 1, 'iMessage', 0, NULL, NULL)`, [
        r.rowid,
        r.guid,
        r.text,
        (FIXTURE_NOW_SEC - (1000 - r.rowid) * 60) * 1_000_000_000,
      ]);
      await run(`INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, ?)`, [r.rowid]);
    }
    await new Promise<void>((res, rej) => h.close((e) => (e ? rej(e) : res())));
  }

  /** 300 texts arrive while the walk runs: right after its first message SELECT returned. */
  function arriveDuringWalk(rows: FxRow[]): jest.SpyInstance {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const sql = require("../db/macosMessageWindowSql") as typeof import("../db/macosMessageWindowSql");
    const realBatch = sql.selectMessageBatch;
    let arrived = false;
    return jest.spyOn(sql, "selectMessageBatch").mockImplementation(async (...a: Parameters<typeof realBatch>) => {
      const batch = await realBatch(...a);
      if (!arrived) {
        arrived = true;
        await appendRows(rows);
      }
      return batch;
    });
  }

  it("C-ADOPT-SEED (service): `readSeed` reads MAX(ROWID) BEFORE the walk; 300 texts arriving during the walk are above the seed, and the fast page from the seed stores them", async () => {
    await writeFixtureChatDb(chatDb, range(1, 10));
    const spy = arriveDuringWalk(range(11, 310));
    let r: Awaited<ReturnType<typeof macOSMessagesImportService.importMessages>>;
    try {
      r = await macOSMessagesImportService.importMessages(USER, undefined, allTime(), { readSeed: true });
    } finally {
      spy.mockRestore();
    }
    expect(r.success).toBe(true);
    expect(r.messagesImported).toBe(10); // the walk counted its window first: the late rows are not in it
    expect(r.seedMaxRowId).toBe(10);
    const { fp } = await fastRun(null, r.seedMaxRowId!);
    expect(fp.nextMark).toBe(310);
    expect(guidsOf(mockDb!)).toEqual(gr(1, 310));
  });

  it("Keepr Cloud off (no `readSeed`, not background): no MAX(ROWID) read, no seed", async () => {
    await writeFixtureChatDb(chatDb, range(1, 10));
    const r = await macOSMessagesImportService.importMessages(USER, undefined, allTime());
    expect(r.success).toBe(true);
    expect(r.seedMaxRowId).toBeUndefined();
  });

  it("a Force re-import (reprocess) never reads the seed, even when asked (asserted on the bundled driver: CI)", async () => {
    await writeFixtureChatDb(chatDb, range(1, 10));
    const r = await macOSMessagesImportService.importMessages(
      USER,
      undefined,
      testImportPlan({ mode: "reprocess", storedFilters: { lookbackMonths: null, maxMessages: null } }),
      { readSeed: true },
    );
    if (currentEngine() !== "better-sqlite3") {
      // The force path's staging needs `pluck`, which node:sqlite lacks; the run fails before any seed read.
      expect(r.error).toMatch(/pluck/);
      return;
    }
    expect(r.success).toBe(true);
    expect(r.seedMaxRowId).toBeUndefined();
  });
});
