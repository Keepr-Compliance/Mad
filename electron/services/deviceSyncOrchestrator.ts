/**
 * Sync Orchestrator Service
 *
 * Orchestrates the complete iPhone sync flow on Windows:
 * 1. Device detection
 * 2. iPhone backup creation
 * 3. Backup decryption (if encrypted)
 * 4. Messages and contacts extraction
 * 5. Contact name resolution
 * 6. Cleanup
 *
 * This is the main integration point for all iPhone-related services.
 */

import { EventEmitter } from "events";
import crypto from "crypto";
import os from "os";
import log from "electron-log";
import { syncTimeline } from "./syncTimeline";
import * as Sentry from "@sentry/electron/main";
import checkDiskSpace from "check-disk-space";
import { app } from "electron";
import path from "path";
import {
  DeviceDetectionService,
  deviceDetectionService,
} from "./deviceDetectionService";
import { BackupService } from "./backupService";
import type { LeftoverRemoval } from "./backupService";
import type { DeferredBackupSize } from "./backupSizeRecord";
import type { PriorBackupState, SyncCancelTrigger } from "../types/ipc/window-api-platform";
import { isSyncCancelTrigger } from "./syncCancelTrigger";
import {
  TOOL_HOLD_RETRY_DELAY_MS,
  TOOL_START_HOLD_FAILED_MESSAGE,
  TOOL_START_HOLD_STATUS_MESSAGE,
  shouldRetryAfterToolStartHold,
} from "./toolStartHold";
import { BackupDecryptionService } from "./backupDecryptionService";
import {
  BackupAtRestRefusal,
  FORCE_FULL_REASON_DELTA_TOOL_FAILED,
  describeBackupAtRestProgress,
  getBackupAtRest,
  type BackupAtRest,
  type BackupAtRestProgress,
  type BackupSyncSession,
} from "./atRest/backupAtRest";
import {
  BACKUP_DAMAGED_QUARANTINED_MESSAGE,
  BACKUP_DAMAGED_REASON,
  BACKUP_KEY_MISSING_QUARANTINED_MESSAGE,
  backupProblemForRefusal,
  type UnreadableKind,
} from "./atRest/backupProblem";
import { reportBackupProblem } from "./atRest/backupProblemReport";
import { iOSMessagesParser } from "./iosMessagesParser";
import { iOSContactsParser } from "./iosContactsParser";
import {
  checkDiskSpaceForOperation,
  DISK_SPACE_THRESHOLDS,
} from "./diagnostics/diskSpaceDiagnostics";
import {
  formatDiskSpaceError,
  formatUnknownBackupSizeError,
  formatDeviceNoAnswerError,
  formatMissingDriversError,
  formatDriverServiceStoppedError,
  formatStoreAppleDevicesMissingError,
  formatStoreAppleDevicesNotRunningError,
  formatMsiServiceStoppedNeutralError,
  formatToolBlockedError,
  formatIphoneToolTimeoutError,
  formatBackupWatchdogError,
  type UserFacingError,
} from "./diagnostics/userFacingErrors";
import { checkToolFilesForBlock, keeprInstallFolder } from "./iphoneToolBlock";
import { checkAppleDrivers } from "./appleDriverService";
import { appleInstallerAllowed } from "./appleDriverPolicy";
import { canUseLibimobiledevice, isMockMode } from "./libimobiledeviceService";
import type { iOSDevice, DeviceStorageInfo } from "../types/device";
import type { iOSMessage, iOSConversation } from "../types/iosMessages";
import {
  floorSourceOf,
  readChatWithFloor,
  type ChatFloorPlan,
  type ParseFloorReport,
} from "./iphoneChatFloors";
import type { iOSContact } from "../types/iosContacts";
import type {
  BackupProgress,
  BackupResult,
  BackupSnapshotState,
  BackupStatusReport,
  BackupEncryptionInfo,
  BackupErrorCode,
} from "../types/backup";

/**
 * BACKLOG-2917: what we actually know about a previous backup before sizing this one.
 *
 * This replaces `let existingBackupSize = 0`, whose `0` meant both "there is no
 * previous backup" and "the check failed". Every consumer keyed off `> 0`, so an
 * unknown silently became a first sync — in the estimate, in the headroom branch and,
 * once BACKLOG-2898 added the mark, in the telemetry that was built to settle exactly
 * this question.
 *
 * `unknown` carries no `bytes` on purpose. A caller cannot accidentally size a disk
 * guard against a number it was never given.
 */
type PriorBackupBasis =
  /** A COMPLETE, uninterrupted previous backup was found and its size measured. */
  | { kind: "measured"; bytes: number }
  /**
   * BACKLOG-2925: a previous backup is on disk and its size was measured, but the run
   * that produced it did not finish. The bytes are real; as an ESTIMATE they are a
   * lower bound BY CONSTRUCTION, because the run stopped early. Carried so telemetry
   * can report what was ignored — never used to size the estimate or the disk guard.
   */
  | { kind: "partial"; bytes: number }
  /** `fs.stat` returned ENOENT: proven first sync. */
  | { kind: "none" }
  /** The check threw, or the size walk failed. Proven: nothing. */
  | { kind: "unknown"; reason: string };

/**
 * The `source` field of the `backup-estimate` mark.
 *
 * BACKLOG-2898 built `source` to name WHICH BRANCH RAN, so BACKLOG-2894 can aggregate
 * over it. Two branches sharing one label would defeat that, which is why the
 * device-storage-unavailable case below gets its own value rather than reusing
 * `"unknown"` — device storage being unreadable says nothing about whether a prior
 * backup exists, and the two unknowns are independent.
 */
type EstimateSource =
  | "existing-backup"
  | "device-storage"
  | "unknown"
  | "device-storage-unavailable"
  /**
   * BACKLOG-2925 (second pass): the device storage query ANSWERED and what it
   * answered cannot size anything — the founder's 2026-08-27 run returned
   * `{totalCapacity:0, availableSpace:0, usedSpace:0, estimatedBackupSize:0}`.
   * Distinct from `device-storage-unavailable` (the query returned nothing at all)
   * for the same reason that one exists: two different facts, and BACKLOG-2894 has
   * to be able to tell them apart when it asks how often the guard cannot size
   * itself.
   */
  | "device-storage-unusable";

/**
 * What the `backup-estimate` mark records for the snapshot dimension.
 *
 * BACKLOG-2926: this is a NAMED union, not `string`. The first version of this field
 * was `let snapshotStateForTelemetry: string = "no-backup"`, overwritten only on the
 * `present` arm — which reproduced the BACKLOG-2917 defect inside the very field added
 * to make that defect measurable: a run where the CHECK FAILED recorded
 * `snapshotState=no-backup`, identical to a proven ENOENT. The orchestrator logged
 * "NOT treating this as a first sync" ten lines above, and the telemetry then asserted
 * exactly that. `GROUP BY snapshotState` could not separate "we know there is none"
 * from "we could not find out".
 *
 * `"check-failed"` and `"no-backup"` are therefore distinct tokens, and the default is
 * gone: the value is derived from the report rather than initialised and overwritten.
 */
type MarkSnapshotState = BackupSnapshotState | "no-backup" | "check-failed";

/**
 * Exhaustive over the OUTER union. The `never` arm on the snapshot switch elsewhere
 * guards only the three snapshot states; this one guards the three report states, so a
 * fourth `BackupStatusReport` arm cannot silently inherit a neighbour's telemetry.
 */
function snapshotStateForMark(status: BackupStatusReport): MarkSnapshotState {
  switch (status.state) {
    case "present":
      return status.snapshotState;
    case "absent":
      // Proven ENOENT. There genuinely is no backup.
      return "no-backup";
    case "unknown":
      // The check itself failed. We established nothing — and must not say otherwise.
      return "check-failed";
    default: {
      const exhaustive: never = status;
      return exhaustive;
    }
  }
}

/**
 * BACKLOG-2938: THE definition of "the prior backup on disk is any good".
 *
 * There is exactly one, and every site that needs the answer calls this. Before this
 * item there were two derivations of `isComplete && !isInterrupted` — one inside the
 * BACKLOG-2925 estimate gate, one absent entirely from the UI-facing mapping, which
 * keyed on EXISTENCE instead. That is how the founder's install came to be told
 * "Previous backup can't be used. Starting a fresh backup..." and, in the same run,
 * NOT told that the replacement is a multi-hour full transfer. One fact, two answers.
 *
 * BACKLOG-2911 (second pass): `!isInterrupted` IS GONE, and this is the whole of
 * that fix. The predicate now asks one question — IS THE INDEX INTACT? — because that
 * is the only thing the next run depends on.
 *
 * PROVEN BY A DELIBERATE INTERRUPTION, founder's machine, 2026-08-28. A complete
 * 57.57 GB backup, an incremental sync underway, the cable pulled mid-transfer, and
 * the directory measured before and after:
 *
 *   | Manifest.db sha | `fa9c84e8768334d3…`  ->  `fa9c84e8768334d3…`  IDENTICAL |
 *   | folder size     | 57.57 GB             ->  58.47 GB, the delta KEPT       |
 *   | IsFullBackup    | 0                    ->  0, still incremental           |
 *   | SnapshotState   | `finished`           ->  `uploading`  <- the ONLY change |
 *
 * `isInterrupted` is `snapshotState === "unfinished"`, so the ONE bit that moved was
 * the bit this predicate refused on. Keepr logged `isComplete=true, isInterrupted=true`
 * and threw away 57.9 GB it had just measured; the device then transferred
 * incrementally against that unchanged manifest at ~482 MB/min, growing the folder
 * from 58 GB rather than restarting at zero. **Keepr was more pessimistic about the
 * device's data than the device was.**
 *
 * There is no host-side resume being added here. There is none to add — see the
 * `unfinished` arm below, and BACKLOG-2911's original finding that `idevicebackup2`
 * never reads `Status.plist` on the backup path. The device resumes itself by diffing
 * a manifest the interruption never touched. All this predicate had to stop doing was
 * discard the manifest.
 *
 * WHY `isComplete` AND NOT `IsFullBackup === 0`, which the item proposed: `isComplete`
 * is already `Manifest.db && Info.plist` present (`backupService.checkBackupStatus`),
 * which IS the "the index is intact" test the experiment validated. `IsFullBackup` is
 * NOT on `BackupStatusReport` at all, and adding it would be wrong: it describes the
 * LAST RUN, not the directory, so a completed first-ever backup carries
 * `IsFullBackup: 1` + `SnapshotState: finished` — the most usable state that exists on
 * disk — and a predicate demanding `0` would refuse it.
 *
 * Deliberately NOT also `snapshotState === "finished"` — see the note at the estimate
 * gate, which explains why demoting a manifest-present / Status.plist-absent backup
 * would trade a measured number for a discredited one. That reasoning now covers
 * `"unfinished"` as well.
 *
 * THE GUARD THAT KEEPS THIS FROM BECOMING "ALWAYS REUSE": `isComplete` is false when
 * `Manifest.db` is missing, which is the founder's OTHER real state (2026-08-27:
 * `BackupState: empty`, `SnapshotState: uploading`, no manifest, 6.3 MB of
 * `Info.plist`). That directory is still refused, and must stay refused —
 * `deviceSyncOrchestrator.interruptedIsUsable-2911.test.ts` fails if it is not.
 * Reintroducing "always reuse" reintroduces BACKLOG-2925, which shipped three days
 * before this change.
 *
 * `state !== "present"` is `false` rather than a thrown narrow: `absent` and `unknown`
 * have no usable prior backup to speak of, and each caller decides separately what
 * that means for the state it reports.
 */
export function isUsablePriorBackup(status: BackupStatusReport): boolean {
  return status.state === "present" && status.isComplete;
}

/**
 * BACKLOG-2907 / 2938: the ONE mapping from a backup check to `PriorBackupState`.
 *
 *   present AND usable      -> "exists"   incremental; no banner
 *   present AND NOT usable  -> "none"     full transfer; SHOW the banner
 *   absent                  -> "none"     full transfer; SHOW the banner
 *   unknown                 -> "unknown"  establishes nothing; claim neither
 *
 * BACKLOG-2931: exported so `backup:check-status` (the connect screen, before a sync)
 * answers with the same value this orchestrator records during the sync. Two screens,
 * one producer — they cannot disagree.
 */
export function toPriorBackupState(status: BackupStatusReport): PriorBackupState {
  if (status.state === "present") return isUsablePriorBackup(status) ? "exists" : "none";
  return status.state === "absent" ? "none" : "unknown";
}

/**
 * BACKLOG-2925 (second pass): HOW MANY BYTES THE BACKUP IS EXPECTED TO NEED — as a
 * three-state reading, because on 2026-08-27 the answer was "we could not find out"
 * and the code had no way to say that.
 *
 * THE DEFECT, IN ONE LINE: `this.estimatedBackupSize = storageInfo.estimatedBackupSize`
 * accepted `0`, and `0 x 1.5 = 0`, so `checkAvailableDiskSpace(0)` returned
 * `hasEnoughSpace: true` and the app logged "Disk space check passed: 15 GB
 * available" for a backup that had measured 58.8 GB. The guard did not fail — it
 * reported success, which is worse, because a failure is visible.
 *
 * THIS IS THE THIRD FORM OF ONE DEFECT and the shape of the type is the response to
 * that. BACKLOG-2899: the guard warned and proceeded. BACKLOG-2925 (first pass): the
 * guard sized itself from a partial, a lower bound by construction. Now: the guard
 * sized itself from nothing. Each fix moved the failure one step upstream while
 * leaving `number` as the currency, and `number` cannot represent "unknown" — so
 * every upstream fix had to invent a stand-in, and every stand-in was spendable.
 *
 * `unknown` therefore carries NO `bytes` field. The disk guard cannot multiply what
 * it was never given: `estimate.bytes` does not compile until the caller has
 * narrowed the union, and there is nothing to reach for when it has not.
 */
type BackupSizeEstimate =
  | { kind: "known"; bytes: number; source: EstimateSource }
  | { kind: "unknown"; source: EstimateSource; reason: string };

/**
 * The single place a byte count becomes an estimate, and the single place it can be
 * refused. Pure and total: every input state names its own outcome.
 *
 * Note the ORDER. A measured prior backup is consulted BEFORE device storage, so a
 * failed storage query no longer discards a size we already had — before this, the
 * whole estimate lived inside `if (storageInfo)`, and a device that would not report
 * its capacity threw away a measured 58.8 GB prior backup along with it.
 */
function resolveBackupSizeEstimate(
  priorBackup: PriorBackupBasis,
  storageInfo: DeviceStorageInfo | null,
): BackupSizeEstimate {
  if (priorBackup.kind === "measured") {
    // A measured prior backup of zero bytes is not a backup; it is a walk that
    // returned nothing. Same rule as everything else here: not a size.
    return priorBackup.bytes > 0
      ? { kind: "known", bytes: priorBackup.bytes, source: "existing-backup" }
      : {
          kind: "unknown",
          source: "existing-backup",
          reason: "prior-backup-measured-zero-bytes",
        };
  }

  if (storageInfo === null) {
    // Previously this branch checked a flat 10 GB floor and proceeded regardless of
    // the outcome. It is the same epistemic state as the zeros below — the size is
    // not known — so it now reaches the same refusal rather than a sibling hole.
    return {
      kind: "unknown",
      source: "device-storage-unavailable",
      reason: "device-storage-query-returned-nothing",
    };
  }

  if (!(storageInfo.estimatedBackupSize > 0)) {
    // The founder's case. `!(x > 0)` rather than `x <= 0` so a NaN arriving from any
    // producer lands here too, instead of sliding through a comparison that is false
    // in both directions.
    return {
      kind: "unknown",
      source: "device-storage-unusable",
      reason: `device-storage-reported-no-usable-size (used=${storageInfo.usedSpace} total=${storageInfo.totalCapacity})`,
    };
  }

  return {
    kind: "known",
    bytes: storageInfo.estimatedBackupSize,
    // Unchanged for every known case: a partial and a proven-absent backup both
    // estimate from device storage, and an unknown BASIS is still its own label.
    source: estimateSourceFor(priorBackup),
  };
}

function estimateSourceFor(basis: PriorBackupBasis): EstimateSource {
  switch (basis.kind) {
    case "measured":
      return "existing-backup";
    case "partial":
      // The estimate does NOT come from the partial — it comes from device storage,
      // exactly as on a first sync. Reporting `existing-backup` here would be the
      // instrument lying, the same class as BACKLOG-2917: it would claim a measured
      // prior backup drove a number that it did not.
      return "device-storage";
    case "none":
      return "device-storage";
    case "unknown":
      return "unknown";
    default: {
      // Adding a basis without deciding what it reports fails to compile here.
      const exhaustive: never = basis;
      return exhaustive;
    }
  }
}

/**
 * BACKLOG-2899: how often free space is re-measured while the backup runs.
 *
 * The up-front check is not, on its own, a safety property. It multiplies
 * `storageInfo.estimatedBackupSize` — a figure the code's own comment calls
 * "less accurate", derived from the phone's used space — by a fixed headroom and
 * then, before this change, did not refuse on the result at all: it logged
 * "Proceeding anyway" and continued.
 *
 * A first sync is the exposed case. There is no prior backup to measure, so the
 * check runs on that derived figure, while a first full backup lands on the
 * order of tens of GB — ~59 GB on the founder's Windows machine. A single
 * up-front number cannot carry that alone, so the guard also measures as it goes.
 *
 * NOTE ON PROVENANCE: an earlier version of this comment claimed a 15.9x
 * underestimate on a specific run. That figure was derived from a
 * `bytesTransferred` progress value mistaken for an estimate; the real line was
 * `Using existing backup size for estimate: 55 GB` against a ~59 GB backup —
 * about 7% under, on the branch that HAS a prior backup to measure. Corrected
 * here rather than quietly deleted, because that number had already propagated
 * into four backlog items. Accuracy of the estimate itself is BACKLOG-2896.
 */
export const SYNC_DISK_POLL_INTERVAL_MS = 5000;

/**
 * BACKLOG-2897: transfer-phase backup progress reaches the renderer at most this often.
 *
 * `backupService` emits one `progress` event per parsed stdout chunk, and each one used
 * to become a `sync:progress` send and a React render — 10,000 events in, 10,000 sends
 * out — which is how a full backup made the window stop responding. Time-based, not
 * count-based: the chunk rate varies by orders of magnitude between batches, so an
 * every-Nth gate floods in the fast stretches and freezes the bar in the slow ones.
 * Same rate as the seal pass on the same channel (`backupAtRest.PROGRESS_INTERVAL_MS`).
 */
export const BACKUP_PROGRESS_INTERVAL_MS = 1000;

/**
 * BACKLOG-2899: free space the sync will not consume, in bytes.
 *
 * DERIVED, not picked:
 *
 *   DISK_SPACE_THRESHOLDS.sync   2048 MB   what the rest of the sync pipeline
 *                                          (decrypt, parse, store) already
 *                                          declares it needs to run at all
 *   one poll of drift             256 MB   a BOUND, not a measurement: local
 *                                          iPhone backups run at roughly
 *                                          30-40 MB/s, so a 5 s poll can miss
 *                                          ~200 MB at the top of that range;
 *                                          rounded up
 *   ------------------------------------
 *   reserve                      2304 MB
 *
 * The drift term is deliberately an upper bound rather than an observed rate —
 * it is only ever wrong in the safe direction, and no transfer-rate measurement
 * from this codebase is currently trustworthy enough to derive it from. (An
 * earlier version cited ~40 MB/s as measured, computed from a directory
 * footprint over a wall-clock duration; the footprint is not bytes transferred,
 * and run-to-run growth on that machine was ~150 MB.)
 *
 * This is a FLOOR the sync defends, not a prediction of backup size — the same
 * stance as `DISK_SPACE_THRESHOLDS.messagesImport`. It deliberately says nothing
 * about how large the backup will be, because nothing available up front does.
 */
export const SYNC_DISK_RESERVE_BYTES =
  (DISK_SPACE_THRESHOLDS.sync + 256) * 1024 * 1024;

/**
 * BACKLOG-2899 x BACKLOG-2898: how far free space must move before a poll earns
 * a log line.
 *
 * The monitor measures every 5 s — across a 24.4-minute backup that is ~293
 * readings. Writing all of them reintroduces exactly what BACKLOG-2898 removed:
 * the founder's log went from 4,023 lines to ~100 for this workload, and 293
 * identical "64 GB free" lines would nearly triple it again. Free space that has
 * not moved is not news.
 *
 * 5 GB is sized against the largest backup footprint observed, ~59 GB: a 5 GB
 * step emits ~12 lines at that extreme and one line for an ordinary incremental
 * sync — a small fraction of 2898's ~100-line budget.
 *
 * The measurement interval is NOT the lever here. SYNC_DISK_RESERVE_BYTES bounds
 * its 256 MB drift term at one poll; polling less often widens the window in
 * which the disk can fill undetected. Change what is written, never how often it
 * is measured.
 */
