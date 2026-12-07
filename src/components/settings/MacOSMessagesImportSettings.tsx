/**
 * MacOSMessagesImportSettings Component (TASK-1710, TASK-1752)
 *
 * Settings section for importing messages from macOS Messages app.
 * Only visible on macOS platform.
 *
 * Features:
 * - Shows inline progress bar during import (no modal)
 * - Supports cancellation
 * - Displays results after import completes
 *
 * @module settings/MacOSMessagesImportSettings
 */

import { ToggleSwitch } from "./ToggleSwitch";
import { MessagesStoredBlock } from "./MessagesStoredBlock";
import React, { useState, useEffect, useCallback, useRef } from "react";
import { ResponsiveModal } from "../common/ResponsiveModal";
import { ImportInfoPopover } from "./ImportInfoPopover";
// BACKLOG-2749: the ONE pre-import dialog. It replaces the inline amber cap
// prompt and the inline red space-refusal block — surfaces that each worked out
// the same decision from whatever numbers were nearest to hand, and
// contradicted each other on the founder's machine (2026-08-22).
import {
  ImportPlanDialog,
  describeAttachmentSpaceRefusal,
  type ImportPlanDialogReason,
  type FittingWindowCandidate,
  type FittingWindowStatus,
  type CapFittingRange,
} from "./ImportPlanDialog";
import type { MessageImportPlanFacts } from "@electron/types/ipc/window-api-messages";
// BACKLOG-2832: this local shape also omitted "querying", so the panel could
// never name the phase it was actually in during the query pass.
// BACKLOG-3128: ONE exhaustive phase vocabulary, shared with the dashboard pill.
import {
  importPhaseDisplayFor,
  type ImportPhaseDisplay,
} from "../../utils/importPhaseDisplay";
import { FdaHelpSheet } from "../permissions/FdaHelpSheet";
import { forceWindowLine, lastMonthsPhrase, lookbackOptionLabel } from "./LookbackMonthsSelect";
import { useTextsLookback } from "./textsLookback";
import { usePlatform } from "../../contexts/PlatformContext";
import { useSyncOrchestrator } from "../../hooks/useSyncOrchestrator";
import { settingsService, systemService } from '../../services';
import logger from '../../utils/logger';
import { safeErrorMessage } from '../../utils/formatUtils';
import { parseLocalCalendarDay } from '../../utils/dateRangeUtils';
import { formatGb, formatGbUp } from '../../utils/diskSpaceCopy';
// BACKLOG-2734: the defaults and the absent-vs-null resolution now have ONE
// renderer-side definition, shared with `AndroidMessagesSettings`. Both panels
// mirrored the same two constants and the same two ternaries, which is how the
// Android panel came to carry this panel's fixed defects (BACKLOG-2795).
// This panel's preference KEY is unchanged: `messageImport.filters`, which is
// what the main process imports with.
import {
  DEFAULT_MAX_MESSAGES,
  resolveStoredMaxMessages,
} from './messageImportPreferences';

/**
 * BACKLOG-2749: drop the orchestrator's cap sentence from a completion warning.
 *
 * ## What this strips, and why it is NOT because the number is wrong
 *
 * It WAS wrong when this function was written: `SyncOrchestratorService` built
 * the sentence as `totalAvailable - messagesImported` — the window minus what
 * THAT RUN downloaded — so the messages a delta import already had were counted
 * as excluded, and the founder's restore reported **659,619 messages excluded
 * by import limit** where the true figure was 645,576 (708,400 − 62,824).
 *
 * BACKLOG-2794 fixed the producer: the import result now carries `coveredCount`
 * (the admitted set) and the orchestrator subtracts THAT. The sentence arriving
 * here is arithmetically correct today.
 *
 * This function stays anyway, and the reason is a founder decision, not a bug:
 * `fa2112c8` removed the exclusion sentence from THIS panel's completion strip
 * entirely. The strip says what the store now covers and stops. So the clause is
 * deleted here because this surface does not carry it — not because it lies.
 * Deleting the function would put a sentence back on a surface he cleared.
 *
 * ## The coupling that makes this fragile, and the control that holds it
 *
 * The regex is number-agnostic but SENTENCE-anchored. Rewording the orchestrator's
 * string — however truthfully — silently stops this matching, and the clause
 * reappears in the Settings completion strip with nothing failing. Any copy
 * change to that sentence must move this regex in the same commit. Pinned by
 * "the corrected sentence is stripped too" in
 * `MacOSMessagesImportSettings.onePlanDialog-2749.test.tsx`, which feeds this
 * function the post-2794 string.
 *
 * The `^` anchor is what keeps the removal to a LEADING cap clause, PRESERVING
 * the disk-space clause the orchestrator appends to the same string — accurate,
 * and the only notice that attachments were skipped.
 */
export function stripStaleCapClause(
  warning: string | undefined
): string | undefined {
  if (!warning) return warning;
  const stripped = warning
    .replace(
      /^[\d,]+ messages excluded by import limit\. Adjust in Settings\.\s*/,
      ""
    )
    .trim();
  return stripped.length > 0 ? stripped : undefined;
}

/**
 * Import progress state for inline display.
 *
 * BACKLOG-3128: `percent` is gone. The macOS Messages import has no honest
 * single number — see the orchestrator listener — so this panel renders the
 * phase, and real counts when the phase has them.
 *
 * `display` is `undefined` for a phase this panel has no copy for; the render
 * then shows the raw phase text and an indeterminate bar rather than borrowing
 * another phase's label. `current`/`total` are optional for the same reason:
 * absent means "this phase reports no count", not "zero".
 */
interface ImportProgressState {
  phase: string;
  display: ImportPhaseDisplay | undefined;
  current?: number;
  total?: number;
}

interface MacOSMessagesImportSettingsProps {
  userId: string;
  /**
   * BACKLOG-2335: Whether macOS Messages is the ACTIVE import source. When false
   * (e.g. the user picked iPhone or Android above), the panel is shown but its
   * controls are disabled and an explanatory note is rendered — otherwise the
   * controls would no-op silently because SyncOrchestrator skips macOS import
   * for any non-`macos-native` source. Defaults to true (fully enabled).
   */
  enabled?: boolean;
  /**
   * BACKLOG-2335: User-facing reason the panel is inactive, worded from the real
   * active import source (e.g. "…set to iPhone — switch to macOS above…").
   */
  disabledReason?: string;
  /**
   * BACKLOG-3892 (founder QA 2026-10-12): the shared "Import messages from"
   * picker, rendered as a row of Import Preferences directly under "Maximum
   * messages". Settings supplies it only while this panel is the live source.
   */
  lookbackPicker?: React.ReactNode;
}

/**
 * BACKLOG-3213: the fragment of main's absent-database refusal this panel
 * matches on, lower-cased.
 *
 * TRANSCRIBED, NOT INVENTED. It is a substring of
 * `permissionService.checkFullDiskAccess()`'s `userMessage` on the absent
 * path — "Keepr couldn't find a Messages database on this Mac." — which
 * `getAvailableMessageCount` returns verbatim as its `error`.
 *
 * It has to be a copy rather than an import: the producer lives in
 * `electron/`, and the renderer cannot value-import from there (Vite parses
 * it as JavaScript, and `rootDir` refuses the other direction). So the tie is
 * held by a test instead — the absent suite builds its refusal from the shared
 * fixture `tests/fixtures/fdaDeniedIssue-3219.ts` and asserts that the
 * producer's real sentence contains this fragment. Reword either side alone
 * and that assertion reds, rather than the panel silently failing to classify
 * the refusal it can no longer recognise.
 *
 * Deliberately narrower than "messages database": `getPermissionError` emits
 * "Could not find the iMessages database…" on a different channel, and a
 * fragment that matched both would classify a future producer's string by
 * accident.
 *
 * EXPORTED for the drift guard only. A guard that re-typed this literal would
 * tie the FIXTURE to the producer and leave THIS constant free to drift away
 * from both — which is the one direction its name promises to cover.
 */
export const MESSAGES_ABSENT_REASON_FRAGMENT =
  "couldn't find a messages database";

/**
 * Messages import settings for macOS users.
 * Allows manual import of messages from the macOS Messages app.
 */
