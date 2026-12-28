/**
 * Apple Driver Service
 *
 * Detects and installs Apple Mobile Device Support drivers on Windows.
 * These drivers are required for USB communication with iPhones.
 *
 * The drivers are bundled with the app but only installed with user consent.
 */

// BACKLOG-3806: every Apple installer is checked before Windows runs it.
import { powershellPath, verifyAppleSignature } from "./appleInstallerSignature";
import { exec, execFile, spawn } from "child_process";
import { promisify } from "util";
import path from "path";
import fs from "fs";
import { app } from "electron";
import log from "electron-log";
import * as Sentry from "@sentry/electron/main";
import { appleInstallerAllowed, isHostWindowsArm64 } from "./appleDriverPolicy";
import { mainNetFetch } from "./mainNetFetch";
import { getAppleDriverSource, isStoreBuild } from "./distributionChannelService";
import {
  probeAppleDevices,
  probeUsbmux,
  type AppleUsbDriverState,
} from "./appleDevicesProbe";
import {
  APPLE_DEVICES_STORE_URL,
  APPLE_DEVICES_WEB_URL,
} from "../utils/distributionChannel";

const execAsync = promisify(exec);
const execFileAsync = promisify(execFile);

// Apple iTunes download URL (contains the drivers we need)
const ITUNES_DOWNLOAD_URL = "https://www.apple.com/itunes/download/win64";

// Directory to store downloaded drivers
function getDownloadedDriversPath(): string {
  return path.join(app.getPath("userData"), "apple-drivers");
}

/**
 * BACKLOG-3927: where Apple Mobile Device Support stands, in the order the user
 * has to fix it.
 */
export type AppleDevicesState =
  | "not-installed" // neither Apple Devices nor Apple's MSI
  | "not-running" // Apple Devices present, Apple Mobile Device Support not answering
  | "msi-service-stopped" // only Apple's MSI present, its Windows service stopped
  | "usb-driver-missing" // iPhone plugged in but not on Apple's USB driver
  | "ready";

export interface AppleDevicesStatus {
  state: AppleDevicesState;
  packageInstalled: boolean;
  /**
   * The process as probed. On Windows on ARM it can be true while `state` is
   * "not-installed" (BACKLOG-3363: see `processCounts` in checkAppleDrivers).
   */
  amdsRunning: boolean;
  /** null when not asked (the process check already answered). */
  usbmuxReachable: boolean | null;
  usbDriver: AppleUsbDriverState;
}

/** Which route made Apple Mobile Device Support available. */
export type AppleDriverInstalledVia = "msi" | "apple-devices";

/**
 * Status of Apple drivers on the system
 */
export interface AppleDriverStatus {
  /** Whether Apple Mobile Device Support is installed */
  isInstalled: boolean;
  /** Version of installed drivers, if available */
  version: string | null;
  /** Whether the Apple Mobile Device Service is running */
  serviceRunning: boolean;
  /** Error message if check failed */
  error: string | null;
  /** BACKLOG-3927: msi (registry / Common Files / service) or apple-devices (Store build). */
  installedVia?: AppleDriverInstalledVia | null;
  /** BACKLOG-3927: set (true) only when a QA source override narrowed this check; absent otherwise. */
  sourceOverridden?: true;
  /** BACKLOG-3927: present when the Apple Devices probe ran (MSI route not running). */
  appleDevices?: AppleDevicesStatus;
  /**
   * BACKLOG-3363: Windows on ARM only. What Apple's x64 installer left on this
   * PC. It never counts as installed there; kept for the log and the support
   * ticket, because its service can still hold the port Apple Devices uses.
   */
  armAppleInstaller?: { registered: boolean; serviceRunning: boolean };
}

/** BACKLOG-3927: derive the state. Exported for tests. */
export function appleDevicesState(
  installed: boolean,
  running: boolean,
  usbDriver: AppleUsbDriverState,
  installedVia: AppleDriverInstalledVia | null = "apple-devices",
): AppleDevicesState {
  if (!installed) return "not-installed";
  if (!running) return installedVia === "msi" ? "msi-service-stopped" : "not-running";
  if (usbDriver === "missing") return "usb-driver-missing";
  return "ready";
}

/**
 * Result of driver installation attempt
 */
export interface DriverInstallResult {
  success: boolean;
  error: string | null;
  /** Whether a reboot is required */
  rebootRequired: boolean;
  /** Whether the user cancelled the installation (e.g., declined UAC) */
  cancelled?: boolean;
}

/**
 * Comprehensive driver diagnostics for display in Settings UI.
 * Consumed by TASK-2277 (Sync Tools UI).
 */
export interface DriverDiagnostics {
  isInstalled: boolean;
  version: string | null;
  serviceRunning: boolean;
  bundledDriverAvailable: boolean;
  lastError: string | null;
  lastCheckTimestamp: string;
}

/** Classification of driver install failure reasons */
export type DriverFailureReason =
  | "insufficient_storage"
  | "permissions_denied"
  | "network_error"
  | "extraction_failed"
  | "msi_not_found"
  | "signature_invalid"
  | "user_cancelled"
  | "unknown";

/**
 * Classify the reason for a driver installation failure.
 * Used for Sentry tagging and user-facing error messages (TASK-2276).
 */
export function classifyInstallFailure(
  result: DriverInstallResult,
  msiPath: string | null,
): DriverFailureReason {
  if (result.cancelled) return "user_cancelled";
  if (!msiPath) return "msi_not_found";
  if (result.error?.includes("1603")) return "permissions_denied";
  if (result.error?.includes("disk") || result.error?.includes("space"))
    return "insufficient_storage";
  return "unknown";
}

/**
 * Report a driver installation failure to Sentry with classification and context.
 * Does not report on non-Windows platforms (drivers are N/A on macOS).
 */