export const SYNC_DISK_LOG_DELTA_BYTES = 5 * 1024 * 1024 * 1024;

/**
 * BACKLOG-2899: within this multiple of the reserve, the sync is approaching the
 * event the guard exists for, and every step gets louder rather than quieter.
 */
export const SYNC_DISK_NEAR_RESERVE_MULTIPLIER = 2;

/**
 * BACKLOG-2899: inside the near-reserve band, 5 GB is coarser than the reserve
 * itself (2304 MB) and would hide the entire run-up. Step down to the reserve's
 * own drift term so the approach is visible.
 */
export const SYNC_DISK_NEAR_RESERVE_LOG_DELTA_BYTES = 256 * 1024 * 1024;

/**
 * Metadata about the last successfully synced backup (TASK-908)
 */
interface LastBackupSync {
  /** Path to the backup directory */
  backupPath: string;
  /** SHA-256 hash of Manifest.db for change detection */
  manifestHash: string;
  /** When the sync was completed */
  syncedAt: Date;
}

/**
 * Sync phases for progress tracking
 */
export type SyncPhase =
  | "idle"
  | "backup"
  | "decrypting"
  | "parsing-contacts"
  | "parsing-messages"
  | "resolving"
  | "cleanup"
  | "complete"
  | "error";

/**
 * Result of a complete sync operation
 */
export interface SyncResult {
  success: boolean;
  messages: iOSMessage[];
  contacts: iOSContact[];
  conversations: iOSConversation[];
  error: string | null;
  duration: number;
  /** Whether the backup was skipped because it hasn't changed (TASK-908) */
  skipped?: boolean;
  /** Reason for skipping (TASK-908) */
  skipReason?: "unchanged" | "force-resync";
  /** Path to backup for attachment extraction (SPRINT-068) */
  backupPath?: string;
  /** Whether backup was encrypted (cleanup needed after persistence) */
  needsCleanup?: boolean;
  /** Unique session ID for ACID rollback on cancel (TASK-2110) */
  sessionId?: string;
  /**
   * BACKLOG-3817: message attachments in an encrypted backup that could not be decrypted.
   * The sync still succeeds; the user is told how many could not be read.
   */
  attachmentsUndecryptable?: number;
  /**
   * BACKLOG-3881: this run stopped because the iPhone's backups are encrypted by Apple
   * ("Encrypt local backup"). Nothing was transferred; `error` tells the user to turn
   * that setting off. The user's next Sync is not a retry and must not wait out the
   * sync cooldown.
   */
  appleEncryptedBackup?: boolean;
  /**
   * BACKLOG-3816: the classified cause of a failed backup, when one is known
   * (`BackupResult.errorCode`; a device disconnect is `CONNECTION_LOST`). The renderer
   * uses it to hold Try Again while the phone's backup service winds down.
   */
  errorCode?: BackupErrorCode;
  /**
   * BACKLOG-3892 S1 (SR D5): sms.db reads that FAILED in this run (a chat, its
   * people, its senders, or the chat list). A failed read looks like an empty chat;
   * S2 must not advance any coverage for a run where this is above zero.
   */
  chatReadFailures?: number;
  /** BACKLOG-3892 S1: what the parse floors did (counts only); absent when no floor plan. */
  parseFloors?: ParseFloorReport;
  /**
   * BACKLOG-3892 S2: what persistence needs to record iPhone coverage. Set ONLY by
   * sync() (a fresh backup of one phone); absent on every other path, which then
   * records no coverage.
   *  - udid: the phone this run read (coverage is per phone, SR D4/D6);
   *  - startedAtMs: when the run started, before the backup was taken — never later
   *    than the snapshot, so it is a safe end for the covered interval;
   *  - floorPlan: the plan the run APPLIED (SR C2), absent = every chat read in full;
   *  - chatFloors: per chat ROWID, the floor actually applied (null = read in full),
   *    including chats skipped as too old.
   */
  coverageRun?: {
    udid: string;
    startedAtMs: number;
    floorPlan?: ChatFloorPlan;
    chatFloors: ReadonlyArray<readonly [number, number | null]>;
    /** BACKLOG-3892 W3b: the oldest text this phone holds (epoch ms); null = unknown. */
    oldestTextMs?: number | null;
  };
}

/**
 * Options for starting a sync operation
 */
export interface SyncOptions {
  /** Device UDID to sync */
  udid: string;
  /** Force full backup (no incremental) */
  forceFullBackup?: boolean;
  /**
   * BACKLOG-3892 S1: per-chat parse floors, resolved by syncHandlers (this class
   * reads no preferences). Absent = every chat read in full (today's sync).
   */
  floorPlan?: ChatFloorPlan;
}

/**
 * Sync progress information
 */
export interface SyncProgress {
  phase: SyncPhase;
  phaseProgress: number;
  overallProgress: number;
  message: string;
  backupProgress?: BackupProgress;
  /** Estimated total backup size in bytes (for progress calculation) */
  estimatedTotalBytes?: number;
  /**
   * BACKLOG-2907: prior-backup state for this device, attached centrally by
   * `emitProgress`. Call sites do not set it.
   */
  priorBackup?: PriorBackupState;
  /** `cleanup` ticks: nothing is being sealed, so the "Securing your iPhone backup" line is hidden. */
  hidden?: boolean;
}

/**
 * Options for processing an existing backup (TASK-908)
 */
export interface ProcessBackupOptions {
  /** Device UDID */
  udid: string;
  /** Force re-processing even if backup hasn't changed (TASK-908) */
  forceResync?: boolean;
}

/**
 * DeviceSyncOrchestrator - Main integration service for iPhone sync on Windows
 *
 * Events:
 * - 'progress': SyncProgress - Progress updates during sync
 * - 'phase': SyncPhase - Phase changes
 * - 'device-connected': iOSDevice - Device connected
 * - 'device-disconnected': iOSDevice - Device disconnected
 * - 'error': Error - Error during sync
 * - 'complete': SyncResult - Sync completed
 *
 * @example
 * ```typescript
 * const orchestrator = new DeviceSyncOrchestrator();
 * orchestrator.on('progress', (progress) => console.log(progress));
 * const result = await orchestrator.sync({ udid: '...' });
 * ```
 */
/**
 * BACKLOG-3598: the last sentence of the disk-guard message, following what happened
 * to the unfinished backup. `null` means no removal was attempted because the sync
 * started from a usable backup (or from an unknown reading), which is kept.
 */
function diskGuardCleanupSentence(cleanup: LeftoverRemoval | null): string {
  if (cleanup?.outcome === "removed") {
    return "The unfinished backup was removed to give that space back. Free up more space and sync again.";
  }
  if (cleanup?.outcome === "failed") {
    return "The unfinished backup could not be removed yet; Keepr will try again at the next sync. Free up space and sync again.";
  }
  return "Your existing backup was kept. Free up space and sync again.";
}

/**
 * BACKLOG-3598: the backup a sync frame has in flight. `udid` is the phone being backed
 * up, so a disconnect of a different phone is ignored; `disconnected` is set once the
 * phone being backed up went away and its backup process was told to stop.
 */
interface BackupInFlight {
  udid: string;
  disconnected: boolean;
  /** A disconnect is being confirmed by a second listing; further events are ignored. */
  confirming: boolean;
}

/**
 * BACKLOG-3598 (SR B2): how many second listings to try before giving up on confirming
 * an unplug. A listing idevice_id could not answer is "unknown" and is retried; after
 * this many unknowns the backup is left running (the no-progress watchdog still applies).
 */
const DISCONNECT_CONFIRM_ATTEMPTS = 3;

/**
 * BACKLOG-3881: Keepr does not read backups the iPhone's owner has encrypted in Finder,
 * Apple Devices or iTunes ("Encrypt local backup"). The sync stops before anything is
 * transferred and the user is told how to turn that setting off. No password is asked
 * for, used or kept. The renderer shows the same text with the steps as a list.
 */
export const APPLE_ENCRYPTED_BACKUP_MESSAGE =
  "Your iPhone backups are password-protected by Apple. Keepr can't read password-protected backups. " +
  "To continue: 1) open Finder (Mac) or Apple Devices (Windows) and select your iPhone; " +
  "2) untick Encrypt local backup and enter that password when asked; " +
  "3) come back and press Sync again. " +
  "Your data stays protected: Keepr encrypts its own copy of your messages.";

/** BACKLOG-3881: the timeline reasonCode for a sync stopped by an Apple-encrypted backup. */
export const APPLE_ENCRYPTED_BACKUP_REASON = "APPLE_ENCRYPTED_BACKUP";

/**
 * BACKLOG-3598: what the user is told when the phone being backed up is unplugged.
 * Deliberately does not contain "cancelled": the renderer treats a result containing
 * that word as a clean idle and would drop it.
 */
export const BACKUP_DEVICE_DISCONNECTED_MESSAGE =
  "Your iPhone was disconnected during the backup. Reconnect it and select Try Again.";

/**
 * BACKLOG-3816: failures caused by backup encryption, recorded as
 * `endedBy=backup-encryption` with their own reasonCode so they are countable apart
 * from device faults.
 */
export const ENCRYPTION_REASON_CODES: ReadonlySet<string> = new Set([
  "PASSWORD_REQUIRED",
  "INCORRECT_PASSWORD",
  "DECRYPTION_FAILED",
  "BACKUP_PASSWORD_UNAVAILABLE",
  "APPLE_ENCRYPTED_BACKUP",
]);

function inMockMode(): boolean {
  try {
    return isMockMode();
  } catch {
    return false;
  }
}

function isEncryptionReasonCode(code: string | undefined): boolean {
  return code !== undefined && ENCRYPTION_REASON_CODES.has(code);
}

/**
 * BACKLOG-3816 G3 / BACKLOG-3814: which backup-tool failures count towards "two in a row
 * -> the next sync unseals everything (C-FULL)".
 *
 * G3 exists because under C-DELTA the tool may need a file that is still sealed, and a
 * failure that damages nothing would then repeat on every sync. So only a failure that
 * could come from the tool reading the kept files counts:
 *  - BACKUP_FILE_MISSING (MBErrorDomain/4): the phone could not get a file it needed;
 *  - UNKNOWN_ERROR: the device reported an unmapped code, or nothing at all said why;
 *  - no code at all: the tool exited without a classified reason.
 * The last two are what a tool tripping over a sealed file would look like, so they count.
 *
 * Everything with a NAMED non-file cause does not count: service unavailable (the
 * phone's handshake; the 2.40.0-rc.1 PC tripped G3 with a held start + an unplug + one of
 * these), connection lost / unplug, watchdog timeout, locked phone, cancel, quit,
 * password, disk space, bad input, an Apple-encrypted backup. Before BACKLOG-3814 this
 * was a deny-list, so every new code counted by default; it is an allow-list now so a
 * new code does not.
 */
const DELTA_PLAUSIBLE_TOOL_FAILURE_CODES: ReadonlySet<string> = new Set([
  "BACKUP_FILE_MISSING",
  "UNKNOWN_ERROR",
]);

function mayBeDeltaToolFailure(errorCode: string | undefined): boolean {
  return errorCode === undefined || DELTA_PLAUSIBLE_TOOL_FAILURE_CODES.has(errorCode);
}

/** BACKLOG-3816: returned by `raceCancel` when the sync was cancelled first. */
const PREFLIGHT_CANCELLED = Symbol("preflight-cancelled");
const PROCESSING_CANCELLED = "Processing cancelled by user";

/**
 * BACKLOG-3816: settle with the step's value, or with PREFLIGHT_CANCELLED as soon as
 * the sync is cancelled. Used only for read-only pre-flight steps: the step itself
 * may keep running, but nothing waits for it. A step that rejects after a cancel is
 * swallowed (no unhandled rejection).
 */
function raceCancel<T>(signal: AbortSignal, step: Promise<T>): Promise<T | typeof PREFLIGHT_CANCELLED> {
  if (signal.aborted) {
    step.catch(() => undefined);
    return Promise.resolve(PREFLIGHT_CANCELLED);
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      step.catch(() => undefined);
      resolve(PREFLIGHT_CANCELLED);
    };
    signal.addEventListener("abort", onAbort, { once: true });
    step.then(
      (v) => {
        signal.removeEventListener("abort", onAbort);
        resolve(v);
      },
      (e) => {
        signal.removeEventListener("abort", onAbort);
        reject(e);
      },
    );
  });
}

export class DeviceSyncOrchestrator extends EventEmitter {
  private deviceService: DeviceDetectionService;
  private backupService: BackupService;
  private decryptionService: BackupDecryptionService;
  /** BACKLOG-3816 S4-C: test seam; production uses the process singleton. */
  backupAtRest: BackupAtRest | null = null;
  /** S4-C: a successful sync's chain, sealed by {@link completeBackupAtRest} after persistence. */
  private pendingAtRestSession: BackupSyncSession | null = null;
  /**
   * BACKLOG-3816: the finished backup's size, waiting for the post-sync seal's listing
   * (C-DELTA: the seal lists every file of the chain anyway). Whoever seals hands it on
   * ({@link finishSyncWithSize}); anything that ends without that listing measures it.
   */
  private pendingBackupSize: DeferredBackupSize | null = null;
  /** S4-C: set once {@link watchBackupAtRestProgress} has subscribed. */
  private atRestProgressWatched = false;
  /** S4-C: the seal started by the last sync's end (tests and quit diagnostics await it). */
  lastAtRestSeal: Promise<void> | null = null;
  private messagesParser: iOSMessagesParser;
  private contactsParser: iOSContactsParser;

  private isRunning: boolean = false;
  /** BACKLOG-3598: set once the app quit has stopped this run's backup process. */
  private stoppedForQuit: boolean = false;
  private abortController: AbortController | null = null;
  private currentPhase: SyncPhase = "idle";
  private estimatedBackupSize: number = 0;
  /**
   * BACKLOG-2907: what we know about a prior backup for the device being synced.
   * Set once per run from `checkBackupStatus`, attached to every progress event by
   * `emitProgress`. Defaults to `"unknown"` so a run that fails before the check
   * reports uncertainty rather than inheriting the previous run's answer.
   */
  private priorBackup: PriorBackupState = "unknown";

  /**
   * BACKLOG-2914 (FIX 4): which timeline phase the backup's counts belong to.
   *
   * The backup used to be ONE phase, so `annotate("backup", …)` always found it. It is
   * now up to three — `backup`, `backup:waiting-for-device`, `backup:transferring` —
   * and `annotate` matches on the phase NAME. Annotating "backup" after the sub-phases
   * have opened would attach the bytes to a record that closed minutes earlier, and
   * `annotate` returns quietly when it matches nothing at all. This field is what the
   * counts are attached to, and it moves with the phase.
   */
  private backupTimelinePhase: string = "backup";
  private startTime: number = 0;

  /** BACKLOG-2899: mid-transfer free-space monitor */
  private diskSpaceMonitor: NodeJS.Timeout | null = null;
  private diskSpaceAborted: boolean = false;
  private diskSpaceAtAbort: number = 0;

  /**
   * BACKLOG-3598 (SR R1): set while a sync frame's backup process may still be alive
   * — from the call to `startBackup` until that call has settled AND any cleanup of
   * the unfinished backup has finished. Settling is the only true "the process has
   * exited" signal: `BackupService.isRunning` is cleared by `cancelBackup` before the
   * process exits, and the watchdog nulls `currentProcess` while it may still run.
   *
   * `forceReset()` deliberately does NOT clear this. It aborts the frame's controller
   * but kills nothing, so after a "Try Again" the earlier idevicebackup2 can still be
   * writing into `Backups/<udid>`; a new frame must not sweep that folder.
   */
  private backupInFlight: BackupInFlight | null = null;

  /**
   * BACKLOG-3814: the single automatic retry after a backup tool start held by a
   * security scan. Windows only (test seam), like the detection in backupService.
   */
  toolHoldRetryEnabled: boolean = process.platform === "win32";
  /** BACKLOG-3814: wait before that retry. Tests shorten this. */
  toolHoldRetryDelayMs: number = TOOL_HOLD_RETRY_DELAY_MS;
  /** BACKLOG-3814: set while that wait runs; a quit aborts it. */
  private toolHoldRetryWait: AbortController | null = null;

  /**
   * BACKLOG-3598 (SR B2): wait before the second listing that confirms an unplug. The
   * detector polls every 2 s and one failed or empty poll is enough for it to report a
   * disconnect. Tests shorten this.
   */
  disconnectConfirmDelayMs = 2000;

  /**
   * BACKLOG-3598 (SR I2): true while an unfinished backup folder is being removed, so
   * the status reads "cleaning up" instead of "backup in progress".
   */
  private removingUnfinishedBackup = false;

  /**
   * Tracks the last successfully synced backup for skip detection (TASK-908)
   * Note: This is in-memory only; cross-session persistence is a future enhancement
   */
  private lastBackupSync: LastBackupSync | null = null;

  /**
   * BACKLOG-2897: the transfer-progress throttle. While the timer runs, transfer events
   * are held (newest wins) and the held one is sent when it fires. A send of any other
   * progress drops the held value, so a stale transfer figure never lands after it.
   */
  private backupProgressTimer: ReturnType<typeof setTimeout> | null = null;
  private heldBackupProgress: SyncProgress | null = null;
  private lastSentBackupMessage: string | null = null;

  constructor() {
    super();
    this.deviceService = deviceDetectionService;
    this.backupService = new BackupService();
    this.decryptionService = new BackupDecryptionService();
    this.messagesParser = new iOSMessagesParser();
    this.contactsParser = new iOSContactsParser();

    this.setupEventForwarding();
  }

  /**
   * Set up event forwarding from child services
   */
  private setupEventForwarding(): void {
    // Forward backup progress events
    this.backupService.on("progress", (progress: BackupProgress) => {
      // BACKLOG-3440: THE ONLY PLACE THE BYTE COUNT IS OBSERVED, so it is the only place
      // it can be recorded. The timeline keeps a high-water mark and the timestamp of
      // the last increase; the pair is what separates "57 GB moving slowly" from "2 GB
      // and then nothing" — the distinction the 2026-09-16 incident could not make.
      //
      // BACKLOG-3784: TRANSFER EVENTS ONLY. backupService re-emits the TOTAL backup size
      // as `bytesTransferred` on its `decrypting` and `finishing` events (the renderer's
      // bar needs that). Recorded here, that total overwrote the high-water mark, so an
      // incremental run that moved a few MB reported the whole 71 GB backup — and
      // `bytesLastIncreasedAt` jumped to the end of every run. `backupBytes` already
      // carries the total.
      if (progress.phase === "transferring") {
        syncTimeline.recordBytesTransferred(progress.bytesTransferred);
      }

      // Calculate progress based on bytes transferred if we have estimated size
      let calculatedProgress = progress.percentComplete;
      if (this.estimatedBackupSize > 0 && progress.bytesTransferred > 0) {
        // Calculate based on actual bytes vs estimated total
        calculatedProgress = Math.min(
          (progress.bytesTransferred / this.estimatedBackupSize) * 100,
          99 // Cap at 99% until we get completion signal
        );
      }

      // BACKLOG-2897: throttled HERE, after the byte count above has seen this event.
      this.forwardBackupProgress(progress.phase, {
        phase: "backup",
        phaseProgress: calculatedProgress,
        overallProgress: this.calculateOverallProgress(
          "backup",
          calculatedProgress,
        ),
        message: this.getBackupProgressMessage(progress),
        backupProgress: progress,
        estimatedTotalBytes: this.estimatedBackupSize > 0 ? this.estimatedBackupSize : undefined,
      });
    });


    // BACKLOG-3440: FIRST SYNC OR INCREMENTAL, RECORDED THE MOMENT THE DEVICE SAYS SO.
    //
    // The founder called this one "super important", and the reason he had to ask is
    // measurable: across the 19 rows recorded before this change, all 5 `cancelled` runs
    // had `incremental` and `backup_mode_source` NULL, because both were written after
    // the sync resolved and a run that never resolves never reaches that line. A first
    // sync and an incremental sync have completely different expected durations, so any
    // judgement about "this is taking too long" is meaningless without knowing which is
    // running — and that judgement is most needed on exactly the runs that were missing
    // it. `backupService` parses the device's own "Full backup mode." / "Incremental
    // backup mode." line mid-run; this carries it to the row at that moment instead of
    // at the end.
    this.backupService.on("backup-mode", (mode: "incremental" | "full") => {
      syncTimeline.setContext({
        incremental: mode === "incremental",
        backupModeSource: "device-reported",
      });
    });

    // BACKLOG-2911 (FIX 3): the event name is historical. It means "the device has not
    // started sending files yet", and a passcode prompt is one of at least three
    // causes — see `PASSCODE_WAIT_DETECTION_MS` in backupService.
    this.backupService.on("waiting-for-passcode", () => {
      log.info("[DeviceSyncOrchestrator] Device has not started sending files yet");
      // BACKLOG-2914 (FIX 4): WAIT-ON-DEVICE IS NOT MACHINE TIME.
      //
      // Three runs on 2026-08-28 waited 507 s, 684.6 s and 903.9 s before a single byte
      // moved, and every one of those waits was INSIDE the `backup` figure — the
      // 52-minute backup on the complete run was ~16% waiting. Fold that into a machine
      // phase and the model learns syncs are eight to fifteen minutes slower than they
      // are, and every duration estimate built on it inherits the error.
      //
      // It is its own phase from here. What it is waiting ON is not established — the
      // device may be indexing, or a person may not have picked up their phone — which
      // is why the phase is named for the observation (BACKLOG-2911 FIX 3) rather than
      // for a cause. Root-causing the wait is explicitly not this branch's job.
      this.enterBackupPhase("backup:waiting-for-device");
      this.emit("waiting-for-passcode");
    });

    // BACKLOG-4002 (Windows): the backup tool is suspended / running again. Forwarded as
    // one event with a flag so the renderer has a single channel to clear on.
    this.backupService.on("tool-suspended", (payload: { userError: UserFacingError }) => {
      log.warn("[DeviceSyncOrchestrator] Backup tool is suspended; showing the notice");
      this.emit("tool-suspended", { suspended: true, userError: payload.userError });
    });
    this.backupService.on("tool-resumed", () => {
      log.info("[DeviceSyncOrchestrator] Backup tool is running again; notice cleared");
      this.emit("tool-suspended", { suspended: false });
    });

    this.backupService.on("passcode-entered", () => {
      // BACKLOG-2911 (FIX 3): marks the END of the wait, not the entry of a passcode.
      log.info("[DeviceSyncOrchestrator] Device started sending files; the wait is over");
      // BACKLOG-2914 (FIX 4): the wait is over and the transfer is the next phase.
      // This event fires only when the wait phase was opened (the backup service gates
      // it on `hasEmittedPasscodeWaiting`), so a run whose transfer starts inside five
      // seconds stays a single `backup` phase — correct, because it did not wait.
      this.enterBackupPhase("backup:transferring");
      this.emit("passcode-entered");
    });

    // Forward device events
    this.deviceService.on("device-connected", (device: iOSDevice) => {
      this.emit("device-connected", device);
    });

    this.deviceService.on("device-disconnected", (device: iOSDevice) => {
      this.emit("device-disconnected", device);
      this.abortBackupOnDisconnect(device);
    });
  }

