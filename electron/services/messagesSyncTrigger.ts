// ============================================
// TRANSACTION MESSAGES AUTO-SYNC TRIGGER (BACKLOG-2292)
//
// The MESSAGES twin of transactionSyncTrigger (email). "A user shouldn't have to
// click Sync … they won't know they have to and could export an incomplete
// audit." (founder). A single entry point — ensureTransactionMessagesSynced —
// that every lifecycle event routes through so a user's audit-window text set is
// imported + expanded AUTOMATICALLY, never on a button click:
//   - CREATE      : new audited transaction → cover its window.
//   - DATE-CHANGE : audit dates moved earlier → import older texts + expand.
//   - EXPORT      : awaited completeness backstop before an audit artifact.
//   - OPEN / SCAN : top-up (throttled).
//   - UPDATE      : the user clicked an "Update" button (Texts-tab notice, export
//                   gate). Also fetches NEWER texts when the Mac marker is stale
//                   (BACKLOG-4066) — the one click-only reason.
//
// ARCHITECTURE (SR-correction a — the biggest): the macOS Messages import is
// GLOBAL / USER-SCOPED, not per-transaction / per-account. There is NO
// planFetchWindows / per-account bound here. The required lower bound is
//   proposedStartISO ?? computeEarliestAuditStart(all non-rejected txns)
// and when it predates the MIN(sent_at) floor AND the importer is available we
// run ONE global import. expandAttachedThreadsForUser ALWAYS runs after.
// Degrades gracefully on non-macOS / no-FDA (skip import, still expand, floor
// unchanged; the export gate still warns).
//
// BACKLOG-2772 — WHAT CHANGED HERE, because the paragraph this replaces was
// still being read as live:
//
// This module used to call importMessages() with a hand-built
// `{ auditPeriodStart }` and nothing else, and the old service rule was "any
// non-rejected transaction switches the 50K cap OFF". Both are gone.
//
//   - The run is planned by `resolveImportPlanForUser`, the SAME resolver the
//     Settings buttons and the estimate use, so this path now carries the
//     user's lookback, cap and attachment preference instead of ignoring them.
//   - The cap is no longer switched off wholesale. Under Cap' it does not apply
//     INSIDE the audit periods of non-rejected deals — which is what keeps the
//     MIN(sent_at) floor authoritative and the cap from "eating the oldest" —
//     and it does apply to everything outside them.
//   - The run announces itself (see messagesBackgroundImportSignal) so the
//     renderer can mirror it into the sync queue. Before that it had no queue
//     item and therefore no Cancel button at all.
//
// The global import is a full device scan → callers run it in the BACKGROUND
// with the inline progress indicator, never synchronously blocking the update
// IPC (SR-correction d).
// ============================================

import * as Sentry from "@sentry/electron/main";
import macOSMessagesImportService from "./macOSMessagesImportService";
import type {
  ImportProgressCallback,
  MacOSImportResult,
} from "./macOSMessagesImportService";
import {
  expandAttachedThreadsForUser,
  autoLinkNewMessagesForUser,
} from "./autoLinkService";
import { computeEarliestAuditStart } from "../utils/emailDateRange";
import {
  COVERAGE_TOLERANCE_MS,
  getMessagesFloorISO,
  isMessagesImporterAvailable,
} from "./auditCoverageService";
// BACKLOG-2393: scoped support-access tracing. A no-op unless a user has
// granted a support window covering the message-import scope.
import { supportTrace } from "./supportAccess/trace";
import {
  recordImport,
  recordExpansionRun,
  getDeepestImportStart,
} from "./db/messageImportStateService";
// BACKLOG-2772: the ONE assembler + resolver every import entry point calls.
import {
  resolveImportPlanFromFilters,
  readNonRejectedTransactions,
} from "./importPlanInputs";
// BACKLOG-4274 P3: the person's chosen text source decides whether this Mac's
// Messages are imported here, as it does for every other import path.
import { macMessagesSyncOnMain } from "./backgroundSync/macMessagesSourcePolicy";
import {
  getTextsImportPrefs,
  textsImportChangeCount,
  type TextsImportPrefs,
} from "./backgroundSync/textsImportPrefs";
import { isMacPlatform, readTriggerTextsPrefs } from "./messagesTriggerSource";
import {
  emitBackgroundImportStarted,
  emitBackgroundImportFinished,
} from "./messagesBackgroundImportSignal";
import logService from "./logService";
import { readMacLastImportISO, recordMacImportRun } from "./macImportMarker";
import { waitForBackground, type InteractiveWaitResult } from "./backgroundSync/interactiveWait";
import { installedInteractiveWalkPort, interactiveWalkGateRunsFor } from "./backgroundSync/interactiveWalkPort";

