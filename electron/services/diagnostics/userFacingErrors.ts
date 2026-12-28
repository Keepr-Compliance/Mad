/**
 * User-Facing Error Message Formatters (TASK-2276)
 *
 * Generates structured, actionable error messages for sync and disk failures.
 * These messages are displayed to the user via the enriched error event payload.
 *
 * Each formatter returns a UserFacingError with:
 * - title: Short heading for the error
 * - description: Detailed explanation with specific numbers where available
 * - actionSuggestion: What the user should do to resolve the issue
 * - code: Programmatic error code for UI handling
 *
 * IMPORTANT: Messages must NEVER include technical details (stack traces, error codes).
 * Technical details go to Sentry via Phase 1 diagnostic tasks.
 */
import { BACKUP_WATCHDOG_NO_PROGRESS_TIMEOUT_MS, IPHONE_QUERY_TIMEOUT_MS } from "../iphoneToolLimits";

export interface UserFacingError {
  title: string;
  description: string;
  actionSuggestion: string;
  /** Error code for programmatic handling */
  code: UserErrorCode;
}

export type UserErrorCode =
  | "INSUFFICIENT_DISK_SPACE"
  /**
   * BACKLOG-2925: distinct from INSUFFICIENT_DISK_SPACE on purpose. That code asserts
   * a comparison was made and came out short; this one says no comparison was
   * possible. Collapsing them would make the app claim knowledge it does not have,
   * which is the defect this code exists to end.
   */
  | "BACKUP_SIZE_UNKNOWN"
  | "DEVICE_NO_ANSWER"
  | "MISSING_DRIVERS"
  | "DRIVER_SERVICE_STOPPED"
  | "DEVICE_NOT_DETECTED"
  /** BACKLOG-3953: an iPhone tool never started (Windows). See iphoneToolBlock.ts. */
  | "SECURITY_SOFTWARE_BLOCKED"
  /** BACKLOG-3996: a short iPhone query did not answer within its time limit. */
  | "IPHONE_TOOL_TIMEOUT"
  /** BACKLOG-4002: every thread of the running backup tool is suspended (Windows). A live notice, not an error. */
  | "IPHONE_TOOL_SUSPENDED"
  /** BACKLOG-4002: the backup made no progress for the watchdog's limit and was stopped. */
  | "BACKUP_TIMEOUT"
  | "SYNC_FAILED";

/**
 * Format a human-readable size string from megabytes.
 * Shows GB for values >= 1024 MB, otherwise MB.
 */
function formatSize(mb: number): string {
  if (mb >= 1024) {
    return `${(mb / 1024).toFixed(1)}GB`;
  }
  return `${Math.round(mb)}MB`;
}

/**
 * Format error for insufficient disk space.
 * Includes the actual available and required amounts so the user
 * knows exactly how much space to free.
 */
export function formatDiskSpaceError(
  availableMB: number,
  requiredMB: number,
): UserFacingError {
  const availableStr = formatSize(availableMB);
  const requiredStr = formatSize(requiredMB);

  return {
    title: "Insufficient Disk Space",
    description: `iPhone sync requires at least ${requiredStr} of free space. You currently have ${availableStr} available.`,
    actionSuggestion:
      "Free up disk space by deleting unnecessary files, then try syncing again.",
    code: "INSUFFICIENT_DISK_SPACE",
  };
}

/**
 * BACKLOG-2925: the size of the coming backup could not be established, so whether it
 * fits cannot be established either.
 *
 * The description says "couldn't work out" and NEVER a number. On 2026-08-27 the app
 * told the founder "Disk space check passed: 15 GB available" for a backup that had
 * measured 58.8 GB, because an unmeasurable size arrived as `0` and cleared the bar.
 * A message here that named any figure would repeat that in words.
 *
 * The remedy is stated in the DESCRIPTION rather than only in `actionSuggestion`,
 * because `actionSuggestion` currently reaches no pixel: `IPhoneSyncFlow.tsx` renders
 * the plain `error` string, and the orchestrator emits `userError.description` as
 * that string. The structured fields are carried for the UI that will use them.
 */
