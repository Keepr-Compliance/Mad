/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2: the texts check against the REAL merged scheduler and the real import lock (jest's fake clock).
 * The importer behind the check is a fake that returns the service's result shapes; the scheduler, the lock and
 * `createTextsCheck` are the real code.
 *
 *   C-FAST-14 (a) a filled page → next tick full; (b) a cancelled walk → next tick full again;
 *             (c) a failed walk → no further full walk for 60 min, fast ticks continue on the old mark
 *   C-FAST-13 the mark is per user, the scheduler walks for the new user
 *   C-SRC-5   a non-Mac source over 2 h → at most 3 full calls
 *   C-FAST-8  D1: a held row whose moved-up walk is cancelled 3 times → one escalation in the hour
 *   never rejects: an importer that always throws on full ticks → at most 3 full walks in 2 h
 *   order: a full tick whose check finds nothing new still runs import → full link → upload kick
 */
import { BackgroundSyncScheduler } from "../backgroundSyncScheduler";
import { ImportLock } from "../importLock";
import { createTextsCheck, type TextsCheckDeps } from "../textsCheck";
import type { TextsImportPrefs } from "../textsImportPrefs";
import type { EmailCheckResult, ScopedLinkResult, StoredRows } from "../ports";
import type { AutoLinkNewMessagesResult } from "../../autoLinkService";
import type { FastPathOutcome, ImportRunOptions, MacOSImportResult } from "../../macOSMessagesImportService/types";
import { resolveImportPlan, type ImportPlan } from "../../importPlan";
import { computeFastMark, blockedRowIds, FAST_PATH_OVERLAP_ROWS, FAST_PATH_PAGE_LIMIT } from "../../macOSMessagesImportService/fastPathMark";
import type { FastRowState } from "../../macOSMessagesImportService/types";

const A = "user-a-p2s-4274";
const B = "user-b-p2s-4274";
const MIN = 60_000;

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
const fp = (over: Partial<FastPathOutcome> = {}): FastPathOutcome => ({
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
const emailNone = (): EmailCheckResult => ({ available: false, skipped: null, stored: 0, storedRows: { messageIds: [], emailIds: [] }, full: false });
const scopedOk = (): ScopedLinkResult => ({
  pairsSelected: 0,
  pairsProcessed: 0,
  pairsNotReached: 0,
  pairsAborted: 0,
  aborted: false,
  emailsLinked: 0,
  messagesLinked: 0,
  alreadyLinked: 0,
  errors: 0,
  durationMs: 1,
});
const fullOk = (over: Partial<AutoLinkNewMessagesResult> = {}): AutoLinkNewMessagesResult => ({
  pairsProcessed: 1,
  totalEmailsLinked: 0,
  totalMessagesLinked: 0,
  totalAlreadyLinked: 0,
  totalErrors: 0,
  durationMs: 1,
  aborted: false,
  pairsNotReached: 0,
  pairsAborted: 0,
  failed: false,
  ...over,
});

type Importer = (userId: string, plan: ImportPlan, o: ImportRunOptions) => Promise<MacOSImportResult>;

function world(importer: Importer, opts: { source?: unknown; linkFull?: () => AutoLinkNewMessagesResult } = {}) {
  const order: string[] = [];
  const session: { userId: string } = { userId: A };
  const prefsFor = (): TextsImportPrefs => ({ filters: null, source: opts.source ?? "macos-native", origin: "cloud" });
  let cleared: ((keep: string | null) => void) | null = null;
  const imp = jest.fn(async (u: string, p: ImportPlan, o: ImportRunOptions) => {
    order.push(o.fast ? "import:fast" : "import:full");
    return importer(u, p, o);
  });
  const deps: TextsCheckDeps = {
    platform: "darwin",
    importMessages: imp,
    isSyncInFlight: () => false,
    getPrefs: () => prefsFor(),
    readPrefsForWalk: async () => prefsFor(),
    resolvePlan: (_u, f) => resolveImportPlan({ mode: "delta", storedFilters: f, auditSpans: [] }),
    recordMacImportRun: jest.fn(),
    recordImport: jest.fn(),
    refreshRecency: jest.fn(async () => undefined),
    expandThreads: jest.fn(async () => undefined),
    recordExpansionRun: jest.fn(),
    onPrefsCleared: (l) => {
      cleared = l;
      return () => undefined;
    },
    now: () => Date.now(),
    log: { debug: jest.fn(), warn: jest.fn() },
  };
  const check = createTextsCheck(deps);
  const results: Array<{ full: boolean; user: string; r: Awaited<ReturnType<typeof check.run>> }> = [];
  const texts = {
    run: jest.fn(async (u: string, o: { full: boolean; signal: AbortSignal }) => {
      const r = await check.run(u, o);
      results.push({ full: o.full, user: u, r });
      return r;
    }),
  };
  const lock = new ImportLock({ setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout) });
  const linker = {
    scoped: jest.fn(async (_u: string, _rows: StoredRows, _s: AbortSignal) => {
      order.push("link:scoped");
      return scopedOk();
    }),
    full: jest.fn(async () => {
      order.push("link:full");
      return opts.linkFull ? opts.linkFull() : fullOk();
    }),
  };
  const upload = {
    kick: jest.fn(async () => {
      order.push("kick");
      return null;
    }),
    setPassIntervalMs: jest.fn(),
  };
  const scheduler = new BackgroundSyncScheduler({
    platform: "darwin",
    dbReady: () => true,
    projectRef: "test-project.supabase.co",
    currentSession: async () => session,
    getAuthUserId: () => session.userId,
    readRow: () => ({ enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" }),
    readSettingsCopy: async () => null,
    texts,
    email: { run: jest.fn(async () => emailNone()) },
    linker,
    upload,
    lock,
    isQuitting: () => false,
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    now: () => Date.now(),
  });
  const settle = async () => {
    for (let i = 0; i < 8; i++) await jest.advanceTimersByTimeAsync(0);
  };
  const start = async (userId = A) => {
    session.userId = userId;
    await scheduler.start();
    await scheduler.handOffSettings({ userId, bag: { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } }, source: "cloud" });
    await settle();
  };
  return {
    scheduler,
    check,
    imp,
    deps,
    texts,
    results,
    order,
    linker,
    upload,
    session,
    settle,
    start,
    clear: (keep: string | null) => cleared?.(keep),
    advance: async (ms: number) => {
      await jest.advanceTimersByTimeAsync(ms);
      await settle();
    },
    fulls: () => texts.run.mock.calls.filter((c) => c[1].full).length,
  };
}

/** A Mac whose Messages database never changes: walks seed mark 50; fast runs read nothing new. */
const quiet: Importer = async (_u, _p, o) =>
  o.fast ? ok({ fastPath: fp({ mark: o.fast.afterRowId, maxRowId: 50, nextMark: Math.max(o.fast.afterRowId, 50) }) }) : ok({ seedMaxRowId: 50 });

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

describe("textsCheck × the real scheduler (BACKLOG-4274 P2)", () => {
  it("control: the first tick walks and seeds the mark; the following ticks are fast", async () => {
    const w = world(quiet);
    await w.start();
    await w.advance(5 * MIN);
    expect(w.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false, false, false, false, false]);
    expect(w.check.markFor(A)).toBe(50);
    w.scheduler.stop();
  });

  it("C-FAST-14 (a): a fast tick whose page filled → the next tick is a full walk, then fast again", async () => {
    let fill = false;
    const w = world(async (u, p, o) => (o.fast && fill ? ok({ fastPath: fp({ mark: 50, maxRowId: 2050, nextMark: 2050, batchFilled: true }) }) : quiet(u, p, o)));
    await w.start();
    await w.advance(MIN);
    fill = true;
    await w.advance(MIN);
    fill = false;
    await w.advance(2 * MIN);
    expect(w.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false, false, true, false]);
    w.scheduler.stop();
  });

  it("C-FAST-14 (b): a cancelled walk → the next tick is a full walk again; a completed one ends it", async () => {
    let cancels = 2;
    const w = world(async (u, p, o) => (!o.fast && cancels-- > 0 ? ok({ cancelled: true, seedMaxRowId: 50 }) : quiet(u, p, o)));
    await w.start();
    await w.advance(3 * MIN);
    expect(w.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, true, true, false]);
    expect(w.deps.recordMacImportRun).toHaveBeenCalledTimes(1);
    w.scheduler.stop();
  });

  it("C-FAST-14 (c): a failed walk → no further full walk for 60 min; fast ticks continue on the old mark", async () => {
    let failWalks = false;
    const w = world(async (u, p, o) => (!o.fast && failWalks ? ok({ success: false, error: "no access" }) : quiet(u, p, o)));
    await w.start();
    failWalks = true;
    await w.advance(60 * MIN);
    const fullAt = w.texts.run.mock.calls.map((c, i) => (c[1].full ? i : -1)).filter((i) => i >= 0);
    expect(fullAt).toEqual([0, 60]);
    expect(w.results[61 - 1].r.ranFullWalk).toBe(false);
    await w.advance(30 * MIN);
    expect(w.fulls()).toBe(2);
    const lastFast = w.imp.mock.calls.filter((c) => c[2].fast).at(-1)!;
    expect(lastFast[2].fast!.afterRowId).toBe(50);
    w.scheduler.stop();
  });

  it("C-FAST-14 (c), no mark yet: a walk that always fails → one full walk an hour, fast ticks read nothing", async () => {
    const w = world(async (_u, _p, o) => (o.fast ? quiet(_u, _p, o) : ok({ success: false, error: "no access" })));
    await w.start();
    await w.advance(120 * MIN);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    expect(w.imp.mock.calls.filter((c) => c[2].fast)).toHaveLength(0);
    w.scheduler.stop();
  });

  it("C-FAST-13: A walks; B signs in → B's next tick walks for B and seeds B's own mark; A's mark is dropped", async () => {
    let seed = 50;
    const w = world(async (u, p, o) => (o.fast ? quiet(u, p, o) : ok({ seedMaxRowId: seed })));
    await w.start(A);
    await w.advance(2 * MIN);
    seed = 80;
    w.session.userId = B;
    w.clear(B); // the preferences cache drops A on the session change (textsImportPrefs)
    await w.scheduler.onSessionChanged({ kind: "saved", userId: B });
    await w.scheduler.handOffSettings({ userId: B, bag: { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } }, source: "cloud" });
    await w.settle();
    await w.advance(2 * MIN);
    const forB = w.texts.run.mock.calls.filter((c) => c[0] === B).map((c) => c[1].full);
    expect(forB[0]).toBe(true);
    expect(w.check.markFor(B)).toBe(80);
    expect(w.check.markFor(A)).toBeUndefined();
    w.scheduler.stop();
  });

  it("C-SRC-5: a non-Mac source over 2 h → at most 3 full calls, nothing imported, nothing linked", async () => {
    const w = world(quiet, { source: "iphone-sync" });
    await w.start();
    await w.advance(120 * MIN);
    expect(w.texts.run.mock.calls.length).toBeGreaterThanOrEqual(120);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    expect(w.imp).not.toHaveBeenCalled();
    expect(w.linker.full).not.toHaveBeenCalled();
    expect(w.linker.scoped).not.toHaveBeenCalled();
    w.scheduler.stop();
  });

  it("never rejects: an importer that always throws on full ticks → at most 3 full walks in 2 h", async () => {
    const w = world(async (u, p, o) => {
      if (!o.fast) throw new Error("walk exploded");
      return quiet(u, p, o);
    });
    await w.start();
    await w.advance(120 * MIN);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    expect(w.fulls()).toBeGreaterThanOrEqual(2);
    w.scheduler.stop();
  });

  it("C-FAST-8 (D1): a held row whose moved-up walk is cancelled 3 times → one escalation in the hour, then the mark passes it", async () => {
    let walkCancels = 3;
    let walked = 0;
    const w = world(async (u, p, o) => {
      if (!o.fast) {
        if (o.background && walkCancels > 0 && w.results.some((x) => x.r.heldEscalation)) {
          walkCancels--;
          return ok({ cancelled: true, seedMaxRowId: 60 });
        }
        // The first walk ran before rows 51–60 arrived (MAX 50). Later walks read MAX 60 first; the walk's own
        // insert of row 53 fails every time here (a row neither path can store), so only the mark passes it.
        return ok({ seedMaxRowId: walked++ === 0 ? 50 : 60 });
      }
      // Like the service: row 53's insert throws, so it is "failed" on every read, released or not (the release
      // applies only to a row with no chat link, macOSMessagesImportService.ts `fastRun && !msg.chat_id`; the
      // insert's catch sets "failed" unconditionally). The mark and the blocked list come from the REAL
      // computeFastMark / blockedRowIds, so a failed row at or below the mark no longer blocks.
      const from = o.fast.afterRowId;
      const states = new Map<number, FastRowState>();
      for (let id = Math.max(0, from - FAST_PATH_OVERLAP_ROWS) + 1; id <= 60; id++) states.set(id, id === 53 ? "failed" : "present");
      const blocked = blockedRowIds(states, from);
      return ok({
        fastPath: fp({
          mark: from,
          maxRowId: 60,
          nextMark: computeFastMark({ mark: from, maxRowId: 60, filled: false, lastReadRowId: 60, rowStates: states }),
          blockedRowIds: blocked,
          failed: blocked.length,
        }),
      });
    });
    await w.start();
    await w.advance(60 * MIN);
    expect(w.results.filter((x) => x.r.heldEscalation)).toHaveLength(1);
    // the first walk, the moved-up walk (3 cancelled attempts + the completed one); no other walk in the hour
    expect(w.fulls()).toBeLessThanOrEqual(6);
    expect(walkCancels).toBe(0);
    expect(w.check.markFor(A)).toBe(60);
    w.scheduler.stop();
  });

  it("order: a full tick whose check stores nothing still runs import → full link → upload kick", async () => {
    const w = world(quiet, { linkFull: () => fullOk({ totalMessagesLinked: 2 }) });
    await w.start();
    expect(w.order.slice(0, 3)).toEqual(["import:full", "link:full", "kick"]);
    w.scheduler.stop();
  });
});

