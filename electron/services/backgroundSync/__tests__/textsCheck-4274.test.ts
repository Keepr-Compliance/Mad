/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2: the texts check.
 *
 * Part 1 — `createTextsCheck` with fake collaborators: the source rule (C-SRC-1…3), the hold on unknown
 * preferences, no network on a fast tick (C-FAST-12), no marker from a fast tick (C-FAST-3), the per-user mark
 * (C-FAST-13), busy probes, the mark after a cancelled or failed run (C-FAST-19), C-ABORT-1 (fake result), the
 * D1 bound's bookkeeping, and "never rejects".
 *
 * Part 2 — the same check over the REAL importer: a real chat.db in a temp HOME (never the owner's: the service
 * builds the path from process.env.HOME, asserted before every run) and the app database on `openTestDb` with the
 * real schema. C-FAST-19, C-ABORT-1 (real service), C-PREF-P2-1/2 end to end, C-PREF-P2-5, C-FAST-5.
 *
 * Fixture values are invented: handles +1 202-555-01xx, addresses at example.com.
 */
import fs from "fs";
import os from "os";
import path from "path";

import { openTestDb, type TestDb } from "../../__tests__/helpers/syncSqliteDriver";

let mockDb: TestDb | null = null;
jest.mock("../../databaseService", () => ({ __esModule: true, default: { getRawDatabase: () => mockDb } }));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("sqlite3", () =>
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require(require("path").join(__dirname, "..", "..", "..", "..", "node_modules", "sqlite3")),
);
jest.mock("../../permissionService", () => ({
  __esModule: true,
  default: { checkFullDiskAccess: jest.fn(async () => ({ hasPermission: true })) },
}));
jest.mock("../../supportAccess/trace", () => ({ __esModule: true, supportTrace: jest.fn() }));

import { createTextsCheck, HELD_TICKS_BEFORE_ESCALATION, UNAVAILABLE_TEXTS_RESULT, type TextsCheckDeps } from "../textsCheck";
import type { TextsImportPrefs } from "../textsImportPrefs";
import type { MacOSImportResult, ImportRunOptions, FastPathOutcome } from "../../macOSMessagesImportService/types";
import { resolveImportPlan, type AuditSpan, type ImportPlan, type StoredImportFilters } from "../../importPlan";
import { MAC_EPOCH } from "../../../constants";

const A = "user-a-p2-4274";
const B = "user-b-p2-4274";
const sig = () => new AbortController().signal;
const prefs = (source: unknown = "macos-native", filters: StoredImportFilters | null = null): TextsImportPrefs => ({
  filters,
  source,
  origin: "cloud",
});
const outcome = (over: Partial<FastPathOutcome> = {}): FastPathOutcome => ({
  mark: 0,
  maxRowId: 0,
  nextMark: 0,
  rowsRead: 0,
  stored: 0,
  present: 0,
  skipped: 0,
  held: 0,
  failed: 0,
  blockedRowIds: [],
  batchFilled: false,
  shrunk: false,
  ...over,
});
const ok = (over: Partial<MacOSImportResult> = {}): MacOSImportResult => ({
  success: true,
  messagesImported: 0,
  messagesSkipped: 0,
  attachmentsImported: 0,
  attachmentsUpdated: 0,
  attachmentsSkipped: 0,
  duration: 1,
  ...over,
});

type Importer = (userId: string, plan: ImportPlan, o: ImportRunOptions) => Promise<MacOSImportResult>;

function fake(over: Partial<TextsCheckDeps> = {}, importer?: Importer) {
  const cache = new Map<string, TextsImportPrefs>();
  const walkRead = new Map<string, TextsImportPrefs | null>();
  let cleared: ((keep: string | null) => void) | null = null;
  const defaultImporter: Importer = async (_u, _p, o) =>
    o.fast ? ok({ fastPath: outcome({ mark: o.fast.afterRowId, nextMark: o.fast.afterRowId }) }) : ok({ seedMaxRowId: 100 });
  const deps: TextsCheckDeps = {
    platform: "darwin",
    importMessages: jest.fn(importer ?? defaultImporter),
    isSyncInFlight: jest.fn(() => false),
    getPrefs: jest.fn((u: string) => cache.get(u) ?? null),
    readPrefsForWalk: jest.fn(async (u: string) => (walkRead.has(u) ? walkRead.get(u)! : cache.get(u) ?? null)),
    resolvePlan: jest.fn((_u: string, f: StoredImportFilters | null) => resolveImportPlan({ mode: "delta", storedFilters: f, auditSpans: [] })),
    recordMacImportRun: jest.fn(),
    recordImport: jest.fn(),
    refreshRecency: jest.fn(async () => undefined),
    expandThreads: jest.fn(async () => undefined),
    recordExpansionRun: jest.fn(),
    onPrefsCleared: jest.fn((l: (keep: string | null) => void) => {
      cleared = l;
      return () => undefined;
    }),
    now: () => Date.now(),
    log: { debug: jest.fn(), warn: jest.fn() },
    ...over,
  };
  const check = createTextsCheck(deps);
  return { deps, check, cache, walkRead, clear: (keep: string | null) => cleared?.(keep) };
}

