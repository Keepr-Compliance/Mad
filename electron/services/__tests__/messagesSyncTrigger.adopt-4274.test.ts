/**
 * @jest-environment node
 *
 * BACKLOG-4274 PR-C (M9) — the deal trigger's completed walk counts as the background check's walk.
 *
 * Harness copied unchanged from messagesSyncTrigger.wait-4274.test.ts (PR-B), whose header follows. The port
 * here is a recording stand-in for the scheduler's `InteractiveWalkPort` (the scheduler's own rules are pinned
 * in launchWalk-4274); it probes the REAL lock at the moment adoption is called.
 *
 * --- PR-B header ---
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
import { readMacLastImportISO } from "../macImportMarker";
import { getMessagesFloorISO, isMessagesImporterAvailable } from "../auditCoverageService";
import { getDeepestImportStart } from "../db/messageImportStateService";
import { readNonRejectedTransactions, resolveImportPlanFromFilters } from "../importPlanInputs";
import supabaseService from "../supabaseService";
import { readPreferencesCopy } from "../preferencesMirror";
import { resetTextsImportPrefsForTests } from "../backgroundSync/textsImportPrefs";
import { ImportLock, INTERACTIVE_WAIT_MS, installImportLock } from "../backgroundSync/importLock";
import {
  installInteractiveWalkPort,
  type InteractiveWalkDetail,
  type InteractiveWalkPort,
} from "../backgroundSync/interactiveWalkPort";
import { resetInteractiveWaitForTests } from "../backgroundSync/interactiveWait";
import { resetSessionListenersForTests } from "../authEvents";
import {
  ensureTransactionMessagesSynced,
  __resetMessagesSyncStateForTests,
  type MessagesSyncReason,
} from "../messagesSyncTrigger";

const USER = "user-4274-p3b";
const FLOOR = "2026-01-01T00:00:00.000Z";
const GAP_START = "2025-06-01T00:00:00.000Z";
const FILTERS = { lookbackMonths: 24, maxMessages: 50000, skipAttachments: true };

const importMessages = macOSMessagesImportService.importMessages as jest.Mock;
const getPreferences = supabaseService.getPreferences as jest.Mock;
const planFromFilters = resolveImportPlanFromFilters as jest.Mock;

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
  installInteractiveWalkPort(null);
  jest.useRealTimers();
  jest.restoreAllMocks();
});
afterAll(() => {
  process.env.HOME = REAL_HOME;
  fs.rmSync(FIXTURE_HOME, { recursive: true, force: true });
});


interface Adoption {
  userId: string;
  lane: string;
  detail: InteractiveWalkDetail;
  /** `lock.runBackground` started AT the moment adoption ran: refused "interactive_held" = the lease was held. */
  tickAtAdoption: Promise<string>;
}

function installPort(gate: { sRun: boolean }) {
  const adoptions: Adoption[] = [];
  installInteractiveWalkPort({
    runsFor: (u) => gate.sRun && u === USER,
    noteInteractiveWalk: (userId, lane, _startedAt, detail) => {
      // The real lock decides synchronously, at this line, whether a tick could start now.
      const tickAtAdoption = lock.runBackground("fast", async () => undefined).then((r) => (r.ran ? "ran" : r.reason));
      adoptions.push({ userId, lane, detail, tickAtAdoption });
      return true;
    },
    // M8 is not this caller's: the deal trigger never reuses a walk.
    reusableWalk: (() => null) as InteractiveWalkPort["reusableWalk"],
  });
  return adoptions;
}

const SEEDED = { ...SUCCESS, seedMaxRowId: 812 };

describe("runEnsure counts its completed walk as the background check's walk (BACKLOG-4274 PR-C, M9)", () => {
  it("gate on, lease held, walk completed → the seed is asked for and the walk is adopted while the lease is held", async () => {
    const adoptions = installPort({ sRun: true });
    importMessages.mockResolvedValue({ ...SEEDED });
    const r = await run("create");
    expect(r.importRan).toBe(true);
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(importMessages.mock.calls[0][3]).toEqual({ readSeed: true });
    expect(adoptions.map(({ userId, lane, detail }) => ({ userId, lane, detail }))).toEqual([
      { userId: USER, lane: "texts", detail: { seed: 812, stored: 2 } },
    ]);
    // Binding 3: adopted BEFORE the lease release — a tick started at that moment is refused.
    expect(await adoptions[0].tickAtAdoption).toBe("interactive_held");
    expect(lock.isBusy()).toBe(false);
  });

  it("Keepr Cloud off (gate false): today's call — three arguments, no seed, nothing adopted", async () => {
    const adoptions = installPort({ sRun: false });
    await run("create");
    expect(importMessages.mock.calls[0]).toHaveLength(3);
    expect(adoptions).toEqual([]);
  });

  it("no port installed (Keepr Cloud never installed): today's call", async () => {
    await run("create");
    expect(importMessages.mock.calls[0]).toHaveLength(3);
  });

  it("a cancelled walk (success + cancelled) is not adopted", async () => {
    const adoptions = installPort({ sRun: true });
    importMessages.mockResolvedValue({ ...SEEDED, cancelled: true });
    await run("create");
    expect(adoptions).toEqual([]);
  });

  it("MF1: a capped walk (the trigger's wider window may keep other rows) is not adopted", async () => {
    const adoptions = installPort({ sRun: true });
    importMessages.mockResolvedValue({ ...SEEDED, wasCapped: true });
    await run("create");
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(adoptions).toEqual([]);
  });

  it("MF1: an uncapped walk (wasCapped false) is adopted", async () => {
    const adoptions = installPort({ sRun: true });
    importMessages.mockResolvedValue({ ...SEEDED, wasCapped: false });
    await run("create");
    expect(adoptions).toHaveLength(1);
  });

  it("a failed walk is not adopted", async () => {
    const adoptions = installPort({ sRun: true });
    importMessages.mockResolvedValue({ success: false, messagesImported: 0, error: "Failed to open chat.db", seedMaxRowId: 812 });
    await run("create");
    expect(adoptions).toEqual([]);
  });

  it("binding 1 (texts): after a timed-out wait the walk runs WITHOUT a lease and is not adopted (no seed asked)", async () => {
    const adoptions = installPort({ sRun: true });
    holdBackground("full");
    hungResetAvailable = true; // the service resets the hung run: the lease-less import runs
    const p = run("create");
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS + 1);
    const r = await p;
    expect(r.importRan).toBe(true);
    expect(importMessages.mock.calls[0]).toHaveLength(3);
    expect(adoptions).toEqual([]);
  });
});