export function formatUnknownBackupSizeError(): UserFacingError {
  return {
    title: "Couldn't check there's room for this backup",
    description:
      "Keepr couldn't work out how big this iPhone backup will be, so it can't tell whether it fits on this computer — and it won't start a sync it can't check. Unlock your iPhone, leave it connected and tap Trust if asked, then try again.",
    actionSuggestion:
      "Unlock your iPhone and keep it plugged in, then sync again. If it keeps happening, reconnect the cable and free up disk space before retrying.",
    code: "BACKUP_SIZE_UNKNOWN",
  };
}

/**
 * BACKLOG-4124: the backup size is unknown because the iPhone never answered the size
 * query (the tool exited 0 with no output). No Trust prompt is involved: the connection
 * was made and the phone did not reply. The remedy is in the description because the
 * screen renders the plain error string.
 */
export function formatDeviceNoAnswerError(): UserFacingError {
  return {
    title: "Your iPhone didn't answer",
    description:
      "Your iPhone didn't answer when Keepr checked the backup size, so the sync didn't start. Unlock it, unplug and replug it, then try again.",
    actionSuggestion: "Unlock your iPhone, unplug it and plug it back in, then sync again.",
    code: "DEVICE_NO_ANSWER",
  };
}

/**
 * Format error for missing Apple Mobile Device Support drivers (Windows only).
 * Directs user to install via Settings > Sync Tools.
 */
export function formatMissingDriversError(): UserFacingError {
  return {
    title: "Sync Tools Not Installed",
    description:
      "iPhone sync requires Apple Mobile Device Support drivers which are not currently installed on your computer.",
    actionSuggestion:
      "Go to Settings and click 'Install Sync Tools' to set up the required drivers.",
    code: "MISSING_DRIVERS",
  };
}

/**
 * Format error for Apple Mobile Device Service installed but not running.
 * Suggests restart or repair via Settings.
 */
export function formatDriverServiceStoppedError(): UserFacingError {
  return {
    title: "Sync Service Not Running",
    description:
      "Apple Mobile Device Service is installed but not currently running. This is required for iPhone detection.",
    actionSuggestion:
      "Restart your computer, or go to Settings > Sync Tools to repair the installation.",
    code: "DRIVER_SERVICE_STOPPED",
  };
}

/**
 * BACKLOG-3927 / BACKLOG-3363 (Microsoft Store build, and any build on Windows
 * on ARM): Apple Devices is not installed. Neither has an "Install Sync Tools"
 * button or installs a driver.
 * DRAFT TEXT — OPEN QUESTION on BACKLOG-3927.
 */
export function formatStoreAppleDevicesMissingError(): UserFacingError {
  return {
    title: "Apple Devices Not Installed",
    description:
      "iPhone sync needs Apple's free Apple Devices app, which isn't installed on this computer.",
    actionSuggestion:
      "Install Apple Devices from the Microsoft Store, open it once, then sync again.",
    code: "MISSING_DRIVERS",
  };
}

/**
 * BACKLOG-3927: Apple Devices is installed (any build) but its
 * iPhone support is not running. DRAFT TEXT — OPEN QUESTION on BACKLOG-3927.
 */
export function formatStoreAppleDevicesNotRunningError(): UserFacingError {
  return {
    title: "Apple Devices Not Running",
    description:
      "Apple Devices is installed, but its iPhone support isn't running yet.",
    actionSuggestion:
      "Open the Apple Devices app once, keep your iPhone plugged in, then sync again.",
    code: "DRIVER_SERVICE_STOPPED",
  };
}

/**
 * BACKLOG-3927 (Microsoft Store build): Apple's MSI (installed outside Keepr)
 * is present but its Windows service is stopped. The Store build has no
 * Repair button and the user may not have Apple Devices, so the text names
 * neither. DRAFT TEXT — OPEN QUESTION on BACKLOG-3927.
 */
export function formatMsiServiceStoppedNeutralError(): UserFacingError {
  return {
    title: "Apple Mobile Device Service Not Running",
    description:
      "Apple Mobile Device Support is installed, but its Windows service isn't running. iPhone detection needs it.",
    actionSuggestion:
      "Restart your computer. If that doesn't help, reinstall the Apple software you already use for your iPhone, then sync again.",
    code: "DRIVER_SERVICE_STOPPED",
  };
}

/**
 * Format error for iPhone not detected via USB.
 * Provides step-by-step troubleshooting instructions.
 */
