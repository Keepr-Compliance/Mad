/**
 * @jest-environment node
 */
/**
 * BACKLOG-4274 P3 (PR-B) — `messages:import-macos` waits for a background check.
 *
 * Harness copied from messageImport.stoppedRun-4274.test.ts (real `users_local`, mocked
 * importer). The import lock and `interactiveWait` are REAL; the background run is
 * `lock.runBackground(...)`, the call the scheduler makes.
 *
 * The mocked importer's refusal is transcribed from the producer: the concurrent-import
 * refusal in macOSMessagesImportService.ts (`error: "Import already in progress"`,
 * `alreadyInProgress: true`, and since this PR `heldByBackground: true` while a background
 * run owns the flag). It refuses while the test's "service flag" is held, which the
 * background run holds until it ends — or until the service's hung-run reset, which the
 * test switches on to stand for M3's stamp + 60 s grace (the reset itself is pinned at
 * service level in macOSMessagesFastPath-4274: C-STAMP).
 *
 * Fixture values are documentation-only (`example.com`).
 */

import { readFileSync } from "fs";
import path from "path";
import type { IpcMainInvokeEvent } from "electron";
import { openTestDb, type TestDb } from "../../services/__tests__/helpers/syncSqliteDriver";

let db: TestDb;

const mockIpcHandle = jest.fn();
const mockIpcOn = jest.fn();
jest.mock("electron", () => ({
  ipcMain: {
    handle: (...args: unknown[]) => mockIpcHandle(...args),
    on: (...args: unknown[]) => mockIpcOn(...args),
  },
  BrowserWindow: jest.fn(),
  app: { isPackaged: false },
}));

jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureException: jest.fn(),
}));

jest.mock("../../services/logService", () => {
  const m = {
    info: jest.fn().mockResolvedValue(undefined),
    debug: jest.fn().mockResolvedValue(undefined),
    warn: jest.fn().mockResolvedValue(undefined),
    error: jest.fn().mockResolvedValue(undefined),
  };
  return { __esModule: true, default: m, logService: m };
});

jest.mock("../../services/databaseService", () => ({
  __esModule: true,
  default: {
    getUserById: async (id: string) =>
      (db.prepare("SELECT id FROM users_local WHERE id = ?").get(id) as { id: string } | undefined) ?? null,
    getRawDatabase: () => db,
  },
}));

const mockImportMessages = jest.fn();
const mockRequestCancellation = jest.fn();
jest.mock("../../services/macOSMessagesImportService", () => ({
  __esModule: true,
  default: {
    importMessages: (...a: unknown[]) => mockImportMessages(...a),
    requestCancellation: (...a: unknown[]) => mockRequestCancellation(...a),
  },
}));

jest.mock("../../services/messageRecencyRefresh", () => ({
  refreshMessageRecencyAfterImport: jest.fn(async () => ({ contacts: 0, phones: 0, external: 0 })),
}));

jest.mock("../../services/autoLinkService", () => ({
  autoLinkNewMessagesForUser: jest.fn().mockResolvedValue(undefined),
  expandAttachedThreadsForUser: jest.fn().mockResolvedValue(undefined),
}));

jest.mock("../../services/importPlanInputs", () => ({
  resolveImportPlanForUser: jest.fn(async (o: { mode: string }) => ({ mode: o.mode, protectedSpans: [], overrides: [] })),
  loadStoredImportFilters: jest.fn().mockResolvedValue({}),
}));

jest.mock("../../services/macImportMarker", () => ({ recordMacImportRun: jest.fn() }));

import { registerMessageImportHandlers, BUSY_TEXTS_MESSAGE } from "../messageImportHandlers";
import { ImportLock, INTERACTIVE_WAIT_MS, installImportLock } from "../../services/backgroundSync/importLock";
import { resetInteractiveWaitForTests } from "../../services/backgroundSync/interactiveWait";
import { emitSessionChanged, resetSessionListenersForTests } from "../../services/authEvents";
import { MESSAGES_IMPORT_CANCEL_CHANNEL } from "../../types/ipc/messageChannels";
import { resolveImportPlanForUser } from "../../services/importPlanInputs";

const USER = "3f2a1c60-0000-4000-8000-000000004274";  // pii-allow-uuid: invented, not from any live row
const SCHEMA_PATH = path.join(__dirname, "../../database/schema.sql");

