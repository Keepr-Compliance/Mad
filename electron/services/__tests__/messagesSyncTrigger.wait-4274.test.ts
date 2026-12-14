/**
 * @jest-environment node
 *
 * BACKLOG-4274 P3 (PR-B) — the deal trigger waits for a background check.
 *
 * `runEnsure` takes the lease AFTER `emitBackgroundImportStarted` (the queue item and its
 * Cancel exist during the wait), only when an import will run. After the wait it re-checks
 * the preferences change counter and builds the plan from that state (review MF-7a). A
 * cancelled wait never reaches the importer; a timed-out wait calls it without a lease (M4);
 * the service's refusal while a background check holds it is `skipped: "busy"` (MF-7c).
 *
 * Harness copied from messagesSyncTrigger.source-4274.test.ts (same mocks, same transcribed
 * stand-ins). REAL here: the import lock, `interactiveWait`, `textsImportPrefs`. The
 * background run is `lock.runBackground(...)`, the scheduler's call.
 *
 * Stand-ins transcribed from the producers:
 * - the service refusal: macOSMessagesImportService.ts, the concurrent-import refusal
 *   (`error: "Import already in progress"`, `alreadyInProgress: true`, `heldByBackground: true`).
 * - a Settings preferences write during the wait: preferenceHandlers.ts (preferences:save) —
 *   `handOffTextsImportPrefs({ ..., origin: "write" })`, then `noteTextsImportChange()` in its finally.
 * - the cancel: the texts cancel channel calls `cancelInteractiveWaiters("texts")` first
 *   (messageImportHandlers.ts; pinned by interactiveWait.texts-4274).
 */
import fs from "fs";
import os from "os";
import path from "path";

const REAL_HOME = process.env.HOME;
const FIXTURE_HOME = fs.mkdtempSync(path.join(os.tmpdir(), "p3b-wait-home-"));
process.env.HOME = FIXTURE_HOME;

jest.mock("@sentry/electron/main", () => ({ captureException: jest.fn(), addBreadcrumb: jest.fn() }));
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../macOSMessagesImportService", () => ({
  __esModule: true,
  default: { importMessages: jest.fn() },
}));
jest.mock("../messagesBackgroundImportSignal", () => ({
  emitBackgroundImportStarted: jest.fn(),
  emitBackgroundImportFinished: jest.fn(),
}));
jest.mock("../macImportMarker", () => ({
  recordMacImportRun: jest.fn(),
  readMacLastImportISO: jest.fn(),
}));
jest.mock("../autoLinkService", () => ({
  expandAttachedThreadsForUser: jest.fn().mockResolvedValue({}),
  autoLinkNewMessagesForUser: jest.fn().mockResolvedValue(undefined),
}));
jest.mock("../auditCoverageService", () => {
  const actual = jest.requireActual<typeof import("../auditCoverageService")>("../auditCoverageService");
  return { __esModule: true, ...actual, getMessagesFloorISO: jest.fn(), isMessagesImporterAvailable: jest.fn() };
});
jest.mock("../db/messageImportStateService", () => ({
  recordImport: jest.fn(),
  recordExpansionRun: jest.fn(),
  getDeepestImportStart: jest.fn(),
}));
jest.mock("../importPlanInputs", () => ({
  resolveImportPlanFromFilters: jest.fn(),
  resolveImportPlanForUser: jest.fn(),
  readNonRejectedTransactions: jest.fn(),
}));
jest.mock("../supabaseService", () => ({ __esModule: true, default: { getPreferences: jest.fn() } }));
jest.mock("../preferencesMirror", () => ({ __esModule: true, readPreferencesCopy: jest.fn() }));