export function formatDeviceNotDetectedError(): UserFacingError {
  return {
    title: "iPhone Not Detected",
    description:
      "No iPhone was found connected to your computer. Make sure your iPhone is plugged in via USB and that you've tapped 'Trust' on the device.",
    actionSuggestion:
      "1. Check your USB cable connection\n2. Look for a 'Trust This Computer?' prompt on your iPhone\n3. If prompted, tap 'Trust' and enter your passcode",
    code: "DEVICE_NOT_DETECTED",
  };
}

/**
 * Format a generic sync failure error.
 * Used as a fallback when the specific failure reason is unknown.
 *
 * @param message - Optional detail message (should not contain technical info)
 */
export function formatSyncFailedError(message?: string): UserFacingError {
  return {
    title: "Sync Failed",
    description: message
      ? `iPhone sync could not be completed: ${message}`
      : "iPhone sync could not be completed due to an unexpected error.",
    actionSuggestion:
      "Try disconnecting and reconnecting your iPhone, then attempt the sync again. If the problem persists, restart the application.",
    code: "SYNC_FAILED",
  };
}

/**
 * BACKLOG-3953: the last line of a message that asks the user to fix something on their
 * own computer. Founder requirement (2026-10-15), verbatim.
 */
export const SUPPORT_CLOSING_LINE = "If this keeps happening, contact support.";

/**
 * BACKLOG-3953: an iPhone tool never started on Windows — a required file is gone from
 * the tools folder, or Windows refused to launch it (iphoneToolBlock.ts). Shown ONLY on
 * that signal; a tool that started and then failed never produces this message.
 *
 * `actionSuggestion` holds the numbered steps, one per line, and ends with
 * SUPPORT_CLOSING_LINE; the sync screen renders it line by line for this code.
 *
 * @param keeprFolder - the install folder to add as an exception, when known
 */
export function formatToolBlockedError(keeprFolder?: string | null): UserFacingError {
  const steps = [
    "Open your antivirus program.",
    "Open its Quarantine list.",
    "Restore Keepr's files from there.",
    keeprFolder
      ? `Add an exception for the Keepr folder: ${keeprFolder}`
      : "Add an exception for the Keepr folder.",
    "Close Keepr and open it again.",
  ];
  return {
    title: "Your antivirus blocked Keepr's iPhone tools",
    description:
      "Security software on this computer blocked one of the tools Keepr uses to connect to your iPhone.",
    actionSuggestion: [...steps.map((step, i) => `${i + 1}. ${step}`), SUPPORT_CLOSING_LINE].join("\n"),
    code: "SECURITY_SOFTWARE_BLOCKED",
  };
}

/** BACKLOG-4002: "1. step" lines, then the support line (SR R5: one join for every steps message). */
function numberedSteps(steps: string[]): string {
  return [...steps.map((step, i) => `${i + 1}. ${step}`), SUPPORT_CLOSING_LINE].join("\n");
}

/** BACKLOG-3953 / 4002: the folder step, with the folder when it is known. */
function folderExceptionStep(keeprFolder?: string | null): string {
  return keeprFolder
    ? `Add an exception for the Keepr folder: ${keeprFolder}`
    : "Add an exception for the Keepr folder.";
}

/**
 * BACKLOG-4002: the step for an antivirus alert. Never "allow it": in the founder's
 * security software the alert's own exception button quarantined the installer (PC
 * test on BACKLOG-3996). A folder exception added by hand was the safe route.
 */
function antivirusAlertStep(keeprFolder?: string | null): string {
  return keeprFolder
    ? `If your antivirus is showing an alert about Keepr, open your antivirus program and add an exception for the Keepr folder: ${keeprFolder}`
    : "If your antivirus is showing an alert about Keepr, open your antivirus program and add an exception for the Keepr folder.";
}

const WATCHDOG_MINUTES = Math.round(BACKUP_WATCHDOG_NO_PROGRESS_TIMEOUT_MS / 60_000);
const QUERY_TIMEOUT_SECONDS = Math.round(IPHONE_QUERY_TIMEOUT_MS / 1000);

