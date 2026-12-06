// ============================================
// AUDIT COVERAGE SERVICE (BACKLOG-2292)
//
// Read-side detection for the audit-window completeness guarantee ("an audit can
// never be silently incomplete"). Answers two questions from the LOCAL DB only
// (no device scan, no provider call):
//   - getAuditCoverage(userId, proposedStartISO): does a proposed audit start
//     predate the imported messages floor and/or the cached email floor? (drives
//     the Layer-1 date-selection popup)
//   - checkExportCompleteness(transactionId, userId): is this transaction's
//     messages coverage complete for its saved audit window? (drives the Layer-3
//     export gate)
//
// FLOOR-OF-RECORD (SR-correction b): the messages floor is ALWAYS MIN(sent_at)
// over non-reaction sms/imessage rows — ground truth, backed by
// idx_messages_user_sent. message_import_state is used ONLY for staleness
// (last_import_at vs last_expansion_at), never as a coverage watermark.
//
// All floors are returned as ISO strings and compared by epoch-ms via
// isBeforeFloor (SR-correction f) — never Date-vs-string coercion.
// ============================================

import os from "os";
import * as Sentry from "@sentry/electron/main";
import { dbGet, dbAll, dbRun } from "./db/core/dbConnection";
import {
  EMAIL_SYNC_FLOOR_SQL,
  MESSAGES_FLOOR_SQL,
  TRANSACTION_WINDOW_SQL,
  MESSAGES_FLOOR_BY_SOURCE_SQL,
  SOURCE_COVERAGE_ROWS_SQL,
  SOURCE_COVERAGE_UPSERT_SQL,
  SOURCE_COVERAGE_DELETE_SQL,
} from "./db/auditCoverageSql";
import { isExpansionStale, getDeepestImportStart } from "./db/messageImportStateService";
import { getRcsCacheRun } from "./db/rcsCacheRunsDbService";
import { getChatCoverage, linkedChatHashes } from "./db/rcsChatCoverageDbService";
import permissionService from "./permissionService";
import logService from "./logService";
import { getSourceFloorsWaitMs, readSourceFloors } from "./sourceCoverageFloors";
// Test helpers and the warm entry point live with the cache (Electron-free module).
export {
  SOURCE_FLOORS_WAIT_MS,
  SOURCE_FLOORS_WORKER_TIMEOUT_MS,
  resetSourceFloorsCacheForTests,
  setSourceFloorsWaitMsForTests,
  warmSourceCoverage,
} from "./sourceCoverageFloors";
import type { SourceFloorRow } from "./db/wizardMessageScansDb";
import { computeTransactionDateRange } from "../utils/emailDateRange";
import { getIphoneDealCoverage, getIphoneUserCoverage, type IphoneDealCoverage } from "./iphoneCoverageService";
// BACKLOG-2562: the ONE definition of "is this deal live?" (see the call site).
import { isLiveTransactionStatus } from "./transactionEligibility";
import {
  isBeforeFloor,
  type AuditCoverageResult,
  type ExportCompletenessResult,
  type SourceCoverage,
  type SourceCoverageGap,
  type TextCoverageResult,
  type TextSource,
} from "../types/auditCoverage";

// ============================================
// BACKLOG-3663: per-source text coverage
// ============================================

const TEXT_SOURCES: readonly TextSource[] = ["iphone", "mac", "android_companion", "google_messages"];
/** A source "covers" an audit start when its floor is no more than this after it. */
export const COVERAGE_TOLERANCE_MS = 24 * 60 * 60 * 1000;

/**
 * How far back each text source reaches, for one user. Never throws (→ []).
 *  - Google Messages: message_source_coverage (written by the cache commit,
 *    only when a run read down to its floor) — exact; null = never complete.
 *  - Mac: message_import_state.deepest_import_start (exact), else the oldest
 *    Mac text (approximate).
 *  - iPhone (BACKLOG-3892 S2, SR D1): the current phone's recorded interval
 *    (iphone_device_coverage) ONLY. Never the oldest stored text: once sync reads
 *    only the lookback, that text is whichever deal chat was read furthest back.
 *    No row = null ("never").
 *  - Android companion: a recorded coverage row when its importer writes one
 *    (follow-up), else the oldest text (approximate).
 */
