import React, { useState, useEffect, useRef } from "react";
import { ExportUnencryptedNotice } from "./common/ExportUnencryptedNotice";
import { ResponsiveModal, MODAL_PANEL } from "./common/ResponsiveModal";
import { InfoTooltip } from "./common/InfoTooltip";
import type { Transaction } from "../../electron/types/models";
import { checklistService, settingsService, transactionService } from '../services';
import logger from '../utils/logger';
import { useFeatureGate } from "../hooks/useFeatureGate";
import { UpgradePrompt } from "./common/UpgradePrompt";
import { isPaywallLockedError } from "../services/entitlementService";
import { EXPORT_NOT_RECORDED_BODY, EXPORT_NOT_RECORDED_HEADING } from "../utils/exportAuditCopy";
import { ExportUnlockPrompt } from "./paywall/ExportUnlockPrompt";
import { formatLastExported } from "../utils/formatUtils";
import { dealLockReason, DEAL_LOCK_EDIT_TOOLTIP } from "../utils/dealLock";
import { useAuditCoverageCheck } from "../hooks/useAuditCoverageCheck";
import { readChosenTextSource } from "./transactionDetailsModule/components/TextCoverageNotice";
import { coverageDay, endLine, iphoneStartWithAction } from "./transactionDetailsModule/components/coverageCopy";
import { GetOlderTexts } from "./transactionDetailsModule/components/GetOlderTexts";
import type { SourceCoverageGap, TextSource } from "../../electron/types/auditCoverage";
import {
  TransactionDatesFields,
  saveConfirmedTransactionDates,
  useCommissionForm,
  useTransactionDatesForm,
  validateTransactionDates,
} from "./transactionDates";

interface ExportModalProps {
  transaction: Transaction;
  userId: string;
  onClose: () => void;
  onExportComplete: (result: unknown) => void;
}

/**
 * ExportModal Component
 * Enhanced export with date verification, content/format selection
 */