  /**
   * Start the sync process
   */
  async sync(options: SyncOptions): Promise<SyncResult> {
    // BACKLOG-3817: the decrypted parse copy this run made, if any — removed on every
    // failure path here; on success the handler removes it after persistence.
    let parseCopyPath: string | null = null;
    // BACKLOG-3816 S4-C: the at-rest session for the kept backup. Every exit after
    // beginSync seals in this function's finally, except a success, whose chain the
    // parsers and the attachment copier still read: that one is handed to
    // completeBackupAtRest(), which syncHandlers calls when persistence ends.
    let atRestSession: BackupSyncSession | null = null;
    let atRestHandedOff = false;
    // BACKLOG-3816: set once this sync's seal has started (C-DELTA: right after the parse copy).
    let atRestSealStarted = false;
    // Set when the backup tool itself failed (not a cancel, quit, disconnect, disk guard
    // or password failure): the sealing step then makes the next sync of a C-DELTA phone C-FULL.
    let forceFullNext: string | undefined;
    // G3: the backup tool finished (resets the consecutive tool-failure count).
    let backupToolOk = false;
    // BACKLOG-3814: a backup tool start was held during this sync.
    let heldToolStart = false;
    // BACKLOG-3816: the backup's size walk was deferred and reports on its own.
    let deferredSizePending = false;
    if (this.isRunning) {
      return this.errorResult("Sync already in progress");
    }

    // BACKLOG-3598 (SR R1): an earlier frame's backup process may still be alive
    // (after "Try Again", or a cancel whose process has not exited yet). This frame
    // would throw "Backup already in progress" at `startBackup` anyway, and before
    // that its leftover sweep would run against a folder that process is still
    // writing. Fail fast instead. Returned directly, NOT through `errorResult`:
    // `isRunning` is false here, so `errorResult` would close the sync timeline,
    // which still belongs to the earlier frame — this frame never called `beginSync`.
    if (this.backupInFlight !== null) {
      log.warn(
        "[DeviceSyncOrchestrator] Sync refused: the previous sync's backup is still stopping",
      );
      Sentry.addBreadcrumb({
        category: "sync",
        message: "Sync refused while a previous backup is still stopping",
      });
      return {
        success: false,
        messages: [],
        contacts: [],
        conversations: [],
        error: "Sync already in progress",
        duration: 0,
      };
    }

    this.isRunning = true;
    this.stoppedForQuit = false;
    // BACKLOG-2907: a new run must establish its own answer. Without this reset the
    // early progress events of run 2 would carry run 1's prior-backup state.
    this.priorBackup = "unknown";
    this.clearBackupProgressThrottle();
    this.backupTimelinePhase = "backup";
    this.abortController = new AbortController();
    // BACKLOG-3816: this frame's own cancel token. Read from here on, never through
    // `this.abortController`, which a later frame replaces.
    const preflightSignal = this.abortController.signal;
    this.startTime = Date.now();
    this.estimatedBackupSize = 0;

    // BACKLOG-2898: open the phase timeline for this run.
    syncTimeline.beginSync({ platform: process.platform });
    // BACKLOG-3816: the deferred size walk reports into this run only.
    const timelineRunId = syncTimeline.currentRunId?.() ?? null;

    // BACKLOG-2914 (FIX 4): the HOST half of the outcome row's environment.
    //
    // A Mac at 98% full — which the founder's was on 2026-08-27 — writes 40 GB very
    // differently from one at 40%. Without host disk state, "this release got slower"
    // and "this user's disk filled up" are the same shape in the data. All four values
    // are free: `os` is already imported and the disk reading is the same
    // `checkAvailableDiskSpace` the guard runs anyway.
    syncTimeline.setContext({
      hostOsRelease: os.release(),
      hostTotalMemBytes: os.totalmem(),
    });
    // Host DISK is recorded further down, at the reserve check that already reads it.
    // Doing it here would mean a floating promise racing the outcome row — on a fast
    // failure the row would carry the value or not depending on timing, which is worse
    // than not carrying it, because the gap would look like a disk that could not be
    // read rather than a run that ended first.

    // TASK-2110: Generate session ID for ACID rollback on cancel
    const sessionId = crypto.randomUUID();

    log.info("[DeviceSyncOrchestrator] Starting sync", { udid: options.udid, sessionId });

    try {
      // BACKLOG-3598: remove unfinished backups that earlier failed or cancelled syncs
      // left behind (including ones left by builds before this one). BEFORE the disk
      // check, so a leftover cannot fail the very check that would reclaim its space.
      await this.sweepLeftoverBackups();
      if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "leftover-sweep");

      // TASK-2276: Pre-sync checks with user-facing error messages
      // Check disk space using the diagnostic utility (enriched errors for UI)
      let diskCheck = await checkDiskSpaceForOperation("sync");
      // A quarantined (unreadable) backup never blocks the sync: delete the oldest first.
      while (!diskCheck.sufficient && (await this.deleteOldestQuarantined())) {
        diskCheck = await checkDiskSpaceForOperation("sync");
      }
      if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "disk-check");
      if (!diskCheck.sufficient) {
        const userError = formatDiskSpaceError(diskCheck.availableMB, diskCheck.requiredMB);
        log.warn("[DeviceSyncOrchestrator] Pre-sync disk space check failed", {
          availableMB: diskCheck.availableMB,
          requiredMB: diskCheck.requiredMB,
        });
        this.isRunning = false;
        this.emit("error", { message: userError.description, userError });
        return this.errorResult(userError.description);
      }

