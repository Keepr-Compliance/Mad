// ============================================
// TRANSACTION CRUD IPC HANDLERS
// Handles: create, read, update, delete, and contact management
// ============================================

import { ipcMain } from "electron";
import type { IpcMainInvokeEvent } from "electron";
import transactionService from "../services/transactionService";
import { getEarliestCommunicationDate } from "../services/transactionService";
import { computeCommunicationsDelta } from "../services/transactionService/communicationsDelta";
import type { AuditedTransactionData } from "../services/transactionService";
import auditService from "../services/auditService";
import {
  bulkAuditNotSavedMessage,
  dealChangeFailureCode,
  dealChangeUserError,
  isAuditNotRecorded,
} from "../services/dealChangeAudit";
import { dealToggleUserError } from "../services/dealToggleAudit";
import { dbTransaction } from "../services/db/core/dbConnection";
import logService from "../services/logService";
import emailSyncService from "../services/emailSyncService";
// BACKLOG-1802: automatic per-transaction email sync on create/open/date-change.
// BACKLOG-1832: isAutoSyncInFlight supports mount-time spinner state query.
import { triggerTransactionSyncInBackground, isAutoSyncInFlight } from "../services/transactionSyncTrigger";
import {
  refuseIfDealLocked,
  refuseIfAnyDealLocked,
  refuseUpdateIfDealLocked,
  refuseStatusChangeIfDealLocked,
  getCommunicationTransactionId,
} from "../services/dealLockState";
import { isAuditWindowExtended } from "../utils/emailDateRange";
// BACKLOG-2292: automatic audit-window MESSAGES sync (the messages twin) + the
// coverage-detection reads that drive the date-selection popup and export gate.
import {
  ensureTransactionMessagesSynced,
  triggerMessagesSyncInBackground,
  type EnsureMessagesResult,
} from "../services/messagesSyncTrigger";
import {
  getAuditCoverage,
  checkExportCompleteness,
} from "../services/auditCoverageService";
import { getTransactionTextCoverageAsync } from "../services/textCoverageAsync";
import {
  findTextThread,
  getTransactionTextPage,
  getTransactionTextThreads,
  unlinkTextThreads,
} from "../services/transactionTextThreadsService";
import type { TextPageCursor, TextWindow } from "../services/db/transactionTextPagingDb";

/** BACKLOG-3884: the audit window the Texts tab sends (epoch ms, null = open). */
function validateTextWindow(value: unknown): TextWindow | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "object") throw new ValidationError("window must be an object or null", "window");
  const v = value as { startMs?: unknown; endMs?: unknown };
  const ms = (x: unknown, field: string): number | null => {
    if (x === null || x === undefined) return null;
    if (typeof x !== "number" || !Number.isFinite(x)) throw new ValidationError(`${field} must be a number or null`, field);
    return x;
  };
  return { startMs: ms(v.startMs, "startMs"), endMs: ms(v.endMs, "endMs") };
}

/** BACKLOG-3884: conversation keys (thread ids). */
function validateThreadKeys(value: unknown): string[] {
  if (!Array.isArray(value) || value.length === 0 || value.length > 200) {
    throw new ValidationError("threadKeys must be a non-empty array (max 200)", "threadKeys");
  }
  if (value.some((k) => typeof k !== "string" || k.length === 0 || k.length > 500)) {
    throw new ValidationError("threadKeys must be non-empty strings", "threadKeys");
  }
  return value as string[];
}

/** BACKLOG-3884: a page cursor as returned by get-text-thread-page. */
function validateTextCursor(value: unknown): TextPageCursor | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "object") throw new ValidationError("cursor must be an object or null", "cursor");
  const v = value as { sk?: unknown; afterId?: unknown };
  const okStr = (x: unknown): boolean => x === null || (typeof x === "string" && x.length <= 500);
  if (!okStr(v.sk) || !okStr(v.afterId)) throw new ValidationError("cursor is malformed", "cursor");
  return { sk: (v.sk as string | null) ?? null, afterId: (v.afterId as string | null) ?? null };
}
import type { TextCoverageResult, TextSource } from "../types/auditCoverage";

/** BACKLOG-3663/3892: a renderer-sent import source, or null when it is not one we know. */
function toTextSource(value: unknown): TextSource | null {
  const known: readonly string[] = ["iphone", "mac", "android_companion", "google_messages"];
  return typeof value === "string" && known.includes(value) ? (value as TextSource) : null;
}
import type { ImportProgressCallback } from "../services/macOSMessagesImportService";
import type {
  AuditCoverageResult,
  ExportCompletenessResult,
  EnsureMessagesCoverageResult,
} from "../types/auditCoverage";
import databaseService from "../services/databaseService";
import { wrapHandler } from "../utils/wrapHandler";
import type {
  Transaction,
  UpdateTransaction,
} from "../types/models";
import type { TransactionResponse } from "../types/handlerTypes";
import {
  ValidationError,
  validateUserId,
  validateTransactionId,
  validateContactId,
  validateTransactionData,
  validateProvider,
  sanitizeObject,
  isTransactionStatus,
} from "../utils/validation";
import { TransactionStatusSchema } from "../schemas/transaction";
import type { OAuthProvider } from "../types/models";

import { sendToMainWindow } from "../windowRegistry";

/**
 * BACKLOG-4274 P3: shown after "Older messages could not be imported:" when an
 * Update click could not read the person's text-source preference (no cloud, no
 * local copy, nothing cached), so nothing was imported. The wording is approved.
 */
export const UPDATE_HELD_MESSAGE = "Keepr could not read your text settings. Check your internet connection and try again.";

/**
 * BACKLOG-4274 P3 (review M7): shown after "Older messages could not be imported:" when an
 * Update click waited for a background check, the check did not stop, and the texts service
 * still refused the import. The wording is approved.
 */
export const UPDATE_BUSY_MESSAGE = "A background check is still running. Try again in a minute.";

/**
 * Register transaction CRUD IPC handlers
 */
