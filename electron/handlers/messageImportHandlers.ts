// ============================================
// MESSAGE IMPORT IPC HANDLERS
// Handles: messages:import-macos, messages:get-import-count, messages:get-attachments
// ============================================

import { ipcMain } from "electron";
import { MESSAGE_IMPORT_SUMMARY_SQL } from "../services/db/messageImportStatsSql";
import type { MessageSourceStats } from "../services/db/messageSourceStatsDb";
import { queryContacts, DedicatedWorkerError } from "../workers/contactWorkerPool";
import type { IpcMainInvokeEvent } from "electron";
import * as Sentry from "@sentry/electron/main";
import logService from "../services/logService";
import databaseService from "../services/databaseService";
import macOSMessagesImportService from "../services/macOSMessagesImportService";
import { refreshMessageRecencyAfterImport } from "../services/messageRecencyRefresh";
import { autoLinkNewMessagesForUser, expandAttachedThreadsForUser } from "../services/autoLinkService";
import {
  resolveLookbackMonths,
  DEFAULT_LOOKBACK_MONTHS,
} from "../services/macOSMessagesImportService/importHelpers";
// BACKLOG-2772: the ONE assembler + resolver every import entry point calls.
// BACKLOG-2749: `computeEffectiveImportWindow`, `computeEarliestAuditStart` and
// `readNonRejectedTransactions` are gone from this file — the effective-window
// label reads the plan now, so the last copy of that assembly is DELETED here
// rather than left unused.
import {
  resolveImportPlanForUser,
  resolveImportPlanFromFilters,
  loadStoredImportFilters,
} from "../services/importPlanInputs";
import type { StoredImportFilters } from "../services/importPlan";
import { wrapHandler } from "../utils/wrapHandler";
import type {
  MacOSImportResult,
  ImportProgressCallback,
} from "../services/macOSMessagesImportService";
import type { EffectiveImportWindow } from "../services/macOSMessagesImportService/importHelpers";
// BACKLOG-2743: shared selection-time estimate shape (attachment bytes + disk verdict).
import type {
  MessageImportCountResult,
  RecommendedImportRange,
} from "../types/ipc/window-api-messages";
// BACKLOG-2748: ONE spelling of the cancel channel, shared with the preload bridge.
import { MESSAGES_IMPORT_CANCEL_CHANNEL } from "../types/ipc/messageChannels";
import { getTextAttachmentData } from "../services/textAttachmentDataService";
import type { MessageAttachmentMeta, TextAttachmentDataResult } from "../types/ipc/common";

import { sendToMainWindow } from "../windowRegistry";
import { handleBusy } from "../utils/busyIpc";
import { recordMacImportRun } from "../services/macImportMarker";
import { cancelInteractiveWaiters, waitForBackground } from "../services/backgroundSync/interactiveWait";
import { installedInteractiveWalkPort, interactiveWalkGateRunsFor } from "../services/backgroundSync/interactiveWalkPort";
import type { TextsWalkSummary } from "../services/backgroundSync/ports";

/**
 * BACKLOG-4274 P3: the error (and the orchestrator's warning) when a click waited for a
 * background check, the check did not stop, and the service still refused. The wording is approved.
 */
export const BUSY_TEXTS_MESSAGE = "Keepr is checking your texts in the background. Try again in a minute.";

/**
 * Attachment info with base64 data for IPC transfer (TASK-1012)
 */
interface MessageAttachmentInfo {
  id: string;
  message_id: string;
  filename: string;
  mime_type: string | null;
  file_size_bytes: number | null;
  data: string | null;
}

// Track registration to prevent duplicate handlers
let handlersRegistered = false;

// TASK-1710: Track import start time for elapsed time calculation
let importStartTime: number | null = null;

/**
 * Register message import IPC handlers
 */

