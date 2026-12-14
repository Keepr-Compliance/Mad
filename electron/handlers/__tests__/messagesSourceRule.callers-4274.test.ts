/**
 * @jest-environment node
 *
 * BACKLOG-4274 P3 (PR-A) — every caller of the deal trigger follows the chosen
 * text source. ONE control per caller, each PAIRED (review M6):
 *
 *   caller                         entry point
 *   deal create                    transactions:create-audited   (transactionCrudHandlers.ts:751, fire-and-forget)
 *   audit-date change              transactions:update           (transactionCrudHandlers.ts:566, fire-and-forget)
 *   export (enhanced), awaited     transactions:export-enhanced  (transactionExportHandlers.ts:175)
 *   export (folder), awaited       transactions:export-folder    (transactionExportHandlers.ts:328)
 *   Update button                  transactions:ensure-messages-coverage (transactionCrudHandlers.ts:878)
 *
 * For each: a known non-Mac source -> no import, no probe, no read of Messages;
 * a Mac source and an unset source -> the import runs as before; a value this
 * build does not know -> runs (BACKLOG-3749); unreadable preferences -> hold.
 * The export always completes, including offline with nothing readable.
 *
 * Real: the IPC handlers, the trigger, its preferences read, the cache and the
 * source rule. Mocked: the importer, the probe, the cloud read, the local copy,
 * and the deal/export services around the trigger. The fire-and-forget callers
 * are awaited through their own completion event
 * (`transactions:messages-sync-complete`), never a fixed microtask drain.
 *
 * Stand-ins: see messagesSyncTrigger.source-4274.test.ts (cloud bag shape, the
 * dead-network error, the local copy shape), transcribed from their producers.
 */
import { randomUUID } from "crypto";
import fs from "fs";
import os from "os";
import path from "path";

// HARD PRIVACY RULE: HOME is a fixture directory; the importer stand-in refuses the real one.
const REAL_HOME = process.env.HOME;
const FIXTURE_HOME = fs.mkdtempSync(path.join(os.tmpdir(), "p3a-callers-home-"));
process.env.HOME = FIXTURE_HOME;

const handlers = new Map<string, (...args: unknown[]) => Promise<unknown>>();
jest.mock("electron", () => ({
  ipcMain: {
    handle: jest.fn((channel: string, fn: (...args: unknown[]) => Promise<unknown>) => {
      handlers.set(channel, fn);
    }),
    on: jest.fn(),
  },
  BrowserWindow: class {},
  app: { getPath: jest.fn(() => "/tmp"), getVersion: jest.fn(() => "0.0.0-test") },
}));
jest.mock("@sentry/electron/main", () => ({
  captureException: jest.fn(),
  addBreadcrumb: jest.fn(),
  setUser: jest.fn(),
  flush: jest.fn().mockResolvedValue(true),
}));
jest.mock("../../services/logService", () => {
  const m = { info: jest.fn(), debug: jest.fn(), warn: jest.fn(), error: jest.fn() };
  return { __esModule: true, default: m, logService: m };
});

// Renderer events: the sync-complete event is how a fire-and-forget caller is awaited.
const mockSent: Array<[string, unknown]> = [];
jest.mock("../../windowRegistry", () => ({
  sendToMainWindow: (channel: string, payload: unknown) => {
    mockSent.push([channel, payload]);
  },
}));

// --- around the deal handlers ------------------------------------------------
jest.mock("../../services/transactionService", () => ({
  __esModule: true,
  default: {
    getTransactionDetails: jest.fn(),
    createAuditedTransaction: jest.fn(),
    updateTransaction: jest.fn(),
  },
  getEarliestCommunicationDate: jest.fn(),
}));
jest.mock("../../services/auditService", () => ({
  __esModule: true,
  default: { log: jest.fn().mockResolvedValue(undefined), recordInTransaction: jest.fn(), recordFailure: jest.fn() },
  AuditNotRecordedError: class AuditNotRecordedError extends Error {},
}));
jest.mock("../../services/db/core/dbConnection", () => ({
  dbGet: jest.fn(() => undefined),
  dbAll: jest.fn(() => []),
  dbRun: jest.fn(),
  dbTransaction: <T,>(fn: () => T): T => fn(),
}));
jest.mock("../../services/emailSyncService", () => ({ __esModule: true, default: {} }));
jest.mock("../../services/databaseService", () => ({
  __esModule: true,
  default: { updateTransactionSync: jest.fn() },
}));
jest.mock("../../services/transactionSyncTrigger", () => ({
  triggerTransactionSyncInBackground: jest.fn(),
  isAutoSyncInFlight: jest.fn(() => false),
  ensureTransactionEmailsSynced: jest.fn().mockResolvedValue(undefined),
}));
jest.mock("../../services/reviewStateService", () => ({
  syncReviewQueueForTransaction: jest.fn().mockResolvedValue({ added: 0, linked: 0, outstanding: 0 }),
}));