function reportInstallFailure(
  result: DriverInstallResult,
  msiPath: string | null,
): void {
  if (process.platform !== "win32") return;

  const reason = classifyInstallFailure(result, msiPath);
  Sentry.captureMessage("Apple driver installation failed", {
    level: reason === "user_cancelled" ? "info" : "error",
    tags: {
      component: "apple_driver",
      platform: "win32",
      failureReason: reason,
    },
    extra: {
      error: result.error,
      rebootRequired: result.rebootRequired,
      msiPathAvailable: !!msiPath,
    },
  });
}

/**
 * Get comprehensive driver diagnostics for display in Settings.
 * Called by TASK-2277 (Sync Tools UI).
 */
export async function getDriverDiagnostics(): Promise<DriverDiagnostics> {
  const status = await checkAppleDrivers();
  const hasBundled = hasBundledDrivers();

  Sentry.addBreadcrumb({
    category: "diagnostics.driver",
    message: `Driver check: installed=${status.isInstalled}, service=${status.serviceRunning}`,
    level: "info",
    data: { ...status, bundledAvailable: hasBundled },
  });

  return {
    isInstalled: status.isInstalled,
    version: status.version,
    serviceRunning: status.serviceRunning,
    bundledDriverAvailable: hasBundled,
    lastError: status.error,
    lastCheckTimestamp: new Date().toISOString(),
  };
}

/**
 * BACKLOG-3927: the last source/state line written to main.log. The PC test
 * (2026-10-12) found no log line naming the detected source, so each check
 * whose source/state differs from the previous one writes ONE line. Enums only:
 * no UDID, serial or device name.
 */
let lastDriverStateLine: string | null = null;

/** BACKLOG-3927: test hook — forget the last logged line. */
export function resetDriverStateLogForTests(): void {
  lastDriverStateLine = null;
}

/** BACKLOG-3927: the one-line summary of a check, both branches. Exported for tests. */
export function driverStateLine(result: AppleDriverStatus, store: boolean): string {
  const state =
    result.appleDevices?.state ??
    appleDevicesState(result.isInstalled, result.serviceRunning, "no-device", result.installedVia ?? "msi");
  const usbDriver = result.appleDevices?.usbDriver ?? "not-probed";
  const line =
    `channel=${store ? "store" : "website"} source=${result.installedVia ?? "none"} state=${state} ` +
    `usbDriver=${usbDriver} service=${result.serviceRunning ? "running" : "not-running"}`;
  const arm = result.armAppleInstaller;
  if (!arm) return line;
  // BACKLOG-3363: Windows on ARM.
  return (
    `${line} host=arm64 installer=${arm.registered ? "registered" : "not-registered"} ` +
    `installerService=${arm.serviceRunning ? "running" : "not-running"}`
  );
}

function logDriverStateChange(result: AppleDriverStatus, store: boolean): void {
  const line = driverStateLine(result, store);
  if (line === lastDriverStateLine) return;
  lastDriverStateLine = line;
  log.info(`[AppleDriverService] Apple driver source/state: ${line}`);
}

/**
 * Check if Apple Mobile Device Support drivers are installed
 */