describe("textsCheck with fake collaborators", () => {
  describe("C-SRC-1: a known non-Mac source reads nothing, on fast AND full ticks, and returns the exact 'not available' shape", () => {
    it.each(["iphone-sync", "android-companion", "android-messages-web"])("%s", async (source) => {
      const f = fake();
      f.cache.set(A, prefs(source));
      const full = await f.check.run(A, { full: true, signal: sig() });
      const fast = await f.check.run(A, { full: false, signal: sig() });
      expect(full).toEqual(UNAVAILABLE_TEXTS_RESULT);
      expect(fast).toEqual(UNAVAILABLE_TEXTS_RESULT);
      expect(full).toEqual({
        available: false,
        skipped: null,
        stored: 0,
        storedRows: { messageIds: [], emailIds: [] },
        ranFullWalk: false,
        cancelled: false,
        batchFilled: false,
        heldEscalation: false,
      });
      expect(f.deps.importMessages).not.toHaveBeenCalled();
    });

    it("the gate applies on a fast tick even after a Mac walk seeded a mark (source switched since)", async () => {
      const f = fake();
      f.cache.set(A, prefs("macos-native"));
      await f.check.run(A, { full: true, signal: sig() });
      expect(f.check.markFor(A)).toBe(100);
      f.cache.set(A, prefs("iphone-sync"));
      (f.deps.importMessages as jest.Mock).mockClear();
      expect(await f.check.run(A, { full: false, signal: sig() })).toEqual(UNAVAILABLE_TEXTS_RESULT);
      expect(f.deps.importMessages).not.toHaveBeenCalled();
    });
  });

  describe("C-SRC-2: unset, null or an unknown source is the Mac default (BACKLOG-3749) → it runs", () => {
    it.each<[string, unknown]>([
      ["unset", undefined],
      ["null", null],
      ["an unknown value", "google-messages"],
      ["macos-native", "macos-native"],
    ])("%s", async (_n, source) => {
      const f = fake();
      f.cache.set(A, prefs(source));
      const full = await f.check.run(A, { full: true, signal: sig() });
      expect(full.ranFullWalk).toBe(true);
      await f.check.run(A, { full: false, signal: sig() });
      expect(f.deps.importMessages).toHaveBeenCalledTimes(2);
    });
  });

  describe("C-SRC-3 / C-PREF-P2-5 (check half): nothing readable → hold", () => {
    it("full tick: no import, the failed-walk shape (recorded as walked by the scheduler)", async () => {
      const f = fake();
      const r = await f.check.run(A, { full: true, signal: sig() });
      expect(f.deps.importMessages).not.toHaveBeenCalled();
      expect(r).toEqual({ ...UNAVAILABLE_TEXTS_RESULT, available: true });
    });
    it("fast tick with no cached entry: no import, nothing asked", async () => {
      const f = fake();
      const r = await f.check.run(A, { full: false, signal: sig() });
      expect(f.deps.importMessages).not.toHaveBeenCalled();
      expect(r.batchFilled).toBe(false);
      expect(r.heldEscalation).toBe(false);
    });
  });

  it("C-FAST-12: a fast tick reads no preferences over the network; a full walk reads once", async () => {
    const f = fake();
    f.cache.set(A, prefs());
    await f.check.run(A, { full: true, signal: sig() });
    expect(f.deps.readPrefsForWalk).toHaveBeenCalledTimes(1);
    for (let i = 0; i < 5; i++) await f.check.run(A, { full: false, signal: sig() });
    expect(f.deps.readPrefsForWalk).toHaveBeenCalledTimes(1);
    expect(f.deps.getPrefs).toHaveBeenCalledTimes(5);
    expect(f.deps.resolvePlan).toHaveBeenCalledTimes(6);
  });

  it("C-FAST-3: a fast tick writes no persisted marker; a completed full walk writes each once", async () => {
    const f = fake();
    f.cache.set(A, prefs());
    await f.check.run(A, { full: true, signal: sig() });
    expect(f.deps.recordMacImportRun).toHaveBeenCalledTimes(1);
    expect(f.deps.recordImport).toHaveBeenCalledWith(A, null);
    expect(f.deps.recordExpansionRun).toHaveBeenCalledTimes(1);
    expect(f.deps.refreshRecency).toHaveBeenCalledTimes(1);
    for (let i = 0; i < 3; i++) await f.check.run(A, { full: false, signal: sig() });
    expect(f.deps.recordMacImportRun).toHaveBeenCalledTimes(1);
    expect(f.deps.recordImport).toHaveBeenCalledTimes(1);
    expect(f.deps.recordExpansionRun).toHaveBeenCalledTimes(1);
    expect(f.deps.expandThreads).toHaveBeenCalledTimes(1);
  });

  it("a failed expansion records no expansion run and still completes the walk", async () => {
    const f = fake({ expandThreads: jest.fn(async () => Promise.reject(new Error("x"))) });
    f.cache.set(A, prefs());
    const r = await f.check.run(A, { full: true, signal: sig() });
    expect(r.ranFullWalk).toBe(true);
    expect(f.deps.recordExpansionRun).not.toHaveBeenCalled();
  });

  it("C-ABORT-1 (fake result): a cancelled background walk (success: true, cancelled: true) writes no marker and seeds no mark", async () => {
    const f = fake({}, async () => ok({ cancelled: true, seedMaxRowId: 100 }));
    f.cache.set(A, prefs());
    const r = await f.check.run(A, { full: true, signal: sig() });
    expect(r).toMatchObject({ cancelled: true, ranFullWalk: false, skipped: null });
    expect(f.deps.recordMacImportRun).not.toHaveBeenCalled();
    expect(f.deps.recordImport).not.toHaveBeenCalled();
    expect(f.deps.recordExpansionRun).not.toHaveBeenCalled();
    expect(f.deps.expandThreads).not.toHaveBeenCalled();
    expect(f.check.markFor(A)).toBeUndefined();
  });

  it("a failed walk (success: false): the failed-walk shape, no marker, no mark", async () => {
    const f = fake({}, async () => ok({ success: false, error: "x" }));
    f.cache.set(A, prefs());
    const r = await f.check.run(A, { full: true, signal: sig() });
    expect(r).toEqual({ ...UNAVAILABLE_TEXTS_RESULT, available: true });
    expect(f.deps.recordMacImportRun).not.toHaveBeenCalled();
    expect(f.check.markFor(A)).toBeUndefined();
  });

  describe("C-FAST-13: the mark is per user", () => {
    it("after A's walk, B's fast tick reads nothing and asks for nothing; B's walk seeds B's own mark", async () => {
      let seed = 100;
      const f = fake({}, async (_u, _p, o) =>
        o.fast ? ok({ fastPath: outcome({ mark: o.fast.afterRowId, nextMark: o.fast.afterRowId }) }) : ok({ seedMaxRowId: seed }),
      );
      f.cache.set(A, prefs());
      f.cache.set(B, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      (f.deps.importMessages as jest.Mock).mockClear();
      const r = await f.check.run(B, { full: false, signal: sig() });
      expect(f.deps.importMessages).not.toHaveBeenCalled();
      expect(r).toMatchObject({ batchFilled: false, heldEscalation: false, stored: 0 });
      seed = 250;
      await f.check.run(B, { full: true, signal: sig() });
      expect(f.check.markFor(B)).toBe(250);
      expect(f.check.markFor(A)).toBe(100);
      await f.check.run(A, { full: false, signal: sig() });
      expect((f.deps.importMessages as jest.Mock).mock.calls.at(-1)?.[2].fast.afterRowId).toBe(100);
    });

    it("C-PREF-P2-4 (check half): when the preferences cache drops other users, their marks go too", async () => {
      const f = fake();
      f.cache.set(A, prefs());
      f.cache.set(B, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      await f.check.run(B, { full: true, signal: sig() });
      f.clear(B);
      expect(f.check.markFor(A)).toBeUndefined();
      expect(f.check.markFor(B)).toBe(100);
      f.clear(null);
      expect(f.check.markFor(B)).toBeUndefined();
    });
  });

  describe("busy probes", () => {
    it("a deal-trigger import in flight → busy, nothing imported", async () => {
      const f = fake({ isSyncInFlight: jest.fn(() => true) });
      f.cache.set(A, prefs());
      expect(await f.check.run(A, { full: true, signal: sig() })).toMatchObject({ skipped: "busy", stored: 0 });
      expect(f.deps.importMessages).not.toHaveBeenCalled();
    });
    it("the importer refuses (already in progress) → busy; the mark does not move", async () => {
      const f = fake();
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      (f.deps.importMessages as jest.Mock).mockImplementation(async () => ok({ success: false, alreadyInProgress: true }));
      expect(await f.check.run(A, { full: false, signal: sig() })).toMatchObject({ skipped: "busy" });
      expect(await f.check.run(A, { full: true, signal: sig() })).toMatchObject({ skipped: "busy" });
      expect(f.check.markFor(A)).toBe(100);
    });
  });

  describe("C-FAST-19 (fake result): the mark moves only after success && !cancelled", () => {
    it.each<[string, Partial<MacOSImportResult>]>([
      ["cancelled after the query phase (success: true, cancelled: true)", { cancelled: true }],
      ["failed", { success: false }],
    ])("%s → mark unchanged", async (_n, over) => {
      const f = fake();
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      (f.deps.importMessages as jest.Mock).mockImplementation(async () => ok({ ...over, fastPath: outcome({ mark: 100, nextMark: 2100, maxRowId: 2100 }) }));
      await f.check.run(A, { full: false, signal: sig() });
      expect(f.check.markFor(A)).toBe(100);
    });
    it("completed → the run's next mark", async () => {
      const f = fake();
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      (f.deps.importMessages as jest.Mock).mockImplementation(async () => ok({ fastPath: outcome({ mark: 100, nextMark: 140, maxRowId: 140 }) }));
      await f.check.run(A, { full: false, signal: sig() });
      expect(f.check.markFor(A)).toBe(140);
    });
  });

  it("Q4: batchFilled and heldEscalation come from fast runs only", async () => {
    const f = fake();
    f.cache.set(A, prefs());
    (f.deps.importMessages as jest.Mock).mockImplementation(async () =>
      ok({ seedMaxRowId: 5, fastPath: outcome({ batchFilled: true, blockedRowIds: [3] }) }),
    );
    const r = await f.check.run(A, { full: true, signal: sig() });
    expect(r).toMatchObject({ batchFilled: false, heldEscalation: false, ranFullWalk: true });
    const fastR = await f.check.run(A, { full: false, signal: sig() });
    expect(fastR.batchFilled).toBe(true);
  });

  describe("D1: one moved-up walk per held ROWID, then the row is skipped by rule", () => {
    it(`asks on the ${HELD_TICKS_BEFORE_ESCALATION}th tick a row holds the mark, then never again for it; the row is released`, async () => {
      const f = fake();
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      const asks: boolean[] = [];
      const releasedSeen: number[][] = [];
      (f.deps.importMessages as jest.Mock).mockImplementation(async (_u: string, _p: ImportPlan, o: ImportRunOptions) => {
        const rel = o.fast?.releasedRowIds;
        releasedSeen.push(rel ? Array.from(rel) : []);
        const from = o.fast!.afterRowId;
        // Row 113 has no chat link and stays that way; once released it is skipped by rule.
        const blocks = from < 113 && rel?.has(113) !== true;
        return ok({ fastPath: outcome({ mark: from, nextMark: blocks ? Math.max(from, 112) : 120, maxRowId: 120, blockedRowIds: blocks ? [113] : [], held: blocks ? 1 : 0 }) });
      });
      for (let t = 0; t < 60; t++) asks.push((await f.check.run(A, { full: false, signal: sig() })).heldEscalation);
      expect(asks.filter(Boolean)).toHaveLength(1);
      expect(asks.indexOf(true)).toBe(HELD_TICKS_BEFORE_ESCALATION - 1);
      expect(releasedSeen[HELD_TICKS_BEFORE_ESCALATION]).toEqual([113]);
      expect(f.check.markFor(A)).toBe(120);
    });
    it("pin: the threshold is 5 — ticks 1–4 holding the mark ask nothing, the 5th asks", async () => {
      const f = fake();
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      (f.deps.importMessages as jest.Mock).mockImplementation(async (_u: string, _p: ImportPlan, o: ImportRunOptions) =>
        ok({ fastPath: outcome({ mark: o.fast!.afterRowId, nextMark: 112, maxRowId: 120, blockedRowIds: [113], held: 1 }) }),
      );
      const asks: boolean[] = [];
      for (let t = 0; t < 6; t++) asks.push((await f.check.run(A, { full: false, signal: sig() })).heldEscalation);
      expect(asks).toEqual([false, false, false, false, true, false]);
    });
    it("a completed full walk clears the held table and the released rows", async () => {
      const f = fake();
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      (f.deps.importMessages as jest.Mock).mockImplementation(async (_u: string, _p: ImportPlan, o: ImportRunOptions) =>
        o.fast ? ok({ fastPath: outcome({ nextMark: 112, blockedRowIds: [113] }) }) : ok({ seedMaxRowId: 200 }),
      );
      for (let t = 0; t < HELD_TICKS_BEFORE_ESCALATION; t++) await f.check.run(A, { full: false, signal: sig() });
      await f.check.run(A, { full: true, signal: sig() });
      await f.check.run(A, { full: false, signal: sig() });
      const last = (f.deps.importMessages as jest.Mock).mock.calls.at(-1)?.[2] as ImportRunOptions;
      expect(last.fast?.releasedRowIds?.has(113) ?? false).toBe(false);
    });
  });

  describe("S4: the importer refused for disk space (under 3 GB free)", () => {
    const MIN = 60_000;
    // The refused shape, as the service returns it (macOSMessagesImportService.ts, the DB-write preflight).
    const refused = (): MacOSImportResult =>
      ok({
        success: false,
        error: "Keepr needs about 3 GB of free disk space to import your messages",
        refusedForDiskSpace: { requiredBytes: 3072 * 1024 * 1024, availableBytes: 1_000_000_000, snapshotCount: null, phase: "before" },
      });
    /** A walk at minute −1 seeds the mark (the disk filled up afterwards); every later call is refused until freed. */
    async function lowDisk() {
      let t = Date.UTC(2026, 11, 6, 11, 59, 0);
      let diskFull = false;
      const f = fake({ now: () => t }, async (_u, _p, o) => {
        if (diskFull) return refused();
        return o.fast ? ok({ fastPath: outcome({ mark: o.fast.afterRowId, nextMark: o.fast.afterRowId }) }) : ok({ seedMaxRowId: 100 });
      });
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      expect(f.check.markFor(A)).toBe(100);
      diskFull = true;
      (f.deps.importMessages as jest.Mock).mockClear();
      (f.deps.recordMacImportRun as jest.Mock).mockClear();
      const warnLines = () => (f.deps.log.warn as jest.Mock).mock.calls.filter((c) => String(c[0]).includes("disk space")).length;
      return { f, warnLines, tick: (full: boolean) => f.check.run(A, { full, signal: sig() }), at: (m: number) => (t = Date.UTC(2026, 11, 6, 12, 0, 0) + m * MIN), freeDisk: () => (diskFull = false) };
    }

    it("a full tick: 'not available', never busy (the scheduler records a failed walk, not a walk due every tick)", async () => {
      const w = await lowDisk();
      w.at(0);
      expect(await w.tick(true)).toEqual(UNAVAILABLE_TEXTS_RESULT);
      expect(w.f.check.markFor(A)).toBe(100);
      expect(w.f.deps.recordMacImportRun).not.toHaveBeenCalled();
    });

    it("the importer runs at most once every 10 min while refused; one warning an hour per user", async () => {
      const w = await lowDisk();
      w.at(0);
      await w.tick(false);
      // Every minute for 2 h, fast and full ticks alike.
      for (let m = 1; m <= 120; m++) {
        w.at(m);
        expect(await w.tick(m % 60 === 0)).toEqual(UNAVAILABLE_TEXTS_RESULT);
      }
      const calls = (w.f.deps.importMessages as jest.Mock).mock.calls.length;
      // Minutes 0, 10, 20, … 120: 13 preflights instead of 121.
      expect(calls).toBe(13);
      // Minutes 0, 60, 120.
      expect(w.warnLines()).toBe(3);
    });

    it("boundary: 9 min after a refusal the importer is not called; at 10 min it is", async () => {
      const w = await lowDisk();
      w.at(0);
      await w.tick(false);
      w.at(9);
      await w.tick(false);
      expect(w.f.deps.importMessages).toHaveBeenCalledTimes(1);
      w.at(10);
      await w.tick(false);
      expect(w.f.deps.importMessages).toHaveBeenCalledTimes(2);
    });

    it("space freed: the first call after the 10 min runs the walk; later ticks are ordinary again", async () => {
      const w = await lowDisk();
      w.at(0);
      await w.tick(true);
      w.freeDisk();
      w.at(10);
      expect((await w.tick(true)).ranFullWalk).toBe(true);
      w.at(11);
      expect((await w.tick(false)).available).toBe(true);
      expect(w.f.deps.importMessages).toHaveBeenCalledTimes(3);
    });
  });

  describe("never rejects", () => {
    it.each<[string, boolean]>([
      ["full", true],
      ["fast", false],
    ])("an importer that throws on a %s tick → a resolved result, rows already committed still reported", async (_n, full) => {
      const f = fake();
      f.cache.set(A, prefs());
      await f.check.run(A, { full: true, signal: sig() });
      (f.deps.importMessages as jest.Mock).mockImplementation(async (_u: string, _p: ImportPlan, o: ImportRunOptions) => {
        o.sink?.({ messageIds: ["m1", "m2"] });
        throw new Error("boom");
      });
      const r = await f.check.run(A, { full, signal: sig() });
      expect(r).toMatchObject({ available: true, skipped: null, cancelled: false, ranFullWalk: false, stored: 2 });
      expect(r.storedRows.messageIds).toEqual(["m1", "m2"]);
    });
    it("a preferences read that throws → resolved, nothing imported", async () => {
      const f = fake({ getPrefs: jest.fn(() => { throw new Error("x"); }) });
      await expect(f.check.run(A, { full: false, signal: sig() })).resolves.toMatchObject({ stored: 0 });
      expect(f.deps.importMessages).not.toHaveBeenCalled();
    });
  });

  it("not a Mac: the 'not available' shape, nothing read", async () => {
    const f = fake({ platform: "win32" });
    f.cache.set(A, prefs());
    expect(await f.check.run(A, { full: true, signal: sig() })).toEqual(UNAVAILABLE_TEXTS_RESULT);
    expect(f.deps.readPrefsForWalk).not.toHaveBeenCalled();
  });

  it("C-FAST-16 (check half): a nothing-new fast tick writes its timing line at debug only", async () => {
    const f = fake();
    f.cache.set(A, prefs());
    await f.check.run(A, { full: true, signal: sig() });
    await f.check.run(A, { full: false, signal: sig() });
    expect(f.deps.log.debug).toHaveBeenCalledWith(
      "[BackgroundSync] texts check",
      expect.objectContaining({ mode: "fast", rowsRead: 0, stored: 0, present: 0, skipped: 0, held: 0 }),
    );
    expect(f.deps.log.warn).not.toHaveBeenCalled();
  });
});

// ============================================================================
// Part 2 — the real importer
// ============================================================================

import macOSMessagesImportService from "../../macOSMessagesImportService/macOSMessagesImportService";
import {
  getTextsImportPrefs,
  handOffTextsImportPrefs,
  onTextsImportPrefsCleared,
  readTextsImportPrefsForWalk,
  resetTextsImportPrefsForTests,
} from "../textsImportPrefs";

const SCHEMA_SQL = fs.readFileSync(path.join(__dirname, "..", "..", "..", "database", "schema.sql"), "utf8");

/** One clock for every fixture write in this file. */
const FIXTURE_NOW_SEC = Math.floor((Date.now() - MAC_EPOCH) / 1000);

interface Row {
  rowid: number;
  guid?: string;
  text?: string;
  att?: 0 | 1;
  minutesAgo?: number;
}

async function writeChatDb(file: string, rows: Row[]): Promise<void> {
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
  await run(`INSERT INTO handle (ROWID, id) VALUES (1, '+12025550104')`);
  await run(`INSERT INTO chat (ROWID, account_login, display_name) VALUES (1, 'E:agent@example.com', NULL)`);
  await run(`INSERT INTO chat_handle_join (chat_id, handle_id) VALUES (1, 1)`);
  const nowSec = FIXTURE_NOW_SEC;
  for (const r of rows) {
    await run(`INSERT INTO message VALUES (?, ?, ?, NULL, ?, 0, 1, 'iMessage', ?, NULL, NULL)`, [
      r.rowid,
      r.guid ?? `p2-tc-${String(r.rowid).padStart(4, "0")}`,
      r.text ?? `check ${r.rowid}`,
      (nowSec - (r.minutesAgo ?? 10) * 60) * 1_000_000_000,
      r.att ?? 0,
    ]);
    await run(`INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, ?)`, [r.rowid]);
    if (r.att) {
      await run(
        `INSERT INTO attachment (ROWID, guid, filename, mime_type, transfer_name, total_bytes, is_outgoing) VALUES (?, ?, ?, 'image/jpeg', 'a.jpg', 1000, 0)`,
        [r.rowid, `att-${r.rowid}`, `~/Library/Messages/Attachments/fx/${r.rowid}.jpg`],
      );
      await run(`INSERT INTO message_attachment_join (attachment_id, message_id) VALUES (?, ?)`, [r.rowid, r.rowid]);
    }
  }
  await new Promise<void>((res, rej) => h.exec("COMMIT", (e) => (e ? rej(e) : res())));
  await new Promise<void>((res, rej) => h.close((e) => (e ? rej(e) : res())));
}
const rows = (a: number, b: number, over: (n: number) => Partial<Row> = () => ({})): Row[] =>
  Array.from({ length: b - a + 1 }, (_, i) => ({ rowid: a + i, ...over(a + i) }));

const macOnly = process.platform === "darwin" ? describe : describe.skip;

macOnly("textsCheck over the real importer (temp chat.db, test database)", () => {
  let tmpHome: string;
  let realHome: string | undefined;
  let chatDb: string;
  let attSpy: jest.SpyInstance;
  let attCalls = 0;
  let spans: AuditSpan[] = [];
  const svcInternals = macOSMessagesImportService as unknown as {
    storeAttachments: (...a: unknown[]) => Promise<unknown>;
    isImporting: boolean;
  };

  beforeAll(() => {
    tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "p2-textscheck-4274-"));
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
    mockDb = openTestDb();
    mockDb.exec(SCHEMA_SQL);
    for (const [u, e] of [
      [A, "a@example.com"],
      [B, "b@example.com"],
    ]) {
      mockDb.prepare(`INSERT INTO users_local (id, email, oauth_provider, oauth_id) VALUES (?, ?, 'google', ?)`).run(u, e, `oauth-${u}`);
    }
    resetTextsImportPrefsForTests();
    spans = [];
    attCalls = 0;
    attSpy = jest.spyOn(svcInternals, "storeAttachments").mockImplementation(async () => {
      attCalls++;
      return { stored: 0, updated: 0, skipped: 0 };
    });
  });
  afterEach(() => {
    attSpy.mockRestore();
    expect(svcInternals.isImporting).toBe(false);
    mockDb?.close();
    mockDb = null;
  });

  function realCheck(walkDeps?: { getPreferences: (u: string) => Promise<unknown>; readCopy: (u: string) => Promise<{ preferences: unknown } | null> }) {
    const importer = jest.fn((u: string, plan: ImportPlan, o: ImportRunOptions) => {
      expect(process.env.HOME).toBe(tmpHome);
      return macOSMessagesImportService.importMessages(u, undefined, plan, o);
    });
    const deps: TextsCheckDeps = {
      platform: "darwin",
      importMessages: importer,
      isSyncInFlight: () => false,
      getPrefs: getTextsImportPrefs,
      readPrefsForWalk: async (u) =>
        (
          await readTextsImportPrefsForWalk(
            u,
            walkDeps ?? { getPreferences: async () => Promise.reject(new Error("offline")), readCopy: async () => null },
          )
        ).prefs,
      resolvePlan: (_u, filters) => resolveImportPlan({ mode: "delta", storedFilters: filters, auditSpans: spans }),
      recordMacImportRun: jest.fn(),
      recordImport: jest.fn(),
      refreshRecency: jest.fn(async () => undefined),
      expandThreads: jest.fn(async () => undefined),
      recordExpansionRun: jest.fn(),
      onPrefsCleared: onTextsImportPrefsCleared,
      now: () => Date.now(),
      log: { debug: jest.fn(), warn: jest.fn() },
    };
    return { check: createTextsCheck(deps), deps, importer };
  }
  const writeBag = (userId: string, bag: unknown) => handOffTextsImportPrefs({ userId, bag, origin: "write" });
  const macBag = (filters: Record<string, unknown> = { lookbackMonths: null, maxMessages: null }) => ({
    messages: { source: "macos-native" },
    messageImport: { filters },
  });
  const guids = (user = A) =>
    (mockDb!.prepare("SELECT external_id FROM messages WHERE user_id = ? ORDER BY external_id").all(user) as Array<{ external_id: string }>).map(
      (r) => r.external_id,
    );

  it("control: a full walk seeds the mark from MAX(ROWID) read before it; a fast tick then stores the new rows", async () => {
    const { check } = realCheck();
    writeBag(A, macBag());
    await writeChatDb(chatDb, rows(1, 10));
    const full = await check.run(A, { full: true, signal: sig() });
    expect(full).toMatchObject({ ranFullWalk: true, stored: 10, cancelled: false });
    expect(check.markFor(A)).toBe(10);
    await writeChatDb(chatDb, rows(1, 15));
    const fast = await check.run(A, { full: false, signal: sig() });
    expect(fast).toMatchObject({ stored: 5, cancelled: false, batchFilled: false });
    expect(fast.storedRows.messageIds).toHaveLength(5);
    expect(check.markFor(A)).toBe(15);
  });

  it("C-FAST-19: a fast run cancelled at batch 3 of a 2,000-row page leaves the mark; the next tick stores the remaining 1,700", async () => {
    const { check } = realCheck();
    writeBag(A, macBag());
    await writeChatDb(chatDb, []);
    await check.run(A, { full: true, signal: sig() });
    expect(check.markFor(A)).toBe(0);
    await writeChatDb(chatDb, rows(1, 2000));
    const lock = new AbortController();
    // Abort when the third batch has committed.
    let commits = 0;
    const realSpy = jest.spyOn(macOSMessagesImportService, "importMessages");
    realSpy.mockImplementationOnce(async (u, cb, plan, o) => {
      const inner = o?.sink;
      return jest.requireActual("../../macOSMessagesImportService/macOSMessagesImportService").default.constructor.prototype.importMessages.call(
        macOSMessagesImportService,
        u,
        cb,
        plan,
        {
          ...o,
          sink: (b: { messageIds: string[] }) => {
            inner?.(b);
            if (++commits === 3) lock.abort();
          },
        },
      );
    });
    const first = await check.run(A, { full: false, signal: lock.signal });
    realSpy.mockRestore();
    expect(first.cancelled).toBe(true);
    expect(first.stored).toBe(300);
    expect(check.markFor(A)).toBe(0);
    expect(guids()).toHaveLength(300);
    const second = await check.run(A, { full: false, signal: sig() });
    expect(second.cancelled).toBe(false);
    expect(second.stored).toBe(1700);
    expect(guids()).toHaveLength(2000);
  });

  it("C-ABORT-1 (real service): a background walk cancelled during its store writes no marker and seeds no mark", async () => {
    const { check, deps } = realCheck();
    writeBag(A, macBag());
    await writeChatDb(chatDb, rows(1, 250));
    const lock = new AbortController();
    const realSpy = jest.spyOn(macOSMessagesImportService, "importMessages");
    realSpy.mockImplementationOnce(async (u, cb, plan, o) =>
      jest.requireActual("../../macOSMessagesImportService/macOSMessagesImportService").default.constructor.prototype.importMessages.call(
        macOSMessagesImportService,
        u,
        cb,
        plan,
        {
          ...o,
          sink: (b: { messageIds: string[] }) => {
            o?.sink?.(b);
            lock.abort();
          },
        },
      ),
    );
    const r = await check.run(A, { full: true, signal: lock.signal });
    realSpy.mockRestore();
    expect(r).toMatchObject({ cancelled: true, ranFullWalk: false, stored: 100 });
    expect(deps.recordMacImportRun).not.toHaveBeenCalled();
    expect(deps.recordImport).not.toHaveBeenCalled();
    expect(deps.recordExpansionRun).not.toHaveBeenCalled();
    expect(check.markFor(A)).toBeUndefined();
  });

  it("C-PREF-P2-1: skipAttachments written through the preferences hand-off → the NEXT fast tick offers no attachment", async () => {
    const { check } = realCheck();
    writeBag(A, macBag());
    await writeChatDb(chatDb, rows(1, 10));
    await check.run(A, { full: true, signal: sig() });
    writeBag(A, macBag({ lookbackMonths: null, maxMessages: null, skipAttachments: true }));
    await writeChatDb(chatDb, rows(1, 12, (n) => (n > 10 ? { att: 1 } : {})));
    attCalls = 0;
    const r = await check.run(A, { full: false, signal: sig() });
    expect(r.stored).toBe(2);
    expect(attCalls).toBe(0);
  });

  it("C-PREF-P2-1 control: without skipAttachments the same tick offers the attachments", async () => {
    const { check } = realCheck();
    writeBag(A, macBag());
    await writeChatDb(chatDb, rows(1, 10));
    await check.run(A, { full: true, signal: sig() });
    await writeChatDb(chatDb, rows(1, 12, (n) => (n > 10 ? { att: 1 } : {})));
    attCalls = 0;
    await check.run(A, { full: false, signal: sig() });
    expect(attCalls).toBe(1);
  });

  it("C-PREF-P2-2: the source written as iphone-sync → the next tick imports nothing and opens no Messages database", async () => {
    const { check, importer } = realCheck();
    writeBag(A, macBag());
    await writeChatDb(chatDb, rows(1, 10));
    await check.run(A, { full: true, signal: sig() });
    writeBag(A, { ...macBag(), messages: { source: "iphone-sync" } });
    await writeChatDb(chatDb, rows(1, 20));
    importer.mockClear();
    expect(await check.run(A, { full: false, signal: sig() })).toEqual(UNAVAILABLE_TEXTS_RESULT);
    expect(await check.run(A, { full: true, signal: sig() })).toEqual(UNAVAILABLE_TEXTS_RESULT);
    expect(importer).not.toHaveBeenCalled();
    expect(guids()).toHaveLength(10);
  });

  it("C-PREF-P2-5: cloud read fails, the local copy is used (its filters decide the window)", async () => {
    const { check } = realCheck({
      getPreferences: async () => Promise.reject(new Error("offline")),
      readCopy: async () => ({ preferences: macBag({ lookbackMonths: 1, maxMessages: null }) }),
    });
    await writeChatDb(chatDb, rows(1, 4, (n) => (n <= 2 ? { minutesAgo: 60 * 24 * 400 } : {})));
    const r = await check.run(A, { full: true, signal: sig() });
    expect(r.ranFullWalk).toBe(true);
    expect(guids()).toEqual(["p2-tc-0003", "p2-tc-0004"]);
  });

  it("C-PREF-P2-5: cloud and copy both fail, nothing cached → no import, the failed-walk shape", async () => {
    const { check, importer } = realCheck();
    await writeChatDb(chatDb, rows(1, 4));
    const r = await check.run(A, { full: true, signal: sig() });
    expect(r).toEqual({ ...UNAVAILABLE_TEXTS_RESULT, available: true });
    expect(importer).not.toHaveBeenCalled();
    expect(guids()).toEqual([]);
  });

  it("C-FAST-5: a late row (old date, new ROWID) inside a deal created AFTER the last walk is stored by the next fast tick", async () => {
    const { check } = realCheck();
    writeBag(A, macBag({ lookbackMonths: 1, maxMessages: null }));
    await writeChatDb(chatDb, rows(1, 10));
    await check.run(A, { full: true, signal: sig() });
    // A deal whose audit period began ~6 months ago, created after the walk; a late iCloud row dated 4 months ago.
    const sixMonthsAgo = new Date(Date.now() - 183 * 24 * 3600 * 1000).toISOString();
    spans = [{ startISO: sixMonthsAgo, endISO: null }];
    await writeChatDb(chatDb, [...rows(1, 10), { rowid: 11, minutesAgo: 60 * 24 * 122 }, { rowid: 12, minutesAgo: 60 * 24 * 400 }]);
    const r = await check.run(A, { full: false, signal: sig() });
    expect(guids()).toContain("p2-tc-0011");
    expect(guids()).not.toContain("p2-tc-0012");
    expect(r.cancelled).toBe(false);
  });
});