// --- around the export handlers ----------------------------------------------
jest.mock("../../services/submissionService", () => ({ __esModule: true, default: {} }));
jest.mock("../../services/submissionSyncService", () => ({ __esModule: true, default: { stopAllSync: jest.fn() } }));
const mockPrepare = jest.fn();
jest.mock("../../services/transactionCommunicationSet", () => ({
  prepareTransactionCommunications: (...a: unknown[]) => mockPrepare(...a),
}));
jest.mock("../../services/enhancedExportService", () => ({
  __esModule: true,
  default: { exportTransaction: jest.fn().mockResolvedValue("/tmp/p3a-export.pdf") },
}));
jest.mock("../../services/folderExportService", () => ({
  __esModule: true,
  default: { exportTransactionToFolder: jest.fn().mockResolvedValue("/tmp/p3a-export-folder") },
}));
jest.mock("../../services/exportCompletion", () => ({
  completeExport: jest.fn().mockResolvedValue({ recorded: true }),
  EXPORT_NOT_RECORDED_MESSAGE: "not recorded",
}));

// --- the trigger's collaborators (the trigger itself is REAL) -----------------
jest.mock("../../services/macOSMessagesImportService", () => ({
  __esModule: true,
  default: { importMessages: jest.fn() },
}));
jest.mock("../../services/messagesBackgroundImportSignal", () => ({
  emitBackgroundImportStarted: jest.fn(),
  emitBackgroundImportFinished: jest.fn(),
}));
jest.mock("../../services/macImportMarker", () => ({ recordMacImportRun: jest.fn(), readMacLastImportISO: jest.fn(() => null) }));
jest.mock("../../services/autoLinkService", () => ({
  expandAttachedThreadsForUser: jest.fn().mockResolvedValue({}),
  autoLinkNewMessagesForUser: jest.fn().mockResolvedValue(undefined),
}));
jest.mock("../../services/auditCoverageService", () => ({
  getMessagesFloorISO: jest.fn(),
  isMessagesImporterAvailable: jest.fn(),
  COVERAGE_TOLERANCE_MS: 24 * 60 * 60 * 1000,
  getAuditCoverage: jest.fn(),
  checkExportCompleteness: jest.fn(),
}));
jest.mock("../../services/db/messageImportStateService", () => ({
  recordImport: jest.fn(),
  recordExpansionRun: jest.fn(),
  getDeepestImportStart: jest.fn(() => null),
}));
jest.mock("../../services/importPlanInputs", () => ({
  resolveImportPlanFromFilters: jest.fn(() => ({ mode: "delta" })),
  readNonRejectedTransactions: jest.fn(),
}));
jest.mock("../../services/supabaseService", () => ({ __esModule: true, default: { getPreferences: jest.fn() } }));
jest.mock("../../services/preferencesMirror", () => ({ __esModule: true, readPreferencesCopy: jest.fn() }));

import transactionService from "../../services/transactionService";
import macOSMessagesImportService from "../../services/macOSMessagesImportService";
import { getMessagesFloorISO, isMessagesImporterAvailable } from "../../services/auditCoverageService";
import { readNonRejectedTransactions } from "../../services/importPlanInputs";
import supabaseService from "../../services/supabaseService";
import { readPreferencesCopy } from "../../services/preferencesMirror";
import enhancedExportService from "../../services/enhancedExportService";
import folderExportService from "../../services/folderExportService";
import { resetTextsImportPrefsForTests } from "../../services/backgroundSync/textsImportPrefs";
import { __resetMessagesSyncStateForTests } from "../../services/messagesSyncTrigger";
import { registerTransactionCrudHandlers, UPDATE_HELD_MESSAGE, UPDATE_BUSY_MESSAGE } from "../transactionCrudHandlers";
import { ImportLock, INTERACTIVE_WAIT_MS, installImportLock } from "../../services/backgroundSync/importLock";
import { registerTransactionExportHandlers } from "../transactionExportHandlers";

const USER = randomUUID();
const TXN = randomUUID();
const FLOOR = "2026-01-01T00:00:00.000Z";
/** Before the floor: every caller wants an import. */
const GAP_START = "2025-06-01T00:00:00.000Z";