export async function checkAppleDrivers(): Promise<AppleDriverStatus> {
  if (process.platform !== "win32") {
    return {
      isInstalled: true, // Not needed on non-Windows
      version: null,
      serviceRunning: true,
      error: null,
    };
  }

  try {
    // Check if Apple Mobile Device Support is installed via registry
    const registryCheck = await checkRegistry();

    // Check if the service exists and is running
    const serviceStatus = await checkAppleMobileDeviceService();

    // BACKLOG-3927: Apple Mobile Device Support can come from either of two
    // sources, and BOTH builds accept either:
    //  - "msi": Apple's installer (the website build bundles it) — HKLM key /
    //    Common Files path + the "Apple Mobile Device Service" Windows service.
    //  - "apple-devices": Apple's "Apple Devices" Store app (MSIX). Measured on
    //    a real PC (PC TEST rows on BACKLOG-3927): no HKLM key, no Common Files
    //    path, no Windows service — per-user AppleMobileDeviceProcess instead.
    // When the MSI route is installed and its service runs, nothing else is
    // asked. Otherwise one PowerShell probe looks for Apple Devices and the
    // iPhone's USB driver; usbmux (`idevice_id -l`) is asked only when an
    // iPhone is plugged in and no process/service answered.
    // KEEPR_APPLE_DRIVER_SOURCE (tests only, gated) narrows which source counts.
    //
    // BACKLOG-3363: on Windows on ARM the "msi" source never counts. Apple's
    // installer registers and its service runs there, but its x64 USB driver
    // cannot load, so counting it would report "ready" on a PC that can never
    // see an iPhone. The probe therefore always runs on ARM.
    const store = isStoreBuild();
    const arm = isHostWindowsArm64();
    const source = getAppleDriverSource();
    const msiCounts = source !== "appledevices" && !arm;
    const appleDevicesCounts = source !== "msi";
    const msiInstalled = msiCounts && registryCheck.installed;
    const msiRunning = msiInstalled && serviceStatus;
    let result: AppleDriverStatus;
    if (msiRunning || !appleDevicesCounts) {
      result = {
        isInstalled: msiInstalled,
        version: msiInstalled ? registryCheck.version : null,
        serviceRunning: msiRunning,
        error: null,
        installedVia: msiInstalled ? "msi" : null,
      };
    } else {
      const probe = await probeAppleDevices();
      // BACKLOG-3927: the running AppleMobileDeviceProcess is itself proof that
      // Apple Devices is installed. Measured on a PC where Get-AppxPackage threw:
      // `packages=` empty, `amds=True`, iPhone on Apple's USB driver — the old
      // package-only test read that as "not installed" and blocked sync with the
      // install-drivers text. Apple's USB driver alone does NOT count: Windows
      // Update can supply it without Apple Mobile Device Support.
      //
      // BACKLOG-3363: on ARM the process is that proof only when Apple's
      // installer cannot be what started it: the package is there, or the
      // package query failed (unknown, the case above), or no installer is
      // registered. Whether the x64 installer starts a process with this name
      // is UNTRACED, so a registered installer without the package does not count.
      const processCounts =
        probe.amdsRunning &&
        (!arm ||
          probe.packageInstalled ||
          probe.packagesError !== undefined ||
          !registryCheck.installed);
      const appleDevicesPresent = probe.packageInstalled || processCounts;
      let usbmuxReachable: boolean | null = null;
      // BACKLOG-3363: on ARM, ask whenever the process does not count, so a
      // phone Keepr can already list is never refused.
      if (
        !processCounts &&
        (arm || ((msiInstalled || appleDevicesPresent) && probe.usbDriver !== "no-device"))
      ) {
        usbmuxReachable = await probeUsbmux();
      }
      const listed = usbmuxReachable === true;
      const listedOnArm = arm && listed;
      const anyInstalled = msiInstalled || appleDevicesPresent || listedOnArm;
      // usbmux listing the iPhone proves Apple Mobile Device Support answers,
      // whichever source started it.
      const running = processCounts || listed;
      const installedVia: AppleDriverInstalledVia | null = processCounts
        ? "apple-devices"
        : msiInstalled && !probe.packageInstalled
          ? "msi"
          : appleDevicesPresent || listedOnArm
            ? "apple-devices"
            : null;
      result = {
        isInstalled: anyInstalled,
        version: msiInstalled ? registryCheck.version : null,
        serviceRunning: anyInstalled && running,
        error: null,
        installedVia,
        appleDevices: {
          state: appleDevicesState(anyInstalled, running, probe.usbDriver, installedVia),
          packageInstalled: probe.packageInstalled,
          amdsRunning: probe.amdsRunning,
          usbmuxReachable,
          usbDriver: probe.usbDriver,
        },
      };
    }

    if (source !== "auto") result.sourceOverridden = true;
    if (arm) {
      result.armAppleInstaller = {
        registered: registryCheck.installed,
        serviceRunning: serviceStatus,
      };
    }

    logDriverStateChange(result, store);

    // Persist driver state on Sentry scope for enrichment of future events
    Sentry.setContext("apple_drivers", {
      isInstalled: result.isInstalled,
      version: result.version,
      serviceRunning: result.serviceRunning,
      distributionChannel: store ? "store" : "website",
      installedVia: result.installedVia ?? null,
      appleDevicesState: result.appleDevices?.state ?? null,
    });

    // BACKLOG-1354: Enhanced breadcrumb with full driver diagnostic context
    // for remote troubleshooting of iPhone sync issues on Windows
    const serviceStatusLabel = result.serviceRunning
      ? "running"
      : result.isInstalled
        ? "stopped"
        : "not-found";

    Sentry.addBreadcrumb({
      category: "iphone.driver",
      message: `Apple driver check: installed=${result.isInstalled}, version=${result.version}, service=${serviceStatusLabel}`,
      level: "info",
      data: {
        registryFound: result.isInstalled,
        driverVersion: result.version,
        serviceStatus: serviceStatusLabel,
        installationPathFound: result.isInstalled,
      },
    });

    return result;
  } catch (error) {
    log.error("[AppleDriverService] Error checking drivers:", error);

    Sentry.setContext("apple_drivers", {
      isInstalled: false,
      version: null,
      serviceRunning: false,
      error: error instanceof Error ? error.message : "Unknown error",
    });

    Sentry.addBreadcrumb({
      category: "driver.check",
      message: "Apple driver check failed",
      level: "error",
      data: {
        error: error instanceof Error ? error.message : "Unknown error",
      },
    });

    return {
      isInstalled: false,
      version: null,
      serviceRunning: false,
      error: error instanceof Error ? error.message : "Unknown error",
    };
  }
}

/**
 * Check Windows registry for Apple Mobile Device Support
 */
async function checkRegistry(): Promise<{
  installed: boolean;
  version: string | null;
}> {
  try {
    // Check 64-bit registry
    const { stdout } = await execAsync(
      'reg query "HKLM\\SOFTWARE\\Apple Inc.\\Apple Mobile Device Support" /v Version',
      { timeout: 5000 },
    );

    const versionMatch = stdout.match(/Version\s+REG_SZ\s+(.+)/);
    if (versionMatch) {
      return {
        installed: true,
        version: versionMatch[1].trim(),
      };
    }
  } catch {
    // Registry key doesn't exist - not installed
  }

  try {
    // Check 32-bit registry (WOW6432Node)
    const { stdout } = await execAsync(
      'reg query "HKLM\\SOFTWARE\\WOW6432Node\\Apple Inc.\\Apple Mobile Device Support" /v Version',
      { timeout: 5000 },
    );

    const versionMatch = stdout.match(/Version\s+REG_SZ\s+(.+)/);
    if (versionMatch) {
      return {
        installed: true,
        version: versionMatch[1].trim(),
      };
    }
  } catch {
    // Registry key doesn't exist - not installed
  }

  // Alternative check: look for the service executable
  try {
    const programFiles = process.env["ProgramFiles"] || "C:\\Program Files";
    const servicePath = path.join(
      programFiles,
      "Common Files",
      "Apple",
      "Mobile Device Support",
      "AppleMobileDeviceService.exe",
    );

    if (fs.existsSync(servicePath)) {
      return { installed: true, version: null };
    }
  } catch {
    // File check failed
  }

  return { installed: false, version: null };
}

/**
 * Check if Apple Mobile Device Service is running
 */
async function checkAppleMobileDeviceService(): Promise<boolean> {
  try {
    const { stdout } = await execAsync(
      'sc query "Apple Mobile Device Service"',
      { timeout: 5000 },
    );

    return stdout.includes("RUNNING");
  } catch {
    return false;
  }
}

/**
 * Get path to bundled Apple driver MSI
 * Checks the copy shipped with the app first, then previously downloaded
 * drivers (BACKLOG-3806: bundled first). Whichever is chosen is
 * signature-checked before it is installed.
 */