export function registerTransactionCrudHandlers(): void {
  /**
   * BACKLOG-1832: returns onStart/onComplete callbacks that push IPC events to
   * the renderer so the UI can show a syncing indicator and auto-refresh emails.
   * Only used for CREATE triggers — the primary scenario where emails are empty
   * immediately after a new transaction is created.
   */
  function makeCreateSyncCallbacks(transactionId: string, reason: string) {
    return {
      onStart: () => {
        sendToMainWindow("transactions:auto-sync-started", {
          transactionId,
          reason,
        });
      },
      onComplete: (result: { ran: boolean; reason: string; windowsFetched?: number; skipped?: string; error?: string }) => {
        sendToMainWindow("transactions:auto-sync-complete", {
          transactionId,
          reason: result.reason,
          ran: result.ran,
          windowsFetched: result.windowsFetched,
        });
      },
    };
  }

  /**
   * BACKLOG-2292: forward the macOS Messages import progress to the renderer over
   * the EXISTING `messages:import-progress` channel (the same one the Settings
   * import + the AuditCoveragePrompt already listen on). Stamps elapsedMs so the
   * inline "Updating messages…" affordance can show an ETA.
   */
  function makeMessagesProgressCallback(): ImportProgressCallback {
    const startedAt = Date.now();
    return (progress) => {
      sendToMainWindow("messages:import-progress", {
        ...progress,
        elapsedMs: Date.now() - startedAt,
      });
    };
  }

  /**
   * BACKLOG-2292: on a background messages sync completing, tell the renderer so
   * TransactionDetails can silently refresh its TEXT list (Layer 2). The messages
   * import is user-global, so transactionId is best-effort — a null id means
   * "affects all of this user's transactions".
   */
  function emitMessagesSyncComplete(transactionId: string | null, result: EnsureMessagesResult): void {
    sendToMainWindow("transactions:messages-sync-complete", {
      transactionId,
      ran: result.ran,
      imported: result.imported,
    });
  }
  // Get all transactions for a user
  ipcMain.handle(
    "transactions:get-all",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      userId: string,
    ): Promise<TransactionResponse> => {
      // Validate input
      const validatedUserId = validateUserId(userId);
      if (!validatedUserId) {
        throw new ValidationError("User ID validation failed", "userId");
      }

      const transactions =
        await transactionService.getTransactions(validatedUserId);

      // Debug: log detection fields being returned to frontend
      if (transactions.length > 0) {
        logService.debug("First transaction detection fields", "TransactionHandlers", {
          id: transactions[0].id,
          detection_source: transactions[0].detection_source,
          detection_status: transactions[0].detection_status,
          detection_confidence: transactions[0].detection_confidence,
        });
      }

      return {
        success: true,
        transactions,
      };
    }, { module: "Transactions" }),
  );

  // BACKLOG-1124: Get pending transaction count via SELECT COUNT(*) instead of fetching all rows
  ipcMain.handle(
    "transactions:get-pending-count",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      userId: string,
    ): Promise<{ success: boolean; count: number; error?: string }> => {
      const validatedUserId = validateUserId(userId);
      if (!validatedUserId) {
        throw new ValidationError("User ID validation failed", "userId");
      }

      const count = databaseService.getPendingTransactionCount(validatedUserId);

      return {
        success: true,
        count,
      };
    }, { module: "Transactions" }),
  );

  // Get transaction details with communications
  ipcMain.handle(
    "transactions:get-details",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionId: string,
      channelFilter?: unknown,
    ): Promise<TransactionResponse> => {
      // Validate input
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }
      // BACKLOG-3884: the details screen asks for its emails only; its texts come
      // through the paged Texts-tab reads. Omitted = every communication, as before.
      if (channelFilter !== undefined && channelFilter !== null && channelFilter !== "email") {
        throw new ValidationError("channelFilter must be 'email' when given", "channelFilter");
      }

      const t0 = Date.now();
      const details = await transactionService.getTransactionDetails(
        validatedTransactionId,
        channelFilter === "email" ? "email" : undefined,
      );
      const t1 = Date.now();

      if (!details) {
        return {
          success: false,
          error: "Transaction not found",
        };
      }

      // BACKLOG-1802 (founder policy): opening a transaction auto-tops-up its
      // emails if the cache is stale for its audit window (throttled to avoid
      // refetch within minutes). Fire-and-forget — never blocks the detail load.
      triggerTransactionSyncInBackground({
        transactionId: validatedTransactionId,
        userId: details.user_id,
        reason: "open",
      });

      const commCount = details.communications?.length || 0;
      const contactCount = details.contact_assignments?.length || 0;
      logService.debug(`[PERF] getDetails: ${t1 - t0}ms, ${commCount} comms, ${contactCount} contacts`, "Transactions");

      return {
        success: true,
        transaction: details,
      };
    }, { module: "Transactions" }),
  );

  // PERF: Filtered communications -- only emails or only texts
  ipcMain.handle(
    "transactions:get-communications",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
      channelFilter: "email" | "text",
    ): Promise<TransactionResponse> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      // Validate channelFilter to prevent injection
      if (channelFilter !== "email" && channelFilter !== "text") {
        throw new ValidationError(
          "channelFilter must be 'email' or 'text'",
          "channelFilter",
        );
      }
      const t0 = Date.now();
      const details = await transactionService.getTransactionDetails(
        validatedTransactionId,
        channelFilter,
      );
      if (!details) {
        return { success: false, error: "Transaction not found" };
      }
      const commCount = details.communications?.length || 0;
      logService.debug(
        `[PERF] getCommunications(${channelFilter}): ${Date.now() - t0}ms, ${commCount} comms`,
        "Transactions",
      );
      return { success: true, transaction: details };
    }, { module: "Transactions" }),
  );

  // BACKLOG-3785: only what changed since the caller's copy. Same reader as
  // transactions:get-communications (so the same de-duplication), but the reply
  // carries the rows the caller does not hold plus the ids it should drop —
  // not every linked communication again.
  ipcMain.handle(
    "transactions:get-communications-delta",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
      channelFilter: "email" | "text",
      knownIds: string[],
    ): Promise<TransactionResponse> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      if (channelFilter !== "email" && channelFilter !== "text") {
        throw new ValidationError(
          "channelFilter must be 'email' or 'text'",
          "channelFilter",
        );
      }
      if (!Array.isArray(knownIds) || knownIds.some((id) => typeof id !== "string")) {
        throw new ValidationError("knownIds must be an array of strings", "knownIds");
      }
      const t0 = Date.now();
      const details = await transactionService.getTransactionDetails(
        validatedTransactionId,
        channelFilter,
      );
      if (!details) {
        return { success: false, error: "Transaction not found" };
      }
      const delta = computeCommunicationsDelta(details.communications ?? [], knownIds);
      logService.debug(
        `[PERF] getCommunicationsDelta(${channelFilter}): ${Date.now() - t0}ms, ` +
          `${delta.added.length} added, ${delta.removedIds.length} removed, ${delta.total} total`,
        "Transactions",
      );
      return { success: true, ...delta };
    }, { module: "Transactions" }),
  );

  // BACKLOG-3884: the Texts tab reads a conversation list and pages of one
  // conversation, never every linked text at once.
  ipcMain.handle(
    "transactions:get-text-threads",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
      window: unknown,
    ) => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      const threads = await getTransactionTextThreads(validatedTransactionId, validateTextWindow(window));
      return { success: true, threads };
    }, { module: "Transactions" }),
  );

  ipcMain.handle(
    "transactions:get-text-thread-page",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
      threadKeys: unknown,
      window: unknown,
      cursor: unknown,
      limit: unknown,
    ) => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      const t0 = Date.now();
      const page = getTransactionTextPage(
        validatedTransactionId,
        validateThreadKeys(threadKeys),
        validateTextWindow(window),
        validateTextCursor(cursor),
        typeof limit === "number" && Number.isFinite(limit) ? limit : 0,
      );
      logService.debug(`[PERF] getTextThreadPage: ${Date.now() - t0}ms, ${page.rows.length} rows`, "Transactions");
      return { success: true, ...page };
    }, { module: "Transactions" }),
  );

  ipcMain.handle(
    "transactions:find-text-thread",
    wrapHandler(async (_event: IpcMainInvokeEvent, transactionId: string, messageId: unknown) => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      if (typeof messageId !== "string" || messageId.length === 0 || messageId.length > 200) {
        throw new ValidationError("messageId must be a non-empty string", "messageId");
      }
      return { success: true, threadKey: findTextThread(validatedTransactionId, messageId) };
    }, { module: "Transactions" }),
  );

  ipcMain.handle(
    "transactions:unlink-text-threads",
    wrapHandler(async (_event: IpcMainInvokeEvent, transactionId: string, threadKeys: unknown) => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      // BACKLOG-3910: a locked deal (submitted or sealed) is fully read-only.
      const lockedRefusal = refuseIfDealLocked(validatedTransactionId, "remove-texts");
      if (lockedRefusal) return lockedRefusal;
      const result = await unlinkTextThreads(validatedTransactionId, validateThreadKeys(threadKeys));
      return { success: true, ...result };
    }, { module: "Transactions" }),
  );

  // PERF: Lightweight overview -- contacts only, no communications
  ipcMain.handle(
    "transactions:get-overview",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
    ): Promise<TransactionResponse> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }

      const t0 = Date.now();
      const details = await transactionService.getTransactionOverview(validatedTransactionId);
      if (!details) {
        return { success: false, error: "Transaction not found" };
      }
      const contactCount = details.contact_assignments?.length || 0;
      logService.debug(`[PERF] getOverview: ${Date.now() - t0}ms, ${contactCount} contacts`, "Transactions");

      return { success: true, transaction: details };
    }, { module: "Transactions" }),
  );

  // Update transaction
  ipcMain.handle(
    "transactions:update",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionId: string,
      updates: unknown,
    ): Promise<TransactionResponse> => {
      // Validate inputs
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }
      // BACKLOG-3910 (slice d, founder 2026-10-12): a locked deal is read-only,
      // every field included (audit dates, address, price, status).
      // Founder 2026-10-12: the one allowance is closing an APPROVED deal (status only).
      const lockedRefusal = refuseUpdateIfDealLocked(validatedTransactionId, updates);
      if (lockedRefusal) return lockedRefusal;

      const sanitizedUpdates = sanitizeObject(updates || {});
      const validatedUpdates = validateTransactionData(
        sanitizedUpdates,
        true,
      );

      // Get transaction before update for audit logging (to get user_id)
      const existingTransaction =
        await transactionService.getTransactionDetails(
          validatedTransactionId,
        );
      // BACKLOG-3339: no "unknown" owner. The audit entry needs the deal's
      // owner (a foreign key), and with no deal there is nothing to change.
      if (!existingTransaction) {
        return { success: false, error: "This deal no longer exists." };
      }
      const userId = existingTransaction.user_id;
      const updatedFields = Object.keys(validatedUpdates);

      // BACKLOG-3339: the edit and its audit entry commit together or not at
      // all. A failed entry cancels the edit.
      try {
        dbTransaction(() => {
          databaseService.updateTransactionSync(
            validatedTransactionId,
            validatedUpdates as unknown as Partial<UpdateTransaction>,
          );
          auditService.recordInTransaction({
            userId,
            action: "TRANSACTION_UPDATE",
            resourceType: "TRANSACTION",
            resourceId: validatedTransactionId,
            metadata: { updatedFields },
          });
        });
      } catch (error) {
        auditService.recordFailure({
          userId,
          action: "TRANSACTION_UPDATE",
          resourceType: "TRANSACTION",
          resourceId: validatedTransactionId,
          metadata: { updatedFields },
          errorMessage: dealChangeFailureCode(error),
        });
        throw dealChangeUserError("update", error);
      }

      logService.info("Transaction updated", "Transactions", {
        userId,
        transactionId: validatedTransactionId,
      });

      // BACKLOG-1802 (founder edge case): if the audit dates changed, the required
      // fetch window moved. Recompute vs the cached bounds and backfill/forward-fill
      // ONLY the delta (handled inside the trigger). Date-change bypasses the
      // freshness throttle — it's the one event that can re-open a "done" backfill.
      const updatesRecord = validatedUpdates as Record<string, unknown>;
      const auditDateChanged =
        ("started_at" in updatesRecord && updatesRecord.started_at !== existingTransaction?.started_at) ||
        ("closed_at" in updatesRecord && updatesRecord.closed_at !== existingTransaction?.closed_at);
      if (auditDateChanged) {
        triggerTransactionSyncInBackground({
          transactionId: validatedTransactionId,
          userId,
          reason: "date-change",
        });

        // BACKLOG-2292 (Layer 2): the audit dates moved → automatically import
        // older TEXTS to cover the new window + expand attached threads, in the
        // BACKGROUND (a global device scan must never block the update IPC —
        // SR-correction d). proposedStartISO uses the just-saved started_at when
        // present; otherwise the trigger recomputes the earliest audit start.
        const newStartedAt =
          "started_at" in updatesRecord && typeof updatesRecord.started_at === "string"
            ? updatesRecord.started_at
            : null;
        const messagesProgress = makeMessagesProgressCallback();
        triggerMessagesSyncInBackground({
          transactionId: validatedTransactionId,
          userId,
          reason: "date-change",
          proposedStartISO: newStartedAt,
          onProgress: messagesProgress,
          onComplete: (result) => emitMessagesSyncComplete(validatedTransactionId, result),
        });

        // BACKLOG-2791 (founder, 2026-08-23): an EXTENDED audit window brings
        // communications that were previously out of scope into scope, and
        // "today nothing happens until the next open". So run the SAME review
        // discovery the other triggers run — not a fork of it — and let it
        // announce its own delta through the N/L/R popup.
        //
        // Extension only. Narrowing is deliberately not a trigger: what leaves a
        // deal when its window shrinks is an open founder decision, so this path
        // must not act on one. `isAuditWindowExtended` is a true superset test
        // (see its own docblock for why the mixed cases are excluded).
        //
        // NOT AWAITED, matching the contact-save trigger: the sweep broadcasts
        // `review:queue-changed` when it lands, so the badge and the popup
        // update as results arrive instead of the save blocking on them. A
        // discovery miss must never fail the update the user actually asked for.
        const windowExtended = isAuditWindowExtended(
          {
            started_at: existingTransaction?.started_at,
            created_at: existingTransaction?.created_at,
            closed_at: existingTransaction?.closed_at,
          },
          {
            started_at:
              "started_at" in updatesRecord
                ? (updatesRecord.started_at as string | null)
                : existingTransaction?.started_at,
            created_at: existingTransaction?.created_at,
            closed_at:
              "closed_at" in updatesRecord
                ? (updatesRecord.closed_at as string | null)
                : existingTransaction?.closed_at,
          },
        );

        if (windowExtended) {
          void (async () => {
            try {
              const { syncReviewQueueForTransaction } = await import(
                "../services/reviewStateService"
              );
              await syncReviewQueueForTransaction({
                transactionId: validatedTransactionId,
                reason: "date-extended",
              });
            } catch (syncError) {
              logService.warn(
                "[BACKLOG-2791] review-queue sync after audit-range extension failed",
                "Transactions",
                { error: syncError instanceof Error ? syncError.message : "Unknown" },
              );
            }
          })();
        }
      }

      return {
        success: true,
      };
    }, { module: "Transactions" }),
  );

  // Delete transaction
  ipcMain.handle(
    "transactions:delete",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionId: string,
    ): Promise<TransactionResponse> => {
      // Validate input
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }

      // Get transaction before delete for audit logging
      const existingTransaction =
        await transactionService.getTransactionDetails(
          validatedTransactionId,
        );
      // BACKLOG-3339: no "unknown" owner (see transactions:update).
      if (!existingTransaction) {
        return { success: false, error: "This deal no longer exists." };
      }
      const userId = existingTransaction.user_id;
      const propertyAddress = existingTransaction.property_address;

      // BACKLOG-3339: the delete and its audit entry commit together or not
      // at all. A failed entry cancels the delete; the deal stays.
      try {
        dbTransaction(() => {
          // BACKLOG-4263 PR-4c: a Keepr Cloud user's deleted deal stays restorable for 30 days (plan §14 F2).
          databaseService.deleteTransactionSync(validatedTransactionId, { archiveForRestore: true });
          auditService.recordInTransaction({
            userId,
            action: "TRANSACTION_DELETE",
            resourceType: "TRANSACTION",
            resourceId: validatedTransactionId,
            metadata: { propertyAddress },
          });
        });
      } catch (error) {
        auditService.recordFailure({
          userId,
          action: "TRANSACTION_DELETE",
          resourceType: "TRANSACTION",
          resourceId: validatedTransactionId,
          metadata: { propertyAddress },
          errorMessage: dealChangeFailureCode(error),
        });
        throw dealChangeUserError("delete", error);
      }

      logService.info("Transaction deleted", "Transactions", {
        userId,
        transactionId: validatedTransactionId,
      });

      return {
        success: true,
      };
    }, { module: "Transactions" }),
  );

  // Create audited transaction with contact assignments
  ipcMain.handle(
    "transactions:create-audited",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      userId: string,
      transactionData: unknown,
    ): Promise<TransactionResponse> => {
      logService.info("Creating audited transaction", "Transactions", {
        userId,
      });

      // Validate inputs
      const validatedUserId = validateUserId(userId);
      const validatedData = validateTransactionData(
        sanitizeObject(transactionData || {}),
        false,
      );

      // TASK-1031: createAuditedTransaction now auto-links communications
      // for all assigned contacts internally
      const transaction = await transactionService.createAuditedTransaction(
        validatedUserId as string,
        validatedData as AuditedTransactionData,
      );

      // BACKLOG-1802: createAuditedTransaction auto-links from the LOCAL cache
      // only; also kick a background provider fetch of the full audit window so a
      // fresh install pulls the complete set (not just what's already cached).
      // BACKLOG-1832: pass lifecycle callbacks so the renderer can show a
      // "fetching emails…" indicator and auto-refresh when the sync completes.
      if (transaction?.id) {
        // BACKLOG-2563 / BACKLOG-3339: the creation's audit entry
        // (TRANSACTION_CREATE, `metadata.reason` "audited_create") is written
        // by `createAuditedTransaction` in the same database transaction as
        // the deal, so it exists before either trigger below runs.
        triggerTransactionSyncInBackground({
          transactionId: transaction.id,
          userId: validatedUserId as string,
          reason: "create",
          ...makeCreateSyncCallbacks(transaction.id, "create"),
        });

        // BACKLOG-2292 (Layer 2): a new audited transaction can reach back past
        // the imported text floor → import older TEXTS + expand in the BACKGROUND.
        const createStartedAt =
          typeof (validatedData as { started_at?: unknown }).started_at === "string"
            ? ((validatedData as { started_at?: string }).started_at ?? null)
            : null;
        const createMessagesProgress = makeMessagesProgressCallback();
        triggerMessagesSyncInBackground({
          transactionId: transaction.id,
          userId: validatedUserId as string,
          reason: "create",
          proposedStartISO: createStartedAt,
          onProgress: createMessagesProgress,
          onComplete: (result) => emitMessagesSyncComplete(transaction.id, result),
        });
      }

      return {
        success: true,
        transaction,
      };
    }, { module: "Transactions" }),
  );

  // ============================================
  // BACKLOG-2292 — AUDIT-WINDOW COMPLETENESS
  // ============================================

  /**
   * Coverage for a PROPOSED audit start (date-selection time). Drives the
   * Layer-1 popup: whether the chosen start predates the imported messages floor
   * and/or the cached email floor. All floors are ISO strings (SR-correction f).
   */
  ipcMain.handle(
    "transactions:get-audit-coverage",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      userId: string,
      proposedStartISO: string,
      chosenSource?: string | null,
      proposedEndISO?: string | null,
    ): Promise<AuditCoverageResult> => {
      const validatedUserId = validateUserId(userId);
      if (!validatedUserId) {
        throw new ValidationError("User ID validation failed", "userId");
      }
      // BACKLOG-3892 S2: the user's import source (an unknown value is ignored).
      // BACKLOG-3892 W1: the proposed end, for the end check (a non-string is ignored).
      const end = typeof proposedEndISO === "string" && proposedEndISO.length > 0 ? proposedEndISO : null;
      return getAuditCoverage(validatedUserId as string, proposedStartISO, toTextSource(chosenSource), end);
    }, { module: "Transactions" }),
  );

  /**
   * Export completeness backstop (Layer 3): is this transaction's messages
   * coverage complete for its saved audit window? Read-only detection; the
   * renderer ExportModal decides whether to prompt.
   */
  /**
   * BACKLOG-3663: per-source text coverage for one transaction (the Texts tab).
   * `chosenSource` is the user's import source (renderer preference); sources
   * the user has texts from are checked too. Read-only; never blocks anything.
   */
  ipcMain.handle(
    "transactions:get-text-coverage",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
      userId: string,
      chosenSource: string | null,
    ): Promise<TextCoverageResult> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      const validatedUserId = validateUserId(userId);
      if (!validatedUserId) {
        throw new ValidationError("User ID validation failed", "userId");
      }
      const chosen = toTextSource(chosenSource);
      // BACKLOG-3884: off main (the floors read runs on a worker, cached per user).
      return getTransactionTextCoverageAsync(validatedTransactionId, validatedUserId as string, chosen);
    }, { module: "Transactions" }),
  );

  ipcMain.handle(
    "transactions:check-export-completeness",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
      userId: string,
      chosenSource?: string | null,
    ): Promise<ExportCompletenessResult> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      const validatedUserId = validateUserId(userId);
      if (!validatedUserId) {
        throw new ValidationError("User ID validation failed", "userId");
      }
      return checkExportCompleteness(validatedTransactionId, validatedUserId as string, toTextSource(chosenSource));
    }, { module: "Transactions" }),
  );

  /**
   * The "Update now" action: AWAIT a targeted messages import + expansion for an
   * explicit proposed start (which may not be persisted yet — the create/edit
   * popup fires before save). Progress streams over `messages:import-progress`.
   * Returns the floor AFTER the attempt so the renderer re-derives completeness
   * (observe-by-requery; BACKLOG-1875) — never assume success from no error.
   */
  ipcMain.handle(
    "transactions:ensure-messages-coverage",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      userId: string,
      proposedStartISO: string | null,
      transactionId?: string,
    ): Promise<EnsureMessagesCoverageResult> => {
      const validatedUserId = validateUserId(userId);
      if (!validatedUserId) {
        throw new ValidationError("User ID validation failed", "userId");
      }
      // D3 (SR should-fix): validate transactionId when provided, for parity with
      // the sibling handlers. It is optional here (the create/edit popup fires
      // before the transaction is persisted), so only enforce when present.
      const validatedTransactionId = transactionId
        ? validateTransactionId(transactionId)
        : undefined;
      if (transactionId && !validatedTransactionId) {
        throw new ValidationError("Transaction ID validation failed", "transactionId");
      }
      const onProgress = makeMessagesProgressCallback();
      const result = await ensureTransactionMessagesSynced({
        transactionId: validatedTransactionId || undefined,
        userId: validatedUserId as string,
        // BACKLOG-4066: every caller of this channel is an Update button.
        reason: "update",
        proposedStartISO,
        onProgress,
      });
      // Notify open TransactionDetails views to silently refresh their text list.
      emitMessagesSyncComplete(validatedTransactionId || null, result);
      // BACKLOG-4274 P3 (review M7): the renderer keeps only `error` from this
      // reply (useAuditCoverageCheck), so a hold reaches the person through it.
      const error =
        result.error ??
        (result.skipped === "held"
          ? UPDATE_HELD_MESSAGE
          : result.skipped === "busy"
            ? UPDATE_BUSY_MESSAGE
            : undefined);
      return {
        success: !error,
        ran: result.ran,
        importRan: result.importRan,
        reason: result.reason,
        imported: result.imported,
        messagesFloorISO: result.messagesFloorISO,
        skipped: result.skipped,
        // BACKLOG-4274 R7: the import was stopped before its end.
        ...(result.cancelled ? { cancelled: true as const } : {}),
        error,
      };
    }, { module: "Transactions" }),
  );

  // Get transaction with contacts
  ipcMain.handle(
    "transactions:get-with-contacts",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionId: string,
    ): Promise<TransactionResponse> => {
      // Validate input
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }

      const transaction = await transactionService.getTransactionWithContacts(
        validatedTransactionId,
      );

      if (!transaction) {
        return {
          success: false,
          error: "Transaction not found",
        };
      }

      return {
        success: true,
        transaction,
      };
    }, { module: "Transactions" }),
  );

  // Assign contact to transaction
  ipcMain.handle(
    "transactions:assign-contact",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionId: string,
      contactId: string,
      role: string,
      roleCategory: string,
      isPrimary: boolean,
      notes?: string,
    ): Promise<TransactionResponse> => {
      // Validate inputs
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }
      const validatedContactId = validateContactId(contactId);

      // Validate role and roleCategory as strings
      if (!role || typeof role !== "string" || role.trim().length === 0) {
        throw new ValidationError(
          "Role is required and must be a non-empty string",
          "role",
        );
      }
      if (
        !roleCategory ||
        typeof roleCategory !== "string" ||
        roleCategory.trim().length === 0
      ) {
        throw new ValidationError(
          "Role category is required and must be a non-empty string",
          "roleCategory",
        );
      }

      // Validate isPrimary as boolean
      if (typeof isPrimary !== "boolean") {
        throw new ValidationError("isPrimary must be a boolean", "isPrimary");
      }

      // Validate notes (optional)
      const validatedNotes =
        notes && typeof notes === "string" ? notes.trim() : null;

      // BACKLOG-3910: no contact may be added to a locked deal (submitted or sealed).
      const lockedRefusal = refuseIfDealLocked(validatedTransactionId as string, "add-contact");
      if (lockedRefusal) return lockedRefusal;

      // TASK-1031: assignContactToTransaction now auto-links communications
      // for the newly added contact
      const result = await transactionService.assignContactToTransaction(
        validatedTransactionId as string,
        validatedContactId as string,
        role.trim(),
        roleCategory.trim(),
        isPrimary,
        validatedNotes ?? undefined,
      );

      // Log auto-link results if any communications were linked
      if (result.autoLink) {
        const { emailsLinked, messagesLinked } = result.autoLink;
        if (emailsLinked > 0 || messagesLinked > 0) {
          logService.info("Auto-linked communications for new contact", "Transactions", {
            transactionId: validatedTransactionId,
            contactId: validatedContactId,
            emailsLinked,
            messagesLinked,
          });
        }
      }

      return {
        success: true,
        // TASK-1031: Return auto-link results so UI can notify user
        autoLink: result.autoLink,
      };
    }, { module: "Transactions" }),
  );

  // Remove contact from transaction
  ipcMain.handle(
    "transactions:remove-contact",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionId: string,
      contactId: string,
    ): Promise<TransactionResponse> => {
      // Validate inputs
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }
      const validatedContactId = validateContactId(contactId);

      // BACKLOG-3910: a locked deal (submitted or sealed) is fully read-only.
      const lockedRefusal = refuseIfDealLocked(validatedTransactionId as string, "remove-contact");
      if (lockedRefusal) return lockedRefusal;

      await transactionService.removeContactFromTransaction(
        validatedTransactionId as string,
        validatedContactId as string,
      );

      return {
        success: true,
      };
    }, { module: "Transactions" }),
  );

  // BACKLOG-2367: parties previously removed from this transaction.
  //
  // BACKLOG-2366 made removal a tombstone and shipped
  // `getRemovedTransactionContacts` with no caller — its own docblock names this
  // task as the intended consumer. This handler is that consumer: without it the
  // rows are preserved in the database and reachable by nobody, which from the
  // user's seat is indistinguishable from the hard delete the epic replaced.
  ipcMain.handle(
    "transactions:get-removed-contacts",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
    ): Promise<TransactionResponse> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }

      const removedContacts = await databaseService.getRemovedTransactionContacts(
        validatedTransactionId as string,
      );

      return {
        success: true,
        removedContacts,
      };
    }, { module: "Transactions" }),
  );

  // BACKLOG-2367: put a removed party back on this transaction.
  //
  // Restores the ORIGINAL junction row (role, role_category, specific_role,
  // is_primary, notes, created_at) rather than inserting a new assignment —
  // see `restoreContactToTransaction`. `restored: false` means the row was
  // already live, which is a stale click rather than an error, so it is
  // reported as a successful no-op with a count of 0 and the UI leaves the
  // list alone.
  ipcMain.handle(
    "transactions:restore-contact",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: string,
      contactId: string,
    ): Promise<TransactionResponse> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }
      const validatedContactId = validateContactId(contactId);
      if (!validatedContactId) {
        throw new ValidationError("Contact ID validation failed", "contactId");
      }

      // BACKLOG-3910: putting a removed party back is adding a contact.
      const lockedRefusal = refuseIfDealLocked(validatedTransactionId as string, "add-contact");
      if (lockedRefusal) return lockedRefusal;

      // BACKLOG-3339 slice T: the owner is read BEFORE the change, and a missing
      // deal is refused (no "unknown" owner: the entry's user is a foreign key).
      const transaction = await databaseService.getTransactionById(
        validatedTransactionId as string,
      );
      if (!transaction) {
        return { success: false, error: "Transaction not found" };
      }

      // Audit the restore. Removal writes a trail entry; a compliance product
      // that records who took a party off a deal but not who put them back has
      // recorded half a story.
      //
      // ## Why the action is TRANSACTION_UPDATE and not a new RESTORE verb
      //
      // `audit_logs.action` carries a CHECK constraint (schema.sql) listing the
      // permitted verbs, and no RESTORE verb is among them. Extending it means
      // rebuilding an append-only compliance table, because SQLite cannot ALTER
      // a CHECK. Worse, getting it wrong is SILENT: `auditService.log` swallows
      // write failures by design ("audit failures shouldn't break the app"), so
      // an unpermitted verb would throw inside the catch, write nothing, and
      // still return success to the user. The restore would look fine and the
      // trail would simply be missing.
      //
      // So the verb stays inside the permitted set and `metadata.reason` names
      // the specific act — exactly the idiom BACKLOG-2365 used for removal,
      // where both delete and un-import log CONTACT_DELETE and are told apart
      // by `metadata.reason`.
      //
      // BACKLOG-3339 slice T: the restore and its entry commit together or not
      // at all. A failed entry cancels the restore.
      const restoreEntry = {
        userId: transaction.user_id,
        action: "TRANSACTION_UPDATE" as const,
        resourceType: "TRANSACTION" as const,
        resourceId: validatedTransactionId as string,
        metadata: { contactId: validatedContactId, reason: "contact_restore" },
      };
      let restored: boolean;
      try {
        restored = dbTransaction(() => {
          const changed = databaseService.restoreContactToTransactionSync(
            validatedTransactionId as string,
            validatedContactId as string,
          );
          if (changed) auditService.recordInTransaction(restoreEntry);
          return changed;
        });
      } catch (error) {
        auditService.recordFailure({ ...restoreEntry, errorMessage: dealChangeFailureCode(error) });
        throw dealToggleUserError("restoreContact", error);
      }

      logService.info("Restored contact to transaction", "Transactions", {
        transactionId: validatedTransactionId,
        contactId: validatedContactId,
        restored,
      });

      return {
        success: true,
        restored,
        restoredCount: restored ? 1 : 0,
      };
    }, { module: "Transactions" }),
  );

  // Batch update contact assignments for a transaction
  ipcMain.handle(
    "transactions:batchUpdateContacts",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionId: string,
      operations: Array<{
        action: "add" | "remove";
        contactId: string;
        role?: string;
        roleCategory?: string;
        specificRole?: string;
        isPrimary?: boolean;
        notes?: string;
      }>,
    ): Promise<TransactionResponse> => {
      // Validate transaction ID
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }

      // Validate operations array
      if (!Array.isArray(operations)) {
        throw new ValidationError(
          "Operations must be an array",
          "operations",
        );
      }

      // Validate each operation
      const validatedOperations = operations.map((op, index) => {
        if (!op.action || (op.action !== "add" && op.action !== "remove")) {
          throw new ValidationError(
            `Invalid action at index ${index}: must be 'add' or 'remove'`,
            "operations",
          );
        }

        const validatedContactId = validateContactId(op.contactId);
        if (!validatedContactId) {
          throw new ValidationError(
            `Invalid contact ID at index ${index}`,
            "operations",
          );
        }

        return {
          action: op.action,
          contactId: validatedContactId,
          role: op.role?.trim(),
          roleCategory: op.roleCategory?.trim(),
          specificRole: op.specificRole?.trim(),
          isPrimary: op.isPrimary ?? false,
          notes: op.notes?.trim(),
        };
      });

      // BACKLOG-3910: a batch is refused whole on a
      // locked deal (submitted or sealed), so nothing in it is half-applied.
      // A remove-only batch is refused too: a locked deal is read-only.
      {
        const lockedRefusal = refuseIfDealLocked(
          validatedTransactionId as string,
          validatedOperations.some((op) => op.action === "add") ? "add-contact" : "remove-contact",
        );
        if (lockedRefusal) return lockedRefusal;
      }

      await transactionService.batchUpdateContactAssignments(
        validatedTransactionId as string,
        validatedOperations,
      );

      logService.info(
        "Batch contact assignments updated",
        "Transactions",
        {
          transactionId: validatedTransactionId,
          operationCount: validatedOperations.length,
        },
      );

      const addOperations = validatedOperations.filter(
        (op) => op.action === "add"
      );

      // BACKLOG-820: Fire local auto-link in background (don't block the save response).
      // Previously awaited per-contact, causing 8+ second UI hangs on contact assignment.
      // TASK-2067: Also fire provider fetch in background after auto-link.
      // BACKLOG-2791 (T2): a contact saved ON this deal changes exactly the
      // inputs the matchers read, so discovery runs IMMEDIATELY — no ask-step,
      // no navigation. It QUEUES for review rather than linking.
      //
      // AWAITED, unlike the auto-link it replaces — for ONE deal, the one the
      // user is looking at. BACKLOG-820 removed that await because a per-contact
      // PROVIDER FETCH hung the UI for 8+ seconds; this is local only.
      //
      // MEASURED, because the first version of this comment claimed "indexed"
      // without checking and was half wrong: the email axis is now two indexed
      // searches (it was a FULL `emails` scan until BACKLOG-2791 restructured
      // the query), and the text axis is `SEARCH m USING INDEX
      // idx_messages_user_sent` — the deal's own date window, with the phone
      // LIKE as a residual filter, NOT a full `messages` scan. One deal, one
      // window: bounded enough to await. The multi-deal loop in contacts:update
      // is NOT awaited for exactly this reason. The provider fetch below stays
      // fire-and-forget, so the 820 regression cannot return.
      let review:
        | { added: number; linked: number; outstanding: number; skipped?: "submitted" | "sealed" }
        | undefined;
      if (addOperations.length > 0) {
        try {
          const { autoLinkCommunicationsForContact } = await import(
            "../services/autoLinkService"
          );
          const { countReviewItems } = await import("../services/reviewStateService");
          let linked = 0;
          let added = 0;
          // BACKLOG-3910: set when the deal is locked and discovery added nothing.
          let skipped: "submitted" | "sealed" | undefined;
          for (const op of addOperations) {
            const r = await autoLinkCommunicationsForContact({
              caller: "addContact",
              contactId: op.contactId,
              transactionId: validatedTransactionId as string,
              // BACKLOG-2791: develop's split — confident emails and every text
              // link; the address-missing half waits for approval.
              queueAmbiguousInsteadOfLinking: true,
            });
            linked += r.emailsLinked + r.messagesLinked;
            added += r.queuedForReview ?? 0;
            if (r.skippedLocked) skipped = r.skippedLocked;
          }
          review = {
            added,
            linked,
            outstanding: countReviewItems(validatedTransactionId as string),
            ...(skipped ? { skipped } : {}),
          };
        } catch (error) {
          logService.warn("[BACKLOG-2791] discovery failed after contact save", "Transactions", {
            error: error instanceof Error ? error.message : "Unknown",
          });
        }

        // Provider fetch + re-link (fire-and-forget)
        databaseService.getTransactionById(validatedTransactionId as string)
          .then((transaction) => {
            if (!transaction) return;
            for (const op of addOperations) {
              emailSyncService.fetchAndAutoLinkForContact({
                userId: transaction.user_id,
                transactionId: validatedTransactionId as string,
                contactId: op.contactId,
                transactionDetails: {
                  started_at: transaction.started_at,
                  created_at: transaction.created_at,
                  closed_at: transaction.closed_at,
                },
                // BACKLOG-2791: deal surface — queue, never link silently.
                queueForReviewInsteadOfLinking: true,
              }).then((fetchResult) => {
                logService.info(
                  "Background provider fetch + auto-link complete",
                  "Transactions",
                  {
                    contactId: op.contactId,
                    emailsFetched: fetchResult.emailsFetched,
                    emailsStored: fetchResult.emailsStored,
                    emailsLinked: fetchResult.autoLinkResult.emailsLinked,
                    messagesLinked: fetchResult.autoLinkResult.messagesLinked,
                  }
                );
              }).catch((error) => {
                logService.warn(
                  `Background provider fetch failed for contact ${op.contactId}`,
                  "Transactions",
                  {
                    error: error instanceof Error ? error.message : "Unknown",
                  }
                );
              });
            }
          })
          .catch((error) => {
            logService.warn(
              "Failed to get transaction for background provider fetch",
              "Transactions",
              { error: error instanceof Error ? error.message : "Unknown" }
            );
          });
      }

      // BACKLOG-2791: this used to return a bare { success: true }, so the
      // renderer's `autoLinkResults` branch (EditContactsModal ->
      // TransactionDetails toast) was unreachable dead code, and loadDetails()
      // raced the fire-and-forget link. `review` is the real, AWAITED result of
      // the save — what lets the caller show "N new communications found"
      // without a second round trip, and without claiming links never made.
      return {
        success: true,
        review,
      };
    }, { module: "Transactions" }),
  );

  // Unlink communication (email) from transaction
  ipcMain.handle(
    "transactions:unlink-communication",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      communicationId: string,
      reason?: string,
    ): Promise<TransactionResponse> => {
      logService.info("Unlinking communication from transaction", "Transactions", {
        communicationId,
        reason,
      });

      // Validate communication ID (using same format as contact ID)
      if (
        !communicationId ||
        typeof communicationId !== "string" ||
        communicationId.trim().length === 0
      ) {
        return {
          success: false,
          error: "Invalid communication ID",
        };
      }

      // BACKLOG-3910: a locked deal (submitted or sealed) is fully read-only.
      const lockedRefusal = refuseIfAnyDealLocked(
        [getCommunicationTransactionId(communicationId.trim())],
        "remove-emails",
      );
      if (lockedRefusal) return lockedRefusal;

      // BACKLOG-1778: capture the removed communication ids (clicked row +
      // thread siblings) so the renderer can drop exactly those rows in place
      // instead of refetching the whole email list (which reset scroll — the
      // 1765 regression).
      const { unlinkedIds } = await transactionService.unlinkCommunication(
        communicationId.trim(),
        reason,
      );

      logService.info("Communication unlinked successfully", "Transactions", {
        communicationId,
        unlinkedCount: unlinkedIds.length,
      });

      return {
        success: true,
        unlinkedIds,
      };
    }, { module: "Transactions" }),
  );

  // Re-analyze property (rescan emails for specific address)
  ipcMain.handle(
    "transactions:reanalyze",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      userId: string,
      provider: string,
      propertyAddress: string,
      dateRange?: unknown,
    ): Promise<TransactionResponse> => {
      // Validate inputs
      const validatedUserId = validateUserId(userId);
      const validatedProvider = validateProvider(provider);

      // Validate property address
      if (
        !propertyAddress ||
        typeof propertyAddress !== "string" ||
        propertyAddress.trim().length < 5
      ) {
        throw new ValidationError(
          "Property address is required and must be at least 5 characters",
          "propertyAddress",
        );
      }

      // Validate dateRange (optional object with start/end)
      const sanitizedDateRange = sanitizeObject(dateRange || {});

      const result = await transactionService.reanalyzeProperty(
        validatedUserId as string,
        validatedProvider as OAuthProvider,
        propertyAddress.trim(),
        sanitizedDateRange as { start?: Date; end?: Date },
      );

      return {
        success: true,
        ...result,
      };
    }, { module: "Transactions" }),
  );

  // Bulk delete transactions
  ipcMain.handle(
    "transactions:bulk-delete",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionIds: string[],
    ): Promise<TransactionResponse> => {
      logService.info("Starting bulk delete", "Transactions", {
        count: transactionIds?.length || 0,
      });

      // Validate input
      if (!Array.isArray(transactionIds) || transactionIds.length === 0) {
        throw new ValidationError(
          "Transaction IDs must be a non-empty array",
          "transactionIds",
        );
      }

      // Validate each transaction ID
      const validatedIds: string[] = [];
      for (const id of transactionIds) {
        const validatedId = validateTransactionId(id);
        if (!validatedId) {
          throw new ValidationError(
            `Invalid transaction ID: ${id}`,
            "transactionIds",
          );
        }
        validatedIds.push(validatedId);
      }

      // Delete each transaction
      let deletedCount = 0;
      const errors: string[] = [];
      let auditNotSavedCount = 0;

      for (const transactionId of validatedIds) {
        try {
          // Get transaction before delete for audit logging
          const existingTransaction =
            await transactionService.getTransactionDetails(transactionId);
          // BACKLOG-3339: no "unknown" owner (see transactions:update).
          if (!existingTransaction) {
            errors.push(`Failed to delete ${transactionId}: This deal no longer exists.`);
            continue;
          }
          const userId = existingTransaction.user_id;
          const propertyAddress = existingTransaction.property_address;

          // BACKLOG-3339: one transaction per deal, holding the delete and its
          // audit entry. A failed entry cancels this deal only.
          try {
            dbTransaction(() => {
              // BACKLOG-4263 PR-4c: as transactions:delete (plan §14 F2).
              databaseService.deleteTransactionSync(transactionId, { archiveForRestore: true });
              auditService.recordInTransaction({
                userId,
                action: "TRANSACTION_DELETE",
                resourceType: "TRANSACTION",
                resourceId: transactionId,
                metadata: { propertyAddress, bulkOperation: true },
              });
            });
          } catch (error) {
            auditService.recordFailure({
              userId,
              action: "TRANSACTION_DELETE",
              resourceType: "TRANSACTION",
              resourceId: transactionId,
              metadata: { propertyAddress, bulkOperation: true },
              errorMessage: dealChangeFailureCode(error),
            });
            if (isAuditNotRecorded(error)) auditNotSavedCount++;
            throw dealChangeUserError("delete", error);
          }

          deletedCount++;
        } catch (err) {
          errors.push(
            `Failed to delete ${transactionId}: ${err instanceof Error ? err.message : "Unknown error"}`,
          );
        }
      }

      logService.info("Bulk delete completed", "Transactions", {
        deletedCount,
        errorCount: errors.length,
      });

      return {
        success: errors.length === 0,
        deletedCount,
        errors: errors.length > 0 ? errors : undefined,
        // BACKLOG-3339: the renderer shows `error`; without it a cancelled
        // delete read only "Failed to delete transactions".
        ...(auditNotSavedCount > 0
          ? { error: bulkAuditNotSavedMessage("delete", auditNotSavedCount) }
          : {}),
      };
    }, { module: "Transactions" }),
  );

  // Bulk update transaction status
  ipcMain.handle(
    "transactions:bulk-update-status",
    wrapHandler(async (
      event: IpcMainInvokeEvent,
      transactionIds: string[],
      status: string,
    ): Promise<TransactionResponse> => {
      logService.info("Starting bulk status update", "Transactions", {
        count: transactionIds?.length || 0,
        status,
      });

      // Validate input
      if (!Array.isArray(transactionIds) || transactionIds.length === 0) {
        throw new ValidationError(
          "Transaction IDs must be a non-empty array",
          "transactionIds",
        );
      }

      // Validate status against the DERIVED domain (BACKLOG-2755).
      //
      // This gate does NOT go through `validateTransactionData` and must not
      // start to: that validator also enforces create-path rules this bulk
      // payload has no business satisfying. What it shares with the validator
      // now is the SOURCE of the legal values, so the two cannot disagree
      // about what a status is.
      if (!status || !isTransactionStatus(status)) {
        throw new ValidationError(
          `Status must be one of: ${TransactionStatusSchema.options.join(", ")}`,
          "status",
        );
      }

      // Validate each transaction ID
      const validatedIds: string[] = [];
      for (const id of transactionIds) {
        const validatedId = validateTransactionId(id);
        if (!validatedId) {
          throw new ValidationError(
            `Invalid transaction ID: ${id}`,
            "transactionIds",
          );
        }
        validatedIds.push(validatedId);
      }

      // TASK-984: Validate that manual transactions cannot be set to pending/rejected
      // These statuses are only meaningful for AI-detected transactions
      if (status === "pending" || status === "rejected") {
        const manualTransactionIds: string[] = [];
        for (const transactionId of validatedIds) {
          const tx = await transactionService.getTransactionDetails(transactionId);
          if (tx?.detection_source === "manual") {
            manualTransactionIds.push(transactionId);
          }
        }

        if (manualTransactionIds.length > 0) {
          throw new ValidationError(
            `Cannot set manual transactions to "${status}". Manual transactions can only be "active" or "closed".`,
            "status",
          );
        }
      }

      // Update each transaction
      let updatedCount = 0;
      const errors: string[] = [];
      // BACKLOG-3910d: locked deals are skipped one by one (an approved deal
      // may still be set to closed) and reported, never silently.
      const refusedIds: string[] = [];
      let auditNotSavedCount = 0;

      for (const transactionId of validatedIds) {
        if (refuseStatusChangeIfDealLocked(transactionId, status)) {
          refusedIds.push(transactionId);
          continue;
        }
        try {
          // Get transaction before update for audit logging
          const existingTransaction =
            await transactionService.getTransactionDetails(transactionId);
          // BACKLOG-3339: no "unknown" owner (see transactions:update).
          if (!existingTransaction) {
            throw new Error("This deal no longer exists.");
          }
          const userId = existingTransaction.user_id;
          const metadata = { updatedFields: ["status"], newStatus: status, bulkOperation: true };

          // BACKLOG-3339: one transaction per deal, holding the status change
          // and its audit entry. A failed entry cancels this deal only.
          // No cast on `status`: `isTransactionStatus` above has already
          // narrowed it to the schema-derived union (BACKLOG-2755).
          try {
            dbTransaction(() => {
              databaseService.updateTransactionSync(transactionId, { status });
              auditService.recordInTransaction({
                userId,
                action: "TRANSACTION_UPDATE",
                resourceType: "TRANSACTION",
                resourceId: transactionId,
                metadata,
              });
            });
          } catch (error) {
            auditService.recordFailure({
              userId,
              action: "TRANSACTION_UPDATE",
              resourceType: "TRANSACTION",
              resourceId: transactionId,
              metadata,
              errorMessage: dealChangeFailureCode(error),
            });
            if (isAuditNotRecorded(error)) auditNotSavedCount++;
            throw dealChangeUserError("update", error);
          }

          updatedCount++;
        } catch (err) {
          const errorMsg = err instanceof Error ? err.message : "Unknown error";
          logService.error("Failed to update transaction status", "Transactions", {
            transactionId,
            status,
            error: errorMsg,
            stack: err instanceof Error ? err.stack : undefined,
          });
          errors.push(`Failed to update ${transactionId}: ${errorMsg}`);
        }
      }

      logService.info("Bulk status update completed", "Transactions", {
        updatedCount,
        errorCount: errors.length,
      });

      return {
        success: errors.length === 0 && refusedIds.length === 0,
        updatedCount,
        errors: errors.length > 0 ? errors : undefined,
        ...(refusedIds.length > 0
          ? {
              refusedIds,
              error: `${refusedIds.length} locked deal${refusedIds.length > 1 ? "s were" : " was"} not changed. A deal with your broker, or a sealed deal, can't be changed (an approved deal can still be closed).`,
            }
          : auditNotSavedCount > 0
            ? { error: bulkAuditNotSavedMessage("update", auditNotSavedCount) }
            : {}),
      };
    }, { module: "Transactions" }),
  );

  // ============================================
  // AUTO-DETECT START DATE (TASK-1974)
  // ============================================

  /**
   * Get the earliest communication date for a set of contacts.
   * Used by the audit wizard to auto-detect the transaction start date.
   */
  ipcMain.handle(
    "transactions:get-earliest-communication-date",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      contactIds: string[],
      userId: string,
    ): Promise<{ success: boolean; date?: string | null; error?: string }> => {
      validateUserId(userId);

      if (!Array.isArray(contactIds) || contactIds.length === 0) {
        return { success: true, date: null };
      }

      // Validate each contact ID
      for (const id of contactIds) {
        validateContactId(id);
      }

      const date = getEarliestCommunicationDate(contactIds, userId);

      return { success: true, date: date || null };
    }, { module: "Transactions" }),
  );

  // ============================================

  /**
   * BACKLOG-1832: Mount-time inflight-sync query.
   *
   * The `transactions:auto-sync-started` push event is fired synchronously
   * inside the CREATE IPC handler — BEFORE the renderer navigates and mounts
   * TransactionDetails, so the event is always missed by the component's
   * subscription. This query channel lets TransactionDetails check, on mount,
   * whether the background sync is still in flight so it can show the spinner
   * retroactively without polling.
   */
  ipcMain.handle(
    "transactions:is-auto-sync-in-flight",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: unknown,
    ): Promise<{ success: boolean; inFlight: boolean }> => {
      const validatedId = typeof transactionId === "string" && transactionId.trim()
        ? transactionId.trim()
        : null;
      return { success: true, inFlight: validatedId ? isAutoSyncInFlight(validatedId) : false };
    }, { module: "Transactions" }),
  );

  // ============================================
  // BACKLOG-2013 — ADMIN / SUPPORT UNFREEZE
  // ============================================
  //
  // Clears the export-freeze marker so a genuine post-export typo can be
  // corrected. MINIMAL surface for now: a guarded IPC + audited db write. A
  // richer admin-portal UI is a deferred follow-up. Requires a non-empty
  // `reason` (compliance: every unfreeze must be justified + audit-logged).
  ipcMain.handle(
    "transactions:admin-unfreeze",
    wrapHandler(async (
      _event: IpcMainInvokeEvent,
      transactionId: unknown,
      reason: unknown,
      actor?: unknown,
    ): Promise<TransactionResponse & { wasFrozen?: boolean }> => {
      const validatedTransactionId = validateTransactionId(transactionId);
      if (!validatedTransactionId) {
        throw new ValidationError(
          "Transaction ID validation failed",
          "transactionId",
        );
      }

      const trimmedReason =
        typeof reason === "string" ? reason.trim() : "";
      if (trimmedReason.length === 0) {
        return {
          success: false,
          error: "An unfreeze reason is required (compliance).",
        };
      }

      const actorLabel =
        typeof actor === "string" && actor.trim().length > 0
          ? actor.trim()
          : undefined;

      const result = await transactionService.adminUnfreezeTransaction(
        validatedTransactionId,
        trimmedReason,
        actorLabel,
      );

      logService.info("Transaction unfrozen (admin)", "Transactions", {
        transactionId: validatedTransactionId,
        wasFrozen: result.wasFrozen,
      });

      return { success: true, wasFrozen: result.wasFrozen };
    }, { module: "Transactions" }),
  );
}
