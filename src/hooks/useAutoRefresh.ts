/**
 * useAutoRefresh Hook
 *
 * TASK-1003: Auto-refresh data sources on app load.
 * TASK-1783: Migrated to use SyncOrchestratorService.
 *
 * Automatically syncs all available data sources when the user opens
 * the application, eliminating the need to manually click "Auto Detect".
 *
 * Behavior:
 * - Triggers after auth + database ready + on dashboard
 * - Adds 1.5 second delay to not slow startup
 * - Runs syncs sequentially via SyncOrchestrator (contacts -> emails -> messages)
 * - Uses incremental sync (only new data)
 * - Handles errors silently (log only)
 * - Doesn't block UI
 *
 * Platform Matrix:
 * - Gmail: All platforms (API - fetch new emails since last sync)
 * - Outlook: All platforms (API - fetch new emails since last sync)
 * - Text Messages: macOS only (Local iMessage database)
 * - Contacts: macOS only (Local Contacts database)
 * - iPhone Backup: NOT triggered (requires manual device connection)
 *
 * @module hooks/useAutoRefresh
 */

import { useEffect, useCallback, useState, useRef } from "react";
import * as Sentry from "@sentry/electron/renderer";
import logger from "../utils/logger";
import { usePlatform } from "../contexts/PlatformContext";
import { hasMessagesImportTriggered, setMessagesImportTriggered } from "../utils/syncFlags";
import { useSyncOrchestrator } from "./useSyncOrchestrator";
import type { SyncType, SyncItem } from "../services/SyncOrchestratorService";
import type { ImportSource } from "../services/settingsService";
import { providerNeedsEmailSync } from "../utils/connectionStatus";
import { macMessagesSyncOn } from "../services/importSourcePolicy";

// Module-level flag to track if auto-refresh has been triggered this session
// Using module-level prevents React strict mode from triggering twice
let hasTriggeredAutoRefresh = false;

// BACKLOG-2314: per-user min-interval cooldown for the dashboard auto-sync.
// Follows the in-memory throttle pattern in
// electron/services/transactionSyncTrigger.ts (Map<string, number> of last-run
// timestamps). In-memory by design: a process restart clears it so the app still
// syncs once at startup, while within a session it stops the dashboard-return
// re-sync loop even when the once-per-session latch never sets (e.g. macOS FDA
// permissions never resolve).
const DASHBOARD_SYNC_COOLDOWN_MS = 15 * 60 * 1000; // 15 minutes
const lastAutoSyncAtByUser = new Map<string, number>();

// BACKLOG-2420: the user id the session guards were last armed for.
//
// useAppStateMachine is a plain hook, not a context, and four screens
// (Contacts, Transactions, TransactionList, AuditTransactionModal) call it just
// to read `isDatabaseInitialized` — each call instantiating a whole SECOND
// useAutoRefresh. Without this, that second instance's mount effect cleared
// `hasTriggeredAutoRefresh` and the per-user cooldown above, so opening Clients &
// Contacts re-armed the BACKLOG-2314 guards and fired a full sync every time.
//
// Comparing the value instead of firing on mount distinguishes "a duplicate hook
// instance mounted" (same id → no-op) from "a new login" (different id, or null
// after logout → re-arm). Same reason the auto-trigger effect below uses a
// value-comparison gate rather than a didMount guard: StrictMode is on.
let lastResetUserId: string | null = null;

/**
 * Reset the auto-refresh trigger (for testing or logout)
 */
export function resetAutoRefreshTrigger(): void {
  hasTriggeredAutoRefresh = false;
  lastAutoSyncAtByUser.clear();
  // BACKLOG-2420: must clear too, or a deliberate reset for the SAME user is
  // swallowed by the duplicate-mount guard and never re-arms.
  lastResetUserId = null;
}

/**
 * Individual sync operation status
 */