type Handler = (event: IpcMainInvokeEvent, ...args: never[]) => Promise<unknown>;
const registered = new Map<string, Handler>();
let cancelListener: () => void = () => undefined;
const EVENT = {} as IpcMainInvokeEvent;

interface ImportResult {
  success: boolean;
  messagesImported: number;
  error?: string;
  cancelled?: boolean;
  rolledBack?: boolean;
  alreadyInProgress?: boolean;
  heldByBackground?: boolean;
  busyBackground?: boolean;
}

const importClick = (userId = USER, forceReimport?: boolean) =>
  (registered.get("messages:import-macos") as (e: IpcMainInvokeEvent, u: string, f?: boolean) => Promise<ImportResult>)(
    EVENT,
    userId,
    forceReimport,
  );

const SUCCESS = {
  success: true,
  messagesImported: 3,
  messagesSkipped: 0,
  attachmentsImported: 0,
  attachmentsUpdated: 0,
  attachmentsSkipped: 0,
  duration: 1,
};
/** Transcribed from macOSMessagesImportService.ts, the concurrent-import refusal (background owner). */
const REFUSED_BY_BACKGROUND = {
  success: false,
  messagesImported: 0,
  messagesSkipped: 0,
  attachmentsImported: 0,
  attachmentsUpdated: 0,
  attachmentsSkipped: 0,
  duration: 0,
  error: "Import already in progress",
  alreadyInProgress: true,
  heldByBackground: true,
};

let lock: ImportLock;
/** The texts service flag, as the background run holds it. */
let serviceFlagHeld = false;
/** M3 + grace has passed: the service resets the hung background flag for the next click. */
let hungResetAvailable = false;

function holdBackground(kind: "fast" | "full" | "email" = "full") {
  let end!: () => void;
  const ended = new Promise<void>((r) => (end = r));
  let signal: AbortSignal | null = null;
  serviceFlagHeld = true;
  const run = lock.runBackground(kind, async (s) => {
    signal = s;
    await ended;
    serviceFlagHeld = false;
  });
  return { end: () => end(), run, signal: () => signal! };
}

beforeAll(() => {
  registerMessageImportHandlers();
  for (const [channel, handler] of mockIpcHandle.mock.calls as Array<[string, Handler]>) registered.set(channel, handler);
  for (const [channel, fn] of mockIpcOn.mock.calls as Array<[string, () => void]>) {
    if (channel === MESSAGES_IMPORT_CANCEL_CHANNEL) cancelListener = fn;
  }
});

beforeEach(() => {
  jest.useFakeTimers({ doNotFake: ["nextTick", "setImmediate"] });
  mockImportMessages.mockReset();
  mockRequestCancellation.mockReset();
  serviceFlagHeld = false;
  hungResetAvailable = false;
  mockImportMessages.mockImplementation(async () => {
    if (serviceFlagHeld && !hungResetAvailable) return { ...REFUSED_BY_BACKGROUND };
    return { ...SUCCESS };
  });
  resetInteractiveWaitForTests();
  resetSessionListenersForTests();
  db = openTestDb();
  db.exec(readFileSync(SCHEMA_PATH, "utf8"));
  db.prepare("INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'google', 'oauth-p3')").run(
    USER,
    "agent@example.com",
  );
  lock = new ImportLock({
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    log: { warn: () => undefined },
  });
  installImportLock(lock);
});

afterEach(() => {
  installImportLock(null);
  db.close();
  jest.useRealTimers();
});

/** Let the handler's awaits (user lookup, plan) run without moving the clock. */
const settle = () => jest.advanceTimersByTimeAsync(0);

