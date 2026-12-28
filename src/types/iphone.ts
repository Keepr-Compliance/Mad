/**
 * iPhone/iOS Device Types for Windows PC connectivity
 * Used for USB-based device detection and backup sync
 */

// BACKLOG-2907: the prior-backup signal is produced in the main process and
// crosses IPC, so its type lives with the other IPC surface types. Type-only
// import — erased at build, same pattern as `src/window.d.ts`.
import type { PriorBackupState, SyncCancelTrigger } from "../../electron/types/ipc/window-api-platform";

export type { PriorBackupState };

// ============================================
// iOS DEVICE TYPES
// ============================================

export interface iOSDevice {
  udid: string;
  name: string;
  productType: string;
  productVersion: string;
  serialNumber: string;
  isConnected: boolean;
}

/**
 * BACKLOG-1627: Reason why a device needs trust.
 * Used across IPC boundaries for typed trust error handling.
 */
export type TrustErrorReason = "locked" | "trust_pending" | "unknown";

/**
 * BACKLOG-3927 (Microsoft Store build): Apple Devices readiness, in the order
 * the user has to fix it. Mirrors AppleDevicesState in
 * electron/services/appleDriverService.ts.
 */
export type AppleDevicesState =
  | "not-installed"
  | "not-running"
  | "msi-service-stopped"
  | "usb-driver-missing"
  | "ready";

/**
 * BACKLOG-3927: the iPhone's USB driver as the main-process probe saw it.
 * "no-device" = no iPhone plugged in, so the driver could not be checked.
 * Mirrors AppleUsbDriverState in electron/services/appleDevicesProbe.ts.
 */
export type AppleUsbDriverState = "bound" | "missing" | "no-device";

// ============================================
// BACKUP TYPES
// ============================================

export interface BackupProgress {
  phase: "preparing" | "backing_up" | "extracting" | "storing" | "complete" | "error";
  percent: number;
  currentFile?: string;
  totalFiles?: number;
  processedFiles?: number;
  bytesProcessed?: number;
  totalBytes?: number;
  message?: string;
  /** Estimated total backup size in bytes (based on device storage) */
  estimatedTotalBytes?: number;
  /**
   * BACKLOG-2907: what the host established about a prior backup for this device.
   *
   * Absent when the payload comes from a main process that predates this field —
   * consumers must treat absent as `"unknown"` and render nothing, never as
   * "first sync".
   */
  priorBackup?: PriorBackupState;
  /**
   * BACKLOG-3416: the unit index (into `BYTE_UNITS`, `utils/transferByteUnit.ts`)
   * the transferred-bytes readout is shown in for this whole sync — 2 = MB,
   * 3 = GB, never lower.
   *
   * Decided by `useIPhoneSync` on the sync's first non-zero `bytesProcessed` and
   * carried on every later progress update of the same sync. Undefined until
   * bytes have moved. It lives on the sync's state rather than in the component
   * so it survives the modal being minimized and reopened. Every new sync
   * replaces the progress object, which is what resets it.
   */
  displayUnitIndex?: number;
}

export interface BackupResult {
  success: boolean;
  error?: string;
  messagesCount?: number;
  contactsCount?: number;
}

// ============================================
// SYNC STATUS TYPES
// ============================================

// BACKLOG-2333: A user-initiated cancel resets the modal to the clean "idle"
// state (the normal start screen) rather than surfacing a distinct "cancelled"
// terminal screen. The late-completion guards (syncStateRef.isActive) in
// useIPhoneSync keep a late complete/storage event after cancel from flipping
// the reset back to "complete". (Revises BACKLOG-2328, which added a now-removed
// "cancelled" state that stranded the modal on a blank screen upon reopen.)
export type SyncStatus = "idle" | "syncing" | "complete" | "error";

/**
 * Sync lock state for preventing concurrent sync operations
 * TASK-910: Created for sync lock UI
 */
export interface SyncLockState {
  /** Whether a sync operation is currently running */
  syncLocked: boolean;
  /** Human-readable description of the current operation */
  lockReason: string | null;
}

// ============================================
// COMPONENT PROP TYPES
// ============================================

