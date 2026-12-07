/**
 * BACKLOG-4274 contract C2: the scheduler's ports and events.
 *
 * P1 owns this file. P2 implements `TextsCheck` (textsCheck.ts), P4 `EmailCheck`
 * (emailCheck.ts), P5a listens to the events. A consumer that needs a change
 * posts it on the item; P1 makes it.
 */
import type { PassOutcome } from "../cloudSync/runner";
import type { AutoLinkNewMessagesResult } from "../autoLinkService";
import type { ScopedLinkResult, StoredRows } from "./scopedLink";
import type { GateReason, GateState } from "../../types/ipc/window-api-background-sync";
import type { MacOSImportResult } from "../macOSMessagesImportService/types";

export type { StoredRows, ScopedLinkResult, GateReason, GateState };

/**
 * BACKLOG-4274 PR-C (M8): what a completed texts walk returned, in the fields the dashboard's
 * messages leg reads (SyncOrchestratorService). Reused as the leg's result only when the walk
 * completed for this user within max(checkMinutes, 5) minutes.
 */
export type TextsWalkSummary = Pick<
  MacOSImportResult,
  | "messagesImported"
  | "messagesSkipped"
  | "attachmentsImported"
  | "attachmentsUpdated"
  | "attachmentsSkipped"
  | "duration"
  | "totalAvailable"
  | "wasCapped"
  | "coveredCount"
  | "attachmentsRefusedForSpace"
>;

/** BACKLOG-4274 PR-C (M8): a full email check that reached the end of its precache. */
export interface EmailWalkSummary {
  /**
   * The run may stand in for the person's own precache: not cancelled, no deadline, no
   * `runFailed`, no mailbox skipped for back-off, every mailbox fetched with no error, and no
   * mailbox in a token pause after it (the reconnect prompt needs a person-started run).
   */
  reusable: boolean;
  fetched: number;
  stored: number;
}

export const NO_ROWS: StoredRows = Object.freeze({ messageIds: Object.freeze([]), emailIds: Object.freeze([]) }) as StoredRows;

export interface CheckRunOptions {
  /** Run the full walk (first check after the database opens, wake, every 60 min, or owed). */
  full: boolean;
  /** The held background run's signal (ImportLock.runBackground). A cancel arrives here. */
  signal: AbortSignal;
}

export interface TextsCheckResult {
  /** false: stub / not a Mac / feature not present. */
  available: boolean;
  /** busy = one of the existing in-process flags was set (the probe is P2's). */
  skipped: null | "busy" | "cancelled";
  stored: number;
  /** Includes rows whose NULL thread_id was repaired this run (S1). */
  storedRows: StoredRows;
  /** A full walk ran to its end (stored may be 0). The scheduler then runs the full link, unconditionally (C-LINK-4). */
  ranFullWalk: boolean;
  /** success && cancelled after the query phase counts as cancelled. */
  cancelled: boolean;
  /** The fast path hit its 2,000-row batch: the scheduler runs a full walk next tick. */
  batchFilled: boolean;
  /** A held row asks for one moved-up full walk (the D1 bound is P2's). */
  heldEscalation: boolean;
  /** BACKLOG-4274 PR-C (M8): set only when `ranFullWalk` (a completed, uncancelled walk). */
  walkSummary?: TextsWalkSummary;
}
export interface TextsCheck {
  run(userId: string, o: CheckRunOptions): Promise<TextsCheckResult>;
  /**
   * BACKLOG-4274 PR-C (M9): a person's completed delta walk counts as this user's walk. Sets the
   * fast-path mark to `seed` (MAX(ROWID) read BEFORE that walk) and drops held / released rows,
   * as a completed background walk does. Absent: the scheduler adopts nothing.
   */
  adoptWalk?(userId: string, seed: number): void;
}

export interface EmailCheckResult {
  available: boolean;
  skipped: null | "busy" | "offline" | "cancelled";
  stored: number;
  storedRows: StoredRows;
  full: boolean;
  /** BACKLOG-4274 PR-C (M8): set only by a full run that reached the end of its precache. */
  walkSummary?: EmailWalkSummary;
}
export interface EmailCheck {
  run(userId: string, o: CheckRunOptions): Promise<EmailCheckResult>;
}

/**
 * The linker, run inside the held background run with its signal (MF4). Both
 * stop between contact/deal pairs when the signal aborts; pairs not reached are
 * reported, and the scheduler then owes a full link for that user.
 */
export interface Linker {
  /** linkStoredRows: only the pairs whose contact matches a stored row. Rejects only when the pair selection fails. */
  scoped(userId: string, rows: StoredRows, signal: AbortSignal): Promise<ScopedLinkResult>;
  /** autoLinkNewMessagesForUser: every live pair. */
  full(userId: string, signal: AbortSignal): Promise<AutoLinkNewMessagesResult>;
}

export interface UploadKick {
  /** CloudSyncService.kick(): runs a pass when the upload timer exists; otherwise resolves null. */
  kick(): Promise<unknown>;
}

/** What the scheduler needs from the upload service beyond the kick. */
export interface UploadControl extends UploadKick {
  /** Never creates a timer (MF3). */
  setPassIntervalMs(ms: number): void;
}

export type ObservedOutcome = Exclude<PassOutcome, "queued">;
export type PassOutcomeEvent = { kind: "summary"; outcome: ObservedOutcome } | { kind: "thrown" };

/** An ensureInstall rebind turns EVERY user off (cloudSyncDbService.ts ensureInstall), so the event is a union. */
export type CloudSyncLocalOffEvent =
  | { scope: "user"; userId: string; cause: "turn_off" }
  | { scope: "all"; cause: "install_rebound" };

export interface BackgroundSyncEvents {
  onPassOutcome(l: (e: PassOutcomeEvent) => void): () => void;
  onGateChanged(l: (g: GateState) => void): () => void;
  onCloudSyncLocalOff(l: (e: CloudSyncLocalOffEvent) => void): () => void;
}