describe("messages:import-macos waits for a background check (BACKLOG-4274 P3)", () => {
  it("C-LOCK-1 (texts): a held full run is aborted; the import starts only after it ended, with the lease; lock idle after", async () => {
    const bg = holdBackground("full");
    const click = importClick();
    await settle();
    expect(bg.signal().aborted).toBe(true);
    expect(mockImportMessages).not.toHaveBeenCalled();
    bg.end();
    const r = await click;
    expect(r.success).toBe(true);
    expect(r.messagesImported).toBe(3);
    expect(mockImportMessages).toHaveBeenCalledTimes(1);
    expect(lock.isBusy()).toBe(false);
  });

  it("MF2 (texts): while the import is pending the lock is busy and a background run is refused 'interactive_held'; free after", async () => {
    let finish!: () => void;
    mockImportMessages.mockImplementationOnce(
      () => new Promise((res) => (finish = () => res({ ...SUCCESS }))),
    );
    const click = importClick();
    await settle();
    expect(mockImportMessages).toHaveBeenCalledTimes(1);
    expect(lock.isBusy()).toBe(true);
    const tick = jest.fn(async () => 1);
    expect(await lock.runBackground("fast", tick)).toEqual({ ran: false, reason: "interactive_held" });
    expect(tick).not.toHaveBeenCalled();
    finish();
    expect((await click).success).toBe(true);
    expect(lock.isBusy()).toBe(false);
    expect(await lock.runBackground("fast", tick)).toEqual({ ran: true, value: 1 });
  });

  it("SF1: the plan is built AFTER the wait — preferences changed during the wait reach the import", async () => {
    let lookbackMonths = 12;
    (resolveImportPlanForUser as jest.Mock).mockImplementationOnce(async (o: { mode: string }) => ({
      mode: o.mode,
      protectedSpans: [],
      overrides: [],
      lookbackMonths,
    }));
    const bg = holdBackground("full");
    const click = importClick();
    await settle();
    expect(bg.signal().aborted).toBe(true);
    lookbackMonths = 6; // the person changes the window while the click waits
    bg.end();
    expect((await click).success).toBe(true);
    expect(mockImportMessages).toHaveBeenCalledTimes(1);
    expect(mockImportMessages.mock.calls[0][2]).toMatchObject({ lookbackMonths: 6 });
  });

  it("SF1: a plan that throws after the wait releases the lease (a background run can start at once)", async () => {
    (resolveImportPlanForUser as jest.Mock).mockRejectedValueOnce(new Error("plan failed"));
    await expect(importClick()).rejects.toThrow("plan failed");
    expect(mockImportMessages).not.toHaveBeenCalled();
    expect(lock.isBusy()).toBe(false);
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: true, value: 1 });
  });

  it("C-LOCK-1 (texts) O2: a FAST run is aborted too and waited for", async () => {
    const bg = holdBackground("fast");
    const click = importClick();
    await settle();
    expect(bg.signal().aborted).toBe(true);
    bg.end();
    expect((await click).success).toBe(true);
  });

  it("C-LOCK-3b / M4: a run that never stops → at 65 s the importer is called WITHOUT a lease; the service's reset lets it import", async () => {
    holdBackground("full");
    hungResetAvailable = true; // M3 stamp at the abort + 60 s grace: the service resets the hung flag
    const click = importClick();
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS - 1);
    expect(mockImportMessages).not.toHaveBeenCalled();
    await jest.advanceTimersByTimeAsync(1);
    const r = await click;
    expect(mockImportMessages).toHaveBeenCalledTimes(1);
    expect(r.success).toBe(true);
    expect(r.busyBackground).toBeUndefined();
    // no lease was taken on the timeout path: only the hung background run holds the lock
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "background_busy" });
  });

  it("M4: timeout and the service still refuses (background owner) → typed busy with S1; never alreadyInProgress", async () => {
    holdBackground("full");
    const click = importClick();
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    const r = await click;
    expect(mockImportMessages).toHaveBeenCalledTimes(1);
    expect(r.success).toBe(false);
    expect(r.busyBackground).toBe(true);
    expect(r.alreadyInProgress).toBeUndefined();
    expect(r.heldByBackground).toBeUndefined();
    expect(r.error).toBe(BUSY_TEXTS_MESSAGE);
    expect(BUSY_TEXTS_MESSAGE).toBe("Keepr is checking your texts in the background. Try again in a minute.");
  });

  it("M1 at the handler: a click 70 s after the first timed-out click reaches the service in under 1 s", async () => {
    holdBackground("full");
    const first = importClick();
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    await first;
    await jest.advanceTimersByTimeAsync(70_000 - INTERACTIVE_WAIT_MS);
    hungResetAvailable = true;
    const t = Date.now();
    const second = importClick();
    await settle();
    const r = await second;
    expect(Date.now() - t).toBeLessThan(1_000);
    expect(r.success).toBe(true);
    expect(mockImportMessages).toHaveBeenCalledTimes(2);
  });

  it("a refusal after an OK wait (an interactive run holds the service) stays today's coalesce, not busy", async () => {
    mockImportMessages.mockResolvedValueOnce({
      ...REFUSED_BY_BACKGROUND,
      heldByBackground: undefined,
      error: "Force reimport in progress",
    });
    const r = await importClick();
    expect(r.alreadyInProgress).toBe(true);
    expect(r.busyBackground).toBeUndefined();
  });

  it("timeout, but the service is held by an INTERACTIVE run (a person's import after a hung-run reset) → today's coalesce, not busy", async () => {
    holdBackground("full");
    // Transcribed refusal with an interactive owner: no heldByBackground.
    mockImportMessages.mockResolvedValueOnce({ ...REFUSED_BY_BACKGROUND, heldByBackground: undefined });
    const click = importClick();
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    const r = await click;
    expect(r.alreadyInProgress).toBe(true);
    expect(r.busyBackground).toBeUndefined();
  });

  it("C-CANCEL-1 + M10 + M11: Cancel during the wait → cancelled, importer never called, the late lease released, nothing armed", async () => {
    const bg = holdBackground("full");
    const click = importClick();
    await settle();
    cancelListener();
    const r = await click;
    expect(r.cancelled).toBe(true);
    expect(r.success).toBe(false);
    expect(mockRequestCancellation).toHaveBeenCalledTimes(1);
    expect(mockRequestCancellation).toHaveBeenCalledWith({ armIfIdle: false });
    bg.end();
    await bg.run;
    await settle();
    expect(mockImportMessages).not.toHaveBeenCalled();
    expect(lock.isBusy()).toBe(false);
  });

  it("a plain Import cancelled during the wait is NOT reported as a rolled-back re-import; a Force re-import is", async () => {
    const bg = holdBackground("full");
    const plain = importClick();
    await settle();
    cancelListener();
    const rp = await plain;
    expect(rp.cancelled).toBe(true);
    expect(rp.rolledBack).toBeUndefined();
    const force = importClick(USER, true);
    await settle();
    cancelListener();
    const rf = await force;
    expect(rf.cancelled).toBe(true);
    expect(rf.rolledBack).toBe(true);
    bg.end();
    await bg.run;
  });

  it("M11 pin: Cancel with no waiter is unchanged — the service is asked to cancel with its default (arming) behaviour", () => {
    cancelListener();
    expect(mockRequestCancellation).toHaveBeenCalledTimes(1);
    expect(mockRequestCancellation).toHaveBeenCalledWith(undefined);
  });

  it("should-fix 5: a sign-out during the wait cancels the click; nothing is imported", async () => {
    const bg = holdBackground("full");
    const click = importClick();
    await settle();
    emitSessionChanged({ kind: "cleared", userId: null });
    const r = await click;
    expect(r.cancelled).toBe(true);
    bg.end();
    await bg.run;
    await settle();
    expect(mockImportMessages).not.toHaveBeenCalled();
    expect(lock.isBusy()).toBe(false);
  });

  it("wrong build: a click for a user not in this database aborts nothing (the wait comes after the user check)", async () => {
    const bg = holdBackground("full");
    const r = await importClick("not-a-local-user");
    expect(r.success).toBe(false);
    expect(bg.signal().aborted).toBe(false);
    expect(mockImportMessages).not.toHaveBeenCalled();
    bg.end();
  });

  it("wrong build: a second click does not jump the first — neither imports before the held run ends; the first calls the importer first", async () => {
    const bg = holdBackground("full");
    const calls: string[] = [];
    mockImportMessages.mockImplementation(async () => {
      calls.push(`call${calls.length + 1}`);
      return serviceFlagHeld ? { ...REFUSED_BY_BACKGROUND } : { ...SUCCESS };
    });
    const a = importClick();
    await jest.advanceTimersByTimeAsync(5_000);
    const b = importClick();
    await jest.advanceTimersByTimeAsync(5_000);
    expect(calls).toEqual([]);
    bg.end();
    const [ra, rb] = await Promise.all([a, b]);
    expect(calls).toEqual(["call1", "call2"]);
    expect(ra.success).toBe(true);
    expect(rb.success).toBe(true);
    expect(lock.isBusy()).toBe(false);
  });

  it("C-OFF-P3 (Keepr Cloud off: no background run held) → the importer is called at once with the same result; no abort, no wait", async () => {
    const r = await importClick();
    expect(mockImportMessages).toHaveBeenCalledTimes(1);
    expect(r).toEqual(SUCCESS);
    expect(lock.isBusy()).toBe(false);
  });

  it("no lock installed (cloud sync not installed this launch) → as today", async () => {
    installImportLock(null);
    const r = await importClick();
    expect(r).toEqual(SUCCESS);
  });
});