import macOSMessagesImportService from "../macOSMessagesImportService";
import { emitBackgroundImportStarted, emitBackgroundImportFinished } from "../messagesBackgroundImportSignal";
import { readMacLastImportISO, recordMacImportRun } from "../macImportMarker";
import { autoLinkNewMessagesForUser } from "../autoLinkService";
import { getMessagesFloorISO, isMessagesImporterAvailable } from "../auditCoverageService";
import { getDeepestImportStart } from "../db/messageImportStateService";
import { readNonRejectedTransactions, resolveImportPlanFromFilters } from "../importPlanInputs";
import supabaseService from "../supabaseService";
import { readPreferencesCopy } from "../preferencesMirror";
import {
  handOffTextsImportPrefs,
  noteTextsImportChange,
  resetTextsImportPrefsForTests,
} from "../backgroundSync/textsImportPrefs";
import { ImportLock, INTERACTIVE_WAIT_MS, installImportLock } from "../backgroundSync/importLock";
import { cancelInteractiveWaiters, resetInteractiveWaitForTests } from "../backgroundSync/interactiveWait";
import { emitSessionChanged, resetSessionListenersForTests } from "../authEvents";
import {
  ensureTransactionMessagesSynced,
  __resetMessagesSyncStateForTests,
  type MessagesSyncReason,
} from "../messagesSyncTrigger";

const USER = "user-4274-p3b";
const FLOOR = "2026-01-01T00:00:00.000Z";
const GAP_START = "2025-06-01T00:00:00.000Z";
const COVERED_START = "2026-06-01T00:00:00.000Z";
const FILTERS = { lookbackMonths: 24, maxMessages: 50000, skipAttachments: true };
const NEW_FILTERS = { lookbackMonths: 6, maxMessages: 1000, skipAttachments: false };

const importMessages = macOSMessagesImportService.importMessages as jest.Mock;
const getPreferences = supabaseService.getPreferences as jest.Mock;
const planFromFilters = resolveImportPlanFromFilters as jest.Mock;
const started = emitBackgroundImportStarted as jest.Mock;
const finished = emitBackgroundImportFinished as jest.Mock;

const bag = (source?: string, filters: object | null = FILTERS) => ({
  ...(source !== undefined ? { messages: { source } } : {}),
  ...(filters ? { messageImport: { filters } } : {}),
});

const SUCCESS = { success: true, messagesImported: 2 };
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
let serviceFlagHeld = false;
let hungResetAvailable = false;

function holdBackground(kind: "fast" | "full" | "email" = "full") {
  let end!: () => void;
  const ended = new Promise<void>((r) => (end = r));
  let signal: AbortSignal | null = null;
  serviceFlagHeld = true;
  const runP = lock.runBackground(kind, async (s) => {
    signal = s;
    await ended;
    serviceFlagHeld = false;
  });
  return { end: () => end(), run: runP, signal: () => signal! };
}

function run(reason: MessagesSyncReason, proposedStartISO: string | null = GAP_START) {
  return ensureTransactionMessagesSynced({ userId: USER, reason, proposedStartISO });
}

const settle = () => jest.advanceTimersByTimeAsync(0);

beforeAll(() => {
  expect(process.env.HOME).toBe(FIXTURE_HOME);
  expect(FIXTURE_HOME).not.toBe(REAL_HOME);
});

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  jest.spyOn(os, "platform").mockReturnValue("darwin");
  __resetMessagesSyncStateForTests();
  resetTextsImportPrefsForTests();
  resetInteractiveWaitForTests();
  resetSessionListenersForTests();
  serviceFlagHeld = false;
  hungResetAvailable = false;
  importMessages.mockImplementation(async () => {
    if (!process.env.HOME || process.env.HOME === REAL_HOME) throw new Error("refusing: real HOME");
    if (serviceFlagHeld && !hungResetAvailable) return { ...REFUSED_BY_BACKGROUND };
    return { ...SUCCESS };
  });
  (isMessagesImporterAvailable as jest.Mock).mockResolvedValue(true);
  planFromFilters.mockImplementation((o: { storedFilters: unknown }) => ({ mode: "delta", from: o.storedFilters }));
  getPreferences.mockResolvedValue(bag("macos-native"));
  (readPreferencesCopy as jest.Mock).mockResolvedValue(null);
  (readMacLastImportISO as jest.Mock).mockReturnValue(null);
  (getMessagesFloorISO as jest.Mock).mockReturnValue(FLOOR);
  (getDeepestImportStart as jest.Mock).mockReturnValue(null);
  (readNonRejectedTransactions as jest.Mock).mockReturnValue([]);
  lock = new ImportLock({
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    log: { warn: () => undefined },
  });
  installImportLock(lock);
});
afterEach(() => {
  installImportLock(null);
  jest.useRealTimers();
  jest.restoreAllMocks();
});
afterAll(() => {
  process.env.HOME = REAL_HOME;
  fs.rmSync(FIXTURE_HOME, { recursive: true, force: true });
});