/**
 * "update" = the user clicked an Update button (BACKLOG-4066). Only it may run a
 * device import for NEWER texts; every automatic reason checks the start side only.
 */
export type MessagesSyncReason = "create" | "open" | "export" | "date-change" | "scan" | "update";

export interface EnsureMessagesResult {
  /** Whether any work (import and/or expansion) ran. */
  ran: boolean;
  reason: MessagesSyncReason;
  /** Messages imported by the targeted import (0 when none ran). */
  imported: number;
  importRan: boolean;
  expansionRan: boolean;
  /** MIN(sent_at) floor AFTER the attempt — observe-by-requery (BACKLOG-1875). */
  messagesFloorISO: string | null;
  skipped?:
    | "throttled"
    | "covered"
    | "no_importer"
    | "no_required_start"
    | "import_failed"
    /** BACKLOG-4274 P3: the chosen text source is a known source other than this Mac. */
    | "not_mac_source"
    /** BACKLOG-4274 P3: the preferences could not be read (no cloud, no copy, no cache). */
    | "held"
    /**
     * BACKLOG-4274 P3: the import waited for a background check, the check did not stop,
     * and the texts service still refused this import.
     */
    | "busy";
  /** BACKLOG-4274 R7: the import was stopped before it reached its end (rows it stored are kept). */
  cancelled?: true;
  error?: string;
}

/**
 * BACKLOG-4274 P3: what the chosen text source says for this Mac. Unset or a
 * value this build does not know is ON (BACKLOG-3749, `macMessagesSyncOnMain`);
 * a known other source is off; no preferences at all is a hold.
 */
function sourceRuleBlocks(prefs: TextsImportPrefs | null): "not_mac_source" | "held" | null {
  if (!prefs) return "held";
  return macMessagesSyncOnMain(prefs.source) ? null : "not_mac_source";
}

/**
 * Per-USER freshness throttle. The import is user-global, so the key is the
 * userId (not a transactionId). In-memory — a restart clears it, which just
 * means the next lifecycle event re-checks (harmless, and for completeness
 * desirable).
 */
const lastSyncAt = new Map<string, number>();

/**
 * Per-USER in-flight registry. Concurrent ensure() calls for the same user
 * coalesce onto ONE device scan — but ONLY when the in-flight scan reaches at
 * least as far back as the caller needs (SR D1). Each entry carries the epoch-ms
 * lower bound its scan targets so a DEEPER caller is never handed back a
 * shallower scan (which would then falsely re-derive completeness).
 */
interface InflightEntry {
  promise: Promise<EnsureMessagesResult>;
  /** requiredStart epoch-ms this scan reaches back to; null = no lower bound. */
  requiredStartMs: number | null;
  /** BACKLOG-4066: this run was started by a click that also fetches newer texts. */
  importsNewer: boolean;
}
const inflightByUser = new Map<string, InflightEntry>();

/** Reasons that must reflect the very latest state and so bypass the throttle. */
const BYPASS_THROTTLE: ReadonlySet<MessagesSyncReason> = new Set([
  "export",
  "date-change",
  "update",
]);

/** Freshness window for the throttled reasons (create/open/scan). */
const MESSAGES_SYNC_FRESHNESS_MS = 5 * 60 * 1000;

/**
 * BACKLOG-4066: does an "update" click need a device import for NEWER texts?
 *
 * Mirrors the "newer" rule in `sourceCoverageGaps` (auditCoverageService) with
 * requiredEnd = now — the Texts-tab notice's async path passes no audit end — and the
 * SAME constant, so "the newer line is shown" implies "the click imports". The export
 * gate uses min(end, now) <= now, so a line it shows also passes here. A marker
 * that was never written (null) or is younger than a day runs nothing — no
 * redundant rescan on a click (BACKLOG-2305's rule).
 */
function macMarkerIsStale(lastSyncISO: string | null): boolean {
  if (!lastSyncISO) return false;
  const last = Date.parse(lastSyncISO);
  return Number.isFinite(last) && last < Date.now() - COVERAGE_TOLERANCE_MS;
}