export function getSourceCoverage(userId: string): SourceCoverage[] {
  try {
    return buildSourceCoverage(userId, dbAll<SourceFloorRow>(MESSAGES_FLOOR_BY_SOURCE_SQL, [userId]));
  } catch (error) {
    logService.warn("[BACKLOG-3663] getSourceCoverage failed (non-fatal)", "AuditCoverage", {
      error: error instanceof Error ? error.message : String(error),
    });
    return [];
  }
}

/**
 * BACKLOG-3837 follow-up — the per-source floors (MESSAGES_FLOOR_BY_SOURCE_SQL:
 * json_extract over EVERY text row of the user; 1.9 s at 668k messages warm, ~70 s
 * cold on the PC) are read ONLY on a dedicated worker, never on the main thread.
 *
 * On the PC the read went to the SHARED contact worker with a 30 s timeout; every call
 * timed out and fell back to the same scan on main, blocking it for 104 s after a sync.
 * Now:
 *  - the read runs on a worker of its own (cannot queue behind the shared worker), with
 *    a long timeout — nothing on main waits for it;
 *  - a caller waits at most SOURCE_FLOORS_WAIT_MS, then gets `null` ("pending"), and the
 *    read carries on and fills the cache;
 *  - one read per user at a time (concurrent callers share it);
 *  - the answer is cached against a token of the messages writes
 *    (db/sourceCoverageInputTracker.ts) captured at the START of the read, so a write
 *    made while it runs makes the next call read again.
 * No path reads the floors on main: a worker that cannot start, fails, or times out
 * leaves the answer unknown (`null`), never "covered".
 */
const PENDING = Symbol("pending");

/**
 * `getSourceCoverage` without the main-thread scan. `null` = not known yet (the read
 * is still running, or failed): callers report "pending", never "covered". Never throws.
 */
export async function getSourceCoverageAsync(userId: string): Promise<SourceCoverage[] | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const budget = new Promise<typeof PENDING>((resolve) => {
    timer = setTimeout(() => resolve(PENDING), getSourceFloorsWaitMs());
    timer.unref?.();
  });
  const rows = await Promise.race([readSourceFloors(userId), budget]);
  clearTimeout(timer);
  if (rows === PENDING) {
    logService.info(`[BACKLOG-3837] source coverage floors not ready within ${getSourceFloorsWaitMs()}ms; reported as pending`, "AuditCoverage");
    return null;
  }
  if (rows === null) return null;
  try {
    return buildSourceCoverage(userId, rows);
  } catch (error) {
    logService.warn("[BACKLOG-3663] getSourceCoverage failed (non-fatal)", "AuditCoverage", {
      error: error instanceof Error ? error.message : String(error),
    });
    return null;
  }
}

/**
 * The user's iPhone coverage (current phone joined with earlier phones, capped at each
 * phone's oldest text — BACKLOG-3892 W3/W3b); a read failure is "unknown" (null).
 */
function readCurrentIphone(userId: string): IphoneDealCoverage | null {
  try {
    return getIphoneUserCoverage(userId);
  } catch (error) {
    logService.warn("[BACKLOG-3892] iPhone coverage read failed (treated as unknown)", "AuditCoverage", {
      error: error instanceof Error ? error.message : String(error),
    });
    return null;
  }
}

