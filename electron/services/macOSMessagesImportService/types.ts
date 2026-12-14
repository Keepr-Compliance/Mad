/**
 * macOS Messages Import Service - Types
 * Type definitions and constants used across the import service sub-modules.
 * Extracted from macOSMessagesImportService.ts for maintainability.
 */

// BACKLOG-2832: ONE definition of the progress phase, shared with the IPC
// contract, the preload bridge and the renderer.
import type { ImportPhase } from "../../types/ipc/importPhase";

// ============================================
// EXPORTED TYPES (public API)
// ============================================

/**
 * Filter options for message import (TASK-1952)
 * Controls which messages are imported based on date range and count cap
 */
export interface MessageImportFilters {
  lookbackMonths?: number | null; // null = all time
  maxMessages?: number | null; // null = unlimited
  /**
   * BACKLOG-2276: Audit-period start date (ISO string or Date). When set, the
   * import lower bound reaches back to at least this date so a wide audit period
   * is not silently truncated by `lookbackMonths`. Derived from the same source
   * of truth the email fetch uses (transaction started_at/created_at).
   */
  auditPeriodStart?: Date | string | null;
  /**
   * BACKLOG-2743: Import message TEXT ONLY, copying no attachment files. This is
   * the escape hatch offered when the attachment estimate exceeds free disk
   * space — the text of even a very large library is a fraction of the size of
   * its attachments, so "narrower window" and "without attachments" are the two
   * ways through a refusal. Defaults to false (attachments are imported).
   */
  skipAttachments?: boolean;
}

/**
 * BACKLOG-2743: Why an import copied no attachments despite finding some.
 * Present on MacOSImportResult when the pre-flight space check refused.
 */
export interface AttachmentsRefusedForSpace {
  /** Bytes the attachment copy would have needed. */
  estimatedBytes: number;
  /** Bytes actually available to the app (df-equivalent). */
  availableBytes: number;
  /** Attachments that were left uncopied. */
  attachmentCount: number;
  /** BACKLOG-2882: free space kept on top of the estimate. */
  headroomBytes?: number;
  /** BACKLOG-2882: estimate + headroom — the figure that was compared. */
  requiredBytes?: number;
}

/**
 * BACKLOG-2870: why an import refused to start, or stopped, for disk space.
 *
 * Distinct from `AttachmentsRefusedForSpace`, which is a PARTIAL outcome — the
 * messages imported and only the attachment copy stood down. This one means the
 * import produced NOTHING, either because the pre-flight refused it before the
 * first write or because the volume filled underneath it mid-run.
 */
export interface ImportRefusedForDiskSpace {
  /** Bytes the import needed free (`DISK_SPACE_THRESHOLDS.messagesImport`). */
  requiredBytes: number;
  /** Bytes actually available (`bavail`), or null when it could not be read. */
  availableBytes: number | null;
  /**
   * Local Time Machine snapshots holding purgeable space, or null when the count
   * could not be read. NEVER a byte figure — see `utils/localSnapshots.ts`.
   */
  snapshotCount: number | null;
  /**
   * `"before"` — refused up front; nothing was written, not even a staging table.
   * `"during"` — the pre-flight passed and the disk filled mid-run anyway.
   */
  phase: "before" | "during";
}

/**
 * BACKLOG-4274 P2: how a run was started. Every existing caller passes none,
 * which is today's interactive import.
 */
export interface ImportRunOptions {
  /**
   * Started by the background scheduler, not by the person. A background run
   * neither consumes nor clears a cancel the person armed before a run started
   * (`requestCancellation()` with no run in flight): that cancel is theirs, and
   * it waits for their next import.
   */
  background?: boolean;
  /**
   * Cancels THIS run only. Aborting it aborts the run's own controller; after
   * the run has returned it does nothing (the listener is removed), so it can
   * never cancel a later run. Never goes through `requestCancellation()`.
   */
  signal?: AbortSignal;
  /**
   * BACKLOG-4274: read one page above this mark instead of walking the window
   * (the background texts check). Never combined with a force re-import.
   */
  fast?: FastPathRequest;
  /**
   * BACKLOG-4274 X5: called after each committed 100-row batch with the ids of
   * the rows that batch stored or put into their conversation. Rows committed
   * before a failure are therefore reported even when the run fails.
   */
  sink?: (batch: { messageIds: string[] }) => void;
  /**
   * BACKLOG-4274 PR-C (M9, should-fix 4): read `MAX(ROWID)` BEFORE this interactive delta walk, as a
   * background walk does, and return it as `seedMaxRowId`. Passed only while the background check's gate
   * is S-RUN for this user, so the walk can be adopted as the check's walk. Ignored for a force re-import
   * and a fast page.
   */
  readSeed?: boolean;
}

