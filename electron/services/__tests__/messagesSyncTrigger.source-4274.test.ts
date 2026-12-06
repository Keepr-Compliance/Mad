/**
 * @jest-environment node
 *
 * BACKLOG-4274 P3 (PR-A) — the deal trigger follows the chosen text source.
 *
 * `runEnsure` order: an import is wanted → ONE preferences read (cloud bounded at
 * 10 s → local copy → cached entry → nothing) → `macMessagesSyncOnMain` → the Full
 * Disk Access probe → the import, planned from that same read's filters.
 *
 * Real: the trigger, `messagesTriggerSource`, `textsImportPrefs` (the cache and the
 * walk read) and `macMessagesSourcePolicy`. Mocked: the cloud read, the local copy,
 * the probe, the importer and the database readers. Mocked suite: runs under
 * plain `npx jest`.
 *
 * Stand-ins are transcribed from the real producers:
 * - cloud bag: `supabaseService.getPreferences` returns `data?.preferences || {}`
 *   (supabaseService.ts:1638); the source is written as `{ messages: { source } }`
 *   (ImportSourceSettings.tsx:126), the filters as `{ messageImport: { filters } }`
 *   (MacOSMessagesImportSettings.tsx:991).
 * - a dead network: postgrest-js turns a failed fetch into
 *   `{ message: "TypeError: fetch failed", details, hint: "", code: "" }`
 *   (@supabase/postgrest-js dist/index.cjs:357-363), which getPreferences throws
 *   because `code !== "PGRST116"` (supabaseService.ts:1633-1636).
 * - the local copy: `readPreferencesCopy` returns `{ userId, preferences, copiedAt }`
 *   or null (preferencesMirror.ts:95-111).
 * - a stopped import: `{ success: true, cancelled: true, messagesImported: n }`
 *   (macOSMessagesImportService.ts:1509, after the query phase).
 */
import fs from "fs";
import os from "os";
import path from "path";

// HARD PRIVACY RULE: the importer builds the Messages path from HOME. Point HOME at
// a fixture directory, and the importer stand-in refuses to run under the real one.
const REAL_HOME = process.env.HOME;
const FIXTURE_HOME = fs.mkdtempSync(path.join(os.tmpdir(), "p3a-src-home-"));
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
import { readMacLastImportISO, recordMacImportRun } from "../macImportMarker";
import { autoLinkNewMessagesForUser, expandAttachedThreadsForUser } from "../autoLinkService";
import { getMessagesFloorISO, isMessagesImporterAvailable } from "../auditCoverageService";
import { getDeepestImportStart, recordImport } from "../db/messageImportStateService";
import {
  readNonRejectedTransactions,
  resolveImportPlanForUser,
  resolveImportPlanFromFilters,
} from "../importPlanInputs";
import supabaseService from "../supabaseService";
import { readPreferencesCopy } from "../preferencesMirror";
import {
  handOffTextsImportPrefs,
  handleTextsImportSessionChange,
  noteTextsImportChange,
  resetTextsImportPrefsForTests,
} from "../backgroundSync/textsImportPrefs";
import { TRIGGER_PREFS_READ_TIMEOUT_MS } from "../messagesTriggerSource";
import {
  ensureTransactionMessagesSynced,
  __resetMessagesSyncStateForTests,
  type MessagesSyncReason,
} from "../messagesSyncTrigger";

const USER = "user-4274-p3a";
const USER_B = "user-4274-p3a-b";
const FLOOR = "2026-01-01T00:00:00.000Z";
/** Before the floor: a start gap, so an import is wanted. */
const GAP_START = "2025-06-01T00:00:00.000Z";
/** After the floor: covered, no import wanted. */
const COVERED_START = "2026-06-01T00:00:00.000Z";
const FILTERS = { lookbackMonths: 24, maxMessages: 50000, skipAttachments: true };

const importMessages = macOSMessagesImportService.importMessages as jest.Mock;
const getPreferences = supabaseService.getPreferences as jest.Mock;
const readCopy = readPreferencesCopy as jest.Mock;
const probe = isMessagesImporterAvailable as jest.Mock;
const planFromFilters = resolveImportPlanFromFilters as jest.Mock;