export function getBundledDriverPath(): string | null {
  // BACKLOG-3927 / BACKLOG-3363: the Store build and Windows on ARM have no
  // Apple installer to offer — neither a bundled one nor one downloaded earlier
  // into userData. (The install handler refuses before it reads this: "nothing
  // bundled" is what triggers its on-demand download.)
  if (!appleInstallerAllowed()) {
    return null;
  }

  const isDev = !app.isPackaged;

  let basePath: string;
  if (isDev) {
    basePath = path.join(__dirname, "../../resources/win/apple-drivers");
  } else {
    basePath = path.join(process.resourcesPath, "win/apple-drivers");
  }

  const msiPath = path.join(basePath, "AppleMobileDeviceSupport64.msi");

  if (fs.existsSync(msiPath)) {
    return msiPath;
  }

  // Try alternative name
  const altPath = path.join(basePath, "AppleMobileDeviceSupport.msi");
  if (fs.existsSync(altPath)) {
    return altPath;
  }

  // Then previously downloaded drivers
  const downloadedPath = getDownloadedDriverPath();
  if (downloadedPath) {
    log.info(
      "[AppleDriverService] Using downloaded driver at:",
      downloadedPath,
    );
    return downloadedPath;
  }

  log.warn("[AppleDriverService] No driver MSI found (bundled or downloaded)");
  return null;
}

/**
 * Check if bundled drivers are available
 */
export function hasBundledDrivers(): boolean {
  return getBundledDriverPath() !== null;
}

/**
 * Install Apple Mobile Device Support drivers
 * Requires user consent before calling this function
 *
 * @returns Installation result
 */
export async function installAppleDrivers(): Promise<DriverInstallResult> {
  if (process.platform !== "win32") {
    return {
      success: false,
      error: "Driver installation only supported on Windows",
      rebootRequired: false,
    };
  }

  // BACKLOG-3927: the Microsoft Store build never installs a non-Microsoft
  // driver (Store policy 10.2.4.2). BACKLOG-3363: Apple's installer carries x64
  // drivers, which cannot load on Windows on ARM. In both cases the renderer
  // shows the Apple Devices steps instead of an Install button; this is the
  // main-process backstop. Not a driver failure, so nothing is reported to
  // Sentry and no install breadcrumb is emitted.
  if (!appleInstallerAllowed()) {
    log.info("[AppleDriverService] Store build or Windows on ARM: Apple driver install not offered");
    return {
      success: false,
      error: STORE_INSTALL_REFUSAL_MESSAGE,
      rebootRequired: false,
    };
  }

  Sentry.addBreadcrumb({
    category: "driver.install",
    message: "Starting Apple driver installation",
    level: "info",
  });

  const msiPath = getBundledDriverPath();
  if (!msiPath) {
    Sentry.addBreadcrumb({
      category: "driver.install",
      message: "MSI package not found",
      level: "warning",
    });
    const failResult: DriverInstallResult = {
      success: false,
      error:
        "Apple driver package not found. Please install iTunes from the Microsoft Store.",
      rebootRequired: false,
    };
    reportInstallFailure(failResult, msiPath);
    return failResult;
  }

  log.info("[AppleDriverService] Installing Apple drivers from:", msiPath);

  // BACKLOG-3806: install from a private copy, and check the signature of
  // that exact copy - the same path is then handed to msiexec.
  let stagingDir: string | null = null;
  let installPath: string;
  try {
    const staged = stageInstallerCopy(msiPath);
    stagingDir = staged.dir;
    installPath = staged.file;
  } catch (error) {
    // Node fs errors embed full paths (including the Windows user name), so
    // nothing from the error is logged to Sentry or returned to the user.
    log.error("[AppleDriverService] Could not prepare installer copy:", error);
    Sentry.addBreadcrumb({
      category: "driver.install",
      message: STAGING_FAILURE_MESSAGE,
      level: "error",
    });
    const stagingFailure: DriverInstallResult = {
      success: false,
      error: STAGING_FAILURE_MESSAGE,
      rebootRequired: false,
    };
    reportInstallFailure(stagingFailure, msiPath);
    return stagingFailure;
  }

  try {

    const signature = await verifyAppleSignature(installPath);
    if (!signature.ok) {
      log.error(
        "[AppleDriverService] Refusing to install: installer is not validly signed by Apple",
        { reason: signature.reason, status: signature.status, subject: signature.subject },
      );
      const refused: DriverInstallResult = {
        success: false,
        error: SIGNATURE_REFUSAL_MESSAGE,
        rebootRequired: false,
      };
      reportSignatureRefusal("install", signature);
      return refused;
    }

    Sentry.addBreadcrumb({
      category: "driver.install",
      message: "Running MSI installer",
      level: "info",
      data: { msiPathAvailable: true },
    });

    // Run MSI installer silently
    // /qn = quiet, no UI
    // /norestart = don't restart automatically
    // REBOOT=ReallySuppress = suppress reboot prompts
    const result = await runMsiInstaller(installPath);

    if (result.success) {
      log.info("[AppleDriverService] Installer reported success, verifying...");

      Sentry.addBreadcrumb({
        category: "driver.install",
        message: "MSI installer succeeded, verifying installation",
        level: "info",
      });

      // Verify that drivers are actually installed
      // This catches cases where UAC was declined but exit code was 0
      const verification = await checkAppleDrivers();

      if (!verification.isInstalled) {
        log.warn("[AppleDriverService] Verification failed - drivers not installed despite success code");
        Sentry.addBreadcrumb({
          category: "driver.install",
          message: "Post-install verification failed - drivers not detected",
          level: "warning",
        });
        const cancelledResult: DriverInstallResult = {
          success: false,
          error: null,
          rebootRequired: false,
          cancelled: true, // Assume user cancelled UAC
        };
        reportInstallFailure(cancelledResult, msiPath);
        return cancelledResult;
      }

      log.info("[AppleDriverService] Driver installation verified successfully");

      Sentry.addBreadcrumb({
        category: "driver.install",
        message: "Driver installation verified successfully",
        level: "info",
      });

      // Start the service if it's not running
      await startAppleMobileDeviceService();
    }

    if (!result.success) {
      Sentry.addBreadcrumb({
        category: "driver.install",
        message: `MSI installer failed: ${result.error ?? "unknown"}`,
        level: "error",
        data: { cancelled: result.cancelled },
      });
      reportInstallFailure(result, msiPath);
    }

    return result;
  } catch (error) {
    log.error("[AppleDriverService] Installation failed:", error);

    Sentry.addBreadcrumb({
      category: "driver.install",
      message: "Driver installation threw exception",
      level: "error",
      data: {
        error: error instanceof Error ? error.message : "Unknown error",
      },
    });

    const errorResult: DriverInstallResult = {
      success: false,
      error: error instanceof Error ? error.message : "Installation failed",
      rebootRequired: false,
    };
    reportInstallFailure(errorResult, msiPath);
    return errorResult;
  } finally {
    if (stagingDir) removeDirQuietly(stagingDir);
  }
}