export interface ConnectionStatusProps {
  isConnected: boolean;
  device: iOSDevice | null;
  onSyncClick: () => void;
  /** Last sync timestamp (from backup status) */
  lastSyncTime?: Date | null;
  /**
   * BACKLOG-2931: whether a usable prior backup is on this computer — the same value
   * the progress banner uses (BACKLOG-2907). Drives the first-sync / incremental
   * sentence; `"unknown"` (the default) shows neither.
   */
  priorBackup?: PriorBackupState;
  /**
   * BACKLOG-1919: Whether the Apple Mobile Device Support driver is missing
   * while no device is detected (Windows). When true, the disconnected view
   * shows an inline one-click install button instead of silent "Connect your
   * iPhone" text, giving the user an on-screen recovery path.
   */
  driverMissing?: boolean;
  /** BACKLOG-1919: Invoke the inline driver install (triggers the UAC prompt). */
  onInstallDriver?: () => void;
  /** BACKLOG-1919: Whether the inline driver install is currently running. */
  isInstallingDriver?: boolean;
  /** BACKLOG-1919: Error message from a failed/cancelled inline driver install. */
  driverInstallError?: string | null;
  /**
   * BACKLOG-3927: the Apple Devices route (`usesAppleDevicesRoute()`): the
   * Microsoft Store build, and any build on Windows on ARM (BACKLOG-3363). When
   * setup is unfinished, the disconnected view shows the Apple Devices checklist
   * instead of an Install button (Keepr installs no driver there).
   */
  isStoreBuild?: boolean;
  /** BACKLOG-3927: re-detect Apple Devices; resolves with the new state. */
  onRecheckDriver?: () => Promise<AppleDevicesState>;
  /** BACKLOG-3927: Apple Devices route — the Apple Devices state last detected. */
  appleDevicesState?: AppleDevicesState | null;
  /** BACKLOG-3363: Windows on ARM — the first Apple Devices check has not answered yet. */
  appleDevicesCheckPending?: boolean;
  /** BACKLOG-3927: Apple Devices route — the iPhone's USB driver as last probed (null = not probed). */
  appleUsbDriver?: AppleUsbDriverState | null;
  /** BACKLOG-3816: the sync request is being prepared — the button shows "Getting ready…". */
  isStarting?: boolean;
  /** BACKLOG-4116: a cancelled sync is still stopping — the button is disabled. */
  isStopping?: boolean;
  /** BACKLOG-3816: epoch ms until which the Sync button stays disabled (hold after a failure). */
  retryAvailableAt?: number | null;
}

export interface DeviceInfoProps {
  device: iOSDevice;
}

export interface SyncProgressProps {
  progress: BackupProgress;
  onCancel?: () => void;
  /** Whether the sync is waiting for the user to enter their iPhone passcode */
  isWaitingForPasscode?: boolean;
  /**
   * BACKLOG-4002 (Windows): the backup tool is suspended. When set, this notice is shown
   * IN PLACE OF both the amber "please don't disconnect or cancel" panel and the gray
   * "keep your iPhone connected" panel. Cancel stays.
   */
  toolSuspendedNotice?: UserFacingError | null;
}

// ============================================
// USER-FACING ERROR TYPES (TASK-2276)
// ============================================

/**
 * Structured error for user-facing display.
 * Contains actionable information (title, description, suggestion)
 * instead of raw technical error messages.
 */
export interface UserFacingError {
  title: string;
  description: string;
  actionSuggestion: string;
  /** Error code for programmatic handling */
  code: string;
}

// ============================================
// HOOK RETURN TYPES
// ============================================