function buildSourceCoverage(userId: string, floorRows: readonly SourceFloorRow[]): SourceCoverage[] {
  const floors = new Map<string, { floor: string | null; n: number }>();
  for (const r of floorRows) {
    floors.set(r.source, { floor: r.floor, n: r.n });
  }
  const recorded = new Map<string, { coveredSince: string | null; lastSyncAt: string | null }>();
  for (const r of dbAll<{ source: string; coveredSince: string | null; lastSyncAt: string | null }>(SOURCE_COVERAGE_ROWS_SQL, [userId])) {
    recorded.set(r.source, { coveredSince: r.coveredSince, lastSyncAt: r.lastSyncAt });
  }
  const deepestMac = getDeepestImportStart(userId);
  // BACKLOG-3892 S2 (D1): the iPhone floor of record is the phone's own row.
  const iphone = readCurrentIphone(userId);
  const out: SourceCoverage[] = [];
  for (const source of TEXT_SOURCES) {
    const f = floors.get(source);
    const rec = recorded.get(source);
    const hasRows = !!f && f.n > 0;
    if (!hasRows && !rec && !(source === "mac" && deepestMac) && !(source === "iphone" && iphone)) continue;
    let coveredSince: string | null;
    let approximate: boolean;
    let incompleteChats: number | undefined;
    if (source === "google_messages") {
      coveredSince = rec?.coveredSince ?? null;
      approximate = false;
      // L2: the gap is not hidden — the last full run's not-settled chats.
      const run = getRcsCacheRun(userId);
      incompleteChats = run && run.reachedFloor ? run.notSettledChats : 0;
    } else if (source === "mac") {
      coveredSince = deepestMac ?? rec?.coveredSince ?? f?.floor ?? null;
      approximate = !deepestMac && !rec?.coveredSince;
    } else if (source === "iphone") {
      coveredSince = iphone?.coveredSince ?? null;
      approximate = iphone?.approximate ?? false;
      out.push({
        source,
        coveredSince,
        lastSyncAt: iphone?.lastSyncAt ?? null,
        approximate,
        hasRows,
        ...(iphone ? { who: null, cappedByPhone: iphone.cappedByPhone, previousPhone: iphone.previousPhone } : {}),
      });
      continue;
    } else {
      coveredSince = rec?.coveredSince ?? f?.floor ?? null;
      approximate = !rec?.coveredSince;
    }
    out.push({ source, coveredSince, lastSyncAt: rec?.lastSyncAt ?? null, approximate, hasRows, ...(incompleteChats ? { incompleteChats } : {}) });
  }
  return out;
}

/**
 * SR (2026-10-02): one transaction's text coverage. For Google Messages, the
 * per-thread coverage of the chats LINKED to this transaction is preferred:
 * a deal chat may be read further back than the months setting. Each linked
 * chat counts as far back as the earlier of its own row and the source row;
 * the transaction is covered as far as its LEAST covered linked chat. No
 * linked chat (or a read failure) falls back to the source row, which can
 * only over-warn. Never throws.
 */
export function getTransactionSourceCoverage(userId: string, transactionId: string): SourceCoverage[] {
  return withIphoneDealCoverage(withLinkedChatCoverage(getSourceCoverage(userId), userId, transactionId), userId, transactionId);
}

/** BACKLOG-3837: `getTransactionSourceCoverage` off main; `null` = pending. Never throws. */
export async function getTransactionSourceCoverageAsync(userId: string, transactionId: string): Promise<SourceCoverage[] | null> {
  const coverage = await getSourceCoverageAsync(userId);
  return coverage ? withIphoneDealCoverage(withLinkedChatCoverage(coverage, userId, transactionId), userId, transactionId) : null;
}

/**
 * BACKLOG-3892 S2 (SR D2): the iPhone line of one deal = its least covered member
 * (contact handles, linked iPhone chats) on the current phone. A read failure
 * reports the iPhone source as unknown ("never"), never covered.
 */
function withIphoneDealCoverage(coverage: SourceCoverage[], userId: string, transactionId: string): SourceCoverage[] {
  const ip = coverage.find((c) => c.source === "iphone");
  if (!ip) return coverage;
  let deal: IphoneDealCoverage | null;
  try {
    deal = getIphoneDealCoverage(userId, transactionId);
  } catch (error) {
    logService.warn("[BACKLOG-3892] iPhone deal coverage failed (treated as unknown)", "AuditCoverage", {
      error: error instanceof Error ? error.message : String(error),
    });
    deal = null;
  }
  const coveredSince = deal?.coveredSince ?? null;
  return coverage.map((c) =>
    c === ip
      ? {
          ...c,
          coveredSince,
          approximate: deal?.approximate ?? false,
          lastSyncAt: deal?.lastSyncAt ?? c.lastSyncAt,
          who: deal?.who ?? null,
          cappedByPhone: deal?.cappedByPhone ?? null,
          previousPhone: deal?.previousPhone ?? false,
        }
      : c,
  );
}