const importMessages = macOSMessagesImportService.importMessages as jest.Mock;
const probe = isMessagesImporterAvailable as jest.Mock;
const getPreferences = supabaseService.getPreferences as jest.Mock;
const readCopy = readPreferencesCopy as jest.Mock;

const deadNetwork = () =>
  Object.assign(new Error("TypeError: fetch failed"), { details: "", hint: "", code: "" });

const DEAL = {
  id: TXN,
  user_id: USER,
  property_address: "1 Fixture Way",
  started_at: GAP_START,
  created_at: "2025-05-01T00:00:00.000Z",
  closed_at: "2026-10-01T00:00:00.000Z",
  communications: [],
};

function handler(channel: string) {
  const h = handlers.get(channel);
  if (!h) throw new Error(`not registered: ${channel}`);
  return h;
}

/** Resolves when the fire-and-forget trigger reports its end to the renderer. */
async function syncComplete(): Promise<void> {
  for (let i = 0; i < 200; i++) {
    if (mockSent.some(([c]) => c === "transactions:messages-sync-complete")) return;
    await new Promise((r) => setImmediate(r));
  }
  throw new Error("the messages sync never completed");
}

type Caller = {
  name: string;
  run: () => Promise<{ reply: Record<string, unknown> }>;
};

const CALLERS: Caller[] = [
  {
    name: "deal create",
    run: async () => {
      const reply = (await handler("transactions:create-audited")({}, USER, {
        property_address: "1 Fixture Way",
        started_at: GAP_START,
      })) as Record<string, unknown>;
      await syncComplete();
      return { reply };
    },
  },
  {
    name: "audit-date change",
    run: async () => {
      // The stored deal started later; the save moves its start earlier, past the floor.
      (transactionService.getTransactionDetails as jest.Mock).mockResolvedValueOnce({
        ...DEAL,
        started_at: "2026-03-01T00:00:00.000Z",
      });
      const reply = (await handler("transactions:update")({}, TXN, {
        started_at: GAP_START,
      })) as Record<string, unknown>;
      await syncComplete();
      return { reply };
    },
  },
  {
    name: "export (enhanced)",
    run: async () => {
      const reply = (await handler("transactions:export-enhanced")({}, TXN, {
        exportFormat: "pdf",
        contentType: "both",
      })) as Record<string, unknown>;
      return { reply };
    },
  },
  {
    name: "export (folder)",
    run: async () => {
      const reply = (await handler("transactions:export-folder")({}, TXN, {
        contentType: "both",
      })) as Record<string, unknown>;
      return { reply };
    },
  },
  {
    name: "Update button",
    run: async () => {
      const reply = (await handler("transactions:ensure-messages-coverage")(
        {},
        USER,
        GAP_START,
        TXN,
      )) as Record<string, unknown>;
      return { reply };
    },
  },
];

function exportCompleted(name: string): void {
  if (name === "export (enhanced)") expect(enhancedExportService.exportTransaction).toHaveBeenCalledTimes(1);
  if (name === "export (folder)") expect(folderExportService.exportTransactionToFolder).toHaveBeenCalledTimes(1);
}

beforeAll(() => {
  expect(process.env.HOME).toBe(FIXTURE_HOME);
  expect(FIXTURE_HOME).not.toBe(REAL_HOME);
  registerTransactionCrudHandlers();
  registerTransactionExportHandlers({ startSubmissionSync: false });
});
afterAll(() => {
  process.env.HOME = REAL_HOME;
  fs.rmSync(FIXTURE_HOME, { recursive: true, force: true });
});

beforeEach(() => {
  jest.clearAllMocks();
  mockSent.length = 0;
  jest.spyOn(os, "platform").mockReturnValue("darwin");
  __resetMessagesSyncStateForTests();
  resetTextsImportPrefsForTests();
  importMessages.mockImplementation(async () => {
    if (!process.env.HOME || process.env.HOME === REAL_HOME) throw new Error("refusing: real HOME");
    return { success: true, messagesImported: 1 };
  });
  probe.mockResolvedValue(true);
  readCopy.mockResolvedValue(null);
  (getMessagesFloorISO as jest.Mock).mockReturnValue(FLOOR);
  (readNonRejectedTransactions as jest.Mock).mockReturnValue([DEAL]);
  (transactionService.getTransactionDetails as jest.Mock).mockResolvedValue(DEAL);
  (transactionService.createAuditedTransaction as jest.Mock).mockResolvedValue({ id: TXN });
  mockPrepare.mockImplementation(async () => ({
    details: DEAL,
    plan: { communications: [{ id: "c-1" }], hiddenTexts: [], hiddenTextCount: 0, writesAttachmentsToDisk: false },
    decision: { mode: "full" },
  }));
});
afterEach(() => {
  jest.restoreAllMocks();
});