/** What getPreferences throws on a dead network (header). */
const deadNetwork = () =>
  Object.assign(new Error("TypeError: fetch failed"), {
    details: "TypeError: fetch failed\n\nCaused by: Error: getaddrinfo ENOTFOUND (ENOTFOUND)",
    hint: "",
    code: "",
  });
const bag = (source?: string, filters: object | null = FILTERS) => ({
  ...(source !== undefined ? { messages: { source } } : {}),
  ...(filters ? { messageImport: { filters } } : {}),
});
const copyOf = (userId: string, preferences: object) => ({
  userId,
  preferences,
  copiedAt: "2026-11-30T12:00:00.000Z",
});

function run(reason: MessagesSyncReason, proposedStartISO: string | null = GAP_START, userId = USER) {
  return ensureTransactionMessagesSynced({ userId, reason, proposedStartISO });
}

beforeAll(() => {
  expect(process.env.HOME).toBe(FIXTURE_HOME);
  expect(FIXTURE_HOME).not.toBe(REAL_HOME);
});

beforeEach(() => {
  jest.clearAllMocks();
  jest.spyOn(os, "platform").mockReturnValue("darwin");
  __resetMessagesSyncStateForTests();
  resetTextsImportPrefsForTests();
  importMessages.mockImplementation(async () => {
    if (!process.env.HOME || process.env.HOME === REAL_HOME) throw new Error("refusing: real HOME");
    return { success: true, messagesImported: 2 };
  });
  probe.mockResolvedValue(true);
  planFromFilters.mockReturnValue({ mode: "delta" });
  getPreferences.mockResolvedValue(bag("macos-native"));
  readCopy.mockResolvedValue(null);
  (readMacLastImportISO as jest.Mock).mockReturnValue(null);
  (getMessagesFloorISO as jest.Mock).mockReturnValue(FLOOR);
  (getDeepestImportStart as jest.Mock).mockReturnValue(null);
  (readNonRejectedTransactions as jest.Mock).mockReturnValue([]);
});
afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});
afterAll(() => {
  process.env.HOME = REAL_HOME;
  fs.rmSync(FIXTURE_HOME, { recursive: true, force: true });
});

const REASONS: MessagesSyncReason[] = ["create", "date-change", "export", "update"];

describe("the rule: a known other source never reaches the probe or this Mac's Messages", () => {
  describe.each(["iphone-sync", "android-companion", "android-messages-web"])("stored %s", (source) => {
    it.each(REASONS)("%s -> no read of Messages, no probe, skipped not_mac_source, expansion still ran", async (reason) => {
      getPreferences.mockResolvedValue(bag(source));
      const r = await run(reason);
      expect(getPreferences).toHaveBeenCalledTimes(1);
      expect(probe).not.toHaveBeenCalled();
      expect(importMessages).not.toHaveBeenCalled();
      expect(r.skipped).toBe("not_mac_source");
      expect(r.importRan).toBe(false);
      expect(expandAttachedThreadsForUser).toHaveBeenCalledTimes(1);
      expect(r.expansionRan).toBe(true);
    });
  });

  // Paired positives (review M6): the same path imports for a Mac source.
  describe.each<[string, string | undefined]>([
    ["macos-native", "macos-native"],
    ["unset (BACKLOG-3749: the Mac default)", undefined],
    ["a value this build does not know (BACKLOG-3749)", "some-future-source"],
  ])("stored %s", (_label, source) => {
    it.each(REASONS)("%s -> one probe, one import", async (reason) => {
      getPreferences.mockResolvedValue(bag(source));
      const r = await run(reason);
      expect(probe).toHaveBeenCalledTimes(1);
      expect(importMessages).toHaveBeenCalledTimes(1);
      expect(r.importRan).toBe(true);
      expect(r.skipped).toBeUndefined();
    });
  });
});

describe("C-SRC-NOREAD: nothing is read or probed when no import is wanted", () => {
  it.each(REASONS)("%s with no gap -> 0 preference reads, 0 copy reads, 0 probes", async (reason) => {
    const r = await run(reason, COVERED_START);
    expect(getPreferences).not.toHaveBeenCalled();
    expect(readCopy).not.toHaveBeenCalled();
    expect(probe).not.toHaveBeenCalled();
    expect(r.skipped).toBe("covered");
  });

  it("off macOS: no preferences read, no probe, skipped no_importer (as today)", async () => {
    (os.platform as unknown as jest.Mock).mockReturnValue("win32");
    const r = await run("export");
    expect(getPreferences).not.toHaveBeenCalled();
    expect(probe).not.toHaveBeenCalled();
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("no_importer");
  });
});