/**
 * BACKLOG-3892 S2 (SR D3b): whether one deal's iPhone texts reach its audit start.
 * Unknown (no phone row, or a read failure) is a gap, never covered.
 * BACKLOG-3892 W: also the start gap itself (with the person, W4) and the end gap (W1).
 */
export function iphoneDealGap(
  userId: string,
  transactionId: string,
  auditStartISO: string | null,
  auditEndISO: string | null = null,
  nowMs: number = Date.now(),
): { gap: boolean; coveredSince: string | null; startGap?: SourceCoverageGap; endGap?: SourceCoverageGap } {
  if (!auditStartISO) return { gap: false, coveredSince: null };
  let deal: IphoneDealCoverage | null = null;
  try {
    deal = getIphoneDealCoverage(userId, transactionId);
  } catch (error) {
    logService.warn("[BACKLOG-3892] iPhone deal coverage failed (treated as a gap)", "AuditCoverage", {
      error: error instanceof Error ? error.message : String(error),
    });
  }
  const coveredSince = deal?.coveredSince ?? null;
  const gaps = sourceCoverageGaps(
    [{
      source: "iphone",
      coveredSince,
      lastSyncAt: deal?.lastSyncAt ?? null,
      approximate: deal?.approximate ?? false,
      hasRows: true,
      who: deal?.who ?? null,
      cappedByPhone: deal?.cappedByPhone ?? null,
      previousPhone: deal?.previousPhone ?? false,
    }],
    auditStartISO,
    "iphone",
    auditEndISO,
    nowMs,
  );
  const startGap = gaps.find((g) => g.kind !== "newer");
  const endGap = gaps.find((g) => g.kind === "newer");
  return { gap: !!startGap, coveredSince, ...(startGap ? { startGap } : {}), ...(endGap ? { endGap } : {}) };
}

function withLinkedChatCoverage(coverage: SourceCoverage[], userId: string, transactionId: string): SourceCoverage[] {
  try {
    const gm = coverage.find((c) => c.source === "google_messages");
    if (!gm) return coverage;
    const hashes = linkedChatHashes(transactionId, userId);
    if (hashes.length === 0) return coverage;
    const own = getChatCoverage(userId, hashes);
    const source = gm.coveredSince ? Date.parse(gm.coveredSince) : NaN;
    let least: number | null = null;
    for (const h of hashes) {
      const row = own.get(h);
      const mine = row ? Date.parse(row) : NaN;
      const eff = Number.isFinite(mine) && Number.isFinite(source) ? Math.min(mine, source)
        : Number.isFinite(mine) ? mine
          : source;
      if (!Number.isFinite(eff)) return coverage; // one linked chat not covered at all: the source row says it
      if (least === null || eff > least) least = eff;
    }
    if (least === null) return coverage;
    const coveredSince = new Date(least).toISOString();
    return coverage.map((c) => (c === gm ? { ...c, coveredSince } : c));
  } catch (error) {
    logService.warn("[SR 2026-10-02] per-thread coverage failed (source coverage used)", "AuditCoverage", {
      error: error instanceof Error ? error.message : String(error),
    });
    return coverage;
  }
}

/** BACKLOG-3892 W1: the sources with an end-of-sync marker (the companion has none). */
const END_CHECKED: ReadonlySet<TextSource> = new Set<TextSource>(["iphone", "mac", "google_messages"]);

/**
 * Which sources do not reach back to the audit start. BACKLOG-3892 W2: only the CHOSEN
 * source when there is one (a source the user switched away from is not theirs to
 * sync); only when no source is chosen, the sources the user has texts from (SR).
 * A source with no full read yet is "never"; one whose floor is more than a day after
 * the start is "later".
 *
 * BACKLOG-3892 W1 (founder 976520e8, f240c29a): the END check — a source whose last
 * sync is more than a day before min(audit end, now) gets a second gap, "newer"
 * (newer texts may be missing). No end check for a source with no start coverage (it
 * is "never" already), with no sync marker (unknown), or without one (the companion).
 */
