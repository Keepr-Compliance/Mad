/**
 * BACKLOG-4274 P2: the texts check (port `TextsCheck`, ports.ts) — the scheduler
 * calls `run` once a tick, inside its held background run.
 *
 * Fast tick: one page of the Messages database above this user's mark (the
 * service's fast run). Full tick: the window walk, as the Settings import walks
 * it, then the markers, recency and thread expansion an interactive import
 * writes. Both are background runs of the same importer, so the existing
 * "import already in progress" refusal keeps them from overlapping any import.
 *
 * Rules (plan Revision 2):
 * - the person's chosen text source is honoured on fast AND full ticks; a known
 *   non-Mac source reads nothing and returns the "not available" shape (MF1);
 * - the filters come from the per-user cache (fast) or the walk's read (full),
 *   never the defaults; nothing readable → hold (MF2);
 * - the mark is per user and in memory; it moves only after `success && !cancelled`
 *   (C-FAST-19); with no mark a fast tick stores nothing and asks for nothing (MF3);
 * - `batchFilled` / `heldEscalation` only from fast runs (Q4);
 * - a held row asks for one moved-up full walk, then is skipped by rule (D1);
 * - `run` never rejects (MF3).
 */
import { NO_ROWS, type CheckRunOptions, type TextsCheck, type TextsCheckResult, type TextsWalkSummary } from "./ports";
import { macMessagesSyncOnMain } from "./macMessagesSourcePolicy";
import {
  getTextsImportPrefs,
  onTextsImportPrefsCleared,
  readTextsImportPrefsForWalk,
  type TextsImportPrefs,
} from "./textsImportPrefs";
import type { ImportPlan, StoredImportFilters } from "../importPlan";
import type { ImportRunOptions, MacOSImportResult } from "../macOSMessagesImportService/types";

export const UNAVAILABLE_TEXTS_RESULT: TextsCheckResult = Object.freeze({
  available: false,
  skipped: null,
  stored: 0,
  storedRows: NO_ROWS,
  ranFullWalk: false,
  cancelled: false,
  batchFilled: false,
  heldEscalation: false,
});

/** D1: fast ticks a row may hold the mark before it asks for one moved-up full walk. */
export const HELD_TICKS_BEFORE_ESCALATION = 5;

/** S4: after the import refused for disk space, the check does not call the importer again for this long. */
export const LOW_DISK_RECHECK_MS = 10 * 60_000;
/** S4: at most one low-disk warning per user in this time. */
export const LOW_DISK_WARN_EVERY_MS = 60 * 60_000;

export interface TextsCheckLog {
  debug(message: string, data?: Record<string, unknown>): void;
  warn(message: string, data?: Record<string, unknown>): void;
}

export interface TextsCheckDeps {
  platform: string;
  importMessages(userId: string, plan: ImportPlan, options: ImportRunOptions): Promise<MacOSImportResult>;
  /** A deal-trigger import is running for this user (`isMessagesSyncInFlight`). */
  isSyncInFlight(userId: string): boolean;
  /** The cached filters and source (null: none known → hold). */
  getPrefs(userId: string): TextsImportPrefs | null;
  /** The full walk's read: cloud → local copy → cache → null. Never throws. */
  readPrefsForWalk(userId: string): Promise<TextsImportPrefs | null>;
  /** `resolveImportPlanFromFilters` (delta, fresh audit spans each call). */
  resolvePlan(userId: string, filters: StoredImportFilters | null): ImportPlan;
  recordMacImportRun(userId: string, startedAtMs: number): void;
  recordImport(userId: string, reachedStartISO: string | null): void;
  refreshRecency(userId: string): Promise<unknown>;
  expandThreads(userId: string): Promise<unknown>;
  recordExpansionRun(userId: string): void;
  /** Called with the user to keep (null: none) when the preferences cache drops users. */
  onPrefsCleared(listener: (keepUserId: string | null) => void): () => void;
  now(): number;
  log: TextsCheckLog;
}

interface HeldRow {
  ticks: number;
  escalatedAt: number | null;
}

export interface TextsCheckWithState extends TextsCheck {
  /** Tests and diagnostics: this user's mark (undefined: none). */
  markFor(userId: string): number | undefined;
  adoptWalk(userId: string, seed: number): void;
}

const LOG = "[BackgroundSync]";

/**
 * After a completed walk: the attached-thread expansion, and its run marker only
 * when it succeeded (an expansion that failed leaves the marker as it was, so the
 * export gate keeps asking). One step and its own marker, as in the deal trigger.
 */