/**
 * A Messages database that grows every minute, with the service's row rules (PR #3681 review, scratch model):
 *   ok     → stored once, then present;
 *   nolink → fast: held (released by D1 → skipped by rule); a walk stores it thread-less;
 *   fail   → the insert throws every time, fast and walk: "failed" on every read — a release changes nothing.
 * The mark and the blocked list come from the REAL computeFastMark / blockedRowIds; the page is the service's
 * (cursor = mark − 200, at most 2,000 rows). `violations` records any fast run that started from a mark at or above
 * an ok row that is not stored (the mark passed an unstored row).
 */
type Kind = "ok" | "nolink" | "fail";
function model(opts: { arrive: (minute: number) => Kind[]; walkFails?: (n: number) => boolean }) {
  const rows: Kind[] = [];
  const stored = new Set<number>();
  const violations: number[] = [];
  let t0 = -1;
  let lastMinute = -1;
  let walks = 0;
  const grow = () => {
    if (t0 < 0) t0 = Date.now();
    const minute = Math.floor((Date.now() - t0) / MIN);
    while (lastMinute < minute) {
      lastMinute++;
      for (const k of opts.arrive(lastMinute)) rows.push(k);
    }
  };
  const lowestUnstoredOk = (): number | null => {
    for (let id = 1; id <= rows.length; id++) if (rows[id - 1] === "ok" && !stored.has(id)) return id;
    return null;
  };
  const importer: Importer = async (_u, _p, o) => {
    grow();
    const max = rows.length;
    if (!o.fast) {
      const n = walks++;
      if (opts.walkFails?.(n)) return ok({ success: false, error: "walk failed (model)" });
      for (let id = 1; id <= max; id++) if (rows[id - 1] !== "fail") stored.add(id);
      return ok({ seedMaxRowId: max });
    }
    const mark = o.fast.afterRowId;
    const low = lowestUnstoredOk();
    if (low !== null && mark >= low) violations.push(mark);
    if (max < mark) return ok({ fastPath: fp({ mark, maxRowId: max, nextMark: max, batchFilled: true, shrunk: true }) });
    const cursor = Math.max(0, mark - FAST_PATH_OVERLAP_ROWS);
    const pageIds: number[] = [];
    for (let id = cursor + 1; id <= max && pageIds.length < FAST_PATH_PAGE_LIMIT; id++) pageIds.push(id);
    const filled = pageIds.length >= FAST_PATH_PAGE_LIMIT;
    const states = new Map<number, FastRowState>();
    for (const id of pageIds) {
      const k = rows[id - 1];
      if (stored.has(id)) states.set(id, "present");
      else if (k === "ok") {
        stored.add(id);
        states.set(id, "stored");
      } else if (k === "nolink") states.set(id, o.fast.releasedRowIds?.has(id) ? "skipped" : "held");
      else states.set(id, "failed");
    }
    const lastRead = pageIds.length ? pageIds[pageIds.length - 1] : null;
    const blocked = blockedRowIds(states, mark);
    return ok({
      fastPath: fp({
        mark,
        maxRowId: max,
        nextMark: computeFastMark({ mark, maxRowId: max, filled, lastReadRowId: lastRead, rowStates: states }),
        blockedRowIds: blocked,
        batchFilled: filled,
        rowsRead: pageIds.length,
        held: [...states.values()].filter((v) => v === "held").length,
        failed: [...states.values()].filter((v) => v === "failed").length,
      }),
    });
  };
  const unstoredOk = () => rows.filter((k, i) => k === "ok" && !stored.has(i + 1)).length;
  return { importer, rows, stored, violations, unstoredOk, walks: () => walks };
}