/** BACKLOG-3927 / BACKLOG-3363: returned when the Store build or a Windows on ARM PC is asked to install or download the Apple driver. */
export const STORE_INSTALL_REFUSAL_MESSAGE =
  "Install Apple Devices from the Microsoft Store to set up your iPhone.";

/** Fixed text for a failure to copy the installer (BACKLOG-3806); never includes error text or paths. */
export const STAGING_FAILURE_MESSAGE = "Could not prepare the installer copy.";

/** Shown when an installer fails the Apple signature check (BACKLOG-3806). */
export const SIGNATURE_REFUSAL_MESSAGE =
  "The Apple driver installer could not be verified as signed by Apple, so it was not installed. Please install iTunes from the Microsoft Store instead.";

/**
 * Copy the installer into a new, randomly named directory Keepr has just
 * created. The copy is what gets checked and installed.
 */
function stageInstallerCopy(sourcePath: string): { dir: string; file: string } {
  const dir = fs.mkdtempSync(path.join(app.getPath("temp"), "keepr-amds-"));
  const file = path.join(dir, path.basename(sourcePath));
  try {
    fs.copyFileSync(sourcePath, file);
  } catch (error) {
    removeDirQuietly(dir);
    throw error;
  }
  return { dir, file };
}

function removeDirQuietly(dir: string): void {
  try {
    fs.rmSync(dir, { recursive: true, force: true });
  } catch (error) {
    log.warn("[AppleDriverService] Could not remove temporary installer copy:", error);
  }
}

function reportSignatureRefusal(
  phase: "install" | "download" | "extract",
  check: { reason: string; status: string | null; subject: string | null },
): void {
  if (process.platform !== "win32") return;
  Sentry.captureMessage("Apple driver installer failed signature check", {
    level: "error",
    tags: {
      component: "apple_driver",
      platform: "win32",
      failureReason: "signature_invalid",
    },
    extra: {
      phase,
      reason: check.reason,
      status: check.status,
      subject: check.subject,
    },
  });
}

/**
 * Run MSI installer with elevated privileges using PowerShell
 * This triggers the UAC prompt for admin elevation
 *
 * The MSI path reaches PowerShell only through an environment variable, never
 * as command text, and has been signature-checked by the caller (BACKLOG-3806).
 */
/** Environment variable that carries the MSI path to PowerShell. */
export const MSI_PATH_ENV = "KEEPR_MSI_PATH";

function runMsiInstaller(msiPath: string): Promise<DriverInstallResult> {
  return new Promise((resolve) => {
    // Use PowerShell Start-Process with -Verb RunAs to trigger UAC elevation
    // -Wait ensures we wait for the installation to complete
    // -PassThru returns the process object so we can get the exit code
    // Wrap in try-catch to properly handle UAC decline (which throws an exception)
    const psCommand = `
      try {
        $msiexec = Join-Path $env:SystemRoot 'System32\\msiexec.exe'
        $msiArgs = '/i "' + $env:${MSI_PATH_ENV} + '" /qn /norestart REBOOT=ReallySuppress'
        $process = Start-Process -FilePath $msiexec -ArgumentList $msiArgs -Verb RunAs -Wait -PassThru -ErrorAction Stop
        exit $process.ExitCode
      } catch {
        # UAC declined or other error starting the elevated process
        # Exit with 1602 (ERROR_INSTALL_USEREXIT) to indicate user cancellation
        exit 1602
      }
    `.trim();

    log.info("[AppleDriverService] Running elevated installer via PowerShell");
    log.info("[AppleDriverService] msiexec package:", msiPath);

    const installer = spawn(
      powershellPath(),
      ["-NoProfile", "-NonInteractive", "-Command", psCommand],
      {
        shell: false,
        env: { ...process.env, [MSI_PATH_ENV]: msiPath },
      },
    );

    let stderr = "";
    let stdout = "";

    installer.stdout?.on("data", (data) => {
      stdout += data.toString();
    });

    installer.stderr?.on("data", (data) => {
      stderr += data.toString();
    });

    installer.on("close", (code) => {
      log.info("[AppleDriverService] Installer exited with code:", code);
      log.info("[AppleDriverService] stdout:", stdout);
      if (stderr) log.info("[AppleDriverService] stderr:", stderr);

      // BACKLOG-1354: Breadcrumb with full MSI installer result for remote diagnostics
      const uacDenied = code === 1602 || code === 1;
      Sentry.addBreadcrumb({
        category: "iphone.driver",
        message: `MSI installer exited with code ${code}`,
        level: code === 0 || code === 3010 ? "info" : "warning",
        data: {
          exitCode: code,
          uacDenied,
          stderr: stderr.substring(0, 300) || "(none)",
          stdout: stdout.substring(0, 200) || "(none)",
        },
      });

      if (code === 0) {
        resolve({
          success: true,
          error: null,
          rebootRequired: false,
        });
      } else if (code === 3010) {
        // 3010 = ERROR_SUCCESS_REBOOT_REQUIRED
        resolve({
          success: true,
          error: null,
          rebootRequired: true,
        });
      } else if (code === 1602 || code === 1) {
        // 1602 = ERROR_INSTALL_USEREXIT (user cancelled UAC or installer)
        // 1 = PowerShell error, often from cancelled UAC
        resolve({
          success: false,
          error: null,
          rebootRequired: false,
          cancelled: true,
        });
      } else if (code === 1603) {
        // 1603 = ERROR_INSTALL_FAILURE
        resolve({
          success: false,
          error: "Installation failed. The installer encountered an error.",
          rebootRequired: false,
        });
      } else {
        resolve({
          success: false,
          error: `Installation failed with code ${code}. ${stderr}`.trim(),
          rebootRequired: false,
        });
      }
    });

    installer.on("error", (error) => {
      log.error("[AppleDriverService] Failed to start installer:", error);
      resolve({
        success: false,
        error: `Failed to start installer: ${error.message}`,
        rebootRequired: false,
      });
    });
  });
}