/** BACKLOG-4274: what the texts check asks of one fast run. */
export interface FastPathRequest {
  /** Every ROWID at or below the mark is stored, present or skipped by rule. */
  afterRowId: number;
  /**
   * Held ROWIDs whose one moved-up full walk has been asked for (D1): they are
   * now skipped by rule, so the mark may pass them (the hourly walk stores them).
   */
  releasedRowIds?: ReadonlySet<number>;
}

/** BACKLOG-4274: the state of one chat.db ROWID after a fast run's store. */
export type FastRowState = "stored" | "present" | "skipped" | "held" | "failed";

/** BACKLOG-4274: what one fast run read and where its mark may move. */
export interface FastPathOutcome {
  /** The mark the run started from. */
  mark: number;
  /** `MAX(ROWID)` of chat.db's message table, read first. */
  maxRowId: number;
  /** The mark this run allows; applied by the caller only after `success && !cancelled`. */
  nextMark: number;
  /** Rows the page returned (join rows included). */
  rowsRead: number;
  stored: number;
  present: number;
  skipped: number;
  held: number;
  failed: number;
  /** Held or failed ROWIDs, ascending (the mark stops below the first). */
  blockedRowIds: number[];
  /** The page hit its limit, or chat.db shrank below the mark: a full walk is wanted. */
  batchFilled: boolean;
  /** `MAX(ROWID)` was below the mark (rows deleted, or a restored Messages database). */
  shrunk: boolean;
}

/** BACKLOG-4274: what the store stages need to know about the run they belong to. */
export interface StoreRunContext {
  /** BACKLOG-4274: a fast run — dedup over the page only, rows with no chat link held. */
  fast?: { releasedRowIds?: ReadonlySet<number> };
  /** BACKLOG-4274 X5: see `ImportRunOptions.sink`. */
  sink?: (batch: { messageIds: string[] }) => void;
  /** BACKLOG-4274: the attachment stage looks up stored messages for these GUIDs only. */
  existingScope?: readonly string[];
  /** This run's signal (never `this.abortController`, which a later run may own). */
  signal?: AbortSignal;
  /**
   * BACKLOG-4274 S1: the GUIDs the missing-thread repair may consider; omitted =
   * every thread-less macOS text of the user (the full walk).
   */
  repairScope?: readonly string[];
}

/** What `storeMessages` returns. */
export interface StoreMessagesResult {
  stored: number;
  skipped: number;
  retagged: number;
  nullThreadIdCount: number;
  /** BACKLOG-4274 S1: stored texts put into their conversation this run. */
  threadsRepaired: number;
  messageIdMap: Map<string, string>;
  /** BACKLOG-4274 S1: their GUIDs, in commit order. */
  repairedGuids: string[];
  /** BACKLOG-4274: per chat.db ROWID, on a fast run only. */
  rowStates?: Map<number, FastRowState>;
}

/**
 * Result of importing macOS messages
 */