describe("runEnsure waits for a background check (BACKLOG-4274 P3)", () => {
  it("C-LOCK-1 (trigger): the queue item is announced, the held run aborted, the import runs after it ended; lease released before the link", async () => {
    const bg = holdBackground("full");
    let busyAtLink: boolean | null = null;
    (autoLinkNewMessagesForUser as jest.Mock).mockImplementation(async () => {
      busyAtLink = lock.isBusy();
    });
    const p = run("create");
    await settle();
    expect(started).toHaveBeenCalledTimes(1);
    expect(bg.signal().aborted).toBe(true);
    expect(importMessages).not.toHaveBeenCalled();
    expect(finished).not.toHaveBeenCalled();
    bg.end();
    const r = await p;
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(r.importRan).toBe(true);
    expect(r.skipped).toBeUndefined();
    expect(finished).toHaveBeenCalledTimes(1);
    expect(busyAtLink).toBe(false);
    expect(lock.isBusy()).toBe(false);
  });

  it("MF2 (trigger): while the import is pending the lock is busy and a background run is refused 'interactive_held'; free after", async () => {
    let finish!: () => void;
    importMessages.mockImplementationOnce(() => new Promise((res) => (finish = () => res({ ...SUCCESS }))));
    const p = run("create");
    await settle();
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(lock.isBusy()).toBe(true);
    const tick = jest.fn(async () => 1);
    expect(await lock.runBackground("fast", tick)).toEqual({ ran: false, reason: "interactive_held" });
    expect(tick).not.toHaveBeenCalled();
    finish();
    expect((await p).importRan).toBe(true);
    expect(lock.isBusy()).toBe(false);
    expect(await lock.runBackground("fast", tick)).toEqual({ ran: true, value: 1 });
  });

  it("wrong build: no import wanted (covered) → no wait, the held background run is NOT aborted", async () => {
    const bg = holdBackground("full");
    const r = await run("create", COVERED_START);
    expect(r.skipped).toBe("covered");
    expect(bg.signal().aborted).toBe(false);
    expect(started).not.toHaveBeenCalled();
    bg.end();
  });

  it("wrong build: a known other source → no wait, the held background run is NOT aborted", async () => {
    getPreferences.mockResolvedValue(bag("iphone-sync"));
    const bg = holdBackground("full");
    const r = await run("export");
    expect(r.skipped).toBe("not_mac_source");
    expect(bg.signal().aborted).toBe(false);
    bg.end();
  });

  it("M4 (runEnsure 'update'): a run that never stops → at 65 s the importer is called without a lease; after the service's reset it imports", async () => {
    holdBackground("full");
    hungResetAvailable = true;
    const p = run("update");
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS - 1);
    expect(importMessages).not.toHaveBeenCalled();
    await jest.advanceTimersByTimeAsync(1);
    const r = await p;
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(r.importRan).toBe(true);
    expect(r.skipped).toBeUndefined();
    expect(finished).toHaveBeenCalledTimes(1);
  });

  it("C-LEASE-BUSY / MF-7b,c: timeout and the service still refuses → skipped 'busy', finished once, no throw, nothing recorded", async () => {
    holdBackground("full");
    const p = run("update");
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    const r = await p;
    expect(r.skipped).toBe("busy");
    expect(r.importRan).toBe(false);
    expect(r.error).toBeUndefined();
    expect(r.cancelled).toBeUndefined();
    expect(finished).toHaveBeenCalledTimes(1);
    expect(recordMacImportRun).not.toHaveBeenCalled();
  });

  it("a refusal NOT from a background check (an interactive run holds the service) stays 'import_failed'", async () => {
    importMessages.mockResolvedValueOnce({ ...REFUSED_BY_BACKGROUND, heldByBackground: undefined });
    const r = await run("update");
    expect(r.skipped).toBe("import_failed");
  });

  it("C-CANCEL-1 (trigger) + M10 / MF-7b: Cancel during the wait → no importer call, cancelled, NOT 'busy', finished once, lease released", async () => {
    const bg = holdBackground("full");
    const p = run("update");
    await settle();
    expect(cancelInteractiveWaiters("texts")).toBe(1);
    const r = await p;
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.cancelled).toBe(true);
    expect(r.importRan).toBe(false);
    expect(r.skipped).toBeUndefined();
    expect(finished).toHaveBeenCalledTimes(1);
    bg.end();
    await bg.run;
    await settle();
    expect(lock.isBusy()).toBe(false);
  });

  it("should-fix 5: a sign-out during the wait cancels the trigger's import", async () => {
    const bg = holdBackground("full");
    const p = run("create");
    await settle();
    emitSessionChanged({ kind: "cleared", userId: null });
    const r = await p;
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.cancelled).toBe(true);
    bg.end();
  });

  it("C-LEASE-RECHECK (MF-7a, filters): a preferences write during the wait → the import uses the NEW filters", async () => {
    const bg = holdBackground("full");
    const p = run("date-change");
    await settle();
    // preferences:save during the wait (preferenceHandlers.ts): hand-off, then the change note.
    handOffTextsImportPrefs({ userId: USER, bag: bag("macos-native", NEW_FILTERS), origin: "write" });
    noteTextsImportChange();
    bg.end();
    const r = await p;
    expect(r.importRan).toBe(true);
    expect(planFromFilters).toHaveBeenCalledTimes(1);
    expect(planFromFilters.mock.calls[0][0].storedFilters).toEqual(NEW_FILTERS);
    expect(importMessages.mock.calls[0][2]).toEqual({ mode: "delta", from: NEW_FILTERS });
  });

  it("C-LEASE-RECHECK (MF-7a, source): the source changes to iPhone during the wait → no import, not_mac_source, lease released", async () => {
    const bg = holdBackground("full");
    const p = run("export");
    await settle();
    handOffTextsImportPrefs({ userId: USER, bag: bag("iphone-sync"), origin: "write" });
    noteTextsImportChange();
    bg.end();
    const r = await p;
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("not_mac_source");
    expect(finished).toHaveBeenCalledTimes(1);
    expect(lock.isBusy()).toBe(false);
  });

  it("C-LEASE-RECHECK (MF-7a, unreadable): the cache is dropped during the wait (another user's session) → held, no import", async () => {
    const bg = holdBackground("full");
    const p = run("update");
    await settle();
    // A change with no entry for this user left: the cache was cleared (textsImportPrefs dropAllExcept).
    resetTextsImportPrefsForTests();
    noteTextsImportChange();
    bg.end();
    const r = await p;
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("held");
    expect(lock.isBusy()).toBe(false);
  });

  it("no change during the wait → the plan is the one read before the wait (paired positive)", async () => {
    const bg = holdBackground("full");
    const p = run("date-change");
    await settle();
    bg.end();
    await p;
    expect(planFromFilters.mock.calls[0][0].storedFilters).toEqual(FILTERS);
  });

  it("an importer that throws: finished once, lease released, the trigger does not throw", async () => {
    importMessages.mockRejectedValueOnce(new Error("boom"));
    const r = await run("create");
    expect(r.error).toBe("boom");
    expect(finished).toHaveBeenCalledTimes(1);
    expect(lock.isBusy()).toBe(false);
  });

  it("C-OFF-P3 (nothing held): the import runs at once, as before", async () => {
    const r = await run("create");
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(r.importRan).toBe(true);
    expect(lock.isBusy()).toBe(false);
  });
});
