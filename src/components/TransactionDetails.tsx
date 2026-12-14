/**
 * TransactionDetails Component
 * Shows full details of a single transaction
 *
 * This is the main orchestration component that composes:
 * - TransactionHeader: Header with dynamic styling and action buttons
 * - TransactionTabs: Tab navigation
 * - TransactionDetailsTab: Details tab content
 * - TransactionContactsTab: Contacts tab with AI suggestions
 * - Various modal dialogs
 */
import React, { useState, useEffect, useCallback, useMemo, useRef, useLayoutEffect } from "react";
import { logAfterNextPaint, logOpenPath, nowMs } from "../utils/openPathTiming";
import { getRendererStallPhase, setRendererStallPhase } from "../utils/rendererStallLogger";
import { registerOpenTransaction } from "../utils/openTransactionRegistry";
import { transactionOpenService } from "../services/transactionOpenService";
import { cloudSyncService } from "../services/cloudSyncService";
import { ResponsiveModal, MODAL_PANEL } from "./common/ResponsiveModal";
import type { Transaction } from "@/types";
import { transactionService } from '../services';
import ExportModal from "./ExportModal";
import AuditTransactionModal from "./AuditTransactionModal";
import { useNotification } from "../hooks/useNotification";
import type {
  NotificationAction,
  NotificationOptions,
} from "./ui/Notification/types";
import { useTransactionStatusUpdate } from "../hooks/useTransactionStatusUpdate";
import { useSyncOrchestrator } from "../hooks/useSyncOrchestrator";
import { useNetwork } from "../contexts/NetworkContext";
import { useContactNameMap } from "../hooks/useContactNameMap";

// Import from transactionDetails module
import {
  useTransactionDetails,
  useTransactionTabs,
  useTransactionCommunications,
  useSuggestedContacts,
  useTransactionMessages,
  useTransactionAllAttachments,
  useAttachmentCounts,
  TransactionHeader,
  TransactionTabs,
  TransactionDetailsTab,
  TransactionEmailsTab,
  TransactionMessagesTab,
  TransactionAttachmentsTab,
  DeleteConfirmModal,
  UnlinkEmailModal,
  EmailViewModal,
  RejectReasonModal,
  EditContactsModal,
} from "./transactionDetailsModule";
// Import ReviewNotesPanel for displaying broker feedback (BACKLOG-395)
import { ReviewNotesPanel } from "./transactionDetailsModule/components/ReviewNotesPanel";
// Import Submit for Review components (BACKLOG-391)
import { SubmitForReviewModal } from "./transactionDetailsModule/components/modals/SubmitForReviewModal";
// BACKLOG-2791 / BACKLOG-2792: the Needs Review queue and the merged Complete flow.
import { useReviewQueue } from "./transactionDetailsModule/hooks/useReviewQueue";
import { useTextThreads } from "./transactionDetailsModule/hooks/useTextThreads";
import { useResolvedContactNames } from "./transactionDetailsModule/hooks/useResolvedContactNames";
import { useCompleteTransaction } from "./transactionDetailsModule/hooks/useCompleteTransaction";
import { useDealLock } from "./transactionDetailsModule/hooks/useDealLock";
import { DealLockNotice } from "./transactionDetailsModule/components/DealLockNotice";
import { DEAL_LOCK_EDIT_TOOLTIP, DEAL_LOCK_SYNC_TOOLTIP } from "../utils/dealLock";
import { NeedsReviewScreen } from "./transactionDetailsModule/components/NeedsReviewScreen";
import { ReviewPromptDialog } from "./transactionDetailsModule/components/ReviewPromptDialog";
import { ChecklistWarningDialog } from "./transactionDetailsModule/components/ChecklistWarningDialog";
import {
  readUncheckedRequiredItems,
  type UncheckedRequiredItem,
} from "../services/checklistWarningGate";
import { ReviewQueueSection } from "./transactionDetailsModule/components/ReviewQueueSection";
import { useSubmitForReview } from "./transactionDetailsModule/hooks/useSubmitForReview";
import type {
  AutoLinkResult,
  RemovedTransactionContactSummary,
} from "./transactionDetailsModule/components/modals/EditContactsModal";

import type { TransactionTab, HighlightTarget } from "./transactionDetailsModule/types";
import type { EmailThread } from "./transactionDetailsModule/components/EmailThreadCard";
import { restoreRemovedEmailsByContentIds, type EmailUndoOutcome } from "./transactionDetailsModule/utils/undoMoveRestore";
import { isEmailMessage } from '@/utils/channelHelpers';
import logger from '../utils/logger';
import { OfflineNotice } from './common/OfflineNotice';
// BACKLOG-3476: the Checklist tab.
import { useSessionStrictFeatureState } from "../contexts/StrictFeatureContext";
import { useTransactionChecklist } from "./transactionDetailsModule/hooks/useTransactionChecklist";
import { TransactionChecklistTab } from "./transactionDetailsModule/components/checklist/TransactionChecklistTab";
import { ChecklistOverviewSection } from "./transactionDetailsModule/components/checklist/ChecklistOverviewSection";

interface TransactionDetailsComponentProps {
  transaction: Transaction;
  onClose: () => void;
  onTransactionUpdated?: () => void;
  /** If true, shows approve/reject buttons instead of export/delete (for pending review) */
  isPendingReview?: boolean;
  /** User ID for feedback recording */
  userId?: string;
  /**
   * Toast handler for success messages - if provided, uses parent's toast system.
   * BACKLOG-2390: accepts an optional inline action (e.g. Undo) for move toasts.
   */
  onShowSuccess?: (message: string, options?: NotificationOptions) => void;
  /** Toast handler for error messages - if provided, uses parent's toast system */
  onShowError?: (message: string) => void;
  /** Initial tab to display when opening TransactionDetails */
  initialTab?: TransactionTab;
  /**
   * BACKLOG-1876: Optional highlight target to seed on mount, used when the
   * transaction is opened from a global search hit so the BACKLOG-1869 viewer
   * scrolls+highlights the matching email/text card immediately.
   */
  initialHighlight?: HighlightTarget | null;
  /**
   * BACKLOG-2890: Mac Messages auto-sync is held because the messages-source
   * preference could not be read (useAutoRefresh `messagesSyncHeld`).
   */
  messagesSyncHeld?: boolean;
  /** BACKLOG-2890: re-read the preference, then run the normal sync (app.triggerRefresh). */
  onRetryMessagesRead?: () => void | Promise<void>;
  /** BACKLOG-2890: open Settings at Messages (app.openSettings("settings-messages")). */
  onChooseMessagesSource?: () => void;
}

/**
 * TransactionDetails Component
 * Shows full details of a single transaction
 */