export async function expandThenRecord(
  userId: string,
  deps: Pick<TextsCheckDeps, "expandThreads" | "recordExpansionRun" | "log">,
): Promise<void> {
  try {
    await deps.expandThreads(userId);
    deps.recordExpansionRun(userId);
  } catch (e) {
    deps.log.warn(`${LOG} thread expansion failed after the background walk`, { code: e instanceof Error ? e.name : "unknown" });
  }
}

export function createTextsCheck(deps: TextsCheckDeps): TextsCheckWithState {
  const marks = new Map<string, number>();
  const held = new Map<string, Map<number, HeldRow>>();
  const released = new Map<string, Set<number>>();
  /** S4: when the importer last refused this user's run for disk space, and when that was last logged at warn. */
  const diskRefusedAt = new Map<string, number>();
  const diskWarnedAt = new Map<string, number>();
  let subscribed = false;

  const dropAllBut = (keep: string | null): void => {
    for (const m of [marks, held, released, diskRefusedAt, diskWarnedAt] as Array<Map<string, unknown>>) {
      for (const u of Array.from(m.keys())) if (u !== keep) m.delete(u);
    }
  };
  const ensureSubscribed = (): void => {
    if (subscribed) return;
    subscribed = true;
    deps.onPrefsCleared(dropAllBut);
  };

  const shape = (over: Partial<TextsCheckResult>): TextsCheckResult => ({
    available: true,
    skipped: null,
    stored: 0,
    storedRows: NO_ROWS,
    ranFullWalk: false,
    cancelled: false,
    batchFilled: false,
    heldEscalation: false,
    ...over,
  });
  const rowsOf = (ids: string[]): Partial<TextsCheckResult> =>
    ids.length > 0 ? { stored: ids.length, storedRows: { messageIds: [...ids], emailIds: [] } } : {};

  /**
   * S4: the importer refused for disk space (nothing was written). Remember it, so the next ticks do not run the
   * preflight again for 10 min; one warning an hour per user. Not available, and NOT busy: a full tick that gets this
   * is a failed walk (retried in 60 min), never a walk kept due every tick.
   */
  function diskRefused(userId: string, r: MacOSImportResult): TextsCheckResult | null {
    if (!r.refusedForDiskSpace) {
      diskRefusedAt.delete(userId);
      return null;
    }
    const now = deps.now();
    diskRefusedAt.set(userId, now);
    const warned = diskWarnedAt.get(userId);
    if (warned === undefined || now - warned >= LOW_DISK_WARN_EVERY_MS) {
      diskWarnedAt.set(userId, now);
      deps.log.warn(`${LOG} texts check paused: not enough free disk space`, {
        requiredBytes: r.refusedForDiskSpace.requiredBytes,
        availableBytes: r.refusedForDiskSpace.availableBytes,
      });
    }
    return UNAVAILABLE_TEXTS_RESULT;
  }

  /** Drop held and released ROWIDs at or below the mark: they no longer hold it. */
  function prune(userId: string, mark: number): void {
    const table = held.get(userId);
    if (table) for (const id of Array.from(table.keys())) if (id <= mark) table.delete(id);
    const rel = released.get(userId);
    if (rel) for (const id of Array.from(rel)) if (id <= mark) rel.delete(id);
  }

  /**
   * D1: count the rows holding the mark (ROWIDs above the mark the run started
   * from); ask once per held ROWID, then release it (skipped by rule). Between
   * full walks a row neither path can store asks once, not once per tick. A
   * completed full walk — the scheduler's, or a person's walk adopted as one
   * (`adoptWalk`) — drops every held and released row (S5), so after it a row
   * that still holds the mark may ask once more.
   */
  function noteHeld(userId: string, startMark: number, blockedAll: number[], nextMark: number): boolean {
    const blocked = blockedAll.filter((id) => id > startMark);
    let table = held.get(userId);
    if (!table) {
      table = new Map();
      held.set(userId, table);
    }
    for (const id of Array.from(table.keys())) if (!blocked.includes(id) && id > nextMark) table.delete(id);
    prune(userId, nextMark);
    let ask = false;
    for (const id of blocked) {
      if (id <= nextMark) continue;
      const row = table.get(id) ?? { ticks: 0, escalatedAt: null };
      row.ticks++;
      table.set(id, row);
      if (row.ticks >= HELD_TICKS_BEFORE_ESCALATION && row.escalatedAt === null) {
        row.escalatedAt = deps.now();
        ask = true;
        let rel = released.get(userId);
        if (!rel) {
          rel = new Set();
          released.set(userId, rel);
        }
        rel.add(id);
      }
    }
    return ask;
  }

  async function fullWalk(userId: string, prefs: TextsImportPrefs, signal: AbortSignal, ids: string[]): Promise<TextsCheckResult> {
    const plan = deps.resolvePlan(userId, prefs.filters);
    const startedAtMs = deps.now();
    const r = await deps.importMessages(userId, plan, {
      background: true,
      signal,
      sink: (b) => ids.push(...b.messageIds),
    });
    if (r.alreadyInProgress) return shape({ skipped: "busy" });
    const low = diskRefused(userId, r);
    if (low) return low;
    const cancelled = r.cancelled === true;
    if (r.success && !cancelled) {
      // The seed was read before the walk; every row at or below it was walked.
      const seed = typeof r.seedMaxRowId === "number" ? r.seedMaxRowId : 0;
      marks.set(userId, seed);
      // S5: drop every held and released row. The walk covered every row the fast path has seen (they were at or
      // below the seed) — except after a Messages database restore lowered MAX, when a ROWID above the seed may be
      // reused by a different message: an old release must never skip it.
      held.delete(userId);
      released.delete(userId);
      deps.recordMacImportRun(userId, startedAtMs);
      // A null reach leaves deepest_import_start as it was (a newer-only walk cannot make it later).
      deps.recordImport(userId, null);
      try {
        await deps.refreshRecency(userId);
      } catch (e) {
        deps.log.warn(`${LOG} recency refresh failed after the background walk`, { code: e instanceof Error ? e.name : "unknown" });
      }
      await expandThenRecord(userId, deps);
      // BACKLOG-4274 PR-C (M8): what the dashboard's messages leg reads, for a reuse within the age window.
      const walkSummary: TextsWalkSummary = {
        messagesImported: r.messagesImported,
        messagesSkipped: r.messagesSkipped,
        attachmentsImported: r.attachmentsImported,
        attachmentsUpdated: r.attachmentsUpdated,
        attachmentsSkipped: r.attachmentsSkipped,
        duration: r.duration,
        ...(r.totalAvailable !== undefined ? { totalAvailable: r.totalAvailable } : {}),
        ...(r.wasCapped !== undefined ? { wasCapped: r.wasCapped } : {}),
        ...(r.coveredCount !== undefined ? { coveredCount: r.coveredCount } : {}),
        ...(r.attachmentsRefusedForSpace !== undefined ? { attachmentsRefusedForSpace: r.attachmentsRefusedForSpace } : {}),
      };
      return shape({ ...rowsOf(ids), ranFullWalk: true, walkSummary });
    }
    // Cancelled: the walk stays due (the scheduler). Failed: recorded as walked, retried in 60 min.
    return shape({ ...rowsOf(ids), cancelled });
  }

  async function fastTick(userId: string, prefs: TextsImportPrefs, mark: number, signal: AbortSignal, ids: string[]): Promise<TextsCheckResult> {
    const started = deps.now();
    const plan = deps.resolvePlan(userId, prefs.filters);
    const r = await deps.importMessages(userId, plan, {
      background: true,
      signal,
      fast: { afterRowId: mark, releasedRowIds: released.get(userId) },
      sink: (b) => ids.push(...b.messageIds),
    });
    if (r.alreadyInProgress) return shape({ skipped: "busy" });
    const low = diskRefused(userId, r);
    if (low) return low;
    const fp = r.fastPath;
    const cancelled = r.cancelled === true;
    // C-FAST-19: the mark moves only after a completed, uncancelled run.
    if (!r.success || cancelled || !fp) return shape({ ...rowsOf(ids), cancelled });
    marks.set(userId, fp.nextMark);
    const heldEscalation = noteHeld(userId, mark, fp.blockedRowIds, fp.nextMark);
    deps.log.debug(`${LOG} texts check`, {
      mode: "fast",
      rowsRead: fp.rowsRead,
      stored: fp.stored,
      present: fp.present,
      skipped: fp.skipped,
      held: fp.held + fp.failed,
      ms: deps.now() - started,
    });
    return shape({ ...rowsOf(ids), batchFilled: fp.batchFilled, heldEscalation });
  }

  return {
    markFor: (userId) => marks.get(userId),
    /**
     * BACKLOG-4274 PR-C (M9): a person's completed delta walk, over the window a background walk uses (filters
     * from a successful read), counts as this user's walk: the mark is the seed read BEFORE that walk, exactly as
     * after a background walk (`fullWalk` above), and held / released rows are dropped (S5). The caller
     * (the scheduler's `noteInteractiveWalk`) checks the conditions; this only writes the state.
     */
    adoptWalk(userId: string, seed: number): void {
      ensureSubscribed();
      marks.set(userId, seed);
      held.delete(userId);
      released.delete(userId);
    },
    async run(userId: string, o: CheckRunOptions): Promise<TextsCheckResult> {
      const ids: string[] = [];
      try {
        if (deps.platform !== "darwin") return UNAVAILABLE_TEXTS_RESULT;
        ensureSubscribed();
        // Filters and source: the walk reads them; a fast tick uses the cache only.
        // Nothing known → hold: import nothing (an upload follows an import, and an
        // unknown choice may be "not this Mac").
        const prefs = o.full ? await deps.readPrefsForWalk(userId) : deps.getPrefs(userId);
        if (!prefs) return shape({});
        // BACKLOG-3749: an unknown or absent source is the Mac default (on); only a
        // known other source (iPhone Sync, Android) switches the Mac's texts off.
        if (!macMessagesSyncOnMain(prefs.source)) return UNAVAILABLE_TEXTS_RESULT;
        if (o.signal.aborted) return shape({ cancelled: true });
        if (deps.isSyncInFlight(userId)) return shape({ skipped: "busy" });
        // S4: refused for disk space less than 10 min ago → not available, without running the preflight again.
        const refusedAt = diskRefusedAt.get(userId);
        if (refusedAt !== undefined && deps.now() - refusedAt < LOW_DISK_RECHECK_MS) return UNAVAILABLE_TEXTS_RESULT;
        if (o.full) return await fullWalk(userId, prefs, o.signal, ids);
        const mark = marks.get(userId);
        // No mark for this user: nothing until a full walk seeds one (the scheduler decides when).
        if (mark === undefined) return shape({});
        return await fastTick(userId, prefs, mark, o.signal, ids);
      } catch (e) {
        deps.log.warn(`${LOG} texts check failed`, { full: o.full, code: e instanceof Error ? e.name : "unknown" });
        // Never rejects. A full tick that failed is a failed walk; rows already committed are still reported.
        return shape({ ...rowsOf(ids) });
      }
    },
  };
}