export interface MacOSImportResult {
  success: boolean;
  messagesImported: number;
  messagesSkipped: number;
  /** BACKLOG-4274 S1: stored texts put into their conversation by this run (delta imports). */
  threadsRepaired?: number;
  /** BACKLOG-4274: a fast run's outcome (only when `ImportRunOptions.fast` was given). */
  fastPath?: FastPathOutcome;
  /**
   * BACKLOG-4274: `MAX(ROWID)` read right after chat.db opened, before the walk —
   * a background full run only. The caller's mark seed (applied only after
   * `success && !cancelled`).
   */
  seedMaxRowId?: number | null;
  attachmentsImported: number;
  attachmentsUpdated: number; // TASK-1122: Count of attachments with updated message_id after re-sync
  attachmentsSkipped: number;
  duration: number;
  error?: string;
  /** Total messages available for the date range (before cap) */
  totalAvailable?: number;
  /** True when maxMessages cap truncated results */
  wasCapped?: boolean;
  /**
   * BACKLOG-2794: what this run's plan ADMITS — every protected message plus
   * the newest N of the remainder (`AdmittedMessageSet.targetMessageCount`).
   *
   * This is the number a sentence about exclusion has to subtract, and it is
   * NOT `messagesImported`. A delta import does not re-download what the store
   * already holds, so what a run FETCHES and what the window COVERS are
   * different quantities: the founder's restore fetched 48,781 of the 62,824 it
   * admitted, and the orchestrator's `totalAvailable - messagesImported` told
   * him 659,619 messages had been excluded when the true figure was 645,576
   * (`a14b3a82`). The 14,042 messages he already had were counted as left out.
   *
   * Carried on the result rather than re-derived by the consumer because it is
   * a fact about THIS run: re-resolving it from the resolver afterwards reads a
   * window that may have moved since the run began. It is the same value the
   * selection-time estimate returns as `filteredCount`
   * (`getAvailableMessageCount`), so the dashboard and the Settings panel
   * cannot quote different admitted counts.
   */
  coveredCount?: number;
  /**
   * BACKLOG-2794: this request was refused because another import owns the
   * service — nothing was attempted, and nothing failed.
   *
   * A structured flag, not a message to match on. The orchestrator turns any
   * `success: false` into a throw, which painted a red "Import failed" pill and
   * escalated the whole run to "Sync Completed with Errors" with a support-
   * ticket link: one collision defaming a sync in which everything else worked.
   * More reachable since PR #2343 promoted the transaction trigger, whose runs
   * collide with a user's own by construction.
   *
   * Consumers coalesce on this flag — the messages work is already in flight,
   * so this leg is neither an error nor a result to report.
   */
  alreadyInProgress?: boolean;
  /**
   * BACKLOG-4274 P3: set with `alreadyInProgress` when the run holding the service
   * is a background check (not another interactive import).
   */
  heldByBackground?: true;
  /**
   * BACKLOG-4274 P3: a click waited for a background check, the check did not stop,
   * and the service still refused. `success` is false and `alreadyInProgress` is NOT
   * set, so the orchestrator never coalesces it as done. `error` carries the
   * placeholder the person sees (S1).
   */
  busyBackground?: true;
  /**
   * BACKLOG-2743: Set when the pre-flight free-space check refused the
   * attachment copy. The messages themselves ARE imported (this is why the
   * result still reports success) — only the attachment files were skipped.
   */
  attachmentsRefusedForSpace?: AttachmentsRefusedForSpace;
  /**
   * BACKLOG-2870: the whole import was refused or stopped for disk space.
   *
   * Carried as structured data rather than left to `error` text so the renderer
   * can present it as a capacity refusal — the founder's run surfaced SQLite's
   * raw `database or disk is full`, which told him nothing he could act on and
   * which he did not believe.
   */
  refusedForDiskSpace?: ImportRefusedForDiskSpace;
  /** BACKLOG-2743: True when the user chose to import without attachments. */
  attachmentsSkippedByChoice?: boolean;
  /**
   * BACKLOG-2748: the user cancelled this run from the UI.
   *
   * A cancel is NOT a failure and NOT a normal finish. For a DELTA import the
   * messages stored before the stop are real and are kept, so
   * `messagesImported` is a genuine partial count. Without this discriminator
   * the two outcomes are indistinguishable at the boundary — a mid-import
   * cancel returned `success: true` with a partial count, and the UI reported
   * it as "Successfully imported N new messages" for a run the user stopped.
   *
   * For a FORCE re-import the run is atomic (BACKLOG-2775) and a cancel keeps
   * NOTHING — see `rolledBack`.
   *
   * Consumers must branch on this flag rather than parsing `error` text.
   */
  cancelled?: boolean;
  /**
   * BACKLOG-2775: the force re-import was rolled back; the message store is
   * exactly as it was before the run started.
   *
   * The force path clears every existing macOS message before re-importing.
   * Until this flag existed that clear committed on its own, so an interruption
   * between the clear and the end of the import left the store EMPTY: the
   * founder cancelled ~1s into a force re-import and lost 162,961 messages to a
   * 35s delete that had already committed, with 0 imported.
   *
   * The clear and the re-import now share one transaction, so any interruption
   * (cancel, crash, power loss) restores the prior rows. When this flag is set
   * every count on this result is 0 BY CONSTRUCTION — nothing was written — and
   * the UI must say "nothing changed", never "N messages were imported before
   * cancellation".
   *
   * Scope: the FORCE path only. Delta imports keep their per-batch commits, so
   * cancelling one keeps its partial progress and leaves this flag unset.
   */
  rolledBack?: boolean;
}

/**
 * Progress callback for import operations
 */
export type ImportProgressCallback = (progress: {
  phase: ImportPhase;
  current: number;
  total: number;
  percent: number;
}) => void;

/**
 * Attachment info returned from database (TASK-1012)
 */
export interface MessageAttachment {
  id: string;
  message_id: string;
  filename: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  storage_path: string | null;
}

// ============================================
// INTERNAL TYPES (used by import service)
// ============================================

/**
 * Raw message from macOS Messages database
 */
export interface RawMacMessage {
  id: number;
  guid: string;
  text: string | null;
  attributedBody: Buffer | null;
  date: number; // Mac timestamp (nanoseconds since 2001-01-01)
  is_from_me: number;
  handle_id: string | null;
  service: string | null;
  chat_id: number;
  cache_has_attachments: number;
  /**
   * BACKLOG-2262/2280: Tapback/reaction association type. NULL for normal
   * messages; 2000–2005 = reaction added, 3000–3005 = reaction removed. As of
   * BACKLOG-2280 reaction rows ARE imported (stored as ordinary messages rows
   * with associated_message_type/guid populated) and attached at render time —
   * they are NO LONGER excluded at the SQL level.
   */
  associated_message_type: number | null;
  /**
   * BACKLOG-2280: Apple part-guid of the message a tapback targets
   * (`p:<index>/<guid>` or `bp:<guid>`). NULL for normal messages. Normalized to
   * the bare parent guid (see reactionUtils.normalizeAssociatedGuid) before it is
   * stored in messages.associated_message_guid.
   */
  associated_message_guid: string | null;
}