export interface SyncOperation {
  /** Whether sync is in progress */
  isSyncing: boolean;
  /** Progress percentage (0-100), null if indeterminate */
  progress: number | null;
  /** Status message to display */
  message: string;
  /** Error message if sync failed */
  error: string | null;
}

/**
 * Combined sync status for all operations
 */
export interface SyncStatus {
  emails: SyncOperation;
  messages: SyncOperation;
  contacts: SyncOperation;
}

/**
 * Auto-sync preferences from user settings
 */
interface AutoSyncPreferences {
  sync?: {
    autoSyncOnLogin?: boolean;
  };
  notifications?: {
    enabled?: boolean;
  };
  messages?: {
    source?: ImportSource;
  };
}

interface UseAutoRefreshOptions {
  /** User ID to sync for */
  userId: string | null;
  /** Whether user has email connected */
  hasEmailConnected: boolean;
  /** Whether database is initialized */
  isDatabaseInitialized: boolean;
  /** Whether user has permissions (FDA on macOS) */
  hasPermissions: boolean;
  /** Whether we're on the dashboard (triggers sync) */
  isOnDashboard: boolean;
  /** Whether this is during onboarding (skip sync if true) */
  isOnboarding?: boolean;
  /** Whether user has AI addon (gates email sync with AI transaction detection) */
  hasAIAddon?: boolean;
}

interface UseAutoRefreshReturn {
  /** Sync status for all operations */
  syncStatus: SyncStatus;
  /** Whether any sync is in progress */
  isAnySyncing: boolean;
  /** Current sync message to display */
  currentSyncMessage: string | null;
  /** Manually trigger a full refresh */
  triggerRefresh: () => Promise<void>;
  /**
   * BACKLOG-2890: true on macOS while the last preferences read failed. Mac
   * Messages auto-sync is held until a later read succeeds; the dashboard shows
   * a banner in this state.
   */
  messagesSyncHeld: boolean;
}

/** BACKLOG-2890: what one preferences read produced. */
interface PreferenceReadOutcome {
  /** The read threw, or returned no successful result. */
  failed: boolean;
  /** The stored import source, when the read succeeded and one is set. */
  source: ImportSource | null;
}

const initialSyncOperation: SyncOperation = {
  isSyncing: false,
  progress: null,
  message: "",
  error: null,
};

// Auto-refresh delay in milliseconds
// Delay before auto-triggering sync on dashboard load
const AUTO_REFRESH_DELAY_MS = 1500;

/**
 * Map a SyncItem from orchestrator queue to SyncOperation for public API
 */
function mapQueueItemToSyncOperation(item?: SyncItem): SyncOperation {
  if (!item) return { ...initialSyncOperation };
  return {
    isSyncing: item.status === 'running' || item.status === 'pending',
    progress: item.progress,
    message: '',
    error: item.error ?? null,
  };
}

/**
 * Hook for automatically refreshing data sources on app load.
 *
 * Triggers background sync when:
 * - User reaches the dashboard
 * - Auto-sync preference is enabled (default: true)
 * - User is authenticated and database is initialized
 * - Not in onboarding flow
 *
 * Sync runs sequentially via SyncOrchestrator:
 * - Contacts (macOS only, if permissions granted)
 * - Emails (if email connected and AI addon enabled) - includes AI transaction detection
 * - Messages (macOS only, if permissions granted)
 */