      // TASK-2276: On Windows, check Apple drivers before attempting sync
      let driversInstalled = true;
      let serviceRunning = true;
      if (process.platform === "win32") {
        // BACKLOG-3953: every file the iPhone tools need, checked BEFORE the driver
        // check — that check can launch idevice_id, and a removed idevice_id there reads
        // as "Apple Mobile Device Service not running", the wrong advice.
        const toolBlock = checkToolFilesForBlock("pre-flight");
        if (toolBlock) {
          const userError = formatToolBlockedError(keeprInstallFolder());
          log.warn("[DeviceSyncOrchestrator] iPhone tool files missing", {
            missingFiles: toolBlock.missingFiles,
          });
          // SR R3: the pre-flight exits above and below record no reason, which is why
          // a pre-flight failure reaches sync_outcomes with reason_code null.
          syncTimeline.setContext({ endedBy: "tool-blocked", reasonCode: "TOOL_BLOCKED" });
          this.isRunning = false;
          this.emit("error", { message: userError.description, userError });
          return this.errorResult(userError.description, "TOOL_BLOCKED");
        }

        const driverStatus = await checkAppleDrivers();
        if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "driver-check");
        driversInstalled = driverStatus.isInstalled;
        serviceRunning = driverStatus.serviceRunning;
        // BACKLOG-3927 / BACKLOG-3363: the Store build and Windows on ARM have no
        // "Install Sync Tools" or repair button; their texts point at Apple
        // Devices instead.
        const appleDevicesOnly = !appleInstallerAllowed();
        if (!driverStatus.isInstalled) {
          const userError = appleDevicesOnly
            ? formatStoreAppleDevicesMissingError()
            : formatMissingDriversError();
          log.warn("[DeviceSyncOrchestrator] Apple drivers not installed");
          // BACKLOG-1354: Breadcrumb + captureMessage when pre-sync fails
          Sentry.addBreadcrumb({
            category: "iphone.sync",
            message: "Pre-sync failed: Apple drivers not installed",
            level: "warning",
            data: { driversInstalled: false, serviceRunning: false },
          });
          Sentry.captureMessage("Pre-sync check failed: Apple drivers not installed", {
            level: "warning",
            tags: { component: "device_sync", platform: process.platform },
          });
          this.isRunning = false;
          this.emit("error", { message: userError.description, userError });
          return this.errorResult(userError.description);
        }
        if (!driverStatus.serviceRunning) {
          // BACKLOG-3927: the text follows the source that is installed.
          // Apple Devices -> open the app (either build). Apple's MSI ->
          // website keeps its Repair text; without a Repair button (Store
          // build, Windows on ARM), a neutral line.
          const userError =
            driverStatus.installedVia === "apple-devices"
              ? formatStoreAppleDevicesNotRunningError()
              : appleDevicesOnly
                ? formatMsiServiceStoppedNeutralError()
                : formatDriverServiceStoppedError();
          log.warn("[DeviceSyncOrchestrator] Apple Mobile Device Service not running");
          // BACKLOG-1354: Breadcrumb + captureMessage when pre-sync fails
          Sentry.addBreadcrumb({
            category: "iphone.sync",
            message: "Pre-sync failed: Apple Mobile Device Service not running",
            level: "warning",
            data: { driversInstalled: true, serviceRunning: false },
          });
          Sentry.captureMessage("Pre-sync check failed: Apple Mobile Device Service stopped", {
            level: "warning",
            tags: { component: "device_sync", platform: process.platform },
          });
          this.isRunning = false;
          this.emit("error", { message: userError.description, userError });
          return this.errorResult(userError.description);
        }
      }

      // BACKLOG-1354: Pre-sync summary breadcrumb with all check results
      const libimobiledeviceAvailable = canUseLibimobiledevice();
      const connectedDevices = this.deviceService.getConnectedDevices();

      // BACKLOG-2914 (FIX 4): the DEVICE half of the environment, from data
      // `deviceDetectionService` already holds for the disk guard and then discards.
      //
      // PII: `productType` ("iPhone14,2") and `productVersion` ("17.0") only. NOT
      // `name` — the founder's is a personal nickname — and NOT `udid` or
      // `serialNumber`. The repo is public and this row is written to a support log.
      const syncingDevice = connectedDevices.find((d) => d.udid === options.udid);
      if (syncingDevice) {
        syncTimeline.setContext({
          deviceModel: syncingDevice.productType,
          deviceIosVersion: syncingDevice.productVersion,
        });
      }
      Sentry.addBreadcrumb({
        category: "iphone.sync",
        message: "Pre-sync checks passed",
        level: "info",
        data: {
          driversInstalled,
          serviceRunning,
          libimobiledeviceAvailable,
          devicesDetectedCount: connectedDevices.length,
          diskSpaceSufficientMB: diskCheck.availableMB,
          platform: process.platform,
        },
      });

      // Step 0: Check for existing/interrupted backups
      this.emitProgress({
        phase: "backup",
        phaseProgress: 0,
        overallProgress: 0,
        message: "Initializing sync...",
      });

      // Check if there's an existing backup (could be complete or interrupted)
      // BACKLOG-3816: on a large backup this walk takes minutes (576k files on the PC,
      // ~135 s). It stops at the next file on cancel, and the sync does not wait for it.
      const backupStatus = await raceCancel(
        preflightSignal,
        this.backupService.checkBackupStatus(options.udid, { signal: preflightSignal, useRecordedSize: true }),
      );
      if (backupStatus === PREFLIGHT_CANCELLED) {
        return this.endCancelledPreflight(preflightSignal, "backup-status");
      }
      // BACKLOG-2907 + BACKLOG-2917: record what this check actually established.
      //
      // #2413 wrote `backupStatus?.exists === true ? "exists" : "unknown"` and
      // documented `"none"` as NOT PRODUCED YET, naming the reason: `checkBackupStatus`
      // returned `null` both for ENOENT and for a thrown check, so "there is no prior
      // backup" could not be established. The banner gates on `priorBackup === "none"`,
      // so it rendered in NO reachable state — it went from always-on (2907's original
      // defect) to never-on.
      //
      // BACKLOG-2917 is what makes `"none"` producible. `absent` is a proven ENOENT;
      // `unknown` is a check that failed and establishes nothing. That distinction is
      // the entire reason this branch exists, and `backupStatus?.exists` no longer
      // compiles against the union, so this mapping could not be skipped at merge time.
      //
      // BACKLOG-2938 — THIS MAPPING FOLLOWS USABILITY, NOT EXISTENCE.
      //
      // What it used to do, and the argument for it, kept here so the next reader
      // does not re-derive the old rule and revert this:
      //
      //   > `present` maps to `"exists"` for COMPLETE AND PARTIAL ALIKE. 2925 asks
      //   > "may this size a disk guard?" — a partial may not, because it is a lower
      //   > bound by construction. 2907 asks "is the user on their first sync?" — a
      //   > partial means no, because a prior transfer already happened. Both are
      //   > correct in their own domain, and deliberately NOT unified here.
      //
      // That reasoning is SOUND for a genuine partial — a torn multi-GB transfer
      // where data really moved. It is FALSE for the state MEASURED on the founder's
      // production install: a device directory holding a 6.3 MB `Info.plist` and no
      // manifest, where nothing usable was ever transferred and the next sync is a
      // full one. Both land in `kind: "partial"` below; only one of them means "a
      // prior transfer already happened".
      //
      // In that state the app told him two things about one fact: the switch below
      // emits "Previous backup can't be used. Starting a fresh backup..." while
      // `"exists"` withheld "First sync may take up to two hours...". Founder ruling,
      // 2026-08-27: "if the sync isn't useable show the this may take two hours msg."
      // The banner is not a description of what is on disk — it is a warning that a
      // full transfer is coming — so it must be driven by the SAME determination that
      // produces the "can't be used" message.
      //
      //   present AND usable      -> "exists"   incremental; no banner
      //   present AND NOT usable  -> "none"     full transfer; SHOW the banner
      //   absent                  -> "none"     full transfer; SHOW the banner
      //   unknown                 -> "unknown"  establishes nothing; claim neither
      //
      // One predicate, `isUsablePriorBackup`, answers for this mapping (through
      // `toPriorBackupState`, which `backup:check-status` also calls — BACKLOG-2931) and
      // for the BACKLOG-2925 estimate basis below — because the defect this item fixes
      // was two sites answering "is the prior backup any good?" separately. Deriving
      // the condition again at either site is how it returns in a new form;
      // `deviceSyncOrchestrator.usabilityParity-2938.test.ts` pins the two together
      // through their observable outputs rather than through the predicate itself.
      //
      // This changes nothing about which number sizes the disk guard. 2925's question
      // still gets 2925's answer — the two questions simply turn out to share one:
      // a directory that cannot be restored from neither sizes a guard nor spares the
      // user a full transfer.
      const usableAsPriorBackup = isUsablePriorBackup(backupStatus);

      this.priorBackup = toPriorBackupState(backupStatus);

      // BACKLOG-2914 (FIX 4): RECORDED, NOT INFERRED LATER.
      //
      // First and incremental are two different distributions; averaging them gives an
      // estimate wrong for both. The flag is written from the SAME `isUsablePriorBackup`
      // that decides everything else about the prior backup — including, since
      // BACKLOG-2911's second pass, that an interrupted-but-complete backup counts as
      // usable. Flip that predicate and this value flips with it, which is the control
      // BACKLOG-2894 asks for.
      //
      // Three states, not two: `unknown` means the check itself failed and NOTHING was
      // established. Collapsing it to `true` or `false` is the BACKLOG-2917 defect, and
      // it would poison the very split this field exists to make.
      syncTimeline.setContext({ priorBackup: this.priorBackup });

      // BACKLOG-3598: what THIS frame found at start, kept in a local so a later frame
      // rewriting `this.priorBackup` cannot change this frame's decision. A failed or
      // cancelled sync may remove the folder only if it was absent or unusable when
      // the sync began; a usable prior backup is kept, and an unknown read decides
      // nothing. (The removal itself re-reads the folder after the backup process has
      // exited and deletes only when `Manifest.db` is missing.)
      const mayRemoveUnfinishedBackup =
        backupStatus.state === "absent" ||
        (backupStatus.state === "present" && !usableAsPriorBackup);


      // BACKLOG-2917: `let existingBackupSize = 0` used to live here, and it was the
      // same defect wearing a second costume — `0` meant BOTH "no prior backup" and
      // "we could not find out". Every decision below then keyed off `> 0`, so an
      // unknown silently selected the first-sync path and the telemetry recorded it
      // as fact. The basis is now named, so "we do not know" is a value the estimate,
      // the headroom and the mark all have to handle explicitly.
      let priorBackup: PriorBackupBasis;

      if (backupStatus.state === "unknown") {
        // Proven: nothing. Do NOT say "first sync" — that is the 2917 defect, and
        // BACKLOG-2886's rule is that uncertainty must refuse, never substitute.
        priorBackup = { kind: "unknown", reason: backupStatus.reason };
        log.error(
          `[DeviceSyncOrchestrator] Could not establish whether a previous backup exists (${backupStatus.reason}); NOT treating this as a first sync.`,
        );
        this.emitProgress({
          phase: "backup",
          phaseProgress: 0,
          overallProgress: 0,
          message: "Checking your iPhone...",
        });
      } else if (backupStatus.state === "present") {
        // The directory is there. Its SIZE is a separate three-state reading: a walk
        // that threw must not be reported as a measured prior backup.
        // BACKLOG-2925: `deviceSyncOrchestrator.ts:440` used to assign the prior
        // backup's size UNCONDITIONALLY. BACKLOG-2911 made `isInterrupted` available
        // three lines later and nothing downstream consulted it, so an interrupted run
        // fed the estimate (a lower bound by construction), took the TIGHTER 1.1x
        // headroom commented "for existing backups (accurate size)", and reported
        // `reusedPreviousBackup: true` on a run where reuse is impossible.
        //
        // BACKLOG-2899's own mid-transfer abort MANUFACTURES this state: it
        // deliberately leaves the partial on disk, so the next run dropped its headroom
        // against a number that abort guaranteed was too small. The guard made its own
        // next invocation weaker.
        //
        // The gate is `isComplete` — see `isUsablePriorBackup`. BACKLOG-2911's second
        // pass removed `!isInterrupted` from it, and THIS SITE IS THE 11.5 GB NUMBER
        // the founder saw: on 2026-08-28 an interrupted-but-complete 57.9 GB backup
        // took the `partial` arm here, so `resolveBackupSizeEstimate` fell through to
        // `0.25 x used space` and produced "Estimated backup size: 11547 MB" for a
        // directory that had just been measured at 57.9 GB. The measured size is a
        // lower bound only when the INDEX is torn; an intact manifest with a torn
        // snapshot is the size of the backup that is actually on disk.
        //
        // Still deliberately NOT also `snapshotState === "finished"` — that would
        // demote STATE D (a manifest present, Status.plist absent: a real backup
        // predating this device writing one) from a MEASURED size to the
        // `0.25 x used space` estimate that BACKLOG-2918 documents as untrustworthy
        // and BACKLOG-2910 removed the justification for. Trading a measured number
        // for a discredited one is a downgrade, not a tightening. Ruled on by SR
        // review, and the 2026-08-28 experiment extends it to `"unfinished"`.
        //
        // BACKLOG-2938: this gate used to derive `isComplete && !isInterrupted` here,
        // a second time, independently of the UI-facing mapping above. That is exactly
        // how the founder came to be told "previous backup can't be used" and NOT told
        // his sync would take hours: one fact, two derivations. The predicate is now
        // hoisted above the mapping and read here — one evaluation, two consumers.
        // Do not re-inline it.
        priorBackup = !backupStatus.size.measured
          ? { kind: "unknown", reason: `size-unmeasured: ${backupStatus.size.reason}` }
          : usableAsPriorBackup
            ? { kind: "measured", bytes: backupStatus.size.bytes }
            : { kind: "partial", bytes: backupStatus.size.bytes };

        if (priorBackup.kind === "partial") {
          // `isInterrupted` is still LOGGED here — it is a real fact about the last
          // run and it is what a support reader wants next — it simply no longer
          // decides anything. Reading this line as "interrupted, therefore refused"
          // is the misreading that produced BACKLOG-2911's second pass.
          log.warn(
            `[DeviceSyncOrchestrator] Previous backup is on disk (${priorBackup.bytes} bytes) but has no usable index (isComplete=${backupStatus.isComplete}, isInterrupted=${backupStatus.isInterrupted}); estimating from device storage instead. See BACKLOG-2925.`,
          );
        }

        if (!backupStatus.size.measured) {
          log.error(
            `[DeviceSyncOrchestrator] A previous backup exists but its size could not be measured (${backupStatus.size.reason}); estimating as if unknown, not as a first sync.`,
          );
        }

        const sizeGB = backupStatus.size.measured
          ? (backupStatus.size.bytes / 1024 / 1024 / 1024).toFixed(1)
          : null;

        // BACKLOG-2926: an EXHAUSTIVE switch over the device's own verdict, replacing
        // `if (isInterrupted) ... else if (isComplete)`. That pair had no third arm, so
        // a directory which is neither interrupted nor complete fired NOTHING and the
        // user was told nothing at all — the defect BACKLOG-2911 was filed to fix,
        // closed for `uploading` and still open for `absent`.
        //
        // Two on-disk states reached that silence, not one:
        //   snapshotState "absent"   + no Manifest.db  <- MEASURED on the founder's
        //                                                 production install
        //   snapshotState "finished" + no Manifest.db  <- a finished snapshot that
        //                                                 never produced a manifest
        // The item names only the first. Both are handled below.
        //
        // The `never` arm is the reintroduction guard: adding a fourth snapshot state,
        // or deleting a case, fails to compile rather than silently falling through to
        // the same silence this replaces.
        //
        // BACKLOG-2911 (second pass): the REUSE announcement is now a closure, because
        // TWO arms reach it. Before this change only `finished`/`absent` could announce
        // reuse and `unfinished` always announced a restart — which is how the founder,
        // whose 57.9 GB manifest was byte-identical after the interruption, was told
        // "Previous sync didn't finish. Starting over..." while the device went on to
        // transfer incrementally against that very manifest. The predicate and the
        // sentence have to move together or the fix is invisible to him.
        const announceUsablePriorBackup = async (interrupted: boolean): Promise<void> => {
          const lastSync = backupStatus.lastModified;
          const timeSinceLastSync = lastSync
            ? Math.round((Date.now() - lastSync.getTime()) / 1000 / 60)
            : null;
          log.info(
            `[DeviceSyncOrchestrator] Previous backup exists (${sizeGB === null ? "size unmeasured" : `${sizeGB} GB`}), last modified ${timeSinceLastSync} minutes ago, lastRunInterrupted=${interrupted}`,
          );

          // Format time since last sync for user
          let timeAgoStr = "";
          if (timeSinceLastSync !== null) {
            if (timeSinceLastSync < 60) {
              timeAgoStr = `${timeSinceLastSync} minutes ago`;
            } else if (timeSinceLastSync < 1440) {
              timeAgoStr = `${Math.round(timeSinceLastSync / 60)} hours ago`;
            } else {
              timeAgoStr = `${Math.round(timeSinceLastSync / 1440)} days ago`;
            }
          }

          // The size and "synced X ago" are unchanged. The interrupted variant adds
          // ONE clause, and it claims only what the experiment established: the data
          // already on disk is kept. It does NOT promise a host-side resume, and it
          // does NOT promise the device will credit every partially-transferred file —
          // neither is knowable from here. What was measured is that the index
          // survived and the next run continued from it.
          const found =
            sizeGB === null
              ? `Found previous backup (synced ${timeAgoStr})`
              : `Found previous backup (${sizeGB} GB, synced ${timeAgoStr})`;

          this.emitProgress({
            phase: "backup",
            phaseProgress: 0,
            overallProgress: 0,
            message: interrupted
              ? `${found} — last sync was interrupted, but nothing is lost`
              : found,
          });

          // Brief pause to let user see this message
          await raceCancel(preflightSignal, new Promise(resolve => setTimeout(resolve, 1500)));

          this.emitProgress({
            phase: "backup",
            phaseProgress: 0,
            overallProgress: 0,
            message: "Comparing with iPhone to find new data...",
          });
        };

        switch (backupStatus.snapshotState) {
          case "unfinished": {
          // BACKLOG-2911 (first pass): this branch used to say "Resuming..." and then
          // issue a byte-identical backup request. There is no HOST-SIDE resume to
          // perform: `idevicebackup2` never reads `Status.plist` on the backup path,
          // and `ForceFullBackup` is the only option the mobilebackup2 protocol accepts
          // on a backup request — the device decides what to re-send. That finding
          // stands, and nothing here asks for a resume.
          //
          // BACKLOG-2911 (second pass): what did NOT stand is the conclusion drawn from
          // it, that the directory was therefore worthless. The 2026-08-28 controlled
          // interruption showed the device resuming ITSELF against an unchanged
          // `Manifest.db` — so this arm splits on whether that index is still there.
          if (backupStatus.isComplete) {
            // The founder's measured case: complete, `SnapshotState: uploading`,
            // manifest byte-identical to before the cable was pulled. The next run is
            // an incremental one and the 57.9 GB on disk is its baseline. Announcing a
            // restart here is what sent him a two-hour first-sync warning and an
            // 11.5 GB estimate for a backup he already had.
            await announceUsablePriorBackup(true);
            break;
          }

          // No manifest. The index is what the device diffs against, so without it
          // there is nothing to continue from and the next run really does start over.
          // BACKLOG-2917: the size is reported only when it was measured. Printing
          // "null GB" or silently substituting "0.0 GB" would be the same class of
          // lie this item exists to remove, in the user-facing half of the app.
          log.warn(
            `[DeviceSyncOrchestrator] Previous backup did not finish and has no manifest (${sizeGB === null ? "size unmeasured" : `${sizeGB} GB on disk`}); starting a new backup. See BACKLOG-2911.`,
          );
          this.emitProgress({
            phase: "backup",
            phaseProgress: 0,
            overallProgress: 0,
            message:
              sizeGB === null
                ? "Previous sync didn't finish. Starting over..."
                : `Previous sync didn't finish (${sizeGB} GB saved). Starting over...`,
          });
          break;
          }

          case "finished":
          case "absent": {
          // Nothing claims this snapshot tore. Whether it is USABLE is a separate
          // question, answered by `isComplete` (Manifest.db + Info.plist), and the two
          // must not be conflated: `absent` + a manifest is a real backup from before
          // this device wrote a Status.plist, while `absent` + no manifest is a
          // directory holding nothing anyone can restore from.
          if (!backupStatus.isComplete) {
            // THE 2926 STATE. Measured on the founder's production install: a device
            // directory holding a 6.3 MB `Info.plist` and nothing else — no
            // Status.plist, no Manifest.db, no blob directories. Today he is told
            // nothing whatsoever here and the sync simply appears to stall.
            //
            // The message deliberately does NOT say "didn't finish": there is no
            // evidence the transfer ever started, and claiming otherwise would be
            // inventing a cause. It says only what is established — this cannot be
            // used, and a fresh backup is starting.
            // The precise size belongs in the log, where it is diagnostic. It does NOT
            // belong in the message: this branch is by construction the sub-GB case
            // ("Info.plist and nothing else" is its canonical shape), so `toFixed(1)`
            // on GB renders the founder's real 6,343,173-byte directory as
            // "0.0 GB on disk" — which reads as a rendering bug and tells him nothing
            // he can act on. The size of a directory he cannot use is not decision
            // -relevant; that it cannot be used is.
            log.warn(
              `[DeviceSyncOrchestrator] Previous backup directory is not usable (snapshotState=${backupStatus.snapshotState}, isComplete=false, ${backupStatus.size.measured ? `${backupStatus.size.bytes} bytes on disk` : "size unmeasured"}); starting a fresh backup. See BACKLOG-2926.`,
            );
            this.emitProgress({
              phase: "backup",
              phaseProgress: 0,
              overallProgress: 0,
              message: "Previous backup can't be used. Starting a fresh backup...",
            });
            break;
          }

          // Nothing says the last run tore, and the index is intact. Ordinary reuse.
          await announceUsablePriorBackup(false);
          break;
          }

          default: {
            // Unreachable by construction. If a fourth snapshot state is ever added,
            // this line stops compiling — which is the point. The previous shape
            // absorbed a new state into silence with no signal at all.
            const exhaustive: never = backupStatus.snapshotState;
            log.error(
              `[DeviceSyncOrchestrator] Unhandled snapshot state: ${String(exhaustive)}`,
            );
            break;
          }
        }
      } else {
        // BACKLOG-2917: reached ONLY on a proven ENOENT. Before this item the same
        // branch also absorbed every failed check, which is how a thrown check came
        // to announce a first sync to the user and to the telemetry.
        priorBackup = { kind: "none" };
        this.emitProgress({
          phase: "backup",
          phaseProgress: 0,
          overallProgress: 0,
          message: "Preparing first sync (this may take a while)...",
        });
      }
      if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "prior-backup");

      // BACKLOG-2899: Refuse up front when free space is ALREADY below the
      // reserve the mid-transfer monitor defends. Same constant, same semantic:
      // if the first poll would abort the backup, do not start it.
      //
      // Deliberately NOT a refusal on `estimate x headroom`: the reserve is the
      // only number here that does not depend on the estimate at all, and a
      // refusal on the FIRST-sync branch would rest on `0.25 x used space`,
      // which no measurement in this codebase currently validates (BACKLOG-2896;
      // the ratio's stated basis is itself disputed by BACKLOG-2910).
      //
      // This is narrower than it should be. On the `existingBackupSize > 0`
      // branch the estimate is a PRIOR BACKUP'S MEASURED SIZE and was ~7% under
      // on the founder's run, so refusing up front there would cost a user
      // nothing while a mid-transfer abort costs a full 20-25 minute run. That
      // is filed separately; this change does not make it.
      const reserveCheck = await this.reclaimQuarantineUntil(
        await this.checkAvailableDiskSpace(SYNC_DISK_RESERVE_BYTES),
        () => this.checkAvailableDiskSpace(SYNC_DISK_RESERVE_BYTES),
      );
      if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "reserve-check");
      // BACKLOG-2914 (FIX 4): host disk, from the reading the guard already took.
      if (!reserveCheck.unavailable) {
        syncTimeline.setContext({
          hostDiskFreeBytes: reserveCheck.availableSpace,
          ...(reserveCheck.totalSpace !== undefined
            ? { hostDiskTotalBytes: reserveCheck.totalSpace }
            : {}),
        });
      }
      if (!reserveCheck.hasEnoughSpace) {
        const userError = formatDiskSpaceError(
          Math.round(reserveCheck.availableSpace / 1024 / 1024),
          Math.round(SYNC_DISK_RESERVE_BYTES / 1024 / 1024),
        );
        log.warn("[DeviceSyncOrchestrator] Sync refused: free space below reserve", {
          availableBytes: reserveCheck.availableSpace,
          reserveBytes: SYNC_DISK_RESERVE_BYTES,
        });
        Sentry.captureMessage("Sync refused: free space below reserve", {
          level: "warning",
          tags: { service: "sync-orchestrator", failure_reason: "disk_space" },
          extra: {
            availableBytes: reserveCheck.availableSpace,
            reserveBytes: SYNC_DISK_RESERVE_BYTES,
          },
        });
        this.isRunning = false;
        this.emit("error", { message: userError.description, userError });
        return this.errorResult(userError.description);
      }

      // Step 1: Get device storage info to estimate backup size
      // BACKLOG-3996: the signal stops the query itself on Cancel (raceCancel alone only
      // stopped waiting for it), and a query that never answered is stopped at the time
      // limit and ends the sync with its own message.
      let storageQueryTimedOut = false;
      // BACKLOG-4124: the query exited 0 without one byte from the phone. Used only to
      // word and record the size-unknown refusal below; it refuses nothing on its own.
      let storageQueryNoAnswer = false;
      const storageInfoOrCancel = await raceCancel(
        preflightSignal,
        this.deviceService.getDeviceStorageInfo(options.udid, {
          signal: preflightSignal,
          onTimeout: () => {
            storageQueryTimedOut = true;
          },
          onNoAnswer: () => {
            storageQueryNoAnswer = true;
          },
        }),
      );
      if (storageInfoOrCancel === PREFLIGHT_CANCELLED) {
        return this.endCancelledPreflight(preflightSignal, "storage-query");
      }
      if (storageQueryTimedOut) {
        return this.failForToolTimeout("storage-query");
      }
      const storageInfo = storageInfoOrCancel;
      // BACKLOG-2914 (FIX 4): what the phone itself is carrying. Already fetched for
      // the estimate; recorded rather than discarded.
      if (storageInfo) {
        syncTimeline.setContext({
          deviceUsedBytes: storageInfo.usedSpace,
          deviceFreeBytes: storageInfo.availableSpace,
          deviceCapacityBytes: storageInfo.totalCapacity,
        });
      }

      // BACKLOG-2925 (second pass): ONE resolution, ONE mark, ONE decision. This used
      // to be `if (storageInfo) { ...estimate, mark, guard... } else { ...different
      // mark, a flat 10 GB floor, proceed anyway... }` — two branches, two ideas of
      // what an unreadable device means, and neither able to refuse. The estimate is
      // now resolved first and the branch below is on WHETHER IT IS KNOWN, not on
      // which query happened to answer.
      const estimate = resolveBackupSizeEstimate(priorBackup, storageInfo);

      // BACKLOG-2898/2896: the estimate BRANCH, on one greppable line. Which
      // branch ran is what says whether a previous backup was reused — the
      // question 2896 could not answer because both `log.info` lines below
      // had rotated out of main.log AND main.old.log before anyone looked.
      //
      // BACKLOG-2917: `source` has FIVE values because the underlying question has
      // five answers. The instrument built to settle "did incremental run?"
      // previously printed the reassuring answer in the one case where the true
      // answer would be alarming.
      //
      // BACKLOG-2925 (second pass): emitted BEFORE the refusal below, deliberately. A
      // refusal that emits no mark is the 2917 invisible-branch defect reborn — the
      // runs that most need counting would be the ones missing from the aggregate,
      // and their absence would read as "this never happens".
      syncTimeline.mark("backup-estimate", {
        source: estimate.source,
        // `bytes` is present only when there ARE bytes. Recording `bytes=0` for an
        // unknown estimate is the exact lie BACKLOG-2917 removed from `annotate`.
        ...(estimate.kind === "known"
          ? { bytes: estimate.bytes }
          : { estimateUnknownReason: estimate.reason, priorBackup: priorBackup.kind }),
        reusedPreviousBackup: estimate.kind === "known" && priorBackup.kind === "measured",
        snapshotState: snapshotStateForMark(backupStatus),
        // BACKLOG-2925: recorded, never used. The partial's size is real and worth
        // knowing when reading a timeline; it is not a number anything may size a
        // disk guard against.
        ...(priorBackup.kind === "partial" ? { ignoredPartialBytes: priorBackup.bytes } : {}),
        ...(priorBackup.kind === "unknown" ? { priorBackupUnknownReason: priorBackup.reason } : {}),
      });

      if (estimate.kind === "unknown") {
        // BACKLOG-2925 (second pass): REFUSE. The founder's run is the argument —
        // "Disk space check passed: 15 GB available" was printed for a backup that
        // had measured 58.8 GB, because the estimate was 0 and 0 clears every bar.
        //
        // WHY REFUSE RATHER THAN WARN. Warning and proceeding is precisely what
        // BACKLOG-2899 did ("Proceeding anyway"), and it has now failed the founder
        // three times in three different costumes. The cost of a wrong refusal is one
        // sync the user retries; the cost of a wrong pass is a 20-25 minute transfer
        // that fills the boot volume the app's own database lives on, and then aborts.
        // For an audit product those are not symmetric.
        //
        // The message names the remedy rather than a diagnosis, because the CAUSE of
        // the zeros is not established (see the item). If the leading candidate is
        // right — the device was locked when the query ran; it exited 0, answered
        // nothing, and the backup asked for a passcode five seconds later — then
        // unlocking and retrying clears it, and this refusal is self-curing rather
        // than a wall.
        //
        // BACKLOG-4124: when the size is unknown BECAUSE the phone never answered the
        // query, say that and record it as DEVICE_NO_ANSWER. Every other unknown keeps
        // the BACKUP_SIZE_UNKNOWN message, now with a recorded reason. A measured prior
        // backup never reaches this branch, so no run that proceeded before is refused.
        const deviceNoAnswer =
          storageQueryNoAnswer && estimate.source === "device-storage-unavailable";
        const reasonCode = deviceNoAnswer ? "DEVICE_NO_ANSWER" : "BACKUP_SIZE_UNKNOWN";
        const userError = deviceNoAnswer
          ? formatDeviceNoAnswerError()
          : formatUnknownBackupSizeError();
        log.warn(
          "[DeviceSyncOrchestrator] Sync refused: backup size could not be determined",
          {
            estimateSource: estimate.source,
            reason: estimate.reason,
            priorBackup: priorBackup.kind,
            storageInfoPresent: storageInfo !== null,
            reasonCode,
          },
        );
        Sentry.captureMessage("Sync refused: backup size unknown", {
          level: "warning",
          tags: {
            service: "sync-orchestrator",
            failure_reason: "backup_size_unknown",
            estimate_source: estimate.source,
            reason_code: reasonCode,
          },
          extra: {
            reason: estimate.reason,
            priorBackup: priorBackup.kind,
            storageInfoPresent: storageInfo !== null,
          },
        });
        syncTimeline.setContext({
          endedBy: deviceNoAnswer ? "device-no-answer" : "size-unknown",
          reasonCode,
        });
        this.isRunning = false;
        this.emit("error", { message: userError.description, userError });
        return this.errorResult(userError.description);
      }

      // From here the estimate is KNOWN. `estimate.bytes` did not exist a line ago.
      this.estimatedBackupSize = estimate.bytes;
      if (estimate.source === "existing-backup") {
        log.info(`[DeviceSyncOrchestrator] Using existing backup size for estimate: ${Math.round(this.estimatedBackupSize / 1024 / 1024 / 1024)} GB`);
      } else {
        log.info(`[DeviceSyncOrchestrator] Estimated backup size from storage: ${Math.round(this.estimatedBackupSize / 1024 / 1024)} MB (used space: ${Math.round((storageInfo?.usedSpace ?? 0) / 1024 / 1024 / 1024)} GB)`);
      }

      this.emitProgress({
        phase: "backup",
        phaseProgress: 0,
        overallProgress: 0,
        message: "Checking available disk space...",
        estimatedTotalBytes: this.estimatedBackupSize,
      });

      // Check if computer has enough disk space
      // For existing backups (accurate size), use 1.1x since the old backup is already on disk
      // For estimates (first-time), use 1.5x to account for estimation variance
      //
      // BACKLOG-2917: an UNKNOWN basis takes the 1.5x branch, not the 1.1x one.
      // 1.1x is justified by "the number is a prior backup's measured size on
      // disk"; when that has not been established, the justification is absent and
      // the estimate is the device-storage figure that 1.5x was sized for. The
      // multiplier matches the first-sync case, but the BRANCH is distinct and the
      // mark above records which one ran — uncertainty is never recorded as a
      // first sync.
      const headroom = estimate.source === "existing-backup" ? 1.1 : 1.5;
      const requiredSpace = this.estimatedBackupSize * headroom;
      const diskSpaceCheck = await this.checkAvailableDiskSpace(requiredSpace);
      if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "estimate-disk-check");

      if (!diskSpaceCheck.hasEnoughSpace) {
        // THE RESIDUAL, NAMED. A KNOWN estimate that does not fit still only warns and
        // proceeds. That is BACKLOG-2899's deliberate decision — the first-sync
        // estimate is `0.25 x used space`, a figure BACKLOG-2896 has not validated and
        // BACKLOG-2910 removed the stated basis for, so refusing on it would block
        // real syncs on a number nobody can defend. Turning this into a refusal is
        // BACKLOG-2918 and needs the founder's ruling, not an engineer's.
        //
        // BACKLOG-2925 changes NOTHING here on purpose: this branch is reached only
        // when a size IS known, which is the case this item is not about. Pinned by
        // test so the distinction cannot rot into "the guard refuses sometimes".
        const requiredGB = (requiredSpace / 1024 / 1024 / 1024).toFixed(1);
        const availableGB = (diskSpaceCheck.availableSpace / 1024 / 1024 / 1024).toFixed(1);
        log.warn(`[DeviceSyncOrchestrator] Low disk space warning: ~${requiredGB} GB recommended, ${availableGB} GB available. Proceeding anyway.`);
        this.emitProgress({
          phase: "backup",
          phaseProgress: 0,
          overallProgress: 0,
          message: `Low disk space (${availableGB} GB free). Backup may fail — consider freeing up space.`,
        });
        // Brief pause so user can see the warning
        await raceCancel(preflightSignal, new Promise(resolve => setTimeout(resolve, 3000)));
      } else {
        log.info(`[DeviceSyncOrchestrator] Disk space check passed: ${Math.round(diskSpaceCheck.availableSpace / 1024 / 1024 / 1024)} GB available`);
      }

      this.emitProgress({
        phase: "backup",
        phaseProgress: 0,
        overallProgress: 0,
        message: "Estimating backup size...",
        estimatedTotalBytes: this.estimatedBackupSize,
      });

      // BACKLOG-3817: a parse copy left by a crash or a killed quit holds plaintext. No
      // other sync can be running here (isRunning), so every copy is stale.
      await this.sweepParseCopies();
      if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "parse-copy-sweep");

      // BACKLOG-3881: Keepr does not read Apple-encrypted backups. A phone whose owner has
      // "Encrypt local backup" on stops here, before the at-rest pause is requested and
      // before anything is transferred. No password is asked for or used. "off" and
      // "unknown" go on; a backup that still lands encrypted stops after the transfer.
      // BACKLOG-3996: Cancel reaches this query (signal) and ends the wait at once
      // (raceCancel); before this it was a plain await that Cancel could not end.
      const phoneEncryptionOrCancel = await raceCancel(
        preflightSignal,
        this.readPhoneBackupEncryption(options.udid, preflightSignal),
      );
      if (phoneEncryptionOrCancel === PREFLIGHT_CANCELLED || preflightSignal.aborted) {
        return this.endCancelledPreflight(preflightSignal, "encryption-check");
      }
      if (phoneEncryptionOrCancel === "timed-out") {
        return this.failForToolTimeout("encryption-check");
      }
      const phoneEncryption = phoneEncryptionOrCancel;
      if (phoneEncryption === "on") {
        log.info("[DeviceSyncOrchestrator] Backup encryption is on for this iPhone; not syncing");
        return this.stopForAppleEncryptedBackup();
      }

      // BACKLOG-3816 S4-C: unseal the kept chain for idevicebackup2 (strategy C-FULL /
      // C-DELTA). Refused BEFORE anything is spawned when the data key is unavailable,
      // the backup is being secured (launch migration or the seal after the previous
      // sync), there is no room, or a sealed file will not open.
      if (!inMockMode()) {
        try {
          atRestSession = await this.atRest().beginSync(options.udid, {
            onProgress: (p) => this.emitAtRestProgress(p),
            signal: preflightSignal,
          });
        } catch (error) {
          if (!(error instanceof BackupAtRestRefusal)) throw error;
          if (error.reason === "cancelled") {
            // Cancelled while a background seal was pausing for it: a cancel, not a failure.
            this.isRunning = false;
            return this.errorResult("Sync cancelled by user");
          }
          return this.refuseForAtRest(error.message, error.reason, error.problem);
        }
        if (atRestSession.kind === "first" && atRestSession.quarantined) {
          this.reportQuarantinedBackup(atRestSession.quarantined);
        }
      }

      // Step 1: Create backup
      this.setPhase("backup");

      // BACKLOG-2899: re-measure free space WHILE the transfer runs.
      let backupResult: BackupResult;
      // BACKLOG-3598 (SR R1): see `backupInFlight`. Held until the backup has settled
      // and any cleanup of its unfinished folder is done.
      const backupInFlightToken: BackupInFlight = {
        udid: options.udid,
        disconnected: false,
        confirming: false,
      };
      this.backupInFlight = backupInFlightToken;
      try {
        this.startDiskSpaceMonitor();
        try {
          const backupOptions = {
            udid: options.udid,
            forceFullBackup: options.forceFullBackup,
            deferSizeMeasurement: true,
          };
          backupResult = await this.backupService.startBackup(backupOptions);
          // BACKLOG-3814: a backup tool held at start (security scan on its first run
          // after an update) and then refused by the phone's backup service gets ONE
          // more try, after a wait, in this same frame: the at-rest session opened above
          // and `backupInFlightToken` both carry over, so nothing is unsealed twice and
          // Try Again stays refused while it runs. Never a second retry.
          heldToolStart = backupResult.toolStart?.delayed === true;
          if (
            this.toolHoldRetryEnabled &&
            shouldRetryAfterToolStartHold(backupResult) &&
            (await this.waitBeforeToolHoldRetry(options.udid, preflightSignal, backupInFlightToken))
          ) {
            log.info("[DeviceSyncOrchestrator] Retrying the backup once after a held tool start", {
              delayMs: backupResult.toolStart?.delayMs,
              delayed: heldToolStart,
              firstRunThisVersion: backupResult.toolStart?.firstRunThisVersion,
            });
            backupResult = await this.backupService.startBackup(backupOptions);
            heldToolStart = heldToolStart || backupResult.toolStart?.delayed === true;
            log.info("[DeviceSyncOrchestrator] Backup retry after a held tool start finished", {
              success: backupResult.success,
              errorCode: backupResult.errorCode ?? null,
            });
          }
          if (
            this.toolHoldRetryEnabled &&
            heldToolStart &&
            !backupResult.success &&
            backupResult.errorCode === "SERVICE_UNAVAILABLE"
          ) {
            backupResult = { ...backupResult, error: TOOL_START_HOLD_FAILED_MESSAGE };
          }
          // BACKLOG-3814: a THROW from startBackup is not counted towards G3 any more. It
          // happens before the tool runs (a second backup, the backup folder) or after it
          // finished (reading the unsealed root plists) — never the tool failing on a
          // sealed file (see DELTA_PLAUSIBLE_TOOL_FAILURE_CODES).
        } finally {
          this.stopDiskSpaceMonitor();
        }

        // BACKLOG-2899: the monitor cancelled the backup to protect the volume.
        //
        // BACKLOG-3598: an unfinished FIRST backup is removed here (it has no index,
        // so the next sync could not reuse it anyway, and on a full disk it is the
        // space the user needs back). A usable earlier backup is kept.
        if (this.diskSpaceAborted) {
          const cleanup = await this.removeUnfinishedBackup(
            options.udid,
            mayRemoveUnfinishedBackup,
          );
          const freeGB = (this.diskSpaceAtAbort / 1024 / 1024 / 1024).toFixed(1);
          const reserveGB = (SYNC_DISK_RESERVE_BYTES / 1024 / 1024 / 1024).toFixed(1);
          const message =
            `Sync stopped to protect your computer: free disk space fell to ${freeGB} GB ` +
            `(below the ${reserveGB} GB this sync keeps in reserve) while the iPhone backup was running. ` +
            diskGuardCleanupSentence(cleanup);
          log.warn("[DeviceSyncOrchestrator] Sync aborted mid-transfer: disk space", {
            availableBytes: this.diskSpaceAtAbort,
            reserveBytes: SYNC_DISK_RESERVE_BYTES,
            estimatedBackupSize: this.estimatedBackupSize,
          });
          Sentry.captureMessage("Sync aborted mid-transfer to protect disk space", {
            level: "error",
            tags: { service: "sync-orchestrator", failure_reason: "disk_space" },
            extra: {
              availableBytes: this.diskSpaceAtAbort,
              reserveBytes: SYNC_DISK_RESERVE_BYTES,
              estimatedBackupSize: this.estimatedBackupSize,
            },
          });
          // BACKLOG-3440: the app stopped this run to protect the volume. That is neither
          // a user act nor a device fault, and the row can now say which it was.
          //
          // `endedBy` only, deliberately no `reasonCode`. `reason_code` carries the
          // `BackupErrorCode` union and nothing else; inventing a fourteenth value here
          // would be the same mistake BACKLOG-2953 found — a string outside the union,
          // hidden from `tsc` — and `ended_by=host-guard` already identifies this
          // completely.
          syncTimeline.setContext({ endedBy: "host-guard" });
          this.isRunning = false;
          this.setPhase("error");
          this.emit("error", { message });
          return this.errorResult(message);
        }

        // BACKLOG-3598: the phone being backed up was unplugged, and
        // `abortBackupOnDisconnect` stopped the backup process. Before this exit, a
        // disconnect left idevicebackup2 running and this frame waiting on it until the
        // 30-minute watchdog, with every Try Again refused. Same shape as the disk-guard
        // exit above: clean up, record why, end the run once. It returns BEFORE the
        // `!success` block so that block's `endedBy` (device-error / watchdog) does not
        // overwrite this one. SR B1: `abortBackupOnDisconnect` only acts while the
        // process is alive; a backup that still came back complete is never discarded.
        if (
          backupInFlightToken.disconnected &&
          !(backupResult.success && backupResult.backupPath)
        ) {
          await this.removeUnfinishedBackup(options.udid, mayRemoveUnfinishedBackup);
          syncTimeline.setContext({ endedBy: "device-disconnect" });
          this.isRunning = false;
          this.setPhase("error");
          this.emit("error", { message: BACKUP_DEVICE_DISCONNECTED_MESSAGE });
          return this.errorResult(BACKUP_DEVICE_DISCONNECTED_MESSAGE, "CONNECTION_LOST");
        }

        // BACKLOG-3816: the finished backup's size is measured while the sync goes on
        // (parse copy, seal, parse, store) instead of before it. Its figure reaches this
        // run's row and the backup phase when the walk ends, if the run is still open.
        const deferredSize = this.backupService.takeDeferredSizeMeasurement?.(options.udid) ?? null;
        if (deferredSize) {
          deferredSizePending = true;
          // C-DELTA (Keepr-sealed chain): the seal right after the parse copy lists every
          // file; its total is the size, so no separate walk runs. Every other case (C-FULL
          // — its seal waits for persistence —, an Apple-encrypted or first backup) walks now.
          if (atRestSession?.kind === "keepr" && atRestSession.strategy === "delta" && !backupResult.isEncrypted) {
            this.measurePendingBackupSize();
            this.pendingBackupSize = deferredSize;
          } else {
            deferredSize.measure();
          }
          const backupPhase = this.backupTimelinePhase;
          void deferredSize.reading.then((reading) => {
            if (timelineRunId === null || syncTimeline.currentRunId?.() !== timelineRunId) return;
            syncTimeline.setContext(
              reading.measured ? { backupBytes: reading.bytes } : { backupBytesUnmeasured: true },
            );
            syncTimeline.annotate(
              backupPhase,
              reading.measured ? { bytes: reading.bytes } : { bytesUnmeasured: true },
            );
          });
        }

        if (this.abortController?.signal.aborted) {
          // BACKLOG-3598: a cancelled first sync leaves nothing behind.
          await this.removeUnfinishedBackup(options.udid, mayRemoveUnfinishedBackup);
          this.isRunning = false;
          return this.errorResult("Sync cancelled by user");
        }

        // BACKLOG-2914 (FIX 4): recorded BEFORE the failure return, so a FAILED run
        // carries the same dimensions as a successful one. A failure row missing the
        // incremental flag cannot be compared with the success rows it is a fraction of,
        // and BACKLOG-2952 reads both halves of that fraction from this one row.
        //
        // `backupModeSource=device-reported` means idevicebackup2 printed "Full backup
        // mode." or "Incremental backup mode." and that is what the flag says.
        // `inferred` means it never printed one and the flag is the old derivation from
        // whether a directory existed — the derivation that reported `incremental=true`
        // for a 61.2 GB, 52-minute transfer on 2026-08-28. Two facts of very different
        // quality, and an aggregate that cannot separate them is worth less than one that
        // can.
        syncTimeline.setContext({
          incremental: backupResult.isIncremental,
          backupModeSource:
            backupResult.deviceReportedBackupMode === null ||
            backupResult.deviceReportedBackupMode === undefined
              ? "inferred"
              : "device-reported",
          wasEncrypted: !!backupResult.isEncrypted,
          // BACKLOG-3816: a deferred walk sets the size itself when it ends.
          ...(deferredSize
            ? {}
            : backupResult.backupSize === null
              ? { backupBytesUnmeasured: true }
              : { backupBytes: backupResult.backupSize }),
        });

        backupToolOk = backupResult.success && !!backupResult.backupPath;
        if (!backupResult.success || !backupResult.backupPath) {
          const error = backupResult.error || "Backup failed";

          // BACKLOG-3881: the backup is Apple-encrypted (the phone's setting read "unknown"
          // before the transfer, or backupService found it on). Keepr has no password to
          // give and never asks for one: the run stops with the turn-it-off message.
          const appleEncrypted =
            backupResult.errorCode === "PASSWORD_REQUIRED" || backupResult.errorCode === "INCORRECT_PASSWORD";

          // BACKLOG-3440: STOP DISCARDING THE CAUSE THAT WAS ALREADY ESTABLISHED.
          //
          // Since BACKLOG-2913 the backup path has parsed the device's own account of a
          // failure — `MBErrorDomain/208` becomes `errorCode: "DEVICE_LOCKED"`, a broken
          // usbmuxd pipe becomes `CONNECTION_LOST`, the 30-minute no-progress watchdog
          // becomes `BACKUP_TIMEOUT` — and kept the numeric MBErrorDomain code beside it.
          // Both were sitting on `backupResult` and neither reached the row: only
          // `backupResult.error`, the sentence written for the user, was forwarded. So
          // "her phone was locked" was observable at the moment it happened and then
          // thrown away, and the founder had to ask the user instead.
          //
          // Nothing is classified here. The values are copied.
          // BACKLOG-3598: the app quit killed this backup. That is not a device fault
          // (BACKLOG-3440 separated the two), so the row says `app-quit` and carries no
          // reasonCode; the unfinished folder is left to the next sync's sweep.
          if (this.stoppedForQuit) {
            syncTimeline.setContext({ endedBy: "app-quit" });
            this.isRunning = false;
            return this.errorResult(error);
          }
          // The backup tool itself failed (the abort, quit, disconnect and disk-guard exits
          // all returned above). Whether the next sync unseals everything is decided at seal time.
          // BACKLOG-3814: only a failure that could come from the kept files counts
          // (see DELTA_PLAUSIBLE_TOOL_FAILURE_CODES); a held start's service-unavailable
          // failure never does.
          if (
            mayBeDeltaToolFailure(backupResult.errorCode) &&
            !/disk space|no space|ENOSPC|not enough space/i.test(error)
          ) {
            forceFullNext = FORCE_FULL_REASON_DELTA_TOOL_FAILED;
          }
          syncTimeline.setContext({
            ...(backupResult.errorCode ? { reasonCode: backupResult.errorCode } : {}),
            // `null` means "the device did not say", never "no error". Absent stays
            // absent rather than becoming a zero code — the same rule the rest of this
            // sync path already follows for an unmeasured backup size.
            ...(typeof backupResult.failureCause?.deviceErrorCode === "number"
              ? { deviceErrorCode: backupResult.failureCause.deviceErrorCode }
              : {}),
            // The watchdog killing an unresponsive process and the device reporting a
            // fault are different events with different fixes; they were the same row.
            endedBy:
              backupResult.errorCode === "BACKUP_TIMEOUT"
                ? "watchdog"
                : backupResult.errorCode === "TOOL_BLOCKED"
                  ? "tool-blocked"
                  : backupResult.errorCode === "IPHONE_TOOL_TIMEOUT"
                    ? "tool-timeout"
                  : isEncryptionReasonCode(backupResult.errorCode)
                    ? "backup-encryption"
                    : "device-error",
          });

          // BACKLOG-3598: a failed first sync (device error, disconnect, watchdog,
          // disk full) leaves nothing behind. A usable earlier backup is kept.
          await this.removeUnfinishedBackup(options.udid, mayRemoveUnfinishedBackup);

          // BACKLOG-2950: decided on the classified code, not on the words of the
          // user-facing sentence, so rewording the copy cannot silence this event.
          const isDiskSpaceError = backupResult.errorCode === "INSUFFICIENT_SPACE";
          if (isDiskSpaceError) {
            const deviceErrorCode = backupResult.failureCause?.deviceErrorCode;
            Sentry.captureMessage("Backup failed due to insufficient disk space", {
              level: "error",
              tags: {
                service: "sync-orchestrator",
                failure_reason: "disk_space",
                ...(typeof deviceErrorCode === "number"
                  ? { device_error_code: String(deviceErrorCode) }
                  : {}),
              },
              extra: {
                estimatedBackupSize: this.estimatedBackupSize,
                error,
              },
            });
          }
          this.isRunning = false;
          if (appleEncrypted) {
            return this.stopForAppleEncryptedBackup();
          }
          // BACKLOG-3953: the steps reach the sync screen through the structured error.
          if (backupResult.errorCode === "TOOL_BLOCKED") {
            const userError = formatToolBlockedError(keeprInstallFolder());
            this.emit("error", { message: userError.description, userError });
          }
          // BACKLOG-3996: startBackup's own encryption check timed out.
          if (backupResult.errorCode === "IPHONE_TOOL_TIMEOUT") {
            const userError = formatIphoneToolTimeoutError(keeprInstallFolder());
            this.emit("error", { message: userError.description, userError });
          }
          // BACKLOG-4002: the watchdog stopped a backup that made no progress. Its own
          // message, never the IPHONE_TOOL_TIMEOUT one (BACKLOG-3996 SR R7).
          if (backupResult.errorCode === "BACKUP_TIMEOUT") {
            const userError = formatBackupWatchdogError({
              toolSuspendedAtTimeout: backupResult.toolSuspendedAtTimeout === true,
              keeprFolder: process.platform === "win32" ? keeprInstallFolder() : null,
              platform: process.platform,
            });
            this.emit("error", { message: userError.description, userError });
          }
          return this.errorResult(error, backupResult.errorCode);
        }
      } finally {
        if (this.backupInFlight === backupInFlightToken) {
          this.backupInFlight = null;
        }
      }

      // BACKLOG-2898/2894: what the backup phase produced. `incremental` is
      // the fact BACKLOG-2896 could not settle — the lines that would have
      // answered it had already rotated out of the founder's log.
      //
      // BACKLOG-2917: `bytes` is omitted rather than zeroed when the size could not
      // be measured. This is the same instrument, one function away from the defect
      // 2917 describes: a backup that COMPLETED and then failed its size walk used to
      // be annotated `bytes: 0`, which reads in the timeline — and in the aggregate
      // BACKLOG-2894 will build — as a run that transferred nothing.
      syncTimeline.annotate(this.backupTimelinePhase, {
        // BACKLOG-3816: a deferred walk annotates the size when it ends.
        ...(deferredSizePending
          ? {}
          : backupResult.backupSize === null
            ? { bytesUnmeasured: true }
            : { bytes: backupResult.backupSize }),
        incremental: backupResult.isIncremental,
        encrypted: !!backupResult.isEncrypted,
      });


      let backupPath = backupResult.backupPath;

      // BACKLOG-3881: a backup that came back Apple-encrypted is never decrypted. Keepr has
      // no password for it and does not ask for one.
      if (backupResult.isEncrypted) {
        return this.stopForAppleEncryptedBackup();
      }

      // BACKLOG-2909: the phone is no longer needed from here. Tell the renderer now — it
      // judges an unplug from the last phase it was sent, and the C-DELTA parse copy below
      // (every attachment decrypted) can take minutes before the first parsing tick.
      this.emitProgress({
        phase: "parsing-contacts",
        phaseProgress: 0,
        overallProgress: this.calculateOverallProgress("parsing-contacts", 0),
        message: "Reading contacts...",
      });

      // BACKLOG-3816 S4-C, C-DELTA: unchanged files are still sealed, so the parsers and
      // the attachment copier read a parse copy (decrypted to userData/at-rest-tmp) -
      // removed after persistence / on failure / at launch, like the 3817 copy.
      if (atRestSession?.kind === "keepr" && atRestSession.strategy === "delta" && !backupResult.isEncrypted) {
        const copyDir = this.decryptionService.newParseCopyDir();
        try {
          await this.atRest().buildParseCopy(options.udid, copyDir);
        } catch (error) {
          await this.discardParseCopy(copyDir);
          throw error;
        }
        backupPath = copyDir;
        parseCopyPath = copyDir;
        // BACKLOG-3816: from here on this sync reads only the parse copy, never the chain.
        // So the chain is sealed NOW, in the background (worker threads), while contacts
        // and messages are parsed and stored — not after persistence. What the phone
        // just wrote and the unsealed index files are sealed first (newest first).
        // `cleanEnd`: the backup tool finished and its output is read, so this is a normal
        // end — a chain proven sealed before the sync seals only this sync's delta and
        // skips the verification walk (founder decision 2026-10-10). The finally below
        // (unplug, cancel, error) never passes it.
        this.lastAtRestSeal = this.finishSyncWithSize(atRestSession, { toolOk: true, cleanEnd: true });
        atRestSealStarted = true;
      }

      // Step 3: Parse contacts
      this.setPhase("parsing-contacts");
      this.emitProgress({
        phase: "parsing-contacts",
        phaseProgress: 0,
        overallProgress: this.calculateOverallProgress("parsing-contacts", 0),
        message: "Reading contacts...",
      });

      await this.contactsParser.open(backupPath);
      const contacts = this.contactsParser.getAllContacts();

      this.emitProgress({
        phase: "parsing-contacts",
        phaseProgress: 100,
        overallProgress: this.calculateOverallProgress("parsing-contacts", 100),
        message: `Found ${contacts.length} contacts`,
      });

      // BACKLOG-2898/2894: what this phase produced.
      syncTimeline.annotate("parsing-contacts", { contacts: contacts.length });

      if (this.abortController?.signal.aborted) {
        this.isRunning = false;
        this.contactsParser.close();
        await this.discardParseCopy(parseCopyPath);
        return this.errorResult("Sync cancelled by user");
      }

      // Step 4: Parse messages (using async methods to prevent UI blocking)
      this.setPhase("parsing-messages");
      this.emitProgress({
        phase: "parsing-messages",
        phaseProgress: 0,
        overallProgress: this.calculateOverallProgress("parsing-messages", 0),
        message: "Reading messages...",
      });

      this.messagesParser.open(backupPath);

      // Use async method with progress callback
      const conversations = await this.messagesParser.getConversationsAsync(
        (current, total) => {
          const progress = (current / total) * 50; // First 50% is getting conversation list
          this.emitProgress({
            phase: "parsing-messages",
            phaseProgress: progress,
            overallProgress: this.calculateOverallProgress(
              "parsing-messages",
              progress,
            ),
            message: `Scanning chats: ${current}/${total}`,
          });
        },
      );

      // Load messages for each conversation using async method.
      // BACKLOG-3892 S1: with a floor plan, a chat older than its floor is not read
      // at all and the rest are read down to their floor only.
      const floorPlan = options.floorPlan;
      const floorReport: ParseFloorReport | undefined = floorPlan
        ? {
            floorSource: floorSourceOf(floorPlan),
            settingsFloorMs: floorPlan.settingsFloorMs,
            chatsSkippedOld: 0,
            chatsWidened: 0,
            messagesBelowFloor: 0,
          }
        : undefined;
      const skippedChats = new Set<number>();
      // BACKLOG-3892 S2 (SR C2): the floor each chat was actually read to.
      const appliedChatFloors: Array<readonly [number, number | null]> = [];
      let loadedCount = 0;
      for (const conv of conversations) {
        if (this.abortController?.signal.aborted) {
          break;
        }

        if (floorPlan && floorReport) {
          if ((await readChatWithFloor(this.messagesParser, floorPlan, conv, floorReport)) === "skipped") {
            skippedChats.add(conv.chatId);
          }
          appliedChatFloors.push([conv.chatId, conv.appliedFloorMs ?? null]);
        } else {
          conv.messages = await this.messagesParser.getMessagesAsync(conv.chatId);
        }
        loadedCount++;

        // Report progress every 10 conversations (second 50%)
        if (loadedCount % 10 === 0 || loadedCount === conversations.length) {
          const progress = 50 + (loadedCount / conversations.length) * 50;
          this.emitProgress({
            phase: "parsing-messages",
            phaseProgress: progress,
            overallProgress: this.calculateOverallProgress(
              "parsing-messages",
              progress,
            ),
            message: `Loading conversations: ${loadedCount}/${conversations.length}`,
          });
        }
      }

      // BACKLOG-3892 W3b: how far back this phone's texts go (a new phone's coverage
      // never starts before it). A failed read is unknown (null): no cap.
      let oldestTextMs: number | null = null;
      try {
        oldestTextMs = this.messagesParser.getOldestMessageDateMs();
      } catch {
        oldestTextMs = null;
      }

      if (this.abortController?.signal.aborted) {
        this.isRunning = false;
        this.messagesParser.close();
        this.contactsParser.close();
        await this.discardParseCopy(parseCopyPath);
        return this.errorResult("Sync cancelled by user");
      }

      // BACKLOG-3892 S1: a chat not read (older than its floor) is not a conversation of this run.
      if (skippedChats.size > 0) {
        for (let i = conversations.length - 1; i >= 0; i--) {
          if (skippedChats.has(conversations[i].chatId)) conversations.splice(i, 1);
        }
      }
      // BACKLOG-3892 S1 (D5): reads that failed; `?? 0` because test doubles of the parser omit it.
      const chatReadFailures = this.messagesParser.readFailures ?? 0;

      // BACKLOG-2898/2894: what the parsing phase produced.
      syncTimeline.annotate("parsing-messages", {
        conversations: conversations.length,
        messages: conversations.reduce((sum, c) => sum + c.messages.length, 0),
        chatReadFailures,
        ...(floorReport
          ? {
              chatsSkippedOld: floorReport.chatsSkippedOld,
              chatsWidened: floorReport.chatsWidened,
              messagesBelowFloor: floorReport.messagesBelowFloor,
            }
          : {}),
      });
      // Phase counts are numeric; the floor's source is run context (a label, no content).
      syncTimeline.setContext({ floorSource: floorReport?.floorSource ?? "none" });

      // Step 5: Resolve contact names
      this.setPhase("resolving");
      this.emitProgress({
        phase: "resolving",
        phaseProgress: 0,
        overallProgress: this.calculateOverallProgress("resolving", 0),
        message: "Resolving contact names...",
      });

      const resolvedConversations = this.resolveContactNames(
        conversations,
        contacts,
      );

      // Step 6: Close parsers (but don't cleanup backup yet - needed for attachments)
      this.setPhase("cleanup");
      this.emitProgress({
        phase: "cleanup",
        phaseProgress: 0,
        overallProgress: this.calculateOverallProgress("cleanup", 0),
        message: "Finalizing...",
      });

      this.messagesParser.close();
      this.contactsParser.close();

      // SPRINT-068: Don't cleanup decrypted files here - needed for attachment extraction
      // Cleanup will be triggered by sync-handlers after persistence is complete
      const needsCleanup = parseCopyPath !== null;

      // Calculate all messages from conversations
      const allMessages = resolvedConversations.flatMap((c) => c.messages);

      const duration = Date.now() - this.startTime;
      this.isRunning = false;
      this.setPhase("complete");

      // BACKLOG-2914 (FIX 4): the counts this run produced, on the outcome row.
      // Grepping the founder's whole 2026-08-28 session for "Sync completed" / a total
      // returned NOTHING — the phases ended and the run simply stopped. The row that
      // says a sync SUCCEEDED is the denominator every consumer of this data needs.
      syncTimeline.setContext({
        conversationsExtracted: resolvedConversations.length,
        messagesExtracted: allMessages.length,
        contactsExtracted: contacts.length,
        extractionMs: duration,
      });

      log.info("[DeviceSyncOrchestrator] Sync complete", {
        conversations: resolvedConversations.length,
        messages: allMessages.length,
        contacts: contacts.length,
        duration,
        backupPath,
        needsCleanup,
      });

      const result: SyncResult = {
        success: true,
        messages: allMessages,
        contacts,
        conversations: resolvedConversations,
        error: null,
        duration,
        backupPath,  // SPRINT-068: Pass for attachment extraction
        needsCleanup, // SPRINT-068: Caller should cleanup after persistence
        sessionId,   // TASK-2110: For ACID rollback on cancel
        chatReadFailures, // BACKLOG-3892 S1 (D5)
        ...(floorReport ? { parseFloors: floorReport } : {}),
        // BACKLOG-3892 S2: what persistence records iPhone coverage from.
        coverageRun: {
          udid: options.udid,
          startedAtMs: this.startTime,
          ...(floorPlan ? { floorPlan } : {}),
          chatFloors: appliedChatFloors,
          oldestTextMs,
        },
      };

      // BACKLOG-3816 S4-C: persistence still reads this chain; it is sealed when
      // persistence ends (syncHandlers -> completeBackupAtRest). With no listener there
      // is no persistence, so the finally below seals now.
      if (atRestSession && !atRestSealStarted && this.listenerCount("complete") > 0) {
        this.pendingAtRestSession = atRestSession;
        atRestHandedOff = true;
      }

      // BACKLOG-3816: with no listener nothing persists and nothing will call
      // cleanupBackup, so the plaintext parse copy would wait for the next sweep.
      const nobodyCleansUp = needsCleanup && this.listenerCount("complete") === 0;
      this.emit("complete", result);
      if (nobodyCleansUp) await this.discardParseCopy(parseCopyPath);
      return result;
    } catch (error) {
      const errorMessage =
        error instanceof Error ? error.message : String(error);
      log.error("[DeviceSyncOrchestrator] Sync failed", { error: errorMessage });
      // BACKLOG-3892 E: a C-DELTA parse copy refused by the at-rest layer (the messages or
      // contacts database could not be opened) is recorded like every other at-rest refusal.
      if (error instanceof BackupAtRestRefusal) {
        syncTimeline.setContext({
          endedBy: "backup-at-rest",
          reasonCode: error.problem === "damaged" ? BACKUP_DAMAGED_REASON : error.reason,
        });
        const sentryReason = backupProblemForRefusal(error.reason, error.problem);
        if (sentryReason) reportBackupProblem(sentryReason);
      }
      Sentry.captureException(error, {
        tags: { service: "sync-orchestrator", operation: "sync" },
      });

      // Cleanup on error
      try {
        this.messagesParser.close();
        this.contactsParser.close();
      } catch {
        // Ignore cleanup errors
      }
      await this.discardParseCopy(parseCopyPath);

      this.isRunning = false;
      this.setPhase("error");
      this.emit("error", error);

      return this.errorResult(errorMessage);
    } finally {
      // BACKLOG-2897: nothing held from the backup is sent after the sync has ended.
      this.clearBackupProgressThrottle();
      // BACKLOG-3816 S4-C: EVERY non-success end - error, cancel, disconnect, disk
      // guard, watchdog, password failure - seals the chain. Not awaited: a 67 GB seal
      // must not hold the sync's answer; the per-phone lock refuses a new sync until it
      // ends. A quit (3 s cap) does not seal: the marker stays `syncing` and the next
      // launch seals before any sync.
      if (atRestSession && !atRestHandedOff && !atRestSealStarted) {
        if (this.stoppedForQuit) {
          log.info("[DeviceSyncOrchestrator] App quitting; the kept backup is sealed at next launch");
          // G4: give the phone back, in case the quit does not happen after all.
          this.atRest().releaseForQuit(atRestSession);
        } else {
          this.lastAtRestSeal = this.finishSyncWithSize(atRestSession, { forceFullNext, toolOk: backupToolOk });
        }
      }
      // A size still waiting here gets no listing from this sync (quit, or the seal had
      // already been started without it): walk.
      this.measurePendingBackupSize();
    }
  }

  /** finishSync, handing the seal's listing total to a waiting backup size (one walk, not two). */
  private finishSyncWithSize(
    session: BackupSyncSession,
    opts: { forceFullNext?: string; toolOk?: boolean; cleanEnd?: boolean },
  ): Promise<void> {
    const size = this.pendingBackupSize;
    this.pendingBackupSize = null;
    if (!size) return this.atRest().finishSync(session, undefined, opts);
    // A seal that did not list the chain (paused first, Apple-encrypted) leaves it unsupplied: walk.
    return this.atRest()
      .finishSync(session, undefined, { ...opts, onChainListed: (bytes) => size.supply(bytes) })
      .finally(() => size.measure());
  }

  private measurePendingBackupSize(): void {
    const size = this.pendingBackupSize;
    this.pendingBackupSize = null;
    size?.measure();
  }

  /**
   * BACKLOG-3816 S4-C: seal a successful sync's chain once persistence has ended (ok,
   * cancelled or failed). Called by syncHandlers in a finally. Never throws.
   */
  async completeBackupAtRest(succeeded = false): Promise<void> {
    const session = this.pendingAtRestSession;
    this.pendingAtRestSession = null;
    if (!session) return;
    if (this.stoppedForQuit) {
      // Next launch seals (marker `syncing`). G4: the phone is given back now, in case
      // the quit does not happen after all.
      this.atRest().releaseForQuit(session);
      return;
    }
    this.lastAtRestSeal = this.atRest().finishSync(session, undefined, { succeeded, toolOk: true });
    await this.lastAtRestSeal;
  }

  private atRest(): BackupAtRest {
    return this.backupAtRest ?? getBackupAtRest();
  }

  /** Deletes the oldest quarantined backup. Never throws (a double without the method counts as none). */
  private async deleteOldestQuarantined(): Promise<boolean> {
    try {
      const atRest = this.atRest() as { deleteOldestQuarantined?: () => Promise<boolean> };
      return typeof atRest.deleteOldestQuarantined === "function" ? await atRest.deleteOldestQuarantined() : false;
    } catch {
      return false;
    }
  }

  /**
   * S4-C (founder decision): a quarantined copy is unreadable and must never block the
   * fresh full backup. While a disk guard would refuse, delete the oldest quarantined
   * copy and measure again.
   */
  private async reclaimQuarantineUntil<T extends { hasEnoughSpace: boolean }>(
    check: T,
    measure: () => Promise<T>,
  ): Promise<T> {
    let current = check;
    while (!current.hasEnoughSpace && (await this.deleteOldestQuarantined())) {
      current = await measure();
    }
    return current;
  }

  /** S4-C: a sync refused by the at-rest layer, before anything was spawned. */
  private refuseForAtRest(message: string, reason: string, problem?: UnreadableKind): SyncResult {
    log.warn("[DeviceSyncOrchestrator] Sync refused by the backup at-rest layer", { reason });
    syncTimeline.setContext({ endedBy: "backup-at-rest", reasonCode: problem === "damaged" ? BACKUP_DAMAGED_REASON : reason });
    // BACKLOG-3892 E: one Sentry event per backup problem (not for busy / cancelled).
    const sentryReason = backupProblemForRefusal(reason, problem);
    if (sentryReason) reportBackupProblem(sentryReason);
    this.isRunning = false;
    this.setPhase("error");
    this.emit("error", { message });
    return this.errorResult(message);
  }

  private emitAtRestProgress(p: BackupAtRestProgress): void {
    const { message, percent } = describeBackupAtRestProgress(p);
    this.emitProgress({
      phase: "backup",
      phaseProgress: percent,
      overallProgress: 0,
      message,
    });
  }

  /**
   * BACKLOG-3816 S4-C: forward the seal after a sync and the launch migration — passes
   * no sync is watching — as `progress` ("Securing your iPhone backup… N%"), so they
   * reach the renderer through the existing `sync:progress` channel. Called once by
   * syncHandlers when it wires this orchestrator. Idempotent.
   */
  watchBackupAtRestProgress(): void {
    if (this.atRestProgressWatched) return;
    const atRest = this.atRest();
    if (typeof (atRest as { on?: unknown }).on !== "function") return; // a test double with no events
    this.atRestProgressWatched = true;
    atRest.on("progress", (p: BackupAtRestProgress) => {
      const { message, percent } = describeBackupAtRestProgress(p);
      // Nothing is being sealed (verification-only walk, or this sync's files are sealed
      // and the walk goes on): tell the renderer to hide the line rather than show a number.
      const hidden = (p.phase === "sealing" || p.phase === "migrating") && !p.sealing;
      this.emitProgress({
        phase: "cleanup",
        phaseProgress: percent,
        overallProgress: percent,
        message,
        ...(hidden ? { hidden: true } : {}),
      });
    });
  }

  /**
   * B2: the kept backup could not be read and was moved to quarantine; this sync makes a
   * full backup. Said plainly in the status line, and recorded for the timeline.
   */
  private reportQuarantinedBackup(quarantined: { reasonCode: string; kind: UnreadableKind }): void {
    const { reasonCode, kind } = quarantined;
    log.warn("[DeviceSyncOrchestrator] Kept backup was unreadable; quarantined it and making a full backup", {
      reasonCode,
    });
    // BACKLOG-3892 E: `keptBackupReason` reaches sync_outcomes.source_metrics (admin report).
    syncTimeline.setContext({ keptBackup: "quarantined", keptBackupReasonCode: reasonCode, keptBackupReason: kind });
    reportBackupProblem(kind);
    this.emitProgress({
      phase: "backup",
      phaseProgress: 0,
      overallProgress: 0,
      // A file that fails authentication is damaged; a key this computer does not hold
      // reads "cannot decrypt ... on this computer" (founder wording, 2026-10-12).
      message: kind === "damaged" ? BACKUP_DAMAGED_QUARANTINED_MESSAGE : BACKUP_KEY_MISSING_QUARANTINED_MESSAGE,
    });
  }

  /**
   * BACKLOG-3598: remove leftover unfinished backups at the start of a sync. Never
   * throws — a cleanup problem must not stop the sync it runs in front of.
   */
  private async sweepLeftoverBackups(): Promise<void> {
    try {
      const sweep = await this.backupService.sweepLeftoverBackups(() => {
        // SR R2: a large leftover can take minutes to delete. Say so, rather than
        // sit silently at the start of a sync.
        this.emitProgress({
          phase: "backup",
          phaseProgress: 0,
          overallProgress: 0,
          message: "Clearing an unfinished backup from an earlier sync...",
        });
      });
      if (sweep.removed > 0 || sweep.failures.length > 0) {
        log.info("[DeviceSyncOrchestrator] Leftover backup sweep", {
          removed: sweep.removed,
          bytesFreed: sweep.bytesFreed,
          failures: sweep.failures,
        });
      }
      if (sweep.removed > 0) {
        this.recordLeftoverCleanup({ outcome: "removed", bytes: sweep.bytesFreed });
      }
      for (const errorCode of sweep.failures) {
        this.recordLeftoverCleanup({ outcome: "failed", errorCode });
      }
    } catch (error) {
      log.warn("[DeviceSyncOrchestrator] Leftover backup sweep failed; continuing", {
        error: error instanceof Error ? error.message : String(error),
      });
      Sentry.captureException(error, {
        tags: { service: "sync-orchestrator", operation: "leftoverCleanup" },
      });
    }
  }

  /**
   * BACKLOG-3598: after a failed or cancelled backup, remove its unfinished folder so
   * the sync leaves `Backups/<udid>` as it found it.
   *
   * `mayRemove` is this frame's own start reading (absent, or present but unusable).
   * When it is false nothing is attempted: a usable earlier backup survives a failed
   * incremental (BACKLOG-2911 measured `Manifest.db` unchanged by an interruption), and
   * deleting it would turn every later sync into a full one. When it is true the
   * service still re-reads the folder now that the backup process has exited, and
   * deletes only if `Manifest.db` is missing.
   *
   * Returns what happened, or `null` if nothing was attempted. Never throws: the
   * sync's own error is what the user needs to see.
   */
  private async removeUnfinishedBackup(
    udid: string,
    mayRemove: boolean,
  ): Promise<LeftoverRemoval | null> {
    if (!mayRemove) return null;
    this.removingUnfinishedBackup = true;
    try {
      if ((await this.backupService.classifyBackupFolder(udid)) === "leftover") {
        this.emitProgress({
          phase: "backup",
          phaseProgress: 0,
          overallProgress: 0,
          message: "Removing the unfinished backup to free up disk space...",
        });
      }
      const removal = await this.backupService.removeLeftoverBackup(udid);
      this.recordLeftoverCleanup(removal);
      return removal;
    } catch (error) {
      log.warn("[DeviceSyncOrchestrator] Could not clean up the unfinished backup", {
        error: error instanceof Error ? error.message : String(error),
      });
      Sentry.captureException(error, {
        tags: { service: "sync-orchestrator", operation: "leftoverCleanup" },
      });
      return null;
    } finally {
      this.removingUnfinishedBackup = false;
    }
  }

  /**
   * BACKLOG-3598: put a cleanup on the outcome row. Bytes add up across the start
   * sweep and the post-failure removal of one run; `leftoverCleanup` is `removed`
   * unless any removal in the run failed, in which case the failure (errno code only,
   * never a path) is what the row keeps.
   */
  private recordLeftoverCleanup(removal: LeftoverRemoval): void {
    const context = syncTimeline.contextSnapshot();
    if (removal.outcome === "removed") {
      // An unmeasured size adds nothing rather than a stand-in.
      if (removal.bytes !== null) {
        const prior = context.leftoverBackupBytesCleared;
        syncTimeline.setContext({
          leftoverBackupBytesCleared: (typeof prior === "number" ? prior : 0) + removal.bytes,
        });
      }
      if (typeof context.leftoverCleanup !== "string" || !context.leftoverCleanup.startsWith("failed:")) {
        syncTimeline.setContext({ leftoverCleanup: "removed" });
      }
    } else if (removal.outcome === "failed") {
      syncTimeline.setContext({ leftoverCleanup: `failed:${removal.errorCode}` });
    }
  }

  /**
   * BACKLOG-3598: the phone whose backup is running was unplugged. Stop the backup
   * process now instead of leaving it to the no-progress watchdog.
   *
   * Gated on `backupInFlight`, not `isRunning`: `forceReset` clears `isRunning` but
   * leaves the process alive, and that process still has to be stopped. Only the phone
   * being backed up counts; another phone coming or going changes nothing. Acts once
   * per backup. The sync frame waiting on `startBackup` sees the process exit and
   * finishes through its device-disconnect exit.
   *
   * SR B1: only while the idevicebackup2 process is alive. `backupService` clears
   * `isRunning` when the process closes, BEFORE `startBackup` measures and decrypts;
   * an unplug after that point must not discard a backup that completed.
   *
   * SR B2: the detector reports a disconnect after ONE poll without the phone, and a
   * failed `idevice_id` reads as an empty poll. Before stopping anything, a second
   * listing must succeed and not contain the phone.
   */
  private abortBackupOnDisconnect(device: iOSDevice): void {
    const inFlight = this.backupInFlight;
    if (
      inFlight === null ||
      inFlight.disconnected ||
      inFlight.confirming ||
      inFlight.udid !== device.udid
    ) {
      return;
    }
    if (!this.backupService.getStatus().isRunning) {
      log.info(
        "[DeviceSyncOrchestrator] Device disconnected after the backup process finished; keeping the backup",
      );
      return;
    }
    inFlight.confirming = true;
    void this.confirmDisconnectThenStop(inFlight).finally(() => {
      inFlight.confirming = false;
    });
  }

  /** BACKLOG-3598 (SR B2): see `abortBackupOnDisconnect`. Never throws. */
  private async confirmDisconnectThenStop(inFlight: BackupInFlight): Promise<void> {
    const stillThisBackup = (): boolean =>
      this.backupInFlight === inFlight && this.backupService.getStatus().isRunning;
    try {
      for (let attempt = 1; attempt <= DISCONNECT_CONFIRM_ATTEMPTS; attempt++) {
        await new Promise((resolve) => setTimeout(resolve, this.disconnectConfirmDelayMs));
        if (!stillThisBackup()) return;

        const udids = await this.deviceService.probeConnectedUdids();
        if (udids === null) continue; // idevice_id could not answer: unknown, not gone
        if (udids.includes(inFlight.udid)) {
          log.info(
            "[DeviceSyncOrchestrator] Device reported disconnected but is still listed; backup continues",
          );
          return;
        }

        // The process may have finished while the listing ran (SR B1).
        if (!stillThisBackup()) return;
        inFlight.disconnected = true;
        log.warn("[DeviceSyncOrchestrator] Device being backed up was disconnected; stopping the backup");
        Sentry.addBreadcrumb({
          category: "sync",
          message: "Backup stopped: the device being backed up was disconnected",
        });
        syncTimeline.noteEndedBy("device-disconnect");
        this.backupService.cancelBackup();
        return;
      }
      log.warn(
        "[DeviceSyncOrchestrator] Could not confirm the device disconnect; backup left running",
      );
    } catch (error) {
      log.warn("[DeviceSyncOrchestrator] Confirming the device disconnect failed", {
        error: error instanceof Error ? error.message : String(error),
      });
    }
  }

  /**
   * BACKLOG-3814: the wait before the single held-start retry. Resolves true only when
   * the retry may run: not cancelled, not quitting, no disk-guard stop, and the phone
   * still listed. `idevice_id` failing to answer (null) is "unknown", not "gone".
   */
  private async waitBeforeToolHoldRetry(
    udid: string,
    signal: AbortSignal,
    inFlight: BackupInFlight,
  ): Promise<boolean> {
    this.emitProgress({
      phase: "backup",
      phaseProgress: 0,
      overallProgress: 0,
      message: TOOL_START_HOLD_STATUS_MESSAGE,
    });
    const waitAbort = new AbortController();
    this.toolHoldRetryWait = waitAbort;
    try {
      await new Promise<void>((resolve) => {
        const done = () => {
          clearTimeout(timer);
          signal.removeEventListener("abort", done);
          waitAbort.signal.removeEventListener("abort", done);
          resolve();
        };
        const timer = setTimeout(done, this.toolHoldRetryDelayMs);
        signal.addEventListener("abort", done, { once: true });
        waitAbort.signal.addEventListener("abort", done, { once: true });
      });
    } finally {
      this.toolHoldRetryWait = null;
    }
    const stopped = () =>
      signal.aborted || waitAbort.signal.aborted || this.stoppedForQuit || this.diskSpaceAborted || inFlight.disconnected;
    if (stopped()) return false;
    let udids: string[] | null;
    try {
      udids = await this.deviceService.probeConnectedUdids();
    } catch {
      udids = null;
    }
    if (stopped()) return false;
    if (udids !== null && !udids.includes(udid)) {
      log.warn("[DeviceSyncOrchestrator] Phone no longer listed; no retry after the held tool start");
      inFlight.disconnected = true;
      syncTimeline.noteEndedBy("device-disconnect");
      return false;
    }
    return true;
  }

  /**
   * Cancel the current sync operation.
   *
   * BACKLOG-3816: `trigger` names the on-screen control that asked for it. Only a named
   * control records `ended_by=user-cancel` (with the control as `reason_code`). A cancel
   * with no trigger — or one that is not a known control — records
   * `ended_by=cancel-unattributed`, so a cancel nobody can account for never reads as
   * the user's.
   */
  cancel(trigger?: SyncCancelTrigger | null): void {
    const known = isSyncCancelTrigger(trigger) ? trigger : null;
    log.info("[DeviceSyncOrchestrator] Cancelling sync", { trigger: known ?? "unattributed" });
    // BACKLOG-3440: THE USER PRESSED CANCEL, and until now the row could not say so.
    // `outcome = cancelled` has only ever meant "the abort signal was set", and
    // `forceReset()` sets it too — so "I cancelled it" and "it hung, so I hit Try Again"
    // produced identical rows. Recorded here, at the act itself, rather than inferred
    // later from a string that both paths produce.
    if (known) {
      syncTimeline.setContext({ reasonCode: known });
      syncTimeline.noteEndedBy("user-cancel");
    } else {
      syncTimeline.noteEndedBy("cancel-unattributed");
    }
    this.abortController?.abort();
    // Don't null the controller -- sync() checks signal.aborted at checkpoints
    // and the next sync()/processExistingBackup() call creates a fresh controller.
    this.isRunning = false;
    this.clearBackupProgressThrottle();
    // Always cancel backup service — even if orchestrator thinks it's not running,
    // the backup process may still be alive (race condition on disconnect/error)
    this.backupService.cancelBackup();
    this.setPhase("idle");
  }

  /**
   * BACKLOG-3598: the app is quitting — stop this orchestrator's own idevicebackup2.
   * Not `cancel()`: that records a user cancel, which this is not. Records `endedBy=app-quit` only.
   * Null when no backup process is alive.
   */
  stopBackupForQuit(timeoutMs?: number): Promise<"exited" | "killed"> | null {
    // BACKLOG-3814: quitting during the wait before a held-start retry. No process is
    // alive, so the quit goes ahead at once; the retry must not start.
    if (this.toolHoldRetryWait) {
      this.stoppedForQuit = true;
      syncTimeline.noteEndedBy("app-quit");
      this.toolHoldRetryWait.abort();
    }
    const stopping = this.backupService.stopForQuit(timeoutMs);
    if (stopping) {
      // Set before the child exits, so the sync's failure path (which runs when the
      // killed backup's close handler resolves) records an app quit, not a device error.
      this.stoppedForQuit = true;
      syncTimeline.noteEndedBy("app-quit");
    }
    return stopping;
  }

  /**
   * BACKLOG-3816: the app is quitting - remove every decrypted parse copy now, synchronously
   * (a quit gives no time for an await). A copy that cannot be removed (a Windows lock) is
   * logged and swept at the next launch. Never throws.
   */
  discardParseCopiesForQuit(): void {
    try {
      if (typeof this.decryptionService.sweepParseCopiesSync !== "function") return;
      const { removed, failed } = this.decryptionService.sweepParseCopiesSync();
      if (removed > 0 || failed > 0) {
        log.info("[DeviceSyncOrchestrator] Quit: decrypted parse copies removed", { removed, failed });
      }
    } catch (error) {
      log.warn("[DeviceSyncOrchestrator] Quit: parse-copy removal failed; the next launch sweeps it", {
        error: error instanceof Error ? error.message : String(error),
      });
    }
  }

  /**
   * Get current sync status
   */
  getStatus(): { isRunning: boolean; phase: SyncPhase; removingUnfinishedBackup: boolean } {
    return {
      isRunning: this.isRunning,
      phase: this.currentPhase,
      removingUnfinishedBackup: this.removingUnfinishedBackup,
    };
  }

  /** BACKLOG-3817: remove stale parse copies. Never throws. */
  private async sweepParseCopies(): Promise<void> {
    try {
      if (typeof this.decryptionService.sweepParseCopies !== "function") return;
      const removed = await this.decryptionService.sweepParseCopies();
      if (removed > 0) log.info("[DeviceSyncOrchestrator] Removed stale decrypted parse copies", { removed });
    } catch (error) {
      log.warn("[DeviceSyncOrchestrator] Parse-copy sweep failed", {
        error: error instanceof Error ? error.message : String(error),
      });
    }
  }

  /** BACKLOG-3817: remove this run's parse copy on a failure path. Never throws. */
  private async discardParseCopy(parseCopyPath: string | null): Promise<void> {
    if (!parseCopyPath) return;
    try {
      await this.decryptionService.cleanup(parseCopyPath);
    } catch (error) {
      // cleanup() logs and never throws. If it does, say so: the copy is plaintext and
      // is removed by the next sweep (next sync, or launch) - never silently ignored.
      log.warn("[DeviceSyncOrchestrator] Removing a decrypted parse copy failed; the next sweep removes it", {
        error: error instanceof Error ? error.message : String(error),
      });
    }
  }

  /**
   * Cleanup decrypted backup files after persistence is complete (SPRINT-068)
   * @param backupPath Path to the decrypted backup directory
   */
  async cleanupBackup(backupPath: string): Promise<void> {
    if (!backupPath) return;

    try {
      log.info("[DeviceSyncOrchestrator] Cleaning up decrypted backup", { backupPath });
      await this.decryptionService.cleanup(backupPath);
      log.info("[DeviceSyncOrchestrator] Backup cleanup complete");
    } catch (error) {
      log.warn("[DeviceSyncOrchestrator] Backup cleanup failed", {
        error: error instanceof Error ? error.message : String(error),
      });
      Sentry.captureException(error, {
        tags: { service: "sync-orchestrator", operation: "cleanupBackup" },
      });
    }
  }

  /**
   * Force reset sync state (use when sync gets stuck)
   */
  forceReset(reason: string = "reset"): void {
    log.warn("[DeviceSyncOrchestrator] Force resetting sync state", { reason });
    // BACKLOG-3440: WHICH RESET THIS IS.
    //
    // `forceReset` has two very different callers. One is the Reset control. The other —
    // the one nobody expects — is the "sync appears stuck, forcing reset before
    // starting" guard in `syncHandlers`, which fires when a user clicks Sync or Try
    // Again while a run is already going. Both abort the run and both used to produce
    // the same `cancelled` row, which is why the founder's open question ("did you press
    // cancel, or did it stop on its own?") had to be put to the users by hand.
    //
    // `noteEndedBy` writes immediately rather than waiting for the run to end, and that
    // matters most here: a restart is followed within milliseconds by a new `beginSync`
    // that clears this context, and the abandoned run's own terminal write is suppressed
    // by the `isRunning` guard in `errorResult`. Written now, the abandoned row reads
    // `outcome=running, ended_by=restart-while-running` — which is exactly what
    // happened — instead of staying an unexplained open row.
    syncTimeline.noteEndedBy(reason);
    this.abortController?.abort();
    this.abortController = null;
    this.isRunning = false;
    this.clearBackupProgressThrottle();
    this.currentPhase = "idle";
    this.estimatedBackupSize = 0;
  }

  /**
   * Check if a backup should be processed or skipped (TASK-908)
   *
   * Compares the current backup's Manifest.db hash against the last
   * successfully synced backup. If unchanged, the backup can be skipped.
   *
   * @param backupPath Full path to the backup directory
   * @returns true if backup should be processed, false if it can be skipped
   */
  async shouldProcessBackup(backupPath: string): Promise<boolean> {
    try {
      const metadata = await this.backupService.getBackupMetadata(backupPath);

      // Can't determine state - process anyway to be safe
      if (!metadata) {
        log.info(
          "[DeviceSyncOrchestrator] No backup metadata available, will process backup"
        );
        return true;
      }

      // No previous sync recorded - first sync, must process
      if (!this.lastBackupSync) {
        log.info(
          "[DeviceSyncOrchestrator] No previous sync recorded, will process backup"
        );
        return true;
      }

      // Different backup path - process (could be different device)
      if (this.lastBackupSync.backupPath !== backupPath) {
        log.info(
          "[DeviceSyncOrchestrator] Different backup path, will process backup"
        );
        return true;
      }

      // Compare manifest hashes
      if (this.lastBackupSync.manifestHash === metadata.manifestHash) {
        const timeSinceLastSync = Math.round(
          (Date.now() - this.lastBackupSync.syncedAt.getTime()) / 1000 / 60
        );
        log.info(
          `[DeviceSyncOrchestrator] Backup unchanged since last sync (${timeSinceLastSync} min ago), skipping re-parse`
        );
        return false;
      }

      log.info(
        "[DeviceSyncOrchestrator] Backup manifest changed, will process backup"
      );
      return true;
    } catch (error) {
      log.error(
        "[DeviceSyncOrchestrator] Error checking if backup should be processed:",
        error
      );
      Sentry.captureException(error, {
        tags: { service: "sync-orchestrator", operation: "shouldProcessBackup" },
      });
      // On error, process anyway to be safe
      return true;
    }
  }

  /**
   * Record a successful backup sync for future skip detection (TASK-908)
   *
   * @param backupPath Full path to the backup directory
   * @param manifestHash SHA-256 hash of the Manifest.db file
   */
  recordBackupSync(backupPath: string, manifestHash: string): void {
    this.lastBackupSync = {
      backupPath,
      manifestHash,
      syncedAt: new Date(),
    };
    log.info("[DeviceSyncOrchestrator] Recorded backup sync:", {
      backupPath,
      manifestHash: manifestHash.substring(0, 16) + "...",
      syncedAt: this.lastBackupSync.syncedAt.toISOString(),
    });
  }

  /**
   * Clear the last backup sync record (TASK-908)
   *
   * Use this to force a full re-sync on the next sync operation.
   */
  clearLastBackupSync(): void {
    this.lastBackupSync = null;
    log.info("[DeviceSyncOrchestrator] Cleared last backup sync record");
  }

  /**
   * Get connected devices
   */
  getConnectedDevices(): iOSDevice[] {
    return this.deviceService.getConnectedDevices();
  }

  /**
   * Start device detection polling
   */
  startDeviceDetection(intervalMs: number = 2000): void {
    this.deviceService.start(intervalMs);
  }

  /**
   * Stop device detection polling
   */
  stopDeviceDetection(): void {
    this.deviceService.stop();
  }

  /**
   * Resolve contact names in conversations
   */
  private resolveContactNames(
    conversations: iOSConversation[],
    _contacts: iOSContact[],
  ): iOSConversation[] {
    return conversations.map((conv) => {
      // Resolve participants to display names
      const resolvedParticipants = conv.participants.map((handle) => {
        const lookup = this.contactsParser.lookupByHandle(handle);
        return lookup.contact?.displayName || handle;
      });

      // Update conversation with resolved names
      return {
        ...conv,
        participants: resolvedParticipants,
        // Optionally resolve sender names in messages
        messages: conv.messages.map((msg) => {
          if (!msg.isFromMe && msg.handle) {
            // Lookup performed for side effects; UI can use contacts for display
            this.contactsParser.lookupByHandle(msg.handle);
          }
          return msg;
        }),
      };
    });
  }

  /**
   * Set the current phase and emit event
   */
  private setPhase(phase: SyncPhase): void {
    this.currentPhase = phase;

    // BACKLOG-2898: one timeline record per back-end step, with its duration
    // and the counts it produced.
    //
    // BACKLOG-2914 (FIX 4): a terminal state now CLOSES the open phase instead of
    // leaving it running. Terminal states are still not phases — "complete" hands off
    // to persistence in `syncHandlers` — but the old comment's "the open phase is
    // closed by that next enter()" was the defect: the next `enter()` happens after the
    // IPC round trip AND after `persistSyncResult` reaches its first progress callback.
    // Measured on the founder's 2026-08-28 run: `phase=cleanup elapsedMs=246270`, four
    // minutes charged to closing two SQLite parsers, almost all of it belonging to the
    // 663,722-row message write that had not been entered yet.
    //
    // Closing here makes the handoff show up as time attributed to NOTHING, which is
    // what it is. A gap is a question; a wrong attribution is an answer.
    if (phase === "idle" || phase === "complete" || phase === "error") {
      syncTimeline.closePhase();
    } else {
      syncTimeline.enter(phase);
      if (phase === "backup") this.backupTimelinePhase = phase;
    }

    this.emit("phase", phase);
  }

  /**
   * BACKLOG-2914 (FIX 4): open a backup SUB-phase and point the annotations at it.
   *
   * Not `setPhase`: `SyncPhase` is the UI's vocabulary and the renderer switches on it,
   * so splitting the backup for measurement must not split it for the user — he is
   * still "Exporting". The timeline gets the detail; the screen does not change.
   */
  private enterBackupPhase(phase: string): void {
    this.backupTimelinePhase = phase;
    syncTimeline.enter(phase);
  }

  /**
   * Emit a progress event
   */
  private emitProgress(progress: SyncProgress): void {
    // BACKLOG-2897: whatever is sent now is newer than a held transfer value.
    this.heldBackupProgress = null;
    // BACKLOG-2907: attached here rather than at each of the ~18 call sites, so
    // no emit can forget it and silently report `undefined` (which the renderer
    // reads as "unknown" — safe, but it would hide the signal for a whole run).
    this.emit("progress", { ...progress, priorBackup: this.priorBackup });
  }

  /**
   * BACKLOG-2897: forward one backup progress event, at most one transfer send per
   * BACKUP_PROGRESS_INTERVAL_MS. Phase changes (any non-`transferring` event) and message
   * changes are sent at once; within an interval only the newest transfer value is kept
   * and it is sent when the interval ends.
   */
  private forwardBackupProgress(phase: BackupProgress["phase"], progress: SyncProgress): void {
    if (phase !== "transferring" || progress.message !== this.lastSentBackupMessage) {
      this.sendBackupProgress(progress);
      return;
    }
    if (this.backupProgressTimer !== null) {
      this.heldBackupProgress = progress;
      return;
    }
    this.sendBackupProgress(progress);
  }

  private sendBackupProgress(progress: SyncProgress): void {
    this.lastSentBackupMessage = progress.message;
    this.emitProgress(progress);
    if (this.backupProgressTimer === null) this.armBackupProgressTimer();
  }

  private armBackupProgressTimer(): void {
    const timer = setTimeout(() => {
      this.backupProgressTimer = null;
      const held = this.heldBackupProgress;
      if (held) this.sendBackupProgress(held);
    }, BACKUP_PROGRESS_INTERVAL_MS);
    timer.unref?.();
    this.backupProgressTimer = timer;
  }

  /** BACKLOG-2897: at sync start and end, and on cancel/reset: nothing held survives. */
  private clearBackupProgressThrottle(): void {
    if (this.backupProgressTimer !== null) clearTimeout(this.backupProgressTimer);
    this.backupProgressTimer = null;
    this.heldBackupProgress = null;
    this.lastSentBackupMessage = null;
  }

  /**
   * Calculate overall progress based on phase weights
   */
  private calculateOverallProgress(
    phase: SyncPhase,
    phaseProgress: number,
  ): number {
    const phaseWeights: Record<SyncPhase, { start: number; weight: number }> = {
      idle: { start: 0, weight: 0 },
      backup: { start: 0, weight: 60 }, // Backup is the longest phase
      decrypting: { start: 60, weight: 10 },
      "parsing-contacts": { start: 70, weight: 5 },
      "parsing-messages": { start: 75, weight: 15 },
      resolving: { start: 90, weight: 5 },
      cleanup: { start: 95, weight: 5 },
      complete: { start: 100, weight: 0 },
      error: { start: 0, weight: 0 },
    };

    const config = phaseWeights[phase];
    return config.start + (phaseProgress / 100) * config.weight;
  }

  /**
   * Get a human-readable backup progress message
   * Note: We avoid showing per-file percentages as they can be confusing
   * (each file goes 0-100%, not overall progress)
   */
  private getBackupProgressMessage(progress: BackupProgress): string {
    // BACKLOG-1628: If the backup service provides a specific message
    // (e.g., from stderr debug parsing), use it directly.
    if (progress.message) {
      return progress.message;
    }

    switch (progress.phase) {
      case "preparing":
        // This phase can take several minutes while device:
        // 1. Verifies backup password (if encrypted)
        // 2. Compares existing backup with current device state
        // 3. Builds list of files that need to be transferred
        return "iPhone is preparing backup... This may take several minutes.";
      case "transferring":
        // Show descriptive message based on progress
        if (progress.filesTransferred && progress.filesTransferred > 0) {
          return "Receiving files from iPhone...";
        }
        return "Starting file transfer...";
      case "finishing":
        return "Finalizing backup...";
      case "extracting":
        return "Extracting messages and contacts...";
      case "decrypting":
        return "Decrypting backup data...";
      default:
        return "Processing...";
    }
  }

  /**
   * BACKLOG-2899: watch free space for as long as the backup runs.
   *
   * Cancels the backup when free space falls below SYNC_DISK_RESERVE_BYTES.
   * This is the guard's actual safety property — on a FIRST sync the up-front
   * check has no prior backup to measure and consults a derived figure instead
   * (BACKLOG-2896), and idevicebackup2 cannot be relied on to report the
   * resulting full disk: transcribed from
   * tools/idevicebackup2.c mb2_handle_receive_files(), the host-side write is
   * `fwrite(buf, 1, r, f);` with the return value never checked and `fclose(f)`
   * likewise unchecked, so a full volume is silently absorbed and the tool can
   * still print "Backup Successful." Prevention, not detection.
   *
   * Touches neither `lastProgress` nor the zombie-process watchdog
   * (BACKLOG-1582/1628) — it only reads the local filesystem and, on abort,
   * calls the existing cancel path.
   */
  private startDiskSpaceMonitor(): void {
    this.stopDiskSpaceMonitor();
    this.diskSpaceAborted = false;
    this.diskSpaceAtAbort = 0;

    let pollInFlight = false;
    let lastLoggedFree: number | null = null;

    // BACKLOG-2899 x BACKLOG-2898: a reading is written only when it has MOVED.
    // Unchanged free space is not news; the ~293 readings a 24.4-minute backup
    // produces would otherwise nearly triple the log 2898 just cut to ~100 lines.
    // Nothing here changes how often the disk is measured — only what is written.
    const logReadingIfMaterial = (freeBytes: number): void => {
      const nearReserve =
        freeBytes < SYNC_DISK_RESERVE_BYTES * SYNC_DISK_NEAR_RESERVE_MULTIPLIER;
      const threshold = nearReserve
        ? SYNC_DISK_NEAR_RESERVE_LOG_DELTA_BYTES
        : SYNC_DISK_LOG_DELTA_BYTES;

      if (
        lastLoggedFree !== null &&
        Math.abs(freeBytes - lastLoggedFree) < threshold
      ) {
        return;
      }
      lastLoggedFree = freeBytes;

      const freeGB = (freeBytes / 1024 / 1024 / 1024).toFixed(1);
      if (nearReserve) {
        const reserveGB = (SYNC_DISK_RESERVE_BYTES / 1024 / 1024 / 1024).toFixed(1);
        log.warn(
          `[DeviceSyncOrchestrator] Backup disk space: ${freeGB} GB free — approaching the ${reserveGB} GB reserve`,
        );
      } else {
        log.info(`[DeviceSyncOrchestrator] Backup disk space: ${freeGB} GB free`);
      }
    };

    this.diskSpaceMonitor = setInterval(() => {
      if (pollInFlight || this.diskSpaceAborted) return;
      pollInFlight = true;

      const measure = () => this.checkAvailableDiskSpace(SYNC_DISK_RESERVE_BYTES, { quiet: true });
      void measure()
        .then((check) => this.reclaimQuarantineUntil(check, measure))
        .then((check) => {
          // A fail-open default is not a reading — do not log 0 GB free.
          if (!check.unavailable) {
            logReadingIfMaterial(check.availableSpace);
          }

          // Fail-open by construction: checkAvailableDiskSpace returns
          // hasEnoughSpace=true when the check itself throws, so one transient
          // stat failure never kills a 20-minute backup. Act on the boolean,
          // never on availableSpace (which is 0 on that error path).
          if (check.hasEnoughSpace) return;

          this.diskSpaceAborted = true;
          this.diskSpaceAtAbort = check.availableSpace;
          log.error(
            `[DeviceSyncOrchestrator] Free space fell below reserve (${Math.round(check.availableSpace / 1024 / 1024)} MB) — cancelling backup`,
          );
          this.stopDiskSpaceMonitor();
          this.backupService.cancelBackup();
        })
        .finally(() => {
          pollInFlight = false;
        });
    }, SYNC_DISK_POLL_INTERVAL_MS);
  }

  /** BACKLOG-2899: stop the mid-transfer free-space monitor. */
  private stopDiskSpaceMonitor(): void {
    if (this.diskSpaceMonitor) {
      clearInterval(this.diskSpaceMonitor);
      this.diskSpaceMonitor = null;
    }
  }

  /**
   * Check if computer has enough disk space for backup
   * @param requiredBytes Minimum bytes needed
   * @returns Object with hasEnoughSpace and availableSpace
   */
  private async checkAvailableDiskSpace(
    requiredBytes: number,
    options?: { quiet?: boolean },
  ): Promise<{
    hasEnoughSpace: boolean;
    availableSpace: number;
    /**
     * BACKLOG-2914: the volume's capacity, so "5 GB free" can be read as a proportion.
     * Absent on the failure path for the same reason `availableSpace` is 0 there:
     * nothing was measured.
     */
    totalSpace?: number;
    /** BACKLOG-2899: true when the check itself failed and the result is a fail-open default. */
    unavailable?: boolean;
  }> {
    try {
      // Check disk space on the drive where app data is stored
      const appDataPath = app.getPath("userData");
      const diskInfo = await checkDiskSpace(path.parse(appDataPath).root);

      // BACKLOG-2899: the mid-transfer monitor calls this ~293 times per backup
      // and logs its own readings only when they move (see startDiskSpaceMonitor).
      if (!options?.quiet) {
        log.info(`[DeviceSyncOrchestrator] Disk space: ${Math.round(diskInfo.free / 1024 / 1024 / 1024)} GB free on ${diskInfo.diskPath}`);
      }

      return {
        hasEnoughSpace: diskInfo.free >= requiredBytes,
        availableSpace: diskInfo.free,
        totalSpace: diskInfo.size,
      };
    } catch (err) {
      log.error("[DeviceSyncOrchestrator] Failed to check disk space:", err);
      Sentry.captureException(err, {
        tags: { service: "sync-orchestrator", operation: "checkAvailableDiskSpace" },
      });
      // If we can't check, assume we have enough space and let backup fail naturally if not
      return {
        hasEnoughSpace: true,
        availableSpace: 0,
        unavailable: true,
      };
    }
  }

  /**
   * Process an existing backup without running a new backup
   * Useful for testing and debugging the extraction/storage pipeline
   *
   * @param udidOrOptions Either UDID string (legacy) or ProcessBackupOptions object
   * @param password Optional password (only used with legacy UDID string param)
   */
  async processExistingBackup(
    udidOrOptions: string | ProcessBackupOptions,
  ): Promise<SyncResult> {
    // Handle both legacy (udid string) and options-based signatures
    const options =
      typeof udidOrOptions === "string"
        ? { udid: udidOrOptions, forceResync: false }
        : udidOrOptions;

    if (this.isRunning) {
      return this.errorResult("Sync already in progress");
    }

    this.isRunning = true;
    // BACKLOG-2907: a new run must establish its own answer. Without this reset the
    // early progress events of run 2 would carry run 1's prior-backup state.
    this.priorBackup = "unknown";
    this.backupTimelinePhase = "backup";
    this.abortController = new AbortController();
    // BACKLOG-3816: this frame's own cancel token (see sync()).
    const preflightSignal = this.abortController.signal;
    this.startTime = Date.now();

    // TASK-2110: Generate session ID for ACID rollback on cancel
    const sessionId = crypto.randomUUID();

    try {
      // Get backup path - construct from app's userData folder
      const { app } = await import("electron");
      const pathModule = await import("path");
      const backupPath = pathModule.join(
        app.getPath("userData"),
        "Backups",
        options.udid
      );
      log.info("[DeviceSyncOrchestrator] Processing existing backup", {
        udid: options.udid,
        backupPath,
        forceResync: options.forceResync ?? false,
      });

      // Check if backup exists
      // BACKLOG-3816: the size walk stops on cancel, and nothing waits for it.
      const backupStatus = await raceCancel(
        preflightSignal,
        this.backupService.checkBackupStatus(options.udid, { signal: preflightSignal, useRecordedSize: true }),
      );
      if (backupStatus === PREFLIGHT_CANCELLED) {
        return this.endCancelledPreflight(preflightSignal, "backup-status", PROCESSING_CANCELLED);
      }
      // BACKLOG-2917: "no backup found" and "we could not find out" are different
      // answers and now produce different errors. The old predicate reported a failed
      // check to the user as a confident "No existing backup found for this device",
      // which sends them looking for a backup that may well be sitting on disk.
      if (backupStatus.state === "unknown") {
        this.isRunning = false;
        return this.errorResult(
          `Could not read the backup for this device (${backupStatus.reason}). The backup may still be there — this check failed, which is not the same as finding nothing.`,
        );
      }

      if (backupStatus.state === "absent") {
        this.isRunning = false;
        return this.errorResult("No existing backup found for this device");
      }

      // BACKLOG-2907: this path only proceeds on a backup that is on disk.
      // BACKLOG-2938: `PriorBackupState` now reports USABILITY, not existence, so this
      // asks the one predicate rather than assuming the directory's presence answers it.
      //
      // BACKLOG-2911 (second pass): this entry point and the guard three lines below
      // now agree BY CONSTRUCTION. `isUsablePriorBackup` is `isComplete` here, and the
      // guard is `!isComplete` — so a directory this path is willing to PARSE is
      // exactly the one it reports as `"exists"`. Before the predicate lost
      // `!isInterrupted` they disagreed on precisely one shape, `isComplete &&
      // isInterrupted`: `processExistingBackup` parsed the backup happily while
      // reporting `"none"`, i.e. telling the user a full transfer was coming while
      // reading the prior one. Do not re-add a condition to either side without adding
      // it to both.
      this.priorBackup = isUsablePriorBackup(backupStatus) ? "exists" : "none";

      if (!backupStatus.isComplete) {
        this.isRunning = false;
        return this.errorResult("Backup is incomplete or corrupted");
      }

      log.info("[DeviceSyncOrchestrator] Backup status", {
        state: backupStatus.state,
        isComplete: backupStatus.isComplete,
        sizeBytes: backupStatus.size.measured ? backupStatus.size.bytes : "unmeasured",
      });

      // TASK-908: Check if backup should be processed or skipped
      if (!options.forceResync) {
        const shouldProcess = await this.shouldProcessBackup(backupPath);
        if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "change-detection", PROCESSING_CANCELLED);
        if (!shouldProcess) {
          this.isRunning = false;
          this.setPhase("complete");

          const result: SyncResult = {
            success: true,
            messages: [],
            contacts: [],
            conversations: [],
            error: null,
            duration: Date.now() - this.startTime,
            skipped: true,
            skipReason: "unchanged",
          };

          log.info("[DeviceSyncOrchestrator] Skipped unchanged backup", {
            duration: result.duration,
          });
          this.emit("complete", result);
          return result;
        }
      } else {
        log.info(
          "[DeviceSyncOrchestrator] Force resync requested, skipping change detection"
        );
      }

      // BACKLOG-3881: an Apple-encrypted backup is never decrypted — Keepr has no password
      // for it and does not ask for one.
      const extractionPath = backupPath;
      const isEncrypted =
        await this.decryptionService.isBackupEncrypted(backupPath);
      if (preflightSignal.aborted) return this.endCancelledPreflight(preflightSignal, "encryption-check", PROCESSING_CANCELLED);
      if (isEncrypted) {
        return this.stopForAppleEncryptedBackup();
      }

      // Parse contacts
      this.setPhase("parsing-contacts");
      this.emitProgress({
        phase: "parsing-contacts",
        phaseProgress: 0,
        overallProgress: 30,
        message: "Reading contacts...",
      });

      if (preflightSignal.aborted) {
        if (extractionPath !== backupPath) await this.discardParseCopy(extractionPath);
        return this.endCancelledPreflight(preflightSignal, "before-parse", PROCESSING_CANCELLED);
      }
      await this.contactsParser.open(extractionPath);
      const contacts = this.contactsParser.getAllContacts();

      this.emitProgress({
        phase: "parsing-contacts",
        phaseProgress: 100,
        overallProgress: 40,
        message: `Found ${contacts.length} contacts`,
      });

      // Parse messages (using async methods to prevent UI blocking)
      this.setPhase("parsing-messages");
      this.emitProgress({
        phase: "parsing-messages",
        phaseProgress: 0,
        overallProgress: 40,
        message: "Reading messages...",
      });

      this.messagesParser.open(extractionPath);

      // Use async method with progress callback
      const conversations = await this.messagesParser.getConversationsAsync(
        (current, total) => {
          const progress = (current / total) * 50; // First 50% is getting conversation list
          this.emitProgress({
            phase: "parsing-messages",
            phaseProgress: progress,
            overallProgress: 40 + progress * 0.25,
            message: `Scanning chats: ${current}/${total}`,
          });
        },
      );

      // Load messages for each conversation using async method
      let loadedCount = 0;
      for (const conv of conversations) {
        if (this.abortController?.signal.aborted) {
          break;
        }

        conv.messages = await this.messagesParser.getMessagesAsync(conv.chatId);
        loadedCount++;

        // Report progress every 10 conversations (second 50%)
        if (loadedCount % 10 === 0 || loadedCount === conversations.length) {
          const progress = 50 + (loadedCount / conversations.length) * 50;
          this.emitProgress({
            phase: "parsing-messages",
            phaseProgress: progress,
            overallProgress: 40 + progress * 0.5,
            message: `Loading conversations: ${loadedCount}/${conversations.length}`,
          });
        }
      }

      if (this.abortController?.signal.aborted) {
        this.messagesParser.close();
        this.contactsParser.close();
        if (extractionPath !== backupPath) await this.discardParseCopy(extractionPath);
        return this.errorResult("Processing cancelled by user");
      }

      // Resolve contact names
      this.setPhase("resolving");
      this.emitProgress({
        phase: "resolving",
        phaseProgress: 0,
        overallProgress: 90,
        message: "Resolving contact names...",
      });

      const resolvedConversations = this.resolveContactNames(conversations, contacts);

      // Cleanup
      this.setPhase("cleanup");
      this.messagesParser.close();
      this.contactsParser.close();

      // Cleanup decrypted files if we decrypted
      if (isEncrypted && extractionPath !== backupPath) {
        await this.decryptionService.cleanup(extractionPath);
      }

      // Calculate all messages from conversations
      const allMessages = resolvedConversations.flatMap((c) => c.messages);

      const duration = Date.now() - this.startTime;
      this.isRunning = false;
      this.setPhase("complete");

      log.info("[DeviceSyncOrchestrator] Processing complete", {
        conversations: resolvedConversations.length,
        messages: allMessages.length,
        contacts: contacts.length,
        duration,
      });

      // TASK-908: Record successful sync for future skip detection
      const metadata = await this.backupService.getBackupMetadata(backupPath);
      if (metadata) {
        this.recordBackupSync(backupPath, metadata.manifestHash);
      }

      const result: SyncResult = {
        success: true,
        messages: allMessages,
        contacts,
        conversations: resolvedConversations,
        error: null,
        duration,
        sessionId,   // TASK-2110: For ACID rollback on cancel
      };

      this.emit("complete", result);
      return result;
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : String(error);
      log.error("[DeviceSyncOrchestrator] Processing failed", { error: errorMessage });
      Sentry.captureException(error, {
        tags: { service: "sync-orchestrator", operation: "processExistingBackup" },
      });

      try {
        this.messagesParser.close();
        this.contactsParser.close();
      } catch {
        // Ignore cleanup errors
      }

      this.isRunning = false;
      this.setPhase("error");
      this.emit("error", error);

      return this.errorResult(errorMessage);
    }
  }

  /**
   * BACKLOG-3881: the phone's "Encrypt local backup" setting. A read that fails is
   * "unknown" — the sync goes on, and stops after the transfer if the backup is encrypted.
   */
  private async readPhoneBackupEncryption(
    udid: string,
    signal?: AbortSignal,
  ): Promise<"on" | "off" | "unknown" | "timed-out"> {
    let status: BackupEncryptionInfo["status"];
    let timedOut = false;
    try {
      const info = await this.backupService.checkEncryptionStatus(udid, { signal });
      status = info.status;
      // BACKLOG-3996: keyed ONLY on the query's own timed-out marker.
      timedOut = info.timedOut === true;
    } catch {
      status = "unknown";
    }
    const reading = status === "on" || status === "off" ? status : "unknown";
    syncTimeline.setContext({ phoneBackupEncryption: reading });
    return timedOut ? "timed-out" : reading;
  }

  /**
   * BACKLOG-3996: a pre-flight iPhone query did not answer within its time limit and
   * was stopped. The sync ends here with its own message rather than going on: an
   * unanswered query at pre-flight means the backup tool would be held the same way.
   */
  private failForToolTimeout(step: "storage-query" | "encryption-check"): SyncResult {
    const userError = formatIphoneToolTimeoutError(keeprInstallFolder());
    log.warn("[DeviceSyncOrchestrator] iPhone query timed out during pre-flight; stopping", { step });
    syncTimeline.setContext({ endedBy: "tool-timeout", reasonCode: "IPHONE_TOOL_TIMEOUT" });
    this.isRunning = false;
    this.emit("error", { message: userError.description, userError });
    return this.errorResult(userError.description, "IPHONE_TOOL_TIMEOUT");
  }

  /**
   * BACKLOG-3881: end the run because the iPhone's backups are Apple-encrypted. No
   * password is asked for and nothing retries: the user turns the setting off and
   * presses Sync again.
   */
  private stopForAppleEncryptedBackup(): SyncResult {
    syncTimeline.setContext({ endedBy: "backup-encryption", reasonCode: APPLE_ENCRYPTED_BACKUP_REASON });
    reportBackupProblem("apple-encrypted");
    this.isRunning = false;
    return { ...this.errorResult(APPLE_ENCRYPTED_BACKUP_MESSAGE), appleEncryptedBackup: true };
  }

  /**
   * Create an error result
   */
  /**
   * BACKLOG-3816: a cancel noticed during pre-flight ends the frame at once. The run
   * row closes now (at the cancel, not after the remaining checks). If a newer frame
   * already owns the orchestrator, this frame touches nothing shared.
   */
  private endCancelledPreflight(
    signal: AbortSignal,
    step: string,
    message: string = "Sync cancelled by user",
  ): SyncResult {
    log.info("[DeviceSyncOrchestrator] Sync cancelled during pre-flight; stopping", { step });
    if (this.abortController?.signal !== signal) {
      return {
        success: false,
        messages: [],
        contacts: [],
        conversations: [],
        error: message,
        duration: Date.now() - this.startTime,
      };
    }
    this.isRunning = false;
    return this.errorResult(message);
  }

  private errorResult(error: string, errorCode?: BackupErrorCode): SyncResult {
    // BACKLOG-2898: close the timeline on every failure and cancel path.
    // The guard distinguishes the ONE reentrant caller ("Sync already in
    // progress", reached while isRunning is still true for the OTHER sync)
    // from genuine terminations, which all clear isRunning first.
    if (!this.isRunning) {
      // BACKLOG-3598: an app quit is a cancel, whatever words the error carries.
      syncTimeline.endSync(
        this.stoppedForQuit || /cancelled/i.test(error) ? "cancelled" : "error",
      );
    }

    return {
      success: false,
      messages: [],
      contacts: [],
      conversations: [],
      error,
      duration: Date.now() - this.startTime,
      ...(errorCode ? { errorCode } : {}),
    };
  }
}

// Export singleton instance
export const deviceSyncOrchestrator = new DeviceSyncOrchestrator();
export default deviceSyncOrchestrator;
