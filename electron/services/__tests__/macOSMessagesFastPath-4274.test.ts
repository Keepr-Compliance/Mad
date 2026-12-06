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