/** True while a global messages sync is in progress for the user. */
export function isMessagesSyncInFlight(userId: string): boolean {
  return inflightByUser.has(userId);
}

/*
 * BACKLOG-2772: `getNonRejectedTxnDates` was DELETED from this file.
 *
 * It was a verbatim second copy of the `status != 'rejected'` query that the
 * import plan's assembler runs — two readers of one fact, in the one module
 * whose whole job is to decide how far back an import must reach. The shared
 * reader is `readNonRejectedTransactions`, and the export gate
 * (`auditCoverageService.checkExportCompleteness`) reads the same predicate, so
 * the import floor, the plan's protected spans and the export gate can no
 * longer disagree about which deals carry an audit obligation.
 */

/**
 * Resolve the required lower bound: an explicit proposed start (create /
 * date-selection / export) else the earliest audit start across all non-rejected
 * transactions. Computed BEFORE the coalesce decision (SR D1) so the registry can
 * compare depths.
 */
function resolveRequiredStart(userId: string, proposedStartISO?: string | null): Date | null {
  if (proposedStartISO) {
    const d = new Date(proposedStartISO);
    if (!Number.isNaN(d.getTime())) return d;
  }
  return computeEarliestAuditStart(readNonRejectedTransactions(userId));
}

/**
 * Depth-aware coalescing gate: reuse an in-flight scan ONLY when its window is a
 * SUPERSET of the caller's (reaches at least as far back — earlier = deeper).
 * Otherwise the caller must run its own (deeper) scan. Widen-to-min: never hand
 * back a shallower scan (SR D1).
 */
function inflightCoversRequirement(existingMs: number | null, callerMs: number | null): boolean {
  if (callerMs === null) return true; // caller has no lower bound → anything suffices
  if (existingMs === null) return false; // in-flight has no deep target → not a superset
  return existingMs <= callerMs; // in-flight reaches at least as far back as the caller needs
}

/**
 * Ensure the user's audit-window texts are imported + expanded. Never throws —
 * auto-sync must not break the create/date-change/export UX. Concurrent same-user
 * calls coalesce onto a single in-flight import.
 */