describe.each(CALLERS)("$name", ({ name, run }) => {
  it.each(["iphone-sync", "android-companion", "android-messages-web"])(
    "stored %s -> no import, no probe, no read of Messages",
    async (source) => {
      getPreferences.mockResolvedValue({ messages: { source } });
      const { reply } = await run();
      expect(getPreferences).toHaveBeenCalledTimes(1);
      expect(probe).not.toHaveBeenCalled();
      expect(importMessages).not.toHaveBeenCalled();
      exportCompleted(name);
      if (name === "Update button") {
        expect(reply).toMatchObject({ importRan: false, skipped: "not_mac_source" });
      }
    },
  );

  it.each<[string, unknown]>([
    ["macos-native", { messages: { source: "macos-native" } }],
    ["unset", {}],
    ["a value this build does not know", { messages: { source: "some-future-source" } }],
  ])("stored %s -> the import runs as before (one probe, one import)", async (_label, bag) => {
    getPreferences.mockResolvedValue(bag);
    const { reply } = await run();
    expect(probe).toHaveBeenCalledTimes(1);
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(importMessages.mock.calls[0][0]).toBe(USER);
    exportCompleted(name);
    if (name === "Update button") expect(reply).toMatchObject({ success: true, importRan: true });
  });

  it("unreadable preferences (offline: dead network, no copy, nothing cached) -> hold", async () => {
    getPreferences.mockRejectedValue(deadNetwork());
    const { reply } = await run();
    expect(readCopy).toHaveBeenCalledTimes(1);
    expect(probe).not.toHaveBeenCalled();
    expect(importMessages).not.toHaveBeenCalled();
    // The export ALWAYS completes, with the texts already stored.
    exportCompleted(name);
    if (name.startsWith("export")) expect(reply).toMatchObject({ success: true });
    // M7: the Update reply carries the hold through `error` (placeholder S5).
    if (name === "Update button") {
      expect(reply).toMatchObject({ success: false, importRan: false, skipped: "held", error: UPDATE_HELD_MESSAGE });
    }
  });
});

describe("R7: the Update reply says a stopped import was stopped", () => {
  it("a stopped run -> reply importRan and cancelled (the export gate must not export on it)", async () => {
    getPreferences.mockResolvedValue({ messages: { source: "macos-native" } });
    importMessages.mockResolvedValue({ success: true, cancelled: true, messagesImported: 2 });
    const reply = (await handler("transactions:ensure-messages-coverage")({}, USER, GAP_START, TXN)) as Record<string, unknown>;
    expect(reply).toMatchObject({ success: true, importRan: true, cancelled: true });
  });

  it("paired positive: a completed run -> no cancelled field", async () => {
    getPreferences.mockResolvedValue({ messages: { source: "macos-native" } });
    const reply = (await handler("transactions:ensure-messages-coverage")({}, USER, GAP_START, TXN)) as Record<string, unknown>;
    expect(reply.importRan).toBe(true);
    expect(reply).not.toHaveProperty("cancelled");
  });
});

describe("placeholder", () => {
  it("S5 is a named placeholder, not owner wording", () => {
    expect(UPDATE_HELD_MESSAGE).toBe("Keepr could not read your text settings. Check your internet connection and try again.");
  });
});

describe("M7 (BACKLOG-4274 P3 PR-B): a busy Update reaches the person through `error`", () => {
  afterEach(() => {
    installImportLock(null);
    jest.useRealTimers();
  });

  it("a background check that never stops and a service that still refuses -> the reply carries S3", async () => {
    getPreferences.mockResolvedValue({ messages: { source: "macos-native" } });
    // Transcribed from macOSMessagesImportService.ts, the concurrent-import refusal (background owner).
    importMessages.mockResolvedValue({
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
    });
    jest.useFakeTimers({ doNotFake: ["nextTick", "setImmediate"] });
    const lock = new ImportLock({
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
      log: { warn: () => undefined },
    });
    installImportLock(lock);
    void lock.runBackground("full", () => new Promise<void>(() => undefined));
    const pending = handler("transactions:ensure-messages-coverage")({}, USER, GAP_START, TXN) as Promise<Record<string, unknown>>;
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    const reply = await pending;
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(reply).toMatchObject({ success: false, importRan: false, skipped: "busy", error: UPDATE_BUSY_MESSAGE });
  });

  it("S3 is a named placeholder, not owner wording", () => {
    expect(UPDATE_BUSY_MESSAGE).toBe("A background check is still running. Try again in a minute.");
  });
});