/**
 * Start Apple Mobile Device Service
 */
async function startAppleMobileDeviceService(): Promise<void> {
  try {
    await execAsync('net start "Apple Mobile Device Service"', {
      timeout: 30000,
    });
    log.info("[AppleDriverService] Apple Mobile Device Service started");
  } catch (error) {
    // Service might already be running or might need a reboot
    log.warn("[AppleDriverService] Could not start service:", error);
  }
}

/**
 * Download a file from URL to destination.
 *
 * BACKLOG-3799: over Electron net.fetch (Chromium TLS + OS certificate
 * store), not Node's `https`, so a TLS-inspecting antivirus does not break
 * the driver download. Redirects are followed by the transport.
 */
async function downloadFile(
  url: string,
  destPath: string,
  onProgress?: (percent: number) => void,
): Promise<void> {
  const response = await mainNetFetch(url, { redirect: "follow" });
  if (response.status !== 200 || !response.body) {
    throw new Error(`Failed to download: HTTP ${response.status}`);
  }

  const totalSize = parseInt(response.headers.get("content-length") || "0", 10);
  let downloadedSize = 0;
  const file = fs.createWriteStream(destPath);
  const reader = response.body.getReader();

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      downloadedSize += value.length;
      if (!file.write(value)) {
        await new Promise<void>((resolve) => file.once("drain", resolve));
      }
      if (onProgress && totalSize > 0) {
        onProgress(Math.round((downloadedSize / totalSize) * 100));
      }
    }
    await new Promise<void>((resolve, reject) => {
      file.once("error", reject);
      file.end(() => resolve());
    });
  } catch (err) {
    file.destroy();
    fs.unlink(destPath, () => {}); // Delete partial file
    throw err;
  }
}

/**
 * Get path to bundled 7za.exe (standalone 7-Zip CLI)
 */
function getBundled7za(): string | null {
  const isDev = !app.isPackaged;

  let basePath: string;
  if (isDev) {
    basePath = path.join(__dirname, "../../resources/win");
  } else {
    basePath = path.join(process.resourcesPath, "win");
  }

  const sevenZaPath = path.join(basePath, "7za.exe");
  if (fs.existsSync(sevenZaPath)) {
    return sevenZaPath;
  }

  return null;
}

/**
 * Find 7-zip executable on the system
 * Checks bundled 7za.exe first, then system installations
 */
function find7Zip(): string | null {
  // First check for bundled 7za.exe
  const bundled = getBundled7za();
  if (bundled) {
    log.info("[AppleDriverService] Using bundled 7za.exe");
    return bundled;
  }

  // Then check system installations
  const possiblePaths = [
    "C:\\Program Files\\7-Zip\\7z.exe",
    "C:\\Program Files (x86)\\7-Zip\\7z.exe",
    path.join(process.env.LOCALAPPDATA || "", "7-Zip", "7z.exe"),
  ];

  for (const p of possiblePaths) {
    if (fs.existsSync(p)) {
      return p;
    }
  }

  return null;
}

/**
 * Recursively find files matching a pattern
 */
function findFilesRecursive(
  dir: string,
  pattern: RegExp,
  maxDepth = 3,
  currentDepth = 0,
): string[] {
  const results: string[] = [];

  if (currentDepth > maxDepth || !fs.existsSync(dir)) {
    return results;
  }

  try {
    const entries = fs.readdirSync(dir, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(dir, entry.name);
      if (entry.isFile() && pattern.test(entry.name)) {
        results.push(fullPath);
      } else if (entry.isDirectory()) {
        results.push(
          ...findFilesRecursive(fullPath, pattern, maxDepth, currentDepth + 1),
        );
      }
    }
  } catch {
    // Ignore permission errors
  }

  return results;
}

/**
 * Extract MSI from iTunes installer
 * iTunes installer is an EXE that contains multiple MSI files
 */
/**
 * Validate that a file path is safe for use in shell commands.
 * Rejects paths containing shell metacharacters that could enable injection
 * and path traversal sequences that could escape the intended directory.
 *
 * BACKLOG-1085: Added path traversal check for consistent validation.
 */