export function sourceCoverageGaps(
  coverage: readonly SourceCoverage[],
  auditStartISO: string | null,
  chosen: TextSource | null,
  auditEndISO: string | null = null,
  nowMs: number = Date.now(),
): SourceCoverageGap[] {
  if (!auditStartISO) return [];
  const start = Date.parse(auditStartISO);
  if (!Number.isFinite(start)) return [];
  const endMs = auditEndISO ? Date.parse(auditEndISO) : NaN;
  const requiredEnd = Number.isFinite(endMs) ? Math.min(endMs, nowMs) : nowMs;
  const bySource = new Map(coverage.map((c) => [c.source, c]));
  const relevant = chosen
    ? new Set<TextSource>([chosen])
    : new Set<TextSource>(coverage.filter((c) => c.hasRows).map((c) => c.source));
  const gaps: SourceCoverageGap[] = [];
  for (const source of TEXT_SOURCES) {
    if (!relevant.has(source)) continue;
    const c = bySource.get(source);
    const person = source === "iphone" && c
      ? { who: c.who ?? null, cappedByPhone: c.cappedByPhone ?? null, previousPhone: c.previousPhone ?? false }
      : {};
    if (!c || !c.coveredSince) {
      gaps.push({ source, coveredSince: null, approximate: c?.approximate ?? false, kind: "never", ...person });
      continue;
    }
    const since = Date.parse(c.coveredSince);
    if (Number.isFinite(since) && since - start > COVERAGE_TOLERANCE_MS) {
      gaps.push({ source, coveredSince: c.coveredSince, approximate: c.approximate, kind: "later", ...person });
    } else if ((c.incompleteChats ?? 0) > 0) {
      gaps.push({ source, coveredSince: c.coveredSince, approximate: c.approximate, kind: "incomplete", incompleteChats: c.incompleteChats });
    }
    const last = c.lastSyncAt ? Date.parse(c.lastSyncAt) : NaN;
    if (END_CHECKED.has(source) && Number.isFinite(last) && last < requiredEnd - COVERAGE_TOLERANCE_MS) {
      gaps.push({
        source,
        coveredSince: c.coveredSince,
        approximate: c.approximate,
        kind: "newer",
        lastSyncAt: c.lastSyncAt,
        requiredEndISO: new Date(requiredEnd).toISOString(),
      });
    }
  }
  return gaps;
}

/** Record a source's coverage (inside the caller's transaction when there is one). */
export function recordSourceCoverage(userId: string, source: TextSource, coveredSinceISO: string | null, lastSyncISO: string): void {
  dbRun(SOURCE_COVERAGE_UPSERT_SQL, [userId, source, coveredSinceISO, lastSyncISO]);
}

/** Force re-import of a source: its coverage is gone too. */
export function forgetSourceCoverage(userId: string, source: TextSource): void {
  dbRun(SOURCE_COVERAGE_DELETE_SQL, [userId, source]);
}

/** BACKLOG-3663: the Texts tab's coverage for one transaction. Never throws. */
export function getTransactionTextCoverage(
  transactionId: string,
  userId: string,
  chosen: TextSource | null,
): TextCoverageResult {
  try {
    const txn = dbGet<{ started_at: string | null; created_at: string | null; closed_at: string | null; status: string | null }>(
      TRANSACTION_WINDOW_SQL,
      [transactionId, userId],
    );
    if (!txn || !isLiveTransactionStatus(txn.status)) return { success: true, auditStartISO: null, gaps: [] };
    const range = computeTransactionDateRange(txn);
    const auditStartISO = range.start.toISOString();
    return {
      success: true,
      auditStartISO,
      gaps: sourceCoverageGaps(getTransactionSourceCoverage(userId, transactionId), auditStartISO, chosen, range.end.toISOString()),
    };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return { success: false, auditStartISO: null, gaps: [], error: message };
  }
}

/**
 * The messages floor-of-record: MIN(sent_at) over the user's non-reaction
 * sms/imessage rows. Null when no texts are imported. Mirrors the message half
 * of getEarliestCommunicationDate (reaction-excluded, duplicate-excluded) but
 * GLOBAL (not per-contact). Index-backed by idx_messages_user_sent.
 *
 * NEVER throws — this is called on the error path of the messages trigger
 * (runEnsure's catch) and from a fire-and-forget background trigger, where a
 * DB-not-ready read must degrade to "no floor" (null ⇒ no gap) rather than
 * surface a second throw and crash the caller.
 */