describe("M5: ONE read; the plan is built from that read's filters", () => {
  it("cloud read: one getPreferences, the plan from its filters, the old two-read resolver unused", async () => {
    await run("update");
    expect(getPreferences).toHaveBeenCalledTimes(1);
    expect(resolveImportPlanForUser).not.toHaveBeenCalled();
    expect(planFromFilters).toHaveBeenCalledTimes(1);
    expect(planFromFilters).toHaveBeenCalledWith({
      userId: USER,
      mode: "delta",
      storedFilters: FILTERS,
      requestedStartISO: GAP_START,
    });
  });

  it("C-SRC-READ: cache empty, cloud returns {} -> the import runs (no cache-only reading)", async () => {
    getPreferences.mockResolvedValue({});
    const r = await run("create");
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(planFromFilters.mock.calls[0][0].storedFilters).toBeNull();
    expect(r.importRan).toBe(true);
  });

  it("dead network: the local copy decides, and its filters plan the run (never the defaults)", async () => {
    getPreferences.mockRejectedValue(deadNetwork());
    const copyFilters = { lookbackMonths: 6, maxMessages: null };
    readCopy.mockResolvedValue(copyOf(USER, bag("macos-native", copyFilters)));
    const r = await run("export");
    expect(readCopy).toHaveBeenCalledTimes(1);
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(planFromFilters.mock.calls[0][0].storedFilters).toEqual(copyFilters);
    expect(r.importRan).toBe(true);
  });

  it("dead network: a copy that says iPhone Sync -> no probe, no import", async () => {
    getPreferences.mockRejectedValue(deadNetwork());
    readCopy.mockResolvedValue(copyOf(USER, bag("iphone-sync")));
    const r = await run("export");
    expect(probe).not.toHaveBeenCalled();
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("not_mac_source");
  });

  it("dead network, no copy: the cached entry from the last write decides", async () => {
    handOffTextsImportPrefs({ userId: USER, bag: bag("android-companion"), origin: "write" });
    getPreferences.mockRejectedValue(deadNetwork());
    const r = await run("date-change");
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("not_mac_source");
  });

  it("C-SRC-HELD: dead network, no copy, nothing cached -> hold: no probe, no import, expansion still ran", async () => {
    getPreferences.mockRejectedValue(deadNetwork());
    const r = await run("export");
    expect(probe).not.toHaveBeenCalled();
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("held");
    expect(r.expansionRan).toBe(true);
    expect(r.error).toBeUndefined();
  });

  it("a cloud read that never answers is abandoned after 10 s and the copy is used", async () => {
    jest.useFakeTimers({ doNotFake: ["nextTick"] });
    getPreferences.mockImplementation(() => new Promise(() => undefined));
    readCopy.mockResolvedValue(copyOf(USER, bag("macos-native")));
    let settled = false;
    const p = run("export").then((r) => {
      settled = true;
      return r;
    });
    await jest.advanceTimersByTimeAsync(TRIGGER_PREFS_READ_TIMEOUT_MS - 1);
    expect(settled).toBe(false);
    expect(readCopy).not.toHaveBeenCalled();
    await jest.advanceTimersByTimeAsync(1);
    const r = await p;
    expect(TRIGGER_PREFS_READ_TIMEOUT_MS).toBe(10_000);
    expect(readCopy).toHaveBeenCalledTimes(1);
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(r.importRan).toBe(true);
  });
});