/**
 * BACKLOG-2749: the dialog's recommendation, computed WITH the estimate.
 *
 * The founder saw the cost of computing it later: "the Change the time range
 * button takes a sec to load". The mechanism was already right — each candidate
 * range is ASKED for its own count, never scaled proportionally from another's,
 * because messages are not spread evenly across months and a proportional guess
 * names a range that does not fit. It was simply happening after the click.
 *
 * So the same work moves ahead of the click, and only where it is needed:
 *
 *   - Nothing runs unless the cap is actually exceeded. A selection that fits
 *     pays nothing, which is every user who never sees this dialog.
 *   - Largest-first with an early return, so the common case is one extra
 *     count rather than six.
 *   - A candidate that is not NARROWER than the current selection is skipped:
 *     counts grow with range length, so a longer range cannot rescue a
 *     selection that is already over the cap. This is what stops an over-cap
 *     "Last 3 months" from querying all six presets to learn nothing.
 *
 * Each candidate goes through `resolveImportPlanForUser` exactly as the
 * selection did, so a candidate's count is the count of the plan that would
 * really run for it — audit spans, Cap' and all.
 *
 * @returns the largest narrower range that fits, or `null` when none does.
 *   `null` is an ANSWER, not a failure: it is the founder's hiding rule (when
 *   deal audit periods force the window open, nothing shorter helps).
 */
const RECOMMENDATION_PRESETS = [24, 18, 12, 9, 6, 3] as const;

async function resolveRecommendedRange(
  userId: string,
  selection: StoredImportFilters | undefined,
  cap: number | null,
  windowCount: number | undefined
): Promise<RecommendedImportRange | null> {
  if (cap === null || windowCount === undefined || windowCount <= cap) {
    return null;
  }

  for (const months of RECOMMENDATION_PRESETS) {
    const candidatePlan = await resolveImportPlanForUser({
      userId,
      mode: "delta",
      selectionOverride: { ...(selection ?? {}), lookbackMonths: months },
    });
    const counts =
      await macOSMessagesImportService.getAvailableMessageCount(candidatePlan);
    if (!counts.success) continue;

    const candidateCount = counts.windowCount ?? counts.count;
    if (candidateCount === undefined) continue;
    // Not narrower than what the user already has — a longer range cannot
    // rescue an over-cap selection, and offering it would be nonsense.
    if (candidateCount >= windowCount) continue;
    if (candidateCount <= cap) {
      return { lookbackMonths: months, windowCount: candidateCount };
    }
  }

  return null;
}