export function ensureTransactionMessagesSynced(params: {
  transactionId?: string;
  userId: string;
  reason: MessagesSyncReason;
  proposedStartISO?: string | null;
  onProgress?: ImportProgressCallback;
}): Promise<EnsureMessagesResult> {
  const { userId, reason } = params;

  // The synchronous prologue below reads the DB (resolveRequiredStart /
  // getMessagesFloorISO). Those can throw BEFORE the DB is ready. The trigger
  // must be non-fatal AND never throw synchronously (callers invoke it both
  // awaited and fire-and-forget), so wrap the whole prologue and degrade to a
  // resolved error result.
  try {
    // 1. Resolve the required scan depth BEFORE the coalesce decision (SR D1) so
    //    a deeper caller is never handed back a shallower in-flight scan.
    const requiredStart = resolveRequiredStart(userId, params.proposedStartISO);
    const requiredStartMs = requiredStart ? requiredStart.getTime() : null;
    // BACKLOG-4066: a click that needs newer texts. Synchronous on purpose (no
    // await before the registry set below). The importer check stays in runEnsure.
    const wantsNewer = reason === "update" && macMarkerIsStale(readMacLastImportISO(userId));

    // 2. Coalesce onto the in-flight scan ONLY when it reaches at least as far
    //    back as this caller needs (no await between this read and the set below,
    //    so no interleave is possible).
    //    BACKLOG-4066 — a click that wants newer texts JOINS an in-flight run only
    //    when that run is itself fetching newer texts; otherwise it CHAINS after
    //    it, so a click during an automatic (start-only) run is not swallowed.
    const existing = inflightByUser.get(userId);
    if (
      existing &&
      inflightCoversRequirement(existing.requiredStartMs, requiredStartMs) &&
      (!wantsNewer || existing.importsNewer)
    ) {
      return existing.promise;
    }

    // 3. Freshness throttle — only when there is NO in-flight scan to chain after
    //    (a deeper-than-in-flight caller must not be throttled away), and not a
    //    bypass reason (date-change/export).
    if (!existing && !BYPASS_THROTTLE.has(reason)) {
      const last = lastSyncAt.get(userId);
      if (last && Date.now() - last < MESSAGES_SYNC_FRESHNESS_MS) {
        return Promise.resolve({
          ran: false,
          reason,
          imported: 0,
          importRan: false,
          expansionRan: false,
          messagesFloorISO: getMessagesFloorISO(userId),
          skipped: "throttled",
        });
      }
    }

    // 4. Start the run. If a NARROWER scan is in flight, CHAIN after it (the macOS
    //    importer serializes to one import at a time anyway) so this deeper window
    //    is honored instead of rejected with "already in progress".
    const prior = existing?.promise;
    const run = (): Promise<EnsureMessagesResult> =>
      runEnsure({ ...params, requiredStart, wantsNewer });
    const chained = prior ? prior.then(run, run) : run();
    const entry: InflightEntry = { promise: chained, requiredStartMs, importsNewer: wantsNewer };
    inflightByUser.set(userId, entry);
    // Clear the registry only if WE are still the current entry (a deeper caller
    // may have replaced us while we were queued). The trailing .catch(() => {})
    // is REQUIRED: .finally() re-propagates a rejection, so without it this
    // cleanup branch would surface as an UNHANDLED rejection (the caller handles
    // the returned `chained` promise separately). runEnsure never rejects today,
    // but this keeps the bookkeeping branch crash-proof regardless.
    void chained
      .finally(() => {
        if (inflightByUser.get(userId) === entry) {
          inflightByUser.delete(userId);
        }
        lastSyncAt.set(userId, Date.now());
      })
      .catch(() => {
        /* cleanup-only branch; the result/rejection is owned by the caller */
      });
    return chained;
  } catch (error) {
    // Non-fatal: a DB-not-ready read in the prologue must never break the
    // create/date-change/export UX nor surface as a synchronous throw.
    const message = error instanceof Error ? error.message : String(error);
    logService.warn(
      "[BACKLOG-2292] messages sync prologue failed (non-fatal)",
      "MessagesSyncTrigger",
      { reason, error: message },
    );
    return Promise.resolve({
      ran: false,
      reason,
      imported: 0,
      importRan: false,
      expansionRan: false,
      messagesFloorISO: null,
      error: message,
    });
  }
}