export function MacOSMessagesImportSettings({
  userId,
  enabled = true,
  disabledReason,
  lookbackPicker,
}: MacOSMessagesImportSettingsProps) {
  const { isMacOS } = usePlatform();
  const { queue, requestSync, markCancelRequested, getQueueItem } = useSyncOrchestrator();

  // Derive importing state from orchestrator queue
  const messagesItem = queue.find(q => q.type === 'messages');
  const isImporting = messagesItem?.status === 'running' || messagesItem?.status === 'pending';

  // BACKLOG-2335: Disable every interactive control when macOS is not the active
  // import source (or while an import is running). Without this the filter
  // selects + Import / Force Re-import buttons stay clickable but silently no-op
  // (SyncOrchestrator skips macOS import for non-`macos-native` sources), which
  // reads to the user as "Re-imported 0 messages".
  const controlsDisabled = !enabled || isImporting;

  // BACKLOG-2748/2776/2794: Cancel spans both states an unfinished import can
  // be in — 'running' and 'pending'.
  //
  // The history matters, because two different things were called "the pending
  // problem". BACKLOG-2748 gated on 'running' because a cancel arriving before
  // main had set `isImporting` was dropped outright. BACKLOG-2776 fixed THAT by
  // holding such a cancel for the next run to consume, and left the gate up for
  // a second reason: a held cancel cannot span minutes, because it would fire at
  // an import the user has long stopped thinking about (PENDING_CANCEL_TTL_MS).
  //
  // Both reasons are about the HELD-CANCEL mechanism, and BACKLOG-2794 stops
  // using it here. A press while the leg is pending does not travel to main at
  // all: it registers a skip on the orchestrator, which drops the leg when the
  // queue reaches it (`markCancelRequested`). Nothing is running, so there is
  // nothing to cancel and nothing to hold — and the founder's minutes-long
  // uncancellable wait, which is what a dashboard sync of
  // ['contacts', 'emails', 'messages'] leaves the messages row sitting in, ends.
  //
  // Held-cancel proof (still the running path): `macOSMessagesImportService.cancel-2748.test.ts`.
  const cancelAvailable =
    messagesItem?.status === 'running' || messagesItem?.status === 'pending';

  // Derive progress from orchestrator queue item.
  //
  // BACKLOG-3128: this used to hard-code `current: 0, total: 0` AND render them,
  // so every import displayed a literal "0 / 0 messages" — a value presented as
  // known that never was (BACKLOG-2886). The producer has always sent real
  // per-phase counts; they had nowhere to ride until the queue item gained
  // `current`/`total`.
  //
  // The blind `as` cast is gone too: an unrecognised phase now resolves to
  // `display: undefined` and renders honestly, instead of being asserted into a
  // union it may not belong to.
  const importProgress: ImportProgressState | null =
    isImporting && messagesItem?.phase
      ? {
          phase: messagesItem.phase,
          display: importPhaseDisplayFor(messagesItem.phase),
          current: messagesItem.current,
          total: messagesItem.total,
        }
      : null;

  // BACKLOG-3128: counts are shown only when the phase actually reports them.
  // The test is `total > 0`, not `total != null` — a zero total cannot produce a
  // fraction, and "0 of 0" is exactly the fabricated value this item removes.
  const hasCounts =
    importProgress?.current !== undefined &&
    importProgress?.total !== undefined &&
    importProgress.total > 0;
  const countFraction =
    hasCounts && importProgress
      ? Math.min(100, Math.max(0, (importProgress.current! / importProgress.total!) * 100))
      : 0;

  const [lastResult, setLastResult] = useState<{
    success: boolean;
    messagesImported: number;
    error?: string;
    cancelled?: boolean;
    /**
     * BACKLOG-2775: the cancelled run was a force re-import and it rolled back,
     * so nothing changed. Carried from the main process rather than inferred
     * from `wasForceReimport`, which only records what this panel ASKED for.
     */
    rolledBack?: boolean;
    wasCapped?: boolean;
    totalAvailable?: number;
    // BACKLOG-2329: true when the completed import was a force re-import, so the
    // result copy reads "Re-imported N messages" rather than "imported N new".
    wasForceReimport?: boolean;
    /** BACKLOG-2743: non-fatal notice (e.g. attachments skipped for disk space). */
    warning?: string;
    /**
     * BACKLOG-2883: the import REFUSED to start for disk space. Nothing was
     * written, so the card must not say "failed" — that is the word for the
     * mid-write crash this refusal exists to prevent.
     */
    refusedForDiskSpace?: boolean;
    /**
     * BACKLOG-2794: the request met an import already running and joined it.
     * Not a success and not a failure — no counts here mean anything.
     */
    coalesced?: boolean;
    /**
     * BACKLOG-4274 P3 (MF3): refused because a background check did not stop.
     * Nothing was imported; the strip shows only the main process's text.
     */
    busy?: boolean;
  } | null>(null);

  // BACKLOG-2748: the cancel has been sent and the import has not stopped yet.
  // The main process honours cancellation at the next batch/attachment
  // boundary, so there is a real gap between the click and the stop — the
  // button says so rather than looking dead.
  //
  // BACKLOG-2776: this lives on the orchestrator queue item, not in component
  // state, because the dashboard's SyncStatusIndicator renders the same import
  // from the same item. Component state left that indicator advancing its
  // percentage while this panel said "Cancelling…" — two surfaces disagreeing
  // about whether the user had been heard. It also survives this panel
  // unmounting, e.g. closing Settings mid-cancel.
  const cancelRequested = messagesItem?.cancelRequested === true;

  // TASK-1952: Import filter state
  // BACKLOG-3892 S3: the lookback is the SHARED "How far back to import texts"
  // value (TextsLookbackSettings, under the source selection). This panel no
  // longer holds its own copy: a local copy is what left the estimate and the
  // window label describing the old window after the shared picker changed.
  const textsLookback = useTextsLookback(userId);
  const lookbackMonths = textsLookback.months;
  const [maxMessages, setMaxMessages] = useState<number | null>(
    DEFAULT_MAX_MESSAGES
  );

  // BACKLOG-2286: Effective (audit-aware) import window for a truthful label.
  // Post-BACKLOG-2276 the real import lower bound is the EARLIER of the lookback
  // preference and the earliest transaction audit-period start, so the label
  // must reflect that rather than always saying "last N months".
  const [effectiveWindow, setEffectiveWindow] = useState<{
    effectiveCutoffISO: string | null;
    source: "audit-period" | "lookback-pref";
    lookbackMonths: number | null;
  } | null>(null);

  // Available message count for pre-import cap warning
  const [availableCount, setAvailableCount] = useState<number | null>(null);
  /**
   * Messages the SELECTION covers, before the cap (BACKLOG-2772).
   *
   * `availableCount` became what the run will actually import once the
   * estimate started applying Cap\u2032. Comparing THAT against the cap can
   * never exceed it, so the cap warning would have gone silent exactly when
   * it matters most.
   */
  const [windowCount, setWindowCount] = useState<number | null>(null);

  /**
   * BACKLOG-2749: the resolved plan's own facts, as main returned them.
   *
   * The dialog states the cap; the cap is a decision the RESOLVER makes, and it
   * is not recoverable from the counts. Under Cap' the admitted set is
   * `protected ∪ (the newest `cap` unprotected messages)`, so with deals in
   * range the admitted count is legitimately larger than the cap — the founder's
   * 50,000 limit admitting 62,823 messages. Any surface that guesses the cap
   * from the counts gets that case wrong, which is the contradiction this item
   * exists to end.
   *
   * `null` until the first estimate lands, and for a response from a main
   * process that predates BACKLOG-2749.
   */
  const [planFacts, setPlanFacts] = useState<MessageImportPlanFacts | null>(null);

  /**
   * BACKLOG-2749: the dialog's recommendation, as the estimate precomputed it.
   *
   * `undefined` = this response carried no recommendation (a main process that
   * predates the precompute), so the dialog falls back to asking after the
   * click. `null` = asked and nothing shorter fits, which is a definitive
   * answer and must NOT produce a spinner.
   *
   * The founder's report was "the Change the time range button takes a sec to
   * load". Holding it here is what lets the dialog render complete on open.
   */
  const [recommendedRange, setRecommendedRange] = useState<
    CapFittingRange | null | undefined
  >(undefined);

  // BACKLOG-2743: Selection-time size estimate. Before this, choosing "All time"
  // showed a message count and nothing about size, so an import whose
  // attachments exceeded the disk looked identical to one that fit.
  const [sizeEstimate, setSizeEstimate] = useState<{
    attachmentBytes: number;
    attachmentCount: number;
    availableDiskBytes: number | null;
    fitsOnDisk: boolean;
    /** BACKLOG-2882: estimate + headroom, from the main-process verdict. */
    requiredDiskBytes: number | null;
    diskHeadroomBytes: number | null;
  } | null>(null);

  /**
   * BACKLOG-2760: What we currently know about the selected window's size.
   *
   * `sizeEstimate === null` used to carry three different meanings at once —
   * "not asked yet", "asked and failed", and "asked, nothing to report" — and
   * every one of them left Import ENABLED. An unknown size therefore permitted
   * the copy, which is the wrong direction for a disk-capacity guard. This makes
   * the state explicit so the unknown cases can refuse.
   *
   * - `pending`     a request for THIS window is in flight (or not yet gated in)
   * - `ready`       a response for THIS window arrived; `sizeEstimate` is its verdict
   * - `unavailable` main could not size this window (`{success:false}`, or the IPC threw)
   */
  /**
   * BACKLOG-3208 — Full Disk Access, as this panel sees it.
   *
   * ## Why this state exists at all
   *
   * Onboarding's `PermissionsStep` gained a "Skip for now" button in
   * BACKLOG-1842 — correctly, and at the founder's direction. But the step's
   * `meta.shouldShow` is `context.permissionsGranted !== true`, and once
   * onboarding completes the step is never queued again. So skipping it was a
   * one-way door: `checkPermissions` had ZERO callers anywhere under
   * `src/components/settings/`, this panel had no permission awareness of any
   * kind, and there was no banner, prompt or setting anywhere else. The user
   * was left with a Messages import panel that looks fully available, does
   * nothing, and explains nothing.
   *
   * ## Why THREE states and not a boolean
   *
   * `unknown` is not a synonym for `denied`, and collapsing them would put a
   * "you have not granted Full Disk Access" notice in front of users who have.
   * The notice renders on `denied` ONLY — i.e. only when the main process
   * actually answered `hasPermission: false`. An IPC that throws, or a
   * response without the field, leaves this `unknown` and the panel renders
   * exactly as it did before this change.
   *
   * - `unknown`  not asked yet, or the check did not answer
   * - `granted`  main reported `hasPermission: true`
   * - `denied`   main reported `hasPermission: false` for a reason that is a
   *              permission refusal (EPERM/EACCES, or anything unrecognised)
   * - `absent`   BACKLOG-3213: main reported `hasPermission: false` because
   *              there is no Messages database on this Mac (ENOENT/ENOTDIR).
   *              The import is refused just as firmly, but Full Disk Access
   *              is not the reason and granting it would change nothing, so
   *              this state must never render an FDA affordance.
   */
  const [fdaStatus, setFdaStatus] = useState<
    "unknown" | "granted" | "denied" | "absent"
  >("unknown");

  /**
   * BACKLOG-3208: true once this panel has seen `denied` in this session.
   *
   * This is what separates "FDA was already on when you opened Settings"
   * (nothing to say — no notice) from "you just granted it while Keepr was
   * running" (a restart is required, and the panel must say so).
   *
   * macOS caches the sandbox/TCC decision per-process at launch: a process
   * that was denied `chat.db` does not gain working access when the toggle is
   * flipped under it. That is the premise the whole BACKLOG-1842 relaunch flow
   * rests on, and it is just as true here. So a `denied -> granted` flip
   * within one session is NOT "you are done", it is "restart to finish".
   */
  const [fdaWasDenied, setFdaWasDenied] = useState(false);

  /** BACKLOG-3208: a user-initiated relaunch is in flight. */
  const [isRestartingForFda, setIsRestartingForFda] = useState(false);

  /**
   * BACKLOG-3210 (part 2): the Full Disk Access explainer is open.
   *
   * The notice's button used to open the macOS Privacy pane directly — a list
   * of apps with no statement of what Keepr wants, why, or what happens to the
   * data. The founder's instruction was to show the explanation the app
   * already has first, and keep the pane one click further in. Same component
   * the dashboard health banner opens, so both dead-ends land in one place.
   */
  const [showFdaExplainer, setShowFdaExplainer] = useState(false);

  /**
   * BACKLOG-3208: the relaunch was asked for and did not happen.
   *
   * `relaunchApp` resolves `{ relaunched: false }` when the main-process
   * handler suppressed it (the `!app.isPackaged && KEEPR_E2E === "1"` gate),
   * and can fail outright. Either way the process is still running, so the
   * button must return to a usable state and say what to do instead of
   * spinning forever on a restart that is never coming.
   */
  const [restartUnavailable, setRestartUnavailable] = useState(false);

  /**
   * BACKLOG-3208: the reason main gave for refusing the size estimate.
   *
   * The `!result.success` branch below used to drop `result.error` on the
   * floor. That mattered more than it looks: `getAvailableMessageCount` checks
   * Full Disk Access FIRST and returns
   * `{ success: false, error: "Full Disk Access permission is required to read
   * iMessages." }`, so a permission failure arrived here as a resolved value
   * and was rendered to the user as "Keepr could not work out how much space
   * this import needs" — a permission problem reported as a disk problem.
   */
  const [estimateFailureReason, setEstimateFailureReason] = useState<
    string | null
  >(null);

  const [estimateStatus, setEstimateStatus] = useState<
    "pending" | "ready" | "unavailable"
  >("pending");

  /**
   * BACKLOG-2760: Monotonic id of the newest estimate request.
   *
   * The IPC cannot be aborted, so a superseded request WILL still resolve; the
   * only defence is to ignore its answer. Captured per effect run and compared
   * on resolution. It is never reset, which is what makes it safe under
   * StrictMode's double-invoked effects (both requests go out, only the newer
   * one is allowed to write).
   */
  const estimateRequestIdRef = useRef(0);

  /**
   * BACKLOG-2760: Whether the two async inputs to the estimate have SETTLED.
   *
   * Both are flipped in a `finally`, not on success: `loadFilterPreferences` and
   * `loadEffectiveWindow` both swallow their errors, and a failed load still
   * means "this is as much as we will ever know", so the estimate must proceed
   * from the component's defaults rather than hang pending forever.
   */
  const [prefsSettled, setPrefsSettled] = useState(false);
  const [windowSettled, setWindowSettled] = useState(false);
  // BACKLOG-3892 S3: the shared lookback is a third async input.
  const estimateInputsReady = prefsSettled && windowSettled && textsLookback.settled;

  // BACKLOG-2743: "Import without attachments" — the escape hatch that makes a
  // refusal actionable. Message text is a small fraction of attachment size, so
  // this always fits when the full import does not.
  const [skipAttachments, setSkipAttachments] = useState(false);

  /**
   * BACKLOG-2749: the ONE pre-import dialog's state.
   *
   * Replaces `capPromptForce` (an inline amber prompt) and the inline red
   * space-refusal block. `reason` decides which decision it is presenting;
   * `isReimport` carries the verb through, and nothing else — under D2' both
   * modes cover the same window, so every NUMBER is identical either way.
   */
  const [dialog, setDialog] = useState<{
    reason: ImportPlanDialogReason;
    isReimport: boolean;
  } | null>(null);

  /**
   * The cap the RUN will enforce.
   *
   * Read off the resolved plan, because the plan is what enforces it. The
   * dropdown (`maxMessages`) is the user's *stated* preference and is the
   * fallback only until the first estimate lands — before which no dialog can
   * open anyway, since the window count it compares against is unknown too.
   */
  const planCap = planFacts ? planFacts.effectiveCap : maxMessages;

  // BACKLOG-2772: compare the WINDOW against the cap, not the already-capped
  // admitted count.
  const capExceeded =
    windowCount !== null && planCap !== null && windowCount > planCap;

  /**
   * BACKLOG-2749: protected audit history rides along with the cap.
   *
   * Two independently-sourced facts compared — the resolver's cap and the
   * estimate's admitted count — not one derived from the other. Under Cap' they
   * are equal exactly when nothing is protected.
   */
  const hasProtectedHistory =
    availableCount !== null && planCap !== null && availableCount > planCap;

  // Force re-import warning confirmation
  const [showForceWarning, setShowForceWarning] = useState(false);

  // Load import status and filter preferences on mount
  useEffect(() => {
    if (!isMacOS || !userId) return;
    loadFilterPreferences();
    loadEffectiveWindow();
  }, [isMacOS, userId]);

  // Fetch available count when filters change (for pre-import cap warning)
  //
  // BACKLOG-2743: also fetches the attachment-size estimate and the disk verdict
  // for the SAME window. `auditPeriodStart` is passed because the real import
  // widens the window to cover transaction audit periods — without it the
  // estimate would describe a narrower import than the one that actually runs.
  //
  // BACKLOG-2760: this effect used to run on MOUNT, against the component's
  // initial `useState(DEFAULT_LOOKBACK_MONTHS)`, before the stored preference had
  // loaded — and then again once it had. Nothing sequenced the two responses.
  // On the founder's machine (707,956 messages, ~61 GB of attachments) the cheap
  // 3-month response resolved LAST and overwrote the correct all-time one, so
  // Settings reported "12,074 messages and about 2.6 GB". 2.6 GB fits in 59 GB,
  // so `fitsOnDisk` was true and BACKLOG-2743's refusal never fired for a copy
  // that could not possibly fit. Traced from the main-process request log, which
  // shows all four requests going out with the RIGHT filters — the bug was never
  // in what was asked, only in which answer was allowed to win.
  //
  // Three changes, each load-bearing:
  //   1. GATE on `estimateInputsReady` — no estimate is requested for a window
  //      the user did not choose, so the stale answer no longer exists to race.
  //      Gating on the preference alone is not enough: a lookback of 3 months
  //      that an audit period widens to 12 would be estimated at 3 months if we
  //      fired between the two loads, which under-states in the same direction.
  //   2. SEQUENCE-GUARD every response, because the IPC cannot be aborted and a
  //      superseded request still resolves.
  //   3. Go PENDING on every run, not just the first. Without that, switching
  //      from a window that fits to one that does not leaves the old "fits"
  //      verdict on screen — and Import clickable — for as long as the new
  //      estimate takes, which on a large library is seconds of open door.
  /**
   * BACKLOG-3208: ask the main process whether Full Disk Access is usable, and
   * record the answer.
   *
   * Uses the EXISTING `check-permissions` IPC (via `systemService`, so this
   * component keeps its `window.api` calls where the rest of the panel already
   * has them: none of this is a new channel). No new main-process code exists
   * for this feature.
   */
  const refreshFdaStatus = useCallback(async () => {
    if (!isMacOS) return;
    const result = await systemService.checkMessagesPermission();
    if (!result.success || result.data?.hasPermission === undefined) {
      // The check did not answer. Leave the status alone rather than inventing
      // a verdict — see the `unknown` note on `fdaStatus`.
      logger.warn(
        "[MacOSMessagesImportSettings] Full Disk Access check did not answer:",
        result.error
      );
      return;
    }
    if (result.data.hasPermission) {
      setFdaStatus("granted");
      return;
    }
    // BACKLOG-3213: main says WHICH failure it saw, and the two need opposite
    // sentences. `MESSAGES_STORE_NOT_FOUND` means `chat.db` is not on this
    // Mac — the import is still refused, but Full Disk Access is not the
    // reason, granting it would change nothing, and no FDA affordance may
    // render.
    //
    // `setFdaWasDenied` is NOT set on this path, deliberately. It exists to
    // fire the "Full Disk Access granted — restart Keepr to finish" notice on
    // a later grant, and an absence was never a denial: a Mac that simply has
    // no messages must not be told to restart to finish something that never
    // started.
    if (result.data.errorCode === "MESSAGES_STORE_NOT_FOUND") {
      logger.warn(
        "[MacOSMessagesImportSettings] No Messages database on this Mac:",
        result.data.reason
      );
      setFdaStatus("absent");
      return;
    }
    // Log the reason main gave (the raw `EPERM: operation not permitted,
    // access '<home>/Library/Messages/chat.db'` from `fs.access`). It is not
    // shown to the user — the notice says the useful thing — but a support
    // log that says only "denied" cannot distinguish this from a missing file.
    logger.warn(
      "[MacOSMessagesImportSettings] Full Disk Access denied:",
      result.data.reason
    );
    setFdaStatus("denied");
    setFdaWasDenied(true);
  }, [isMacOS]);

  useEffect(() => {
    if (!isMacOS) return;
    if (!estimateInputsReady) return;

    const requestId = ++estimateRequestIdRef.current;
    // Nothing known about THIS window yet. Import is refused until it is.
    setEstimateStatus("pending");
    setSizeEstimate(null);
    setAvailableCount(null);
    setWindowCount(null);
    setPlanFacts(null);
    setRecommendedRange(undefined);

    const fetchCount = async () => {
      try {
        // BACKLOG-2772: state the SELECTION only. The audit floor used to be
        // computed here and sent back down, which made this panel one of four
        // places deciding what an import covers; main derives the deal spans
        // itself now, from the same query the export gate reads.
        const result = await window.api.messages.getImportCount(userId, {
          lookbackMonths,
          // BACKLOG-2749: the CAP is part of the selection too.
          //
          // It was omitted while the estimate's only consumers were the window
          // count and the attachment size, neither of which the cap moves. The
          // dialog changed that: it states `plan.effectiveCap`, and
          // `filteredCount` is the admitted count under that cap. Leaving the
          // cap out meant changing the "Maximum messages" dropdown re-rendered
          // the panel but never re-resolved the plan, so the dialog would have
          // quoted the PREVIOUS cap — a stale number in the one sentence this
          // whole item exists to make true.
          maxMessages,
        });
        // A newer window is being estimated; this answer describes a window the
        // user is no longer looking at. Dropping it is the whole fix.
        if (requestId !== estimateRequestIdRef.current) return;

        if (!result.success) {
          // `getAvailableMessageCount` returns `{success:false}` for any internal
          // failure and logs nothing. This branch used to be absent, so a failed
          // estimate silently left whatever was on screen standing.
          //
          // BACKLOG-3208: it also used to DROP `result.error`, and that is the
          // real swallow behind this item — not the bare `catch` below, which
          // only ever sees an IPC-transport throw. The permission failure
          // resolves NORMALLY: `getAvailableMessageCount` checks Full Disk
          // Access before it opens anything and returns
          // `{ success: false, error: "Full Disk Access permission is required
          // to read iMessages." }`. Discarded here, that became the generic
          // "could not work out how much space this import needs" copy below —
          // a permission problem told to the user as a disk problem.
          logger.warn(
            "[MacOSMessagesImportSettings] Import estimate refused by main:",
            result.error
          );
          setEstimateFailureReason(result.error ?? null);
          setEstimateStatus("unavailable");
          // BACKLOG-3213: an ADDED disjunct, never a replacement. Dropping the
          // Full Disk Access term here would take the denial's self-heal with
          // it, and exactly one test in the repo would notice
          // (`fdaRecovery-3208.test.tsx:541`) — so this line is the one to
          // read carefully in review.
          //
          // The absent case needs the same re-ask for the same reason: main
          // and this panel read the permission at different moments, so main
          // can refuse because `chat.db` is missing while this panel still
          // holds an older `granted`. Without this the space copy renders on a
          // Mac with no database, and with "import text only" on, Import is
          // clickable.
          if (
            (result.error ?? "").toLowerCase().includes("full disk access") ||
            (result.error ?? "")
              .toLowerCase()
              .includes(MESSAGES_ABSENT_REASON_FRAGMENT)
          ) {
            // BACKLOG-3208: main and this panel read the permission at
            // different moments, so main can refuse for want of Full Disk
            // Access while this panel still holds an older `granted` or
            // `unknown`. Left alone that is the worst of both: the space copy
            // is suppressed as a permission problem, and no permission notice
            // renders to replace it — a refused import with nothing on screen
            // explaining it, which is the failure BACKLOG-2760 exists to
            // prevent. Re-asking makes the authoritative check catch up, and
            // the notice appears.
            void refreshFdaStatus();
          }
          return;
        }

        // BACKLOG-3208: a later success must not leave the previous refusal's
        // reason standing.
        setEstimateFailureReason(null);
        setAvailableCount(result.filteredCount ?? result.count ?? null);
        setWindowCount(result.windowCount ?? result.count ?? null);
        // BACKLOG-2749: carried, never reconstructed. See `planFacts`.
        setPlanFacts(result.plan ?? null);
        // The recommendation rides the estimate. M19's dependency fix re-runs
        // that estimate whenever the cap or the range changes, so R is
        // re-resolved with them and can never describe a stale selection.
        setRecommendedRange(result.recommendedRange);
        setSizeEstimate(
          result.attachmentBytes !== undefined
            ? {
                attachmentBytes: result.attachmentBytes,
                attachmentCount: result.attachmentCount ?? 0,
                availableDiskBytes: result.availableDiskBytes ?? null,
                // The main process owns this verdict. Recomputing it here from
                // bytes vs available would duplicate the headroom rule and let
                // the shown number drift from the enforced one.
                fitsOnDisk: result.fitsOnDisk !== false,
                requiredDiskBytes: result.requiredDiskBytes ?? null,
                diskHeadroomBytes: result.diskHeadroomBytes ?? null,
              }
            : null
        );
        setEstimateStatus("ready");
      } catch (error) {
        if (requestId !== estimateRequestIdRef.current) return;
        // BACKLOG-3208: this catch was bare (`} catch {`) and threw the error
        // away. It is NOT the Full Disk Access path — a denial resolves as
        // `{success:false}` and is handled above — but a transport-level throw
        // left no trace anywhere, so an import that refused to start had no
        // explanation in the logs either. It gets one now.
        logger.warn(
          "[MacOSMessagesImportSettings] Import estimate request threw:",
          safeErrorMessage(error)
        );
        setEstimateFailureReason(null);
        setEstimateStatus("unavailable");
      }
    };
    fetchCount();
  }, [
    isMacOS,
    estimateInputsReady,
    lookbackMonths,
    // BACKLOG-2749: re-estimate when the cap changes — see the selection above.
    maxMessages,
    effectiveWindow?.effectiveCutoffISO,
    // BACKLOG-3208: the self-heal call above. Stable (`[isMacOS]`), so it does
    // not re-run the estimate.
    refreshFdaStatus,
  ]);

  /**
   * BACKLOG-3208: check on mount, and again whenever the window regains focus.
   *
   * The focus listener IS the "re-check when the user returns" requirement:
   * granting Full Disk Access means leaving Keepr for System Settings, so the
   * moment the user comes back is exactly when the answer may have changed.
   * Same mechanism `LicenseContext` already uses for its own return-to-app
   * refresh, so this is not a new pattern in the renderer.
   */
  useEffect(() => {
    if (!isMacOS) return;
    void refreshFdaStatus();
    const handleFocus = () => {
      void refreshFdaStatus();
    };
    window.addEventListener("focus", handleFocus);
    return () => window.removeEventListener("focus", handleFocus);
  }, [isMacOS, refreshFdaStatus]);

  /**
   * BACKLOG-3208 / BACKLOG-3210 (part 2): `handleOpenFdaSettings` used to live
   * here and is DELETED, not orphaned.
   *
   * Its whole body — `systemService.openFullDiskAccessSettings()` (the
   * trigger-then-open sequence borrowed from `PermissionsStep`, where
   * BACKLOG-2192 established the pre-list trigger has to fire on every open),
   * an error log, then a status re-check — now lives in `FdaHelpSheet`, which
   * this panel renders and hands `refreshFdaStatus` as its `onOpenedSettings`.
   * The behaviour is identical and the pane is still opened from exactly one
   * place; only the surface the user meets first has changed. Leaving the old
   * copy behind would have been a second, silently divergent path to the same
   * pane.
   */

  /**
   * BACKLOG-3208: restart Keepr so a grant made while it was running takes
   * effect. User-initiated only — never automatic, and never from the focus
   * listener. Settings is a place the user is doing something else; an app
   * that quits itself out from under them there would be worse than the bug.
   */
  const handleRestartForFda = useCallback(async () => {
    setIsRestartingForFda(true);
    setRestartUnavailable(false);
    const result = await systemService.relaunchApp();
    // In a packaged build the process exits inside that call and nothing below
    // runs. Reaching here means it did not.
    const suppressed = !result.success || result.data?.relaunched === false;
    if (!result.success) {
      logger.error(
        "[MacOSMessagesImportSettings] Relaunch failed:",
        result.error
      );
    }
    setIsRestartingForFda(false);
    // Only claim the restart did not happen when main actually said so (the
    // E2E/dev suppression gate) or the call failed. A `relaunched: true` that
    // still returns here means the process is on its way out; telling the user
    // it failed while it is quitting would be its own false statement.
    setRestartUnavailable(suppressed);
  }, []);

  // BACKLOG-2286: Load the effective (audit-aware) import window for the label.
  // Read-only; failures leave the label on the plain lookback-preference copy.
  const loadEffectiveWindow = async () => {
    try {
      const result = await window.api.messages.getEffectiveImportWindow(userId);
      if (result.success) {
        setEffectiveWindow({
          effectiveCutoffISO: result.effectiveCutoffISO,
          source: result.source,
          lookbackMonths: result.lookbackMonths,
        });
      }
    } catch (error) {
      logger.error("Failed to load effective import window:", error);
    } finally {
      // BACKLOG-2760: settled, not succeeded. A failed read means the label falls
      // back to the plain lookback copy — that IS the final answer for this input,
      // so the estimate must be allowed to proceed rather than wait forever.
      setWindowSettled(true);
    }
  };

  // TASK-1952: Load filter preferences from user preferences
  const loadFilterPreferences = async () => {
    try {
      const result = await settingsService.getPreferences(userId);
      if (result?.success && result.data) {
        const prefs = result.data as Record<string, unknown>;
        const messageImport = prefs.messageImport as
          | {
              filters?: {
                lookbackMonths?: number | null;
                maxMessages?: number | null;
                skipAttachments?: boolean;
              };
            }
          | undefined;
        if (messageImport?.filters) {
          // BACKLOG-2561: an ABSENT key is "no preference", not "All time".
          // `?? null` showed "All time" in the dropdown while the main process
          // imported the 3-month default — reachable today, because changing only
          // the message cap writes `{ maxMessages: N }` and the preferences
          // deep-merge leaves `lookbackMonths` absent. Only an explicit `null`
          // (what this dropdown writes for "All time") means unbounded.
          // BACKLOG-3892 S3: the lookback itself is read by useTextsLookback.
          // BACKLOG-2749: an ABSENT key is "no preference", not "Unlimited" —
          // the same distinction BACKLOG-2561 drew for the lookback and
          // BACKLOG-2733 drew inside the resolver. `?? null` showed
          // "Unlimited" in this dropdown while the resolver capped the run at
          // 50,000. Only an explicit `null` means Unlimited.
          setMaxMessages(resolveStoredMaxMessages(messageImport.filters));
          // BACKLOG-2743: absent preference means "import attachments" (prior behavior).
          setSkipAttachments(messageImport.filters.skipAttachments === true);
        }
      }
    } catch {
      // Silently handle - use defaults
    } finally {
      // BACKLOG-2760: settled, not succeeded — see loadEffectiveWindow. On a
      // failed read the component's defaults ARE the effective preference, so
      // estimating from them is correct; hanging pending would not be.
      setPrefsSettled(true);
    }
  };

  /**
   * TASK-1952: Save the lookback filter.
   *
   * BACKLOG-2749: it now REPORTS whether the save landed, and reverts the
   * dropdown when it did not.
   *
   * It used to swallow the failure whole (`catch { /* Silently handle *\/ }`),
   * which was survivable while only the `<select>` called it — a user who saw
   * their choice fail to stick would pick it again. The refusal dialog's
   * fitting-window button made it dangerous: that button saves the shorter
   * window and imports in the SAME click, so a failed save left the run
   * fetching the window the guard had just refused, with the panel showing the
   * shorter one. The disk stayed safe (the pre-flight refuses the attachment
   * copy independently) but the user was told one thing and given another,
   * which is this item's own invariant.
   *
   * TWO failure shapes, and only one of them is a throw. `settingsService`
   * catches its own errors and returns `{ success: false }`, so the production
   * failure never reaches a `catch` at all — the old code would have swallowed
   * it even with the `catch` removed. Both are handled here; testing only the
   * throw would leave the reachable one open.
   */
  const handleLookbackChange = (value: string): Promise<boolean> =>
    // BACKLOG-3892 S3: through the shared value, so the shared picker shows what
    // the dialog saved. It saves, reverts on failure, and reports whether the
    // save landed; the effect below refreshes the window label.
    textsLookback.change(value);

  /**
   * BACKLOG-3892 S3: the lookback can now change from OUTSIDE this panel (the
   * shared picker). Whatever changed it, the last result no longer describes
   * the window and the effective-window label must be re-read (BACKLOG-2286:
   * the pref is a floor the audit period can widen past). The first settled
   * value is the stored one, already covered by the mount load.
   */
  const seenLookbackRef = useRef<{ months: number | null } | null>(null);
  useEffect(() => {
    if (!isMacOS || !textsLookback.settled) return;
    if (seenLookbackRef.current === null) {
      seenLookbackRef.current = { months: lookbackMonths };
      return;
    }
    if (seenLookbackRef.current.months === lookbackMonths) return;
    seenLookbackRef.current = { months: lookbackMonths };
    setLastResult(null);
  }, [isMacOS, textsLookback.settled, lookbackMonths]);

  // The effective window is read from the STORE (main), so it can only be
  // re-read once the save has landed — reading on the optimistic value change
  // beats the write and keeps the old label. One read per landed save.
  const seenSaveCountRef = useRef(textsLookback.saveCount);
  useEffect(() => {
    if (seenSaveCountRef.current === textsLookback.saveCount) return;
    seenSaveCountRef.current = textsLookback.saveCount;
    if (!isMacOS) return;
    loadEffectiveWindow();
    // loadEffectiveWindow is a plain per-render function; re-run on the save only.
  }, [isMacOS, textsLookback.saveCount]);

  // TASK-1952: Save max messages filter
  const handleMaxMessagesChange = async (value: string) => {
    const cap = value === "unlimited" ? null : Number(value);
    setMaxMessages(cap);
    setLastResult(null);
    setDialog(null);
    try {
      await settingsService.updatePreferences(userId, {
        messageImport: {
          filters: {
            maxMessages: cap,
          },
        },
      });
    } catch {
      // Silently handle
    }
  };

  // BACKLOG-2743: Persist the "without attachments" choice. The block clears via
  // `spaceBlocked`, which reads this flag directly — no re-estimate is triggered
  // or needed, because skipping attachments changes what gets COPIED, not what
  // the selected window CONTAINS.
  //
  // BACKLOG-2749: reports whether the save landed, and reverts on failure — the
  // milder half of the same swallow. Milder because the consequence is an
  // import that copies attachments the user asked to skip rather than one that
  // covers the wrong window; still a promise the run does not keep.
  const handleSkipAttachmentsChange = async (skip: boolean): Promise<boolean> => {
    const previous = skipAttachments;
    setSkipAttachments(skip);
    setLastResult(null);
    let saved = false;
    try {
      const result = await settingsService.updatePreferences(userId, {
        messageImport: { filters: { skipAttachments: skip } },
      });
      saved = result?.success !== false;
    } catch {
      saved = false;
    }
    if (!saved) setSkipAttachments(previous);
    return saved;
  };

  // BACKLOG-2760: the estimate has produced an answer for the CURRENT window.
  // `ready` with a null `sizeEstimate` is a real answer — main reported no
  // attachment figures for this window, so there is nothing to enforce. That is
  // not the same as not knowing, and it is unreachable in production (the
  // success path always carries the figures); it is kept permissive so a
  // response that says nothing about size cannot deadlock the panel.
  const estimateResolved = estimateStatus === "ready";

  /**
   * BACKLOG-3208: the estimate was refused because Keepr cannot read Messages,
   * not because it could not size the import.
   *
   * `getAvailableMessageCount` checks Full Disk Access before it opens
   * anything, so a denial comes back as a normal `{ success: false, error:
   * "Full Disk Access permission is required to read iMessages." }`. Both
   * signals are used: the panel's own permission check (authoritative, and the
   * thing the notice above is already rendering), and the reason main sent
   * with the refusal (which covers a denial that main sees and the renderer's
   * own check has not caught up with yet — they are separate reads at separate
   * moments).
   *
   * When this is true the disk-space copy is suppressed: the notice above is
   * the explanation, and telling the user Keepr "could not work out how much
   * space this import needs" would be a wrong answer, not a vague one.
   */
  const estimateBlockedByPermission =
    estimateStatus === "unavailable" &&
    // BACKLOG-3213: `absent` joins both halves. The STATE disjunct covers the
    // panel's own resolved answer; the STRING disjunct covers the window
    // between main's refusal and the re-ask above landing, in which
    // `fdaStatus` is still whatever it was. Both are ADDED terms — removing
    // either of the Full Disk Access ones would change the denial's
    // behaviour, which this item must not do.
    (fdaStatus === "denied" ||
      fdaStatus === "absent" ||
      (estimateFailureReason ?? "")
        .toLowerCase()
        .includes("full disk access") ||
      (estimateFailureReason ?? "")
        .toLowerCase()
        .includes(MESSAGES_ABSENT_REASON_FRAGMENT));

  // BACKLOG-2743: True when the attachment copy does NOT fit and the user has
  // not chosen to skip attachments. Import is BLOCKED in this state — there is
  // deliberately no "import anyway" override, because an override is exactly
  // what would let the disk fill and evict the user's Time Machine snapshots.
  //
  // BACKLOG-2760: an UNKNOWN size now blocks too. Previously the block required a
  // resolved-and-negative verdict, so "still loading" and "could not size it"
  // both sailed through — the guard's default answer was yes. A disk-capacity
  // control has to default to no.
  //
  // Still gated on `!skipAttachments`: the verdict concerns the ATTACHMENT copy,
  // and message text is a small fraction of it. Text-only always fits, so an
  // unknown attachment size must not strand the user with no way through —
  // that escape hatch is the reason the refusal is actionable at all.
  //
  // BACKLOG-2749 SPLIT this into its two halves, because they now behave
  // differently and only one of them was ever about the button.
  //
  //   - The size is UNKNOWN (pending / unavailable). Nothing can be offered,
  //     because nothing is known: the button stays disabled and the inline
  //     notice says which of the two unknowns it is. Unchanged.
  //   - The size is KNOWN and does not fit. There IS something to offer — a
  //     shorter window that does fit, or text-only — and the founder's decision
  //     (`2259031c`) is that the refusal computes that way out and presents it.
  //     So this half moved into the dialog: the button is enabled and the click
  //     opens the refusal.
  //
  // The guarantee is unchanged: there is still no path from this state to a
  // started import. The dialog offers a narrower window, text-only, or Cancel,
  // and every one of them re-verifies fit at the pre-flight.
  const spaceUnknown = !skipAttachments && !estimateResolved;
  const spaceRefused =
    !skipAttachments &&
    estimateResolved &&
    sizeEstimate !== null &&
    !sizeEstimate.fitsOnDisk;
  const spaceBlocked = spaceUnknown;

  // BACKLOG-2760: why Import is refused, for the button tooltip. Three distinct
  // reasons now share one disabled state, and "not enough space" would be a lie
  // for the two where the space is simply unknown.
  // BACKLOG-2749: the third reason ("not enough free disk space") is gone from
  // here because that state no longer disables the button — it opens the
  // refusal dialog, which says considerably more than a tooltip could.
  //
  // BACKLOG-3208 (SR review of PR #2578): these two branches stay exactly as
  // they are. They are right for the states they describe — a space question
  // whose answer is not in yet, and one that could not be answered. The
  // permission case is NOT one of them, and is layered on in
  // `importBlockedReason` below rather than smuggled in here.
  const spaceBlockedReason =
    estimateStatus === "pending"
      ? "Still checking how much space this import needs"
      : "Keepr could not work out how much space this import needs";

  /**
   * BACKLOG-3208 (SR review of PR #2578): why the import is refused, when the
   * reason is not about space at all.
   *
   * `spaceBlocked` above keys on the SIZE of the attachment copy, so it is
   * false whenever `skipAttachments` is on — and Import and Force Re-import
   * stayed clickable with Full Disk Access denied, running an import that
   * could not read one message. The tooltip had the mirror-image gap: its two
   * branches both talk about space, so a permission refusal was explained, in
   * the one place a user reads only after trying to click, as Keepr not
   * working out how much space the import needs.
   *
   * Both come from ONE term, and that term is derived from the permission
   * state this component already keeps — no second source of truth:
   *   - `fdaStatus === "denied"` is the panel's own authoritative answer, and
   *     it holds from the moment the check returns, before any estimate has
   *     resolved.
   *   - `estimateBlockedByPermission` additionally covers main refusing for
   *     permission in the window before the panel's own check has caught up.
   */
  const permissionBlocked =
    fdaStatus === "denied" ||
    // BACKLOG-3213: an absent database refuses the import just as firmly as a
    // denial. THIS IS THE LINE THAT KEEPS THE GATE CLOSED. Printing the
    // honest sentence and leaving the gate open is a separate change from
    // printing it at all, and only one of the two is obvious: with "import
    // text only" on, `spaceBlocked` is false, so nothing else holds Import
    // and Force Re-import shut on a Mac with no database.
    fdaStatus === "absent" ||
    estimateBlockedByPermission;

  /** Every reason Import and Force Re-import are refused, space and otherwise. */
  const importBlocked = spaceBlocked || permissionBlocked;

  /**
   * The permission case FIRST: when Keepr cannot read Messages at all, what the
   * import would have cost in disk space is not the thing to say.
   */
  // BACKLOG-3213: the ABSENT branch comes FIRST, and the order is load-bearing.
  // `permissionBlocked` now includes `absent`, so testing it first would put
  // the Full Disk Access sentence in the tooltip of a Mac whose problem is not
  // Full Disk Access — the exact lie this item removes, surviving in the one
  // place a user reads only after trying to click.
  //
  // The tooltip is no longer the only thing standing between this state and a
  // blank screen — the visible notice below is — but it must not lie either.
  // Force Re-import never shows this string at all (it carries a static
  // title), which is why a tooltip alone was never enough.
  const importBlockedReason =
    fdaStatus === "absent"
      ? "Keepr couldn't find a Messages database on this Mac"
      : permissionBlocked
        ? "Keepr needs Full Disk Access to read your messages"
        : spaceBlockedReason;

  // BACKLOG-2286: Format the effective-window cutoff as a local calendar day
  // (e.g. "Jan 1, 2026"). parseLocalCalendarDay uses only the calendar-day
  // portion so the shown date matches the audit boundary with no UTC off-by-one.
  const formatEffectiveCutoff = (iso: string): string => {
    const d = parseLocalCalendarDay(iso);
    if (!d) return "";
    return d.toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  };

  // BACKLOG-2286: True when the audit period drives the import window (reaches
  // back further than the lookback preference).
  const isAuditDriven =
    effectiveWindow?.source === "audit-period" &&
    !!effectiveWindow.effectiveCutoffISO;

  // TASK-2150: Track overrideCap state for preference restoration after orchestrator completes
  const pendingCapRestoreRef = useRef<number | null>(null);

  // BACKLOG-2329: remember whether the in-flight import is a force re-import so
  // the completion copy can distinguish "Re-imported N" from "imported N new".
  const lastForceReimportRef = useRef(false);

  /**
   * BACKLOG-2749: what the RUNNING import was told it would cover.
   *
   * Captured at the moment the run is requested, so the completion surface
   * reports the arithmetic the user consented to rather than re-deriving it
   * from whatever the panel knows afterwards. Every control is disabled for the
   * duration of the run, and these figures describe the source library plus the
   * resolved plan — neither of which the import changes.
   *
   * The ONE way it can be wrong is a run whose window is not the window the
   * estimate described, and there is exactly one such path: the refusal
   * dialog's fitting-window button, which changes the lookback and imports in
   * the same click. That path passes `windowChanged` and this ref is left null,
   * so the panel says nothing rather than something false. See `handleImport`.
   *
   * This exists because the completion surface got the arithmetic wrong. The
   * orchestrator computed `window - imported-this-run`, which counted the
   * founder's 14,042 already-present messages as EXCLUDED and told him 659,619
   * messages had been left out when the true figure was 645,576 (`a14b3a82`).
   * A delta import does not re-download what it already has, so what a run
   * FETCHES and what the store COVERS are different numbers, and only the
   * second one belongs in a sentence about exclusion.
   *
   * BACKLOG-2794 fixed that subtraction at the producer — the import result now
   * carries `coveredCount` and the orchestrator subtracts it — so the two
   * surfaces no longer disagree. This ref stays because it answers a different
   * question: what the run was CONSENTED to, captured before it started, which
   * is what this panel promises and what no post-hoc re-derivation can recover
   * once the window has moved.
   */
  const runCoverageRef = useRef<{
    windowCount: number;
    admittedCount: number;
    cap: number | null;
    /** The user chose "import everything", so the cap excluded nothing. */
    capOverridden: boolean;
  } | null>(null);

  /**
   * BACKLOG-2749: the completed run's coverage, for the result card.
   *
   * Separate from `lastResult` because it is a fact about the PLAN, not about
   * the outcome, and it must survive `lastResult` being rebuilt.
   */
  /**
   * BACKLOG-2749 (founder live QA): the completion strip has been dismissed.
   *
   * It used to linger with no way to close it. Dismissing hides THIS run's
   * message and nothing else — no preference, no cap, no queue state — and it
   * is reset whenever a new result arrives, so the next run reports normally.
   */
  const [resultDismissed, setResultDismissed] = useState(false);

  /**
   * BACKLOG-2749: the completed run's coverage, for the result strip.
   *
   * Separate from `lastResult` because it is a fact about the PLAN, not about
   * the outcome, and it must survive `lastResult` being rebuilt.
   */
  const [lastCoverage, setLastCoverage] = useState<{
    windowCount: number;
    admittedCount: number;
  } | null>(null);

  // Watch orchestrator queue for messages completion to restore cap preference
  useEffect(() => {
    if (pendingCapRestoreRef.current !== null && messagesItem?.status !== 'running' && messagesItem?.status !== 'pending') {
      // Messages sync completed or errored -- restore the cap preference
      const previousMax = pendingCapRestoreRef.current;
      pendingCapRestoreRef.current = null;
      setMaxMessages(previousMax);
      settingsService.updatePreferences(userId, {
        messageImport: { filters: { maxMessages: previousMax } },
      }).catch(() => { /* Silently handle */ });
    }
  }, [messagesItem?.status, userId]);

  const handleImport = useCallback(
    async (
      forceReimport = false,
      overrideCap = false,
      /**
       * BACKLOG-2749: this run uses a DIFFERENT window from the one the panel's
       * estimate describes, so there is no coverage it can honestly promise.
       *
       * Exactly one path sets it: the refusal dialog's fitting-window button,
       * which moves the lookback and imports in the same click. `windowCount` /
       * `availableCount` still hold the figures for the window the user just
       * declined, so reporting "covers 62,824 of 708,400" after a 12-month run
       * would put a false statement on the completion surface — the single
       * thing this item exists to stop. The panel could instead wait for the
       * new estimate, but that is a race against an IPC for a sentence it can
       * simply decline to say.
       */
      windowChanged = false
    ) => {
      if (!userId || isImporting) return;

      // BACKLOG-2329: record the path so the completion copy matches it.
      lastForceReimportRef.current = forceReimport;

      // BACKLOG-2749: record what this run was told it would cover, so the
      // completion surface can state the coverage arithmetic rather than the
      // fetch-volume one. See `runCoverageRef`.
      runCoverageRef.current =
        !windowChanged && windowCount !== null && availableCount !== null
          ? {
              windowCount,
              admittedCount: availableCount,
              cap: planCap,
              capOverridden: overrideCap,
            }
          : null;
      setLastCoverage(null);
      setResultDismissed(false);

      // Temporarily remove cap for this import if overriding
      if (overrideCap) {
        pendingCapRestoreRef.current = maxMessages;
        setMaxMessages(null);
        try {
          await settingsService.updatePreferences(userId, {
            messageImport: { filters: { maxMessages: null } },
          });
        } catch {
          // Continue with override anyway
        }
      }

      setLastResult(null);

      // TASK-2150: Route through orchestrator instead of direct IPC
      requestSync(['messages'], userId, { forceReimport: forceReimport || undefined });
    },
    [userId, isImporting, maxMessages, requestSync, windowCount, availableCount, planCap]
  );

  // ---------------------------------------------------------------------------
  // BACKLOG-2749: the one gate every Import / Re-import click passes through.
  // ---------------------------------------------------------------------------

  /**
   * The dropdown's own windows, largest first.
   *
   * Deliberately the SAME list the "Import messages from" select offers: the
   * refusal must not invent a window the user cannot then see selected, and
   * clicking the offered button really does move that dropdown.
   */
  const LOOKBACK_PRESETS = [24, 18, 12, 9, 6, 3] as const;

  /**
   * BACKLOG-2749: a dialog action could not be carried out.
   *
   * Both of the dialog's window-changing buttons SAVE a preference and then
   * import. If the save does not land, the run must not start — and the user
   * must be told, in the dialog they are looking at, rather than watching a
   * button do nothing.
   */
  const [dialogActionError, setDialogActionError] = useState<string | null>(null);

  /**
   * BACKLOG-2749: a dialog action is mid-flight.
   *
   * The two window-changing buttons became ASYNCHRONOUS when they started
   * waiting for their preference write to land, which leaves the dialog on
   * screen with live buttons for the duration of the await.
   *
   * LOAD-BEARING, and the two paths differ — measure each, do not generalise
   * from one (I did, and was wrong):
   *
   *   - `onTextOnly` — the guard is what prevents the double-fire. It writes
   *     `skipAttachments`, which touches neither the lookback nor the counts,
   *     so the dialog stays mounted throughout. With the guard removed, two
   *     synchronous clicks request TWO imports. Pinned by
   *     `onePlanDialog-2749`'s "a second click cannot request a second import".
   *
   *   - `onChooseWindow` — incidentally protected as well, so no test can pin
   *     the guard there: `handleLookbackChange` moves the lookback, the
   *     estimate effect resets the counts to null, and the dialog's render
   *     guard unmounts it before a second click lands. That protection belongs
   *     to an unrelated effect's reset order, not to this code, so the guard
   *     covers this path too rather than relying on it.
   *
   * A ref rather than state: it gates an event handler and must take effect on
   * the very next click rather than after a render.
   */
  const dialogActionBusyRef = useRef(false);
  /** Set immediately below `closeDialog`, which is declared after this hook. */
  const closeDialogRef = useRef<() => void>(() => {});

  /**
   * Run a dialog action that must PERSIST something before it imports.
   *
   * One place for the rule, because both buttons keep it: save, and start the
   * run only if the save landed; otherwise say so and leave the dialog open.
   */
  const runDialogAction = useCallback(
    async (save: () => Promise<boolean>, failure: string, run: () => void) => {
      if (dialogActionBusyRef.current) return;
      dialogActionBusyRef.current = true;
      try {
        if (!(await save())) {
          setDialogActionError(failure);
          return;
        }
        closeDialogRef.current();
        run();
      } finally {
        dialogActionBusyRef.current = false;
      }
    },
    []
  );

  const [fittingWindow, setFittingWindow] =
    useState<FittingWindowCandidate | null>(null);
  const [fittingWindowStatus, setFittingWindowStatus] =
    useState<FittingWindowStatus>("searching");
  /** Monotonic id of the newest fitting-window search; older ones may not write. */
  const fittingSearchIdRef = useRef(0);

  /**
   * The founder's [R]: the largest preset range that fits UNDER THE CAP.
   *
   * Same shape as the space refusal's fitting window and deliberately so —
   * one machinery, two predicates. That one fits the DISK (`fitsOnDisk`, main's
   * verdict) and this one fits the CAP (`windowCount <= cap`, main's count for
   * that range's own resolved plan). Neither scales one range's figure into
   * another's; both ASK.
   */
  const [capFittingRange, setCapFittingRange] = useState<CapFittingRange | null>(
    null
  );
  /** Only true on the cold-open fallback path — never when R was precomputed. */
  const [capRangeSearching, setCapRangeSearching] = useState(false);

  /**
   * BACKLOG-2749 / founder decision `2259031c`: compute the way out.
   *
   * Asks main for a real estimate of each candidate window, LARGEST FIRST, and
   * stops at the first one that fits. Every byte figure and every fit verdict
   * is main's, resolved through the same plan the run would use — the renderer
   * only SELECTS among answers, it does not scale or interpolate one window's
   * figure into another's.
   *
   * Run on the refusal path only, from the click that opens the dialog rather
   * than from an effect. The happy path pays nothing, and doing it in the
   * action sidesteps StrictMode's double-invoked effects entirely.
   *
   * "Nothing fits" is an ANSWER, not a failure: when deal audit periods force
   * the window open, every candidate comes back the same size and no button
   * appears. That is the founder's hiding rule, and it falls out of this loop
   * rather than needing its own condition.
   */
  const findFittingWindow = useCallback(
    async (searchId: number) => {
      const candidates = LOOKBACK_PRESETS.filter(
        (months) => lookbackMonths === null || months < lookbackMonths
      );

      for (const months of candidates) {
        try {
          const result = await window.api.messages.getImportCount(userId, {
            lookbackMonths: months,
          });
          if (searchId !== fittingSearchIdRef.current) return;
          if (
            result.success &&
            result.fitsOnDisk !== false &&
            result.attachmentBytes !== undefined
          ) {
            setFittingWindow({
              lookbackMonths: months,
              attachmentBytes: result.attachmentBytes,
            });
            setFittingWindowStatus("found");
            return;
          }
        } catch (error) {
          // A candidate we cannot size is a candidate we cannot offer. Try the
          // next, shorter one — never assume it fits.
          logger.error(
            "[MacOSMessagesImportSettings] Fitting-window estimate failed:",
            error
          );
          if (searchId !== fittingSearchIdRef.current) return;
        }
      }

      if (searchId !== fittingSearchIdRef.current) return;
      setFittingWindowStatus("none");
    },
    [userId, lookbackMonths]
  );

  /**
   * Find the largest preset range whose message count fits under the cap.
   *
   * Largest-first with an early return, so the common case costs one estimate.
   * Each candidate's count is main's — resolved through the same plan the run
   * would use — and the renderer only selects among the answers. Computing R
   * here from the current range's count would be arithmetic on a distribution
   * nobody measured: messages are not spread evenly across months, and the
   * founder's recommendation has to be a range that actually fits.
   *
   * No candidate fitting is an ANSWER: the recommendation and its button both
   * disappear, and "Import all M messages" remains.
   */
  const findCapFittingRange = useCallback(
    async (searchId: number, cap: number) => {
      const candidates = LOOKBACK_PRESETS.filter(
        (months) => lookbackMonths === null || months < lookbackMonths
      );
      for (const months of candidates) {
        try {
          const result = await window.api.messages.getImportCount(userId, {
            lookbackMonths: months,
          });
          if (searchId !== fittingSearchIdRef.current) return;
          const count = result.windowCount ?? result.count;
          if (result.success && count !== undefined && count <= cap) {
            setCapFittingRange({ lookbackMonths: months, windowCount: count });
            setCapRangeSearching(false);
            return;
          }
        } catch (error) {
          logger.error(
            "[MacOSMessagesImportSettings] Cap-fitting range estimate failed:",
            error
          );
          if (searchId !== fittingSearchIdRef.current) return;
        }
      }
      if (searchId !== fittingSearchIdRef.current) return;
      setCapRangeSearching(false);
    },
    [userId, lookbackMonths]
  );

  /**
   * Decide which surface a click on Import / Force Re-import reaches.
   *
   * ORDER IS LOAD-BEARING. The space refusal outranks the cap choice: an import
   * that cannot fit on the disk must not be offered a choice between two sizes
   * of import that both fail, and "Import all N messages" is the larger of the
   * two.
   */
  const beginImport = useCallback(
    (forceReimport: boolean) => {
      setDialogActionError(null);
      if (spaceRefused) {
        const searchId = ++fittingSearchIdRef.current;
        setFittingWindow(null);
        setFittingWindowStatus("searching");
        setDialog({ reason: "space", isReimport: forceReimport });
        void findFittingWindow(searchId);
        return;
      }
      if (capExceeded) {
        const searchId = ++fittingSearchIdRef.current;
        if (recommendedRange !== undefined) {
          // Precomputed with the estimate: the dialog opens COMPLETE. No await,
          // no spinner, no button that appears a beat later — which is exactly
          // what the founder reported.
          setCapFittingRange(recommendedRange);
          setCapRangeSearching(false);
          setDialog({ reason: "cap", isReimport: forceReimport });
          return;
        }
        // Fallback for a genuinely cold open — a response that carried no
        // recommendation at all. Same ask, just late, and it says so.
        setCapFittingRange(null);
        setCapRangeSearching(true);
        setDialog({ reason: "cap", isReimport: forceReimport });
        if (planCap !== null) void findCapFittingRange(searchId, planCap);
        return;
      }
      handleImport(forceReimport);
    },
    [
      spaceRefused,
      capExceeded,
      planCap,
      recommendedRange,
      findFittingWindow,
      findCapFittingRange,
      handleImport,
    ]
  );

  /** Close the dialog and abandon any fitting-window search still running. */
  const closeDialog = useCallback(() => {
    fittingSearchIdRef.current += 1;
    setDialogActionError(null);
    setCapFittingRange(null);
    setCapRangeSearching(false);
    setDialog(null);
  }, []);
  // `runDialogAction` is declared above `closeDialog` and needs to call it.
  closeDialogRef.current = closeDialog;

  // Watch orchestrator queue for messages completion to update result/status
  useEffect(() => {
    // BACKLOG-2794: the leg joined an import already in flight, so this run has
    // no outcome of its own. Reported as its own line rather than through the
    // success branch, which would say "Successfully imported 0 new messages"
    // about a run that never started — and WITHOUT `lastCoverage`, because the
    // coverage this panel captured describes a run that did not happen. The
    // import the user asked for IS running; whoever owns it reports it.
    if (messagesItem?.status === 'complete' && messagesItem.coalesced) {
      setResultDismissed(false);
      setLastCoverage(null);
      setLastResult({ success: true, messagesImported: 0, coalesced: true });
      return;
    }
    // BACKLOG-4274 P3 (MF3): the click waited for a background check that did not
    // stop, and nothing was imported. Same shape as the coalesced case above: its
    // own line, ahead of the success branch, and no coverage.
    if (messagesItem?.status === 'complete' && messagesItem.busy) {
      setResultDismissed(false);
      setLastCoverage(null);
      setLastResult({ success: true, messagesImported: 0, busy: true, warning: messagesItem.warning });
      return;
    }
    // BACKLOG-2794: cancelled while still queued — the leg never ran, so there
    // is nothing to report but the cancel itself. It reuses the 2748 cancelled
    // copy with a zero count, which already reads correctly for this case
    // ("Import cancelled." with no count clause).
    if (messagesItem?.status === 'skipped') {
      setResultDismissed(false);
      setLastCoverage(null);
      setLastResult({ success: true, messagesImported: 0, cancelled: true });
      return;
    }
    if (messagesItem?.status === 'complete') {
      loadEffectiveWindow();
      // BACKLOG-2329: report the ACTUAL imported count carried by the queue item
      // (previously hard-coded to 0). Fall back to 0 only when the count is
      // genuinely absent (e.g. sync skipped for a non-macos-native source).
      const messagesImported = messagesItem.importedCount ?? 0;
      const wasForceReimport = lastForceReimportRef.current;

      // BACKLOG-2749: state the COVERAGE this run was consented to.
      //
      // Only when the limit genuinely left something out: a run whose window
      // fits under the cap excluded nothing, and an "import everything" run
      // cleared the cap for itself so it excluded nothing either. Saying "0
      // outside your limit" in those cases would be noise about a limit that
      // did not act.
      const coverage = runCoverageRef.current;
      // A new run reports fresh; a previous dismissal must not swallow it.
      setResultDismissed(false);
      setLastCoverage(
        coverage && !coverage.capOverridden &&
          coverage.windowCount > coverage.admittedCount
          ? {
              windowCount: coverage.windowCount,
              admittedCount: coverage.admittedCount,
            }
          : null
      );

      setLastResult({
        success: true,
        messagesImported,
        // BACKLOG-2748: a cancelled run completes rather than errors, so it
        // arrives here — and must be reported as a cancel with the partial
        // count it really kept, not as "Successfully imported N new messages".
        cancelled: messagesItem.cancelled || undefined,
        // BACKLOG-2775: distinguishes "you stopped it and kept N" from "you
        // stopped it and nothing changed".
        rolledBack: messagesItem.rolledBack || undefined,
        wasForceReimport,
        // BACKLOG-2749: `wasCapped` used to be "the orchestrator sent SOME
        // warning", which conflated the cap warning with the disk-space one.
        // It is a fact about the plan, and the plan is what recorded it.
        wasCapped:
          (coverage && !coverage.capOverridden &&
            coverage.windowCount > coverage.admittedCount) || undefined,
        // BACKLOG-2743: surface the warning text itself. The pre-flight
        // free-space refusal arrives on this channel, and discarding it would
        // report unqualified success while attachments were silently skipped.
        //
        // BACKLOG-2749: minus the cap clause. See `stripStaleCapClause`.
        warning: stripStaleCapClause(messagesItem.warning),
      });
    } else if (messagesItem?.status === 'error') {
      setResultDismissed(false);
      setLastResult({
        success: false,
        messagesImported: 0,
        error: safeErrorMessage(messagesItem.error, 'Import failed'),
        // BACKLOG-2883: typed by the orchestrator from the main process's
        // `refusedForDiskSpace.phase` — never inferred from the message.
        refusedForDiskSpace: messagesItem.errorKind === 'disk_space_refused' || undefined,
      });
    }
  }, [messagesItem?.status, messagesItem?.error, messagesItem?.errorKind, messagesItem?.warning, messagesItem?.importedCount, messagesItem?.cancelled, messagesItem?.rolledBack, messagesItem?.coalesced, messagesItem?.busy]);

  // BACKLOG-2748: the "Cancelling..." state is cleared when the run leaves
  // 'running' — otherwise the NEXT import would render its Cancel button
  // already disabled and mid-cancel. BACKLOG-2776 moved that clearing to the
  // orchestrator, which owns the flag and drops it on the same transition that
  // marks the item complete or errored.

  /**
   * BACKLOG-2748: stop the running import.
   *
   * Sends the main-process cancel (which aborts the import between message
   * batches and between attachment copies) and does NOT call
   * `syncOrchestrator.cancel()`, which would empty the queue and abandon the
   * in-flight import, leaving the main process importing while the UI claimed to
   * be idle. Letting the import return normally is what produces the honest
   * result — a partial count for a delta import, "nothing changed" for a rolled
   * back force re-import (BACKLOG-2775).
   *
   * BACKLOG-2776: the IPC goes first and the acknowledgement second, both in
   * this tick. `cancelImport()` is a fire-and-forget `send` that returns
   * immediately — there is no round trip to wait for — so ordering it first
   * costs nothing and means the UI can never show "Cancelling…" for a cancel
   * that was never dispatched.
   */
  /*
   * BACKLOG-2794: which press this is — a running import to stop, or a queued
   * one to drop — is read from LIVE orchestrator state, not from `messagesItem`.
   *
   * `messagesItem` comes from a subscription and is one render behind. The
   * pending→running flip happens inside the orchestrator's loop with no await
   * between the two states, so a press landing on that boundary would be
   * classified from a status that is already false: the panel would decide
   * "pending, no IPC needed" for an import that had just started, and the
   * button would do nothing — the precise failure this item exists to end.
   *
   * The IPC is sent ONLY for a running import. `requestCancellation()` arms a
   * cancel for the next run to start when nothing is importing (BACKLOG-2776),
   * so sending it on a pending press would leave a live cancel behind for an
   * unrelated import seconds later.
   */
  const handleCancelImport = useCallback(() => {
    if (getQueueItem('messages')?.status === 'pending') {
      markCancelRequested('messages');
      return;
    }
    try {
      window.api.messages.cancelImport();
    } catch (err) {
      logger.error("[MacOSMessagesImportSettings] Cancel import failed:", err);
      return;
    }
    markCancelRequested('messages');
  }, [getQueueItem, markCancelRequested]);


  // Only render on macOS
  if (!isMacOS) {
    return null;
  }

  return (
    /* BACKLOG-3156 stage E: THE OUTER PANEL CARD IS GONE.
       ────────────────────────────────────────────────────────────────────
       It wrapped the whole panel, so the `Import Preferences` eyebrow and the
       filters card both rendered inside it — a card inside a card, and an
       eyebrow that on Emails sits on its own card's top line. Now each block is
       its own card and nothing wraps them.

       The testid and `aria-disabled` stay on the root, which is why the root
       survives as a plain stack: every existing query and the BACKLOG-2335
       disabled semantics must reach the whole panel, not one block of it. */
    <div
      className="space-y-4"
      aria-disabled={!enabled}
      data-testid="macos-messages-import"
    >
      {/* BACKLOG-3156 stage E: THE PANEL IDENTITY HEADER IS GONE — the icon and
          `<h4>macOS Messages</h4>` that used to open this panel.
          ────────────────────────────────────────────────────────────────────
          Emails and Contacts have no such header, so carrying one here was the
          divergence the shared shape forbids; and on macOS it printed
          `macOS Messages` a few lines below the radio option of that exact name
          in the Sources card above, which is the same doubling as
          `Import Preferences` over `Import Filters`.

          Nothing was load-bearing in it. Its only state was the `enabled`
          colouring, and that fact reaches the reader twice over and louder: the
          `macos-import-disabled-note` says WHY the panel is inactive in a
          sentence, and every control below is muted to `opacity-60`.

          `settingsBlockShape-3156` asserts that no screen carries a heading
          outside its cards other than its own section `<h3>`, so neither panel
          can grow one back. */}
      <div>

      {/* BACKLOG-2335: Explain why the panel is inactive when another message
          source is active, so the disabled controls don't read as a bug. */}
      {!enabled && (
        <div
          data-testid="macos-import-disabled-note"
          className="mb-3 p-2 rounded text-xs bg-amber-50 text-amber-700 border border-amber-200"
        >
          {disabledReason ??
            "macOS Messages is not your active message source — switch to macOS above to import from Messages."}
        </div>
      )}

      {/* BACKLOG-3208 — THE WAY BACK TO FULL DISK ACCESS.
          ────────────────────────────────────────────────────────────────────
          Skipping the onboarding Full Disk Access step used to be a one-way
          door: `PermissionsStep` is the only surface in the app that has ever
          mentioned FDA, and its `shouldShow` retires it for good once
          onboarding completes. Nothing else asked, offered or even noticed —
          `checkPermissions` had no caller under `src/components/settings/` at
          all. This panel is where that gap is felt, because it is the panel
          that owns the feature FDA gates, and it stayed fully clickable while
          being incapable of reading one message.

          Rendered only while this panel is the ACTIVE message source: when it
          is not, the note directly above already says the panel is inactive,
          and a second, different reason for the same inactive panel is noise.

          No <h1>-<h6> in here on purpose — `settingsBlockShape-3156` reds on
          any heading a block does not declare, and this notice declares none. */}
      {enabled && fdaStatus === "denied" && (
        <div
          data-testid="macos-fda-denied-notice"
          className="mb-3 p-3 rounded text-xs bg-amber-50 text-amber-800 border border-amber-200"
        >
          <p className="font-medium mb-1">
            Keepr does not have Full Disk Access
          </p>
          <p className="mb-2">
            macOS keeps your Messages history behind Full Disk Access. Until you
            grant it, Keepr cannot read any messages and an import here will not
            bring anything in.
          </p>
          {/* BACKLOG-3210 (part 2): "Show me how" opens the explainer.
              `handleOpenFdaSettings` is not gone — it is now the explainer's
              primary action, so the pane still opens through the same
              trigger-then-open path and this panel still re-checks its status
              when the user comes back. */}
          <button
            type="button"
            onClick={() => setShowFdaExplainer(true)}
            data-testid="macos-fda-open-settings"
            className="px-3 py-1.5 bg-primary text-white rounded text-xs font-medium hover:bg-primary-dark"
          >
            Show me how
          </button>
          <p className="mt-2">
            Switch Keepr on under Privacy &amp; Security &rarr; Full Disk Access,
            then come back here — Keepr checks again on its own.
          </p>
          {showFdaExplainer && (
            <FdaHelpSheet
              onClose={() => setShowFdaExplainer(false)}
              onOpenedSettings={refreshFdaStatus}
              // BACKLOG-3210 (part 2): the explainer closes itself on the
              // grant; this is what takes the notice around it down at the
              // same moment rather than on the next window focus.
              onPermissionGranted={refreshFdaStatus}
            />
          )}
        </div>
      )}

      {/* BACKLOG-3213: there is no Messages database on this Mac.
          ────────────────────────────────────────────────────────────────────
          A VISIBLE notice, not a tooltip. The import is refused in this state,
          and `importBlockedReason` has exactly one render site — a `title=`
          attribute on the Import button — so with the Full Disk Access notice
          correctly withheld and the disk-space copy correctly suppressed, this
          state would otherwise be two disabled buttons and no sentence on
          screen. Force Re-import does not even carry that tooltip; its title
          is static. A refused import with nothing on screen explaining it is
          the failure BACKLOG-2760 exists to prevent, and replacing a wrong
          message with no message is not a fix.

          NO "Show me how", NO `FdaHelpSheet`, NO System Settings link — and
          no `action` on the banner row this state raises either. Full Disk
          Access is not the problem here; the explainer would report a
          permission as "not detected" when granting it changes nothing, which
          is the BACKLOG-2392 defect pointing the other way.

          The copy names the missing DATABASE, never "no history". ENOENT
          proves the file is not there and says nothing about whether Messages
          was ever used — and an EMPTY `chat.db` is a different state entirely
          (it passes `fs.access`, reports granted, and is out of scope here).

          Same amber container as the denial notice above, so it reads as the
          same class of notice. No <h1>-<h6> in here on purpose —
          `settingsBlockShape-3156` reds on any heading a block does not
          declare, and this notice declares none. */}
      {enabled && fdaStatus === "absent" && (
        <div
          data-testid="macos-messages-absent-notice"
          className="mb-3 p-3 rounded text-xs bg-amber-50 text-amber-800 border border-amber-200"
        >
          <p className="font-medium mb-1">
            Keepr couldn&apos;t find a Messages database on this Mac
          </p>
          <p>There is nothing here for Keepr to import.</p>
        </div>
      )}

      {/* BACKLOG-3208: granted, but not yet usable.
          macOS decides an app's Full Disk Access when the process starts and
          does not revisit it, so flipping the toggle under a running Keepr
          leaves this process still unable to read `chat.db`. BACKLOG-1842
          established this in onboarding and relaunches there; the same fact
          applies here, so the panel says so and offers the restart rather than
          reporting success the import cannot deliver.

          The restart is USER-INITIATED only, never triggered by the focus
          re-check. Settings is somewhere the user is in the middle of
          something else; an app that quit itself out from under them there
          would be a worse bug than the one this fixes. */}
      {enabled && fdaStatus === "granted" && fdaWasDenied && (
        <div
          data-testid="macos-fda-restart-notice"
          className="mb-3 p-3 rounded text-xs bg-blue-50 text-blue-800 border border-blue-200"
        >
          <p className="font-medium mb-1">
            Full Disk Access granted — restart Keepr to finish
          </p>
          <p className="mb-2">
            macOS only grants an app the access it had when it started, so Keepr
            needs to restart before it can read your messages. Nothing is lost.
          </p>
          <button
            type="button"
            onClick={handleRestartForFda}
            disabled={isRestartingForFda}
            data-testid="macos-fda-restart"
            className="px-3 py-1.5 bg-primary text-white rounded text-xs font-medium hover:bg-primary-dark disabled:opacity-50"
          >
            {isRestartingForFda ? "Restarting\u2026" : "Restart Keepr"}
          </button>
          {restartUnavailable && (
            <p data-testid="macos-fda-restart-unavailable" className="mt-2">
              Keepr could not restart itself. Quit Keepr and open it again to
              finish.
            </p>
          )}
        </div>
      )}

      {/* BACKLOG-2335: Mute the controls region while inactive (the note above
          stays full-strength so the reason is always legible). */}
      <div className={enabled ? "" : "opacity-60"}>
      </div>
      </div>{/* /panel identity group */}

      {/* BACKLOG-3156 stage E: block 2 of the shared shape — Import Preferences.
          Block 1 (Sources) is the import-source picker `Settings.tsx` renders
          directly above this panel.

          The block and its card are ONE element, with the eyebrow as the card's
          first child. `<h5>Import Filters</h5>` is gone from inside it: with the
          outer card removed the eyebrow landed directly above that heading, so
          the card opened by naming, in near-identical words, what the line above
          it had just named — the same doubling as `Sources` / `Import Source`.
          The scroll anchor `settings-import-filters` (SyncStatusIndicator links
          to it) moves onto this card, which is the thing it always meant. */}
      <div className={enabled ? "" : "opacity-60"}>
      <div
        id="settings-import-filters"
        data-testid="messages-block-preferences"
        className="p-4 bg-gray-50 rounded-lg border border-gray-200"
      >
      <p className="text-xs font-medium text-gray-500 uppercase tracking-wide mb-2">
        Import Preferences
      </p>
      {/* BACKLOG-3156 stage E: the panel's description, moved into the block's
          description slot when the identity header above it was deleted. The
          sentence is unchanged — it states what this panel imports, which is
          the scope of every preference below it. Every other block on these
          four screens that has a description puts it exactly here, between the
          label and the controls. */}
      <p className="text-xs text-gray-600 mb-3">
        Import messages from the macOS Messages app to enable linking with your
        transactions.
      </p>
        {/* BACKLOG-3892 S3: the date range is the shared "How far back to
            import texts" picker under the source selection; the line below
            still states it. */}
        {/* Message Count Cap */}
        <div className="flex items-center justify-between">
          <span className="text-xs text-gray-600">Maximum messages</span>
          <select
            value={maxMessages ?? "unlimited"}
            onChange={(e) => handleMaxMessagesChange(e.target.value)}
            disabled={controlsDisabled}
            className="text-xs border border-gray-300 rounded px-3 py-2.5 bg-white text-gray-900 disabled:opacity-50 min-h-[44px]"
          >
            <option value="10000">10,000</option>
            <option value="50000">50,000</option>
            <option value="100000">100,000</option>
            <option value="250000">250,000</option>
            <option value="500000">500,000</option>
            <option value="unlimited">Unlimited</option>
          </select>
        </div>
        {lookbackPicker}

        {/* Active filter / effective-window indicator (BACKLOG-2286)
            ────────────────────────────────────────────────────────────────
            BACKLOG-2749: "up to {cap} messages" is TRUE only while nothing is
            protected. With a deal's audit period in range, Cap' fetches that
            period complete and does not count it against the cap, so the run
            covers MORE than the cap — the founder's 50,000 limit covering
            62,823 messages. Leaving the phrase alone would have left this panel
            saying "up to 50,000" three lines above a dialog saying 62,823,
            which is the exact contradiction (`1e8baa69`) this item is fixing;
            moving the header out of the dialog and leaving its twin on the
            panel would have fixed nothing.

            So the phrase states the cap when the cap is the whole story, and
            states the COVERAGE when it is not. `hasProtectedHistory` compares
            the resolver's cap against the estimate's admitted count — two
            facts, neither derived from the other. */}
        {isAuditDriven ? (
          <div className="mt-2">
            <p className="text-xs text-blue-600">
              Auto-importing messages back to{" "}
              {formatEffectiveCutoff(effectiveWindow!.effectiveCutoffISO!)}
              {maxMessages !== null &&
                (hasProtectedHistory
                  ? `, covering ${availableCount!.toLocaleString()} messages (your ${planCap!.toLocaleString()} newest plus your deals' protected history)`
                  : `, up to ${maxMessages.toLocaleString()} messages`)}
            </p>
            <p className="text-xs text-gray-500 mt-0.5">
              This covers your transactions&rsquo; audit periods. The setting
              below only applies if you want to reach back even further.
            </p>
          </div>
        ) : (
          (lookbackMonths !== null || maxMessages !== null) && (
            <p className="text-xs text-blue-600 mt-2">
              {hasProtectedHistory
                ? lookbackMonths !== null
                  ? `Importing ${lastMonthsPhrase(lookbackMonths)}, covering ${availableCount!.toLocaleString()} messages (your ${planCap!.toLocaleString()} newest plus your deals' protected history)`
                  : `Covering ${availableCount!.toLocaleString()} messages — your ${planCap!.toLocaleString()} newest, plus your deals' protected history`
                : lookbackMonths !== null && maxMessages !== null
                  ? `Importing ${lastMonthsPhrase(lookbackMonths)}, up to ${maxMessages.toLocaleString()} messages`
                  : lookbackMonths !== null
                    ? `Importing messages from ${lastMonthsPhrase(lookbackMonths)}`
                    : `Importing up to ${maxMessages!.toLocaleString()} messages`}
            </p>
          )
        )}

        {/* Pre-import cap info */}
        {/* BACKLOG-2772: the WINDOW, not `availableCount`. `availableCount` is
            now what the run will import — the cap already applied — so with a
            50,000 cap and no deals it IS 50,000, and this sentence would have
            read "contains 50,000 messages, which exceeds the 50,000 limit". */}
        {/* BACKLOG-2749: `planCap`, not `maxMessages` — and this line CRASHED
            before it was, which is the same defect in its most literal form.
            `capExceeded` had been repointed at the plan's cap while the
            sentence still read the dropdown; pressing "Import all N messages"
            sets the dropdown to null for the run, so the condition stayed true
            against the plan's 50,000 while the sentence dereferenced a null.
            Two readers of one fact, exactly as before, only this time the
            disagreement was loud instead of quiet. Caught by
            `onePlanDialog-2749`'s import-everything case. */}
        {!isImporting && capExceeded && (
          <p className="text-xs text-amber-600 mt-2">
            This time period contains {windowCount!.toLocaleString()} messages,
            which exceeds the {planCap!.toLocaleString()} limit.
          </p>
        )}

        {/* BACKLOG-2743: Size estimate for the selected window. Real numbers
            only — messages, attachment size, and the user's own free space.
            Deliberately NOT worded as "may slow your computer": this is a disk
            capacity fact, and a vague warning trains people to dismiss it. */}
        {!isImporting && estimateResolved && sizeEstimate !== null && sizeEstimate.attachmentCount > 0 && (
          <p
            data-testid="import-size-estimate"
            className="text-xs text-gray-600 mt-2"
          >
            {availableCount !== null && (
              <>This selection covers {availableCount.toLocaleString()} messages and </>
            )}
            about {formatGbUp(sizeEstimate.attachmentBytes)} of attachments
            {sizeEstimate.availableDiskBytes !== null && (
              <>. You have {formatGb(sizeEstimate.availableDiskBytes)} available</>
            )}
            .
          </p>
        )}

        {/* BACKLOG-2760: the size for this window is not known yet. Import is
            refused meanwhile, so say why rather than leaving a dead button. */}
        {!isImporting && !skipAttachments && estimateStatus === "pending" && (
          <p
            data-testid="import-estimate-pending"
            className="text-xs text-gray-500 mt-2 flex items-center gap-2"
          >
            <span className="w-3 h-3 border-2 border-gray-400 border-t-transparent rounded-full animate-spin" />
            Checking how much space this import needs&hellip;
          </p>
        )}

        {/* BACKLOG-2760: the size could not be determined. The import is refused
            rather than attempted, because the failure mode this guard exists for
            — filling the disk and evicting the user's Time Machine snapshots —
            is not one worth risking on an unread number. */}
        {!isImporting &&
          !skipAttachments &&
          estimateStatus === "unavailable" &&
          /* BACKLOG-3208: not when the refusal was a permission refusal — see
             `estimateBlockedByPermission`. */
          !estimateBlockedByPermission && (
          <p
            data-testid="import-estimate-unavailable"
            className="text-xs text-amber-700 mt-2"
          >
            Keepr could not work out how much space this import needs, so it will
            not start. Try again, or import the message text without attachment
            files.
          </p>
        )}

        {/* BACKLOG-2743: Import without attachments. Also reachable from the
            block below; kept here so it is a normal, always-available choice. */}
        {/* BACKLOG-3156 stage G (founder 2026-10-13): a switch, the one the
            iPhone Sync (USB) row uses — same label, same setting and save. */}
        <div className="flex items-center justify-between gap-3 mt-2">
          <span className="text-xs text-gray-600">
            Import message text only (no attachment files)
          </span>
          <ToggleSwitch
            checked={skipAttachments}
            onChange={(next) => handleSkipAttachmentsChange(next)}
            disabled={controlsDisabled}
            testId="skip-attachments-toggle"
            ariaLabel="Import message text only (no attachment files)"
          />
        </div>
      </div>
      </div>{/* /BACKLOG-3156 stage E — Import Preferences block (its own card) */}

      {/* BACKLOG-3156 stage G: block 3 — Stored on this computer (texts from
          macOS Messages only). */}
      <div className={enabled ? "" : "opacity-60"}>
        <MessagesStoredBlock userId={userId} source="macos" testId="messages-block-stored" />
      </div>

      {/* BACKLOG-3156 stage E: the run's own feedback — a space refusal, the
          result of the last run, and the plan dialog. None of it is a settings
          block, so with the panel card gone it sits on the page between the
          preferences card and the actions, still muted with everything else
          when this is not the active source (BACKLOG-2335). */}
      <div className={enabled ? "" : "opacity-60"}>

      {/* BACKLOG-2743: The attachment copy does not fit.
          ────────────────────────────────────────────────────────────────
          BACKLOG-2749 moved the DECISION out of this inline block and into the
          one dialog, where the founder's computed way-out lives ("Import last
          12 months — 8.2 GB"). What stays here is the FACT, so the user learns
          it before clicking rather than after — and the sentence is the one
          that was here, unchanged.

          There is still no "import anyway" on any surface: macOS would make
          room by deleting the user's local Time Machine snapshots, which is the
          failure this guard exists for. */}
      {!isImporting && spaceRefused && sizeEstimate && (
        <div
          data-testid="import-space-notice"
          className="mb-3 p-3 bg-amber-50 border border-amber-200 rounded"
        >
          <p className="text-xs text-amber-800 font-medium">
            {/* "up to": the figure is an upper bound by construction — identical
                files are copied once, and that is not subtracted here.
                BACKLOG-2882: the sentence states estimate + headroom, the
                figure the guard compared; see describeAttachmentSpaceRefusal. */}
            {sizeEstimate.availableDiskBytes !== null &&
            sizeEstimate.requiredDiskBytes !== null &&
            sizeEstimate.diskHeadroomBytes !== null ? (
              describeAttachmentSpaceRefusal({
                attachmentBytes: sizeEstimate.attachmentBytes,
                headroomBytes: sizeEstimate.diskHeadroomBytes,
                requiredBytes: sizeEstimate.requiredDiskBytes,
                availableBytes: sizeEstimate.availableDiskBytes,
              })
            ) : (
              <>This import needs more free space than is available. It will not start.</>
            )}
          </p>
          <p className="text-xs text-amber-700 mt-1">
            Press Import to see the periods that would fit.
          </p>
        </div>
      )}

      {/* Result display */}
      {lastResult && !isImporting && !resultDismissed && (
        <div
          data-testid="import-result"
          className={`relative mb-3 p-2 pr-7 rounded text-xs ${
            lastResult.cancelled || lastResult.coalesced || lastResult.busy || lastResult.refusedForDiskSpace
              ? "bg-yellow-50 text-yellow-700 border border-yellow-200"
              : lastResult.success
                ? "bg-green-50 text-green-700 border border-green-200"
                : "bg-red-50 text-red-700 border border-red-200"
          }`}
        >
          {/* BACKLOG-2794: FIRST, ahead of the success branch. A coalesced
              request carries `success: true` with a zero count — reaching the
              branch below would print "Successfully imported 0 new messages"
              for a click whose real outcome is "the import you asked for is
              already running". */}
          {lastResult.coalesced ? (
            <>An import is already running — this request joined it.</>
          ) : lastResult.busy ? (
            // BACKLOG-4274 P3 (MF3): the main process's text only (a placeholder
            // until the owner words it); no count, no success sentence.
            <>{lastResult.warning}</>
          ) : lastResult.cancelled ? (
            // BACKLOG-2775: a cancelled FORCE re-import kept nothing and lost
            // nothing — its clear and its re-import shared one transaction that
            // rolled back. Reusing the delta wording here would read as
            // "0 messages were imported", which is the sentence the founder saw
            // after the run that emptied his store, and it would tell him
            // nothing about whether his messages had survived.
            lastResult.rolledBack ? (
              <>
                Re-import cancelled. <strong>Nothing changed</strong> — your
                existing messages are untouched.
              </>
            ) : (
              <>
                Import cancelled.{" "}
                {lastResult.messagesImported > 0 && (
                  <>
                    <strong>
                      {lastResult.messagesImported.toLocaleString()}
                    </strong>{" "}
                    messages were imported before cancellation.
                  </>
                )}
              </>
            )
          ) : lastResult.success ? (
            lastResult.wasForceReimport ? (
              <>
                Re-imported{" "}
                <strong>{lastResult.messagesImported.toLocaleString()}</strong>{" "}
                messages.
              </>
            ) : (
              <>
                Successfully imported{" "}
                <strong>{lastResult.messagesImported.toLocaleString()}</strong>{" "}
                new messages.
              </>
            )
          ) : lastResult.refusedForDiskSpace ? (
            // BACKLOG-2883: a refusal, not a failure. The main process's
            // sentence says what it needs; this says what the user most needs
            // to know on a full disk — that their library is intact.
            <span data-testid="import-result-space-refused">
              Import did not start. {safeErrorMessage(lastResult.error)}{" "}
              <strong>Nothing was imported and nothing was changed.</strong>
            </span>
          ) : (
            <>Import failed: {safeErrorMessage(lastResult.error)}</>
          )}
          {/* BACKLOG-2749, founder live QA: what the store now COVERS, in one
              short line.

              The two numbers here measure different things and sat unlabelled
              side by side, which read as a contradiction: the first is what
              THIS RUN imported, the second is what the store now HOLDS for the
              period. A delta import does not re-fetch what it already had, so
              the coverage is legitimately the larger. Each is now named by the
              clause it sits in.

              The exclusion sentence that used to follow is gone, by founder
              decision (`fa2112c8`) — not because it was wrong. It also WAS
              wrong, and that has since been fixed at the producer
              (BACKLOG-2794): the orchestrator computed window MINUS
              imported-this-run, counting already-present messages as excluded
              (708,400 − 48,781 = 659,619 on the founder's restore, where the
              honest figure was 645,576), and now subtracts the admitted count
              the import result carries. The clause is still stripped from the
              warning channel on arrival (`stripStaleCapClause`) because this
              strip does not carry that sentence at all. */}
          {lastResult.success && !lastResult.cancelled && !lastResult.busy && lastCoverage && (
            <span data-testid="import-coverage" className="text-gray-700">
              {" "}
              Your store now covers{" "}
              <strong>{lastCoverage.admittedCount.toLocaleString()}</strong> for
              this period.
            </span>
          )}
          <button
            onClick={() => setResultDismissed(true)}
            data-testid="import-result-dismiss"
            aria-label="Dismiss"
            className="absolute top-1 right-1 p-0.5 text-gray-400 hover:text-gray-600 rounded transition-all"
          >
            <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
          {/* BACKLOG-2743: non-fatal notice alongside a successful import —
              e.g. the pre-flight refused the attachment copy for disk space.
              BACKLOG-2749: the orchestrator's cap clause has already been
              stripped from this string — see `stripStaleCapClause`. */}
          {lastResult.success && !lastResult.busy && lastResult.warning && (
            <span data-testid="import-warning" className="block mt-1 text-amber-700">
              {lastResult.warning}
            </span>
          )}
        </div>
      )}

      {/*
        BACKLOG-2749 — THE ONE PRE-IMPORT DIALOG.

        What was here: an inline amber card with its own copy of the counts and
        its own three buttons. Above it, a size line. Above that, a header
        reading "Importing up to 50,000 messages". Three surfaces describing one
        decision, and on the founder's machine they disagreed.

        The dialog is GIVEN its numbers; it derives none. `effectiveCap` comes
        off the resolved plan rather than the dropdown, because the plan is what
        the run enforces — and under Cap' the admitted count exceeds the cap
        whenever a deal's audit period is in range, which is precisely the case
        no surface here used to describe correctly.
      */}
      {dialog !== null &&
        !isImporting &&
        windowCount !== null &&
        availableCount !== null && (
          <ImportPlanDialog
            reason={dialog.reason}
            isReimport={dialog.isReimport}
            windowCount={windowCount}
            admittedCount={availableCount}
            effectiveCap={planCap}
            overrides={planFacts?.overrides ?? []}
            attachmentBytes={sizeEstimate?.attachmentBytes ?? null}
            availableDiskBytes={sizeEstimate?.availableDiskBytes ?? null}
            requiredDiskBytes={sizeEstimate?.requiredDiskBytes ?? null}
            diskHeadroomBytes={sizeEstimate?.diskHeadroomBytes ?? null}
            fittingWindow={fittingWindow}
            fittingWindowStatus={fittingWindowStatus}
            // The dropdown's own words, so the copy names the setting back to
            // the user in the language he selected it in.
            rangeLabel={
              lookbackMonths === null
                ? "All time"
                : lookbackOptionLabel(lookbackMonths, null)
            }
            capFittingRange={capFittingRange}
            capRangeSearching={capRangeSearching}
            actionError={dialogActionError}
            onChangeRange={(months) => {
              /*
               * The founder's recommended answer: apply R and continue, one
               * click. Identical rule to the refusal dialog's fitting-window
               * button — the save must LAND before the run starts, or a
               * rejected write leaves the import fetching the range the dialog
               * just talked the user out of.
               */
              void runDialogAction(
                () => handleLookbackChange(String(months)),
                "Keepr could not save that time range, so the import was not started. Try again.",
                () => handleImport(dialog.isReimport, false, true)
              );
            }}
            onImportEverything={() => {
              closeDialog();
              handleImport(dialog.isReimport, true);
            }}
            onChooseWindow={(months) => {
              /*
               * Save FIRST, and run only if the save landed.
               *
               * The founder's standing invariant is that clicking this button
               * succeeds to the run stage — but "succeeds" cannot mean "starts
               * an import of the window we just refused". `handleLookbackChange`
               * used to swallow a failed write, so a rejected save left this
               * running the ORIGINAL window while the dialog closed as though
               * the narrower one had been chosen. The pre-flight still
               * protected the disk, so the visible result was an All-time run
               * with attachments silently skipped: the guard's refusal
               * reversed by a button offered as the way to respect it.
               *
               * The run itself still re-verifies fit at the pre-flight, exactly
               * as every other path does.
               */
              void runDialogAction(
                () => handleLookbackChange(String(months)),
                "Keepr could not save that time period, so the import was not started. Try again.",
                // `windowChanged`: this run covers the window just chosen, not
                // the one the panel's estimate still describes.
                () => handleImport(dialog.isReimport, false, true)
              );
            }}
            onTextOnly={() => {
              // Same rule, milder stake: a failed save here would import the
              // attachments the user just asked to leave out.
              void runDialogAction(
                () => handleSkipAttachmentsChange(true),
                "Keepr could not save that choice, so the import was not started. Try again.",
                () => handleImport(dialog.isReimport)
              );
            }}
            onCancel={closeDialog}
          />
        )}

      </div>{/* /BACKLOG-2335 muted run-feedback region */}

      {/* BACKLOG-3156 stage A: the actions, BARE — no card, no heading, primary
          then destructive. Still muted with the rest of the controls when this
          is not the active source (BACKLOG-2335), and neither `disabled`
          expression changed: both remain `controlsDisabled || <blocked>`.
          BACKLOG-3208 (SR review) widened that term from `spaceBlocked` to
          `importBlocked`, which is `spaceBlocked` plus the permission case. */}
      <div className={enabled ? "" : "opacity-60"}>
      <div data-testid="messages-block-actions" className="flex gap-2 items-center">
        <button
          // BACKLOG-2749: ONE gate. It decides which surface the click reaches
          // — the space refusal, the cap choice, or the run itself — so the two
          // entry points cannot drift into different rules.
          onClick={() => beginImport(false)}
          // BACKLOG-2760: refused while the size of this window is UNKNOWN. A
          // disk-capacity guard defaults to no.
          // BACKLOG-2749: a KNOWN doesn't-fit no longer disables the button; it
          // opens the refusal dialog, which offers a window that does fit. The
          // import is still refused — no path from that dialog starts a run
          // that does not fit.
          // BACKLOG-3208 (SR review): `importBlocked`, not `spaceBlocked` —
          // a missing Full Disk Access refuses the import too, and did not
          // reach this gate while "import text only" was on.
          disabled={controlsDisabled || importBlocked}
          title={importBlocked ? importBlockedReason : undefined}
          className="flex-1 px-3 py-2 bg-blue-500 hover:bg-blue-600 text-white text-sm font-medium rounded transition-all disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {isImporting ? "Importing..." : "Import Messages"}
        </button>
        <button
          onClick={() => setShowForceWarning(true)}
          disabled={controlsDisabled || importBlocked}
          className="px-3 py-2 bg-gray-200 hover:bg-gray-300 text-gray-700 text-sm font-medium rounded transition-all disabled:opacity-50 disabled:cursor-not-allowed"
          title="Delete all existing messages and re-import from scratch"
        >
          Force Re-import
        </button>
        {/* BACKLOG-3156 stage B: the `?`, the same shared popover Contacts has
            had since BACKLOG-2388. Purely additive here — this panel never
            carried per-button prose, so nothing is removed to make room. Its
            one description (`Import messages from the macOS Messages app to
            enable linking with your transactions`, above the preferences) is
            the SECTION's purpose, not a claim about either button, and stays.

            BACKLOG-3029's rule applies to the primary's wording: it says "your
            selected source", the RULE, rather than naming macOS / iPhone /
            Android — a list here would be read off this panel while the source
            that actually runs is decided in `Settings.tsx`, which is how a
            derived list goes false. `settingsPopupCopy-3156` pins that.

            The force claim names WHAT IS DELETED, scoped (SR `972e37ea`). The
            first draft of this sentence said "the messages stored on this
            computer", which is false and was the BACKLOG-3029 shape on a string
            written the same day: the wipe is SCOPED. `forceSetMessages`
            (`electron/services/db/macosForceSetSql.ts`) predicates the delete on
            `json_extract(metadata, '$.source') = 'macos_messages'`, and that is
            the only bulk `DELETE FROM messages` on the force path — so iPhone
            and Android rows, and their transaction links, survive it.
            BACKLOG-2796 scoped it for exactly that reason.

            So this states the RULE — what Keepr imported from your selected
            source — rather than the unscoped total or a list of sources.
            `settingsPopupCopy-3156` pins both halves: the scoping phrase must
            be present, and the unscoped phrasings must be absent.

            The unlink half is the confirmation dialog's own claim in shorter
            form: the clear + re-import cascade-deletes the
            conversation↔transaction junction (BACKLOG-2331). */}
        <ImportInfoPopover
          testId="messages-import-info"
          entries={[
            {
              heading: "Import Messages",
              body: "Brings in messages from your selected source, within the time range and limit set above. Existing messages and their transaction links are left alone.",
            },
            {
              heading: "Force Re-import",
              body: "Deletes the messages Keepr imported from your selected source and imports them again from scratch. This unlinks attached conversations from their transactions. Use if messages look wrong or incomplete.",
            },
          ]}
        />
      </div>

      {/*
        BACKLOG-2331: Force re-import confirmation dialog (founder-decided:
        WARN ONLY — no auto-recovery). A force re-import clears + re-imports
        every message row, which cascade-deletes the conversation↔transaction
        junction, so attached conversations become UNLINKED and must be
        re-attached by hand. Gate the destructive path behind an explicit,
        centered-card confirm (ResponsiveModal — the app's shared confirm
        pattern, matching DeleteConfirmModal). The normal import path is NOT
        gated by this dialog.
      */}
      {showForceWarning && (
        <ResponsiveModal
          onClose={() => setShowForceWarning(false)}
          zIndex="z-[70]"
          panelClassName="max-w-md p-6"
          testId="force-reimport-confirm-modal"
        >
          <div className="flex items-center gap-3 mb-3">
            <div className="w-12 h-12 rounded-full bg-red-100 flex items-center justify-center flex-shrink-0">
              <svg
                className="w-6 h-6 text-red-600"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"
                />
              </svg>
            </div>
            <h3 className="text-lg font-bold text-gray-900">
              Re-import all messages?
            </h3>
          </div>
          <p className="text-sm text-gray-600 mb-6">
            This re-imports your entire message history from scratch and will{" "}
            <strong>unlink your attached conversations</strong> from their
            transactions — you&rsquo;ll need to re-attach them afterward. Links
            from checklist items to their attachments are removed too. This
            can take a while.
          </p>
          <p className="text-sm font-medium text-gray-800 -mt-4 mb-6" data-testid="force-window-line">
            {forceWindowLine(lookbackMonths, "texts")}
          </p>
          {/* BACKLOG-4040 S2: with text only on, the re-import deletes Keepr's
              copies of the Mac texts' attachment files. Founder-approved wording,
              verbatim. */}
          {skipAttachments && (
            <p className="text-sm text-gray-600 -mt-4 mb-6" data-testid="force-text-only-files-line">
              {"Text only is on, so Keepr deletes its copies of these texts' attachments. Your Messages app is not changed."}
            </p>
          )}
          {/* BACKLOG-2749 / founder `c2300351`: "switch the design of the
              cancel button and the Re-Import&Unlink so the cancel is red and
              the re import and unlink is gray." His INTENT — the safe way out
              prominent, the destructive action hard to hit by accident — is
              implemented; the literal colour swap is not, and deliberately.

              Red on a button is the convention for "this one is destructive".
              Painting Cancel red teaches the eye that the red button is the one
              to avoid, which on this dialog is the opposite of the truth and,
              worse, transfers to every other confirm in the app. So: Cancel
              becomes the PROMINENT default action, and "Re-import & unlink"
              becomes recessive while still reading as destructive (outlined,
              red text). Confirm the final styling with the founder at QA. */}
          <div className="flex items-center gap-3 justify-end">
            <button
              onClick={() => {
                setShowForceWarning(false);
                // BACKLOG-2749: the same one gate the Import button uses, so
                // the space refusal and the cap choice cannot apply to one
                // entry point and not the other.
                beginImport(true);
              }}
              data-testid="force-reimport-confirm"
              className="px-4 py-2 bg-white border border-red-300 text-red-700 hover:bg-red-50 rounded-lg font-medium transition-all"
            >
              Re-import &amp; unlink
            </button>
            <button
              onClick={() => setShowForceWarning(false)}
              data-testid="force-reimport-cancel"
              className="px-4 py-2 bg-blue-500 text-white hover:bg-blue-600 rounded-lg font-semibold transition-all"
            >
              Cancel
            </button>
          </div>
        </ResponsiveModal>
      )}

      {/* Inline progress bar during import (TASK-1752) */}
      {isImporting && (
        <div className="mt-3">
          {importProgress ? (
            <>
              {/* BACKLOG-3128: ONE exhaustive map, not three ternary chains whose
                  `else` arm labelled every unnamed phase "Importing messages...".
                  No percentage is rendered — this import has no honest one. */}
              <div className="flex justify-between text-xs text-gray-600 mb-1">
                <span>{importProgress.display?.label ?? importProgress.phase}</span>
              </div>
              <div className="w-full bg-gray-200 rounded-full h-2 overflow-hidden">
                {hasCounts ? (
                  <div
                    className={`h-2 rounded-full transition-all duration-300 ${
                      importProgress.display?.colour ?? "bg-blue-500"
                    }`}
                    style={{ width: `${countFraction}%` }}
                    data-testid="import-progress-bar"
                  />
                ) : (
                  /* No count for this phase — an indeterminate stripe, because a
                     bar at any width would be a claim about how far along we are. */
                  <div
                    className={`h-2 rounded-full w-1/3 animate-pulse ${
                      importProgress.display?.colour ?? "bg-blue-500"
                    }`}
                    data-testid="import-progress-indeterminate"
                  />
                )}
              </div>
              {hasCounts && (
                <p className="text-xs text-gray-500 mt-1">
                  {importProgress.current!.toLocaleString()} of{" "}
                  {importProgress.total!.toLocaleString()}{" "}
                  {importProgress.display?.unit ?? ""}
                </p>
              )}
            </>
          ) : (
            <div className="flex items-center gap-2 text-sm text-gray-500">
              <div className="w-4 h-4 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
              Preparing import...
            </div>
          )}

          {/* BACKLOG-2748: the way out of a running import. Inside the
              `isImporting` block so it cannot outlive the run it cancels, and
              gated on `cancelAvailable` so it is never offered in the window
              where the cancel would reach nothing (see that derivation).

              BACKLOG-2776: it is now DISABLED after the first press, reversing
              2748's deliberate choice to leave it clickable. That choice existed
              to let the user re-send a cancel that had been dropped in the gap
              before the main process was importing — the founder pressed twice
              for exactly that reason. The service now holds a cancel across that
              gap, so a second press can add nothing, and a button that still
              invites one implies the first press might not have counted. */}
          {cancelAvailable && (
            <>
              <button
                type="button"
                onClick={handleCancelImport}
                disabled={cancelRequested}
                data-testid="cancel-import"
                className={`mt-2 px-3 py-1.5 text-xs font-medium rounded border transition-all ${
                  cancelRequested
                    ? "border-gray-200 text-gray-400 bg-gray-50 cursor-not-allowed"
                    : "border-gray-300 text-gray-700 bg-white hover:bg-gray-50"
                }`}
              >
                {cancelRequested
                  ? "Cancelling — finishing current step…"
                  : "Cancel import"}
              </button>
              {cancelRequested && (
                <p className="text-xs text-gray-500 mt-1">
                  {/* BACKLOG-2775: what survives a cancel depends on which kind
                      of run this is, and the difference is the whole point of
                      that item — a force re-import keeps nothing because it
                      rolls back, a delta import keeps everything it stored. */}
                  {lastForceReimportRef.current
                    ? "Your existing messages are untouched — a cancelled re-import changes nothing."
                    : "Finishing the current batch — messages already imported are kept."}
                </p>
              )}
            </>
          )}
        </div>
      )}
      </div>{/* /BACKLOG-2335 muted controls region */}
    </div>
  );
}

export default MacOSMessagesImportSettings;
