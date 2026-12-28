import { useState, useEffect, useCallback, useRef } from "react";
import { getCurrentScreenName } from "../utils/currentScreenName";
import * as Sentry from "@sentry/electron/renderer";
import type {
  iOSDevice,
  BackupProgress,
  PriorBackupState,
  SyncStatus,
  UseIPhoneSyncReturn,
  UserFacingError,
} from "../types/iphone";
import type { SyncCancelTrigger } from "../../electron/types/ipc/window-api-platform";
import { isWindowsArm64, usesAppleDevicesRoute } from "../utils/platform";
import { appleDevicesStateOf, appleUsbDriverOf } from "../utils/appleDevicesState";
import type { AppleDevicesState, AppleUsbDriverState } from "../types/iphone";
import logger from '../utils/logger';
import { syncOrchestrator } from '../services/SyncOrchestratorService';
import { usePlatform } from '../contexts/PlatformContext';
import { pickDisplayUnitIndex } from '../utils/transferByteUnit';
import { SYNC_RETRY_COOLDOWN_CODES, SYNC_RETRY_COOLDOWN_MS } from '../utils/syncRetryCooldown';

/** BACKLOG-3784: renderer heartbeat interval during an iPhone sync. */
const RENDERER_TICK_MS = 1_000;
/**
 * BACKLOG-3816: start of the kept-backup UNSEAL line (describeBackupAtRestProgress in
 * electron/services/atRest/backupAtRest.ts — the renderer cannot import it; parity is
 * asserted by useIPhoneSync.test.ts).
 */
export const UNSEAL_MESSAGE_PREFIX = "Preparing your saved iPhone backup";

/**
 * BACKLOG-3816: shown on the sync error screen when Try Again is refused because the
 * previous sync (or its cleanup) is still running in the main process.
 */
export const SYNC_STILL_FINISHING_MESSAGE =
  "Your last sync is still finishing. Wait a moment, then select Try Again.";

/**
 * BACKLOG-1773: Sync status poll backoff bounds.
 * The poll starts at BASE and doubles up to MAX whenever the sync IPC is
 * unavailable (e.g. handlers not yet registered), so an orphaned/half-initialized
 * main process no longer produces a 5s-forever error loop. Resets to BASE on success.
 */
const POLL_BASE_MS = 5000;
const POLL_MAX_MS = 60000;

/**
 * BACKLOG-1919: Structured guidance shown when the Apple Mobile Device Support
 * driver is absent and no device can enumerate. Mirrors the MISSING_DRIVERS
 * copy but is specific to the "driver never installed / install skipped" case.
 */
const DRIVER_ABSENT_GUIDANCE: UserFacingError = {
  code: "DRIVER_ABSENT_RECOVERY",
  title: "Apple Mobile Device Support isn't installed",
  description:
    "Your iPhone can't be detected until Apple's driver is installed. This usually happens if the setup step was skipped or the install prompt was declined.",
  actionSuggestion:
    "Click Install below and approve the Windows permission prompt, then reconnect your iPhone.",
};

/**
 * BACKLOG-1919: Read the Apple driver install state via the existing IPC bridge.
 * Returns `true` when the driver is confirmed NOT installed, `false` otherwise
 * (installed, unavailable API, or an error — fail safe: don't nag on ambiguity).
 */
async function isAppleDriverAbsent(): Promise<boolean> {
  try {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const drivers = (window.api as any)?.drivers as
      | { checkApple?: () => Promise<{ isInstalled: boolean }> }
      | undefined;
    if (!drivers?.checkApple) return false;
    const status = await drivers.checkApple();
    return status.isInstalled === false;
  } catch (err) {
    logger.debug("[useIPhoneSync] Driver presence check failed (non-fatal):", err);
    return false;
  }
}

/**
 * What to install when Apple's tools are missing on Windows. BACKLOG-3363: on
 * Windows on ARM that is Apple Devices.
 */
function installAppleToolsSuggestion(): string {
  return isWindowsArm64()
    ? "Install Apple Devices from the Microsoft Store, then reconnect your iPhone and try again."
    : "Install iTunes from the Microsoft Store, then reconnect your iPhone and try again.";
}

/**
 * BACKLOG-3927 / BACKLOG-3363 (Microsoft Store build, and Windows on ARM; see
 * usesAppleDevicesRoute): Apple Devices readiness from
 * `drivers.checkApple()`. null when the API is unavailable or fails (fail safe:
 * don't nag on ambiguity).
 */
async function readStoreAppleDevicesState(): Promise<{
  state: AppleDevicesState;
  usbDriver: AppleUsbDriverState | null;
} | null> {
  try {
    const drivers = window.api?.drivers;
    if (!drivers?.checkApple) return null;
    const status = await drivers.checkApple();
    return { state: appleDevicesStateOf(status), usbDriver: appleUsbDriverOf(status) };
  } catch (err) {
    logger.debug("[useIPhoneSync] Apple Devices check failed (non-fatal):", err);
    return null;
  }
}

/**
 * BACKLOG-3927 (Apple Devices route): Connect-screen re-check while no iPhone is
 * connected. An iPhone plugged in on Microsoft's photo driver does not change
 * `isConnected`, so without this a user who opened the screen first would keep
 * the plain "Connect your iPhone" view. Re-probe every 15 s, at most 20 times
 * (5 minutes) per visit, plus on window focus; each probe is one PowerShell
 * spawn in main. Stops when a device connects or the screen closes.
 */
export const STORE_RECHECK_INTERVAL_MS = 15_000;
export const STORE_RECHECK_MAX = 20;
/** BACKLOG-3927: at most one window-focus (or screen-open) probe per this window. */
export const STORE_FOCUS_THROTTLE_MS = 15_000;

/**
 * BACKLOG-3927: text for a sync attempted before Apple Devices is ready (Store
 * build, Windows on ARM). The website text says "Click Install below", and those
 * have no Install button. DRAFT TEXT — OPEN QUESTION on BACKLOG-3927.
 */
const STORE_DRIVER_ABSENT_GUIDANCE: UserFacingError = {
  code: "DRIVER_ABSENT_RECOVERY",
  title: "Apple Devices isn't ready yet",
  description:
    "Your iPhone can't be detected until Apple's Apple Devices app is set up on this computer.",
  actionSuggestion: "Follow the steps on this screen, then click Check again.",
};

/**
 * Module-level sync state ref for cross-hook communication.
 * Safe in single-threaded renderer. Checked by useSessionValidator
 * to defer logout during active sync.
 */
export const syncStateRef = { isActive: false, deferredLogout: false };

/**
 * Module-level callback ref for deferred logout.
 * Set by useSessionValidator so useIPhoneSync can trigger logout after sync ends.
 */
export let deferredLogoutCallback: (() => Promise<void>) | null = null;

/**
 * Completion text for a finished iPhone sync (BACKLOG-3791). When the iPhone
 * Contacts source is off, "and 0 contacts" read as a failure; say what happened.
 */
export function formatStorageCompleteMessage(result: {
  messagesStored: number;
  contactsStored: number;
  contactsSourceOff?: boolean;
  attachmentsUndecryptable?: number;
}): string {
  const messages = `Saved ${result.messagesStored.toLocaleString()} messages`;
  const base = result.contactsSourceOff
    ? `${messages}. Contacts not imported (turned off in Settings)`
    : `${messages} and ${result.contactsStored} contacts`;
  // BACKLOG-3817: a partly-read encrypted backup is never reported as a clean success.
  const failed = result.attachmentsUndecryptable ?? 0;
  if (failed > 0) {
    const noun = failed === 1 ? "attachment" : "attachments";
    return `${base}. ${failed.toLocaleString()} ${noun} could not be read from the encrypted backup — sync again to retry`;
  }
  return base;
}

/**
 * Called by useSessionValidator to register the deferred logout callback.
 */
export function setDeferredLogoutCallback(cb: (() => Promise<void>) | null): void {
  deferredLogoutCallback = cb;
}

/**
 * useIPhoneSync Hook
 * Manages iPhone device detection, connection state, and sync operations
 *
 * This hook provides:
 * - Device connection monitoring via sync API
 * - Full sync flow (backup → decrypt → parse)
 * - Apple-encrypted backups: stop with the turn-it-off steps (BACKLOG-3881; no password)
 * - Progress tracking across all phases
 * - Error state management
 *
 * Uses the sync API which orchestrates:
 * 1. Device backup via idevicebackup2
 * 2. Backup decryption (if encrypted)
 * 3. Message and contact extraction
 *
 * BACKLOG-1706/1773: `enabled` gates all device activity. When false, the hook
 * neither starts device detection nor polls sync status — no IPC is fired, so a
 * disabled (macOS-default-off) integration produces zero background work and zero
 * "no handler registered" rejections. Toggling `enabled` starts/stops detection
 * live (no app restart). Defaults to true to preserve prior callers/tests.
 *
 * @param enabled - Whether iPhone detection/polling is active
 */