function ExportModal({
  transaction,
  userId,
  onClose,
  onExportComplete,
}: ExportModalProps) {
  const [step, setStep] = useState(1); // 1: Date Verification, 2: Export Options, 3: Exporting, 5: Success, 4: Close Prompt (shown AFTER success), 6: Unlock Prompt (BACKLOG-2075)

  // BACKLOG-2075: shown when an export attempt hits the per-transaction paywall.
  const [showUnlockPrompt, setShowUnlockPrompt] = useState(false);

  // BACKLOG-3498: Step 1's dates live in the shared transactionDates module —
  // Start Date (started_at), Closing Date (closing_deadline, optional) and
  // End Date (closed_at, used to filter communications).
  const { dates, setDate } = useTransactionDatesForm(transaction);
  const { startDate, endDate } = dates;
  // BACKLOG-3520: the commission block of the same step. An empty commission
  // shows an inline warning and never blocks; an unparseable figure does.
  const commission = useCommissionForm(transaction);
  // BACKLOG-3910 (slice d, founder 2026-10-12): a locked deal (with the broker,
  // or sealed) is read-only. It still exports, with the dates it was submitted
  // with: the fields are disabled, nothing is saved, and the close prompt is
  // not offered (the main process refuses any write to a locked deal).
  const lockReason = dealLockReason(transaction.submission_status);
  const datesLockedTooltip = lockReason ? DEAL_LOCK_EDIT_TOOLTIP[lockReason] : undefined;
  // BACKLOG-3910d: the prop can be older than the row (a submit on this screen
  // changes the row, not the prop). When main refuses the date save as locked,
  // this holds the reason it gave; the export goes ahead with the saved dates.
  const [refusedLock, setRefusedLock] = useState<"submitted" | "sealed" | null>(null);
  const effectiveLock = lockReason ?? refusedLock;
  // Founder 2026-10-12: only an approved (sealed) deal can still be closed.
  const closeOffered = !effectiveLock || effectiveLock === "sealed";

  const [contentType, setContentType] = useState<"both" | "emails" | "texts">("both");
  const [attachmentType, setAttachmentType] = useState<"all" | "email" | "text" | "none">("all");
  const [exportFormat, setExportFormat] = useState("combined-pdf"); // combined-pdf, folder, pdf, excel, csv, json, txt_eml
  const [emailExportMode, setEmailExportMode] = useState<"thread" | "individual">("thread");
  const [exporting, setExporting] = useState(false);
  // BACKLOG-4016: one click, one export. The ref is the authority (two clicks in
  // one task see it before any render); the state drives what the user sees
  // (Export and the gate buttons disabled from the first click). Set before the
  // first await, released in finally on every exit.
  const exportBusyRef = useRef(false);
  const [exportBusy, setExportBusy] = useState(false);
  const runOnce = async (fn: () => Promise<void>): Promise<void> => {
    if (exportBusyRef.current) return;
    exportBusyRef.current = true;
    setExportBusy(true);
    try {
      await fn();
    } finally {
      exportBusyRef.current = false;
      setExportBusy(false);
    }
  };
  const [error, setError] = useState<string | null>(null);
  const [exportProgress, setExportProgress] = useState<{
    stage: string;
    current: number;
    total: number;
    message: string;
  } | null>(null);
  const [exportedPath, setExportedPath] = useState<string | null>(null);
  // BACKLOG-3339: the file was saved but the export was not recorded. Step 5
  // then shows the warning form, and Done skips the "mark as closed?" prompt.
  const [notRecorded, setNotRecorded] = useState(false);
  const [saveAsDefault, setSaveAsDefault] = useState(false);
  // BACKLOG-3767: add the deal's checklists to the PDF. ON by default; a saved
  // "every export" choice overrides it. A saved record with no such key (every
  // record written before this option existed) keeps the default.
  const [includeChecklist, setIncludeChecklist] = useState(true);
  // Whether this deal has at least one checklist the export can print. The option
  // is shown only then. BACKLOG-3966: the private My items checklist is never
  // exported, so a deal whose only checklist is private does not count.
  const [hasChecklist, setHasChecklist] = useState(false);

  // BACKLOG-334: TRUE once the saved export preferences have loaded AND carry a
  // usable format. Only then does step 1 show the "Export format" button in its
  // heading row and send its primary straight into the export.
  const [hasSavedDefaults, setHasSavedDefaults] = useState(false);

  // BACKLOG-2292 (Layer 3): export completeness gate. Shown when the audit start
  // predates the imported message history and no targeted import has run yet.
  const {
    checkExportCompleteness,
    runMessagesImport,
    importing: coverageImporting,
    progress: coverageProgress,
    // BACKLOG-2305/2309: TRUE once the coverage import spans multiple passes, so
    // the per-pass percentage is meaningless — the gate below renders an
    // indeterminate bar instead of a looping 0→100 one (same flag/semantics the
    // AuditCoveragePrompt popup consumes).
    indeterminate: coverageIndeterminate,
  } = useAuditCoverageCheck(userId);
  const [completenessGate, setCompletenessGate] = useState<{
    auditStartISO: string | null;
    importerAvailable: boolean;
    /**
     * BACKLOG-3892 S2 (SR D3b): the gap is this deal's iPhone texts. Only an
     * iPhone sync can fill it, so the gate says so and never offers "Update now"
     * (the Mac import), which could not clear it.
     */
    iphone?: { coveredSince: string | null; startGap?: SourceCoverageGap };
    /**
     * BACKLOG-3892 W1: the chosen source's last sync is more than a day before the end
     * of the audit period (newer texts may be missing). Alone it opens the gate too.
     */
    endGap?: SourceCoverageGap;
    /** BACKLOG-3892 W1: false = the gate is about newer texts only (no start gap to explain). */
    startShown?: boolean;
  } | null>(null);
  // BACKLOG-3892 W2: the source the gate was checked for (the recheck uses it too).
  const [gateSource, setGateSource] = useState<TextSource | null>(null);

  // Feature gate check
  const { isAllowed, loading: featureGateLoading } = useFeatureGate();
  const canExportText = isAllowed("text_export");
  const canExportEmail = isAllowed("email_export");
  const canExport = canExportText || canExportEmail;
  const canAttachEmail = isAllowed("desktop_email_attachments");
  const canAttachText = isAllowed("desktop_text_attachments");

  // Auto-reset attachmentType when format or content changes
  useEffect(() => {
    // Summary PDF doesn't support attachments
    if (exportFormat === "pdf") {
      setAttachmentType("none");
      return;
    }
    // Reset incompatible attachment selections when content changes
    if (contentType === "emails" && attachmentType === "text") setAttachmentType("none");
    if (contentType === "emails" && attachmentType === "all") setAttachmentType("email");
    if (contentType === "texts" && attachmentType === "email") setAttachmentType("none");
    if (contentType === "texts" && attachmentType === "all") setAttachmentType("text");
  }, [exportFormat, contentType, attachmentType]);

  // Formats that are currently implemented
  const implementedFormats = ["pdf", "folder", "combined-pdf"];

  // Load user preferences to set default export options
  useEffect(() => {
    const loadDefaults = async () => {
      if (userId) {
        try {
          const result = await settingsService.getPreferences(userId);
          if (result.success && result.data) {
            const prefs = result.data as {
              export?: {
                defaultFormat?: string;
                emailExportMode?: string;
                contentType?: string;
                attachmentType?: string;
                includeChecklist?: boolean;
              };
            };
            // Only use saved preference if it's an implemented format
            if (prefs.export?.defaultFormat && implementedFormats.includes(prefs.export.defaultFormat)) {
              setExportFormat(prefs.export.defaultFormat);
              // BACKLOG-334: a usable format is what makes this "defaults saved".
              // A partial or legacy record must NOT make the options step vanish.
              setHasSavedDefaults(true);
            }
            // Load email export mode preference
            if (prefs.export?.emailExportMode === "thread" || prefs.export?.emailExportMode === "individual") {
              setEmailExportMode(prefs.export.emailExportMode);
            }
            // Load content type preference (BACKLOG-1551)
            if (prefs.export?.contentType === "both" || prefs.export?.contentType === "emails" || prefs.export?.contentType === "texts") {
              setContentType(prefs.export.contentType);
            }
            // Load attachment type preference (BACKLOG-1551)
            if (prefs.export?.attachmentType === "all" || prefs.export?.attachmentType === "email" || prefs.export?.attachmentType === "text" || prefs.export?.attachmentType === "none") {
              setAttachmentType(prefs.export.attachmentType);
            }
            // BACKLOG-3767: only a saved boolean overrides the ON default.
            if (typeof prefs.export?.includeChecklist === "boolean") {
              setIncludeChecklist(prefs.export.includeChecklist);
            }
          }
        } catch (error) {
          logger.error("Failed to load export preferences:", error);
          // If loading fails, keep the defaults
        }
      }
    };

    loadDefaults();
  }, [userId]);

  // BACKLOG-3767: does this deal have a checklist? Read once per open.
  useEffect(() => {
    let cancelled = false;
    checklistService
      .get(transaction.id)
      .then((result) => {
        if (!cancelled) {
          setHasChecklist(!!result.success && (result.data?.checklists ?? []).some((d) => !d.checklist.isPrivate));
        }
      })
      .catch(() => {
        if (!cancelled) setHasChecklist(false);
      });
    return () => {
      cancelled = true;
    };
  }, [transaction.id]);

  // Adjust attachmentType default when feature gates finish loading
  useEffect(() => {
    if (!featureGateLoading) {
      if (attachmentType === "all" && (!canAttachEmail || !canAttachText)) {
        // Downgrade to the best available option
        if (canAttachEmail) setAttachmentType("email");
        else if (canAttachText) setAttachmentType("text");
        else setAttachmentType("none");
      } else if (attachmentType === "email" && !canAttachEmail) {
        setAttachmentType(canAttachText ? "text" : "none");
      } else if (attachmentType === "text" && !canAttachText) {
        setAttachmentType(canAttachEmail ? "email" : "none");
      }
    }
  }, [featureGateLoading, canAttachEmail, canAttachText]);

  // Listen for folder export progress events
  useEffect(() => {
    if (exporting && exportFormat === "folder") {
      const cleanup = window.api.onExportFolderProgress((progress) => {
        setExportProgress(progress);
      });
      return cleanup;
    }
  }, [exporting, exportFormat]);

  /**
   * BACKLOG-334: the step-1 date checks, shared by the primary button and the
   * "Export format" button. Both routes into the export now run them, so the
   * new button cannot reach the export with a missing or inverted date range.
   */
  const datesAreValid = (): boolean => {
    const dateError = validateTransactionDates(dates);
    setError(dateError);
    return dateError === null;
  };

  const handleDateVerification = () => {
    if (!datesAreValid()) return;
    // BACKLOG-334: with defaults saved the options step has nothing left to ask,
    // so the primary runs the export directly (and reads "Export", not "Next").
    // The completeness gate and the paywall are unaffected: both fire from
    // inside handleExport/proceedWithExport, not from step 2's render.
    if (!commission.parsed.ok) return;
    if (hasSavedDefaults) {
      void handleExport();
      return;
    }
    setStep(2);
  };

  /**
   * BACKLOG-334: "Export format", in step 1's heading row. Opens the options pre-filled
   * with what this export will use. Back returns to step 1, and the choices
   * apply to this export only unless the save checkbox is ticked.
   */
  const handleOpenExportOptions = () => {
    if (!datesAreValid()) return;
    if (!commission.parsed.ok) return;
    setStep(2);
  };

  // BACKLOG-3767: the checklist option applies to One PDF and Summary PDF only.
  const checklistOptionShown =
    hasChecklist && (exportFormat === "combined-pdf" || exportFormat === "pdf");

  /**
   * Fire the actual export IPC for the current format. Returns the raw result so
   * the caller can branch on success / PAYWALL_LOCKED (BACKLOG-2075) / other error.
   */
  const runExportCall = async (): Promise<{ success: boolean; path?: string; error?: string; notRecorded?: boolean }> => {
    if (exportFormat === "folder") {
      // Folder export for a comprehensive audit package.
      // BACKLOG-2771: content is stated ONCE. This used to also send
      // includeEmails/includeTexts/includeAttachments — three encodings of the
      // same two answers, read by different consumers on the other side.
      return window.api.transactions.exportFolder(transaction.id, {
        emailExportMode,
        contentType,
        attachmentType,
      });
    }
    // Enhanced export for single-file formats.
    // summaryOnly: true for "pdf" = report + indexes only; "combined-pdf" = full content.
    const actualFormat = exportFormat === "combined-pdf" ? "pdf" : exportFormat;
    const summaryOnly = exportFormat === "pdf";
    // BACKLOG-2771: no vocabulary translation here any more — both channels
    // speak "both" | "emails" | "texts", and the compiler rejects the retired
    // "email"/"text" spelling.
    return window.api.transactions.exportEnhanced(transaction.id, {
      exportFormat: actualFormat,
      contentType,
      startDate,
      endDate,
      summaryOnly,
      attachmentType,
      emailExportMode,
      // BACKLOG-3767: only the two PDF formats render it.
      includeChecklist: checklistOptionShown && includeChecklist,
    });
  };

  /**
   * Run the export and route the result. On PAYWALL_LOCKED (BACKLOG-2075), open
   * the unlock prompt instead of showing a raw error; the prompt's onUnlocked
   * re-invokes this to proceed into the normal success path.
   */
  const proceedWithExport = async (): Promise<void> => {
    setExporting(true);
    setError(null);
    setExportProgress(null);
    setNotRecorded(false);
    setStep(3);
    try {
      const result = await runExportCall();

      // BACKLOG-3339: saved but not recorded. Checked BEFORE `success`, which
      // is false here: the file exists, so this is the finished screen with
      // Open still available, not an error on the options screen.
      if (!result.success && result.notRecorded && result.path) {
        setExportedPath(result.path);
        setNotRecorded(true);
        setStep(5);
        return;
      }

      if (result.success) {
        // 'path' (folder export) or 'filePath' (PDF export) response shapes.
        const exportPath = result.path || (result as { filePath?: string }).filePath || null;
        setExportedPath(exportPath);
        // Show the success screen first (Open Audit / Done). The "mark as closed?"
        // prompt (step 4) is surfaced afterward, from the success screen's Done button.
        setStep(5);
        return;
      }

      // BACKLOG-2075: a locked transaction surfaces as PAYWALL_LOCKED. Convert it
      // into an unlock CTA rather than a raw error. Step 6 hosts the prompt.
      if (isPaywallLockedError(result.error)) {
        setShowUnlockPrompt(true);
        setStep(6);
        return;
      }

      setError(result.error || "Export failed");
      setStep(2);
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : "Export failed";
      // Defensive: a thrown PAYWALL_LOCKED (should arrive as a result) still routes to the prompt.
      if (isPaywallLockedError(errorMessage)) {
        setShowUnlockPrompt(true);
        setStep(6);
        return;
      }
      setError(errorMessage);
      setStep(2);
    } finally {
      setExporting(false);
      setExportProgress(null);
    }
  };

  const handleExport = () => runOnce(startExport);

  const startExport = async () => {
    setError(null);
    setExportProgress(null);

    // Update transaction dates FIRST so the audit window is current for the
    // completeness check below. (Do NOT jump to the exporting screen yet — the
    // Layer-3 gate may intercept.)
    // BACKLOG-3498: the one shared writer of the confirmed dates.
    // With nothing to say about commission the call is exactly the two-argument
    // call it was before BACKLOG-3520.
    if (!datesLockedTooltip) {
      const updateResult = commission.update
        ? await saveConfirmedTransactionDates(transaction.id, dates, commission.update)
        : await saveConfirmedTransactionDates(transaction.id, dates);
      if (updateResult.dealLocked) {
        // Locked since the prop was read: export with the saved dates.
        setRefusedLock(updateResult.dealLocked);
      } else if (!updateResult.success) {
        setError(`Failed to save dates: ${updateResult.error}`);
        setStep(1);
        return;
      }
    }

    // Save export options as defaults if requested (BACKLOG-1551). Non-blocking.
    if (saveAsDefault && userId) {
      try {
        await settingsService.updatePreferences(userId, {
          export: { defaultFormat: exportFormat, emailExportMode, contentType, attachmentType, includeChecklist },
        });
      } catch (err) {
        logger.error("Failed to save export defaults:", err);
      }
    }

    // BACKLOG-2292 (Layer 3): completeness gate. This FIXES the prior race where
    // proceedWithExport ran immediately after the fire-and-forget date-change
    // trigger, so an export could be produced before older messages finished
    // importing. Now we OBSERVE completeness before proceeding, and only prompt
    // when the audit start actually predates the imported message history.
    if (userId) {
      // BACKLOG-3892 S2: for an iPhone user, completeness is the deal's iPhone coverage.
      const chosen = await readChosenTextSource(userId);
      setGateSource(chosen);
      const completeness = await checkExportCompleteness(transaction.id, chosen);
      const endGap = completeness?.textEndGap;
      if (completeness && !completeness.complete && completeness.iphoneGap) {
        setCompletenessGate({
          auditStartISO: completeness.auditStartISO,
          importerAvailable: false,
          iphone: { coveredSince: completeness.iphoneCoveredSince ?? null, startGap: completeness.textStartGap },
          ...(endGap ? { endGap } : {}),
        });
        return;
      }
      if (completeness && !completeness.complete && completeness.needsMessagesImport && completeness.iphoneGap === undefined) {
        setCompletenessGate({
          auditStartISO: completeness.auditStartISO,
          importerAvailable: completeness.messagesImporterAvailable,
          ...(endGap ? { endGap } : {}),
        });
        return;
      }
      // BACKLOG-3892 W1 (founder f240c29a): newer texts may be missing — say so before
      // exporting. Only the Mac import can be run from here ("Update now").
      if (completeness && endGap) {
        setCompletenessGate({
          auditStartISO: completeness.auditStartISO,
          importerAvailable: endGap.source === "mac" && completeness.messagesImporterAvailable,
          endGap,
          startShown: false,
        });
        return;
      }
    }

    await proceedWithExport();
  };

  // BACKLOG-2292 (Layer 3): "Update now" from the export gate. Runs a targeted
  // import + expansion, then OBSERVES completeness (re-query) before exporting —
  // never swallows a failed import into a green export (BACKLOG-1875).
  const handleGateUpdateNow = () => runOnce(gateUpdateNow);

  const gateUpdateNow = async () => {
    const auditStart = completenessGate?.auditStartISO ?? startDate;
    const outcome = await runMessagesImport(auditStart, transaction.id);
    // BACKLOG-3892 W2: recheck for the same source the gate was opened for.
    const recheck = gateSource
      ? await checkExportCompleteness(transaction.id, gateSource)
      : await checkExportCompleteness(transaction.id);
    setCompletenessGate(null);
    // Proceed when complete now OR a real device import ran (we scanned back to
    // the audit start — a floor still above it means nothing older exists).
    // BACKLOG-3892 W1: "complete" says nothing about newer texts — an end gap that is
    // still there after an import that did not run re-surfaces the choice.
    // BACKLOG-4274 R7: a stopped import did not scan back to the audit start.
    if ((recheck && recheck.complete && !recheck.textEndGap) || (outcome.importRan && !outcome.cancelled)) {
      await proceedWithExport();
      return;
    }
    // The import did not actually run (no importer / already running / failed) —
    // re-surface the explicit choice instead of silently exporting incomplete.
    setError(
      outcome.error
        ? `Older messages could not be imported: ${outcome.error}`
        : null,
    );
    setCompletenessGate({
      auditStartISO: recheck?.auditStartISO ?? auditStart,
      importerAvailable: recheck?.messagesImporterAvailable ?? false,
      ...(recheck?.textEndGap ? { endGap: recheck.textEndGap } : {}),
      // Only newer texts are still missing: no start gap to explain.
      ...(recheck?.textEndGap && recheck.complete ? { startShown: false } : {}),
    });
  };

  // BACKLOG-3892 S6: "Get older texts" read the deal's older texts from the kept iPhone
  // backup. Re-check WITH the source the gate was opened for (the W2 rule); complete and
  // no newer gap -> export (as "Update now" does), otherwise the gate shows what is left.
  type Recheck = NonNullable<Awaited<ReturnType<typeof checkExportCompleteness>>>;
  // Re-render the gate from a fresh result. NEVER exports.
  const renderGateFrom = (recheck: Recheck) => {
    const endGap = recheck.textEndGap;
    if (!recheck.complete && recheck.iphoneGap) {
      setCompletenessGate({
        auditStartISO: recheck.auditStartISO,
        importerAvailable: false,
        iphone: { coveredSince: recheck.iphoneCoveredSince ?? null, startGap: recheck.textStartGap },
        ...(endGap ? { endGap } : {}),
      });
      return;
    }
    if (endGap) {
      setCompletenessGate({
        auditStartISO: recheck.auditStartISO,
        importerAvailable: endGap.source === "mac" && recheck.messagesImporterAvailable,
        endGap,
        startShown: false,
      });
      return;
    }
    // Not complete, no iPhone start gap, no newer gap (e.g. a stale expansion): show the
    // generic gate from the fresh result rather than exporting (unlike handleExport).
    if (!recheck.complete) {
      setCompletenessGate({
        auditStartISO: recheck.auditStartISO,
        importerAvailable: recheck.messagesImporterAvailable,
      });
    }
  };

  const handleGateBackfilled = () => runOnce(gateBackfilled);

  const gateBackfilled = async () => {
    const recheck = gateSource
      ? await checkExportCompleteness(transaction.id, gateSource)
      : await checkExportCompleteness(transaction.id);
    if (!recheck) return;
    if (recheck.complete && !recheck.textEndGap) {
      setCompletenessGate(null);
      await proceedWithExport();
      return;
    }
    renderGateFrom(recheck);
  };

  // The run was refused as locked / no-gap / nothing-older: re-check and re-render only.
  const handleGateRefused = async () => {
    const recheck = gateSource
      ? await checkExportCompleteness(transaction.id, gateSource)
      : await checkExportCompleteness(transaction.id);
    if (recheck) renderGateFrom(recheck);
  };

  // "Export anyway" — the user makes an explicit, informed decision to export
  // without the older messages (converts silent incompleteness into a choice).
  const handleGateExportAnyway = () =>
    runOnce(async () => {
      setCompletenessGate(null);
      await proceedWithExport();
    });

  const handleGateCancel = () => {
    setCompletenessGate(null);
    setStep(1);
  };

  // Handle the close prompt (step 4), which now follows the success screen.
  // Either choice finishes the flow: apply the close if requested, then dismiss.
  const handleCloseTransaction = async (shouldClose: boolean) => {
    if (shouldClose) {
      try {
        await transactionService.update(transaction.id, { status: "closed" });
      } catch (err) {
        logger.error("Failed to close transaction:", err);
        // Continue to dismissal even if closing fails
      }
    }
    onExportComplete({ success: true, path: exportedPath });
  };

  // Handle opening the exported file in Finder
  const handleOpenInFinder = async () => {
    if (!exportedPath) return;
    try {
      const result = await window.api.shell.openFolder(exportedPath);
      if (result && !result.success) {
        logger.warn("Could not open the export location:", result.error);
      }
    } catch (err) {
      logger.error("Failed to open the export location:", err);
    }
  };

  // "Done" on the success screen. If the transaction can still be closed, surface
  // the "mark as closed?" prompt (step 4); otherwise finish the flow.
  const handleDismissSuccess = () => {
    if (notRecorded) {
      // BACKLOG-3339: no close prompt for an export that was not recorded.
      onExportComplete({ success: false, notRecorded: true, path: exportedPath });
      return;
    }
    if (transaction.status === "closed" || !closeOffered) {
      onExportComplete({ success: true, path: exportedPath });
    } else {
      setStep(4);
    }
  };

  // C6: When feature is gated, render ONLY UpgradePrompt with title and close button
  if (!featureGateLoading && !canExport) {
    return (
      <ResponsiveModal onClose={onClose} zIndex="z-[70]" overlayClassName="bg-black bg-opacity-50" panelClassName={MODAL_PANEL.lg}>
          {/* Header */}
          <div className="flex-shrink-0 bg-gradient-to-r from-purple-500 to-indigo-600 px-3 sm:px-6 pt-6 sm:pt-4 pb-3 sm:pb-4 sm:rounded-t-xl shadow-lg">
            {/* Mobile */}
            <div className="sm:hidden flex items-center justify-between">
              <button
                onClick={onClose}
                className="text-white hover:bg-white hover:bg-opacity-20 rounded-lg px-2 py-2 transition-all flex items-center gap-1 font-medium text-sm"
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 19l-7-7m0 0l7-7m-7 7h18" />
                </svg>
                Back
              </button>
              <h3 className="text-lg font-bold text-white">Export</h3>
            </div>
            {/* Desktop */}
            <div className="hidden sm:flex items-center justify-between">
              <div>
                <h3 className="text-xl font-bold text-white">Export Transaction Audit</h3>
                <p className="text-purple-100 text-sm">{transaction.property_address}</p>
              </div>
              <button
                onClick={onClose}
                className="text-white hover:bg-white hover:bg-opacity-20 rounded-full p-1 transition-all"
              >
                <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
          </div>

          {/* Gated content: only UpgradePrompt */}
          <div className="flex-1 overflow-y-auto p-6">
            <UpgradePrompt
              featureName="Export"
              description="Exporting transaction audits is not available on your current plan."
              onDismiss={onClose}
            />
          </div>
      </ResponsiveModal>
    );
  }

  // BACKLOG-2309: mirror AuditCoveragePrompt's BACKLOG-2305 semantics on the
  // export completeness gate. Fall back to an indeterminate "Updating…" bar
  // whenever we lack a trustworthy determinate percentage (multi-pass import, or
  // importing before the first progress event) so it never visibly loops 0→100.
  const coveragePercent = coverageProgress
    ? Math.max(0, Math.min(100, Math.round(coverageProgress.percent)))
    : 0;
  const coverageShowIndeterminate =
    coverageImporting && (coverageIndeterminate || coverageProgress === null);

  return (
    <ResponsiveModal onClose={onClose} zIndex="z-[70]" overlayClassName="bg-black bg-opacity-50" panelClassName={MODAL_PANEL.lg}>
        {/* Header */}
        <div className="flex-shrink-0 bg-gradient-to-r from-purple-500 to-indigo-600 px-3 sm:px-6 pt-6 sm:pt-4 pb-3 sm:pb-4 sm:rounded-t-xl shadow-lg">
          {/* Mobile */}
          <div className="sm:hidden flex items-center justify-between">
            <button
              onClick={onClose}
              disabled={exporting}
              className="text-white hover:bg-white hover:bg-opacity-20 rounded-lg px-2 py-2 transition-all flex items-center gap-1 font-medium text-sm disabled:opacity-50"
            >
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 19l-7-7m0 0l7-7m-7 7h18" />
              </svg>
              Back
            </button>
            <h3 className="text-lg font-bold text-white">Export</h3>
          </div>
          {/* Desktop */}
          <div className="hidden sm:flex items-center justify-between">
            <div>
              <h3 className="text-xl font-bold text-white">Export Transaction Audit</h3>
              <p className="text-purple-100 text-sm">{transaction.property_address}</p>
            </div>
            <button
              onClick={onClose}
              disabled={exporting}
              className="text-white hover:bg-white hover:bg-opacity-20 rounded-full p-1 transition-all disabled:opacity-50"
            >
              <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        </div>

        {/* Content — flex-1 + scroll so the MODAL_PANEL.lg fixed-height frame
            (85vh, overflow-hidden) keeps a constant size while long steps scroll
            inside it. Matches the transaction-details window's structure. */}
        <div className="flex-1 overflow-y-auto p-6">
          {/* The unlock prompt (step 6) owns its own presentation — never wrap it
              in the generic red error banner (BACKLOG-2075: the paywall is not an error). */}
          {error && step !== 6 && (
            <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg">
              <p className="text-sm text-red-800">{error}</p>
            </div>
          )}

          {/* Step 1: Date Verification */}
          {step === 1 && (
            <TransactionDatesFields
              transaction={transaction}
              dates={dates}
              onDateChange={setDate}
              commission={commission}
              commissionRoute="export"
              lockedTooltip={datesLockedTooltip}
              headerAction={
                hasSavedDefaults ? (
                  <div className="flex gap-2">
                    <button
                      onClick={handleOpenExportOptions}
                      className="inline-flex items-center gap-2 px-4 py-2 text-sm font-medium text-blue-600 bg-blue-50 hover:bg-blue-100 rounded-lg transition-colors"
                      data-testid="export-format-button"
                    >
                      <svg
                        className="w-4 h-4"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d="M12 6V4m0 2a2 2 0 100 4m0-4a2 2 0 110 4m-6 8a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4m6 6v10m6-2a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4"
                        />
                      </svg>
                      Export format
                    </button>
                  </div>
                ) : undefined
              }
              meta={
                /* BACKLOG-2109: surface when this transaction was last exported */
                <p
                  className="text-sm text-gray-500 mb-6"
                  data-testid="export-last-exported"
                >
                  {formatLastExported(transaction) ?? "Never exported"}
                </p>
              }
            />
          )}

          {/* Step 2: Export Options */}
          {step === 2 && (
            <div className="space-y-5">
              <div>
                <h4 className="text-lg font-semibold text-gray-900 mb-1">
                  Export Options
                </h4>
                <p className="text-sm text-gray-600">
                  Choose your format, content, and attachment preferences.
                </p>
              </div>

              {/* FORMAT section */}
              <div>
                <label className="block text-xs font-semibold text-gray-500 uppercase tracking-wider mb-2">
                  Format
                </label>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {/* One PDF - Combined export (default) */}
                  <button
                    onClick={() => setExportFormat("combined-pdf")}
                    disabled={!canExportEmail && !canExportText}
                    className={`px-4 py-3 rounded-lg font-medium transition-all text-left ${
                      !canExportEmail && !canExportText
                        ? "bg-gray-50 text-gray-400 cursor-not-allowed border border-gray-200"
                        : exportFormat === "combined-pdf"
                          ? "bg-purple-500 text-white shadow-md"
                          : "bg-gray-100 text-gray-700 hover:bg-gray-200"
                    }`}
                  >
                    <div className="flex items-center">
                      <span className="font-semibold text-sm">One PDF</span>
                      <InfoTooltip text="Summary report + all email threads + all text conversations merged into a single PDF file" />
                    </div>
                    <div className="text-xs opacity-80 mt-0.5">Combined PDF with all content</div>
                  </button>
                  <button
                    onClick={() => setExportFormat("folder")}
                    className={`px-4 py-3 rounded-lg font-medium transition-all text-left ${
                      exportFormat === "folder"
                        ? "bg-purple-500 text-white shadow-md"
                        : "bg-gray-100 text-gray-700 hover:bg-gray-200"
                    }`}
                  >
                    <div className="flex items-center">
                      <span className="font-semibold text-sm">Audit Package</span>
                      <InfoTooltip text="Export as individual files organized in folders" />
                    </div>
                    <div className="text-xs opacity-80 mt-0.5">
                      Folder with individual PDFs
                    </div>
                  </button>
                  <button
                    onClick={() => setExportFormat("pdf")}
                    className={`px-4 py-3 rounded-lg font-medium transition-all text-left ${
                      exportFormat === "pdf"
                        ? "bg-purple-500 text-white shadow-md"
                        : "bg-gray-100 text-gray-700 hover:bg-gray-200"
                    }`}
                  >
                    <div className="flex items-center">
                      <span className="font-semibold text-sm">Summary PDF</span>
                      <InfoTooltip text="Generate a summary report PDF without full message content" />
                    </div>
                    <div className="text-xs opacity-80 mt-0.5">
                      Transaction report only
                    </div>
                  </button>
                </div>
              </div>

              {/* CONTENT section */}
              <div>
                <label className="block text-xs font-semibold text-gray-500 uppercase tracking-wider mb-2">
                  Content
                </label>
                <div className="flex flex-wrap gap-1.5 sm:gap-2">
                  {(["both", "emails", "texts"] as const).map((value) => {
                    const labels: Record<string, string> = { both: "Both", emails: "Emails Only", texts: "Texts Only" };
                    const tooltips: Record<string, string> = {
                      both: "Export both email threads and text message conversations",
                      emails: "Export only email threads",
                      texts: "Export only text message conversations",
                    };
                    const isDisabled = (value === "emails" && !canExportEmail) || (value === "texts" && !canExportText);
                    return (
                      <button
                        key={value}
                        onClick={() => { if (!isDisabled) setContentType(value); }}
                        disabled={isDisabled}
                        className={`px-4 py-2 rounded-full text-sm font-medium transition-all ${
                          contentType === value
                            ? "bg-purple-500 text-white shadow-sm"
                            : isDisabled
                              ? "bg-gray-50 text-gray-400 cursor-not-allowed border border-gray-200"
                              : "bg-gray-100 text-gray-700 hover:bg-gray-200"
                        }`}
                      >
                        <span className="flex items-center gap-1.5">
                          {labels[value]}
                          <InfoTooltip text={tooltips[value]} />
                          {isDisabled && (
                            <span className="text-xs bg-amber-100 text-amber-700 px-1.5 py-0.5 rounded">Upgrade</span>
                          )}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* ATTACHMENTS section - grayed out for Summary PDF */}
              <div className={exportFormat === "pdf" ? "opacity-40 pointer-events-none" : ""}>
                <label className="flex items-center text-xs font-semibold text-gray-500 uppercase tracking-wider mb-2">
                  Attachments
                  <InfoTooltip text="Attachments are exported as separate files in an /attachments folder, not embedded in the PDF." />
                </label>

                <div className="flex flex-wrap gap-1.5 sm:gap-2">
                  {/* All - requires both attachment licenses, and content must be "both" */}
                  <button
                    onClick={() => { if (canAttachEmail && canAttachText && contentType === "both") setAttachmentType("all"); }}
                    disabled={!canAttachEmail || !canAttachText || contentType !== "both"}
                    className={`px-4 py-2 rounded-full text-sm font-medium transition-all ${
                      attachmentType === "all"
                        ? "bg-purple-500 text-white shadow-sm"
                        : canAttachEmail && canAttachText && contentType === "both"
                          ? "bg-gray-100 text-gray-700 hover:bg-gray-200"
                          : "bg-gray-50 text-gray-400 cursor-not-allowed border border-gray-200"
                    }`}
                  >
                    <span className="flex items-center gap-1.5">
                      All
                      <InfoTooltip text="Include both email and text message attachments" />
                      {(!canAttachEmail || !canAttachText) && (
                        <span className="text-xs bg-amber-100 text-amber-700 px-1.5 py-0.5 rounded">Upgrade</span>
                      )}
                    </span>
                  </button>
                  {/* Email attachments only - disabled when content is texts only */}
                  <button
                    onClick={() => { if (canAttachEmail && contentType !== "texts") setAttachmentType("email"); }}
                    disabled={!canAttachEmail || contentType === "texts"}
                    className={`px-4 py-2 rounded-full text-sm font-medium transition-all ${
                      attachmentType === "email"
                        ? "bg-purple-500 text-white shadow-sm"
                        : canAttachEmail && contentType !== "texts"
                          ? "bg-gray-100 text-gray-700 hover:bg-gray-200"
                          : "bg-gray-50 text-gray-400 cursor-not-allowed border border-gray-200"
                    }`}
                  >
                    <span className="flex items-center gap-1.5">
                      Email only
                      <InfoTooltip text="Include only email attachments (images, documents)" />
                      {!canAttachEmail && (
                        <span className="text-xs bg-amber-100 text-amber-700 px-1.5 py-0.5 rounded">Upgrade</span>
                      )}
                    </span>
                  </button>
                  {/* Text attachments only - disabled when content is emails only */}
                  <button
                    onClick={() => { if (canAttachText && contentType !== "emails") setAttachmentType("text"); }}
                    disabled={!canAttachText || contentType === "emails"}
                    className={`px-4 py-2 rounded-full text-sm font-medium transition-all ${
                      attachmentType === "text"
                        ? "bg-purple-500 text-white shadow-sm"
                        : canAttachText && contentType !== "emails"
                          ? "bg-gray-100 text-gray-700 hover:bg-gray-200"
                          : "bg-gray-50 text-gray-400 cursor-not-allowed border border-gray-200"
                    }`}
                  >
                    <span className="flex items-center gap-1.5">
                      Text only
                      <InfoTooltip text="Include only text message attachments (photos, videos)" />
                      {!canAttachText && (
                        <span className="text-xs bg-amber-100 text-amber-700 px-1.5 py-0.5 rounded">Upgrade</span>
                      )}
                    </span>
                  </button>
                  {/* None - always available */}
                  <button
                    onClick={() => setAttachmentType("none")}
                    className={`px-4 py-2 rounded-full text-sm font-medium transition-all ${
                      attachmentType === "none"
                        ? "bg-purple-500 text-white shadow-sm"
                        : "bg-gray-100 text-gray-700 hover:bg-gray-200"
                    }`}
                  >
                    <span className="flex items-center gap-1.5">
                      None
                      <InfoTooltip text="Export without any attachments" />
                    </span>
                  </button>
                </div>

                {/* Upgrade note - stays below the buttons, shown conditionally */}
                {(!canAttachEmail || !canAttachText) && (
                  <p className="mt-3 text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 flex items-start gap-1.5">
                    <span className="shrink-0 mt-px">&#128274;</span>
                    <span>
                      {!canAttachEmail && !canAttachText
                        ? "Email and Text attachments require add-on licenses. Upgrade to include."
                        : !canAttachEmail
                          ? "Email attachments require the Email Attachments add-on. Upgrade to include."
                          : "Text attachments require the Text Attachments add-on. Upgrade to include."
                      }
                    </span>
                  </p>
                )}

              </div>

              {/* CHECKLIST section (BACKLOG-3767) - One PDF and Summary PDF, deals with a checklist */}
              {checklistOptionShown && (
                <div>
                  <label className="flex items-center text-xs font-semibold text-gray-500 uppercase tracking-wider mb-2">
                    Checklist
                  </label>
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={includeChecklist}
                      onChange={(e) => setIncludeChecklist(e.target.checked)}
                      className="w-4 h-4 rounded border-gray-300 text-purple-600 focus:ring-purple-500"
                    />
                    <span className="flex items-center gap-1.5 text-sm text-gray-600">
                      Include checklist items
                      <InfoTooltip text="Each item, complete or not, its note, and links to the emails and texts in this PDF" />
                    </span>
                  </label>
                </div>
              )}

              {/* Save as default checkbox (BACKLOG-1551) */}
              <div className="pt-2 border-t border-gray-200">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={saveAsDefault}
                    onChange={(e) => setSaveAsDefault(e.target.checked)}
                    className="w-4 h-4 rounded border-gray-300 text-purple-600 focus:ring-purple-500"
                  />
                  <span className="text-sm text-gray-600">Use these options for every export</span>
                </label>
              </div>

              {/* Format info moved to InfoTooltip on One PDF button */}
            </div>
          )}

          {/* Step 3: Exporting */}
          {step === 3 && (
            <div className="py-8 text-center">
              <div className="w-16 h-16 border-4 border-purple-600 border-t-transparent rounded-full animate-spin mx-auto mb-4"></div>
              <h4 className="text-lg font-semibold text-gray-900 mb-2">
                {exportFormat === "folder" ? "Creating Audit Package..." : exportFormat === "combined-pdf" ? "Creating Combined PDF..." : "Exporting..."}
              </h4>
              <p className="text-sm text-gray-600">
                {exportProgress
                  ? exportProgress.message
                  : "Creating your compliance audit export. This may take a moment."}
              </p>
              {/* Progress bar removed for cleaner UX - spinner and message are sufficient */}
            </div>
          )}

          {/* Step 4: Close Transaction Prompt */}
          {step === 4 && (
            <div className="py-8 text-center">
              <div className="w-16 h-16 bg-green-100 rounded-full flex items-center justify-center mx-auto mb-4">
                <svg className="w-8 h-8 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                </svg>
              </div>
              <h4 className="text-lg font-semibold text-gray-900 mb-2">
                Export Complete!
              </h4>
              <p className="text-sm text-gray-600 mb-6">
                Would you like to mark this transaction as closed?
              </p>
              <div className="flex justify-center gap-4">
                <button
                  onClick={() => handleCloseTransaction(false)}
                  className="px-6 py-2 border border-gray-300 text-gray-700 rounded-lg font-medium hover:bg-gray-50 transition-all"
                >
                  No, Keep Open
                </button>
                <button
                  onClick={() => handleCloseTransaction(true)}
                  className="px-6 py-2 bg-gradient-to-r from-purple-500 to-indigo-600 text-white rounded-lg font-semibold hover:from-purple-600 hover:to-indigo-700 shadow-md hover:shadow-lg transition-all"
                >
                  Yes, Close Transaction
                </button>
              </div>
            </div>
          )}

          {/* Step 5: Success with Finder Link */}
          {step === 5 && notRecorded && (
            <div className="py-8 text-center" data-testid="export-not-recorded">
              <div className="w-16 h-16 bg-amber-100 rounded-full flex items-center justify-center mx-auto mb-4">
                <svg className="w-8 h-8 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" />
                </svg>
              </div>
              <h4 className="text-lg font-semibold text-gray-900 mb-2">
                {EXPORT_NOT_RECORDED_HEADING}
              </h4>
              <p className="text-sm text-gray-600 mb-6">{EXPORT_NOT_RECORDED_BODY}</p>
              <div className="flex justify-center gap-4">
                {exportedPath && (
                  <button
                    onClick={handleOpenInFinder}
                    className="px-6 py-2 bg-gradient-to-r from-purple-500 to-indigo-600 text-white rounded-lg font-semibold hover:from-purple-600 hover:to-indigo-700 shadow-md hover:shadow-lg transition-all inline-flex items-center gap-2"
                  >
                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 19a2 2 0 01-2-2V7a2 2 0 012-2h4l2 2h4a2 2 0 012 2v1M5 19h14a2 2 0 002-2v-5a2 2 0 00-2-2H9a2 2 0 00-2 2v5a2 2 0 01-2 2z" />
                    </svg>
                    Open Audit
                  </button>
                )}
                <button
                  onClick={handleDismissSuccess}
                  className="px-8 py-2 bg-gradient-to-r from-purple-500 to-indigo-600 text-white rounded-lg font-semibold hover:from-purple-600 hover:to-indigo-700 shadow-md hover:shadow-lg transition-all"
                >
                  Done
                </button>
              </div>
              <ExportUnencryptedNotice />
            </div>
          )}

          {step === 5 && !notRecorded && (
            <div className="py-8 text-center">
              <div className="w-16 h-16 bg-green-100 rounded-full flex items-center justify-center mx-auto mb-4">
                <svg className="w-8 h-8 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                </svg>
              </div>
              <h4 className="text-lg font-semibold text-gray-900 mb-2">
                Export Complete!
              </h4>
              {refusedLock && (
                <p className="text-sm text-gray-500 mb-2">
                  This deal is locked, so the export used the dates already saved.
                </p>
              )}
              <p className="text-sm text-gray-600 mb-6">
                Your {exportFormat === "folder" ? "Audit Package" : exportFormat === "combined-pdf" ? "Combined PDF" : "export"} has been saved successfully.
              </p>
              {/* Buttons side by side */}
              <div className="flex justify-center gap-4">
                {exportedPath && (
                  <button
                    onClick={handleOpenInFinder}
                    className="px-6 py-2 bg-gradient-to-r from-purple-500 to-indigo-600 text-white rounded-lg font-semibold hover:from-purple-600 hover:to-indigo-700 shadow-md hover:shadow-lg transition-all inline-flex items-center gap-2"
                  >
                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 19a2 2 0 01-2-2V7a2 2 0 012-2h4l2 2h4a2 2 0 012 2v1M5 19h14a2 2 0 002-2v-5a2 2 0 00-2-2H9a2 2 0 00-2 2v5a2 2 0 01-2 2z" />
                    </svg>
                    Open Audit
                  </button>
                )}
                <button
                  onClick={handleDismissSuccess}
                  className="px-8 py-2 bg-gradient-to-r from-purple-500 to-indigo-600 text-white rounded-lg font-semibold hover:from-purple-600 hover:to-indigo-700 shadow-md hover:shadow-lg transition-all"
                >
                  Done
                </button>
              </div>
              <ExportUnencryptedNotice />
            </div>
          )}

          {/* Step 6: Export-unlock prompt (BACKLOG-2075). Shown when an export
              attempt hits the per-transaction paywall. On unlock, re-run export. */}
          {step === 6 && showUnlockPrompt && (
            // The modal frame is now a fixed MODAL_PANEL.lg size (85vh); center the
            // unlock prompt within the scrollable body so it doesn't float at the top
            // of the tall frame. The step-6 footer is intentionally hidden — the
            // prompt owns its own actions.
            <div
              className="flex min-h-full items-center justify-center"
              data-testid="export-unlock-step"
            >
              <div className="w-full">
                <ExportUnlockPrompt
                  transactionId={transaction.id}
                  transactionLabel={transaction.property_address}
                  onUnlocked={() => {
                    setShowUnlockPrompt(false);
                    void runOnce(proceedWithExport);
                  }}
                  onCancel={() => {
                    setShowUnlockPrompt(false);
                    setStep(2);
                  }}
                />
              </div>
            </div>
          )}
        </div>

        {/* Footer — desktop: sticky bar, mobile: floating button */}
        {step !== 3 && step !== 4 && step !== 5 && step !== 6 && (
          <>
            {/* Desktop footer */}
            <div className="hidden sm:flex flex-shrink-0 px-6 py-4 bg-gray-50 rounded-b-xl items-center justify-between">
              <button
                onClick={step === 1 ? onClose : () => setStep(1)}
                className="px-4 py-2 text-gray-700 hover:bg-gray-200 rounded-lg font-medium transition-all"
              >
                {step === 1 ? "Cancel" : "Back"}
              </button>
              <button
                onClick={step === 1 ? handleDateVerification : handleExport}
                disabled={exportBusy || (step === 1 && (!startDate || !endDate))}
                className={`px-6 py-2 rounded-lg font-semibold transition-all ${
                  exportBusy || (step === 1 && (!startDate || !endDate))
                    ? "bg-gray-300 text-gray-500 cursor-not-allowed"
                    : "bg-gradient-to-r from-purple-500 to-indigo-600 text-white hover:from-purple-600 hover:to-indigo-700 shadow-md hover:shadow-lg"
                }`}
              >
                {step === 1 ? (hasSavedDefaults ? "Export" : "Next") : "Export"}
              </button>
            </div>
            {/* Mobile floating button */}
            <button
              onClick={step === 1 ? handleDateVerification : handleExport}
              disabled={exportBusy || (step === 1 && (!startDate || !endDate))}
              className={`sm:hidden fixed bottom-4 right-4 z-[71] px-6 py-3 rounded-full font-semibold text-sm shadow-lg transition-all ${
                exportBusy || (step === 1 && (!startDate || !endDate))
                  ? "bg-gray-300 text-gray-500 cursor-not-allowed"
                  : "bg-gradient-to-r from-purple-500 to-indigo-600 text-white hover:from-purple-600 hover:to-indigo-700 hover:shadow-xl"
              }`}
            >
              {step === 1 ? (hasSavedDefaults ? "Export" : "Next →") : "Export"}
            </button>
          </>
        )}

        {/* BACKLOG-2292 (Layer 3): export completeness gate. */}
        {completenessGate && (
          <ResponsiveModal
            onClose={coverageImporting || exportBusy ? undefined : handleGateCancel}
            zIndex="z-[80]"
            panelClassName="max-w-md"
          >
            <div className="p-6" data-testid="export-completeness-gate">
              <div className="flex items-start gap-3 mb-4">
                <div className="flex-shrink-0 w-10 h-10 rounded-full bg-amber-100 flex items-center justify-center">
                  <svg className="w-5 h-5 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01M5.07 19h13.86a2 2 0 001.74-2.98l-6.93-12a2 2 0 00-3.48 0l-6.93 12A2 2 0 005.07 19z" />
                  </svg>
                </div>
                <h3 className="text-lg font-bold text-gray-900">
                  {completenessGate.iphone
                    ? "Your iPhone texts don't reach the start of this audit period yet"
                    : startGapShown(completenessGate)
                      ? "Your audit period extends earlier than the imported message history"
                      : "Some texts may be missing for this transaction\u2019s dates"}
                </h3>
              </div>

              {completenessGate.iphone ? (
                <p className="text-sm text-gray-700 mb-3" data-testid="export-gate-iphone">
                  {iphoneGateLine(completenessGate.iphone.coveredSince, completenessGate.auditStartISO, completenessGate.iphone.startGap)}
                </p>
              ) : startGapShown(completenessGate) ? (
              <p className="text-sm text-gray-700 mb-3">
                {completenessGate.importerAvailable
                  ? "Older messages haven't been imported for this date range yet. Import them now so this audit is complete, or export anyway."
                  : "Older messages for this date range can only be imported on a Mac with Full Disk Access. You can export anyway, but earlier texts won't be included on this device."}
              </p>
              ) : null}

              {/* BACKLOG-3892 S6: fill the iPhone start gap from the kept backup. */}
              {completenessGate.iphone && (
                <div className="text-sm text-gray-700 mb-3 empty:hidden" data-testid="export-gate-get-older-texts">
                  <GetOlderTexts transactionId={transaction.id} onSuccess={handleGateBackfilled} onRefused={handleGateRefused} />
                </div>
              )}

              {/* BACKLOG-3892 W1: newer texts may be missing (the source's last sync). */}
              {completenessGate.endGap && (
                <p className="text-sm text-gray-700 mb-3" data-testid="export-gate-end">
                  {endLine(completenessGate.endGap)}
                </p>
              )}

              {coverageImporting && (
                <div className="mb-4" data-testid="export-gate-progress">
                  <div className="flex items-center justify-between text-xs text-gray-600 mb-1">
                    <span>Updating messages for this audit period…</span>
                    {/* BACKLOG-2305/2309: only show a percentage for a single
                        determinate pass — never across a multi-pass op (it would
                        loop 100%→0%). */}
                    {!coverageShowIndeterminate && <span>{coveragePercent}%</span>}
                  </div>
                  {coverageShowIndeterminate ? (
                    <div
                      className="w-full h-2 bg-gray-200 rounded-full overflow-hidden"
                      data-testid="export-gate-progress-indeterminate"
                    >
                      <div className="h-full w-1/3 bg-indigo-500 rounded-full animate-pulse" />
                    </div>
                  ) : (
                    <div className="w-full h-2 bg-gray-200 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-indigo-500 transition-all"
                        style={{ width: `${coveragePercent}%` }}
                      />
                    </div>
                  )}
                </div>
              )}

              <div className="flex items-center justify-end gap-3 mt-5">
                <button
                  onClick={handleGateExportAnyway}
                  disabled={coverageImporting || exportBusy}
                  className="px-4 py-2 text-gray-700 hover:bg-gray-100 rounded-lg font-medium transition-all disabled:opacity-50 disabled:cursor-not-allowed"
                  data-testid="export-gate-export-anyway"
                >
                  Export anyway
                </button>
                {completenessGate.importerAvailable && (
                  <button
                    onClick={handleGateUpdateNow}
                    disabled={coverageImporting || exportBusy}
                    className="px-5 py-2 rounded-lg font-semibold text-white bg-gradient-to-r from-indigo-500 to-purple-600 hover:from-indigo-600 hover:to-purple-700 shadow-md transition-all disabled:opacity-60 disabled:cursor-not-allowed"
                    data-testid="export-gate-update-now"
                  >
                    {coverageImporting ? "Updating…" : "Update now"}
                  </button>
                )}
              </div>
            </div>
          </ResponsiveModal>
        )}
    </ResponsiveModal>
  );
}

/**
 * BACKLOG-3892 S2 (SR D3b): the export gate's iPhone line — how far back this deal's
 * iPhone texts were read, and the one action that reads further: Sync iPhone (the
 * next sync reads this deal's chats back to its start).
 */
export function iphoneGateLine(
  coveredSince: string | null,
  auditStartISO: string | null,
  // BACKLOG-3892 W: the deal's start gap (who, the new-phone cap) — the approved lines.
  startGap?: SourceCoverageGap,
): string {
  const start = coverageDay(auditStartISO);
  const sync = `Connect your iPhone and click Sync iPhone on the dashboard: the next sync reads this deal's texts back${start ? ` to ${start}` : ""}.`;
  const anyway = "You can also export anyway without the earlier texts.";
  const approved = startGap ? iphoneStartWithAction(startGap, auditStartISO, sync) : null;
  if (approved) return `${approved} ${anyway}`;
  const since = coverageDay(coveredSince);
  const have = since
    ? `Keepr has this deal's iPhone texts from ${since}.`
    : "Keepr hasn't read this deal's iPhone texts back yet.";
  return `${have} ${sync} ${anyway}`;
}

/** BACKLOG-3892 W1: the gate has a START gap to explain (not only newer texts). */
function startGapShown(gate: { startShown?: boolean }): boolean {
  return gate.startShown !== false;
}

export default ExportModal;