const firstFifty = (mn: number, then: Kind[]): Kind[] => (mn === 0 ? Array<Kind>(50).fill("ok") : then);

describe("worst cases over 2 h: the real scheduler, the real check, the real mark rule (PR #3681 review)", () => {
  it("S1/W5 (D1): a failed row above the mark with walks that keep failing asks once in 2 h", async () => {
    const m = model({ arrive: (mn) => firstFifty(mn, mn === 2 ? ["fail"] : ["ok"]), walkFails: (n) => n > 0 });
    const w = world(m.importer);
    await w.start();
    await w.advance(120 * MIN);
    expect(w.texts.run.mock.calls.length).toBeGreaterThanOrEqual(120);
    // A released FAILED row stays blocked, so its one bound is the escalation itself (escalatedAt), not the release.
    expect(w.results.filter((x) => x.r.heldEscalation)).toHaveLength(1);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    // The mark stops below the failed row (52, arrived at minute 2) and never passes an unstored text.
    expect(w.check.markFor(A)).toBe(51);
    expect(m.violations).toEqual([]);
    w.scheduler.stop();
  });

  it("S1/W6 (D1): a failed row, walks complete → one escalation; the moved-up walk's seed passes the row", async () => {
    const m = model({ arrive: (mn) => firstFifty(mn, mn === 2 ? ["fail"] : ["ok"]) });
    const w = world(m.importer);
    await w.start();
    await w.advance(120 * MIN);
    expect(w.results.filter((x) => x.r.heldEscalation)).toHaveLength(1);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    expect(m.unstoredOk()).toBe(0);
    expect(m.violations).toEqual([]);
    w.scheduler.stop();
  });

  // S2: a filled page or a held row does not move a full walk up within 60 min after a FAILED walk (per user).
  it.each<[string, number]>([
    ["new texts one a minute", 1],
    ["a burst of 20 new texts in the first minute", 20],
  ])("S5 (D1 after a restore, %s): a reused ROWID is held again, not skipped by the old row's release", async (_n, perTick) => {
    // No-link row 53 escalates; its moved-up walk reads a RESTORED Messages database (MAX 40); new texts then reuse
    // ROWIDs 41…, and a new no-link text lands on 53. Service rules: a released no-link row is "skipped", otherwise
    // "held"; a shrink → nextMark = MAX, batchFilled, shrunk; the mark and the blocked list from the real rule.
    let max = 60;
    let restored = false;
    const seen: FastRowState[] = [];
    const w = world(async (_u, _p, o) => {
      if (!o.fast) {
        if (w.results.some((x) => x.r.heldEscalation) && !restored) {
          restored = true;
          max = 40;
        }
        return ok({ seedMaxRowId: restored ? max : 50 });
      }
      if (restored && max < 60) max = Math.min(60, max + perTick);
      const mark = o.fast.afterRowId;
      if (max < mark) return ok({ fastPath: fp({ mark, maxRowId: max, nextMark: max, batchFilled: true, shrunk: true }) });
      const states = new Map<number, FastRowState>();
      for (let id = Math.max(0, mark - FAST_PATH_OVERLAP_ROWS) + 1; id <= max; id++) {
        states.set(id, id === 53 ? (o.fast.releasedRowIds?.has(53) ? "skipped" : "held") : id > mark ? "stored" : "present");
      }
      if (restored && max >= 53) seen.push(states.get(53)!);
      return ok({
        fastPath: fp({
          mark,
          maxRowId: max,
          blockedRowIds: blockedRowIds(states, mark),
          nextMark: computeFastMark({ mark, maxRowId: max, filled: false, lastReadRowId: max, rowStates: states }),
        }),
      });
    });
    await w.start();
    await w.advance(40 * MIN);
    expect(restored).toBe(true);
    // The new text on ROWID 53 is a different message: the old row's release must not skip it.
    expect(seen[0]).toBe("held");
    // …and, as a new held row, it asks for its own moved-up walk once: 2 escalations in all.
    expect(w.results.filter((x) => x.r.heldEscalation)).toHaveLength(2);
    w.scheduler.stop();
  });

  it("S2/W4: a failed row, walks failing after the first, 30 texts a minute → at most 3 full walks in 2 h; the rows past the page wait for the next successful walk, which stores them all", async () => {
    let walksFail = true;
    const m = model({
      arrive: (mn) => firstFifty(mn, mn === 2 ? ["fail", ...Array<Kind>(29).fill("ok")] : Array<Kind>(30).fill("ok")),
      walkFails: (n) => n > 0 && walksFail,
    });
    const w = world(m.importer);
    await w.start();
    await w.advance(120 * MIN);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    // The mark stays below the failed row (81, arrived at minute 2); the page from 0 holds 2,000 rows, so the
    // newer ones are not read by a fast tick while the mark is frozen (3,650 rows at 2 h → 1,650 unstored).
    // Nothing is lost: they are stored by the next walk that completes.
    expect(w.check.markFor(A)).toBe(80);
    expect(m.unstoredOk()).toBe(1650);
    expect(m.violations).toEqual([]);
    walksFail = false;
    await w.advance(10 * MIN);
    expect(m.unstoredOk()).toBe(0);
    expect(m.violations).toEqual([]);
    w.scheduler.stop();
  });

  it("S2/W7: one held row every tick, walks failing after the first → at most 3 full walks in 2 h", async () => {
    const m = model({ arrive: (mn) => firstFifty(mn, ["ok", "nolink"]), walkFails: (n) => n > 0 });
    const w = world(m.importer);
    await w.start();
    await w.advance(120 * MIN);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    w.scheduler.stop();
  });

  /** Fast runs whose page is always full; walks per `walk`. */
  const alwaysFilled = (walk: () => MacOSImportResult): Importer => async (_u, _p, o) =>
    o.fast ? ok({ fastPath: fp({ mark: o.fast.afterRowId, maxRowId: 5000, nextMark: o.fast.afterRowId + 1, batchFilled: true }) }) : walk();

  it("S2: a texts check that THROWS on full ticks after the first, every page full → at most 3 full walks in 2 h", async () => {
    const w = world(alwaysFilled(() => ok({ seedMaxRowId: 50 })));
    await w.start();
    const real = w.texts.run.getMockImplementation()!;
    w.texts.run.mockImplementation(async (u, o) => {
      if (o.full) throw new Error("texts check threw");
      return real(u, o);
    });
    await w.advance(120 * MIN);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    w.scheduler.stop();
  });

  it("S4: under 3 GB free after the first walk → at most 3 full walks and at most 13 importer calls in 2 h", async () => {
    let walked = false;
    const w = world(async (_u, _p, o) => {
      if (!o.fast && !walked) {
        walked = true;
        return ok({ seedMaxRowId: 50 });
      }
      return ok({
        success: false,
        error: "Keepr needs about 3 GB of free disk space to import your messages",
        refusedForDiskSpace: { requiredBytes: 3072 * 1024 * 1024, availableBytes: 1_000_000_000, snapshotCount: null, phase: "before" },
      });
    });
    await w.start();
    await w.advance(120 * MIN);
    expect(w.texts.run.mock.calls.length).toBeGreaterThanOrEqual(120);
    expect(w.fulls()).toBeLessThanOrEqual(3);
    // The first walk, then one preflight every 10 min.
    expect(w.imp.mock.calls.length).toBeLessThanOrEqual(13);
    expect((w.deps.log.warn as jest.Mock).mock.calls.filter((c) => String(c[0]).includes("disk space")).length).toBeLessThanOrEqual(2);
    w.scheduler.stop();
  });

  it("S2 unchanged: a walk that COMPLETES after a failed one (wake) → a filled page moves the next walk up again", async () => {
    let failWalks = true;
    let fill = false;
    const w = world(async (u, p, o) => {
      if (!o.fast) return failWalks ? ok({ success: false, error: "no access" }) : ok({ seedMaxRowId: 50 });
      return fill ? ok({ fastPath: fp({ mark: o.fast.afterRowId, maxRowId: 2050, nextMark: 2050, batchFilled: true }) }) : quiet(u, p, o);
    });
    await w.start();
    await w.advance(2 * MIN);
    failWalks = false;
    await w.scheduler.wake();
    await w.settle();
    const n = w.texts.run.mock.calls.length;
    expect(w.results.at(-1)!.r.ranFullWalk).toBe(true);
    fill = true;
    await w.advance(MIN);
    fill = false;
    await w.advance(2 * MIN);
    expect(w.texts.run.mock.calls.slice(n).map((c) => c[1].full)).toEqual([false, true, false]);
    w.scheduler.stop();
  });

  it("S2 unchanged: user A's failed walk does not hold back user B: B's filled page moves B's next walk up", async () => {
    let fillB = false;
    const w = world(async (u, p, o) => {
      if (!o.fast) return u === A ? ok({ success: false, error: "no access" }) : ok({ seedMaxRowId: 80 });
      return fillB ? ok({ fastPath: fp({ mark: o.fast.afterRowId, maxRowId: 2080, nextMark: 2080, batchFilled: true }) }) : quiet(u, p, o);
    });
    await w.start(A);
    await w.advance(2 * MIN);
    expect(w.results.filter((x) => x.user === A && x.full).map((x) => x.r.ranFullWalk)).toEqual([false]);
    w.session.userId = B;
    w.clear(B);
    await w.scheduler.onSessionChanged({ kind: "saved", userId: B });
    await w.scheduler.handOffSettings({ userId: B, bag: { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } }, source: "cloud" });
    await w.settle();
    await w.advance(MIN);
    fillB = true;
    await w.advance(MIN);
    fillB = false;
    await w.advance(2 * MIN);
    const forB = w.texts.run.mock.calls.filter((c) => c[0] === B).map((c) => c[1].full);
    const firstFill = w.results.findIndex((x) => x.user === B && x.r.batchFilled);
    expect(firstFill).toBeGreaterThan(-1);
    expect(forB[0]).toBe(true);
    const afterFill = w.texts.run.mock.calls.slice(firstFill + 1).map((c) => c[1].full);
    expect(afterFill[0]).toBe(true);
    w.scheduler.stop();
  });
});