function TransactionDetails({
  transaction: transactionProp,
  onClose,
  onTransactionUpdated,
  isPendingReview = false,
  userId,
  onShowSuccess,
  onShowError,
  initialTab = "overview",
  initialHighlight = null,
  messagesSyncHeld = false,
  onRetryMessagesRead,
  onChooseMessagesSource,
}: TransactionDetailsComponentProps) {
  // Local state to track transaction - allows updates from edit modal
  // without requiring parent to re-render
  const [transaction, setTransaction] = useState(transactionProp);

  // Sync with prop when parent updates (e.g., list refresh)
  useEffect(() => {
    setTransaction(transactionProp);
  }, [transactionProp]);

  // BACKLOG-4065: support tickets carry the id of the open transaction.
  // Id only; the returned cleanup removes this mount's own entry.
  useEffect(() => registerOpenTransaction(transaction.id), [transaction.id]);

  // BACKLOG-3965: record that this deal was opened (the Dashboard's Recent
  // panel). Once per open: the ref holds the id already written, so StrictMode's
  // second effect run writes nothing. A deal still pending review is not
  // opened yet. The service never throws; a failed write leaves the deal open.
  const recordedOpenIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (isPendingReview || recordedOpenIdRef.current === transaction.id) return;
    recordedOpenIdRef.current = transaction.id;
    void transactionOpenService.recordOpen(transaction.id);
  }, [transaction.id, isPendingReview]);

  // BACKLOG-4273: opening a deal asks main for one Keepr Cloud pass now, so a change an AI app made meanwhile
  // arrives without waiting for the minute. Nothing waits for it: the screen reads the local database as before
  // and re-reads on the pass's existing signals (cloud-todos:changed, transaction-checklists-changed). Once per
  // opened id (the ref holds it); main skips it when Keepr Cloud is off, a pass is running, the upload is backed
  // off, or any pass started under 15 s ago.
  const pullRequestedIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (pullRequestedIdRef.current === transaction.id) return;
    pullRequestedIdRef.current = transaction.id;
    void cloudSyncService.pullNow();
  }, [transaction.id]);

  // BACKLOG-3884: open-path timing in main.log — mount -> first paint, and
  // mount -> the Overview contacts painted. A renderer stall in between is
  // attributed to phase "transaction-open".
  const mountedAtRef = useRef<number>(nowMs());
  const overviewPaintLoggedRef = useRef(false);
  useEffect(() => {
    setRendererStallPhase("transaction-open");
    logOpenPath(`details mount tab=${initialTab}`);
    logAfterNextPaint("details first paint", mountedAtRef.current);
    // once per open (initialTab is the tab it opened on)
    return () => {
      if (getRendererStallPhase() === "transaction-open") setRendererStallPhase(null);
    };
  }, []);

  // BACKLOG-1762: address -> contact display_name map, resolves From/To names
  // from Contacts when the email header carries no name.
  const emailNameMap = useContactNameMap(userId ?? transaction?.user_id);

  // Toast notifications - use props if provided, otherwise notify directly.
  // BACKLOG-2447: the fallback used to be a *local* useToast whose container
  // this component rendered itself. Both paths now reach the same app-level
  // container, so the prop is only about letting a parent intercept.
  const { notify } = useNotification();
  const showSuccess = onShowSuccess || notify.success;
  const showError = onShowError || notify.error;
  // TASK-2070: Warning toast for provider errors (no parent prop for warnings)
  const showWarning = notify.warning;

  // Transaction data hook
  const {
    communications,
    contactAssignments,
    resolvedSuggestions,
    loading,
    loadDetails: loadDetailsEmails,
    loadCommunications,
    refreshCommunicationsSilently,
    refreshContactsSilently,
    setResolvedSuggestions,
    updateSuggestedContacts,
    removeCommunicationsByIds,
  } = useTransactionDetails(transaction);

  useEffect(() => {
    if (loading || overviewPaintLoggedRef.current) return;
    overviewPaintLoggedRef.current = true;
    logAfterNextPaint("overview painted", mountedAtRef.current, "transaction-open");
  }, [loading]);

  // Tab state hook - use initialTab prop
  const { activeTab, setActiveTab } = useTransactionTabs(initialTab);

  // BACKLOG-3966 PR-3: the Checklist tab shows on every plan (My items need no
  // plan); the plan decides only the template-checklist actions inside it.
  // Never while the plan is still being read. Resolved once per session above
  // this modal (StrictFeatureProvider), so the tab renders on the first frame
  // with the others; each open re-asks main in the background. Once shown it
  // stays (a background re-ask never returns to "pending"), so there is no
  // fall-back-to-Overview case left.
  const checklistGate = useSessionStrictFeatureState("transaction_checklists");
  const checklist = useTransactionChecklist(transaction.id);
  const showChecklist = checklistGate !== "pending";

  // BACKLOG-1869: highlight target produced by the linked-content search; consumed
  // by the Emails or Messages tab to scroll+highlight the matching conversation card.
  // BACKLOG-1876: seeded from `initialHighlight` when opened from a global search hit.
  const [highlightTarget, setHighlightTarget] = useState<HighlightTarget | null>(
    initialHighlight,
  );
  const clearHighlightTarget = useCallback(() => setHighlightTarget(null), []);

  const handleNavigateToTab = useCallback(
    (payload: { tab: TransactionTab; highlight?: HighlightTarget }) => {
      setActiveTab(payload.tab);
      if (payload.highlight) setHighlightTarget(payload.highlight);
    },
    [setActiveTab],
  );

  // PERF: Load only the channel needed for the active tab.
  // Overview only needs contacts (loaded by loadOverview on mount).
  // Emails tab loads only email comms; Messages tab loads only text comms.
  const loadedChannelsRef = React.useRef<Set<string>>(new Set());
  // BACKLOG-3476 (SR B1): the email load in flight (or finished) for this
  // transaction. Every caller of ensureEmailsLoaded awaits THIS promise, so a
  // second caller never resolves before the data arrives.
  const emailLoadRef = React.useRef<Promise<void> | null>(null);

  // BACKLOG-3884: the Texts tab reads a conversation list and pages, never every
  // linked text (183k rows / ~152 MB in one reply on the PC). Loaded the first
  // time the tab is shown; every later text change re-reads the list in place.
  const textThreads = useTextThreads(transaction.id, transaction.started_at, transaction.closed_at);
  const refreshTextThreads = textThreads.refresh;
  const refreshTextThreadsIfLoaded = useCallback(async (): Promise<void> => {
    if (loadedChannelsRef.current.has("text")) await refreshTextThreads();
  }, [refreshTextThreads]);
  // The details reload (after a sync, a contact edit) reads emails only; the
  // texts follow through the list.
  const loadDetails = useCallback(async (): Promise<void> => {
    await loadDetailsEmails();
    await refreshTextThreadsIfLoaded();
  }, [loadDetailsEmails, refreshTextThreadsIfLoaded]);
  // BACKLOG-1888: StrictMode-safe highlight reset — compare the previous transaction
  // id rather than counting effect runs. The old boolean guard (didMountRef) flipped
  // to true after StrictMode's first run, so run 2 was misinterpreted as a real
  // transaction change and wiped the seeded initialHighlight.
  //
  // With a value comparison:
  //   StrictMode run 1: prev=null → skip reset, record id.
  //   StrictMode run 2: prev===id → skip reset (same transaction, not a change).
  //   Real navigation to a new transaction: prev!==id → reset highlight.
  //
  // The loadedChannelsRef.clear() stays UNCONDITIONAL (SR directive: always clear
  // the channel cache on every effect run, even the StrictMode double-invoke).
  const prevTransactionIdRef = React.useRef<string | null>(null);
  useEffect(() => {
    loadedChannelsRef.current.clear();
    emailLoadRef.current = null;
    const prev = prevTransactionIdRef.current;
    if (prev !== null && prev !== transaction.id) {
      setHighlightTarget(null);
    }
    prevTransactionIdRef.current = transaction.id;
  }, [transaction.id]);

  useEffect(() => {
    if (activeTab === "emails" && !loadedChannelsRef.current.has("email")) {
      loadedChannelsRef.current.add("email");
      emailLoadRef.current = loadCommunications("email");
    } else if (activeTab === "messages" && !loadedChannelsRef.current.has("text")) {
      loadedChannelsRef.current.add("text");
      void textThreads.load();
    }
    // BACKLOG-322: the Attachments tab no longer piggybacks on email
    // communications — useTransactionAllAttachments loads its own unified data.
  }, [activeTab, loadCommunications, textThreads.load]);

  // BACKLOG-3476 (SR condition 1): the checklist link picker needs the emails
  // even when the Emails tab was never opened. SILENT on purpose:
  // loadCommunications flips `loading`, and with no contacts the early return
  // below swaps this whole modal for a spinner, unmounting the picker. Marking
  // the channel loaded means opening the Emails tab later does not fetch again.
  //
  // SR B1: a caller that finds the channel already marked awaits the load that
  // marked it (silent or loud), never an early return; otherwise the picker
  // says "No email threads" while the emails are still on their way. Under
  // StrictMode the picker's effect runs twice, and the second run awaits the
  // first run's fetch.
  // Known limit: the silent loader logs and swallows a failed fetch, so after a
  // failure the picker offers no threads. It can only under-offer; main still
  // decides every link it is asked to write.
  const ensureEmailsLoaded = useCallback((): Promise<void> => {
    if (loadedChannelsRef.current.has("email")) {
      return emailLoadRef.current ?? Promise.resolve();
    }
    loadedChannelsRef.current.add("email");
    const load = refreshCommunicationsSilently("email");
    emailLoadRef.current = load;
    return load;
  }, [refreshCommunicationsSilently]);

  // Communications hook
  const {
    unlinkingCommId,
    showUnlinkConfirm,
    viewingEmail,
    setShowUnlinkConfirm,
    setViewingEmail,
    handleUnlinkCommunication,
  } = useTransactionCommunications();

  // BACKLOG-1781: full thread stored while the unlink-confirm modal is open so
  // handleUnlink can call unlinkCommunication for every constituent backend thread.
  const [showUnlinkThread, setShowUnlinkThread] = useState<EmailThread | null>(null);
  // BACKLOG-1780: bump after each successful unlink → RemovedEmailsSection refetches silently.
  const [removedRefreshKey, setRemovedRefreshKey] = useState(0);
  // BACKLOG-2367: same two pieces for the removed-CONTACTS section on Overview.
  // The open state is lifted here, above the Key Contacts loading spinner, so a
  // restore never collapses the section (the BACKLOG-1780 invariant).
  const [removedContactsOpen, setRemovedContactsOpen] = useState(false);
  const [removedContactsRefreshKey, setRemovedContactsRefreshKey] = useState(0);

  // Suggested contacts hook
  const {
    processingContactId,
    processingAll,
    handleAcceptSuggestion,
    handleRejectSuggestion,
    handleAcceptAll,
  } = useSuggestedContacts(transaction);

  // Messages hook — uses pre-loaded communications to avoid duplicate getDetails call
  const {
    messages: textMessages,
    error: messagesError,
  } = useTransactionMessages(transaction, communications);

  // BACKLOG-3884: sticky "a tab that shows attachments has been opened".
  // Idempotent render-time write: it only ever flips false -> true.
  const attachmentsWantedRef = useRef(false);
  if (activeTab === "attachments" || activeTab === "checklist") {
    attachmentsWantedRef.current = true;
  }
  const attachmentsWanted = attachmentsWantedRef.current;

  // BACKLOG-322 Phase A: unified attachments hook — loads ALL attachments (email
  // + text/iMessage) for the transaction via a dedicated IPC query, independent
  // of which communications channels have been loaded. No audit-date window is
  // applied (matches the Emails/Texts tabs, which show all linked content).
  // BACKLOG-3730: `inWindowIds` marks the ones inside the transaction dates
  // (main's submit window), which the Attachments tab shows by default.
  const {
    attachments,
    loading: attachmentsLoading,
    error: attachmentsError,
    refresh: refreshAttachments,
    inWindowIds: attachmentsInWindowIds,
  } = useTransactionAllAttachments(transaction.id, undefined, undefined, {
    startedAt: transaction.started_at,
    closedAt: transaction.closed_at,
    // BACKLOG-3884: only the Attachments and Checklist tabs read these, and the
    // reader blocks main for ~0.8 s per open on a large deal. Load the first
    // time either tab is shown, then keep it loaded (and refreshable) for the
    // rest of this open.
    enabled: attachmentsWanted,
  });

  // Refresh messages by reloading text communications from the parent state.
  // This ensures derivedMessages (from useTransactionMessages) updates correctly,
  // unlike the local refresh which updates fetchedMessages but gets overridden
  // by the non-null derivedMessages. (TASK-2023)
  // BACKLOG-322: also refetch the unified attachments so the Attachments tab
  // reflects a just-attached (or unlinked) text without a manual reload.
  const refreshMessages = useCallback(async () => {
    await refreshTextThreads();
    refreshAttachments();
    // BACKLOG-2838: the text counter on the card behind this modal counts the
    // linked set that just moved. See notifyCardCounters below.
    onTransactionUpdated?.();
  }, [refreshTextThreads, refreshAttachments, onTransactionUpdated]);

  // BACKLOG-3785: after Attach Messages, fetch only the texts that changed
  // instead of every linked text (107 MB / multi-second freeze on a 106k-text
  // deal). Falls back to the full reload when there is nothing held to diff
  // against. Attachments and the card counter refresh exactly as above.
  // BACKLOG-3884: the texts are no longer held, so there is nothing to diff:
  // the conversation list is re-read (a few KB) and open conversations re-read
  // their pages.
  const refreshMessagesAfterAttach = useCallback(async () => {
    await refreshTextThreads();
    refreshAttachments();
    onTransactionUpdated?.();
  }, [refreshTextThreads, refreshAttachments, onTransactionUpdated]);

  // Accurate attachment counts from database (TASK-1781)
  // PERF: Lazy-loaded — only fetched when Submit modal opens (takes ~1.3s)
  const { counts: dbAttachmentCounts, refresh: loadAttachmentCounts } = useAttachmentCounts(
    transaction.id,
    undefined,
    undefined,
    true, // lazy: don't auto-load on mount
  );

  // Global sync orchestrator state - disable transaction Sync buttons when dashboard sync is running
  const { isRunning: globalSyncRunning } = useSyncOrchestrator();

  // TASK-2074: Network status for disabling sync buttons when offline
  const { isOnline } = useNetwork();

  // Transaction status update hook
  const { state: statusState, approve, reject, restore } = useTransactionStatusUpdate(userId);
  const { isApproving, isRejecting, isRestoring } = statusState;

  // Filter emails only for Details tab
  const emailCommunications = useMemo(() => {
    return communications.filter((comm) => isEmailMessage(comm));
  }, [communications]);

  // Note: conversation/message count for tabs now uses transaction.text_thread_count
  // (stored count) instead of computing from dynamically loaded textMessages array.
  // This ensures correct counts display even before data loads (BACKLOG-415).

  // Modal states
  const [showExportModal, setShowExportModal] = useState<boolean>(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState<boolean>(false);
  // BACKLOG-3339: one delete at a time. A second click while the first is in
  // flight would reach a deal that is already gone and show "This deal no
  // longer exists." after a successful delete. The ref blocks a click that
  // lands before the button re-renders as disabled.
  const deleteInFlightRef = useRef(false);
  const [isDeleting, setIsDeleting] = useState<boolean>(false);
  const [showRejectReasonModal, setShowRejectReasonModal] = useState<boolean>(false);
  const [rejectReason, setRejectReason] = useState<string>("");
  const [showEditModal, setShowEditModal] = useState<boolean>(false);
  const [showEditContactsModal, setShowEditContactsModal] = useState<boolean>(false);
  const [syncingCommunications, setSyncingCommunications] = useState<boolean>(false);
  // BACKLOG-3910: a locked deal (with the broker, or sealed) gets nothing automatic,
  // so its Sync buttons are disabled with this tooltip and one notice explains why.
  const dealLock = useDealLock(transaction);
  const syncLockedTooltip = dealLock.reason ? DEAL_LOCK_SYNC_TOOLTIP[dealLock.reason] : undefined;
  // BACKLOG-3910 (founder 2026-10-11): a locked deal is read-only, so Edit contacts
  // and Attach are disabled too. The main-process handlers refuse as well.
  const editLockedTooltip = dealLock.reason ? DEAL_LOCK_EDIT_TOOLTIP[dealLock.reason] : undefined;
  const [syncingMessages, setSyncingMessages] = useState<boolean>(false);
  const [showSubmitModal, setShowSubmitModal] = useState<boolean>(false);

  // ---- BACKLOG-2791 / BACKLOG-2792 -------------------------------------
  // One review-state read feeds the badge, S2, P2 and the Complete gate.
  const [showNeedsReview, setShowNeedsReview] = useState<boolean>(false);
  const reviewQueue = useReviewQueue(transaction.id);
  // BACKLOG-3477: the unticked-required-items warning, shown BEFORE the Submit
  // for Review window opens. `null` = not showing.
  const [checklistWarning, setChecklistWarning] = useState<UncheckedRequiredItem[] | null>(null);
  // Every openSubmitFlow run takes a number; only the newest may act on its
  // reads. Go back / Continue anyway bump it too, so a read still in flight
  // from an earlier click can never re-raise the warning or open the window.
  const submitFlowSeqRef = useRef(0);
  const openSubmitFlow = useCallback(async () => {
    const seq = ++submitFlowSeqRef.current;
    try {
      const refreshed = await transactionService.getDetails(transaction.id);
      if (refreshed.success && refreshed.data) setTransaction(refreshed.data);
    } catch (err) {
      logger.error("Failed to refresh transaction before submit:", err);
    }
    if (seq !== submitFlowSeqRef.current) return;
    loadAttachmentCounts();
    // BACKLOG-3477 — warn, never block. Only when the plan allows checklists:
    // for any other gate value the Checklist tab is read-only, so the agent
    // could not act on the warning.
    //
    // The read is fresh, at click time — not `checklist.data`, which is only
    // as current as the last event the tab's hook handled.
    //
    // The warning reflects the checklist at the moment Complete is pressed.
    // Main can still write checklists after this read, and nothing re-checks:
    //  - a status sync moving the deal to needs_changes pulls the broker's
    //    added checklists (submissionSyncService `beforeStatusWrite`);
    //  - every sync pass retries a broker checklist pull that failed earlier
    //    (`retryOwedReviewChecklistPulls`);
    //  - the resubmit itself pulls owed broker checklists before its snapshot
    //    (submissionService `pullOwedReviewChecklistsBeforeResubmit`).
    // The Submit for Review window no longer warns a second time (PM ruling,
    // BACKLOG-3477): the warning never blocks, and the resubmit-time pull lands
    // after every point the app could read anyway.
    if (checklistGate === "allowed") {
      const unchecked = await readUncheckedRequiredItems(transaction.id);
      if (seq !== submitFlowSeqRef.current) return;
      if (unchecked.length > 0) {
        setChecklistWarning(unchecked);
        return;
      }
    }
    setShowSubmitModal(true);
  }, [transaction.id, checklistGate]);
  /** Warning "Go back": close it, open nothing. */
  const handleChecklistWarningGoBack = useCallback(() => {
    submitFlowSeqRef.current++;
    setChecklistWarning(null);
  }, []);
  /** Warning "Continue anyway": open the Submit for Review window. */
  const handleChecklistWarningContinue = useCallback(() => {
    submitFlowSeqRef.current++;
    setChecklistWarning(null);
    setShowSubmitModal(true);
  }, []);
  // BACKLOG-3498: the submit dialog has saved the confirmed dates. Re-read the
  // row now — not on submit success — so the tabs and the Edit form (which
  // prefills from `transaction`) hold the saved dates even if the submit fails.
  const rereadAfterDatesSaved = useCallback(async () => {
    try {
      const refreshed = await transactionService.getDetails(transaction.id);
      if (refreshed.success && refreshed.data) setTransaction(refreshed.data);
    } catch (err) {
      logger.error("Failed to refresh transaction after saving dates:", err);
    }
  }, [transaction.id]);
  // T1 — the sync runs on EVERY open. The renderer owns this call because it is
  // the one that advances the watermark, which is what makes `added` mean "new
  // since you last looked" rather than "inserted by this particular call": the
  // on-open provider fetch has usually queued the same items microseconds
  // earlier under "background", and counting only our own inserts would report
  // 0 for exactly the mail P2 exists to announce.
  //
  // Keyed on the transaction id ONLY, via a ref for the callback: this must fire
  // once per open, and runSync's own identity changes whenever the queue does,
  // so depending on it directly would re-sync in a loop.
  const runSyncRef = useRef(reviewQueue.runSync);
  runSyncRef.current = reviewQueue.runSync;
  useEffect(() => {
    void runSyncRef.current("open");
  }, [transaction.id]);

  // Handles across every TEXT item in the queue, resolved independently of the
  // Texts tab — the review screen can be opened from any tab.
  const reviewTextHandles = useMemo(
    () =>
      Array.from(
        new Set(
          reviewQueue.items
            .filter((i) => i.kind === "text")
            .flatMap((i) => i.display.threadParticipants),
        ),
      ),
    [reviewQueue.items],
  );
  const reviewContactNames = useResolvedContactNames(reviewTextHandles, userId);


  // BACKLOG-2791: review actions were silent. Every other destructive or
  // state-changing action in this screen toasts ("2 emails restored"), so these
  // reuse the same showSuccess/showError helpers and the same "N noun verbed"
  // phrasing rather than introducing a second convention.
  const reviewNoun = useCallback(
    (ids: string[]) => {
      const kinds = new Set(
        reviewQueue.items.filter((i) => ids.includes(i.id)).map((i) => i.kind),
      );
      const noun = kinds.size === 1 && kinds.has("text") ? "conversation" : "email";
      return ids.length === 1 ? noun : `${noun}s`;
    },
    [reviewQueue.items],
  );

  const handleApproveReview = useCallback(
    async (ids: string[]) => {
      const noun = reviewNoun(ids);
      try {
        await reviewQueue.approve(ids);
        showSuccess(`${ids.length} ${noun} linked to this transaction`);
      } catch (err) {
        showError(`Could not link ${noun}`);
      }
    },
    [reviewQueue, reviewNoun, showSuccess, showError],
  );

  const handleRejectReview = useCallback(
    async (ids: string[]) => {
      const noun = reviewNoun(ids);
      try {
        await reviewQueue.reject(ids);
        // "removed" — the same word the Removed section uses, because that is
        // exactly where the item now is.
        showSuccess(`${ids.length} ${noun} removed`);
      } catch (err) {
        showError(`Could not remove ${noun}`);
      }
    },
    [reviewQueue, reviewNoun, showSuccess, showError],
  );

  const complete = useCompleteTransaction({
    transactionId: transaction.id,
    refreshReviewState: reviewQueue.refresh,
    openExport: () => setShowExportModal(true),
    openSubmit: () => { void openSubmitFlow(); },
    openNeedsReview: () => setShowNeedsReview(true),
  });
  /**
   * BACKLOG-2885 — the license branch, read ONCE per render so the header's two
   * license-dependent props cannot disagree with each other or with the branch
   * Complete will actually take.
   */
  const completeTarget = complete.resolveTarget();
  // BACKLOG-1832: true while the background create-trigger sync is in flight for THIS transaction.
  // Drives the "fetching emails…" indicator on the empty emails tab.
  const [autoSyncRunning, setAutoSyncRunning] = useState<boolean>(false);
  // BACKLOG-2294: true while a BACKGROUND messages sync/import is in flight for the
  // user (audit-date-change / create auto-import, the orchestrator's post-login sync's
  // message import, or the 2293 re-sync expansion). Drives the Texts "Sync" button's
  // active affordance so it reads "working" instead of a dead disabled gray.
  const [messagesSyncInFlight, setMessagesSyncInFlight] = useState<boolean>(false);

  // BACKLOG-3595: a broker review changed this deal's submission status while
  // the details are open. `transaction` is local state seeded from the list
  // row at open, so a list re-read never reaches it — the header needs its own
  // subscriber. Re-read via getOverview (get-details would start a background
  // sync) and patch only the two fields the status sync writes.
  // BACKLOG-3595 follow-up: the same event also re-reads the checklists — main
  // pulls a broker-added checklist and commits it before it emits. Beside the
  // header re-read, not inside it, so a failed header read cannot skip it.
  // `refresh` never shows loading and keeps the last good checklist on a
  // failed read, so an open tab and an unsaved note survive.
  const refreshChecklist = checklist.refresh;
  useEffect(() => {
    const subscribe = window.api?.transactions?.onSubmissionStatusChanged;
    if (typeof subscribe !== "function") return;
    const transactionId = transaction.id;
    return subscribe((data) => {
      if (data.transactionId !== transactionId) return;
      void refreshChecklist();
      void window.api.transactions
        .getOverview(transactionId)
        .then((result) => {
          if (!result.success || !result.transaction) return;
          const fresh = result.transaction;
          setTransaction((prev) =>
            prev.id === transactionId
              ? {
                  ...prev,
                  submission_status: fresh.submission_status,
                  last_review_notes: fresh.last_review_notes,
                }
              : prev
          );
        })
        .catch(() => {
          /* non-critical: the next event or open re-reads it */
        });
    });
  }, [transaction.id, refreshChecklist]);

  // BACKLOG-3595 follow-up: main landed a broker checklist with no status
  // change (an owed pull retried by the sync pass, or pulled before a
  // resubmit). Same re-read, same transaction guard; no header re-read.
  useEffect(() => {
    const subscribe = window.api?.transactions?.onChecklistsChanged;
    if (typeof subscribe !== "function") return;
    const transactionId = transaction.id;
    return subscribe((data) => {
      if (data.transactionId !== transactionId) return;
      void refreshChecklist();
    });
  }, [transaction.id, refreshChecklist]);

  // BACKLOG-1832: Subscribe to background auto-sync lifecycle events so the UI
  // reflects the in-flight fetch state and auto-refreshes when emails arrive.
  useEffect(() => {
    if (!window.api.onTransactionAutoSyncStarted || !window.api.onTransactionAutoSyncComplete) {
      return;
    }

    const unsubStarted = window.api.onTransactionAutoSyncStarted((data) => {
      if (data.transactionId !== transaction.id) return;
      setAutoSyncRunning(true);
    });

    const unsubComplete = window.api.onTransactionAutoSyncComplete((data) => {
      if (data.transactionId !== transaction.id) return;
      setAutoSyncRunning(false);

      if (data.ran) {
        // Refresh the email list silently (no loading spinner, no scroll jump).
        if (loadedChannelsRef.current.has("email")) {
          void refreshCommunicationsSilently("email");
        }
        // Refresh the transaction row (email_count badge) via getOverview —
        // this does NOT trigger another auto-sync, avoiding a notification cycle.
        void (window.api.transactions.getOverview(transaction.id) as Promise<{
          success: boolean;
          transaction?: { email_count?: number };
        }>).then((result) => {
          if (result.success && result.transaction) {
            const ec = result.transaction.email_count;
            if (typeof ec === "number") {
              setTransaction((prev) => ({ ...prev, email_count: ec }));
            }
          }
        }).catch(() => { /* non-critical */ });
      }
    });

    // BACKLOG-1832 spinner timing fix: `transactions:auto-sync-started` is sent
    // from the main process BEFORE the CREATE IPC response returns, so it always
    // fires before this component mounts and subscribes. We close the race by
    // querying the main-process inflight registry immediately after subscribing.
    // By querying AFTER the subscriptions above are registered, any concurrent
    // `complete` event will first remove the transactionId from inflightSyncs
    // (and set inFlight: false) before our query resolves — preventing false-positives.
    void window.api.transactions.isAutoSyncInFlight?.(transaction.id)
      .then((result) => {
        if (result?.inFlight) {
          setAutoSyncRunning(true);
        }
      })
      .catch(() => { /* non-critical */ });

    return () => {
      unsubStarted();
      unsubComplete();
    };
  }, [transaction.id, refreshCommunicationsSilently]);

  // BACKLOG-2292 (Layer 2): when a background messages sync completes (date-change
  // or create auto-import + expansion), silently refresh the TEXT list so newly
  // imported/expanded messages appear without a manual Sync. The import is
  // user-global, so a null transactionId means "affects all" and still refreshes.
  useEffect(() => {
    if (!window.api.transactions.onMessagesSyncComplete) return;
    const unsub = window.api.transactions.onMessagesSyncComplete((data) => {
      if (!data.ran) return;
      if (data.transactionId && data.transactionId !== transaction.id) return;
      void refreshTextThreadsIfLoaded();
    });
    return () => {
      unsub();
    };
  }, [transaction.id, refreshTextThreadsIfLoaded]);

  // BACKLOG-2294: reflect a BACKGROUND messages sync as "working" on the Texts sync
  // button. The macOS Messages importer streams `messages:import-progress` while it
  // runs; the BACKLOG-2292 `onMessagesSyncComplete` marks the transaction-triggered
  // scans done. A stall watchdog drops the flag if progress goes quiet without a
  // completion event (e.g. a Settings-initiated import that emits no sync-complete),
  // so the button can never get stuck showing "Syncing…". User-global signal, so no
  // transaction-id gating and no per-transaction dependency.
  useEffect(() => {
    const registerProgress = window.api.messages?.onImportProgress;
    const registerComplete = window.api.transactions.onMessagesSyncComplete;
    if (!registerProgress && !registerComplete) return;

    let stallTimer: ReturnType<typeof setTimeout> | null = null;
    const clearStall = () => {
      if (stallTimer !== null) {
        clearTimeout(stallTimer);
        stallTimer = null;
      }
    };
    // Drop the affordance if progress goes quiet this long without a completion
    // event — a safety net so the flag is never permanently stuck.
    const PROGRESS_STALL_MS = 30_000;

    const unsubProgress = registerProgress
      ? registerProgress(() => {
          setMessagesSyncInFlight(true);
          clearStall();
          stallTimer = setTimeout(() => setMessagesSyncInFlight(false), PROGRESS_STALL_MS);
        })
      : undefined;

    const unsubComplete = registerComplete
      ? registerComplete(() => {
          clearStall();
          setMessagesSyncInFlight(false);
        })
      : undefined;

    return () => {
      clearStall();
      unsubProgress?.();
      unsubComplete?.();
    };
  }, []);

  // Submit for Review hook (BACKLOG-391)
  const isResubmit = transaction.submission_status === "needs_changes";
  const {
    isSubmitting,
    progress: submitProgress,
    error: submitError,
    checklistsNotSent: submitChecklistsNotSent,
    notIncluded: submitNotIncluded,
    isCheckingFiles: submitCheckingFiles,
    preflightItems: submitPreflightItems,
    preflightChanged: submitPreflightChanged,
    preflightLinkGaps: submitPreflightLinkGaps,
    checklistLinksNotAttached: submitChecklistLinksNotAttached,
    includeLinkGap: includeSubmitLinkGap,
    cancelled: submitCancelled,
    isCancelling: submitCancelling,
    submit: handleSubmitForReview,
    confirmPreflight: confirmSubmitPreflight,
    dismissPreflight: dismissSubmitPreflight,
    cancel: cancelSubmit,
    reset: resetSubmit,
  } = useSubmitForReview({
    transactionId: transaction.id,
    isResubmit,
    onSuccess: (submissionId) => {
      showSuccess(`Transaction submitted successfully! ID: ${submissionId.slice(0, 8)}...`);
      // Refresh transaction data
      loadDetails();
      onTransactionUpdated?.();
      // BACKLOG-3910d: re-read the row so the lock notice and disabled controls
      // show now, not after the deal is reopened.
      void transactionService
        .getDetails(transaction.id)
        .then((refreshed) => {
          if (refreshed.success && refreshed.data) setTransaction(refreshed.data);
        })
        .catch((err) => logger.error("Failed to refresh transaction after submit:", err));
    },
    onError: (error) => {
      showError(`Submission failed: ${error}`);
    },
  });

  // Check if transaction was rejected
  const isRejected = transaction.detection_status === "rejected";

  // Export handlers
  const handleExportComplete = async (_result: unknown): Promise<void> => {
    setShowExportModal(false);
    // The ExportModal now shows its own success screen (step 5) with buttons
    // No need to show a separate success bar in TransactionDetails

    // Refresh transaction data to reflect any date changes made during export
    try {
      const refreshed = await transactionService.getDetails(transaction.id);
      if (refreshed.success && refreshed.data) {
        setTransaction(refreshed.data);
        loadDetails();
        onTransactionUpdated?.();
      }
    } catch (err) {
      logger.error("Failed to refresh transaction after export:", err);
    }
    // Note: Close transaction prompt is now handled within ExportModal (step 4)
  };

  const handleDelete = async (): Promise<void> => {
    if (deleteInFlightRef.current) return;
    deleteInFlightRef.current = true;
    setIsDeleting(true);
    try {
      const result = await transactionService.delete(transaction.id);
      // BACKLOG-3339: a refused delete keeps the deal; say so instead of
      // closing as if it were gone.
      if (!result.success) {
        setShowDeleteConfirm(false);
        showError(result.error || "Failed to delete transaction. Please try again.");
        return;
      }
      setShowDeleteConfirm(false);
      onClose();
      onTransactionUpdated?.();
    } catch (err) {
      logger.error("Failed to delete transaction:", err);
      showError("Failed to delete transaction. Please try again.");
    } finally {
      deleteInFlightRef.current = false;
      setIsDeleting(false);
    }
  };

  // Status update handlers
  const handleApprove = useCallback(async (): Promise<void> => {
    await approve(transaction.id, {
      onSuccess: () => {
        showSuccess("Transaction approved successfully!");
        onClose();
        onTransactionUpdated?.();
      },
      onError: (error) => showError(error),
    });
  }, [approve, transaction.id, onClose, onTransactionUpdated, showSuccess, showError]);

  const handleReject = useCallback(async (): Promise<void> => {
    await reject(transaction.id, rejectReason, {
      onSuccess: () => {
        showSuccess("Transaction rejected");
        setShowRejectReasonModal(false);
        setRejectReason("");
        onClose();
        onTransactionUpdated?.();
      },
      onError: (error) => showError(error),
    });
  }, [reject, transaction.id, rejectReason, onClose, onTransactionUpdated, showSuccess, showError]);

  const handleRestore = useCallback(async (): Promise<void> => {
    await restore(transaction.id, {
      onSuccess: () => {
        showSuccess("Transaction restored to active");
        onClose();
        onTransactionUpdated?.();
      },
      onError: (error) => showError(error),
    });
  }, [restore, transaction.id, onClose, onTransactionUpdated, showSuccess, showError]);

  // BACKLOG-2390 (fix, Bug 3): Undo a single/thread email removal. Restores the
  // EXACT emails that moved by their CONTENT ids (email.id = emails.id) via the
  // shared thread-aware restore mapping. Fails LOUD on no-match / restore failure.
  const undoRestoreEmails = useCallback(
    async (emailContentIds: string[]) => {
      if (emailContentIds.length === 0) return;
      let outcome: EmailUndoOutcome;
      try {
        outcome = await restoreRemovedEmailsByContentIds(
          window.api.transactions,
          transaction.id,
          emailContentIds,
        );
      } catch {
        showError("Failed to undo");
        return;
      }
      if (outcome.status === "success" || outcome.status === "restore_failed") {
        await refreshCommunicationsSilently("email");
        refreshAttachments();
        setRemovedRefreshKey((k) => k + 1);
      }
      if (outcome.status === "success") {
        showSuccess("Move undone");
      } else if (outcome.status === "fetch_failed") {
        showError(outcome.error || "Failed to undo");
      } else {
        showError("Couldn't undo — emails are still removed");
      }
    },
    [transaction.id, refreshCommunicationsSilently, refreshAttachments, showSuccess, showError],
  );

  // Communication handlers
  // BACKLOG-1781: when the confirmed comm belongs to a merged card (showUnlinkThread),
  // collect one representative communicationId per distinct backend thread_id and call
  // unlinkCommunication sequentially. Aggregate all returned unlinkedIds into one
  // in-place list update and one toast ("N emails removed").
  const handleUnlink = useCallback(
    async (comm: typeof showUnlinkConfirm) => {
      if (!comm) return;

      // Build the list of additional thread representatives beyond the first.
      // Group the merged card's emails by their backend thread_id (or email id
      // for emails without a thread) and take one per group.
      const extraCommIds: string[] = [];
      if (showUnlinkThread) {
        const seen = new Set<string>();
        // Skip the first representative — it's handled by handleUnlinkCommunication.
        const firstKey = comm.thread_id ?? comm.id;
        seen.add(firstKey);
        for (const email of showUnlinkThread.emails) {
          const key = email.thread_id ?? email.id;
          if (!seen.has(key)) {
            seen.add(key);
            const cid = (email as unknown as { communication_id?: string }).communication_id ?? email.id;
            extraCommIds.push(cid);
          }
        }
      }

      await handleUnlinkCommunication(
        comm,
        async ({ unlinkedIds: firstIds }) => {
          // Unlink additional constituents (if merged card had multiple threads).
          const allUnlinkedIds: string[] = [...(firstIds ?? [])];
          // BACKLOG-3309: a constituent that fails is rolled back whole and comes
          // back as success:false — count it so the toast says so.
          let failedCount = 0;
          for (const cid of extraCommIds) {
            try {
              const r = await window.api.transactions.unlinkCommunication(cid);
              if (r.success) {
                if (r.unlinkedIds) allUnlinkedIds.push(...r.unlinkedIds);
              } else {
                failedCount += 1;
              }
            } catch {
              // non-blocking: one constituent failing shouldn't break the whole action
              failedCount += 1;
            }
          }

          const n = allUnlinkedIds.length;
          // BACKLOG-2390 (Bug 3): offer Undo on single/thread removal too. Restore
          // by the removed emails' CONTENT ids (email.id = emails.id), the id-space
          // getRemovedEmails() keys on — NOT allUnlinkedIds (communications ids).
          const removedEmailContentIds = (showUnlinkThread?.emails ?? [comm])
            .map((e) => e?.id)
            .filter((id): id is string => !!id);
          const undoAction: NotificationAction | undefined =
            removedEmailContentIds.length > 0
              ? { label: "Undo", onClick: () => void undoRestoreEmails(removedEmailContentIds) }
              : undefined;
          const failedNote =
            failedCount > 0
              ? ` — ${failedCount} conversation${failedCount === 1 ? "" : "s"} couldn't be removed`
              : "";
          showSuccess(
            (n > 1 ? `${n} emails removed` : "Email unlinked from transaction") + failedNote,
            { action: undoAction },
          );
          setShowUnlinkThread(null);
          // BACKLOG-1780: signal RemovedEmailsSection to refresh its count.
          setRemovedRefreshKey((k) => k + 1);
          // BACKLOG-2838: the emails just left the deal, so the card's counter
          // behind this modal is now one revision old. This path writes through
          // plain IPC and broadcasts nothing, so nothing else would tell it.
          onTransactionUpdated?.();

          // BACKLOG-1778: in-place list update — drop exactly the unlinked rows.
          if (allUnlinkedIds.length > 0) {
            const removed = removeCommunicationsByIds(allUnlinkedIds);
            if (removed === 0) void loadCommunications("email");
          } else {
            void loadCommunications("email");
          }
        },
        showError
      );
    },
    [showUnlinkThread, handleUnlinkCommunication, removeCommunicationsByIds, loadCommunications, showSuccess, showError, undoRestoreEmails, onTransactionUpdated]
  );

  // BACKLOG-1781: handler for thread-aware unlink confirmation. Stores the full
  // EmailThread so handleUnlink can iterate all constituent backend threads.
  const handleShowUnlinkThread = useCallback((thread: EmailThread) => {
    setShowUnlinkThread(thread);
    setShowUnlinkConfirm(thread.emails[0]); // first email for modal display
  }, [setShowUnlinkConfirm]);

  // BACKLOG-1778: preserve the email list scroll position across refetches.
  // Capture the scroll offset before the refetch and restore it once the new
  // content has painted so the list doesn't jump back to the top.
  // Used by the ATTACH flow (which triggers loadDetails). The RESTORE flow now
  // uses refreshCommunicationsSilently via onRestoreComplete, which never sets
  // loading=true — so the container never unmounts and scroll never jumps.
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const pendingScrollTop = useRef<number | null>(null);

  useLayoutEffect(() => {
    if (!loading && pendingScrollTop.current !== null) {
      const el = scrollContainerRef.current;
      if (el) el.scrollTop = pendingScrollTop.current;
      pendingScrollTop.current = null;
    }
  }, [loading]);

  /**
   * BACKLOG-2838 — TELL THE LIST BEHIND THIS MODAL.
   *
   * Half A of 2838 subscribed the transaction list to the two broadcasts that
   * already exist (review:queue-changed, transactions:auto-sync-complete), which
   * covers approve, reject, restore, the on-open sweep and background syncs.
   * Manual ATTACH and UNLINK broadcast nothing at all — they are plain IPC
   * writes — so Half A alone left exactly those two stale, and they are the
   * actions a user takes while staring at the card.
   *
   * `onTransactionUpdated` is the EXISTING wire for this: it already refetches
   * the list (TransactionList.tsx:262-265) and is already called by eight other
   * actions in this file (save, delete, export, deal approve/reject/restore,
   * contact restore). Adding a main-process broadcast channel for attach/unlink
   * would be a second mechanism for a job this one already does, and it would
   * touch handler files sitting under two live branches.
   *
   * Renderer-side is sufficient here BECAUSE attach and unlink are reachable
   * only FROM this modal — there is no background path that links or unlinks
   * behind a closed details screen (those go through the sweep, which
   * broadcasts). If that ever changes, the broadcast becomes the right answer.
   */
  const handleEmailsChangedPreserveScroll = useCallback(async () => {
    pendingScrollTop.current = scrollContainerRef.current?.scrollTop ?? null;
    await loadDetails();
    // BACKLOG-322: refetch the unified attachments so the Attachments tab
    // reflects a just-attached (or unlinked) email without a manual reload.
    refreshAttachments();
    // BACKLOG-2838: an attached or unlinked email changes email_count.
    onTransactionUpdated?.();
  }, [loadDetails, refreshAttachments, onTransactionUpdated]);

  /**
   * Undo an Edit Contacts save that took parties off this deal (BACKLOG-2501).
   *
   * Calls the SAME `transactions:restore-contact` channel the "Show removed (N)"
   * section under Key Contacts restores through
   * (`RemovedTransactionContactsSection.restoreGroup`) — one path, two callers,
   * no second un-remove route.
   *
   * This restores the party's role on THIS transaction only. It deliberately
   * does NOT touch `contacts.removed_at`: the two tombstones are independent by
   * design, and undoing a removal from a deal must not un-delete the person from
   * the database (there is a suite asserting exactly that).
   *
   * Sequential rather than `Promise.all`: these are SQLite writes to the same
   * junction table through one IPC channel, and a partial failure has to be
   * attributable to a name.
   */
  const undoRemoveTransactionContacts = useCallback(
    async (removed: RemovedTransactionContactSummary[]) => {
      const failed: string[] = [];
      // BACKLOG-3339 slice T: main's reason for the first failure (e.g. the
      // restore was cancelled because its audit record could not be saved).
      let firstError: string | undefined;
      for (const party of removed) {
        try {
          const result = await window.api.transactions.restoreContact(
            transaction.id,
            party.contactId
          );
          if (!result.success) {
            failed.push(party.displayName);
            if (firstError === undefined && result.error) firstError = result.error;
          }
        } catch (err) {
          logger.error("Failed to restore transaction contact:", err);
          failed.push(party.displayName);
        }
      }

      // Silent: a spinner here unmounts the Key Contacts list and collapses the
      // removed section mid-interaction (the BACKLOG-1780 failure).
      await refreshContactsSilently();
      // The party is back on the deal, so the removed-section count is stale.
      setRemovedContactsRefreshKey((k) => k + 1);
      onTransactionUpdated?.();

      if (failed.length > 0) {
        showError(
          failed.length > 1
            ? `Failed to restore ${failed.length} contacts`
            : (firstError ?? `Failed to restore ${failed[0]}`)
        );
      }
    },
    [
      transaction.id,
      refreshContactsSilently,
      onTransactionUpdated,
      showError,
    ]
  );

  // BACKLOG-1780: silent communications refresh for the restore-removed path.
  // No loading flag, no spinner, no unmount — React reconciles keyed rows in place.
  const handleRefreshEmailsSilently = useCallback(async () => {
    await refreshCommunicationsSilently("email");
    // BACKLOG-322: a restored email brings its attachments back — refetch them.
    refreshAttachments();
    // BACKLOG-2838: a restore puts an email back on the deal; a Needs-review
    // Confirm moves one into the linked set. Both change email_count.
    onTransactionUpdated?.();
  }, [refreshCommunicationsSilently, refreshAttachments, onTransactionUpdated]);

  // BACKLOG-1793: silent text-communications refresh for the restore-removed
  // path on the Messages tab — mirrors handleRefreshEmailsSilently so a restored
  // conversation reappears in place without a loading cycle or scroll jump.
  const handleRefreshMessagesSilently = useCallback(async () => {
    await refreshTextThreads();
    // BACKLOG-322: a restored conversation brings its attachments back — refetch.
    refreshAttachments();
    // BACKLOG-2838: a restored conversation is back in the text thread count.
    onTransactionUpdated?.();
  }, [refreshTextThreads, refreshAttachments, onTransactionUpdated]);

  // BACKLOG-3366: hiding a text from export changes only its marker — not the
  // link, the attachments or any count — so only the texts are refetched.
  const handleHiddenFromExportChanged = useCallback(async () => {
    await refreshTextThreads();
  }, [refreshTextThreads]);

  // BACKLOG-2791 — THE LINKED LIST HEARS THE REVIEW NOTIFICATION TOO.
  //
  // Founder walk, 2026-08-23: approving a suggested thread made it DISAPPEAR.
  // It left Needs Review correctly and never arrived in the Emails tab's linked
  // list until the transaction was closed and reopened.
  //
  // The cause was a missing SUBSCRIBER, not a missing write. Every review
  // mutation broadcasts through notifyReviewStateChanged, and useReviewQueue
  // re-reads on it — which is why the queue surfaces and the badge all moved.
  // But the tab's linked list is a different data source (useTransactionDetails,
  // fed by `transactions:getCommunications`), and nothing had told it that the
  // set of LINKED communications had just changed. The item was correctly gone
  // from one list and correctly absent from a list that had not looked again.
  //
  // So this is one more subscriber to the existing notification, not a patch on
  // each action: approve, reject, restore and the discovery sweep all bump
  // changeToken, and all of them can add to or remove from the linked list.
  // Wiring it per-action would leave the next action to rediscover the bug.
  //
  // Both channels are refreshed, not just the active one. The tabs stay mounted
  // (that is deliberate — they keep scroll and selection), so the inactive one
  // would otherwise hold a stale list ready to show the moment it is opened —
  // the same defect, merely deferred. Only channels actually LOADED are
  // refreshed, so this never fetches a channel the user has not opened.
  //
  // Value comparison, not a mount guard: the token's previous value is compared
  // so StrictMode's double invocation cannot double-fetch, and so the initial
  // read (which the tab loader already performed) is not immediately repeated.
  const lastReviewTokenRef = React.useRef(reviewQueue.changeToken);
  useEffect(() => {
    if (lastReviewTokenRef.current === reviewQueue.changeToken) return;
    lastReviewTokenRef.current = reviewQueue.changeToken;
    void (async () => {
      if (loadedChannelsRef.current.has("email")) await refreshCommunicationsSilently("email");
      // BACKLOG-3884: texts are a conversation list now.
      await refreshTextThreadsIfLoaded();
      // A newly linked communication brings its attachments with it.
      refreshAttachments();
    })();
  }, [reviewQueue.changeToken, refreshCommunicationsSilently, refreshTextThreadsIfLoaded, refreshAttachments]);

  // Suggested contacts handlers with callbacks
  const suggestionCallbacks = {
    onUpdateResolvedSuggestions: setResolvedSuggestions,
    resolvedSuggestions,
    updateSuggestedContacts,
    loadDetails,
    onTransactionUpdated,
    showSuccess,
    showError,
  };

  const handleAcceptSuggestionWithCallbacks = useCallback(
    (suggestion: typeof resolvedSuggestions[0]) => {
      handleAcceptSuggestion(suggestion, suggestionCallbacks);
    },
    [handleAcceptSuggestion, suggestionCallbacks]
  );

  const handleRejectSuggestionWithCallbacks = useCallback(
    (suggestion: typeof resolvedSuggestions[0]) => {
      handleRejectSuggestion(suggestion, suggestionCallbacks);
    },
    [handleRejectSuggestion, suggestionCallbacks]
  );

  const handleAcceptAllWithCallbacks = useCallback(() => {
    handleAcceptAll(resolvedSuggestions, {
      ...suggestionCallbacks,
      clearSuggestions: () => setResolvedSuggestions([]),
    });
  }, [handleAcceptAll, resolvedSuggestions, suggestionCallbacks, setResolvedSuggestions]);

  // Sync communications handler - fetches from provider and auto-links
  // BACKLOG-457: Now fetches NEW emails from Gmail/Outlook, not just local DB
  const handleSyncCommunications = useCallback(async () => {
    setSyncingCommunications(true);
    try {
      const result = await window.api.transactions.syncAndFetchEmails(transaction.id);

      // Handle rate-limited response with a non-alarming message
      if (!result.success && result.rateLimited) {
        showSuccess(result.error || "Please wait before syncing again");
        return;
      }

      // TASK-2070: Extract warning from result (provider error surfaced through IPC)
      const syncWarning = (result as { warning?: string }).warning;

      if (result.success) {
        const emailsFetched = result.emailsFetched || 0;
        const emailsStored = result.emailsStored || 0;
        const totalLinked = (result.totalEmailsLinked || 0) + (result.totalMessagesLinked || 0);
        // BACKLOG-2880: what this run sent to review rather than linking. Read
        // from the sync result, which reports it separately from the linked
        // counts precisely so a queued item can never be counted as a link.
        const queuedForReview =
          (result as { totalQueuedForReview?: number }).totalQueuedForReview || 0;

        // TASK-2070: Show warning toast if provider fetch failed (token expired, API error)
        // This takes priority over the green success message
        if (syncWarning) {
          showWarning(syncWarning);
          // Still refresh if any local data was linked
          if (totalLinked > 0) {
            loadDetails();
            refreshMessages();
          }
        } else if (emailsStored > 0 || totalLinked > 0) {
          const parts: string[] = [];
          if (emailsStored > 0) {
            parts.push(`${emailsStored} new email${emailsStored !== 1 ? "s" : ""} fetched`);
          }
          if (result.totalEmailsLinked && result.totalEmailsLinked > 0) {
            parts.push(`${result.totalEmailsLinked} email${result.totalEmailsLinked !== 1 ? "s" : ""} linked`);
          }
          if (result.totalMessagesLinked && result.totalMessagesLinked > 0) {
            parts.push(`${result.totalMessagesLinked} message thread${result.totalMessagesLinked !== 1 ? "s" : ""} linked`);
          }
          showSuccess(parts.join(", "));
          // Refresh to show newly fetched/linked communications
          loadDetails();
          refreshMessages();
        } else if (queuedForReview > 0) {
          // BACKLOG-2880 (founder ruling, 2026-08-26): "maybe say 'sync
          // completed'. the needs review popup anyway shows up".
          //
          // Once the Sync button QUEUES the ambiguous half instead of linking
          // it, this run's work is invisible to every count above — nothing was
          // stored, nothing was linked — so it used to fall through to "Checked
          // 63 emails - all already in database" or "No new communications
          // found", moments after nine emails landed in the review queue. Both
          // told the founder that nothing had happened.
          //
          // Neutral, deliberately: the count belongs to the Needs Review popup,
          // which this run now raises (the handler broadcasts on the review
          // channel). Two surfaces reporting one number is how they start
          // disagreeing about it.
          showSuccess("Sync completed");
        } else if (emailsFetched > 0 && emailsStored === 0) {
          showSuccess(`Checked ${emailsFetched} emails - all already in database`);
        } else if (result.totalAlreadyLinked && result.totalAlreadyLinked > 0) {
          showSuccess(`All communications already linked (${result.totalAlreadyLinked} found)`);
        } else if (result.message) {
          showSuccess(result.message);
        } else {
          showSuccess("No new communications found");
        }
      } else {
        showError(result.error || "Failed to sync communications");
      }
    } catch (err) {
      logger.error("Failed to sync communications:", err);
      showError("Failed to sync communications. Please try again.");
    } finally {
      setSyncingCommunications(false);
    }
  }, [transaction.id, showSuccess, showError, showWarning, loadDetails, refreshMessages]);

  // Sync messages handler - re-links text messages from assigned contacts (phone-based matching)
  const handleSyncMessages = useCallback(async () => {
    setSyncingMessages(true);
    try {
      const result = await (window.api.transactions as typeof window.api.transactions & {
        resyncAutoLink: (transactionId: string) => Promise<{
          success: boolean;
          totalEmailsLinked?: number;
          totalMessagesLinked?: number;
          totalAlreadyLinked?: number;
          totalErrors?: number;
          // BACKLOG-2293: messages linked by attached-thread expansion (backfill
          // already sharing an attached thread). Can be > 0 while
          // totalMessagesLinked is 0 (auto-link's date floor excludes backfill).
          attachedExpansionLinked?: number;
          message?: string;
          error?: string;
        }>;
      }).resyncAutoLink(transaction.id);

      if (result.success) {
        const threadsLinked = result.totalMessagesLinked || 0;
        const expansionLinked = result.attachedExpansionLinked || 0;
        const totalLinked = threadsLinked + expansionLinked;
        const alreadyLinked = result.totalAlreadyLinked || 0;

        // BACKLOG-2293: always refresh on success. Expansion can link messages
        // (totalLinked > 0) even when the per-contact auto-link linked 0 threads;
        // the old `messagesLinked > 0` gate skipped the refresh in exactly that
        // case, so the just-linked backfill never rendered until re-navigation.
        refreshMessages();

        if (totalLinked > 0) {
          showSuccess(`${totalLinked} message${totalLinked !== 1 ? "s" : ""} linked`);
        } else if (alreadyLinked > 0) {
          showSuccess(`All messages already linked (${alreadyLinked} found)`);
        } else if (result.message === "No contacts to sync") {
          showSuccess("No contacts assigned — assign contacts first to sync messages");
        } else {
          showSuccess("No new messages found for assigned contacts");
        }
      } else {
        showError(result.error || "Failed to sync messages");
      }
    } catch (err) {
      logger.error("Failed to sync messages:", err);
      showError("Failed to sync messages. Please try again.");
    } finally {
      setSyncingMessages(false);
    }
  }, [transaction.id, showSuccess, showError, refreshMessages]);

  // BACKLOG-2319: the "Filter by property address" toggle is retired. Unmatched
  // emails now surface in the Emails-tab "Needs review" section instead of being
  // hidden, so there is no longer a per-transaction skip_address_filter control
  // here. (The DB column remains but is no longer written from this screen.)

  // Show a loading overlay while initial data loads
  if (loading && contactAssignments.length === 0) {
    return (
      <ResponsiveModal zIndex="z-[60]" panelClassName={`${MODAL_PANEL.lg} items-center justify-center`}>
          <div className="w-10 h-10 border-4 border-blue-600 border-t-transparent rounded-full animate-spin"></div>
          <p className="text-gray-500 mt-4">Loading transaction...</p>
      </ResponsiveModal>
    );
  }

  return (
    <ResponsiveModal onClose={onClose} zIndex="z-[60]" panelClassName={MODAL_PANEL.lg} testId="transaction-details-modal">
        {/* Header */}
        <TransactionHeader
          transaction={transaction}
          isPendingReview={isPendingReview}
          isRejected={isRejected}
          isApproving={isApproving}
          isRejecting={isRejecting}
          isRestoring={isRestoring}
          isSubmitting={isSubmitting}
          onClose={onClose}
          onShowRejectReasonModal={() => setShowRejectReasonModal(true)}
          onShowEditModal={() => setShowEditModal(true)}
          onApprove={handleApprove}
          onRestore={handleRestore}
          /* BACKLOG-2866 — was `() => setShowExportModal(true)`, which opened the
             export modal without ever consulting review state. The one class of
             user with a separate export route (brokerage, whose Complete leads
             to Submit) was the one class that could skip the gate and produce an
             audit package containing emails nobody reviewed. Same gate as
             Complete, same P3 dialog. */
          onShowExportModal={() => { void complete.requestExport(); }}
          onShowDeleteConfirm={() => setShowDeleteConfirm(true)}
          reviewCount={reviewQueue.threadCount}
          onShowNeedsReview={() => setShowNeedsReview(true)}
          onComplete={() => { void complete.requestComplete(); }}
          /* BACKLOG-2849 — the standalone Export button, for brokerage users
             only. Derived from the SAME branch that decides where Complete
             goes, so the button appears exactly when Complete does NOT already
             lead to the export flow. An individual keeps the single merged
             Complete that BACKLOG-2792 gave them.

             BACKLOG-2885 — `!== "export"` rather than `=== "submit"`, so the
             button also renders (disabled) while the license class is unknown.
             `=== "submit"` hid it until the license landed and then popped it
             into the row — the founder saw it appear on the click itself. */
          showExport={completeTarget !== "export"}
          licensePending={completeTarget === "unknown"}
        />

        {/* Tabs */}
        <TransactionTabs
          activeTab={activeTab}
          conversationCount={transaction.text_thread_count || 0}
          emailCount={transaction.email_count || 0}
          onTabChange={setActiveTab}
          showChecklist={showChecklist}
        />

        {/* BACKLOG-3832: the on-open discovery sweep can take seconds on a deal
            with many contacts, and the "N found" popup waits for it. Say that
            Keepr is looking; nothing is blocked while it does. */}
        {reviewQueue.isSyncing && (
          <div
            className="flex items-center gap-2 px-4 py-2 text-sm text-gray-600 bg-blue-50 border-b border-blue-100"
            role="status"
            data-testid="review-discovery-status"
          >
            <div className="w-4 h-4 border-2 border-blue-600 border-t-transparent rounded-full animate-spin" />
            Finding messages and emails&hellip;
          </div>
        )}

        <OfflineNotice />

        {/* Content */}
        <div ref={scrollContainerRef} className="flex-1 overflow-y-auto p-3 sm:p-6">
          {/* Review Notes Panel - shown when broker requests changes (BACKLOG-395) */}
          {/* BACKLOG-3910: one notice on a locked deal (with the broker, or sealed). */}
          <DealLockNotice reason={dealLock.reason} />
          {transaction.submission_status === "needs_changes" && transaction.last_review_notes && (
            <ReviewNotesPanel
              reviewNotes={transaction.last_review_notes}
            />
          )}

          {activeTab === "overview" && (
            <TransactionDetailsTab
              transaction={transaction}
              contactAssignments={contactAssignments}
              loading={loading}
              userId={userId}
              onEdit={() => setShowEditModal(true)}
              onEditContacts={() => setShowEditContactsModal(true)}
              onDelete={() => setShowDeleteConfirm(true)}
              resolvedSuggestions={resolvedSuggestions}
              processingContactId={processingContactId}
              processingAll={processingAll}
              onAcceptSuggestion={handleAcceptSuggestionWithCallbacks}
              onRejectSuggestion={handleRejectSuggestionWithCallbacks}
              onAcceptAll={handleAcceptAllWithCallbacks}
              onSyncCommunications={handleSyncCommunications}
              syncingCommunications={syncingCommunications}
              globalSyncRunning={globalSyncRunning}
              syncLockedTooltip={syncLockedTooltip}
              editLockedTooltip={editLockedTooltip}
              isOnline={isOnline}
              onContactUpdated={loadDetails}
              onNavigateToTab={handleNavigateToTab}
              onContactRestoreComplete={refreshContactsSilently}
              onShowSuccess={showSuccess}
              onShowError={showError}
              removedContactsOpen={removedContactsOpen}
              onRemovedContactsOpenChange={setRemovedContactsOpen}
              removedContactsRefreshKey={removedContactsRefreshKey}
              checklistSection={
                showChecklist && checklist.data && checklist.data.checklists.length > 0 ? (
                  <ChecklistOverviewSection
                    data={checklist.data}
                    onOpen={() => setActiveTab("checklist")}
                  />
                ) : null
              }
            />
          )}

          {activeTab === "emails" && (
            <>
            <TransactionEmailsTab
              hasReviewItems={reviewQueue.items.some((i) => i.kind === "email")}
              /* BACKLOG-2791: the SAME set the badge counts and the Complete gate
                 blocks on, filtered to emails, rendered by the tab under its
                 Select row (develop's position). Not re-derived in the tab — that
                 is what stopped the badge and the section disagreeing. */
              reviewSection={
                <ReviewQueueSection
                  items={reviewQueue.items}
                  kind="email"
                  onApprove={handleApproveReview}
                  onReject={handleRejectReview}
                  actionsLockedTooltip={editLockedTooltip}
                  onViewEmail={setViewingEmail}
                  nameMap={emailNameMap}
                />
              }
              communications={emailCommunications}
              loading={loading || (autoSyncRunning && emailCommunications.length === 0)}
              unlinkingCommId={unlinkingCommId}
              onViewEmail={setViewingEmail}
              onShowUnlinkConfirm={setShowUnlinkConfirm}
              onShowUnlinkThread={handleShowUnlinkThread}
              removedSectionRefreshKey={removedRefreshKey + reviewQueue.changeToken}
              onSyncCommunications={handleSyncCommunications}
              syncingCommunications={syncingCommunications}
              globalSyncRunning={globalSyncRunning}
              syncLockedTooltip={syncLockedTooltip}
              editLockedTooltip={editLockedTooltip}
              isOnline={isOnline}
              hasContacts={contactAssignments.length > 0}
              userId={userId}
              transactionId={transaction.id}
              propertyAddress={transaction.property_address}
              // BACKLOG-1778: preserve scroll position when the list refetches
              // after attach (unlink updates in place; restore now uses silent refresh).
              onEmailsChanged={handleEmailsChangedPreserveScroll}
              // BACKLOG-1719: in-place optimistic removal for the bulk-remove flow.
              onRemoveEmailsByIds={removeCommunicationsByIds}
              // BACKLOG-1780: silent refresh after restore — no loading cycle,
              // no spinner, scroll never moves.
              onRestoreComplete={handleRefreshEmailsSilently}
              onShowSuccess={showSuccess}
              onShowError={showError}
              auditStartDate={transaction.started_at ? String(transaction.started_at) : undefined}
              auditEndDate={transaction.closed_at ? String(transaction.closed_at) : undefined}
              // BACKLOG-2319: silent refresh after a Needs-review Confirm — the
              // card moves to Linked with no spinner/scroll jump.
              onConfirmComplete={handleRefreshEmailsSilently}
              // BACKLOG-1869: scroll+highlight the card matching the search result.
              highlightTarget={highlightTarget}
              onHighlightConsumed={clearHighlightTarget}
            />
            </>
          )}


          {activeTab === "messages" && (
            <>
            <TransactionMessagesTab
              hasReviewItems={reviewQueue.items.some((i) => i.kind === "text")}
              reviewRefreshKey={reviewQueue.changeToken}
              /* BACKLOG-2791: the texts half of the same set. develop has no
                 needs-review section on this tab at all — texts never had the
                 state — so this is new, positioned to match the Emails tab. */
              reviewSection={
                <ReviewQueueSection
                  items={reviewQueue.items}
                  kind="text"
                  onApprove={handleApproveReview}
                  onReject={handleRejectReview}
                  actionsLockedTooltip={editLockedTooltip}
                  auditStartDate={transaction.started_at}
                  auditEndDate={transaction.closed_at}
                />
              }
              messages={textMessages}
              // BACKLOG-3884: the conversation list; each card pages its texts.
              threads={textThreads.threads}
              threadsVersion={textThreads.version}
              loading={textThreads.loading || (textThreads.threads === null && !textThreads.error)}
              error={textThreads.error ?? messagesError}
              userId={userId}
              transactionId={transaction.id}
              propertyAddress={transaction.property_address}
              onMessagesChanged={refreshMessages}
              onMessagesAttached={refreshMessagesAfterAttach}
              // BACKLOG-1793: restore uses a silent refresh — no loading cycle,
              // no spinner, scroll never moves (parallels the Emails tab).
              onRestoreComplete={handleRefreshMessagesSilently}
              // BACKLOG-3366: hide/unhide changes only the texts' marker, so
              // refetch texts silently (no spinner; the open conversation stays).
              onHiddenFromExportChanged={handleHiddenFromExportChanged}
              onRemoveMessagesByIds={removeCommunicationsByIds}
              onShowSuccess={showSuccess}
              onShowError={showError}
              auditStartDate={transaction.started_at}
              auditEndDate={transaction.closed_at}
              onSyncMessages={handleSyncMessages}
              syncingMessages={syncingMessages}
              globalSyncRunning={globalSyncRunning}
              syncLockedTooltip={syncLockedTooltip}
              editLockedTooltip={editLockedTooltip}
              messagesSyncInFlight={messagesSyncInFlight}
              isOnline={isOnline}
              hasContacts={contactAssignments.length > 0}
              // BACKLOG-1869: scroll+highlight the card matching the search result.
              highlightTarget={highlightTarget}
              onHighlightConsumed={clearHighlightTarget}
              messagesSyncHeld={messagesSyncHeld}
              onRetryMessagesRead={onRetryMessagesRead}
              onChooseMessagesSource={onChooseMessagesSource}
            />
            </>
          )}

          {activeTab === "attachments" && (
            <TransactionAttachmentsTab
              attachments={attachments}
              loading={attachmentsLoading}
              error={attachmentsError}
              refresh={refreshAttachments}
              inWindowIds={attachmentsInWindowIds}
            />
          )}

          {activeTab === "checklist" && showChecklist && (
            <TransactionChecklistTab
              checklist={checklist}
              gate={checklistGate}
              attachments={attachments}
              attachmentsLoading={attachmentsLoading}
              emailCommunications={emailCommunications}
              ensureEmailsLoaded={ensureEmailsLoaded}
              onRefreshLinkTargets={() => {
                refreshAttachments();
                if (loadedChannelsRef.current.has("email")) void refreshCommunicationsSilently("email");
              }}
              onShowSuccess={showSuccess}
              onShowError={showError}
              nameMap={emailNameMap}
              lockedTooltip={editLockedTooltip}
              transactionId={transaction.id}
            />
          )}
        </div>

      {/* Export Modal */}
      {showExportModal && (
        <ExportModal
          transaction={transaction}
          userId={transaction.user_id}
          onClose={() => setShowExportModal(false)}
          onExportComplete={handleExportComplete}
        />
      )}

      {/* Delete Confirmation */}
      {showDeleteConfirm && (
        <DeleteConfirmModal
          propertyAddress={transaction.property_address}
          onCancel={() => setShowDeleteConfirm(false)}
          onDelete={handleDelete}
          isDeleting={isDeleting}
        />
      )}

      {/* Unlink Email Confirmation */}
      {showUnlinkConfirm && (
        <UnlinkEmailModal
          communication={showUnlinkConfirm}
          isUnlinking={unlinkingCommId === showUnlinkConfirm.id}
          onCancel={() => { setShowUnlinkConfirm(null); setShowUnlinkThread(null); }}
          onUnlink={() => handleUnlink(showUnlinkConfirm)}
        />
      )}

      {/* Full Email View Modal */}
      {viewingEmail && (
        <EmailViewModal
          email={viewingEmail}
          onClose={() => setViewingEmail(null)}
          onRemoveFromTransaction={() => {
            setViewingEmail(null);
            setShowUnlinkConfirm(viewingEmail);
          }}
          nameMap={emailNameMap}
        />
      )}

      {/* Reject Reason Modal */}
      {showRejectReasonModal && (
        <RejectReasonModal
          rejectReason={rejectReason}
          onRejectReasonChange={setRejectReason}
          isRejecting={isRejecting}
          onCancel={() => {
            setShowRejectReasonModal(false);
            setRejectReason("");
          }}
          onReject={handleReject}
        />
      )}

      {/* Edit Transaction Modal */}
      {showEditModal && (
        <AuditTransactionModal
          userId={transaction.user_id}
          onClose={() => setShowEditModal(false)}
          onSuccess={(updatedTransaction) => {
            setShowEditModal(false);
            // Update local transaction state with fresh data from save
            setTransaction(updatedTransaction);
            loadDetails();
            onTransactionUpdated?.();
          }}
          editTransaction={transaction}
        />
      )}

      {/* Edit Contacts Modal - Direct access to contact assignment */}
      {showEditContactsModal && (
        <EditContactsModal
          transaction={transaction}
          userId={userId || transaction.user_id}
          onClose={() => setShowEditContactsModal(false)}
          onSave={(
            autoLinkResults?: AutoLinkResult[],
            removedContacts?: RemovedTransactionContactSummary[],
          ) => {
            loadDetails();
            onTransactionUpdated?.();
            // BACKLOG-2367: a save can REMOVE a party, so the removed-contacts
            // count is now stale. Bump to refetch it silently — no spinner.
            setRemovedContactsRefreshKey((k) => k + 1);
            // TASK-1126: Show detailed toast with auto-link results
            if (autoLinkResults && autoLinkResults.length > 0) {
              const totalEmails = autoLinkResults.reduce(
                (sum, r) => sum + r.emailsLinked,
                0
              );
              const totalMessages = autoLinkResults.reduce(
                (sum, r) => sum + r.messagesLinked,
                0
              );
              if (totalEmails > 0 || totalMessages > 0) {
                const parts: string[] = [];
                if (totalEmails > 0) {
                  parts.push(`${totalEmails} email${totalEmails !== 1 ? "s" : ""}`);
                }
                if (totalMessages > 0) {
                  parts.push(
                    `${totalMessages} message thread${totalMessages !== 1 ? "s" : ""}`
                  );
                }
                showSuccess(`Contacts updated. Linked ${parts.join(" and ")}.`);
              } else {
                showSuccess("Contacts updated. Use 'Sync' on the Emails tab to fetch new emails from your provider.");
              }
            } else if (!removedContacts || removedContacts.length === 0) {
              // BACKLOG-2501: when this save only REMOVED people, the removal
              // toast below is raised instead — it says who left and offers
              // Undo, which is strictly more than "Contacts updated
              // successfully" carries. A save that also linked communications
              // still reports that above; losing "12 emails linked" would be a
              // regression, so those two coexist.
              showSuccess("Contacts updated successfully");
            }

            // BACKLOG-2501: "{Name} removed" with Undo. Founder QA asked for the
            // same toast the Clients & Contacts delete now raises.
            if (removedContacts && removedContacts.length > 0) {
              const removed = [...removedContacts];
              showSuccess(
                removed.length > 1
                  ? `${removed.length} contacts removed`
                  : `${removed[0].displayName} removed`,
                {
                  action: {
                    label: "Undo",
                    onClick: () => void undoRemoveTransactionContacts(removed),
                  },
                }
              );
            }
          }}
        />
      )}

      {/* BACKLOG-2791 S2 — the combined review screen. An OVERLAY, not an early
          return, so the four tabs stay mounted underneath and keep their scroll
          position, highlight state and loaded channels. */}
      {showNeedsReview && (
        <NeedsReviewScreen
          items={reviewQueue.items}
          isLoading={reviewQueue.isLoading}
          onApprove={handleApproveReview}
          onReject={handleRejectReview}
          actionsLockedTooltip={editLockedTooltip}
          onClose={() => setShowNeedsReview(false)}
          /* Same props the tabs pass their cards, so the screen behaves
             identically — including click-to-preview. Text names resolve here
             rather than depending on the Texts tab being mounted. */
          onViewEmail={setViewingEmail}
          nameMap={emailNameMap}
          contactNames={reviewContactNames}
          auditStartDate={transaction.started_at}
          auditEndDate={transaction.closed_at}
        />
      )}

      {/* BACKLOG-2791 P2 — announces what this run FOUND (N = L + R). Silent
          when it found nothing. "Later" just closes: items are already
          persisted. Gating on `lastAdded` alone made a link-only sweep silent,
          which is the common shape when an extended audit range pulls in mail
          that names the property. */}
      {reviewQueue.lastFound > 0 && !showNeedsReview && (
        <ReviewPromptDialog
          variant="found"
          count={reviewQueue.lastAdded}
          linkedCount={reviewQueue.lastLinked}
          onReview={() => {
            reviewQueue.clearLastAdded();
            setShowNeedsReview(true);
          }}
          onDismiss={reviewQueue.clearLastAdded}
        />
      )}

      {/* BACKLOG-2792 P3 — the completeness gate. No bypass. */}
      {complete.blockedCount !== null && (
        <ReviewPromptDialog
          variant="blocked"
          count={complete.blockedCount}
          onReview={complete.reviewFromGate}
          onDismiss={complete.cancelGate}
        />
      )}

      {/* BACKLOG-3477 — unticked required checklist items. Warns before the
          Submit for Review window opens; never blocks. */}
      {checklistWarning !== null && (
        <ChecklistWarningDialog
          items={checklistWarning}
          onGoBack={handleChecklistWarningGoBack}
          onContinue={handleChecklistWarningContinue}
        />
      )}

      {/* Submit for Review Modal (BACKLOG-391) */}
      {showSubmitModal && (
        <SubmitForReviewModal
          transaction={transaction}
          emailCount={transaction.email_count || 0}
          textThreadCount={transaction.text_thread_count || 0}
          attachmentCount={dbAttachmentCounts.total}
          emailAttachmentCount={dbAttachmentCounts.emailAttachments}
          totalSizeBytes={dbAttachmentCounts.totalSizeBytes}
          isSubmitting={isSubmitting}
          progress={submitProgress}
          error={submitError}
          checklistsNotSent={submitChecklistsNotSent}
          notIncluded={submitNotIncluded}
          isCheckingFiles={submitCheckingFiles}
          preflightItems={submitPreflightItems}
          preflightChanged={submitPreflightChanged}
          preflightLinkGaps={submitPreflightLinkGaps}
          onIncludeLinkGap={(gap) => {
            void includeSubmitLinkGap(gap);
          }}
          checklistLinksNotAttached={submitChecklistLinksNotAttached}
          onPreflightBack={dismissSubmitPreflight}
          onPreflightContinue={() => {
            void confirmSubmitPreflight();
          }}
          cancelled={submitCancelled}
          isCancelling={submitCancelling}
          // BACKLOG-3398: Cancel stops the submission in the main process; the
          // window stays open until it reports that nothing was sent.
          onCancelSubmit={() => {
            void cancelSubmit();
          }}
          onCancel={() => {
            setShowSubmitModal(false);
            resetSubmit();
          }}
          onSubmit={handleSubmitForReview}
          onDatesSaved={() => {
            void rereadAfterDatesSaved();
          }}
          // BACKLOG-2792: S4's Export option — the founder's "the confirmation
          // window includes an Export option that triggers the same S3 export
          // flow an individual gets", literally the same modal, not a parallel
          // path.
          //
          // BACKLOG-2849 renamed the prop from `onExportFirst`. The callback is
          // unchanged and now backs BOTH offers in that modal: the button
          // beside Submit, and the post-submit "Want to keep a local copy?"
          // ask. Same action either way, which is why it is one prop.
          // BACKLOG-2866: re-gated. This offer sits downstream of Complete's
          // gate, but the modal can stay open while a background sync queues
          // new items, so the queue it was cleared against is not the queue at
          // click time. Same gate, re-read now.
          onExport={() => {
            setShowSubmitModal(false);
            void complete.requestExport();
          }}
        />
      )}
    </ResponsiveModal>
  );
}

export default TransactionDetails;
