/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2: the exported `textsCheck` — the production wiring (`realDeps`) every other suite replaces.
 * Every collaborator module is mocked, so nothing here reads a Messages database, the network or a session file.
 * Pins: the importer's argument order and run options; a fresh plan from `resolveImportPlanFromFilters` with the
 * cached filters on EVERY tick (C-FAST-5 (a), wiring half); the walk's preference read goes to the cloud read and
 * the local copy; the markers after a completed walk.
 */
const mockImport = jest.fn();
const mockResolve = jest.fn((c: { userId: string }) => ({ mode: "delta", plannedFor: c.userId }));
const mockInFlight = jest.fn(() => false);
const mockGetPreferences = jest.fn(async () => Promise.reject(new Error("offline")));
const mockReadCopy = jest.fn(async () => null);
const mockRecordMacImportRun = jest.fn();
const mockRecordImport = jest.fn();
const mockRecordExpansionRun = jest.fn();
const mockRefresh = jest.fn(async () => undefined);
const mockExpand = jest.fn(async () => undefined);

jest.mock("../../macOSMessagesImportService", () => ({ __esModule: true, default: { importMessages: mockImport } }));
jest.mock("../../messagesSyncTrigger", () => ({ __esModule: true, isMessagesSyncInFlight: mockInFlight }));
jest.mock("../../importPlanInputs", () => ({ __esModule: true, resolveImportPlanFromFilters: mockResolve }));
jest.mock("../../supabaseService", () => ({ __esModule: true, default: { getPreferences: mockGetPreferences } }));
jest.mock("../../preferencesMirror", () => ({ __esModule: true, readPreferencesCopy: mockReadCopy }));
jest.mock("../../macImportMarker", () => ({ __esModule: true, recordMacImportRun: mockRecordMacImportRun }));
jest.mock("../../db/messageImportStateService", () => ({
  __esModule: true,
  recordImport: mockRecordImport,
  recordExpansionRun: mockRecordExpansionRun,
}));
jest.mock("../../messageRecencyRefresh", () => ({ __esModule: true, refreshMessageRecencyAfterImport: mockRefresh }));
jest.mock("../../autoLinkService", () => ({ __esModule: true, expandAttachedThreadsForUser: mockExpand }));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

import { textsCheck, UNAVAILABLE_TEXTS_RESULT } from "../textsCheck";
import { handOffTextsImportPrefs, resetTextsImportPrefsForTests } from "../textsImportPrefs";

const U = "user-wiring-p2-4274";
const FILTERS = { lookbackMonths: 3, maxMessages: null, skipAttachments: true };
const sig = () => new AbortController().signal;
const onMac = process.platform === "darwin" ? describe : describe.skip;

beforeEach(() => {
  resetTextsImportPrefsForTests();
  jest.clearAllMocks();
});

onMac("textsCheck — production wiring (Mac)", () => {
  it("full then fast: importer arguments, a fresh plan from the cached filters each tick, markers after the walk", async () => {
    handOffTextsImportPrefs({ userId: U, bag: { messages: { source: "macos-native" }, messageImport: { filters: FILTERS } }, origin: "write" });
    mockImport.mockResolvedValueOnce({ success: true, messagesImported: 0, seedMaxRowId: 42 });
    const full = await textsCheck.run(U, { full: true, signal: sig() });
    expect(full.ranFullWalk).toBe(true);
    expect(mockGetPreferences).toHaveBeenCalledWith(U);
    expect(mockReadCopy).toHaveBeenCalledWith(U);
    expect(mockResolve).toHaveBeenLastCalledWith({ userId: U, mode: "delta", storedFilters: FILTERS });
    const [u1, progress1, plan1, opts1] = mockImport.mock.calls[0];
    expect(u1).toBe(U);
    expect(progress1).toBeUndefined();
    expect(plan1).toEqual({ mode: "delta", plannedFor: U });
    expect(opts1).toMatchObject({ background: true });
    expect(opts1.fast).toBeUndefined();
    expect(typeof opts1.sink).toBe("function");
    expect(mockRecordMacImportRun).toHaveBeenCalledWith(U, expect.any(Number));
    expect(mockRecordImport).toHaveBeenCalledWith(U, null);
    expect(mockRefresh).toHaveBeenCalledWith(U);
    expect(mockExpand).toHaveBeenCalledWith(U);
    expect(mockRecordExpansionRun).toHaveBeenCalledWith(U);

    mockImport.mockResolvedValueOnce({ success: true, messagesImported: 0, fastPath: { nextMark: 42, blockedRowIds: [], batchFilled: false, rowsRead: 0, stored: 0, present: 0, skipped: 0, held: 0, failed: 0 } });
    await textsCheck.run(U, { full: false, signal: sig() });
    expect(mockResolve).toHaveBeenCalledTimes(2);
    expect(mockResolve).toHaveBeenLastCalledWith({ userId: U, mode: "delta", storedFilters: FILTERS });
    const [, progress2, , opts2] = mockImport.mock.calls[1];
    expect(progress2).toBeUndefined();
    expect(opts2).toMatchObject({ background: true, fast: { afterRowId: 42 } });
    expect(mockGetPreferences).toHaveBeenCalledTimes(1);
    expect(mockInFlight).toHaveBeenCalledWith(U);
  });

  it("a known non-Mac source: the 'not available' shape, the importer never called", async () => {
    handOffTextsImportPrefs({ userId: U, bag: { messages: { source: "android-companion" } }, origin: "write" });
    expect(await textsCheck.run(U, { full: true, signal: sig() })).toEqual(UNAVAILABLE_TEXTS_RESULT);
    expect(mockImport).not.toHaveBeenCalled();
  });
});

(process.platform === "darwin" ? describe.skip : describe)("textsCheck — production wiring (not a Mac)", () => {
  it("returns the 'not available' shape and reads nothing", async () => {
    expect(await textsCheck.run(U, { full: true, signal: sig() })).toEqual(UNAVAILABLE_TEXTS_RESULT);
    expect(mockGetPreferences).not.toHaveBeenCalled();
    expect(mockImport).not.toHaveBeenCalled();
  });
});