export function getMessagesFloorISO(userId: string): string | null {
  try {
    const row = dbGet<{ floor: string | null }>(
      MESSAGES_FLOOR_SQL,
      [userId],
    );
    return row?.floor ?? null;
  } catch (error) {
    logService.warn("[BACKLOG-2292] getMessagesFloorISO read failed (degrading to null)", "AuditCoverage", {
      error: error instanceof Error ? error.message : String(error),
    });
    return null;
  }
}

interface EmailFloorInfo {
  /** MAX(oldest_cached_at) across active accounts when ALL are bounded; else null. */
  floorISO: string | null;
  /** An active account has no lower bound ⇒ coverage cannot be proven ⇒ gap. */
  hasUnboundedActive: boolean;
  activeAccountCount: number;
}

/**
 * The email cache floor across ACTIVE email accounts.
 *
 * SR-correction (c): a SQL MAX(oldest_cached_at) silently DROPS NULLs, so an
 * active account that has never established a lower bound would falsely report
 * "covered". Mirror planFetchWindows (bounded < accounts ⇒ uncovered): if ANY
 * active account is unbounded, there is a gap and floorISO is null. Only when
 * EVERY active account is lower-bounded is MAX(oldest_cached_at) a valid floor.
 */
export function getEmailFloor(userId: string): EmailFloorInfo {
  const rows = dbAll<{ oldest_cached_at: string | null }>(
    EMAIL_SYNC_FLOOR_SQL,
    [userId],
  );
  if (rows.length === 0) {
    return { floorISO: null, hasUnboundedActive: false, activeAccountCount: 0 };
  }
  const hasUnboundedActive = rows.some((r) => !r.oldest_cached_at);
  if (hasUnboundedActive) {
    return { floorISO: null, hasUnboundedActive: true, activeAccountCount: rows.length };
  }
  let maxOldest: string | null = null;
  for (const r of rows) {
    if (
      r.oldest_cached_at &&
      (!maxOldest ||
        new Date(r.oldest_cached_at).getTime() > new Date(maxOldest).getTime())
    ) {
      maxOldest = r.oldest_cached_at;
    }
  }
  return { floorISO: maxOldest, hasUnboundedActive: false, activeAccountCount: rows.length };
}

/**
 * Whether a targeted messages import can actually run on this device: macOS with
 * Full Disk Access. Non-macOS / no-FDA installs degrade gracefully — the popup
 * and export gate still surface the gap, but the "Update now" import is a no-op
 * (the export gate then offers "Export anyway").
 */
export async function isMessagesImporterAvailable(): Promise<boolean> {
  if (os.platform() !== "darwin") return false;
  try {
    const check = await permissionService.checkFullDiskAccess();
    return check.hasPermission === true;
  } catch {
    return false;
  }
}

/**
 * BACKLOG-4274 P3: whether "Update now" (an import of THIS Mac's Messages) is
 * offered. Only when the renderer-sent chosen source is this Mac, or none was
 * sent; another chosen source is never offered it and is not probed. Using the
 * renderer's own `chosen` keeps "offered" equal to what the renderer believes.
 */
async function macImporterOffered(chosen: TextSource | null): Promise<boolean> {
  if (chosen !== null && chosen !== "mac") return false;
  return isMessagesImporterAvailable();
}

/**
 * Coverage for a PROPOSED audit start (date-selection time). Never throws — on
 * error returns a safe "no gap" result so the create/edit flow is never blocked
 * by a detection failure (the export gate remains the backstop).
 */