export function registerMessageImportHandlers(): void {
  // Prevent double registration
  if (handlersRegistered) {
    logService.warn(
      "Message import handlers already registered, skipping duplicate registration",
      "MessageImportHandlers"
    );
    return;
  }
  handlersRegistered = true;

  /**
   * Import messages from macOS Messages app
   * IPC: messages:import-macos
   *
   * @param userId - The user ID to associate messages with
   * @param forceReimport - If true, delete existing messages first
   * @returns Import result with counts and status
   */
  handleBusy(
    "messages:import-macos",
    async (
      _event: IpcMainInvokeEvent,
      userId: string,
      forceReimport = false,
      // BACKLOG-4274 PR-C (M8): "auto" only from the dashboard's automatic sync. Anything else is a click.
      origin?: unknown
    ): Promise<MacOSImportResult> => {
      // BACKLOG-551: Verify user exists in database (ID may have been migrated)
      //
      // BACKLOG-3254: an id that is not in `users_local` ends the call. The
      // second lookup that used to run here — and hand this import a different
      // id to write under — is DELETED, not disabled. The terminal branch below
      // already existed for the empty-database case and is now the only outcome
      // for an id this database cannot confirm.
      //
      // Unlike `getValidUserId`, this path has no falsy guard, so an absent or
      // empty id ends here too. That is safe as written: every renderer entry
      // reaches this channel with a signed-in user's id
      // (`AppModals` -> `Settings` -> `MacOSMessagesImportSettings` ->
      // `requestSync` -> `SyncOrchestratorService`, and `useAutoRefresh`, which
      // returns early without one).
      const validUserId = userId;
      const userExists = await databaseService.getUserById(userId);
      if (!userExists) {
        logService.warn("[MessageImport] User ID is not present in users_local; no import started", "MessageImportHandlers", {
          providedId: userId ? userId.substring(0, 8) + "..." : "(none)",
        });
        return {
          success: false,
          messagesImported: 0,
          messagesSkipped: 0,
          attachmentsImported: 0,
          attachmentsUpdated: 0,
          attachmentsSkipped: 0,
          duration: 0,
          error: "No valid user found in database",
        };
      }

      // BACKLOG-4274 PR-C (M8): the automatic launch sync reuses the background check's walk when it
      // COMPLETED for this user within max(checkMinutes, 5) min and timing is not Off. Before the wait:
      // a reuse never waits for, and never aborts, a running check. Otherwise today's path below.
      if (origin === "auto" && forceReimport !== true) {
        let reused: TextsWalkSummary | null = null;
        try {
          reused = installedInteractiveWalkPort()?.reusableWalk(validUserId, "texts") ?? null;
        } catch (reuseError) {
          // A throwing port read means "nothing to reuse": the import below runs as before.
          logService.debug("[BACKLOG-4274] reading the background check's walk threw; importing as before", "MessageImportHandlers", {
            code: reuseError instanceof Error ? reuseError.name : "unknown",
          });
          reused = null;
        }
        if (reused) {
          logService.info("macOS Messages launch sync: the background check's completed walk is reused", "MessageImportHandlers");
          return { success: true, ...reused };
        }
      }

      // BACKLOG-4274 P3: wait for a running background check instead of being refused by it.
      // After the user check, so a click for an unknown user aborts nothing. The plan is built AFTER
      // the wait (PR-B review SF1), so preferences changed during the wait reach this import.
      const wait = await waitForBackground("texts", validUserId);
      if (wait.result === "cancelled") {
        logService.info("macOS Messages import cancelled while waiting for a background check", "MessageImportHandlers");
        // Nothing ran. `rolledBack` only for a Force re-import: the panel words that case
        // "Re-import cancelled. Nothing changed"; a plain Import reads as "Import cancelled."
        return {
          success: false,
          messagesImported: 0,
          messagesSkipped: 0,
          attachmentsImported: 0,
          attachmentsUpdated: 0,
          attachmentsSkipped: 0,
          duration: 0,
          error: "Import cancelled",
          cancelled: true,
          ...(forceReimport ? { rolledBack: true } : {}),
        };
      }
      // M4: on "timeout" the importer is called WITHOUT a lease; the service resets a hung run.
      const lease = wait.result === "ok" ? wait.lease : null;

      // BACKLOG-2772: ONE resolver decides what this run fetches.
      //
      // Everything that used to happen here — loading the preference object,
      // resolving `lookbackMonths`, collapsing `maxMessages` with `??`
      // (BACKLOG-2733), running a non-rejected-transaction query and folding the
      // earliest audit start into an `auditPeriodStart` field — is DELETED, not
      // moved behind a flag. It lives in `resolveImportPlanForUser`, which the
      // estimate channel and the transaction trigger call as well, so the three
      // can no longer reach different answers from the same stored state.
      //
      // D2': the button chooses the processing MODE and nothing else. Both modes
      // cover the same window — "force re-import will always cover the whole
      // window... it's more about the processing of msgs" (founder, 2026-08-20).
      // SF1: a throw while planning must not keep the lease (it would hold off background checks).
      let plan: Awaited<ReturnType<typeof resolveImportPlanForUser>>;
      // BACKLOG-4274 PR-C (M9): this walk may count as the background check's walk only with a lease,
      // as a delta walk, under the gate for this user, with filters from a SUCCESSFUL read (a failed
      // read falls back to the defaults, a narrower window than the check's). Then the seed is read.
      let readSeed = false;
      try {
        const adoptable =
          wait.result === "ok" && !forceReimport && interactiveWalkGateRunsFor(validUserId);
        if (adoptable) {
          // ONE read, as `resolveImportPlanForUser` makes; only its failure is told apart from the no-filters case.
          let storedFilters: StoredImportFilters | null = null;
          try {
            storedFilters = await loadStoredImportFilters(validUserId, { failOnError: true });
            readSeed = true;
          } catch (readError) {
            logService.warn(
              "Failed to load import filter preferences; falling back to the stored defaults",
              "MessageImportHandlers",
              { error: readError instanceof Error ? readError.message : String(readError) }
            );
          }
          plan = resolveImportPlanFromFilters({ userId: validUserId, mode: "delta", storedFilters });
        } else {
          plan = await resolveImportPlanForUser({
            userId: validUserId,
            mode: forceReimport ? "reprocess" : "delta",
          });
        }
        logService.info(
          `Starting macOS Messages import for user`,
          "MessageImportHandlers",
          {
            userId: validUserId,
            mode: plan.mode,
            fetchStartISO: plan.fetchStartISO,
            effectiveCap: plan.effectiveCap,
            protectedSpans: plan.protectedSpans.length,
            fetchAttachments: plan.fetchAttachments,
            overrides: plan.overrides.map((o) => o.kind),
          }
        );

        Sentry.addBreadcrumb({
          category: 'sync',
          message: 'macOS Messages import started',
          level: 'info',
          data: {
            syncType: 'messages',
            platform: 'macos',
            operation: 'messages-import',
            mode: plan.mode,
            effectiveCap: plan.effectiveCap,
            protectedSpanCount: plan.protectedSpans.length,
          },
        });
      } catch (planError) {
        lease?.release();
        throw planError;
      }

      // TASK-1710: Track import start time for elapsed time calculation
      importStartTime = Date.now();

      // Create progress callback that sends updates to renderer with elapsed time
      const onProgress: ImportProgressCallback = (progress) => {
        const elapsedMs = importStartTime ? Date.now() - importStartTime : 0;
        sendToMainWindow("messages:import-progress", {
          ...progress,
          elapsedMs,
        });
      };

      const walkStartedAt = importStartTime ?? Date.now();
      try {
        let result: MacOSImportResult;
        try {
          result = readSeed
            ? await macOSMessagesImportService.importMessages(validUserId, onProgress, plan, { readSeed: true })
            : await macOSMessagesImportService.importMessages(validUserId, onProgress, plan);
          // BACKLOG-4274 PR-C (M9): BEFORE the lease is released, so no check can start a second walk in
          // between. Only a completed, uncancelled delta walk with its seed.
          if (readSeed && result.success && !result.cancelled && plan.mode === "delta" && result.seedMaxRowId !== undefined) {
            try {
              installedInteractiveWalkPort()?.noteInteractiveWalk(validUserId, "texts", walkStartedAt, {
                seed: result.seedMaxRowId,
                stored: result.messagesImported,
              });
            } catch (adoptError) {
              logService.warn("Could not count the import as the background check's walk", "MessageImportHandlers", {
                code: adoptError instanceof Error ? adoptError.name : "unknown",
              });
            }
          }
        } finally {
          // Released when the import returns, before recency and the fire-and-forget link.
          lease?.release();
        }

        // BACKLOG-4274 P3 (M4): the wait timed out and the background check still holds the
        // service. Typed busy, never `alreadyInProgress` (the orchestrator would show "done").
        if (wait.result === "timeout" && !result.success && result.alreadyInProgress && result.heldByBackground) {
          logService.warn(
            "macOS Messages import refused: a background check did not stop in time",
            "MessageImportHandlers"
          );
          const { alreadyInProgress: _coalesce, heldByBackground: _owner, ...rest } = result;
          void _coalesce;
          void _owner;
          return { ...rest, success: false, busyBackground: true, error: BUSY_TEXTS_MESSAGE };
        }

        if (result.success) {
          // BACKLOG-3892 W1: when this completed run started = Mac's "last synced".
          // BACKLOG-4274 R7: only a run that reached its end. A stopped run keeps
          // its rows (recency and linking below still run for them).
          if (!result.cancelled) {
            recordMacImportRun(validUserId, importStartTime ?? Date.now());
          }
          Sentry.addBreadcrumb({
            category: 'sync',
            message: 'macOS Messages import completed',
            level: 'info',
            data: {
              syncType: 'messages',
              platform: 'macos',
              operation: 'messages-import',
              messagesImported: result.messagesImported,
              messagesSkipped: result.messagesSkipped,
              duration: result.duration,
            },
          });

          logService.info(
            `macOS Messages import completed`,
            "MessageImportHandlers",
            {
              imported: result.messagesImported,
              skipped: result.messagesSkipped,
              duration: result.duration,
            }
          );

          // BACKLOG-3222: contact dates, phone_last_message and
          // external_contacts.last_message_at in ONE transaction (all or
          // nothing). A failure leaves all three as they were; the import
          // result itself is unchanged, and the next import retries.
          try {
            await refreshMessageRecencyAfterImport(validUserId);
          } catch (recencyError) {
            const workerFailure =
              recencyError instanceof DedicatedWorkerError ? recencyError.code : undefined;
            const errorMessage =
              recencyError instanceof Error ? recencyError.message : String(recencyError);
            logService.warn(
              `Failed to refresh message recency after import (nothing written): ${errorMessage}`,
              "MessageImportHandlers",
              { workerFailure: workerFailure ?? null }
            );
            Sentry.captureException(recencyError, {
              tags: {
                sync_type: "message_import",
                operation: "message-recency-refresh",
                ...(workerFailure ? { worker_failure: workerFailure } : {}),
              },
              level: "warning",
              extra: {
                handler: "messages:import-macos",
                error_message: errorMessage,
              },
            });
          }

          // BACKLOG-1546: Auto-link newly imported messages to transactions
          // Fire-and-forget — don't block the import response
          if (result.messagesImported > 0) {
            autoLinkNewMessagesForUser(validUserId)
              .catch((autoLinkError) => {
                logService.warn(
                  `Post-import auto-link failed: ${autoLinkError instanceof Error ? autoLinkError.message : "Unknown"}`,
                  "MessageImportHandlers"
                );
              })
              // BACKLOG-2285: After auto-link, expand attached conversations so
              // backfilled/older messages (imported by the widened audit window)
              // are picked up in already-attached threads. Runs even if auto-link
              // rejected, and stays fire-and-forget.
              .finally(() => {
                expandAttachedThreadsForUser(validUserId).catch((expandError) => {
                  logService.warn(
                    `Post-import attached-thread expansion failed: ${expandError instanceof Error ? expandError.message : "Unknown"}`,
                    "MessageImportHandlers"
                  );
                });
              });
          }
        } else if (result.refusedForDiskSpace?.phase === "before") {
          // BACKLOG-2883: a pre-flight refusal wrote nothing. It is an expected
          // outcome, not a failure, and is logged as one.
          logService.warn(
            `macOS Messages import refused for disk space (nothing written): ${result.error}`,
            "MessageImportHandlers"
          );
        } else {
          logService.error(
            `macOS Messages import failed: ${result.error}`,
            "MessageImportHandlers"
          );
        }

        return result;
      } catch (error) {
        const errorMessage =
          error instanceof Error ? error.message : "Unknown error";
        logService.error(
          `macOS Messages import error: ${errorMessage}`,
          "MessageImportHandlers"
        );
        Sentry.captureException(error, {
          tags: { sync_type: "message_import", platform: "macos" },
          extra: {
            handler: "messages:import-macos",
            operation: "import-messages",
            error_message: errorMessage,
          },
        });
        return {
          success: false,
          messagesImported: 0,
          messagesSkipped: 0,
          attachmentsImported: 0,
          attachmentsUpdated: 0,
          attachmentsSkipped: 0,
          duration: 0,
          error: errorMessage,
        };
      }
    }
  );

  /**
   * Get count of messages available for import from macOS Messages
   * TASK-1952: Supports optional filters parameter for filtered count
   * IPC: messages:get-import-count
   *
   * @param filters - Optional import filters (lookbackMonths, maxMessages)
   * @returns Count of available messages (total and optionally filtered)
   */
  ipcMain.handle(
    "messages:get-import-count",
    async (
      _event: IpcMainInvokeEvent,
      userId: string,
      selection?: StoredImportFilters
    ): Promise<MessageImportCountResult> => {
      logService.info(
        `Getting macOS Messages count`,
        "MessageImportHandlers",
        { selection }
      );

      try {
        // BACKLOG-2772/2760: the estimate resolves the SAME plan the button
        // will run, so the number on the screen and the number the import
        // enforces are the same decision object rather than two assemblies
        // racing each other.
        //
        // `selection` is the panel's current, not-yet-saved dropdown state,
        // layered over the stored preference by the assembler. That is a
        // legitimate per-entry-point difference and it lives in the REQUEST —
        // it is not a second filter. Mode is "delta": an estimate describes
        // what a fetch would cover, and under D2' both modes cover the same
        // window, so the estimate is mode-independent by construction.
        const plan = await resolveImportPlanForUser({
          userId,
          mode: "delta",
          selectionOverride: selection ?? null,
        });
        const counts =
          await macOSMessagesImportService.getAvailableMessageCount(plan);

        // BACKLOG-2749: carry the PLAN's own facts back with its counts.
        //
        // The one pre-import dialog states the cap, the coverage and the
        // deal-driven window stretch. Every one of those is a decision this
        // `plan` object already made; sending them means the dialog reads them
        // instead of reconstructing them from the counts, which is what the
        // founder saw fail — a header derived from the stored preference saying
        // "up to 50,000" above a line derived from the counts saying 62,823.
        //
        // Spread here rather than inside `getAvailableMessageCount`: that
        // function's job is to COUNT what a plan admits, and it takes the plan
        // as an input. Having it echo its own input back would make the service
        // the wire's assembler, which is the shape BACKLOG-2772 removed.
        // BACKLOG-2749: the recommendation travels WITH the counts, so the
        // dialog renders complete the instant it opens.
        const recommendedRange = await resolveRecommendedRange(
          userId,
          selection,
          plan.effectiveCap,
          counts.windowCount ?? counts.count
        );

        return {
          ...counts,
          plan: {
            effectiveCap: plan.effectiveCap,
            fetchStartISO: plan.fetchStartISO,
            overrides: plan.overrides,
          },
          recommendedRange,
        };
      } catch (error) {
        const errorMessage =
          error instanceof Error ? error.message : "Unknown error";
        logService.error(
          `Failed to get message count: ${errorMessage}`,
          "MessageImportHandlers"
        );
        Sentry.captureException(error, {
          tags: { sync_type: "message_import" },
          level: "warning",
          extra: {
            handler: "messages:get-import-count",
            error_message: errorMessage,
          },
        });

        return {
          success: false,
          error: errorMessage,
        };
      }
    }
  );

  /**
   * Get attachments for a single message with base64 data (TASK-1012)
   * IPC: messages:get-attachments
   *
   * @param messageId - The message ID to get attachments for
   * @returns Array of attachments with base64-encoded data
   */
  ipcMain.handle(
    "messages:get-attachments",
    async (
      _event: IpcMainInvokeEvent,
      messageId: string
    ): Promise<MessageAttachmentInfo[]> => {
      try {
        const attachments = macOSMessagesImportService.getAttachmentsByMessageId(messageId);
        return await Promise.all(
          attachments.map(async (att) => ({
            id: att.id,
            message_id: att.message_id,
            filename: att.filename,
            mime_type: att.mime_type,
            file_size_bytes: att.file_size_bytes,
            data: att.storage_path
              ? await macOSMessagesImportService.getAttachmentAsBase64(att.storage_path)
              : null,
          })),
        );
      } catch (error) {
        logService.error(
          `Failed to get attachments: ${error instanceof Error ? error.message : "Unknown"}`,
          "MessageImportHandlers"
        );
        Sentry.captureException(error, {
          tags: { sync_type: "message_import" },
          level: "warning",
          extra: {
            handler: "messages:get-attachments",
            error_message: error instanceof Error ? error.message : String(error),
          },
        });
        return [];
      }
    }
  );

  /**
   * Get attachments for multiple messages at once (TASK-1012)
   * IPC: messages:get-attachments-batch
   *
   * BACKLOG-3763: METADATA ONLY. This used to read every file of the
   * conversation on the main thread and return all of them as base64 in one
   * reply. The conversation view now asks for each image's bytes when it
   * scrolls into view, through `messages:get-attachment-data`.
   *
   * @param messageIds - Array of message IDs
   * @returns Record of message ID to attachment metadata
   */
  ipcMain.handle(
    "messages:get-attachments-batch",
    async (
      _event: IpcMainInvokeEvent,
      messageIds: string[]
    ): Promise<Record<string, MessageAttachmentMeta[]>> => {
      try {
        const attachmentsMap = macOSMessagesImportService.getAttachmentsByMessageIds(messageIds);
        const result: Record<string, MessageAttachmentMeta[]> = {};

        for (const [msgId, attachments] of attachmentsMap) {
          result[msgId] = attachments.map((att) => ({
            id: att.id,
            message_id: att.message_id,
            filename: att.filename,
            mime_type: att.mime_type,
            file_size_bytes: att.file_size_bytes,
          }));
        }

        return result;
      } catch (error) {
        logService.error(
          `Failed to get attachments batch: ${error instanceof Error ? error.message : "Unknown"}`,
          "MessageImportHandlers"
        );
        Sentry.captureException(error, {
          tags: { sync_type: "message_import" },
          level: "warning",
          extra: {
            handler: "messages:get-attachments-batch",
            error_message: error instanceof Error ? error.message : String(error),
          },
        });
        return {};
      }
    }
  );

  /**
   * BACKLOG-3763: one text attachment's bytes, by attachment id.
   * IPC: messages:get-attachment-data
   *
   * Takes an id, never a path. Served only for an attachment of a text owned
   * by the signed-in user; see textAttachmentDataService.
   */
  ipcMain.handle(
    "messages:get-attachment-data",
    async (
      _event: IpcMainInvokeEvent,
      attachmentId: unknown
    ): Promise<TextAttachmentDataResult> => {
      try {
        return await getTextAttachmentData(attachmentId);
      } catch (error) {
        logService.error(
          `Failed to get attachment data: ${error instanceof Error ? error.message : "Unknown"}`,
          "MessageImportHandlers"
        );
        Sentry.captureException(error, {
          tags: { sync_type: "message_import" },
          level: "warning",
          extra: { handler: "messages:get-attachment-data" },
        });
        return { success: false, reason: "not_found" };
      }
    }
  );

  /**
   * Repair attachment message_id mappings without full re-import.
   * IPC: messages:repair-attachments
   */
  ipcMain.handle(
    "messages:repair-attachments",
    async (): Promise<{
      total: number;
      repaired: number;
      orphaned: number;
      alreadyCorrect: number;
    }> => {
      logService.info("Repairing attachment mappings via IPC", "MessageImportHandlers");
      return macOSMessagesImportService.repairAttachmentMessageIds();
    }
  );

  /**
   * Reset import lock (for debugging stuck state)
   * IPC: messages:reset-import-lock
   */
  ipcMain.handle("messages:reset-import-lock", async (): Promise<void> => {
    logService.info("Resetting import lock via IPC", "MessageImportHandlers");
    macOSMessagesImportService.resetImportLock();
  });

  /**
   * Cancel the current import operation (TASK-1710)
   * IPC: messages:import-cancel
   * Uses ipcMain.on (not handle) since this is a one-way event
   *
   * BACKLOG-2748: from TASK-1710 until now nothing sent on this channel — the
   * handler and the service's cancellation flag were both live, and the import
   * progress UI had no control that reached them.
   */
  ipcMain.on(MESSAGES_IMPORT_CANCEL_CHANNEL, () => {
    logService.info("Import cancel requested via IPC", "MessageImportHandlers");
    // BACKLOG-4274 P3 (M11): a click waiting for a background check is the run the person is
    // cancelling. Flip it first; when one was flipped, do not arm a cancel for the next run
    // (a re-click within 10 s would be cancelled at once). A run already in flight still stops.
    const flipped = cancelInteractiveWaiters("texts");
    macOSMessagesImportService.requestCancellation(flipped > 0 ? { armIfIdle: false } : undefined);
  });

  /**
   * Get macOS messages import status (count and last import time)
   * IPC: messages:getImportStatus
   */
  ipcMain.handle(
    "messages:getImportStatus",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      userId: string
    ): Promise<{
      success: boolean;
      messageCount?: number;
      lastImportAt?: string | null;
      error?: string;
    }> => {
      // BACKLOG-615: Check if database is initialized before querying
      if (!databaseService.isInitialized()) {
        logService.info("[MessageImport] DB not initialized, returning empty import status (deferred DB init)", "MessageImportHandlers");
        return {
          success: true,
          messageCount: 0,
          lastImportAt: null,
        };
      }

      // BACKLOG-615: Verify user exists in database before querying
      const userExists = await databaseService.getUserById(userId);
      if (!userExists) {
        logService.info("[MessageImport] No local user yet, returning empty import status (deferred DB init)", "MessageImportHandlers");
        return {
          success: true,
          messageCount: 0,
          lastImportAt: null,
        };
      }

      const db = databaseService.getRawDatabase();

      // Get count and most recent created_at for iMessage/SMS
      const result = db
        .prepare(MESSAGE_IMPORT_SUMMARY_SQL)
        .get(userId) as { count: number; last_import_at: string | null } | undefined;

      return {
        success: true,
        messageCount: result?.count ?? 0,
        lastImportAt: result?.last_import_at ?? null,
      };
    }, { module: "MessageImportHandlers" }),
  );

  /**
   * BACKLOG-3156 stage G: Settings > Messages "Stored on this computer" — texts,
   * chats and the oldest text for macOS Messages, iPhone and Google Messages.
   * Runs on the contact query worker, never on main: ~250 ms at 100k texts,
   * measured (messageSourceStatsDb-3156 test). No main-thread fallback — when
   * the worker is unavailable the panel shows dashes.
   * IPC: messages:get-source-stats
   */
  ipcMain.handle(
    "messages:get-source-stats",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      userId: string
    ): Promise<{ success: boolean; stats?: MessageSourceStats; error?: string }> => {
      if (typeof userId !== "string" || userId.length === 0) {
        return { success: false, error: "userId required" };
      }
      if (!databaseService.isInitialized()) {
        return { success: false, error: "Database not ready" };
      }
      try {
        const rows = await queryContacts("messageSourceStats", userId, 30_000);
        const stats = rows[0] as MessageSourceStats | undefined;
        return stats ? { success: true, stats } : { success: false, error: "No result" };
      } catch (error) {
        logService.warn("[BACKLOG-3156] message source stats read failed", "MessageImportHandlers", {
          error: error instanceof Error ? error.message : String(error),
        });
        return { success: false, error: "Could not read stored counts" };
      }
    }, { module: "MessageImportHandlers" }),
  );

  /**
   * Get the EFFECTIVE (audit-aware) macOS Messages import window for DISPLAY.
   * IPC: messages:get-effective-import-window
   *
   * BACKLOG-2286: The Settings → macOS Messages label must reflect the ACTUAL
   * import lower bound. Post-BACKLOG-2276 that bound is the EARLIER of the user's
   * lookback preference and the earliest transaction audit-period start (the pref
   * is a FLOOR the audit window can widen past). This handler is READ-ONLY and
   * never changes import behavior.
   *
   * BACKLOG-2749 — this handler now READS the plan instead of mirroring it.
   *
   * It was the last self-assembling reader on the import side: BACKLOG-2772
   * routed its transaction query through `readNonRejectedTransactions` but left
   * it computing its own window from `computeEffectiveImportWindow`, which the
   * SR review recorded as the fourth hand copy (accepted then as display-only
   * and value-identical). "Value-identical today" is the exact standing this
   * item exists to remove: the label, the estimate, the dialog and the run must
   * be one decision, not four that happen to agree.
   *
   * The mapping is exact, not approximate:
   *   - `effectiveCutoffISO` IS `plan.fetchStartISO`. Both come from
   *     `computeImportCutoffNano`, which is where the arithmetic has always
   *     lived — the duplicate was the ASSEMBLY around it.
   *   - `source` is "audit-period" exactly when the plan recorded a
   *     `window-extended-by-deals` override. `computeEffectiveImportWindow`
   *     said "audit-period" only when the audit start was STRICTLY earlier than
   *     the lookback cutoff; the resolver pushes that override under the
   *     identical strict comparison (`cutoffNano < selectionOnlyCutoff`). The
   *     "All time" branch agrees too: an explicit `null` lookback short-circuits
   *     to an unbounded window with no override, which is the old
   *     `{ effectiveCutoffISO: null, source: "lookback-pref" }`.
   *
   * `lookbackMonths` is still the user's own preference — a fact about the
   * SETTING rather than about the window — so it is read here. That is a second
   * preferences read for a display-only handler, and a deliberate trade: the
   * alternative is widening the resolver's return shape to carry an input back
   * out, which is how assemblers grow.
   *
   * Degradation is unchanged in effect: `resolveImportPlanForUser` swallows a
   * failed preferences read (defaults) and a failed deal read (selection alone,
   * never widening on a guess), so the label always renders.
   */
  ipcMain.handle(
    "messages:get-effective-import-window",
    async (
      _event: IpcMainInvokeEvent,
      userId: string
    ): Promise<EffectiveImportWindow & { success: boolean }> => {
      // The user's stated preference, for the label's own field. Read through
      // the shared loader + the shared resolver, off the shared default —
      // BACKLOG-2561 was a second local `?? DEFAULT_LOOKBACK_MONTHS` here that
      // collapsed an explicit "All time" to 3 months.
      let lookbackMonths: number | null = DEFAULT_LOOKBACK_MONTHS;
      try {
        const stored = await loadStoredImportFilters(userId);
        lookbackMonths = resolveLookbackMonths(stored, DEFAULT_LOOKBACK_MONTHS);
      } catch (prefsError) {
        logService.warn(
          "Failed to load lookback preference for effective import window, using default",
          "MessageImportHandlers",
          { error: prefsError instanceof Error ? prefsError.message : String(prefsError) }
        );
      }

      // The window itself — resolved, not mirrored. `mode` is "delta" for the
      // same reason the estimate uses it: under D2' both modes cover the same
      // window, so a label is mode-independent by construction.
      const plan = await resolveImportPlanForUser({ userId, mode: "delta" });

      return {
        success: true,
        effectiveCutoffISO: plan.fetchStartISO,
        source: plan.overrides.some((o) => o.kind === "window-extended-by-deals")
          ? "audit-period"
          : "lookback-pref",
        lookbackMonths,
      };
    }
  );

  logService.info(
    "Message import handlers registered",
    "MessageImportHandlers"
  );
}