function validateShellPath(p: string): string {
  // Only allow alphanumeric, path separators, dots, hyphens, underscores, spaces
  // A backslash is the path separator on Windows (traversal is checked below),
  // so it is only rejected where it is not one.
  const unsafe =
    path.sep === "\\" ? /[`$|;&<>(){}!\[\]'"*?~#]/ : /[`$|;&<>(){}!\[\]'"\\*?~#]/;
  if (unsafe.test(p)) {
    throw new Error(`Unsafe characters in path: ${p}`);
  }
  // Reject path traversal sequences (.. as a path component)
  if (/(?:^|[\\/])\.\.(?:[\\/]|$)/.test(p)) {
    throw new Error(`Path traversal detected in path: ${p}`);
  }
  return p;
}

async function extractMsiFromInstaller(
  installerPath: string,
  outputDir: string,
): Promise<string | null> {
  try {
    // Validate paths before shell usage to prevent command injection and traversal
    // BACKLOG-1085: Consistent validation for all paths before any extraction method
    const safeInstallerPath = validateShellPath(installerPath);
    const safeOutputDir = validateShellPath(outputDir);

    // Verify installer file exists before attempting extraction
    if (!fs.existsSync(safeInstallerPath)) {
      throw new Error(`Installer file does not exist: ${safeInstallerPath}`);
    }

    // Create output directory
    if (!fs.existsSync(safeOutputDir)) {
      fs.mkdirSync(safeOutputDir, { recursive: true });
    }

    log.info("[AppleDriverService] Extracting iTunes installer...");

    // Method 1: Try 7-Zip (most reliable for iTunes installer)
    // Uses execFileAsync (argument array) instead of execAsync (shell string)
    // to avoid shell interpretation of interpolated paths (CodeQL: js/shell-command-injection-from-environment).
    const sevenZipPath = find7Zip();
    if (sevenZipPath) {
      log.info("[AppleDriverService] Found 7-Zip at:", sevenZipPath);
      try {
        await execFileAsync(
          sevenZipPath,
          ["x", safeInstallerPath, `-o${safeOutputDir}`, "-y"],
          { timeout: 120000 },
        );
        log.info("[AppleDriverService] 7-Zip extraction successful");
      } catch (err) {
        log.warn("[AppleDriverService] 7-Zip extraction failed:", err);
      }
    } else {
      log.info(
        "[AppleDriverService] 7-Zip not found, trying alternative methods...",
      );

      // Method 2: Try running installer with /extract (some Apple installers support this)
      try {
        await execFileAsync(
          safeInstallerPath,
          ["/extract", safeOutputDir],
          { timeout: 120000 },
        );
        log.info("[AppleDriverService] /extract flag worked");
      } catch {
        log.info("[AppleDriverService] /extract flag not supported");

        // Method 3: Try expand command (works for some archive types)
        try {
          await execFileAsync(
            "expand",
            [safeInstallerPath, "-F:*", safeOutputDir],
            { timeout: 120000 },
          );
          log.info("[AppleDriverService] expand command worked");
        } catch {
          log.info("[AppleDriverService] expand command failed");

          // Method 4: Try 7z command from PATH
          try {
            await execFileAsync(
              "7z",
              ["x", safeInstallerPath, `-o${safeOutputDir}`, "-y"],
              { timeout: 120000 },
            );
            log.info("[AppleDriverService] 7z from PATH worked");
          } catch {
            log.error("[AppleDriverService] No extraction method available");
            log.error(
              "[AppleDriverService] 7-Zip is required to extract Apple drivers.",
            );
            log.error(
              "[AppleDriverService] Either bundle 7za.exe in resources/win/ or install 7-Zip from https://7-zip.org/",
            );
            throw new Error(
              "7-Zip is required to extract the driver installer. Please install 7-Zip from https://7-zip.org/ and try again.",
            );
          }
        }
      }
    }

    // Look for the AppleMobileDeviceSupport MSI anywhere in the extracted files
    const msiPattern = /AppleMobileDeviceSupport(64)?\.msi$/i;
    const foundMsis = findFilesRecursive(outputDir, msiPattern);

    if (foundMsis.length > 0) {
      // Prefer 64-bit version
      const msi64 = foundMsis.find((f) => f.toLowerCase().includes("64"));
      const selectedMsi = msi64 || foundMsis[0];
      log.info("[AppleDriverService] Found MSI:", selectedMsi);
      return selectedMsi;
    }

    // List what we did extract for debugging
    log.warn("[AppleDriverService] MSI not found. Extracted contents:");
    try {
      const extracted = fs.readdirSync(outputDir);
      log.warn(
        "[AppleDriverService] Files in output dir:",
        extracted.slice(0, 20),
      ); // First 20 files
    } catch {
      log.warn("[AppleDriverService] Could not list output directory");
    }

    log.error(
      "[AppleDriverService] AppleMobileDeviceSupport MSI not found in extracted files",
    );
    log.error(
      "[AppleDriverService] The iTunes installer format may have changed.",
    );
    return null;
  } catch (error) {
    log.error("[AppleDriverService] Failed to extract installer:", error);
    return null;
  }
}

/**
 * Download and extract Apple drivers on-demand
 * Call this after user consents to installation
 */
export async function downloadAppleDrivers(
  onProgress?: (status: {
    phase: "downloading" | "extracting" | "complete";
    percent: number;
  }) => void,
): Promise<{ success: boolean; msiPath?: string; error?: string }> {
  // BACKLOG-3927 / BACKLOG-3363: neither the Store build nor Windows on ARM
  // ever fetches Apple's installer.
  if (!appleInstallerAllowed()) {
    log.info("[AppleDriverService] Store build or Windows on ARM: Apple driver download not offered");
    return { success: false, error: STORE_INSTALL_REFUSAL_MESSAGE };
  }

  const driversDir = getDownloadedDriversPath();
  const installerPath = path.join(driversDir, "iTunes64Setup.exe");
  const extractDir = path.join(driversDir, "extracted");

  try {
    // Create directory if needed
    if (!fs.existsSync(driversDir)) {
      fs.mkdirSync(driversDir, { recursive: true });
    }

    // Check if we already have the extracted MSI
    const existingMsi = getDownloadedDriverPath();
    if (existingMsi) {
      log.info("[AppleDriverService] Using previously downloaded drivers");
      onProgress?.({ phase: "complete", percent: 100 });
      return { success: true, msiPath: existingMsi };
    }

    // Download iTunes installer
    log.info("[AppleDriverService] Downloading iTunes installer...");
    onProgress?.({ phase: "downloading", percent: 0 });

    await downloadFile(ITUNES_DOWNLOAD_URL, installerPath, (percent) =>
      onProgress?.({ phase: "downloading", percent }),
    );

    // BACKLOG-3806: check the downloaded installer before anything opens or
    // runs it; an unverified file is deleted, never extracted.
    if (process.platform === "win32") {
      const installerCheck = await verifyAppleSignature(installerPath);
      if (!installerCheck.ok) {
        log.error(
          "[AppleDriverService] Downloaded installer is not validly signed by Apple; deleting it",
          { reason: installerCheck.reason, status: installerCheck.status, subject: installerCheck.subject },
        );
        try {
          fs.unlinkSync(installerPath);
        } catch {
          // Ignore cleanup errors
        }
        reportSignatureRefusal("download", installerCheck);
        return { success: false, error: SIGNATURE_REFUSAL_MESSAGE };
      }
    }

    log.info("[AppleDriverService] Download complete, extracting...");
    onProgress?.({ phase: "extracting", percent: 0 });

    // Extract the MSI
    const msiPath = await extractMsiFromInstaller(installerPath, extractDir);

    // Clean up installer to save space
    try {
      fs.unlinkSync(installerPath);
    } catch {
      // Ignore cleanup errors
    }

    if (!msiPath) {
      if (process.platform === "win32") {
        Sentry.captureMessage("Apple driver extraction failed", {
          level: "error",
          tags: {
            component: "apple_driver",
            platform: "win32",
            failureReason: "extraction_failed",
          },
          extra: {
            phase: "extracting",
          },
        });
      }
      return {
        success: false,
        error:
          "Could not extract Apple drivers from installer. Please install iTunes manually.",
      };
    }

    // BACKLOG-3806: the extracted MSI is checked too; a failure removes
    // everything extracted so it is never picked up later.
    if (process.platform === "win32") {
      const msiCheck = await verifyAppleSignature(msiPath);
      if (!msiCheck.ok) {
        log.error(
          "[AppleDriverService] Extracted MSI is not validly signed by Apple; deleting extracted files",
          { reason: msiCheck.reason, status: msiCheck.status, subject: msiCheck.subject },
        );
        removeDirQuietly(extractDir);
        reportSignatureRefusal("extract", msiCheck);
        return { success: false, error: SIGNATURE_REFUSAL_MESSAGE };
      }
    }

    onProgress?.({ phase: "complete", percent: 100 });
    return { success: true, msiPath };
  } catch (error) {
    log.error("[AppleDriverService] Failed to download drivers:", error);

    if (process.platform === "win32") {
      const errorMsg =
        error instanceof Error ? error.message : "Download failed";
      const isNetworkError =
        errorMsg.includes("ECONNREFUSED") ||
        errorMsg.includes("ENOTFOUND") ||
        errorMsg.includes("ETIMEDOUT") ||
        errorMsg.includes("Failed to download");
      Sentry.captureMessage("Apple driver download failed", {
        level: "error",
        tags: {
          component: "apple_driver",
          platform: "win32",
          failureReason: isNetworkError ? "network_error" : "unknown",
        },
        extra: {
          error: errorMsg,
          phase: "downloading",
        },
      });
    }

    return {
      success: false,
      error: error instanceof Error ? error.message : "Download failed",
    };
  }
}

/**
 * Get path to downloaded (on-demand) driver MSI
 */
function getDownloadedDriverPath(): string | null {
  const extractDir = path.join(getDownloadedDriversPath(), "extracted");

  if (!fs.existsSync(extractDir)) {
    return null;
  }

  // Use recursive search to find the MSI anywhere in the extracted folder
  const msiPattern = /AppleMobileDeviceSupport(64)?\.msi$/i;
  const foundMsis = findFilesRecursive(extractDir, msiPattern);

  if (foundMsis.length > 0) {
    // Prefer 64-bit version
    const msi64 = foundMsis.find((f) => f.toLowerCase().includes("64"));
    return msi64 || foundMsis[0];
  }

  return null;
}

/**
 * Get iTunes download URL
 */
export function getITunesDownloadUrl(): string {
  // Microsoft Store link - easiest for users
  return "ms-windows-store://pdp/?ProductId=9PB2MZ1ZMB1S";
}

/** BACKLOG-3927: Apple Devices product page in the Microsoft Store app. */
export function getAppleDevicesStoreUrl(): string {
  return APPLE_DEVICES_STORE_URL;
}

/** BACKLOG-3927: Apple Devices product page on the web (fallback). */
export function getAppleDevicesWebUrl(): string {
  return APPLE_DEVICES_WEB_URL;
}

/**
 * Get iTunes web download URL (fallback)
 */
export function getITunesWebUrl(): string {
  return "https://www.apple.com/itunes/download/win64";
}

/**
 * Compare two version strings
 * @returns negative if a < b, 0 if a == b, positive if a > b
 */
export function compareVersions(a: string | null, b: string | null): number {
  if (!a && !b) return 0;
  if (!a) return -1;
  if (!b) return 1;

  const partsA = a.split(".").map(Number);
  const partsB = b.split(".").map(Number);

  const maxLength = Math.max(partsA.length, partsB.length);

  for (let i = 0; i < maxLength; i++) {
    const numA = partsA[i] || 0;
    const numB = partsB[i] || 0;
    if (numA !== numB) {
      return numA - numB;
    }
  }

  return 0;
}

/**
 * Get the bundled driver version from a version file
 * We store this in a version.txt file alongside the MSI
 */
export function getBundledDriverVersion(): string | null {
  const driverPath = getBundledDriverPath();
  if (!driverPath) return null;

  const versionFilePath = path.join(path.dirname(driverPath), "version.txt");

  try {
    if (fs.existsSync(versionFilePath)) {
      const version = fs.readFileSync(versionFilePath, "utf-8").trim();
      return version || null;
    }
  } catch (error) {
    log.warn("[AppleDriverService] Could not read bundled version:", error);
  }

  return null;
}

/**
 * Check if a driver update is available
 */
export async function checkForDriverUpdate(): Promise<{
  updateAvailable: boolean;
  installedVersion: string | null;
  bundledVersion: string | null;
}> {
  const status = await checkAppleDrivers();
  const bundledVersion = getBundledDriverVersion();

  // If not installed, definitely needs installation (not an "update" per se)
  if (!status.isInstalled) {
    return {
      updateAvailable: false, // It's a fresh install, not an update
      installedVersion: null,
      bundledVersion,
    };
  }

  // If we don't know the bundled version, can't determine if update is available
  if (!bundledVersion) {
    return {
      updateAvailable: false,
      installedVersion: status.version,
      bundledVersion: null,
    };
  }

  // Compare versions
  const needsUpdate = compareVersions(status.version, bundledVersion) < 0;

  return {
    updateAvailable: needsUpdate,
    installedVersion: status.version,
    bundledVersion,
  };
}