/**
 * Chat member info from chat_handle_join
 */
export interface ChatMemberRow {
  chat_id: number;
  handle_id: string;
}

/**
 * Chat account info - maps chat to user's identifier (phone/Apple ID)
 */
export interface ChatAccountRow {
  chat_id: number;
  account_login: string | null;
}

/**
 * Raw attachment from macOS Messages database (TASK-1012)
 */
export interface RawMacAttachment {
  attachment_id: number;
  message_id: number;
  message_guid: string;
  guid: string;
  filename: string | null;
  mime_type: string | null;
  transfer_name: string | null;
  total_bytes: number;
  is_outgoing: number;
}

// ============================================
// CHUNKED PROCESSING TYPES (TASK-2047)
// ============================================

/**
 * Options for chunked message processing (TASK-2047)
 * Controls batch size, progress reporting, and cancellation
 */
export interface ChunkedProcessingOptions {
  /** Number of items to process per batch before yielding to event loop (default: 500) */
  batchSize?: number;
  /** Progress callback: (currentBatch, totalBatches) */
  onProgress?: (current: number, total: number) => void;
  /** AbortSignal for clean cancellation */
  abortSignal?: AbortSignal;
}

/**
 * Result from chunked processing (TASK-2047)
 */
export interface ChunkedProcessingResult<T> {
  /** All processed results */
  results: T[];
  /** Whether processing was cancelled before completion */
  wasCancelled: boolean;
  /** Number of batches processed */
  batchesProcessed: number;
  /** Total number of batches */
  totalBatches: number;
}

// ============================================
// CONSTANTS
// ============================================

// Input validation constants
export const MAX_MESSAGE_TEXT_LENGTH = 100000; // 100KB - truncate extremely long messages
export const MAX_HANDLE_LENGTH = 500; // Phone numbers, emails, etc.
export const MAX_GUID_LENGTH = 100; // Message GUID format
export const BATCH_SIZE = 100; // Messages per batch - small batches yield frequently for UI responsiveness
export const YIELD_INTERVAL = 1; // Yield every batch for UI responsiveness
export const MIN_QUERY_BATCH_SIZE = 10000; // Minimum query batch size

// TASK-2047: Chunked processing constants
export const TEXT_EXTRACTION_YIELD_INTERVAL = 50; // Yield to event loop every N message text extractions
export const PROGRESS_REPORT_INTERVAL = 10; // Report progress every N batches during import phase

// Attachment constants (TASK-1012, expanded TASK-1122 to include videos)
export const SUPPORTED_IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".gif", ".heic", ".webp", ".bmp", ".tiff", ".tif"];
export const SUPPORTED_VIDEO_EXTENSIONS = [".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"];
export const SUPPORTED_AUDIO_EXTENSIONS = [".mp3", ".m4a", ".aac", ".wav", ".caf"]; // caf = Core Audio Format (iOS voice messages)
export const SUPPORTED_DOCUMENT_EXTENSIONS = [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".rtf"];
export const ALL_SUPPORTED_EXTENSIONS = [
  ...SUPPORTED_IMAGE_EXTENSIONS,
  ...SUPPORTED_VIDEO_EXTENSIONS,
  ...SUPPORTED_AUDIO_EXTENSIONS,
  ...SUPPORTED_DOCUMENT_EXTENSIONS,
];
export const MAX_ATTACHMENT_SIZE = 100 * 1024 * 1024; // 100MB max per attachment (increased for videos)
export const ATTACHMENTS_DIR = "message-attachments"; // Directory name in app data

// BACKLOG-2262/2280: Tapback/reaction association-type band.
// message.associated_message_type in [MIN, MAX] identifies a reaction row
// (2000–2005 = reaction added, 3000–3005 = reaction removed).
//
// BACKLOG-2280 CHANGE: reactions are now IMPORTED (stored as ordinary messages
// rows with associated_message_type/guid populated) and attached to their parent
// at render time, rather than excluded at the SQL level. The band is still used
// to ROUTE reaction rows (bypass the empty-content retention filter) in
// storeMessages and to build the local display-exclusion clauses. Mirrored in
// electron/utils/reactionUtils.ts (REACTION_TYPE_BAND_MIN/MAX).
export const REACTION_ASSOCIATED_TYPE_MIN = 2000;
export const REACTION_ASSOCIATED_TYPE_MAX = 3005;