describe("preferences that change between the read and the import", () => {
  it("a switch to Android landing during the probe -> no import (the newer cached entry wins)", async () => {
    probe.mockImplementation(async () => {
      handOffTextsImportPrefs({ userId: USER, bag: bag("android-messages-web"), origin: "write" });
      noteTextsImportChange();
      return true;
    });
    const r = await run("update");
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("not_mac_source");
  });

  it("new filters landing during the probe -> the plan uses them (source and filters from one entry)", async () => {
    const newer = { lookbackMonths: 3 };
    probe.mockImplementation(async () => {
      handOffTextsImportPrefs({ userId: USER, bag: bag("macos-native", newer), origin: "write" });
      noteTextsImportChange();
      return true;
    });
    await run("update");
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(planFromFilters.mock.calls[0][0].storedFilters).toEqual(newer);
  });

  it("a sign-out landing during the probe -> hold (the cache was cleared)", async () => {
    probe.mockImplementation(async () => {
      handleTextsImportSessionChange({ kind: "cleared", userId: null });
      return true;
    });
    const r = await run("update");
    expect(importMessages).not.toHaveBeenCalled();
    expect(r.skipped).toBe("held");
  });
});

describe("worst sequences", () => {
  it("an export awaiting while a deal create triggers -> one read, one import, both see it", async () => {
    let release!: () => void;
    importMessages.mockImplementationOnce(
      () => new Promise((res) => (release = () => res({ success: true, messagesImported: 1 }))),
    );
    const exportRun = run("export");
    await new Promise((r) => setImmediate(r));
    const createRun = run("create");
    release();
    const [a, b] = await Promise.all([exportRun, createRun]);
    expect(getPreferences).toHaveBeenCalledTimes(1);
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(b).toBe(a);
  });

  it("source switched from Mac to Android while the gap remains -> the next call imports nothing", async () => {
    const first = await run("date-change");
    expect(first.importRan).toBe(true);
    (getDeepestImportStart as jest.Mock).mockReturnValue(null); // the gap is still there
    getPreferences.mockResolvedValue(bag("android-companion"));
    const second = await run("date-change");
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(second.skipped).toBe("not_mac_source");
  });

  it("a second user: their own read decides; the first user's cached entry is never used for them", async () => {
    handOffTextsImportPrefs({ userId: USER, bag: bag("macos-native"), origin: "write" });
    getPreferences.mockRejectedValue(deadNetwork());
    const b = await run("export", GAP_START, USER_B);
    expect(getPreferences).toHaveBeenCalledWith(USER_B);
    expect(importMessages).not.toHaveBeenCalled();
    expect(b.skipped).toBe("held");
    const a = await run("export", GAP_START, USER);
    expect(a.importRan).toBe(true);
    expect(importMessages.mock.calls[0][0]).toBe(USER);
  });
});

describe("R7 (C-R7-2): a stopped import keeps its rows and moves neither marker", () => {
  it("success + cancelled -> no 'last synced', no deepest_import_start; link still runs; importRan, cancelled", async () => {
    importMessages.mockResolvedValue({ success: true, cancelled: true, messagesImported: 3 });
    const r = await run("update");
    expect(recordMacImportRun).not.toHaveBeenCalled();
    expect(recordImport).not.toHaveBeenCalled();
    expect(autoLinkNewMessagesForUser).toHaveBeenCalledTimes(1);
    expect(r.imported).toBe(3);
    // Rows were stored, so an import ran; `cancelled` is what tells the export
    // gate it did not scan the window (handover: the cancelled-Update trace).
    expect(r.importRan).toBe(true);
    expect(r.cancelled).toBe(true);
    expect(r.skipped).toBeUndefined();
  });

  it("a completed run still records both markers (the paired positive)", async () => {
    const r = await run("update");
    expect(recordMacImportRun).toHaveBeenCalledTimes(1);
    expect(recordImport).toHaveBeenCalledWith(USER, GAP_START);
    expect(r.cancelled).toBeUndefined();
  });

  it("trace: an Update click that JOINS an in-flight create run receives that run's stopped result", async () => {
    // Marker fresh -> the click wants nothing newer and joins (messagesSyncTrigger.ts:237-244).
    (readMacLastImportISO as jest.Mock).mockReturnValue(new Date().toISOString());
    let release!: () => void;
    importMessages.mockImplementationOnce(
      () => new Promise((res) => (release = () => res({ success: true, cancelled: true, messagesImported: 1 }))),
    );
    const createRun = run("create");
    await new Promise((r) => setImmediate(r));
    const click = run("update");
    release();
    const [a, b] = await Promise.all([createRun, click]);
    expect(importMessages).toHaveBeenCalledTimes(1);
    expect(b).toBe(a);
    expect(b.importRan).toBe(true);
    expect(b.cancelled).toBe(true);
  });
});