export async function getAuditCoverage(
  userId: string,
  proposedStartISO: string,
  // BACKLOG-3892 S2 (SR D3a): the user's import source, so a chosen source with no
  // texts yet is still checked (as get-text-coverage does).
  chosen: TextSource | null = null,
  // BACKLOG-3892 W1: the proposed audit end (null = open: today), for the end check.
  proposedEndISO: string | null = null,
): Promise<AuditCoverageResult> {
  try {
    const messagesFloorISO = getMessagesFloorISO(userId);
    const email = getEmailFloor(userId);
    const messagesImporterAvailable = await macImporterOffered(chosen);
    // BACKLOG-3837: the per-source floors are read on a dedicated worker only; null = pending.
    const sourceCoverage = await getSourceCoverageAsync(userId);

    const needsMessagesImport = isBeforeFloor(proposedStartISO, messagesFloorISO);
    const needsEmailBackfill =
      email.hasUnboundedActive || isBeforeFloor(proposedStartISO, email.floorISO);

    return {
      success: true,
      messagesFloorISO,
      emailFloorISO: email.floorISO,
      needsMessagesImport,
      needsEmailBackfill,
      expansionStale: isExpansionStale(userId),
      messagesImporterAvailable,
      // Unknown is never reported as "no gaps": pending, and no sourceGaps at all.
      ...(sourceCoverage
        ? {
            sourceGaps: sourceCoverageGaps(
              sourceCoverage,
              proposedStartISO,
              chosen,
              // The End Date as the export reads it (local end of that day); open = today.
              proposedEndISO
                ? computeTransactionDateRange({ started_at: proposedStartISO, closed_at: proposedEndISO }).end.toISOString()
                : null,
            ),
          }
        : { sourceCoveragePending: true }),
    };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    logService.warn("[BACKLOG-2292] getAuditCoverage failed (non-fatal)", "AuditCoverage", {
      error: message,
    });
    Sentry.captureException(error, {
      tags: { component: "audit_coverage", operation: "getAuditCoverage" },
      level: "warning",
    });
    return {
      success: false,
      messagesFloorISO: null,
      emailFloorISO: null,
      needsMessagesImport: false,
      needsEmailBackfill: false,
      expansionStale: false,
      messagesImporterAvailable: false,
      error: message,
    };
  }
}

/**
 * Export completeness backstop (Layer 3). A transaction's messages coverage is
 * complete when the messages floor reaches back to (or before) its audit start
 * AND expansion is not stale. A null floor (no texts imported at all) is treated
 * as complete — a targeted import only WIDENS an existing floor; initial import
 * is a separate concern (Settings). Never throws.
 */