export function useIPhoneSync(enabled: boolean = true): UseIPhoneSyncReturn {
  // BACKLOG-1919: Renderer-safe platform detection. `usePlatform()` sources its
  // value from the main process via window.api (IPC), which works under
  // contextIsolation — unlike `process.platform`, which is undefined here
  // because the renderer runs with nodeIntegration:false/contextIsolation:true.
  const { isWindows, isMacOS } = usePlatform();
  const [isConnected, setIsConnected] = useState(false);
  const [device, setDevice] = useState<iOSDevice | null>(null);
  const [syncStatus, setSyncStatus] = useState<SyncStatus>("idle");
  const [progress, setProgress] = useState<BackupProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  // TASK-2276: Structured error for rich UI display
  const [userError, setUserError] = useState<UserFacingError | null>(null);
  // BACKLOG-3881: the last sync stopped because this iPhone's backups are Apple-encrypted.
  const [appleEncryptedBackup, setAppleEncryptedBackup] = useState(false);
  const [lastSyncTime, setLastSyncTime] = useState<Date | null>(null);
  // BACKLOG-2931: is a USABLE prior backup on this computer? Read through
  // backup:check-status, which answers with the sync's own mapping (toPriorBackupState,
  // BACKLOG-2907/2938). "unknown" until that answer arrives, and whenever it cannot be
  // had — never "none" by default, which is the two-hour sentence on every connect.
  const [priorBackup, setPriorBackup] = useState<PriorBackupState>("unknown");
  // BACKLOG-2931: the device the current priorBackup answer is for. A check that
  // resolves after the device changed is dropped.
  const connectedUdidRef = useRef<string | null>(null);
  const [isWaitingForPasscode, setIsWaitingForPasscode] = useState(false);
  // BACKLOG-4002 (Windows): the backup tool is suspended. Shown in place of the
  // "please don't cancel" panel; cleared on resume, error, complete, start, cancel, dismiss.
  const [toolSuspendedNotice, setToolSuspendedNotice] = useState<UserFacingError | null>(null);
  // TASK-910: Sync lock state
  const [syncLocked, setSyncLocked] = useState(false);
  const [lockReason, setLockReason] = useState<string | null>(null);
  // BACKLOG-1582: Trust state — device visible but not yet trusted
  const [needsTrust, setNeedsTrust] = useState(false);
  const [needsTrustUdid, setNeedsTrustUdid] = useState<string | null>(null);
  // BACKLOG-1620/1621: Tools missing state — libimobiledevice not installed
  const [toolsMissing, setToolsMissing] = useState(false);
  // BACKLOG-1919: Apple driver absent while 0 devices detected (Windows recovery path)
  const [driverMissing, setDriverMissing] = useState(false);
  // BACKLOG-3927: true only while the Connect-iPhone screen is on screen. The Apple
  // Devices route's interval + focus re-check runs only then (this hook is mounted app-wide).
  const [connectScreenActive, setConnectScreenActive] = useState(false);
  // `waiting`: the cancel checks of every effect that asked for the running probe.
  const storeProbeRef = useRef<{ inFlight: boolean; lastAt: number; waiting: Array<() => boolean> }>({
    inFlight: false,
    lastAt: 0,
    waiting: [],
  });
  // BACKLOG-3363: a check has answered (whatever it said) since this hook mounted.
  const [appleDevicesChecked, setAppleDevicesChecked] = useState(false);
  // BACKLOG-3927: Apple Devices route — which Apple Devices step the user is on.
  const [appleDevicesState, setAppleDevicesState] = useState<AppleDevicesState | null>(null);
  // BACKLOG-3927: the iPhone's USB driver from the same probe (null = not probed).
  const [appleUsbDriver, setAppleUsbDriver] = useState<AppleUsbDriverState | null>(null);
  const [installDriverStatus, setInstallDriverStatus] =
    useState<"idle" | "installing" | "error">("idle");
  const [installDriverError, setInstallDriverError] = useState<string | null>(null);
  // BACKLOG-3816: Sync / Try Again is being prepared (not yet handed to main, not refused).
  const [isStarting, setIsStarting] = useState(false);
  // BACKLOG-4116: Cancel clears main's "running" flags at once while the cancelled backup is
  // still stopping, and main refuses a new start until it has. The cancelled run's own
  // sync:start request returns when the stop is done, so Sync waits for that reply.
  const [isStopping, setIsStopping] = useState(false);
  /** BACKLOG-4116: the sync:start request awaiting its reply (null = none). */
  const pendingStartRef = useRef<object | null>(null);
  /** BACKLOG-4116: the request Cancel is waiting on; its reply ends isStopping. */
  const stoppingStartRef = useRef<object | null>(null);
  // BACKLOG-3816: the hold after a dropped connection / refused backup service. Not reset by
  // cancelSync or dismissSync: Close calls cancelSync, and reopening must not skip the hold.
  const [retryAvailableAt, setRetryAvailableAt] = useState<number | null>(null);
  const armRetryCooldown = useCallback(() => {
    setRetryAvailableAt(Date.now() + SYNC_RETRY_COOLDOWN_MS);
  }, []);
  // BACKLOG-3816: the latest syncStatus for event handlers registered once (no stale closure).
  const syncStatusRef = useRef<SyncStatus>("idle");
  useEffect(() => {
    syncStatusRef.current = syncStatus;
  }, [syncStatus]);

  // Track cleanup functions
  const cleanupRef = useRef<(() => void)[]>([]);
  // Track current progress phase for disconnect handler (avoids stale closure)
  const progressPhaseRef = useRef<BackupProgress["phase"] | null>(null);
  // BACKLOG-3784: renderer clock when storage-complete was handled; consumed by the
  // completion-shown ack below, then cleared so one sync sends one ack.
  const storageCompleteReceivedAtRef = useRef<number | null>(null);

  /**
   * Check unified sync status to detect if another operation is running
   * TASK-910: Prevents users from triggering concurrent syncs
   */
  const checkSyncStatus = useCallback(async (): Promise<boolean> => {
    try {
      // Use type assertion to access getUnifiedStatus
      // Type is defined in window.d.ts but TypeScript infers narrower type from deviceBridge.ts
      type SyncApiWithUnifiedStatus = {
        getUnifiedStatus?: () => Promise<{
          isAnyOperationRunning: boolean;
          currentOperation: string | null;
        }>;
      };
      const syncApi = window.api?.sync as SyncApiWithUnifiedStatus | undefined;
      if (!syncApi?.getUnifiedStatus) {
        // BACKLOG-1773: Treat a missing handler as a poll failure (return false)
        // WITHOUT logging here — the poll loop emits a single warn + backs off,
        // instead of spamming a warning every 5 seconds.
        return false;
      }

      const status = await syncApi.getUnifiedStatus();
      setSyncLocked(status.isAnyOperationRunning);
      setLockReason(status.currentOperation);

      // If an iPhone sync is running but our local state is idle (e.g., after
      // hot reload), reconnect by setting syncStatus to "syncing". The IPC
      // event listeners are already set up and will populate progress.
      if (
        status.isAnyOperationRunning &&
        status.currentOperation?.toLowerCase().includes("iphone")
      ) {
        setSyncStatus((current) => {
          if (current === "idle") {
            logger.info("[useIPhoneSync] Reconnecting to in-progress iPhone sync");
            return "syncing";
          }
          return current;
        });
        // Defer orchestrator registration to next microtask so React finishes
        // batching the state updates above before notifyListeners fires setState in App
        queueMicrotask(() => syncOrchestrator.registerExternalSync('iphone'));
        setProgress((current) => {
          if (!current) {
            return { phase: "backing_up", percent: 0, message: "Reconnecting to sync..." };
          }
          return current;
        });
      }
      return true;
    } catch (err) {
      // BACKLOG-1773: Signal failure to the poll loop (which owns the single
      // warn + backoff). Keep a low-noise debug breadcrumb for diagnostics.
      logger.debug("[useIPhoneSync] Sync status check unavailable:", err);
      return false;
    }
  }, []);

  // Set up device detection and event listeners
  useEffect(() => {
    // BACKLOG-1706: When the integration is disabled (macOS default-off, or the
    // user turned it off), do NO device work at all — no listeners, no detection,
    // no IPC. Because `enabled` is in this effect's deps, flipping it re-runs the
    // effect, so enabling starts detection live and disabling runs the cleanup
    // below (stopDetection) without an app restart.
    if (!enabled) return;

    // Check if the sync API is available
    const syncApi = window.api?.sync;
    const deviceApi = window.api?.device;

    if (!syncApi && !deviceApi) {
      logger.warn("[useIPhoneSync] Neither sync nor device API available");
      return;
    }

    // BACKLOG-1773: startDetection/stopDetection are fire-and-forget IPC invokes.
    // If no handler is registered (orphaned or half-initialized main process) the
    // invoke rejects and previously surfaced as an UNHANDLED rejection
    // (Sentry 26c6c66941b843d6b9d01b536a73d7c0). Call synchronously (so mount-time
    // detection still fires immediately) but attach a catch to swallow rejections
    // into a single warn + handled Sentry breadcrumb.
    const safeDetectionInvoke = (label: string, fn?: () => unknown): void => {
      if (!fn) return;
      try {
        const result = fn();
        if (result && typeof (result as Promise<unknown>).catch === "function") {
          (result as Promise<unknown>).catch((err: unknown) => {
            logger.warn(`[useIPhoneSync] ${label} failed (handler unavailable):`, err);
            Sentry.addBreadcrumb({
              category: "iphone.detection",
              message: `${label} failed — sync handler unavailable`,
              level: "warning",
            });
          });
        }
      } catch (err) {
        logger.warn(`[useIPhoneSync] ${label} threw (handler unavailable):`, err);
      }
    };

    const cleanups: (() => void)[] = [];

    // BACKLOG-2931: read the prior-backup usability for `udid`. Anything short of a
    // successful reply carrying "exists" or "none" — no API, a reject, success:false,
    // an older main process without the field — is "unknown".
    const refreshPriorBackup = async (udid: string): Promise<void> => {
      let next: PriorBackupState = "unknown";
      try {
        const backupApi = window.api?.backup;
        if (backupApi?.checkStatus) {
          const result = await backupApi.checkStatus(udid);
          if (result?.success && (result.priorBackup === "exists" || result.priorBackup === "none")) {
            next = result.priorBackup;
          }
        }
      } catch (err) {
        logger.warn("[useIPhoneSync] Failed to read prior backup status:", err);
      }
      if (connectedUdidRef.current === udid) setPriorBackup(next);
    };

    // Helper to handle device connection
    const handleDeviceConnected = async (device: unknown) => {
      const connectedDevice = device as iOSDevice;
      const mappedDevice: iOSDevice = {
        udid: connectedDevice.udid,
        name: connectedDevice.name,
        productType: connectedDevice.productType,
        productVersion: connectedDevice.productVersion,
        serialNumber: connectedDevice.serialNumber,
        isConnected: true,
      };
      setIsConnected(true);
      setDevice(mappedDevice);
      // BACKLOG-2931: forget the previous answer before asking for this device's.
      connectedUdidRef.current = connectedDevice.udid;
      setPriorBackup("unknown");
      void refreshPriorBackup(connectedDevice.udid);
      // BACKLOG-3816: a cable wiggle is disconnect-then-reconnect. The reconnect lands while
      // the sync error screen is up, and clearing here left "Sync Failed" with no reason.
      // The failure's message belongs to the failed sync; Try Again / Close clear it.
      if (syncStatusRef.current !== "error") setError(null);
      // BACKLOG-1582: Clear trust state on successful connection
      setNeedsTrust(false);
      setNeedsTrustUdid(null);
      // BACKLOG-1919: A device enumerated → the Apple driver must be present.
      // Clear any recovery prompt shown while no device was detected.
      setDriverMissing(false);
      logger.debug("[useIPhoneSync] Device connected:", mappedDevice.name);

      // TASK-2121: Fetch persisted lastSyncTime from Supabase for this device
      try {
        const syncApi = window.api?.sync as {
          getIPhoneLastSyncTime?: (udid: string) => Promise<{ lastSyncTime: string | null }>;
        } | undefined;

        if (syncApi?.getIPhoneLastSyncTime) {
          const result = await syncApi.getIPhoneLastSyncTime(connectedDevice.udid);
          if (result.lastSyncTime) {
            setLastSyncTime(new Date(result.lastSyncTime));
          } else {
            setLastSyncTime(null);
          }
        } else {
          setLastSyncTime(null);
        }
      } catch (err) {
        logger.warn("[useIPhoneSync] Failed to fetch last sync time from Supabase:", err);
        setLastSyncTime(null);
      }
    };

    // === SET UP EVENT LISTENERS FIRST (before starting detection) ===
    if (syncApi) {
      // Device connected via sync API
      if (syncApi.onDeviceConnected) {
        const unsub = syncApi.onDeviceConnected(handleDeviceConnected);
        cleanups.push(unsub);
      }

      // Device disconnected via sync API
      if (syncApi.onDeviceDisconnected) {
        const unsub = syncApi.onDeviceDisconnected(() => {
          logger.debug("[useIPhoneSync] Device disconnected");
          setIsConnected(false);
          setDevice(null);
          // BACKLOG-2931: the answer belonged to the device that just left.
          connectedUdidRef.current = null;
          setPriorBackup("unknown");
          // Only show error if sync is in a phase that requires the device
          // Phases that require device: preparing, backing_up
          // Phases safe to disconnect: extracting, storing, complete
          setSyncStatus((current) => {
            if (current === "syncing") {
              const currentPhase = progressPhaseRef.current;
              // Only show error if still in backup phase (device required)
              if (currentPhase === "backing_up" || currentPhase === "preparing") {
                setError("Device disconnected during sync");
                // BACKLOG-3816: the phone's backup service is still winding down.
                armRetryCooldown();
                // Defer orchestrator notification to avoid setState-during-render
                queueMicrotask(() => {
                  syncOrchestrator.completeExternalSync('iphone', {
                    status: 'error',
                    error: 'Device disconnected during sync',
                    errorKind: 'device_disconnected',
                  });
                });
                return "error";
              }
              // In extracting/storing phases, disconnect is fine - just log it
              logger.debug("[useIPhoneSync] Device disconnected but in safe phase:", currentPhase);
            }
            return current;
          });
        });
        cleanups.push(unsub);
      }

      // Sync progress updates
      if (syncApi.onProgress) {
        const unsub = syncApi.onProgress((syncProgress) => {
          // Ignore progress events after cancel
          if (!syncStateRef.isActive) return;
          // BACKLOG-3816 S4-C: "cleanup" ticks are the kept iPhone backup being prepared
          // (unsealed, before the transfer) or secured (after it). While a sync is active
          // the "Preparing your saved iPhone backup..." line belongs to the sync screen;
          // once the sync is past the transfer the AtRestMigrationBanner owns the "Securing"
          // line (it shows cleanup ticks only when NO sync is active), so this hook drops
          // them there. The bar does not move: the tick's percent is the unseal's, not the sync's.
          if ((syncProgress.phase as string) === "cleanup") {
            const current = progressPhaseRef.current;
            if (current === "extracting" || current === "storing" || current === "complete" || current === "error") return;
            // BACKLOG-3816 (seal throughput): only the unseal for THIS sync belongs in the sync
            // screen. A background "Securing your iPhone backup… N%" tick (launch migration,
            // seal after the last sync) is the banner's — shown here it read as part of the
            // sync under "Exporting - Keep connected", though sealing needs no phone. A sync
            // pauses that seal (BackupAtRest.beginSync), so it has no reason to be here.
            if (!(syncProgress.message ?? "").startsWith(UNSEAL_MESSAGE_PREFIX)) return;
            const message = syncProgress.message;
            setProgress((prev) =>
              prev ? { ...prev, message } : { phase: "backing_up", percent: 0, message },
            );
            return;
          }
          // Map sync progress to BackupProgress format
          let phase: BackupProgress["phase"] = "backing_up";
          if (syncProgress.phase === "backup") {
            phase = "backing_up";
          } else if (syncProgress.phase === "decrypting") {
            phase = "extracting";
          } else if (
            // BACKLOG-2909/2939: main sends these hyphenated. The underscore spelling
            // never matched, so every parsing tick read as the backup ("Keep connected")
            // and an unplug while parsing failed a sync that was going to finish.
            syncProgress.phase === "parsing-messages" ||
            syncProgress.phase === "parsing-contacts" ||
            syncProgress.phase === "resolving"
          ) {
            phase = "extracting";
          } else if (syncProgress.phase === "storing") {
            // BACKLOG-3784: main sends "storing" for every database-save tick
            // (syncHandlers). Unmapped, it fell through to "backing_up" and the
            // modal read "Exporting - Keep connected" while saving.
            phase = "storing";
          } else if (syncProgress.phase === "complete") {
            phase = "complete";
          }

          // Extract bytes/files info from backupProgress if available
          // The backupProgress field contains detailed backup stats from idevicebackup2
          const progressWithBackup = syncProgress as {
            phase: string;
            overallProgress: number;
            message?: string;
            estimatedTotalBytes?: number;
            // BACKLOG-2907: absent on payloads from a main process that predates
            // the field. Left undefined here; the component reads that as "unknown".
            priorBackup?: BackupProgress["priorBackup"];
            backupProgress?: {
              bytesTransferred?: number;
              filesTransferred?: number;
            };
          };

          // Update ref for disconnect handler (avoids stale closure)
          progressPhaseRef.current = phase;
          const percent = syncProgress.overallProgress ?? 0;
          const bytesProcessed = progressWithBackup.backupProgress?.bytesTransferred;
          setProgress((prev) => ({
            phase,
            percent,
            message: syncProgress.message,
            bytesProcessed,
            processedFiles: progressWithBackup.backupProgress?.filesTransferred,
            estimatedTotalBytes: progressWithBackup.estimatedTotalBytes,
            priorBackup: progressWithBackup.priorBackup,
            // BACKLOG-3416: the readout's unit is decided ONCE per sync — on the
            // first non-zero byte count, floored at MB — and carried from then on.
            // A zero does not decide it: a sync whose first completed file is
            // 1 GiB+ should read GB. It lives here, on the sync's state, so it
            // survives the modal unmounting on minimize. Every new sync replaces
            // the progress object (startSync, cancelSync,
            // dismissSync), and that replacement is the reset.
            displayUnitIndex:
              prev?.displayUnitIndex ??
              (bytesProcessed && bytesProcessed > 0
                ? pickDisplayUnitIndex(bytesProcessed)
                : undefined),
          }));

          // TASK-2119: Update orchestrator with progress
          syncOrchestrator.updateExternalSync('iphone', { progress: percent, phase });
        });
        cleanups.push(unsub);
      }

      // BACKLOG-2911 (FIX 3): "the device has not started sending yet". A passcode
      // prompt is one possible cause; the message below claims only the observation.
      if (syncApi.onWaitingForPasscode) {
        const unsub = syncApi.onWaitingForPasscode(() => {
          logger.debug("[useIPhoneSync] Device has not started sending files yet");
          setIsWaitingForPasscode(true);
          setProgress((prev) => ({
            phase: "backing_up",
            percent: prev?.percent ?? 0,
            message: "Your iPhone is preparing the export...",
            // BACKLOG-3416: same sync, same unit.
            displayUnitIndex: prev?.displayUnitIndex,
          }));
        });
        cleanups.push(unsub);
      }

      // Passcode entered event (user entered passcode, backup starting)
      if (syncApi.onPasscodeEntered) {
        const unsub = syncApi.onPasscodeEntered(() => {
          logger.info("[useIPhoneSync] User entered passcode, backup starting");
          setIsWaitingForPasscode(false);
          setProgress((prev) => ({
            phase: "backing_up",
            percent: prev?.percent ?? 0,
            message: "Passcode accepted! iPhone is preparing backup...",
            // BACKLOG-3416: same sync, same unit.
            displayUnitIndex: prev?.displayUnitIndex,
          }));
        });
        cleanups.push(unsub);
      }

      // BACKLOG-4002 (Windows): the backup tool is suspended / running again.
      if (syncApi.onToolSuspended) {
        const unsub = syncApi.onToolSuspended((payload) => {
          if (payload.suspended && payload.userError && syncStateRef.isActive) {
            logger.warn("[useIPhoneSync] Backup tool is suspended; showing the notice");
            setToolSuspendedNotice(payload.userError);
          } else {
            setToolSuspendedNotice(null);
          }
        });
        cleanups.push(unsub);
      }

      // Sync error events
      // TASK-2276: Handle enriched error payload with optional userError field
      if (syncApi.onError) {
        const unsub = syncApi.onError((err) => {
          setToolSuspendedNotice(null); // BACKLOG-4002
          // Ignore errors from a cancelled sync — cancelSync already reset state
          if (err.message?.toLowerCase().includes("cancelled") || err.message?.toLowerCase().includes("canceled")) {
            logger.info("[useIPhoneSync] Ignoring error from cancelled sync:", err.message);
            return;
          }
          logger.error("[useIPhoneSync] Sync error:", err.message);
          setSyncStatus("error");
          setError(err.message);

          // TASK-2276: Extract structured error for rich UI display
          const enrichedErr = err as { message: string; userError?: UserFacingError };
          if (enrichedErr.userError) {
            logger.info("[useIPhoneSync] Received structured user error:", enrichedErr.userError.code);
            setUserError(enrichedErr.userError);
          } else {
            setUserError(null);
          }

          // TASK-2119: Notify orchestrator of error
          syncOrchestrator.completeExternalSync('iphone', { status: 'error', error: err.message });
        });
        cleanups.push(unsub);
      }

      // Sync complete event (extraction done, now storing to DB)
      if (syncApi.onComplete) {
        interface SyncResultType {
          success: boolean;
          messageCount?: number;
          contactCount?: number;
          conversationCount?: number;
          error?: string;
        }
        const unsub = syncApi.onComplete((data: unknown) => {
          setToolSuspendedNotice(null); // BACKLOG-4002
          // BACKLOG-2328/2333: Ignore completion events after cancel — otherwise
          // a late in-flight "complete" event flips the clean idle reset (that
          // cancelSync applied) to the success ("Sync Complete!") screen.
          if (!syncStateRef.isActive) {
            logger.info("[useIPhoneSync] Ignoring sync complete event — sync no longer active (cancelled)");
            return;
          }
          const result = data as SyncResultType;
          logger.info("[useIPhoneSync] Sync extraction complete:", {
            messages: result.messageCount ?? 0,
            contacts: result.contactCount ?? 0,
            conversations: result.conversationCount ?? 0,
          });

          if (result.success) {
            // Extraction complete, now storing to DB (status will update via onStorageComplete)
            setSyncStatus("syncing");
            setProgress({
              phase: "storing",
              percent: 0,
              message: `Saving ${(result.messageCount ?? 0).toLocaleString()} messages to database...`,
            });
          } else {
            setSyncStatus("error");
            setError(result.error || "Sync failed");
            // BACKLOG-3816: the dashboard indicator must not keep the "syncing" look.
            syncOrchestrator.completeExternalSync('iphone', { status: 'error', error: result.error || "Sync failed" });
          }
          setAppleEncryptedBackup(false);
        });
        cleanups.push(unsub);
      }

      // Storage complete event (messages saved to DB)
      // Use type assertion since window.d.ts may not have this method yet
      const syncApiWithStorage = syncApi as typeof syncApi & {
        onStorageComplete?: (
          callback: (result: {
            messagesStored: number;
            contactsStored: number;
            contactsSourceOff?: boolean;
            attachmentsUndecryptable?: number;
            duration: number;
          }) => void
        ) => () => void;
        onStorageError?: (callback: (err: { error: string }) => void) => () => void;
      };

      if (syncApiWithStorage.onStorageComplete) {
        const unsub = syncApiWithStorage.onStorageComplete((result) => {
          // BACKLOG-2328/2333: Ignore storage-complete events after cancel so
          // the clean idle reset is not overwritten with the "complete" state.
          if (!syncStateRef.isActive) {
            logger.info("[useIPhoneSync] Ignoring storage complete event — sync no longer active (cancelled)");
            return;
          }
          logger.info("[useIPhoneSync] Storage complete:", {
            messagesStored: result.messagesStored,
            contactsStored: result.contactsStored,
            duration: result.duration,
          });

          storageCompleteReceivedAtRef.current = Date.now();
          setSyncStatus("complete");
          setLastSyncTime(new Date());
          // BACKLOG-2931: the sync just wrote a backup. Re-read rather than assume
          // "exists" — a sync can finish with a backup that is still not usable.
          if (connectedUdidRef.current) void refreshPriorBackup(connectedUdidRef.current);
          setProgress({
            phase: "complete",
            percent: 100,
            message: formatStorageCompleteMessage(result),
          });

          // TASK-2119: Notify orchestrator that iPhone sync is complete
          syncOrchestrator.completeExternalSync('iphone', { status: 'complete' });
        });
        cleanups.push(unsub);
      }

      // Storage error event
      if (syncApiWithStorage.onStorageError) {
        const unsub = syncApiWithStorage.onStorageError((err) => {
          // BACKLOG-2328/2333: Ignore storage-error events after cancel — a
          // cancelled sync (now reset to idle) must not fall through to the
          // "complete" state this handler sets.
          if (!syncStateRef.isActive) {
            logger.info("[useIPhoneSync] Ignoring storage error event — sync no longer active (cancelled)");
            return;
          }
          logger.error("[useIPhoneSync] Storage error:", err.error);
          // Still mark as complete since extraction succeeded, just storage failed
          setSyncStatus("complete");
          setProgress({
            phase: "complete",
            percent: 100,
            message: "Messages extracted but failed to save to database",
          });

          // TASK-2119: Notify orchestrator (storage error is still "complete" from sync perspective)
          syncOrchestrator.completeExternalSync('iphone', { status: 'complete' });
        });
        cleanups.push(unsub);
      }
    }

    // === FALLBACK: DEVICE API EVENT LISTENERS ===
    if (!syncApi && deviceApi) {
      // Device connected via device API
      if (deviceApi.onConnected) {
        const unsub = deviceApi.onConnected((connectedDevice) => {
          const mappedDevice: iOSDevice = {
            udid: connectedDevice.udid,
            name: connectedDevice.name,
            productType: connectedDevice.productType,
            productVersion: connectedDevice.productVersion,
            serialNumber: connectedDevice.serialNumber,
            isConnected: connectedDevice.isConnected,
          };
          setIsConnected(true);
          setDevice(mappedDevice);
          // BACKLOG-3816: see handleDeviceConnected — keep a failed sync's message.
          if (syncStatusRef.current !== "error") setError(null);
        });
        cleanups.push(unsub);
      }

      // Device disconnected via device API
      if (deviceApi.onDisconnected) {
        const unsub = deviceApi.onDisconnected(() => {
          setIsConnected(false);
          setDevice(null);
          // Only show error if sync is in a phase that requires the device
          setSyncStatus((current) => {
            if (current === "syncing") {
              const currentPhase = progressPhaseRef.current;
              // Only show error if still in backup phase (device required)
              if (currentPhase === "backing_up" || currentPhase === "preparing") {
                setError("Device disconnected during sync");
                armRetryCooldown();
                return "error";
              }
              // In extracting/storing phases, disconnect is fine
              logger.debug("[useIPhoneSync] Device disconnected but in safe phase:", currentPhase);
            }
            return current;
          });
        });
        cleanups.push(unsub);
      }
    }

    // === NOW START DEVICE DETECTION (after all listeners are set up) ===
    // This order ensures we don't miss any events
    logger.info("[useIPhoneSync] Starting device detection...");

    // BACKLOG-1354: Breadcrumb when device detection starts in renderer
    Sentry.addBreadcrumb({
      category: "iphone.detection",
      message: "Device detection started from renderer",
      level: "info",
      data: {
        hasSyncApi: !!syncApi,
        hasDeviceApi: !!deviceApi,
      },
    });

    // BACKLOG-1582: Listen for device-needs-trust events
    // BACKLOG-1627: Enhanced with trust reason for differentiated UI guidance
    if (deviceApi) {
      type TrustEventData = { udid: string; reason?: "locked" | "trust_pending" | "unknown" };
      type DeviceApiWithTrust = { onNeedsTrust?: (cb: (data: TrustEventData) => void) => () => void };
      const deviceApiTyped = deviceApi as DeviceApiWithTrust;
      if (deviceApiTyped.onNeedsTrust) {
        const unsub = deviceApiTyped.onNeedsTrust((data) => {
          logger.info("[useIPhoneSync] Device needs trust:", data.udid, "reason:", data.reason);
          setNeedsTrust(true);
          setNeedsTrustUdid(data.udid);

          // BACKLOG-1627: Show differentiated user guidance based on trust error reason
          const guidance = mapTrustReasonToGuidance(data.reason);
          setUserError(guidance);
        });
        cleanups.push(unsub);
      }
    }

    // BACKLOG-1620/1621: Listen for tools-missing and tools-available events
    if (deviceApi) {
      if (deviceApi.onToolsMissing) {
        const unsub = deviceApi.onToolsMissing(() => {
          logger.warn("[useIPhoneSync] Tools missing — libimobiledevice not found");
          setToolsMissing(true);
          // BACKLOG-1702/1919: Branch guidance by platform \u2014 Mac uses libimobiledevice
          // via brew, Windows uses Apple's iTunes drivers from the Microsoft Store.
          // Uses the top-level `isMacOS` from usePlatform() (renderer-safe) rather
          // than `process.platform`, which is undefined in this sandboxed renderer.
          setUserError({
            code: "MISSING_DRIVERS",
            title: isMacOS ? "iPhone sync tools not installed" : "Apple drivers not installed",
            description: isMacOS
              ? "Keepr needs libimobiledevice to communicate with your iPhone."
              : "Your computer needs Apple\u2019s tools to communicate with your iPhone.",
            actionSuggestion: isMacOS
              ? "Open Terminal and run: brew install libimobiledevice \u2014 then quit and reopen Keepr."
              : installAppleToolsSuggestion(),
          });
        });
        cleanups.push(unsub);
      }
      // BACKLOG-3953: an iPhone tool never started (Windows only; main sends it only
      // there). Its own message — not the "install Apple's tools" text above.
      if (deviceApi.onToolsBlocked) {
        const unsub = deviceApi.onToolsBlocked((data) => {
          logger.warn("[useIPhoneSync] iPhone tool blocked — showing the restore steps");
          setUserError(data.userError);
        });
        cleanups.push(unsub);
      }
      if (deviceApi.onToolsAvailable) {
        const unsub = deviceApi.onToolsAvailable(() => {
          logger.info("[useIPhoneSync] Tools now available — clearing missing state");
          setToolsMissing(false);
          setUserError(null);
        });
        cleanups.push(unsub);
      }
    }

    if (syncApi?.startDetection) {
      safeDetectionInvoke("startDetection", () => syncApi.startDetection());
    } else if (deviceApi?.startDetection) {
      safeDetectionInvoke("startDetection", () => deviceApi.startDetection());
    }

    // Store cleanups for later
    cleanupRef.current = cleanups;

    // Cleanup on unmount (or when `enabled` flips to false)
    return () => {
      if (syncApi?.stopDetection) {
        safeDetectionInvoke("stopDetection", () => syncApi.stopDetection());
      } else if (deviceApi?.stopDetection) {
        safeDetectionInvoke("stopDetection", () => deviceApi.stopDetection());
      }
      cleanups.forEach((cleanup) => cleanup());
    };
  }, [enabled, armRetryCooldown]);

  // BACKLOG-3784: RENDERER HEARTBEAT. While a sync is in progress, tick main once a
  // second. Main is silent while ticks arrive and logs one `renderer-gap` line when
  // they resume after > 3 s, so a renderer freeze is bracketed to the second.
  // Stops when the sync leaves "syncing" (complete, error, cancel, idle).
  //
  // BACKLOG-3785: each tick also carries the screen NAME, and the cleanup sends one
  // `stopped` tick, so main's freeze profiler can tell a heartbeat that stopped on
  // purpose from a renderer that went silent.
  useEffect(() => {
    if (syncStatus !== "syncing") return;
    const api = window.api?.sync as
      | {
          rendererTick?: (tick: {
            first: boolean;
            hidden: boolean;
            stopped?: boolean;
            screen?: string;
          }) => void;
        }
      | undefined;
    if (!api?.rendererTick) return;
    let first = true;
    const tick = (stopped = false) => {
      try {
        api.rendererTick?.({
          first,
          hidden: typeof document !== "undefined" && document.visibilityState === "hidden",
          stopped,
          screen: getCurrentScreenName(),
        });
      } catch {
        // Telemetry only.
      }
      first = false;
    };
    tick();
    const id = setInterval(() => tick(), RENDERER_TICK_MS);
    return () => {
      clearInterval(id);
      tick(true);
    };
  }, [syncStatus]);

  // BACKLOG-3784: COMPLETION-SHOWN ACK. Once the completion state has committed,
  // wait for the next frame (rAF) and let it paint (setTimeout 0), then tell main
  // with the renderer's own stamps. Main logs `[SyncTimeline] completion-shown`, which
  // splits the gap between "main says complete" and "user sees complete" into
  // delivery, render and ack legs. Telemetry only: a missing bridge or a throw is
  // swallowed. Hook-level (not in the modal) so it fires when the modal is minimized.
  useEffect(() => {
    if (syncStatus !== "complete") return;
    const receivedAt = storageCompleteReceivedAtRef.current;
    if (receivedAt === null) return;
    storageCompleteReceivedAtRef.current = null;
    const send = () => {
      try {
        const api = window.api?.sync as
          | { reportCompletionShown?: (ack: { receivedAt: number; shownAt: number }) => void }
          | undefined;
        api?.reportCompletionShown?.({ receivedAt, shownAt: Date.now() });
      } catch (err) {
        logger.warn("[useIPhoneSync] completion-shown ack failed:", err);
      }
    };
    // No cleanup cancel: the ack is one-shot (the ref is already cleared) and must
    // still go out if another render follows this commit before the frame fires.
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => setTimeout(send, 0));
    } else {
      setTimeout(send, 0);
    }
  }, [syncStatus]);

  const probeStore = useCallback((isCancelled: () => boolean, throttleMs: number) => {
    const p = storeProbeRef.current;
    if (p.inFlight) {
      // Share the running probe: its answer still applies if the effect that
      // started it is gone but this one is not. Dropping it would leave the
      // "Checking" view up until the next re-check (BACKLOG-3363).
      p.waiting.push(isCancelled);
      return;
    }
    if (throttleMs > 0 && p.lastAt > 0 && Date.now() - p.lastAt < throttleMs) return;
    p.inFlight = true;
    p.lastAt = Date.now();
    p.waiting = [isCancelled];
    void readStoreAppleDevicesState().then((read) => {
      p.inFlight = false;
      const wanted = p.waiting.some((cancelled) => !cancelled());
      p.waiting = [];
      if (!wanted) return;
      const state = read?.state ?? null;
      setAppleDevicesChecked(true);
      setAppleDevicesState(state);
      setAppleUsbDriver(read?.usbDriver ?? null);
      setDriverMissing(state !== null && state !== "ready");
    });
  }, []);

  // BACKLOG-1919: Proactive Apple-driver recovery check (Windows).
  //
  // The original incident: an iPhone user reached the "Connect Your iPhone"
  // screen but the driver was never installed (onboarding skipped or the UAC
  // prompt declined), so USB enumeration returns 0 devices forever and the UI
  // gave no guidance. Here, whenever the integration is enabled on Windows and
  // no device is currently connected, we check `drivers.checkApple()`. If the
  // driver is absent we surface `driverMissing` (the Connect screen then shows
  // an inline install button) — a nudge that also covers the post-onboarding /
  // first-sync case (scope b) without the user contacting support.
  //
  // StrictMode-safe: uses a `cancelled` flag (value comparison, not a didMount
  // guard) so the dev double-invoke can't leave stale state.
  useEffect(() => {
    if (!enabled || !isWindows) return;
    // A connected device proves the driver is present; nothing to check.
    if (isConnected) {
      setDriverMissing(false);
      return;
    }

    let cancelled = false;
    if (usesAppleDevicesRoute()) {
      probeStore(() => cancelled, 0);
      return () => {
        cancelled = true;
      };
    }
    void isAppleDriverAbsent().then((absent) => {
      if (cancelled) return;
      setDriverMissing(absent);
      if (absent) {
        logger.warn(
          "[useIPhoneSync] Apple driver absent with no device detected — offering inline recovery install",
        );
        Sentry.addBreadcrumb({
          category: "iphone.driver_recovery",
          message: "Driver absent detected on Connect-iPhone screen",
          level: "warning",
        });
      }
    });

    return () => {
      cancelled = true;
    };
  }, [enabled, isConnected, isWindows, probeStore]);

  // BACKLOG-3927 (Store build), BACKLOG-3363 (Windows on ARM): bounded interval +
  // throttled window-focus re-check, only while the Connect-iPhone screen is shown and no iPhone is connected.
  useEffect(() => {
    if (!enabled || !isWindows || isConnected) return;
    if (!connectScreenActive || !usesAppleDevicesRoute()) return;
    let cancelled = false;
    const isCancelled = () => cancelled;
    let rechecks = 0;
    probeStore(isCancelled, STORE_FOCUS_THROTTLE_MS);
    const timer = setInterval(() => {
      rechecks += 1;
      if (rechecks > STORE_RECHECK_MAX) {
        clearInterval(timer);
        return;
      }
      probeStore(isCancelled, 0);
    }, STORE_RECHECK_INTERVAL_MS);
    const onFocus = () => probeStore(isCancelled, STORE_FOCUS_THROTTLE_MS);
    window.addEventListener("focus", onFocus);
    return () => {
      cancelled = true;
      clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [enabled, isConnected, isWindows, connectScreenActive, probeStore]);

  // TASK-910 / BACKLOG-1773: Poll sync status while mounted AND enabled.
  // Uses a recursive setTimeout with exponential backoff instead of a fixed 5s
  // interval: on failure it emits a SINGLE warn then backs off 5s→10s→20s→…
  // capped at 60s; on success it resets to 5s. This kills the "5s-forever error
  // loop" when sync handlers are unavailable. Gating on `enabled` means a
  // disabled (macOS default-off) integration never polls at all.
  useEffect(() => {
    if (!enabled) return;

    let cancelled = false;
    let timerId: ReturnType<typeof setTimeout> | undefined;
    const delayRef = { current: POLL_BASE_MS };
    const failStreakRef = { current: 0 };

    const tick = (): void => {
      if (cancelled) return;
      // getUnifiedStatus is invoked synchronously inside checkSyncStatus (before
      // its internal await), so each tick is exactly one status call.
      void checkSyncStatus().then((ok) => {
        if (cancelled) return;
        if (ok) {
          failStreakRef.current = 0;
          delayRef.current = POLL_BASE_MS;
        } else {
          if (failStreakRef.current === 0) {
            logger.warn("[useIPhoneSync] Sync status unavailable — backing off polling");
          }
          failStreakRef.current += 1;
          delayRef.current = Math.min(delayRef.current * 2, POLL_MAX_MS);
        }
      });
      // Arm the next tick synchronously (no await precedes this) so fake-timer
      // tests advance deterministically; the settled result above tunes the
      // delay for the following cycle.
      timerId = setTimeout(tick, delayRef.current);
    };

    // Initial immediate check (preserves "status checked once on mount"),
    // then start the self-scheduling backoff poll loop.
    void checkSyncStatus();
    timerId = setTimeout(tick, delayRef.current);

    return () => {
      cancelled = true;
      if (timerId) clearTimeout(timerId);
    };
  }, [checkSyncStatus, enabled]);

  // TASK-2109: Track sync state in module-level ref for cross-hook communication
  useEffect(() => {
    if (syncStatus === "syncing") {
      syncStateRef.isActive = true;
    } else if (
      // BACKLOG-2333: cancel now resets to "idle" (no separate "cancelled"
      // state), which this idle branch already handles as inactive.
      syncStatus === "idle" ||
      syncStatus === "complete" ||
      syncStatus === "error"
    ) {
      syncStateRef.isActive = false;

      // If logout was deferred while sync was running, trigger it now
      if (syncStateRef.deferredLogout) {
        syncStateRef.deferredLogout = false;
        logger.info("[useIPhoneSync] Sync ended, triggering deferred logout");
        if (deferredLogoutCallback) {
          void deferredLogoutCallback();
        }
      }
    }
  }, [syncStatus]);

  // Start sync operation
  const startSyncInner = useCallback(async () => {

    if (syncStateRef.deferredLogout) {
      logger.warn("[useIPhoneSync] Sync blocked - deferred logout pending");
      setError("Session expired. Please sign in again.");
      return;
    }

    if (!device) {
      logger.error("[useIPhoneSync] Cannot start sync: No device connected");

      // BACKLOG-1354: Breadcrumb when user tries to sync but no device detected
      // On Windows with drivers installed, this suggests trust/USB issue
      Sentry.addBreadcrumb({
        category: "iphone.detection",
        message: "Sync attempted with 0 devices detected",
        level: "warning",
        data: {
          platform: navigator.platform,
          hint: "No device connected when user initiated sync — possible trust dialog not shown or USB restriction",
        },
      });

      // BACKLOG-1919 (scope b): First-sync recovery nudge. Before running full
      // diagnostics, on Windows check whether the Apple driver is simply absent
      // (the common "onboarding skipped / UAC declined" case). If so, surface
      // the inline recovery prompt instead of a generic "No device connected".
      // BACKLOG-3927: the Apple Devices route reads the full state and records it, so
      // the guide shown next names the right step (not a stale or null one).
      let driverAbsent = false;
      if (isWindows && usesAppleDevicesRoute()) {
        const read = await readStoreAppleDevicesState();
        const state = read?.state ?? null;
        if (read !== null) {
          setAppleDevicesState(read.state);
          setAppleUsbDriver(read.usbDriver);
        }
        driverAbsent = state !== null && state !== "ready";
      } else if (isWindows) {
        driverAbsent = await isAppleDriverAbsent();
      }
      if (driverAbsent) {
        logger.warn(
          "[useIPhoneSync] Sync attempted but Apple driver is absent — showing recovery prompt",
        );
        setDriverMissing(true);
        const guidance = usesAppleDevicesRoute() ? STORE_DRIVER_ABSENT_GUIDANCE : DRIVER_ABSENT_GUIDANCE;
        setUserError(guidance);
        setError(guidance.title);
        return;
      }

      // BACKLOG-1582: Run diagnostics to give user actionable guidance
      try {
        type DiagnosticStep = { name: string; status: "pass" | "fail" | "skip"; error?: string };
        type DiagnosticResult = { success: boolean; steps?: DiagnosticStep[] };
        const deviceApi = window.api?.device as { runDiagnostics?: () => Promise<DiagnosticResult> } | undefined;
        if (deviceApi?.runDiagnostics) {
          const result = await deviceApi.runDiagnostics();
          if (result.success && result.steps) {
            const failedStep = result.steps.find((s: DiagnosticStep) => s.status === "fail");
            if (failedStep) {
              const guidance = mapDiagnosticToGuidance(failedStep);
              logger.info("[useIPhoneSync] Diagnostic guidance:", guidance.title);
              setUserError(guidance);
              setError(guidance.title);
              return;
            }
          }
        }
      } catch (err) {
        logger.warn("[useIPhoneSync] Diagnostic check failed (non-fatal):", err);
      }

      setError("No device connected");
      return;
    }

    const syncApi = window.api?.sync;
    if (!syncApi?.start) {
      logger.error("[useIPhoneSync] Sync API not available");
      setError("Sync service not available");
      return;
    }

    // TASK-910: Check if another sync is running before starting
    type SyncApiWithUnifiedStatus = {
      getUnifiedStatus?: () => Promise<{
        isAnyOperationRunning: boolean;
        currentOperation: string | null;
      }>;
    };
    const syncApiTyped = window.api?.sync as SyncApiWithUnifiedStatus | undefined;
    if (syncApiTyped?.getUnifiedStatus) {
      try {
        const status = await syncApiTyped.getUnifiedStatus();
        if (status.isAnyOperationRunning) {
          logger.warn("[useIPhoneSync] Sync blocked - another operation running:", status.currentOperation);
          setSyncLocked(true);
          setLockReason(status.currentOperation);
          // BACKLOG-3816: on the error screen the lock banner never shows (the failed sync's
          // progress is still set), so this refusal used to change nothing on screen. Say why.
          if (syncStatusRef.current === "error") {
            setError(SYNC_STILL_FINISHING_MESSAGE);
          }
          return;
        }
      } catch (err) {
        logger.error("[useIPhoneSync] Failed to check sync status:", err);
        // Continue with sync attempt if status check fails
      }
    }

    setSyncStatus("syncing");
    setIsStarting(false); // BACKLOG-3816: handed to main; the progress screen takes over.
    setError(null);
    setUserError(null); // TASK-2276: Clear structured error on new sync
    // BACKLOG-4115: "the device has not started sending yet" belongs to ONE run.
    // Its only other reset is passcode-entered (the first file), which a run that
    // fails before transferring never reaches, so it carried into the next run.
    setIsWaitingForPasscode(false);
    setToolSuspendedNotice(null); // BACKLOG-4002
    setAppleEncryptedBackup(false);
    setProgress({
      phase: "preparing",
      percent: 0,
      message: "Preparing to sync...",
    });

    // BACKLOG-3816: whether THIS request owns the dashboard row. If an earlier sync's row
    // is still running, registerExternalSync keeps it and this request must not end it.
    const ownsIndicatorRow = !syncOrchestrator
      .getState()
      .queue.some((item) => item.type === 'iphone' && item.external && item.status === 'running');
    // TASK-2119: Register with orchestrator so iPhone appears in unified sync UI
    syncOrchestrator.registerExternalSync('iphone');

    // BACKLOG-3816: every failed reply ends here. Before, none of these told the
    // orchestrator, and main's device-error return (where SERVICE_UNAVAILABLE lands) emits
    // no sync:error, so the dashboard row stayed "running" — the "syncing" look.
    const failStart = (message: string, errorCode?: string) => {
      setSyncStatus("error");
      setError(message);
      if (errorCode && SYNC_RETRY_COOLDOWN_CODES.has(errorCode)) armRetryCooldown();
      if (ownsIndicatorRow) {
        // BACKLOG-3885 (#2945) owns the "Last sync stopped" card: a lost connection is that
        // stopped state, not a fault. If the renderer's own disconnect handler already ended
        // the row as stopped, this later reply must not overwrite that with a plain error.
        const row = syncOrchestrator
          .getState()
          .queue.find((item) => item.type === 'iphone' && item.external && item.status === 'error');
        const errorKind = errorCode === "CONNECTION_LOST" ? 'device_disconnected' as const : row?.errorKind;
        syncOrchestrator.completeExternalSync('iphone', {
          status: 'error',
          error: row?.errorKind ? row.error : message,
          ...(errorKind ? { errorKind } : {}),
        });
      }
    };

    const startRequest = {};
    pendingStartRef.current = startRequest;
    try {
      logger.info("[useIPhoneSync] Starting sync for device:", device.udid);

      const result = await syncApi.start({
        udid: device.udid,
        forceFullBackup: false,
      });

      if (!result) {
        logger.error("[useIPhoneSync] Sync returned null result");
        failStart("Sync service returned no result");
        return;
      }

      // Result handling is done via onComplete callback
      // But we handle immediate errors here
      if (!result.success && result.error) {
        // If the error is from a cancel, treat as clean idle — not an error
        if (result.error.toLowerCase().includes("cancelled")) {
          logger.info("[useIPhoneSync] Sync was cancelled, ignoring error result");
          return;
        }
        // BACKLOG-3881: Apple-encrypted backups are not supported. The flow shows the
        // turn-it-off steps; nothing retries until the user presses Sync again.
        if (result.appleEncryptedBackup) {
          logger.info("[useIPhoneSync] iPhone backups are Apple-encrypted; showing the turn-off steps");
          setAppleEncryptedBackup(true);
        } else {
          logger.error("[useIPhoneSync] Sync failed:", result.error, { errorCode: result.errorCode });
        }
        failStart(result.error, result.errorCode);
      }
    } catch (err) {
      const errorMessage =
        err instanceof Error ? err.message : "An unexpected error occurred";
      if (errorMessage.toLowerCase().includes("cancelled") || errorMessage.toLowerCase().includes("canceled")) {
        logger.info("[useIPhoneSync] Sync was cancelled, ignoring catch error");
        return;
      }
      logger.error("[useIPhoneSync] Sync error:", errorMessage);
      failStart(errorMessage);
    } finally {
      // BACKLOG-4116: this request has its reply, whichever path it took.
      if (pendingStartRef.current === startRequest) pendingStartRef.current = null;
      if (stoppingStartRef.current === startRequest) {
        stoppingStartRef.current = null;
        setIsStopping(false);
      }
    }
  }, [device, isWindows, armRetryCooldown]);

  const startSync = useCallback(async () => {
    // BACKLOG-3816: the buttons are disabled during the hold; this is the backstop.
    if (retryAvailableAt !== null && Date.now() < retryAvailableAt) {
      logger.info("[useIPhoneSync] Sync not started - waiting for the iPhone to finish the last session");
      return;
    }
    // BACKLOG-3816: "Getting ready…" from the click until the request is handed to main or
    // refused. Cleared below when it is handed over, and by the finally on every early return.
    setIsStarting(true);
    try {
      await startSyncInner();
    } finally {
      setIsStarting(false);
    }
  }, [retryAvailableAt, startSyncInner]);

  // Cancel ongoing sync
  // BACKLOG-3816: `trigger` names the control that asked; main records it on the run.
  const cancelSync = useCallback(async (trigger: SyncCancelTrigger) => {
    logger.info("[useIPhoneSync] Cancelling sync", { trigger });
    syncStateRef.isActive = false;
    // BACKLOG-4116: only a request still awaiting its reply is still stopping in main.
    if (pendingStartRef.current !== null) {
      stoppingStartRef.current = pendingStartRef.current;
      setIsStopping(true);
    }

    try {
      const syncApi = window.api?.sync;
      if (syncApi?.cancel) {
        await syncApi.cancel(trigger);
      }
    } catch (err) {
      logger.warn("[useIPhoneSync] Cancel error (ignored):", err);
    }

    // BACKLOG-2333: Reset to the clean "idle" state — the modal renders the
    // normal start/connection screen again (as if freshly opened), with no
    // distinct "Sync Cancelled" screen. syncStateRef.isActive was already set
    // false above, so any late completion/storage IPC events are ignored by
    // their guards and land on this clean idle state (never "complete").
    setSyncStatus("idle");
    setProgress(null);
    setAppleEncryptedBackup(false);
    setError(null);
    setUserError(null); // TASK-2276: Clear structured error on cancel
    setIsWaitingForPasscode(false); // BACKLOG-4115
    setToolSuspendedNotice(null); // BACKLOG-4002
    setSyncLocked(false);
    setLockReason(null);

    // TASK-2119: Remove iPhone from orchestrator queue (cancel ≠ complete)
    syncOrchestrator.removeExternalSync('iphone');
  }, []);

  /** Reset state after user acknowledges sync completion (clicks Continue) */
  const dismissSync = useCallback(() => {
    logger.info("[useIPhoneSync] Dismissing sync result");
    setSyncStatus("idle");
    setProgress(null);
    setError(null);
    setUserError(null); // TASK-2276: Clear structured error on dismiss
    setIsWaitingForPasscode(false); // BACKLOG-4115
    setToolSuspendedNotice(null); // BACKLOG-4002
  }, []);

  /** BACKLOG-1582: Manually request trust/pairing with the detected device */
  const requestTrust = useCallback(async () => {
    const udid = needsTrustUdid;
    if (!udid) {
      logger.warn("[useIPhoneSync] No device UDID to request trust for");
      return;
    }

    logger.info("[useIPhoneSync] Requesting trust for device:", udid);
    try {
      type DeviceApiWithTrust = { requestTrust?: (udid: string) => Promise<{ success: boolean; needsTrust?: boolean; error?: string }> };
      const deviceApi = window.api?.device as DeviceApiWithTrust | undefined;
      if (deviceApi?.requestTrust) {
        const result = await deviceApi.requestTrust(udid);
        if (result.needsTrust) {
          setUserError({
            code: "TRUST_REQUESTED",
            title: "Check your iPhone",
            description: "A \"Trust This Computer?\" prompt has been sent to your iPhone.",
            actionSuggestion: "Unlock your iPhone, tap Trust, and enter your passcode.",
          });
        } else if (result.success) {
          setNeedsTrust(false);
          setNeedsTrustUdid(null);
        }
      }
    } catch (err) {
      logger.error("[useIPhoneSync] Request trust failed:", err);
    }
  }, [needsTrustUdid]);

  /**
   * BACKLOG-1919: Inline Apple-driver recovery install, invoked from the
   * "Connect Your iPhone" screen. Calls the SAME IPC used by onboarding and
   * Settings (window.api.drivers.installApple), which triggers the Windows UAC
   * admin prompt. On success it re-checks driver state and clears
   * `driverMissing` so detection/enumeration can proceed. A cancelled or failed
   * install leaves an actionable error and keeps the recovery button available.
   *
   * Telemetry: its invocation is a strong signal that onboarding failed to
   * install the driver, so we emit a Sentry event to measure how load-bearing
   * this recovery path is. No PII.
   */
  const recoverInstallDriver = useCallback(async () => {
    // BACKLOG-3927 / BACKLOG-3363: the Microsoft Store build and Windows on ARM
    // never install Apple's driver. Their screen shows the Apple Devices steps
    // instead; nothing to run here.
    if (usesAppleDevicesRoute()) {
      logger.info("[useIPhoneSync] Apple Devices route: driver install not offered");
      return;
    }
    // Telemetry: recovery install invoked → onboarding's driver step did not
    // leave the machine ready. Reused @sentry/electron/renderer (no new system).
    Sentry.captureMessage("iPhone driver recovery install invoked", {
      level: "info",
      tags: {
        component: "iphone_sync",
        recovery: "connect_screen_driver_install",
      },
    });
    Sentry.addBreadcrumb({
      category: "iphone.driver_recovery",
      message: "User invoked inline driver install from Connect-iPhone screen",
      level: "info",
    });

    setInstallDriverStatus("installing");
    setInstallDriverError(null);

    try {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const drivers = (window.api as any)?.drivers as
        | {
            installApple?: () => Promise<{
              success: boolean;
              cancelled?: boolean;
              error?: string | null;
            }>;
          }
        | undefined;

      if (!drivers?.installApple) {
        setInstallDriverStatus("error");
        setInstallDriverError("Driver installation is not available on this platform.");
        return;
      }

      const result = await drivers.installApple();

      if (result.success) {
        logger.info("[useIPhoneSync] Driver recovery install succeeded");
        // Re-check to confirm and clear the recovery prompt so enumeration
        // can proceed. If still absent (rare), keep nudging.
        const stillAbsent = await isAppleDriverAbsent();
        setDriverMissing(stillAbsent);
        setInstallDriverStatus("idle");
        setInstallDriverError(null);
      } else if (result.cancelled) {
        logger.info("[useIPhoneSync] Driver recovery install cancelled by user");
        setInstallDriverStatus("error");
        setInstallDriverError(
          "Installation was cancelled. Click Install and approve the Windows permission prompt to continue.",
        );
      } else {
        logger.error("[useIPhoneSync] Driver recovery install failed:", result.error);
        setInstallDriverStatus("error");
        setInstallDriverError(
          result.error ||
            "Installation failed. You can also install iTunes from the Microsoft Store, then reconnect your iPhone.",
        );
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "An unexpected error occurred";
      logger.error("[useIPhoneSync] Driver recovery install error:", message);
      setInstallDriverStatus("error");
      setInstallDriverError(message);
    }
  }, []);

  /** BACKLOG-3927: checklist "Check again" — re-detect, update driverMissing. */
  const recheckDriver = useCallback(async (): Promise<AppleDevicesState> => {
    const read = await readStoreAppleDevicesState();
    const state = read?.state ?? "not-installed";
    setAppleDevicesChecked(true);
    setAppleDevicesState(state);
    setAppleUsbDriver(read?.usbDriver ?? null);
    setDriverMissing(state !== "ready");
    return state;
  }, []);

  return {
    isConnected,
    device,
    syncStatus,
    progress,
    error,
    userError, // TASK-2276: Structured error for rich UI display
    appleEncryptedBackup,
    lastSyncTime,
    priorBackup, // BACKLOG-2931
    isWaitingForPasscode,
    toolSuspendedNotice, // BACKLOG-4002
    // TASK-910: Sync lock state
    syncLocked,
    lockReason,
    // BACKLOG-1582: Trust state
    needsTrust,
    needsTrustUdid,
    // BACKLOG-1620/1621: Tools missing state
    toolsMissing,
    // BACKLOG-1919: Apple-driver recovery state + action
    driverMissing,
    installDriverStatus,
    installDriverError,
    recoverInstallDriver,
    recheckDriver,
    setConnectScreenActive,
    appleDevicesState,
    // BACKLOG-3363: Windows on ARM, iPhone checking on, nothing plugged in, and no
    // answer yet. Never true with checking off: no check runs then, so it would
    // never end.
    appleDevicesCheckPending:
      enabled &&
      isWindows &&
      isWindowsArm64() &&
      !isConnected &&
      appleDevicesState === null &&
      !appleDevicesChecked,
    appleUsbDriver,
    isStarting,
    isStopping,
    retryAvailableAt,
    startSync,
    cancelSync,
    dismissSync,
    checkSyncStatus,
    requestTrust,
  };
}

/**
 * BACKLOG-1627: Map a trust error reason to user-facing guidance.
 * Called when the main process detects a trust-related error from getDeviceInfo.
 */
function mapTrustReasonToGuidance(
  reason?: "locked" | "trust_pending" | "unknown",
): UserFacingError {
  switch (reason) {
    case "locked":
      return {
        code: "DEVICE_LOCKED",
        title: "iPhone is locked",
        description: "Your iPhone needs to be unlocked before it can connect.",
        actionSuggestion: "Unlock your iPhone and tap Trust when prompted.",
      };
    case "trust_pending":
      return {
        code: "TRUST_PENDING",
        title: "Check your iPhone",
        description: "A \"Trust This Computer?\" dialog is waiting on your iPhone.",
        actionSuggestion: "Tap Trust on your iPhone to allow syncing.",
      };
    default:
      return {
        code: "TRUST_NEEDED",
        title: "Tap Trust on your iPhone",
        description: "Your iPhone was detected but needs to trust this computer before syncing.",
        actionSuggestion: "Unlock your iPhone and tap Trust when prompted. If no prompt appears, try disconnecting and reconnecting.",
      };
  }
}

/**
 * BACKLOG-1582: Map a failed diagnostic step to user-facing guidance.
 */
function mapDiagnosticToGuidance(
  failedStep: { name: string; error?: string },
): UserFacingError {
  switch (failedStep.name) {
    case "libimobiledevice_check":
      return {
        code: "MISSING_DRIVERS",
        title: "Apple drivers not installed",
        description: "Your computer needs Apple's tools to communicate with your iPhone.",
        actionSuggestion: installAppleToolsSuggestion(),
      };
    case "device_enumeration":
      return {
        code: "NO_DEVICE_DETECTED",
        title: "iPhone not detected",
        description: "Apple tools are installed but no iPhone was found. Make sure your phone is unlocked and connected via USB.",
        actionSuggestion: "Unlock your iPhone, tap \"Trust This Computer\" if prompted, and try a different USB cable or port.",
      };
    case "device_info":
      return {
        code: "DEVICE_INFO_FAILED",
        title: "Cannot communicate with iPhone",
        description: "Your iPhone is connected but not responding. It may need to be trusted or unlocked.",
        actionSuggestion: "Unlock your iPhone and tap \"Trust This Computer\" when prompted. If that doesn't work, try disconnecting and reconnecting.",
      };
    default:
      return {
        code: "DETECTION_FAILED",
        title: "Device detection failed",
        description: failedStep.error || "An unexpected error occurred while checking for connected devices.",
        actionSuggestion: "Try disconnecting and reconnecting your iPhone, or restart the app.",
      };
  }
}

export default useIPhoneSync;