async function runEnsure(params: {
  transactionId?: string;
  userId: string;
  reason: MessagesSyncReason;
  proposedStartISO?: string | null;
  onProgress?: ImportProgressCallback;
  /** Pre-resolved lower bound (SR D1) — computed by the caller for coalescing. */
  requiredStart: Date | null;
  /** BACKLOG-4066: decided in the prologue (an "update" click with a stale marker). */
  wantsNewer: boolean;
}): Promise<EnsureMessagesResult> {
  const { userId, reason, onProgress, requiredStart } = params;
  let importRan = false;
  let expansionRan = false;
  let imported = 0;
  let cancelled = false;
  /** BACKLOG-4274 P3: how the wait for a background check ended (null: no import was attempted). */
  let waitOutcome: InteractiveWaitResult["result"] | null = null;
  let busy = false;

  try {
    const floorBefore = getMessagesFloorISO(userId);

    // Gap = the required start predates the imported floor. When floor is null
    // (nothing imported) there is nothing to WIDEN — initial import is a
    // separate concern (Settings); we still run expansion below.
    const gap =
      requiredStart !== null &&
      floorBefore !== null &&
      requiredStart.getTime() < new Date(floorBefore).getTime();

    // BACKLOG-2305 (efficiency): the live MIN(sent_at) floor can sit ABOVE
    // requiredStart forever when no device messages exist older than the floor —
    // so `gap` stays true and every date-change would REDUNDANTLY re-scan the same
    // window (the founder saw the same window imported twice, each flashing
    // 0→100%). `deepest_import_start` records how far back a targeted import has
    // ALREADY scanned the device; when that reaches at least as far back as
    // requiredStart the window is provably covered (the same predicate the export
    // gate trusts — auditCoverageService.checkExportCompleteness), so skip the
    // duplicate device import. Expansion still ALWAYS runs below.
    const deepestImportStart = getDeepestImportStart(userId);
    const alreadyScannedDeep =
      requiredStart !== null &&
      deepestImportStart !== null &&
      new Date(deepestImportStart).getTime() <= requiredStart.getTime();

    // BACKLOG-2772: a targeted GLOBAL import, resolved by the SAME planner the
    // Settings buttons and the estimate use.
    //
    // What this replaces was one line — `{ auditPeriodStart: ... }` — and it was
    // a third assembler. It carried NO lookback, NO cap and NO attachment
    // preference, so a deal being created silently started a full-device,
    // uncapped, attachment-copying scan that ignored every setting the user had
    // chosen, and the old `auditPeriodActive` rule then switched the cap off for
    // the whole library on top of that. Under Cap' the deal's own period is
    // protected by being a span, and the cap still governs everything else.
    //
    // `requestedStartISO` is how this entry point states its one legitimate
    // difference: the deal being created may not be in the database yet, so its
    // start has to be passed in rather than derived.
    // BACKLOG-4066: an "update" click whose Mac marker is stale. Re-read at run
    // time: a run this click chained after may already have refreshed the marker,
    // and then there is nothing newer to fetch.
    const wantsNewer = params.wantsNewer && macMarkerIsStale(readMacLastImportISO(userId));
    const wantsImport = (gap && !alreadyScannedDeep) || wantsNewer;

    // BACKLOG-4274 P3 — the order is fixed: an import is wanted → ONE preferences
    // read → the text-source rule → the Full Disk Access probe → the import.
    // Nothing is read and nothing is probed when no import is wanted, and a
    // known other source never reaches the probe or this Mac's Messages.
    let importerAvailable = false;
    let sourceBlocked: "not_mac_source" | "held" | null = null;
    let prefs: TextsImportPrefs | null = null;
    let changesAtRead = 0;
    if (wantsImport && isMacPlatform()) {
      prefs = (await readTriggerTextsPrefs(userId)).prefs;
      changesAtRead = textsImportChangeCount();
      sourceBlocked = sourceRuleBlocks(prefs);
      if (!sourceBlocked) {
        importerAvailable = await isMessagesImporterAvailable();
        // A preferences write or a session change landed after the read: the
        // cached entry it left is newer. Source and filters both come from it.
        if (textsImportChangeCount() !== changesAtRead) {
          prefs = getTextsImportPrefs(userId);
          sourceBlocked = sourceRuleBlocks(prefs);
        }
      }
    }
    if (wantsImport && !sourceBlocked && importerAvailable && prefs) {
      // BACKLOG-2772: announce the run so the renderer can mirror it into the
      // sync queue as an external item. Until now this import had no queue item
      // and therefore NO CANCEL SURFACE AT ALL — the service's cancel is global
      // and would have stopped it, but nothing ever offered the button. A deal
      // created on a large library started an unstoppable full-device scan.
      //
      // BACKLOG-4274 P3: announced BEFORE the wait below, so the queue item and
      // its Cancel exist while this run waits for a background check.
      emitBackgroundImportStarted(userId, reason);
      let importStartedAtMs = Date.now();
      let result: MacOSImportResult | undefined;
      try {
        // BACKLOG-4274 P3: wait for a running background check instead of being
        // refused by it. Only here, where an import will really run.
        const wait = await waitForBackground("texts", userId);
        waitOutcome = wait.result;
        // M4: on "timeout" the importer is called WITHOUT a lease (the service
        // resets a background run that has not stopped 60 s after its abort).
        const lease = wait.result === "ok" ? wait.lease : null;
        try {
          if (wait.result !== "cancelled") {
            // Review MF-7a: the wait can last 65 s. A preferences write or a
            // session change in that time leaves a newer cached entry; source
            // AND filters both come from it, so the plan is built only now.
            if (textsImportChangeCount() !== changesAtRead) {
              prefs = getTextsImportPrefs(userId);
              sourceBlocked = sourceRuleBlocks(prefs);
            }
            if (!sourceBlocked && prefs) {
              // A delta plan has no upper bound (importPlan.ts), so one run fetches the
              // older AND the newer texts. Built from the same read as the source rule.
              const plan = resolveImportPlanFromFilters({
                userId,
                mode: "delta",
                storedFilters: prefs.filters,
                requestedStartISO: requiredStart?.toISOString() ?? null,
              });
              // BACKLOG-4274 PR-C (M9, should-fix 4): with a lease and the gate S-RUN for this user, the
              // seed is read before the walk so the walk can count as the background check's walk. The
              // filters already come from a successful read (`prefs` non-null; never the defaults).
              const readSeed = wait.result === "ok" && interactiveWalkGateRunsFor(userId);
              importStartedAtMs = Date.now();
              result = readSeed
                ? await macOSMessagesImportService.importMessages(userId, onProgress, plan, { readSeed: true })
                : await macOSMessagesImportService.importMessages(userId, onProgress, plan);
              // PR-C (M9): adopted BEFORE the lease is released. Only a completed, uncancelled delta walk.
              // A CAPPED walk is never adopted (MF1): the cap keeps the newest N rows by ROWID inside the date window,
              // and this plan's window can be wider than the background walk's, so it can keep a different set.
              if (readSeed && result.success && !result.cancelled && result.wasCapped !== true && result.seedMaxRowId !== undefined) {
                try {
                  installedInteractiveWalkPort()?.noteInteractiveWalk(userId, "texts", importStartedAtMs, {
                    seed: result.seedMaxRowId,
                    stored: result.messagesImported,
                  });
                } catch (adoptError) {
                  logService.warn("[BACKLOG-4274] could not count the import as the background check's walk", "MessagesSyncTrigger", {
                    code: adoptError instanceof Error ? adoptError.name : "unknown",
                  });
                }
              }
            }
          }
        } finally {
          // Released when the import returns, before the awaited link below.
          lease?.release();
        }
      } finally {
        // In a `finally` so a throw cannot strand a spinning queue item that
        // the user can never dismiss.
        emitBackgroundImportFinished(userId, reason);
      }
      if (waitOutcome === "cancelled") {
        // The person pressed Cancel (or signed out) while this run waited. Nothing ran.
        cancelled = true;
        logService.info(
          "[BACKLOG-2292] targeted messages import cancelled while waiting for a background check",
          "MessagesSyncTrigger",
          { reason },
        );
      } else if (!result) {
        // The source rule blocked after the wait (MF-7a): nothing imported, labelled below.
      } else if (result.success) {
        importRan = true;
        imported = result.messagesImported;
        // BACKLOG-4274 R7: a stopped run keeps the rows it stored, but it did not
        // scan the whole window, so it moves neither marker. Only a run that
        // reached its end records "last synced" and how far back it scanned.
        if (result.cancelled) {
          cancelled = true;
        } else {
          // BACKLOG-3892 W1: when this completed run started = Mac's "last synced".
          recordMacImportRun(userId, importStartedAtMs);
          // Record how far back this import actually scanned (SR D2) so the export
          // gate can require deepest_import_start <= the audit start.
          // recordImport keeps the EARLIER of the stored and given value, and a null
          // reach leaves it unchanged — a newer-only run cannot make it later.
          recordImport(userId, requiredStart?.toISOString() ?? null);
        }
        // Link brand-new older threads too (mirrors the Settings import handler);
        // expansion below then heals already-attached threads' older siblings.
        if (result.messagesImported > 0) {
          try {
            await autoLinkNewMessagesForUser(userId);
          } catch (linkError) {
            logService.warn(
              "[BACKLOG-2292] post-import auto-link failed (non-fatal)",
              "MessagesSyncTrigger",
              { error: linkError instanceof Error ? linkError.message : "Unknown" },
            );
          }
        }
      } else {
        // BACKLOG-4274 P3 (M4): the wait timed out and the background check still
        // holds the service — busy, not a failure of this run.
        if (waitOutcome === "timeout" && result.alreadyInProgress && result.heldByBackground) busy = true;
        // Non-macOS / no-FDA / already-in-progress → degrade; do NOT record import.
        logService.info(
          "[BACKLOG-2292] targeted messages import did not run",
          "MessagesSyncTrigger",
          { reason, error: result.error },
        );
      }
    }

    // ALWAYS run expansion (SR-correction a). Record expansion ONLY on observed
    // success (SR-correction g) so a silent expansion failure keeps the export
    // gate honest instead of latching "done" and never re-prompting.
    try {
      await expandAttachedThreadsForUser(userId);
      expansionRan = true;
      recordExpansionRun(userId);
    } catch (expandError) {
      logService.warn(
        "[BACKLOG-2292] attached-thread expansion failed (non-fatal)",
        "MessagesSyncTrigger",
        { error: expandError instanceof Error ? expandError.message : "Unknown" },
      );
      Sentry.captureException(expandError, {
        tags: { component: "messages_sync", operation: "expandAttachedThreads", reason },
        level: "warning",
      });
    }

    const floorAfter = getMessagesFloorISO(userId);
    const ran = importRan || expansionRan;
    let skipped: EnsureMessagesResult["skipped"];
    // BACKLOG-4066: "an import ran" is checked first — a newer-only import has no
    // start gap and would otherwise be labelled no_required_start / covered.
    if (importRan) skipped = undefined;
    else if (!wantsImport && requiredStart === null) skipped = "no_required_start";
    // !gap, or BACKLOG-2305: a prior import already scanned at least this deep
    // (the redundant device import was intentionally suppressed above).
    else if (!wantsImport) skipped = "covered";
    else if (sourceBlocked) skipped = sourceBlocked;
    else if (!importerAvailable) skipped = "no_importer";
    // BACKLOG-4274 P3 (MF-7c): before the fall-through below.
    else if (busy) skipped = "busy";
    // A wait the person cancelled ran nothing; `cancelled` says so, not a failure label.
    else if (waitOutcome === "cancelled") skipped = undefined;
    else skipped = "import_failed";

    logService.info("[BACKLOG-2292] messages sync completed", "MessagesSyncTrigger", {
      reason,
      importRan,
      imported,
      expansionRan,
      floorBefore,
      floorAfter,
    });

    // BACKLOG-2393: why an import did *not* happen is the question this answers.
    // "Keepr didn't pick up my texts" is usually a decision made right here —
    // already covered, no importer on this platform, or a failed run — and none
    // of those look any different to a user. A no-op outside a granted window.
    supportTrace("message-import", "sync-trigger-complete", {
      reason,
      required_start: requiredStart,
      floor_before: floorBefore,
      floor_after: floorAfter,
      gap,
      already_scanned_deep: alreadyScannedDeep,
      wants_newer: wantsNewer,
      importer_available: importerAvailable,
      source_blocked: sourceBlocked,
      import_ran: importRan,
      imported,
      expansion_ran: expansionRan,
      skipped_because: skipped ?? null,
    });

    return {
      ran,
      reason,
      imported,
      importRan,
      expansionRan,
      messagesFloorISO: floorAfter,
      skipped,
      ...(cancelled ? { cancelled: true as const } : {}),
    };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    logService.warn(
      "[BACKLOG-2292] messages sync trigger failed (non-fatal)",
      "MessagesSyncTrigger",
      { reason, error: message },
    );
    Sentry.captureException(error, {
      tags: { component: "messages_sync", operation: "ensureTransactionMessagesSynced", reason },
      level: "warning",
    });
    return {
      ran: importRan || expansionRan,
      reason,
      imported,
      importRan,
      expansionRan,
      messagesFloorISO: getMessagesFloorISO(userId),
      ...(cancelled ? { cancelled: true as const } : {}),
      error: message,
    };
  }
}