export function useAutoRefresh({
  userId,
  hasEmailConnected,
  isDatabaseInitialized,
  hasPermissions,
  isOnDashboard,
  isOnboarding = false,
  hasAIAddon = false,
}: UseAutoRefreshOptions): UseAutoRefreshReturn {
  const { isMacOS } = usePlatform();

  // Get orchestrator state and actions
  const { queue, isRunning, requestSync } = useSyncOrchestrator();

  // Note: using module-level hasTriggeredAutoRefresh instead of ref to prevent
  // React strict mode from triggering twice (each instance would have its own ref)
  const [autoSyncEnabled, setAutoSyncEnabled] = useState(true);
  const [notificationsEnabled, setNotificationsEnabled] = useState(true);
  const [hasLoadedPreference, setHasLoadedPreference] = useState(false);
  // BACKLOG-1467: Track import source to skip macOS messages for Android users
  // SR (BACKLOG-3749 follow-up): unknown until the preferences load — never a
  // guessed "macos-native" (an Android user on a Mac must not get one Mac
  // Messages run before the read).
  const [importSource, setImportSource] = useState<ImportSource | null>(null);
  // BACKLOG-2890 (founder, 2026-11-04): a failed or non-success preferences read
  // is NOT "no choice made". Mac Messages auto-sync is held until a later read
  // succeeds. Kept apart from importSource, where null still means "nothing
  // stored" and takes the platform default (importSourcePolicy.ts).
  const [preferenceReadFailed, setPreferenceReadFailed] = useState(false);

  /**
   * Read the preferences once and apply them to state. Returns the outcome so a
   * caller in the middle of a refresh can act on it before the next render.
   */
  const readPreferences = useCallback(
    async (uid: string): Promise<PreferenceReadOutcome> => {
      try {
        const result = await window.api.preferences.get(uid);
        if (result.success && result.preferences) {
          const prefs = result.preferences as AutoSyncPreferences;
          // Default to true if not set
          const enabled = prefs.sync?.autoSyncOnLogin !== false;
          setAutoSyncEnabled(enabled);
          // Load notification preference (default to true if not set)
          const notifEnabled = prefs.notifications?.enabled !== false;
          setNotificationsEnabled(notifEnabled);
          // BACKLOG-1467: Load import source to gate macOS messages sync
          const source = prefs.messages?.source ?? null;
          if (source) {
            setImportSource(source);
          }
          setPreferenceReadFailed(false);
          return { failed: false, source };
        }
        setPreferenceReadFailed(true);
        return { failed: true, source: null };
      } catch (prefsError) {
        // Default to enabled on error
        setAutoSyncEnabled(true);
        setNotificationsEnabled(true);
        setPreferenceReadFailed(true);
        Sentry.captureException(prefsError, {
          tags: { sync_type: "auto_refresh" },
          level: "warning",
          extra: {
            operation: "load-preferences",
            error_message: prefsError instanceof Error ? prefsError.message : String(prefsError),
          },
        });
        return { failed: true, source: null };
      }
    },
    [],
  );

  // Load auto-sync and notification preferences
  useEffect(() => {
    if (!userId || !isDatabaseInitialized) return;

    const loadPreference = async () => {
      try {
        await readPreferences(userId);
      } finally {
        setHasLoadedPreference(true);
      }
    };

    loadPreference();
  }, [userId, isDatabaseInitialized, readPreferences]);

  /**
   * Run sync via orchestrator.
   *
   * This runs when:
   * 1. User completes onboarding without PermissionsStep (FDA already granted)
   * 2. User returns to app after session restart
   *
   * If PermissionsStep ran, hasMessagesImportTriggered() returns true and we skip.
   */
  const runAutoRefresh = useCallback(
    async (
      uid: string,
      emailConnected: boolean,
      isAborted?: () => boolean,
      retryFailedRead = false,
      // BACKLOG-4274 PR-C (M8): "auto" only from the dashboard effect below. `triggerRefresh` (a
      // person's "Sync now") passes nothing, so a click always runs its own import.
      origin?: 'auto',
    ): Promise<void> => {
      // Build list of sync types based on platform and permissions
      // Order: Contacts (fast) → Emails (if AI addon) → Messages (slow)
      const typesToSync: SyncType[] = [];

      // BACKLOG-2890: after a failed preferences read, re-read once at the start
      // of this refresh. The outcome is used directly below: the state set by
      // the re-read is not visible in this closure until the next render.
      // Only the triggerRefresh path re-reads. In the dashboard auto-trigger, a
      // successful re-read changes state, which re-runs that effect and sets its
      // abort flag, so the run would end before requestSync and sync nothing.
      let readFailed = preferenceReadFailed;
      let source = importSource;
      if (readFailed && retryFailedRead) {
        const outcome = await readPreferences(uid);
        readFailed = outcome.failed;
        source = outcome.source ?? importSource;
      }

      // TASK-2092: Always sync contacts — the orchestrator and IPC handlers
      // have their own internal guards (platform checks, FDA, source preferences).
      // Gating here was redundant and caused contacts to be skipped entirely
      // when both FDA and email conditions were false.
      typesToSync.push('contacts');

      // BACKLOG-2127: `emailConnected` (hasEmailConnected) is a load-time
      // snapshot that reads FALSE when a stored token has gone dead — which
      // previously caused 'emails' to be silently dropped, so the sync ran
      // green with "0 new messages" and no reconnect prompt. Do a LIVE
      // checkAllConnections here and enqueue 'emails' whenever a provider is
      // connected OR has a broken-token error (TOKEN_REFRESH_FAILED /
      // TOKEN_EXPIRED / CONNECTION_CHECK_FAILED). Only a pure NOT_CONNECTED
      // (no token row) legitimately skips email sync.
      let shouldSyncEmails = emailConnected;
      try {
        const result = await window.api.system.checkAllConnections(uid);
        if (result.success) {
          const providers = [result.google, result.microsoft];
          shouldSyncEmails = providers.some((p) => providerNeedsEmailSync(p));
        }
      } catch (connError) {
        // Live check failed (transient) — fall back to the snapshot rather than
        // dropping email sync. Log via renderer logger (never console.log).
        logger.warn(
          '[useAutoRefresh] Live connection check failed; using snapshot',
          connError,
        );
      }

      // R2: after the async connection check, bail if the owning effect was
      // cleaned up (unmount / dep change) so we don't fire a late requestSync.
      if (isAborted?.()) {
        return;
      }

      if (shouldSyncEmails) {
        typesToSync.push('emails');
      }
      // BACKLOG-1467: skip Mac Messages for another known source (iPhone,
      // Android). BACKLOG-3749: an unknown value never turns it off.
      // BACKLOG-2890: a failed preferences read holds Mac Messages (only them).
      if (isMacOS && hasPermissions && hasLoadedPreference && !readFailed && macMessagesSyncOn(source)) {
        typesToSync.push('messages');
      }

      // Request sync from orchestrator (runs sequentially)
      if (typesToSync.length > 0) {
        if (origin === 'auto') {
          requestSync(typesToSync, uid, { origin: 'auto' });
        } else {
          requestSync(typesToSync, uid);
        }
      }
    },
    [isMacOS, hasPermissions, hasAIAddon, importSource, hasLoadedPreference, preferenceReadFailed, readPreferences, requestSync]
  );

  /**
   * Trigger a manual refresh (manual "Sync Now" — same async live-check path)
   */
  const triggerRefresh = useCallback(async () => {
    if (!userId) return;
    // BACKLOG-2314: manual "Sync now" bypasses the cooldown READ (always runs) but
    // stamps it, so an automatic dashboard sync doesn't immediately re-fire on top
    // of a manual one.
    lastAutoSyncAtByUser.set(userId, Date.now());
    // BACKLOG-2890: re-read the preferences first if the last read failed.
    await runAutoRefresh(userId, hasEmailConnected, undefined, true);
  }, [userId, hasEmailConnected, runAutoRefresh]);

  // BACKLOG-1559: Reset auto-refresh trigger on login (userId change)
  // so email precache runs after re-login, not just on app restart.
  // BACKLOG-2314: also clear the per-user cooldown so a genuine (re-)login triggers
  // a fresh sync rather than being throttled by a prior session's timestamp.
  // BACKLOG-2420: gate on the VALUE of userId, not on mount. This effect runs once
  // per hook instance, and four screens instantiate a duplicate useAutoRefresh via
  // useAppStateMachine — so an unconditional reset here let every visit to Clients &
  // Contacts wipe the guards above and re-fire the full sync.
  useEffect(() => {
    // Logged out: clear the marker so the SAME user logging back in is treated as
    // a genuine new session and still syncs.
    if (!userId) {
      lastResetUserId = null;
      return;
    }
    // Already armed for this user — a duplicate hook instance mounted, not a login.
    if (userId === lastResetUserId) return;

    lastResetUserId = userId;
    hasTriggeredAutoRefresh = false;
    lastAutoSyncAtByUser.delete(userId);
  }, [userId]);

  // BACKLOG-1559: Email precache is now triggered from the main process
  // (electron/main.ts) immediately after login, not from the renderer.

  // Auto-trigger refresh once per app session when first entering dashboard
  useEffect(() => {
    // Skip if not on dashboard (but don't reset flag - we only want to trigger once per session)
    if (!isOnDashboard) return;
    if (!userId) return;
    if (!isDatabaseInitialized) return;
    if (isOnboarding) return;
    if (!hasLoadedPreference) return;
    if (!autoSyncEnabled) {
      Sentry.addBreadcrumb({
        category: 'sync',
        message: 'Auto-refresh skipped: auto-sync disabled by user preference',
        level: 'info',
        data: { operation: 'auto-refresh' },
      });
      return;
    }
    // BACKLOG-2314: fire the dashboard auto-sync ONCE per app session, not on
    // every return to the dashboard.
    //
    // Previously the once-per-session latch only set when BOTH permissions AND the
    // hasEmailConnected snapshot were resolved. That snapshot reads false for any
    // account whose stored token looks dead at load, so the latch never set and
    // EVERY dashboard remount re-synced (the reported loop). runAutoRefresh already
    // does a LIVE checkAllConnections (BACKLOG-2127) to decide email sync, so the
    // hasEmailConnected coupling is both unnecessary and the root cause — drop it.
    const permissionsResolved = !isMacOS || hasPermissions;

    // A full, permissions-resolved sync already ran this session → never re-run.
    if (hasTriggeredAutoRefresh) return;

    // Not yet latched. If permissions are STILL unresolved (macOS FDA pending or
    // denied), let the first attempt through but throttle any dashboard-return
    // re-fire via the per-user cooldown — otherwise a never-resolving permission
    // state would loop forever. When permissions ARE resolved we always proceed
    // and latch below, which also permits the single macOS re-fire that adds
    // messages once FDA resolves (BACKLOG-1367).
    if (!permissionsResolved) {
      const lastAt = lastAutoSyncAtByUser.get(userId);
      if (lastAt && Date.now() - lastAt < DASHBOARD_SYNC_COOLDOWN_MS) {
        return;
      }
    }

    // Latch once permissions are resolved so subsequent dashboard returns are
    // no-ops. Stamp the per-user cooldown on every committed fire.
    if (permissionsResolved) {
      hasTriggeredAutoRefresh = true;
    }
    lastAutoSyncAtByUser.set(userId, Date.now());

    // R2 (BACKLOG-2127): the abort flag is owned by THIS effect closure. The
    // cleanup sets it; runAutoRefresh checks it after its async connection
    // check resolves and before requestSync, so an unmount / dep change during
    // the async window suppresses a late sync. StrictMode-safe: this is not a
    // run-once didMount guard — the module-level value-comparison gate above
    // still governs re-fires.
    let aborted = false;

    // Run refresh after delay to let UI settle
    const timeoutId = setTimeout(() => {
      // Skip if already imported this session (e.g., during onboarding via PermissionsStep)
      // BACKLOG-1367: Only skip if messages would actually be included in this sync.
      // When hasPermissions is false, messages won't be synced anyway, so don't
      // let a prior flag block the entire auto-refresh.
      // Email precache fix: Don't skip the entire auto-refresh when messages were
      // already imported but emails still need to sync. Only skip when there's
      // nothing new to sync beyond what was already triggered.
      const willSyncMessages = isMacOS && hasPermissions;
      if (willSyncMessages && hasMessagesImportTriggered() && !hasEmailConnected) {
        Sentry.addBreadcrumb({
          category: 'sync',
          message: 'Auto-refresh skipped: messages import already triggered this session',
          level: 'info',
          data: { operation: 'auto-refresh' },
        });
        return;
      }
      // Only mark messages as triggered if we're actually going to sync them
      if (willSyncMessages) {
        setMessagesImportTriggered();
      }

      Sentry.addBreadcrumb({
        category: 'sync',
        message: 'Auto-refresh triggered',
        level: 'info',
        data: {
          operation: 'auto-refresh',
          hasEmailConnected,
          isMacOS,
          hasPermissions,
        },
      });

      void runAutoRefresh(userId, hasEmailConnected, () => aborted, false, 'auto');
    }, AUTO_REFRESH_DELAY_MS);

    return () => {
      aborted = true;
      clearTimeout(timeoutId);
    };
  }, [
    isOnDashboard,
    userId,
    isDatabaseInitialized,
    isOnboarding,
    hasLoadedPreference,
    autoSyncEnabled,
    hasEmailConnected,
    isMacOS,
    hasPermissions,
    runAutoRefresh,
  ]);

  // Track previous syncing state for notification trigger
  const wasSyncingRef = useRef(false);

  // Send OS notification when sync completes (gated on user preference)
  useEffect(() => {
    // Detect transition from syncing to not syncing
    const hasCompleted = queue.some(item => item.status === 'complete');
    const hasErrors = queue.some(item => item.status === 'error');
    // BACKLOG-2748: an INTERNAL cancel (the import Cancel button) does not empty
    // the queue — it leaves the item at status 'complete' carrying `cancelled`.
    // The guard below was written for the external kind, where the queue empties
    // and `hasCompleted` goes false on its own; an internal cancel walks straight
    // past it and fires an OS notification reading "Sync Complete — your data has
    // been synchronized" for the run the user just stopped. That notification
    // outlives the window: it sits in Notification Center whether or not Keepr is
    // even focused.
    //
    // Suppressed only when the run had no errors, matching SyncStatusIndicator:
    // a cancel may silence a success notice, never a failure one.
    const wasCancelled = queue.some(item => item.cancelled);
    const suppressForCancel = wasCancelled && !hasErrors;
    // Only notify if items actually completed/errored — not if they were removed
    // (external cancel) and not if the user cancelled the run (internal cancel).
    if (wasSyncingRef.current && !isRunning && (hasCompleted || hasErrors) && notificationsEnabled && !suppressForCancel) {
      const title = hasErrors ? "Sync Failed" : "Sync Complete";
      const body = hasErrors
        ? "One or more sync operations failed. Open Keepr for details."
        : "Keepr is ready to use. Your data has been synchronized.";
      window.api.notification?.send(title, body).catch((notifError: unknown) => {
        // Track notification failures but don't disrupt UX
        Sentry.captureException(notifError, {
          tags: { sync_type: "auto_refresh" },
          level: "warning",
          extra: {
            operation: "sync-complete-notification",
            error_message: notifError instanceof Error ? notifError.message : String(notifError),
          },
        });
      });
    }
    wasSyncingRef.current = isRunning;
  }, [isRunning, notificationsEnabled, queue]);

  // Derive syncStatus from orchestrator queue for backward compatibility
  const syncStatus: SyncStatus = {
    emails: mapQueueItemToSyncOperation(queue.find(q => q.type === 'emails')),
    messages: mapQueueItemToSyncOperation(queue.find(q => q.type === 'messages')),
    contacts: mapQueueItemToSyncOperation(queue.find(q => q.type === 'contacts')),
  };

  return {
    syncStatus,
    isAnySyncing: isRunning,
    currentSyncMessage: null,
    triggerRefresh,
    messagesSyncHeld: isMacOS && preferenceReadFailed,
  };
}

export default useAutoRefresh;