/** The real wiring. Collaborators are required on first use, so loading this module loads none of them. */
/* eslint-disable @typescript-eslint/no-require-imports */
function realDeps(): TextsCheckDeps {
  const svc = () => require("../macOSMessagesImportService").default;
  const logService = () => require("../logService").default;
  return {
    platform: process.platform,
    importMessages: (userId, plan, options) => svc().importMessages(userId, undefined, plan, options),
    isSyncInFlight: (userId) => require("../messagesSyncTrigger").isMessagesSyncInFlight(userId),
    getPrefs: getTextsImportPrefs,
    readPrefsForWalk: async (userId) =>
      (
        await readTextsImportPrefsForWalk(userId, {
          getPreferences: (u) => require("../supabaseService").default.getPreferences(u),
          readCopy: (u) => require("../preferencesMirror").readPreferencesCopy(u),
        })
      ).prefs,
    resolvePlan: (userId, filters) =>
      require("../importPlanInputs").resolveImportPlanFromFilters({ userId, mode: "delta", storedFilters: filters }),
    recordMacImportRun: (userId, at) => require("../macImportMarker").recordMacImportRun(userId, at),
    recordImport: (userId, reach) => require("../db/messageImportStateService").recordImport(userId, reach),
    refreshRecency: (userId) => require("../messageRecencyRefresh").refreshMessageRecencyAfterImport(userId),
    expandThreads: (userId) => require("../autoLinkService").expandAttachedThreadsForUser(userId),
    recordExpansionRun: (userId) => require("../db/messageImportStateService").recordExpansionRun(userId),
    onPrefsCleared: onTextsImportPrefsCleared,
    now: () => Date.now(),
    log: {
      debug: (m, d) => void logService().debug(m, "BackgroundSync", d),
      warn: (m, d) => void logService().warn(m, "BackgroundSync", d),
    },
  };
}
/* eslint-enable @typescript-eslint/no-require-imports */

export const textsCheck: TextsCheck = createTextsCheck(realDeps());