/**
 * Fire-and-forget wrapper for the background triggers (create / date-change).
 * Never rejects. onComplete fires for every caller (coalesced callers share the
 * same result). Callers (IPC handlers) use onProgress/onComplete to push the
 * `messages:import-progress` and `transactions:messages-sync-complete` events so
 * the renderer shows inline progress and silently refreshes the text list.
 */
export function triggerMessagesSyncInBackground(params: {
  transactionId?: string;
  userId: string;
  reason: MessagesSyncReason;
  proposedStartISO?: string | null;
  onProgress?: ImportProgressCallback;
  onComplete?: (result: EnsureMessagesResult) => void;
}): void {
  const { onComplete, ...syncParams } = params;
  void ensureTransactionMessagesSynced(syncParams)
    .then((result) => {
      onComplete?.(result);
    })
    .catch((error) => {
      const message = error instanceof Error ? error.message : "Unknown";
      logService.warn(
        "[BACKLOG-2292] background messages sync rejected",
        "MessagesSyncTrigger",
        { error: message },
      );
      onComplete?.({
        ran: false,
        reason: syncParams.reason,
        imported: 0,
        importRan: false,
        expansionRan: false,
        messagesFloorISO: null,
        error: message,
      });
    });
}

/** Test seam: reset the in-memory throttle + inflight registry between cases. */
export function __resetMessagesSyncStateForTests(): void {
  lastSyncAt.clear();
  inflightByUser.clear();
}