/**
 * BACKLOG-3996: a short iPhone query (the storage query or the backup-encryption check
 * before a sync) did not answer within its time limit and was stopped.
 *
 * Shown ONLY on that query's timed-out marker. Never for a watchdog stop
 * (BACKUP_TIMEOUT, which has its own message below), a device that would not start its
 * backup service (SERVICE_UNAVAILABLE), a passcode cancel, or a tool that never started
 * (SECURITY_SOFTWARE_BLOCKED). Security software is offered as one possible cause, not
 * a verdict.
 *
 * BACKLOG-4002: the description no longer says Keepr "stopped waiting for your iPhone"
 * (it blamed the phone), and step 2 no longer says "choose to allow it" (see
 * antivirusAlertStep). The seconds come from IPHONE_QUERY_TIMEOUT_MS.
 *
 * "Wait a moment" is deliberate: a sync started again at once is refused for 5 seconds.
 *
 * @param keeprFolder - the install folder to add as an exception (Windows), when known
 */
export function formatIphoneToolTimeoutError(keeprFolder?: string | null): UserFacingError {
  return {
    title: "This is taking longer than expected",
    description: `Keepr's iPhone check did not finish within ${QUERY_TIMEOUT_SECONDS} seconds, so Keepr stopped it. Sometimes security software pauses Keepr's iPhone tools while it checks them.`,
    actionSuggestion: numberedSteps([
      "Make sure your iPhone is unlocked and still connected.",
      antivirusAlertStep(keeprFolder),
      "Wait a moment, then select Try Again.",
    ]),
    code: "IPHONE_TOOL_TIMEOUT",
  };
}

/**
 * BACKLOG-4002: every thread of the running backup tool is suspended, and it has printed
 * nothing for over a minute. Shown on the sync screen IN PLACE OF the "please don't
 * cancel" panel while that lasts, and taken down as soon as the tool runs again. The
 * backup is not stopped: the user may release it in the antivirus, and Cancel ends a
 * suspended tool at once.
 *
 * @param keeprFolder - the install folder to add as an exception (Windows), when known
 */
export function formatToolSuspendedNotice(keeprFolder?: string | null): UserFacingError {
  return {
    title: "Your antivirus may have paused the backup",
    description:
      "Something on this computer, usually antivirus software, has paused the tool Keepr uses to back up your iPhone. The backup cannot continue while it is paused.",
    actionSuggestion: numberedSteps([
      "Open your antivirus program.",
      "If any Keepr files are in its Quarantine list, restore them.",
      folderExceptionStep(keeprFolder),
      "If the backup does not continue within a minute, select Cancel, then Try Again.",
    ]),
    code: "IPHONE_TOOL_SUSPENDED",
  };
}

/**
 * BACKLOG-4002: the backup made no progress for the watchdog's limit and was stopped
 * (BACKUP_TIMEOUT). Never the IPHONE_TOOL_TIMEOUT message (BACKLOG-3996 SR R7).
 *
 * Two variants. `toolSuspendedAtTimeout` means the suspended notice was SHOWING when the
 * watchdog fired (SR R7) — not that a suspension happened at some point in the run, so a
 * short scan at minute 3 followed by a device that never sends does not get the
 * antivirus copy. `platform` is a parameter, never read here, so the text is the same
 * on every CI runner.
 */
export function formatBackupWatchdogError(opts: {
  toolSuspendedAtTimeout: boolean;
  keeprFolder?: string | null;
  platform: string;
}): UserFacingError {
  if (opts.toolSuspendedAtTimeout) {
    return {
      title: "Your antivirus may have paused the backup",
      description: `Something on this computer, usually antivirus software, paused the tool Keepr uses to back up your iPhone. The backup made no progress for ${WATCHDOG_MINUTES} minutes, so Keepr stopped it.`,
      actionSuggestion: numberedSteps([
        "Open your antivirus program.",
        "If any Keepr files are in its Quarantine list, restore them.",
        folderExceptionStep(opts.keeprFolder),
        "Select Try Again.",
      ]),
      code: "BACKUP_TIMEOUT",
    };
  }
  const steps = ["Unlock your iPhone and keep it unlocked and connected until the sync finishes."];
  if (opts.platform === "win32") steps.push(antivirusAlertStep(opts.keeprFolder));
  steps.push("Select Try Again.");
  return {
    title: "The backup stopped making progress",
    description: `The backup made no progress for ${WATCHDOG_MINUTES} minutes, so Keepr stopped it.`,
    actionSuggestion: numberedSteps(steps),
    code: "BACKUP_TIMEOUT",
  };
}