export async function checkExportCompleteness(
  transactionId: string,
  userId: string,
  // BACKLOG-3892 S2 (SR D3b): the user's import source. For iPhone the texts half
  // of `complete` is the deal's iPhone coverage (D2 rows), not the global floor.
  chosen: TextSource | null = null,
): Promise<ExportCompletenessResult> {
  try {
    const txn = dbGet<{
      started_at: string | null;
      created_at: string | null;
      closed_at: string | null;
      status: string | null;
    }>(
      TRANSACTION_WINDOW_SQL,
      [transactionId, userId],
    );

    const messagesFloorISO = getMessagesFloorISO(userId);
    const expansionStale = isExpansionStale(userId);
    const messagesImporterAvailable = await macImporterOffered(chosen);

    // BACKLOG-2308: a rejected transaction is a dead deal with NO audit-completeness
    // obligation. The import floor (readNonRejectedTransactions) EXCLUDES
    // rejected, so the sync would never widen the floor to cover it — demanding
    // coverage here would be a permanent false-incomplete the sync can never
    // heal. Treat as complete (no gap).
    //
    // BACKLOG-2562: "keep this rule in lock-step with the floor sites by hand"
    // is what this comment used to say, and by hand is exactly how
    // autoLinkService drifted. The rule now has ONE definition in
    // `transactionEligibility`. Note that `isLiveTransactionStatus` treats a
    // NULL status as LIVE, which is what `status === "rejected"` did here —
    // the swap is behaviour-neutral, including for NULL.
    if (!isLiveTransactionStatus(txn?.status)) {
      return {
        success: true,
        complete: true,
        messagesFloorISO,
        auditStartISO: null,
        needsMessagesImport: false,
        expansionStale,
        messagesImporterAvailable,
      };
    }

    const range = txn ? computeTransactionDateRange(txn) : null;
    const auditStartISO = range ? range.start.toISOString() : null;
    const auditEndISO = range ? range.end.toISOString() : null;

    // Raw gap: the audit start predates the imported floor (floor non-null).
    const needsMessagesImport = isBeforeFloor(auditStartISO, messagesFloorISO);

    // SR D2: complete when expansion is current AND either (a) the floor already
    // reaches the audit start, OR (b) a targeted import has scanned the device
    // back to (or before) THIS audit start. Requirement (b) is proven by
    // deepest_import_start <= auditStart — NOT a global "an import once ran"
    // boolean, which would falsely latch complete if a prior SHALLOW import
    // succeeded and the start was later moved earlier while the widening import
    // could no longer run (e.g. Full Disk Access lost after an OS update). A
    // floor still above the audit start with a deep-enough scan means no older
    // texts exist on the device (complete); with a shallow scan it means we have
    // NOT looked that far back yet (incomplete). Compared by epoch-ms via
    // isBeforeFloor with an explicit non-null guard (SR-correction f).
    const deepestImportStartISO = getDeepestImportStart(userId);
    const importReachesAuditStart =
      deepestImportStartISO !== null &&
      auditStartISO !== null &&
      !isBeforeFloor(auditStartISO, deepestImportStartISO); // auditStart >= deepest
    // BACKLOG-3892 S2 (SR D3b): an iPhone user's texts are complete when this deal's
    // iPhone coverage reaches its audit start, and not otherwise — whatever the
    // global oldest-text floor says (after S1 it is no longer how far the phone was
    // read). Only "Sync iPhone" can clear an iPhone gap (the next sync reads the
    // deal's chats back to its start); the Mac "Update now" cannot.
    const iphone = chosen === "iphone" ? iphoneDealGap(userId, transactionId, auditStartISO, auditEndISO) : null;
    const complete = iphone
      ? !expansionStale && !iphone.gap
      : !expansionStale && (!needsMessagesImport || importReachesAuditStart);
    const txSourceCoverage = await getTransactionSourceCoverageAsync(userId, transactionId);
    // BACKLOG-3892 W2: the chosen source only (the hasRows set when none is chosen).
    const sourceGaps = txSourceCoverage
      ? sourceCoverageGaps(txSourceCoverage, auditStartISO, chosen, auditEndISO)
      : null;
    // BACKLOG-3892 W: the chosen source's own start and end lines. iPhone: from the
    // deal's iPhone coverage (synchronous, never pending); others: from sourceGaps.
    const ownGaps = chosen && chosen !== "iphone" ? (sourceGaps ?? []).filter((g) => g.source === chosen) : [];
    const textStartGap = iphone ? iphone.startGap : ownGaps.find((g) => g.kind !== "newer");
    const textEndGap = iphone ? iphone.endGap : ownGaps.find((g) => g.kind === "newer");

    return {
      success: true,
      complete,
      messagesFloorISO,
      auditStartISO,
      needsMessagesImport,
      expansionStale,
      messagesImporterAvailable,
      ...(iphone ? { iphoneGap: iphone.gap, iphoneCoveredSince: iphone.coveredSince } : {}),
      ...(textStartGap ? { textStartGap } : {}),
      // BACKLOG-3892 W1: opens the export gate; never changes `complete`.
      ...(textEndGap ? { textEndGap } : {}),
      // BACKLOG-3663: informational only — never changes `complete`.
      // BACKLOG-3837: read off main; unknown is pending, never "no gaps".
      ...(sourceGaps ? { sourceGaps } : { sourceCoveragePending: true }),
    };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    logService.warn(
      "[BACKLOG-2292] checkExportCompleteness failed (non-fatal)",
      "AuditCoverage",
      { error: message },
    );
    Sentry.captureException(error, {
      tags: { component: "audit_coverage", operation: "checkExportCompleteness" },
      level: "warning",
    });
    // Fail OPEN for export (never block an export on a detection failure — the
    // main-side awaited ensureTransactionMessagesSynced backstop still runs).
    return {
      success: false,
      complete: true,
      messagesFloorISO: null,
      auditStartISO: null,
      needsMessagesImport: false,
      expansionStale: false,
      messagesImporterAvailable: false,
      error: message,
    };
  }
}