export interface UseIPhoneSyncReturn {
  isConnected: boolean;
  device: iOSDevice | null;
  syncStatus: SyncStatus;
  progress: BackupProgress | null;
  error: string | null;
  /** TASK-2276: Structured error for rich UI display (title + description + suggestion) */
  userError: UserFacingError | null;
  /** BACKLOG-3881: the last sync stopped because this iPhone's backups are Apple-encrypted. */
  appleEncryptedBackup: boolean;
  /** Last sync time for this device (from backup status) */
  lastSyncTime: Date | null;
  /** BACKLOG-2931: usable prior backup on this computer, read on connect. See ConnectionStatusProps. */
  priorBackup?: PriorBackupState;
  /** Whether the sync is waiting for the user to enter their iPhone passcode */
  isWaitingForPasscode: boolean;
  /** BACKLOG-4002 (Windows): the backup tool is suspended. See SyncProgressProps. */
  toolSuspendedNotice?: UserFacingError | null;
  /** Whether another sync operation is running (TASK-910) */
  syncLocked: boolean;
  /** Human-readable description of the blocking operation (TASK-910) */
  lockReason: string | null;
  /** BACKLOG-1582: Whether a device is visible but needs trust */
  needsTrust: boolean;
  /** BACKLOG-1582: UDID of the device that needs trust */
  needsTrustUdid: string | null;
  /** BACKLOG-1620/1621: Whether libimobiledevice tools are missing (iTunes not installed) */
  toolsMissing: boolean;
  /**
   * BACKLOG-1919: Whether the Apple Mobile Device Support driver is absent while
   * no device is detected (Windows only). Distinct from `toolsMissing` — this is
   * the "driver silently never installed / install was skipped or declined" case
   * that previously left the user stuck on "Connect Your iPhone" with no guidance.
   */
  driverMissing: boolean;
  /**
   * BACKLOG-1919: Status of an in-progress inline driver recovery install
   * triggered from the Connect-iPhone screen.
   */
  installDriverStatus: "idle" | "installing" | "error";
  /** BACKLOG-1919: Error from a failed/cancelled inline driver recovery install. */
  installDriverError: string | null;
  /**
   * BACKLOG-1919: Run the inline driver recovery install (triggers the UAC admin
   * prompt via window.api.drivers.installApple). On success, re-checks driver
   * state and clears `driverMissing` so device enumeration/sync can proceed.
   */
  recoverInstallDriver: () => Promise<void>;
  /**
   * BACKLOG-3927: re-check Apple Devices (checklist "Check again") and
   * update `driverMissing`. Resolves with the new state.
   */
  recheckDriver: () => Promise<AppleDevicesState>;
  /**
   * BACKLOG-3927: the Connect-iPhone screen reports whether it is shown. The Apple
   * Devices route's periodic / focus Apple Devices re-check runs only while it is.
   */
  setConnectScreenActive: (active: boolean) => void;
  /** BACKLOG-3927: Apple Devices route — the Apple Devices state last detected (null when not on that route). */
  appleDevicesState: AppleDevicesState | null;
  /**
   * BACKLOG-3363: Windows on ARM with iPhone checking on and no iPhone: the first
   * Apple Devices check has not answered yet. Absent reads as false.
   */
  appleDevicesCheckPending?: boolean;
  /** BACKLOG-3927: Apple Devices route — the iPhone's USB driver as last probed (null = not probed). */
  appleUsbDriver: AppleUsbDriverState | null;
  /**
   * BACKLOG-3816: a Sync / Try Again request is being prepared and has not yet been
   * handed to the main process or refused. The buttons show "Getting ready…".
   */
  isStarting: boolean;
  /**
   * BACKLOG-4116: Cancel was pressed while the sync's start request was still awaiting its
   * reply; main refuses a new start until that request returns. Sync / Try Again stay
   * disabled until then. Optional because several test doubles of the context predate it.
   */
  isStopping?: boolean;
  /**
   * BACKLOG-3816: epoch ms until which Sync / Try Again stay disabled, because the
   * last sync ended with the connection dropping or the phone's backup service
   * refusing (`CONNECTION_LOST`, `SERVICE_UNAVAILABLE`, or a disconnect). `null` = no hold.
   * Lives in the hook (App-root provider), so it survives closing and reopening the modal.
   */
  retryAvailableAt: number | null;
  startSync: () => Promise<void>;
  /** BACKLOG-3816: `trigger` names the on-screen control that asked for the cancel. */
  cancelSync: (trigger: SyncCancelTrigger) => Promise<void>;
  /** Reset state after user acknowledges sync completion */
  dismissSync: () => void;
  /**
   * Refresh the sync lock status (TASK-910).
   * BACKLOG-1773: Resolves `true` when the status was read successfully and
   * `false` when the sync IPC is unavailable, so the poll loop can back off.
   */
  checkSyncStatus: () => Promise<boolean>;
  /** BACKLOG-1582: Manually request trust/pairing with a device */
  requestTrust: () => Promise<void>;
}
