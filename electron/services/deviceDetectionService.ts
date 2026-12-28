/**
 * Device Detection Service
 *
 * Detects connected iOS devices via USB using libimobiledevice CLI tools.
 * Emits events when devices are connected or disconnected.
 */

import { spawn, execFile } from "child_process";
import { createHash } from "crypto";
import { promisify } from "util";
import { EventEmitter } from "events";
import path from "path";
import log from "electron-log";
import * as Sentry from "@sentry/electron/main";
import { iOSDevice, DeviceStorageInfo } from "../types/device";
import { getCommand, canUseLibimobiledevice } from "./libimobiledeviceService";
import { checkToolFilesForBlock, detectToolBlock, keeprInstallFolder } from "./iphoneToolBlock";
import { formatToolBlockedError } from "./diagnostics/userFacingErrors";
import { superviseIphoneTool, IPHONE_QUERY_TIMEOUT_MS } from "./iphoneToolProcess";
import { powershellPath } from "./appleInstallerSignature";
import type { ToolBlock } from "../types/backup";
import { validateDeviceUdid, isValidDeviceUdid, ValidationError } from "../utils/validation";

/**
 * BACKLOG-3422: a stable, non-reversible handle for one device, for logs.
 *
 * This repository is public and its logs get pasted into issues, so a device UDID or
 * serial must never appear in one. Correlating two runs against the same phone still
 * has to be possible, which rules out omitting the device entirely — hence a digest
 * rather than a prefix of the UDID, which would be a substring of the real identifier.
 *
 * 8 hex characters. Enough to tell two phones apart in one log file; not an identifier.
 */
export function deviceLogTag(udid: string): string {
  return createHash("sha256").update(udid).digest("hex").slice(0, 8);
}

/** Minimum polling interval in milliseconds */
const MIN_POLL_INTERVAL_MS = 2000;

/** Slow polling interval when tools are confirmed missing (BACKLOG-1621) */
const TOOLS_MISSING_POLL_INTERVAL_MS = 60000;

/** BACKLOG-1627: Back-off interval for trust-pending devices (ms) */
const TRUST_PENDING_BACKOFF_MS = 8000;

/** BACKLOG-4182: minimum time between two Windows USB probes started by empty listings (ms) */
const USB_PROBE_MIN_INTERVAL_MS = 300_000;

/**
 * BACKLOG-4182: longest a diagnostics run waits for the Windows USB probe (ms).
 * Above the 10 s worst case of the probe's two 5 s command timeouts.
 */
const USB_PROBE_DIAGNOSTICS_WAIT_MS = 15_000;

/**
 * BACKLOG-4182: the absolute path of sc.exe. A bare name is looked up in the current
 * directory before PATH (same reason as `taskkillPath()` in iphoneToolProcess.ts).
 */
function scPath(): string {
  return path.win32.join(process.env.SystemRoot || "C:\\Windows", "System32", "sc.exe");
}

/**
 * BACKLOG-1627: Trust error reason parsed from libimobiledevice stderr.
 * - "locked": iPhone is locked, needs unlock + trust (error -17)
 * - "trust_pending": Trust dialog is showing on iPhone, waiting for user (error -19)
 * - "unknown": getDeviceInfo failed but error doesn't match known trust patterns
 */
export type TrustErrorReason = "locked" | "trust_pending" | "unknown";

/**
 * BACKLOG-1627: Parse libimobiledevice stderr to detect trust-related errors.
 */
function parseTrustError(errorMessage: string): TrustErrorReason | null {
  if (errorMessage.includes("Password protected")) {
    return "locked";
  }
  if (errorMessage.includes("Pairing dialog response pending")) {
    return "trust_pending";
  }
  // Other lockdownd connection failures may also be trust-related
  if (errorMessage.includes("Could not connect to lockdownd")) {
    return "unknown";
  }
  return null;
}

/** Mock device for development without Windows/iPhone */
const MOCK_DEVICE: iOSDevice = {
  udid: "00000000-0000000000000000",
  name: "Mock iPhone",
  productType: "iPhone14,2",
  productVersion: "17.0",
  serialNumber: "MOCK123456789",
  isConnected: true,
};

/**
 * Structured result from a single diagnostic step.
 */
export interface DiagnosticStep {
  name: string;
  status: "pass" | "fail" | "skip";
  durationMs: number;
  detail?: string;
  error?: string;
}

/**
 * Full diagnostic chain result for device detection troubleshooting.
 * Used by startup health checks and settings diagnostic panels.
 */
export interface DeviceDetectionDiagnostic {
  timestamp: string;
  platform: string;
  steps: DiagnosticStep[];
  overallStatus: "success" | "partial" | "failed";
  connectedDeviceCount: number;
}

/**
 * BACKLOG-1918: Result of the Windows corporate/USB-driver probe.
 * Windows-only signals used to distinguish "device physically mounted at the
 * OS/USB level" from "device detected by libimobiledevice".
 */
export interface UsbRestrictionResult {
  /** Apple Mobile Device (USB) driver service state, per `sc query`. */
  appleUsbDriverService: "running" | "stopped" | "other" | "not_found";
  /** Whether Windows PnP enumerates any Apple/iPhone USB device. */
  pnpDeviceFound: boolean;
  /** Truncated PnP status detail (or a marker like "query_failed"). */
  pnpStatus: string;
}

/**
 * BACKLOG-1918: PII-safe iPhone-sync diagnostic snapshot for support tickets.
 * Contains only status enums/booleans/counts — never a UDID or serial.
 *
 * Reports BOTH the OS/USB-level signal (`deviceMounted`) and the
 * libimobiledevice signal (`deviceDetected`). They diverge exactly when the
 * Apple Mobile Device driver is missing (Windows sees the iPhone as a
 * camera/MTP device the instant it's plugged in, but idevice_id -l returns 0),
 * which is surfaced as `driverMissingSuspected` — Zoe's exact fingerprint
 * (support ticket #64).
 */
export interface IphoneSyncDiagnostic {
  /**
   * BACKLOG-3418: whether iPhone checking was on, i.e. whether the probes below
   * ran at all. False → every other field is its default and nothing was spawned.
   */
  iphoneCheckingOn: boolean;
  /** libimobiledevice CLI tools available (idevice_id --version succeeds). */
  libimobiledeviceAvailable: boolean;
  /** libimobiledevice reachable on PATH/bundled — mirrors availability; kept as a distinct signal for macOS. */
  libimobiledeviceInPath: boolean;
  /** Count of devices from `idevice_id -l` (source of deviceDetected). */
  connectedDeviceCount: number;
  /** OS/USB level: Windows PnP sees an iPhone (or, on non-Windows, a device was detected). */
  deviceMounted: boolean;
  /** libimobiledevice level: connectedDeviceCount > 0. */
  deviceDetected: boolean;
  /** deviceMounted && !deviceDetected → Apple driver likely missing. */
  driverMissingSuspected: boolean;
  /** Trust/lock state when a device is present-but-unusable; null otherwise. */
  trustState: TrustErrorReason | null;
  /** Windows-only USB/driver/PnP block; null on other platforms. */
  windows: UsbRestrictionResult | null;
}

/**
 * Service for detecting connected iOS devices via USB.
 *
 * Events:
 * - 'device-connected': Emitted when a new device is connected
 * - 'device-disconnected': Emitted when a device is disconnected
 *
 * @example
 * ```typescript
 * const service = new DeviceDetectionService();
 * service.on('device-connected', (device) => {
 *   console.log('Device connected:', device.name);
 * });
 * service.start();
 * ```
 */
export class DeviceDetectionService extends EventEmitter {
  private pollInterval: NodeJS.Timeout | null = null;
  private connectedDevices: Map<string, iOSDevice> = new Map();
  private isPolling: boolean = false;
  private mockMode: boolean = false;
  private libimobiledeviceAvailable: boolean | null = null;
  /** BACKLOG-1354: Tracks whether we've already sent a Sentry warning for 0 devices found.
   *  Resets when devices are found, so we only fire once per "no devices" period. */
  private sentZeroDevicesWarning: boolean = false;
  /** BACKLOG-1582: Track UDIDs we've already attempted to auto-pair, to avoid spamming every poll */
  private autoPairAttempted: Set<string> = new Set();
  /** BACKLOG-1621: Whether we've already emitted tools-missing and backed off polling */
  private toolsMissingEmitted: boolean = false;
  /** BACKLOG-3996: a timed-out device listing is logged once per session, not per poll. */
  private listTimeoutLogged = false;
  /** BACKLOG-1621: Current polling interval (may be elevated when tools are missing) */
  private currentPollIntervalMs: number = MIN_POLL_INTERVAL_MS;
  /** BACKLOG-1627: Track trust-pending devices with last-attempt timestamp for back-off */
  private trustPendingDevices: Map<string, number> = new Map();
  /**
   * BACKLOG-3418: true while the app has asked for iPhone detection — set by
   * `start()` (after the Windows-on-ARM early return) and cleared by `stop()`.
   * The renderer's IPhoneSyncProvider is the only start/stop authority, and it
   * starts detection only for an account with iPhone checking on, so this flag
   * IS that account state, without a second copy of the renderer's rule here.
   * Support diagnostics read it so the iPhone helper is not run for accounts
   * with iPhone checking off (founder, 2026-10-07).
   */
  private detectionRequested: boolean = false;
  /**
   * BACKLOG-4182: the running Windows USB probe, and when the last one started
   * (`performance.now()`; null = the next empty listing may probe at once). `start()` and
   * `stop()` leave both alone: a restart does not end a probe that is still running.
   */
  private usbProbeInFlight: Promise<UsbRestrictionResult> | null = null;
  private usbProbeLastStartedAt: number | null = null;

  constructor() {
    super();
    this.mockMode = process.env.MOCK_DEVICE === "true";

    if (this.mockMode) {
      log.info("[DeviceDetection] Running in mock mode");
    }
  }

  /**
   * Checks if libimobiledevice CLI tools are available.
   * @returns Promise that resolves to true if available
   */
  async checkLibimobiledeviceAvailable(): Promise<boolean> {
    // BACKLOG-1621: When tools were previously missing, always re-check
    // so we detect when the user installs iTunes mid-session.
    if (this.libimobiledeviceAvailable !== null && !this.toolsMissingEmitted) {
      return this.libimobiledeviceAvailable;
    }

    // First check if we can use libimobiledevice at all (platform/mock check)
    if (!canUseLibimobiledevice()) {
      this.libimobiledeviceAvailable = false;
      log.warn(
        "[DeviceDetection] libimobiledevice not available on this platform",
      );
      return false;
    }

    // BACKLOG-3953: a removed tool file is named here. Through the shell below it read as
    // "not recognized", which this method cached as "no tools" for the whole session.
    const fileBlock = checkToolFilesForBlock("idevice_id");
    if (fileBlock) {
      this.handleToolBlock(fileBlock);
      return false;
    }

    try {
      const ideviceIdCmd = getCommand("idevice_id");
      log.info(`[DeviceDetection] Checking libimobiledevice at: ${ideviceIdCmd}`);
      // BACKLOG-3996: spawned directly, no shell (the shell made cmd.exe the child and
      // idevice_id a grandchild), and under the time limit. A timed-out check is NOT
      // cached: the next check runs it again.
      const probe = await this.runVersionProbe(ideviceIdCmd);
      if (probe === "timeout") {
        log.warn(
          `[DeviceDetection] idevice_id --version did not answer within ${IPHONE_QUERY_TIMEOUT_MS / 1000}s; treating tools as unavailable for this check only`,
        );
        return false;
      }
      if (probe !== "ok") throw probe;
      this.libimobiledeviceAvailable = true;

      // BACKLOG-1621: Tools became available after being missing — resume
      if (this.toolsMissingEmitted) {
        this.toolsMissingEmitted = false;
        log.info("[DeviceDetection] Tools now available after previously missing");
        this.emit("tools-available");
        this.resumeNormalPolling();
      }

      log.info("[DeviceDetection] libimobiledevice is available");
      return true;
    } catch (err) {
      this.libimobiledeviceAvailable = false;
      log.warn(
        "[DeviceDetection] libimobiledevice is not available - device detection will not work",
        err,
      );
      return false;
    }
  }

  /**
   * BACKLOG-3996: `idevice_id --version`. "ok" on exit 0, "timeout" when it did not
   * finish within the time limit (it is killed), otherwise the failure to rethrow.
   */
  private runVersionProbe(cmd: string): Promise<"ok" | "timeout" | Error> {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (v: "ok" | "timeout" | Error) => {
        if (settled) return;
        settled = true;
        supervision?.done();
        resolve(v);
      };
      let proc: ReturnType<typeof spawn>;
      try {
        proc = spawn(cmd, ["--version"], { windowsHide: true });
      } catch (spawnError) {
        resolve(spawnError instanceof Error ? spawnError : new Error(String(spawnError)));
        return;
      }
      const supervision = superviseIphoneTool(proc, {
        tool: "idevice_id",
        onTimeout: () => finish("timeout"),
      });
      proc.on("error", (err) => finish(err));
      proc.on("close", (code) => {
        finish(code === 0 ? "ok" : new Error(`idevice_id --version exited with code ${code}`));
      });
    });
  }

  /**
   * BACKLOG-3953: an iPhone tool never started (Windows). Same back-off as tools-missing
   * — `toolsMissingEmitted` makes the availability check run again on every slow poll,
   * so restoring the files clears it through `tools-available` — but a different event,
   * because "install Apple's tools" is the wrong advice for a removed file.
   */
  private handleToolBlock(block: ToolBlock): void {
    this.libimobiledeviceAvailable = false;
    if (this.toolsMissingEmitted) return;
    this.toolsMissingEmitted = true;
    log.warn(
      `[DeviceDetection] iPhone tool blocked (${block.kind}, ${block.tool}). ` +
        "Emitting tools-blocked and backing off polling.",
    );
    this.emit("tools-blocked", { userError: formatToolBlockedError(keeprInstallFolder()) });
    this.backOffPolling();
  }

  /**
   * Starts polling for connected devices.
   * @param intervalMs Polling interval in milliseconds (minimum 2000)
   */
  start(intervalMs: number = 2000): void {
    if (this.pollInterval) {
      log.warn("[DeviceDetection] Already running, stopping first");
      this.stop();
    }
    this.detectionRequested = true;

    const actualInterval = Math.max(intervalMs, MIN_POLL_INTERVAL_MS);
    this.currentPollIntervalMs = actualInterval;
    log.info(
      `[DeviceDetection] Starting device polling (interval: ${actualInterval}ms)`,
    );

    // Do an immediate check
    this.pollDevices();

    // Set up regular polling
    this.pollInterval = setInterval(() => {
      this.pollDevices();
    }, actualInterval);
  }

  /**
   * BACKLOG-3418 / BACKLOG-3927: whether iPhone checking is on. Callers outside
   * this class that would spawn the iPhone helper read this first.
   */
  isDetectionRequested(): boolean {
    return this.detectionRequested;
  }

  /**
   * Stops polling for devices.
   */
  stop(): void {
    this.detectionRequested = false;
    if (this.pollInterval) {
      log.info("[DeviceDetection] Stopping device polling");
      clearInterval(this.pollInterval);
      this.pollInterval = null;
    }
  }

  /**
   * BACKLOG-1621: Switch polling to a slow interval when tools are confirmed missing.
   * If tools become available later (user installs iTunes), checkLibimobiledeviceAvailable
   * will detect the change and resume normal polling.
   */
  private backOffPolling(): void {
    if (!this.pollInterval) return; // not currently polling
    // Already backed off — nothing to do
    if (this.currentPollIntervalMs === TOOLS_MISSING_POLL_INTERVAL_MS) return;

    clearInterval(this.pollInterval);
    this.currentPollIntervalMs = TOOLS_MISSING_POLL_INTERVAL_MS;
    log.info(
      `[DeviceDetection] Backed off polling to ${TOOLS_MISSING_POLL_INTERVAL_MS}ms`,
    );
    this.pollInterval = setInterval(() => {
      this.pollDevices();
    }, TOOLS_MISSING_POLL_INTERVAL_MS);
  }

  /**
   * BACKLOG-1621: Resume normal-speed polling after tools become available.
   */
  private resumeNormalPolling(): void {
    if (!this.pollInterval) return;
    if (this.currentPollIntervalMs === MIN_POLL_INTERVAL_MS) return;

    clearInterval(this.pollInterval);
    this.currentPollIntervalMs = MIN_POLL_INTERVAL_MS;
    log.info("[DeviceDetection] Resuming normal polling interval");
    this.pollInterval = setInterval(() => {
      this.pollDevices();
    }, MIN_POLL_INTERVAL_MS);
  }

  /**
   * Gets all currently connected devices.
   * @returns Array of connected devices
   */
  getConnectedDevices(): iOSDevice[] {
    return Array.from(this.connectedDevices.values());
  }

  /**
   * Run full diagnostic chain for troubleshooting device detection issues.
   * Reports each step to Sentry as breadcrumbs.
   * Called by startup health checks (TASK-2275) and settings diagnostics (TASK-2276).
   */
  async runDiagnosticChain(): Promise<DeviceDetectionDiagnostic> {
    const steps: DiagnosticStep[] = [];
    let connectedDeviceCount = 0;

    // Step 1: Platform check
    const platformStart = Date.now();
    const platformSupported =
      process.platform === "win32" || process.platform === "darwin";
    const platformStep: DiagnosticStep = {
      name: "platform_check",
      status: platformSupported ? "pass" : "fail",
      durationMs: Date.now() - platformStart,
      detail: `Platform: ${process.platform}`,
    };
    if (!platformSupported) {
      platformStep.error = `Unsupported platform: ${process.platform}`;
    }
    steps.push(platformStep);

    Sentry.addBreadcrumb({
      category: "diagnostics.device",
      message: `Platform check: ${platformStep.status}`,
      level: platformStep.status === "pass" ? "info" : "warning",
      data: { platform: process.platform },
    });

    // Step 2: libimobiledevice availability
    const toolStart = Date.now();
    let toolAvailable = false;
    const toolStep: DiagnosticStep = {
      name: "libimobiledevice_check",
      status: "fail",
      durationMs: 0,
    };

    if (!platformSupported) {
      toolStep.status = "skip";
      toolStep.detail = "Skipped: platform not supported";
    } else {
      try {
        // Reset cached value so we do a fresh check
        this.libimobiledeviceAvailable = null;
        toolAvailable = await this.checkLibimobiledeviceAvailable();
        toolStep.status = toolAvailable ? "pass" : "fail";
        toolStep.detail = toolAvailable
          ? "libimobiledevice is available"
          : "libimobiledevice not found";
        if (!toolAvailable) {
          toolStep.error = "libimobiledevice CLI tools not available";
        }
      } catch (err) {
        toolStep.status = "fail";
        toolStep.error =
          err instanceof Error ? err.message : "Unknown error checking tools";
      }
    }
    toolStep.durationMs = Date.now() - toolStart;
    steps.push(toolStep);

    Sentry.addBreadcrumb({
      category: "diagnostics.device",
      message: `libimobiledevice check: ${toolStep.status}`,
      level: toolStep.status === "pass" ? "info" : "warning",
      data: { available: toolAvailable },
    });

    // Step 3: Device enumeration
    const enumStart = Date.now();
    const enumStep: DiagnosticStep = {
      name: "device_enumeration",
      status: "fail",
      durationMs: 0,
    };
    let deviceUdids: string[] = [];

    if (!toolAvailable) {
      enumStep.status = "skip";
      enumStep.detail = "Skipped: libimobiledevice not available";
    } else {
      try {
        deviceUdids = await this.listDevices();
        enumStep.status = deviceUdids.length > 0 ? "pass" : "fail";
        enumStep.detail = `Found ${deviceUdids.length} device(s)`;
        if (deviceUdids.length === 0) {
          enumStep.error = "No devices detected via USB";
        }
      } catch (err) {
        enumStep.status = "fail";
        enumStep.error =
          err instanceof Error
            ? err.message
            : "Unknown error enumerating devices";
      }
    }
    enumStep.durationMs = Date.now() - enumStart;
    steps.push(enumStep);

    Sentry.addBreadcrumb({
      category: "diagnostics.device",
      message: `Device enumeration: ${enumStep.status}`,
      level: enumStep.status === "pass" ? "info" : "warning",
      data: { deviceCount: deviceUdids.length },
    });

    // Step 4: Device info (if devices found)
    const infoStart = Date.now();
    const infoStep: DiagnosticStep = {
      name: "device_info",
      status: "fail",
      durationMs: 0,
    };

    if (deviceUdids.length === 0) {
      infoStep.status = "skip";
      infoStep.detail = "Skipped: no devices to query";
    } else {
      try {
        let successCount = 0;
        for (const udid of deviceUdids) {
          try {
            await this.getDeviceInfo(udid);
            successCount++;
          } catch {
            // Individual device info failure is non-fatal
          }
        }
        connectedDeviceCount = successCount;
        infoStep.status = successCount > 0 ? "pass" : "fail";
        infoStep.detail = `Got info for ${successCount}/${deviceUdids.length} device(s)`;
        if (successCount === 0) {
          infoStep.error = "Failed to get info for any device";
        }
      } catch (err) {
        infoStep.status = "fail";
        infoStep.error =
          err instanceof Error
            ? err.message
            : "Unknown error getting device info";
      }
    }
    infoStep.durationMs = Date.now() - infoStart;
    steps.push(infoStep);

    Sentry.addBreadcrumb({
      category: "diagnostics.device",
      message: `Device info: ${infoStep.status}`,
      level: infoStep.status === "pass" ? "info" : "warning",
      data: { connectedDeviceCount },
    });

    // Determine overall status
    const passCount = steps.filter((s) => s.status === "pass").length;
    const failCount = steps.filter((s) => s.status === "fail").length;
    let overallStatus: "success" | "partial" | "failed";
    if (failCount === 0) {
      overallStatus = "success";
    } else if (passCount > 0) {
      overallStatus = "partial";
    } else {
      overallStatus = "failed";
    }

    // Summary breadcrumb
    Sentry.addBreadcrumb({
      category: "diagnostics.device",
      message: `Device detection diagnostic: ${overallStatus}`,
      level: overallStatus === "success" ? "info" : "warning",
      data: {
        steps: steps.map((s) => ({ name: s.name, status: s.status })),
      },
    });

    // Report failure to Sentry
    if (overallStatus === "failed") {
      Sentry.captureMessage("Device detection diagnostic failed", {
        level: "warning",
        tags: { platform: process.platform, diagnostic: "device_detection" },
        extra: { steps, connectedDeviceCount: 0 },
      });
    }

    return {
      timestamp: new Date().toISOString(),
      platform: process.platform,
      steps,
      overallStatus,
      connectedDeviceCount,
    };
  }

  /**
   * BACKLOG-1918: Collect a PII-safe iPhone-sync diagnostic snapshot for
   * support tickets. Composes existing plumbing:
   *  - libimobiledevice availability + device enumeration count
   *  - Windows USB/driver/PnP probe (checkCorporateUsbRestrictions) → deviceMounted
   *  - a fresh trust probe (getDeviceInfo error → parseTrustError) when a device
   *    is present-but-unusable
   *
   * `deviceMounted` (OS/USB level) vs `deviceDetected` (idevice_id -l) diverge
   * exactly when the Apple driver is missing → `driverMissingSuspected` (Zoe's
   * fingerprint, support ticket #64). Never returns a UDID or serial.
   */
  async collectIphoneSyncDiagnostics(): Promise<IphoneSyncDiagnostic> {
    const isWindows = process.platform === "win32";

    // BACKLOG-3418 (founder, 2026-10-07): run the iPhone helper (`idevice_id
    // --version` / `-l`, and `ideviceinfo` for trust) only when iPhone checking
    // is on for the account. Gated HERE, in main, so both callers are covered —
    // the support ticket (support:collect-diagnostics) and the support-access
    // report queue — and so the answer does not depend on a renderer component
    // sitting inside IPhoneSyncProvider. The Windows USB/PnP probe below is
    // not the iPhone helper and still runs.
    const iphoneCheckingOn = this.detectionRequested;

    // libimobiledevice availability (fresh check).
    let libimobiledeviceAvailable = false;
    if (iphoneCheckingOn) {
      try {
        // Reset cache so we reflect current reality (e.g. iTunes installed mid-session).
        this.libimobiledeviceAvailable = null;
        libimobiledeviceAvailable = await this.checkLibimobiledeviceAvailable();
      } catch {
        libimobiledeviceAvailable = false;
      }
    }

    // Device enumeration count (idevice_id -l).
    let udids: string[] = [];
    if (libimobiledeviceAvailable) {
      try {
        udids = await this.listDevices();
      } catch {
        udids = [];
      }
    }
    const connectedDeviceCount = udids.length;
    const deviceDetected = connectedDeviceCount > 0;

    // Windows USB/driver/PnP probe — Windows-only shell-outs; skip elsewhere.
    let windows: UsbRestrictionResult | null = null;
    if (isWindows) {
      try {
        windows = await this.runUsbProbeForDiagnostics();
      } catch {
        windows = null;
      }
    }

    // deviceMounted: OS/USB level. On Windows this is Windows PnP visibility.
    // On macOS there is no separate MTP mount, so the libimobiledevice
    // detection is the OS-level signal too.
    const deviceMounted = isWindows
      ? windows?.pnpDeviceFound ?? false
      : deviceDetected;

    // driverMissingSuspected: physically mounted but libimobiledevice can't see it.
    // Only meaningful when libimobiledevice was asked (BACKLOG-3418).
    const driverMissingSuspected = iphoneCheckingOn && deviceMounted && !deviceDetected;

    // Trust/lock state: only meaningful when a device is present-but-unusable.
    // Probe the first enumerated device; getDeviceInfo rejects with the stderr
    // in its message, which parseTrustError classifies.
    let trustState: TrustErrorReason | null = null;
    if (deviceDetected) {
      try {
        await this.getDeviceInfo(udids[0]);
        // Success → device is usable → no trust issue.
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        trustState = parseTrustError(message);
      }
    }

    return {
      iphoneCheckingOn,
      libimobiledeviceAvailable,
      // On non-Windows, availability == on-PATH/bundled reachability.
      libimobiledeviceInPath: libimobiledeviceAvailable,
      connectedDeviceCount,
      deviceMounted,
      deviceDetected,
      driverMissingSuspected,
      trustState,
      windows,
    };
  }

  /**
   * Polls for connected devices and emits appropriate events.
   */
  private async pollDevices(): Promise<void> {
    if (this.isPolling) {
      return; // Skip if previous poll is still running
    }

    this.isPolling = true;

    try {
      const currentUdids = await this.listDevices();
      const previousUdids = new Set(this.connectedDevices.keys());

      // BACKLOG-1354: Capture a warning once when polling finds 0 devices
      // but libimobiledevice IS available (suggests device present but untrusted/blocked)
      if (currentUdids.length === 0 && this.libimobiledeviceAvailable && !this.sentZeroDevicesWarning) {
        this.sentZeroDevicesWarning = true;
        Sentry.captureMessage("Device detection found 0 devices with libimobiledevice available", {
          level: "warning",
          tags: { component: "device_detection", platform: process.platform },
          extra: {
            libimobiledeviceAvailable: true,
            hint: "Device may be present but untrusted, locked, or blocked by corporate USB policy",
          },
        });
      } else if (currentUdids.length > 0) {
        // Reset flag when devices are found so we warn again if they disappear
        this.sentZeroDevicesWarning = false;
      }

      // Check for new devices
      for (const udid of currentUdids) {
        if (!previousUdids.has(udid)) {
          // BACKLOG-1627: If this device is trust-pending, back off instead of
          // hammering getDeviceInfo every 2s poll cycle
          const lastTrustAttempt = this.trustPendingDevices.get(udid);
          if (lastTrustAttempt && (Date.now() - lastTrustAttempt) < TRUST_PENDING_BACKOFF_MS) {
            // Still within back-off window — skip this device this cycle
            continue;
          }

          log.info(`[DeviceDetection] New device found: ${udid}, fetching info...`);
          try {
            const deviceInfo = await this.getDeviceInfo(udid);
            this.connectedDevices.set(udid, deviceInfo);

            log.info(
              `[DeviceDetection] Device connected: ${deviceInfo.name} (${udid})`,
            );
            Sentry.addBreadcrumb({
              category: "device.connect",
              message: `Device connected: ${deviceInfo.name} (${deviceInfo.productType})`,
              level: "info",
              data: { udid: udid.substring(0, 8) + "...", productType: deviceInfo.productType },
            });
            this.emit("device-connected", deviceInfo);
            // BACKLOG-1582: Clear auto-pair flag on successful connection
            this.autoPairAttempted.delete(udid);
            // BACKLOG-1627: Clear trust-pending state on successful connection
            this.trustPendingDevices.delete(udid);
          } catch (err) {
            const errorMessage = err instanceof Error ? err.message : String(err);

            // BACKLOG-1627: Parse trust-specific error from libimobiledevice stderr
            const trustReason = parseTrustError(errorMessage);

            if (trustReason) {
              // BACKLOG-1627: Record timestamp for back-off
              this.trustPendingDevices.set(udid, Date.now());

              // BACKLOG-1631: Breadcrumb for trust-related errors
              const truncatedUdid = udid.substring(0, 8) + "...";
              Sentry.addBreadcrumb({
                category: "iphone.sync",
                message: "Device needs trust",
                level: "info",
                data: { reason: trustReason, udid: truncatedUdid },
              });

              log.warn(
                `[DeviceDetection] Device ${udid} trust issue: ${trustReason} (${errorMessage})`,
              );
            } else {
              log.error(
                `[DeviceDetection] Failed to get info for device ${udid}:`,
                err,
              );
            }

            // BACKLOG-1582: Device visible but not trusted — auto-attempt pairing
            if (!this.autoPairAttempted.has(udid)) {
              this.autoPairAttempted.add(udid);
              log.info(`[DeviceDetection] Auto-attempting pair for untrusted device: ${udid}`);
              // BACKLOG-1627: Include trust reason in event so UI can differentiate
              this.emit("device-needs-trust", { udid, reason: trustReason || "unknown" });
              this.pairDevice(udid).catch(() => {
                // Fire-and-forget — pairDevice logs its own errors
              });
            } else if (trustReason) {
              // BACKLOG-1627: Already attempted pair but reason may have changed
              // (e.g., locked -> trust_pending), re-emit event with updated reason
              this.emit("device-needs-trust", { udid, reason: trustReason });
            }
          }
        }
      }

      // Check for disconnected devices
      for (const udid of previousUdids) {
        if (!currentUdids.includes(udid)) {
          const device = this.connectedDevices.get(udid);
          if (device) {
            device.isConnected = false;
            this.connectedDevices.delete(udid);

            log.info(
              `[DeviceDetection] Device disconnected: ${device.name} (${udid})`,
            );
            Sentry.addBreadcrumb({
              category: "device.disconnect",
              message: `Device disconnected: ${device.name} (${device.productType})`,
              level: "info",
              data: { udid: udid.substring(0, 8) + "...", productType: device.productType },
            });
            this.emit("device-disconnected", device);
            // BACKLOG-1582: Clear auto-pair flag so next plug-in can auto-pair
            this.autoPairAttempted.delete(udid);
            // BACKLOG-1627: Clear trust-pending state on disconnect
            this.trustPendingDevices.delete(udid);
          }
        }
      }
    } catch (err) {
      log.error("[DeviceDetection] Error polling devices:", err);
    } finally {
      this.isPolling = false;
    }
  }

  /**
   * Lists UDIDs of all connected devices.
   * @returns Promise that resolves to array of device UDIDs
   */
  async listDevices(): Promise<string[]> {
    return (await this.listDevicesWithOutcome()).udids;
  }

  /**
   * BACKLOG-3598: list connected UDIDs, or `null` when idevice_id could not answer.
   *
   * `listDevices` resolves `[]` both for "no phone connected" and for "idevice_id
   * failed", so one failed poll reads as an unplug. This tells them apart: `idevice_id
   * -l` exits 0 with empty output when no phone is connected (measured on macOS,
   * Homebrew libimobiledevice 1.4.0; the bundled Windows binary is NOT measured), and
   * prints "Unable to retrieve device list" with a non-zero exit when it could not get
   * the list. A spawn error or missing tools is also `null`. If a platform exits
   * non-zero on an empty list, an unplug there is never confirmed and the backup is
   * left to the watchdog, as before BACKLOG-3598.
   */
  async probeConnectedUdids(): Promise<string[] | null> {
    const { udids, ok } = await this.listDevicesWithOutcome();
    return ok ? udids : null;
  }

  private async listDevicesWithOutcome(): Promise<{ udids: string[]; ok: boolean }> {
    // Mock mode returns fake device
    if (this.mockMode) {
      return { udids: [MOCK_DEVICE.udid], ok: true };
    }

    // Check if libimobiledevice is available
    const available = await this.checkLibimobiledeviceAvailable();
    if (!available) {
      return { udids: [], ok: false };
    }

    return new Promise((resolve) => {
      const ideviceIdCmd = getCommand("idevice_id");
      // Don't log every poll - too noisy (runs every 2 seconds)
      // BACKLOG-3953: spawn() THROWS on Windows for EPERM / UNKNOWN; that used to be an
      // unhandled rejection of this promise, with nothing shown to the user.
      let proc: ReturnType<typeof spawn>;
      try {
        proc = spawn(ideviceIdCmd, ["-l"]);
      } catch (spawnError) {
        log.error("[DeviceDetection] Could not start idevice_id:", spawnError);
        const block = detectToolBlock("idevice_id", { error: spawnError });
        if (block) this.handleToolBlock(block);
        resolve({ udids: [], ok: false });
        return;
      }
      let stdout = "";
      let stderr = "";

      // BACKLOG-3996: time limit. A listing that never answered used to hold the poll
      // forever (`isPolling` never cleared, so detection stopped for the session). A
      // timed-out listing is UNKNOWN (ok:false), never "no devices" — the unplug confirm
      // reads ok:true with no UDIDs as "unplugged" and would cancel a running backup.
      let spawnFailed = false;
      let timedOut = false;
      const supervision = superviseIphoneTool(proc, {
        tool: "idevice_id",
        onTimeout: () => {
          timedOut = true;
          if (!this.listTimeoutLogged) {
            this.listTimeoutLogged = true;
            log.warn(
              `[DeviceDetection] idevice_id -l did not answer within ${IPHONE_QUERY_TIMEOUT_MS / 1000}s; stopped it (logged once per session)`,
            );
          }
          resolve({ udids: [], ok: false });
        },
      });

      proc.stdout?.on("data", (data) => {
        stdout += data.toString();
      });

      proc.stderr?.on("data", (data) => {
        stderr += data.toString();
      });

      proc.on("close", (code) => {
        supervision.done();
        if (spawnFailed || timedOut) {
          // BACKLOG-3953: the 'error' handler below already resolved this poll.
          // BACKLOG-3996: or the time limit did; the killed process's exit means nothing.
          return;
        }
        if (code !== 0) {
          // BACKLOG-3953: only the DLL-not-found exit with a stat miss counts here;
          // every other exit (including -1 "Unable to retrieve device list") does not.
          const block = detectToolBlock("idevice_id", { exitCode: code });
          if (block) this.handleToolBlock(block);
          if (stderr.trim()) {
            log.debug(`[DeviceDetection] idevice_id stderr: ${stderr.trim()}`);
            Sentry.addBreadcrumb({
              category: "device.detection",
              message: `idevice_id failed with code ${code}`,
              level: "warning",
              data: { exitCode: code, stderr: stderr.substring(0, 200) },
            });
          }
          // Treated as "no devices" by `listDevices` (the original comment here called a
          // non-zero exit with no devices "normal"; on macOS 1.4.0 an empty list exits 0
          // — see probeConnectedUdids). BACKLOG-3598: not a successful
          // listing — `probeConnectedUdids` reports it as unknown.
          resolve({ udids: [], ok: false });
          return;
        }

        const rawUdids = stdout
          .trim()
          .split("\n")
          .filter((line) => line.trim().length > 0);

        // SECURITY (TASK-601): Validate UDIDs returned from idevice_id
        // While this command is trusted, we validate its output as defense-in-depth
        // before using these UDIDs in subsequent spawn calls (getDeviceInfo, etc.)
        const validUdids = rawUdids.filter((udid) => {
          const valid = isValidDeviceUdid(udid);
          if (!valid) {
            log.warn(`[DeviceDetection] Ignoring invalid UDID format: ${udid}`);
          }
          return valid;
        });

        // BACKLOG-4182: a phone is listed, so the next empty listing is a state change
        // and gets a fresh USB probe. A failed listing never reaches this line.
        if (validUdids.length > 0) {
          this.usbProbeLastStartedAt = null;
        }

        // BACKLOG-1354: When idevice_id succeeds but finds 0 devices,
        // add Sentry breadcrumb with diagnostic context for remote troubleshooting
        if (validUdids.length === 0) {
          Sentry.addBreadcrumb({
            category: "iphone.detection",
            message: "idevice_id returned empty device list",
            level: "info",
            data: {
              platform: process.platform,
              libimobiledeviceAvailable: true,
              exitCode: code,
              stderr: stderr.trim().substring(0, 200) || "(none)",
            },
          });

          // BACKLOG-1354: On Windows, check for corporate USB restrictions
          // by probing whether the Apple USB driver is loaded and if the device
          // appears in Windows PnP at all. This runs asynchronously and logs to
          // Sentry breadcrumbs — it does NOT block the resolve.
          // BACKLOG-4182: one at a time, and at most one per USB_PROBE_MIN_INTERVAL_MS.
          if (process.platform === "win32") {
            this.probeUsbAfterEmptyList();
          }
        }

        // Only log device count changes, not every poll
        // The pollDevices() method will log when devices connect/disconnect
        resolve({ udids: validUdids, ok: true });
      });

      proc.on("error", (err) => {
        supervision.done();
        if (timedOut) return;
        spawnFailed = true;
        log.error("[DeviceDetection] Failed to spawn idevice_id:", err);
        Sentry.addBreadcrumb({
          category: "iphone.detection",
          message: `Failed to spawn idevice_id: ${err.message}`,
          level: "error",
          data: { platform: process.platform },
        });

        // BACKLOG-3953: a removed file or a refused launch is named as a block (Windows).
        const block = detectToolBlock("idevice_id", { error: err });
        if (block) {
          this.handleToolBlock(block);
        } else if ((err as NodeJS.ErrnoException).code === "ENOENT") {
          // BACKLOG-1621: Detect ENOENT (executable not found) and mark tools unavailable
          this.libimobiledeviceAvailable = false;
          if (!this.toolsMissingEmitted) {
            this.toolsMissingEmitted = true;
            log.warn(
              "[DeviceDetection] libimobiledevice tools not found (ENOENT). " +
              "Emitting tools-missing and backing off to 60s polling.",
            );
            // BACKLOG-1631: Alert Sentry when tools are missing
            Sentry.captureMessage("libimobiledevice tools not found (ENOENT)", {
              level: "warning",
              tags: { category: "iphone.sync", operation: "tools-detection" },
            });
            this.emit("tools-missing");
            this.backOffPolling();
          }
        }

        resolve({ udids: [], ok: false });
      });
    });
  }

  /**
   * Gets detailed information about a specific device.
   * @param udid Device unique identifier
   * @returns Promise that resolves to device information
   *
   * SECURITY (TASK-601): UDID is validated before use in spawn() to prevent
   * command injection. The UDID can come from listDevices() output or from
   * external callers via IPC.
   */
  async getDeviceInfo(udid: string): Promise<iOSDevice> {
    // Mock mode returns fake device info
    if (this.mockMode) {
      return { ...MOCK_DEVICE };
    }

    // SECURITY: Validate UDID before spawning process
    let validatedUdid: string;
    try {
      validatedUdid = validateDeviceUdid(udid);
    } catch (error) {
      log.error("[DeviceDetection] Invalid UDID:", error);
      throw new Error(
        error instanceof ValidationError
          ? error.message
          : "Invalid device UDID format",
      );
    }

    return new Promise((resolve, reject) => {
      const ideviceinfoCmd = getCommand("ideviceinfo");
      log.debug(`[DeviceDetection] Running: ${ideviceinfoCmd} -u ${validatedUdid}`);
      const proc = spawn(ideviceinfoCmd, ["-u", validatedUdid]);
      let stdout = "";
      let stderr = "";
      // BACKLOG-3996: time limit. The message deliberately carries none of the strings
      // parseTrustError reads as a trust state.
      let settled = false;
      const supervision = superviseIphoneTool(proc, {
        tool: "ideviceinfo",
        onTimeout: () => {
          settled = true;
          log.warn(
            `[DeviceDetection] ideviceinfo (device info) did not answer within ${IPHONE_QUERY_TIMEOUT_MS / 1000}s; stopped it`,
          );
          reject(new Error(`ideviceinfo timed out after ${IPHONE_QUERY_TIMEOUT_MS / 1000}s`));
        },
      });

      proc.stdout.on("data", (data) => {
        stdout += data.toString();
      });

      proc.stderr.on("data", (data) => {
        stderr += data.toString();
      });

      proc.on("close", (code) => {
        supervision.done();
        if (settled) return;
        settled = true;
        if (code !== 0) {
          // BACKLOG-1354: Breadcrumb when ideviceinfo fails for a specific device
          Sentry.addBreadcrumb({
            category: "iphone.detection",
            message: `ideviceinfo failed for device`,
            level: "warning",
            data: {
              udid: validatedUdid.substring(0, 8) + "...",
              exitCode: code,
              stderr: stderr.trim().substring(0, 200),
              platform: process.platform,
            },
          });
          reject(
            new Error(`ideviceinfo exited with code ${code}: ${stderr.trim()}`),
          );
          return;
        }

        try {
          const device = this.parseDeviceInfo(udid, stdout);
          resolve(device);
        } catch (err) {
          reject(err);
        }
      });

      proc.on("error", (err) => {
        supervision.done();
        if (settled) return;
        settled = true;
        Sentry.addBreadcrumb({
          category: "iphone.detection",
          message: `Failed to spawn ideviceinfo: ${err.message}`,
          level: "error",
          data: { udid: validatedUdid.substring(0, 8) + "...", platform: process.platform },
        });
        reject(new Error(`Failed to spawn ideviceinfo: ${err.message}`));
      });
    });
  }

  /**
   * BACKLOG-1582: Send a pairing request to a device.
   * This triggers the "Trust This Computer?" prompt on the iPhone.
   * @param udid Device UDID
   * @returns Promise that resolves with the pair result
   */
  async pairDevice(udid: string): Promise<{ success: boolean; needsTrust: boolean; error?: string }> {
    // SECURITY: Validate UDID before spawning process
    let validatedUdid: string;
    try {
      validatedUdid = validateDeviceUdid(udid);
    } catch (error) {
      log.error("[DeviceDetection] Invalid UDID for pairing:", error);
      return { success: false, needsTrust: false, error: "Invalid device UDID" };
    }

    return new Promise((resolve) => {
      const idevicepairCmd = getCommand("idevicepair");
      log.info(`[DeviceDetection] Requesting pair for device: ${validatedUdid}`);

      const proc = spawn(idevicepairCmd, ["pair", "-u", validatedUdid]);
      let stdout = "";
      let stderr = "";
      // BACKLOG-3996: time limit. `pair` returns at once with a trust message; it does
      // not wait for the user to tap Trust.
      let settled = false;
      const supervision = superviseIphoneTool(proc, {
        tool: "idevicepair",
        onTimeout: () => {
          settled = true;
          log.warn(
            `[DeviceDetection] idevicepair did not answer within ${IPHONE_QUERY_TIMEOUT_MS / 1000}s; stopped it`,
          );
          resolve({ success: false, needsTrust: false, error: "timeout" });
        },
      });

      proc.stdout.on("data", (data) => { stdout += data.toString(); });
      proc.stderr.on("data", (data) => { stderr += data.toString(); });

      proc.on("close", (code) => {
        supervision.done();
        if (settled) return;
        settled = true;
        const output = (stdout + stderr).toLowerCase();
        if (code === 0 && output.includes("success")) {
          log.info(`[DeviceDetection] Pairing successful for device: ${validatedUdid}`);
          resolve({ success: true, needsTrust: false });
        } else if (output.includes("trust") || output.includes("accept")) {
          log.info(`[DeviceDetection] Trust prompt sent to device: ${validatedUdid}`);
          resolve({ success: false, needsTrust: true });
        } else {
          log.warn(`[DeviceDetection] Pair failed: ${stdout.trim()} ${stderr.trim()}`);
          resolve({ success: false, needsTrust: false, error: stdout.trim() || stderr.trim() });
        }
      });

      proc.on("error", (err) => {
        supervision.done();
        if (settled) return;
        settled = true;
        log.error("[DeviceDetection] Failed to spawn idevicepair:", err);
        resolve({ success: false, needsTrust: false, error: err.message });
      });
    });
  }

  /**
   * Parses the output of ideviceinfo command.
   * @param udid Device UDID
   * @param output Raw output from ideviceinfo
   * @returns Parsed device information
   */
  private parseDeviceInfo(udid: string, output: string): iOSDevice {
    const lines = output.split("\n");
    const info: Record<string, string> = {};

    for (const line of lines) {
      const colonIndex = line.indexOf(":");
      if (colonIndex > 0) {
        const key = line.substring(0, colonIndex).trim();
        const value = line.substring(colonIndex + 1).trim();
        info[key] = value;
      }
    }

    return {
      udid,
      name: info["DeviceName"] || "Unknown Device",
      productType: info["ProductType"] || "Unknown",
      productVersion: info["ProductVersion"] || "Unknown",
      serialNumber: info["SerialNumber"] || "Unknown",
      isConnected: true,
    };
  }

  /**
   * BACKLOG-4182: run the Windows USB probe, or join the one already running. The slot
   * is released only when the probe settles, so two do not run at the same time unless
   * ending a timed-out program fails: the probe then settles while it may still run.
   */
  private runUsbProbe(): Promise<UsbRestrictionResult> {
    if (this.usbProbeInFlight) return this.usbProbeInFlight;
    // Monotonic: a change of the PC's clock must not shorten or stretch the interval.
    this.usbProbeLastStartedAt = performance.now();
    const probe = this.checkCorporateUsbRestrictions().finally(() => {
      this.usbProbeInFlight = null;
    });
    this.usbProbeInFlight = probe;
    return probe;
  }

  /**
   * BACKLOG-4182: the probe for an empty listing, fire-and-forget. Skipped while one is
   * running or when one started less than USB_PROBE_MIN_INTERVAL_MS ago.
   */
  private probeUsbAfterEmptyList(): void {
    if (this.usbProbeInFlight) return;
    const lastStartedAt = this.usbProbeLastStartedAt;
    if (
      lastStartedAt !== null &&
      performance.now() - lastStartedAt < USB_PROBE_MIN_INTERVAL_MS
    ) {
      return;
    }
    this.runUsbProbe().catch(() => {
      // Fire-and-forget diagnostic — errors are non-fatal
    });
  }

  /**
   * BACKLOG-4182: the probe for a diagnostics run. Ignores the interval (a ticket
   * describes the PC now) and never waits longer than USB_PROBE_DIAGNOSTICS_WAIT_MS:
   * null after that. The limit ends only this wait. The probe keeps its slot, because
   * its process may still be running.
   */
  private async runUsbProbeForDiagnostics(): Promise<UsbRestrictionResult | null> {
    let waitTimer: ReturnType<typeof setTimeout> | undefined;
    const waitLimit = new Promise<null>((resolve) => {
      waitTimer = setTimeout(() => resolve(null), USB_PROBE_DIAGNOSTICS_WAIT_MS);
    });
    try {
      return await Promise.race([this.runUsbProbe(), waitLimit]);
    } finally {
      clearTimeout(waitTimer);
    }
  }

  /**
   * BACKLOG-1354 / BACKLOG-1918: Check for corporate USB restrictions on Windows.
   * Probes whether the Apple Mobile Device USB Driver service is queryable
   * and whether Windows PnP sees any Apple/iPhone entries.
   * Results are logged to Sentry breadcrumbs for remote diagnostics AND
   * returned as a structured result so callers (e.g. support diagnostics)
   * can surface the driver-missing fingerprint. Errors are non-fatal — on
   * failure a safe default (`not_found` / no PnP device) is returned.
   *
   * Windows-only: on other platforms the shell-outs (`sc`, PowerShell
   * `Get-PnpDevice`) do not exist, so callers should not invoke this off
   * win32. It is defensively wrapped so an accidental non-Windows call still
   * resolves to a safe default.
   *
   * BACKLOG-4182: call it through `runUsbProbe()`, never directly. Both commands start
   * without a shell, so the timeout is aimed at the program itself and this settles once
   * that program is gone, unless ending it fails: it may then still be running.
   */
  private async checkCorporateUsbRestrictions(): Promise<UsbRestrictionResult> {
    const execFileAsync = promisify(execFile);
    let usbDriverStatus: UsbRestrictionResult["appleUsbDriverService"];
    let pnpDeviceFound = false;
    let pnpStatus = "unknown";

    // Check Apple Mobile Device USB Driver service status. Its catch takes
    // every failure, so it needs no outer guard and always assigns a status.
    try {
      const { stdout: scOutput } = await execFileAsync(
        scPath(),
        ["query", "Apple Mobile Device USB Driver"],
        { timeout: 5000, windowsHide: true },
      );
      if (scOutput.includes("RUNNING")) {
        usbDriverStatus = "running";
      } else if (scOutput.includes("STOPPED")) {
        usbDriverStatus = "stopped";
      } else {
        usbDriverStatus = "other";
      }
    } catch {
      usbDriverStatus = "not_found";
    }

    try {
      // Check if Windows PnP sees any Apple/iPhone USB device.
      // BACKLOG-1918: `wmic` is removed on Windows 11 24H2+ (build 26200+), so it
      // throws ENOENT/"not recognized" there and this probe always came back
      // empty on modern Windows. Use PowerShell's Get-PnpDevice instead — it
      // ships with every supported Windows version. Match on Apple/iPhone in the
      // friendly name OR the Apple USB vendor ID (VID_05AC) in the InstanceId,
      // since some OEM/driver states report a generic "USB Composite Device"
      // name but still carry Apple's VID.
      try {
        const { stdout: pnpOutput } = await execFileAsync(
          powershellPath(),
          [
            "-NoProfile",
            "-Command",
            'Get-PnpDevice | Where-Object { $_.FriendlyName -like \'*Apple*\' -or $_.FriendlyName -like \'*iPhone*\' -or $_.InstanceId -like \'*VID_05AC*\' } | Select-Object FriendlyName, Status | Format-List',
          ],
          { timeout: 5000, windowsHide: true },
        );
        if (pnpOutput.trim()) {
          pnpDeviceFound = true;
          pnpStatus = pnpOutput.trim().substring(0, 200);
        }
      } catch {
        // PowerShell may not be available or query may fail — non-fatal
        pnpStatus = "query_failed";
      }

      Sentry.addBreadcrumb({
        category: "iphone.detection",
        message: "Corporate USB restriction check",
        level: "info",
        data: {
          appleUsbDriverService: usbDriverStatus,
          pnpDeviceFound,
          pnpStatus,
          hint: pnpDeviceFound && usbDriverStatus === "not_found"
            ? "Device physically connected but Apple USB driver not installed"
            : !pnpDeviceFound
              ? "No Apple/iPhone USB device visible to Windows — may be blocked by policy"
              : "Device and driver present",
        },
      });
    } catch (err) {
      log.debug("[DeviceDetection] Corporate USB check failed:", err);
    }

    return { appleUsbDriverService: usbDriverStatus, pnpDeviceFound, pnpStatus };
  }

  /**
   * Gets device storage information for estimating backup size.
   * Uses ideviceinfo -q com.apple.disk_usage to query disk usage.
   * @param udid Device UDID
   * @returns Storage info with estimated backup size
   *
   * SECURITY (TASK-601): UDID is validated before use in spawn() to prevent
   * command injection.
   *
   * BACKLOG-3996: the query has a time limit and stops when `options.signal` aborts
   * (Cancel). Either way it resolves null; `onTimeout` says which null was a time-out.
   *
   * BACKLOG-4124: `onNoAnswer` says which null was "the phone never answered": the
   * tool exited 0 without writing a single byte (libimobiledevice gave up after its own
   * receive waits). Still resolves null.
   */
  async getDeviceStorageInfo(
    udid: string,
    options: { signal?: AbortSignal; onTimeout?: () => void; onNoAnswer?: () => void } = {},
  ): Promise<DeviceStorageInfo | null> {
    try {
      // SECURITY: Validate UDID before spawning process
      let validatedUdid: string;
      try {
        validatedUdid = validateDeviceUdid(udid);
      } catch (error) {
        log.error("[DeviceDetection] Invalid UDID for storage info:", error);
        return null;
      }

      const ideviceinfoCmd = getCommand("ideviceinfo");
      // BACKLOG-3422: the UDID is NOT logged. `deviceTag` is a one-way 8-hex digest of
      // it, so two runs against the same phone correlate inside one log file and the
      // identifier itself never reaches a log the founder pastes into a public issue.
      // A UDID *prefix* would have correlated too, and is a substring of the real
      // identifier — hence the digest.
      const deviceTag = deviceLogTag(validatedUdid);
      // Promoted from log.debug (BACKLOG-3422). Two reasons. The founder's build
      // records nothing below `info` (established by BACKLOG-2925, which is why the
      // keysSeen warning sits at warn), and this line is the ONLY thing that covers a
      // `close` that never fires: a start line with no [STORAGE-QUERY] line after it is
      // itself a diagnosis.
      log.info(`[DeviceDetection] [STORAGE-QUERY] start device=${deviceTag}`);

      return new Promise((resolve) => {
        // Query disk usage domain for storage information
        // SECURITY: validatedUdid has been validated
        const startedAt = Date.now();
        const proc = spawn(ideviceinfoCmd, ["-u", validatedUdid, "-q", "com.apple.disk_usage"]);
        // BACKLOG-3996: time limit + Cancel. Before this a held query was waited on for
        // as long as it was held, and Cancel left it running.
        let settled = false;
        const supervision = superviseIphoneTool(proc, {
          tool: "ideviceinfo",
          signal: options.signal,
          onTimeout: () => {
            settled = true;
            log.warn(
              `[DeviceDetection] [STORAGE-QUERY] device=${deviceTag} timed out after ${IPHONE_QUERY_TIMEOUT_MS}ms firstByteMs=${firstByteMs ?? "none"}; stopped it`,
            );
            options.onTimeout?.();
            resolve(null);
          },
          onAbort: () => {
            settled = true;
            log.info(`[DeviceDetection] [STORAGE-QUERY] device=${deviceTag} cancelled; stopped it`);
            resolve(null);
          },
        });
        let stdout = "";
        let stderr = "";
        // BACKLOG-3422: byte counts come off the Buffer chunks, NOT off `stdout.length`,
        // which is UTF-16 code units and only coincides with bytes for ASCII.
        let stdoutBytes = 0;
        let stderrBytes = 0;
        // Elapsed ms to the FIRST byte of stdout, or null if the process never wrote
        // one. This is the field that separates the two states the 2026-09-17 log could
        // not tell apart: "the process never answered" (null, with a long elapsedMs)
        // from "the query answered and said nothing usable" (a number).
        let firstByteMs: number | null = null;

        proc.stdout.on("data", (data) => {
          if (firstByteMs === null) firstByteMs = Date.now() - startedAt;
          stdoutBytes += Buffer.isBuffer(data) ? data.length : Buffer.byteLength(String(data));
          stdout += data.toString();
        });

        proc.stderr.on("data", (data) => {
          stderrBytes += Buffer.isBuffer(data) ? data.length : Buffer.byteLength(String(data));
          stderr += data.toString();
        });

        proc.on("close", (code, signal) => {
          // BACKLOG-3422 — the instrument. Emitted on EVERY close, before the exit-code
          // branch, because the failure this exists for exits 0.
          //
          // On 2026-09-17 this query took 60.036s and then 60.047s, twice, and produced
          // empty stdout, empty stderr and exit 0. None of that was recorded: the 60s
          // was recovered by subtracting two unrelated log timestamps by eye, and the
          // success path recorded no duration at all, so there was no baseline to
          // compare against. Replicated on demand the same query answers in 40-60ms.
          //
          // `signal` is carried because the close handler previously took only `code`:
          // a signalled kill arrives as `code=null` and went down the non-zero branch
          // with empty stderr, indistinguishable from several other things.
          //
          // WHY the query stalls is NOT established — see the item. This line does not
          // explain it; it records enough that the next occurrence can be read off the
          // log instead of re-derived.
          log.info(
            `[DeviceDetection] [STORAGE-QUERY] device=${deviceTag} elapsedMs=${Date.now() - startedAt} firstByteMs=${firstByteMs ?? "none"} exitCode=${code} signal=${signal ?? "none"} stdoutBytes=${stdoutBytes} stderrBytes=${stderrBytes}`,
          );
          supervision.done();
          // BACKLOG-3996: already settled by the time limit or Cancel. The line above is
          // still written (it records the kill); nothing else runs.
          if (settled) return;
          settled = true;

          if (code !== 0) {
            log.warn(`[DeviceDetection] Failed to get storage info: ${stderr}`);
            resolve(null);
            return;
          }

          // BACKLOG-4124: exit 0 and not one byte of stdout = the phone never answered.
          // Only reached when the query was not already settled by the time limit or
          // Cancel (above), and only for exit 0. A prompt answer with nothing usable has
          // a first byte and is NOT this case.
          if (firstByteMs === null) {
            // Not tagged [STORAGE-QUERY]: that tag is one line per close (BACKLOG-3422).
            log.warn(`[DeviceDetection] Storage query exited 0 with no answer from the phone device=${deviceTag}`);
            options.onNoAnswer?.();
          }

          try {
            const storageInfo = this.parseStorageInfo(stdout);
            if (storageInfo === null) {
              // BACKLOG-2925 (second pass): the query SUCCEEDED (exit 0) and still did
              // not carry the fields. That is "we do not know", and it must not be
              // handed on as a device with 0 bytes of capacity — see parseStorageInfo.
              //
              // stderr is reported because the exit code already told us nothing: on
              // the founder's 2026-08-27 run the process exited 0, so this branch is
              // the ONLY place a lockdownd complaint can still be observed.
              //
              // BACKLOG-3422: `stderrBytes` now counts BYTES. It read `stderr.length`,
              // which is UTF-16 code units and only coincides with bytes for ASCII.
              log.warn(
                `[DeviceDetection] Storage query exited 0 but reported no usable capacity; treating device storage as UNKNOWN. stderrBytes=${stderrBytes}${stderr.trim() ? ` stderrFirstLine=${JSON.stringify(stderr.trim().split("\n")[0])}` : ""}`,
              );
              resolve(null);
              return;
            }
            log.info(`[DeviceDetection] Storage info: ${JSON.stringify(storageInfo)}`);
            resolve(storageInfo);
          } catch (err) {
            log.error("[DeviceDetection] Failed to parse storage info:", err);
            resolve(null);
          }
        });

        proc.on("error", (err) => {
          supervision.done();
          if (settled) return;
          settled = true;
          log.error("[DeviceDetection] Failed to spawn ideviceinfo for storage:", err);
          resolve(null);
        });
      });
    } catch (err) {
      log.error("[DeviceDetection] Exception getting storage info:", err);
      return null;
    }
  }

  /**
   * Parses storage information from ideviceinfo disk_usage output.
   *
   * Common fields returned by ideviceinfo -q com.apple.disk_usage:
   * - TotalDataCapacity: Total device storage capacity in bytes
   * - TotalDataAvailable: Available free space in bytes
   * - TotalDiskCapacity: Total disk capacity (may be same as TotalDataCapacity)
   * - TotalSystemAvailable: System available space
   * - TotalSystemCapacity: System capacity
   *
   * @param output Raw output from ideviceinfo -q com.apple.disk_usage
   * @returns Parsed storage info, or `null` when the output does not carry a
   *          usable capacity reading — see BACKLOG-2925 below.
   */
  private parseStorageInfo(output: string): DeviceStorageInfo | null {
    const lines = output.split("\n");
    const info: Record<string, string> = {};

    for (const line of lines) {
      const colonIndex = line.indexOf(":");
      if (colonIndex > 0) {
        const key = line.substring(0, colonIndex).trim();
        const value = line.substring(colonIndex + 1).trim();
        info[key] = value;
      }
    }

    // Log all available fields for debugging
    log.debug("[DeviceDetection] Storage info raw fields:", info);

    // BACKLOG-2925 (second pass): these lookups used to end in `|| "0"`, so an output
    // carrying NONE of the four field names produced
    // `{totalCapacity: 0, availableSpace: 0, usedSpace: 0, estimatedBackupSize: 0}` —
    // a confident statement that the iPhone has no storage at all. That object is what
    // the founder's 2026-08-27 23:36:56 run returned, and 0 x any headroom is 0, so
    // the disk guard downstream "passed" on 15 GB free against a backup that had
    // measured 58.8 GB. `0` was never a measurement; it was "we could not find out"
    // wearing a number, which is the founder's BACKLOG-2886 rule verbatim.
    //
    // The fallback is now REMOVED rather than widened. A reading is returned only when
    // the device actually reported a capacity; anything else is `null` (= unknown) and
    // the caller must handle it. Deliberately NOT a "best guess" default: a wrong
    // number is spendable by a guard, an absent one is not.
    const totalCapacity = parseByteField(
      info["TotalDataCapacity"] ?? info["TotalDiskCapacity"],
    );
    const availableSpace = parseByteField(
      info["TotalDataAvailable"] ?? info["TotalSystemAvailable"],
    );

    // VALIDITY IS A PREDICATE ON THE FIELDS, NOT ON THE FINAL NUMBER. Checking only
    // `estimatedBackupSize > 0` at the end would let "capacity present, available
    // absent" through as `used = total`, i.e. a phone reported 100% full — wrong, and
    // wrong in the direction that reads as a LARGER backup, which no guard would
    // question.
    if (
      totalCapacity === null ||
      availableSpace === null ||
      totalCapacity <= 0 ||
      availableSpace < 0 ||
      availableSpace > totalCapacity
    ) {
      // Field NAMES only — never values. This is the half of BACKLOG-2925 that is
      // still unexplained (why a connected, responding device reports nothing), and
      // it is logged at WARN because the founder's run proves `log.debug` is not
      // captured at the level his build runs at: the pre-existing raw-fields debug
      // line above recorded nothing on the one run where it mattered.
      log.warn(
        `[DeviceDetection] disk_usage output carried no usable capacity. keysSeen=${JSON.stringify(Object.keys(info))} lines=${lines.length} totalParsed=${totalCapacity} availableParsed=${availableSpace}`,
      );
      return null;
    }

    const usedSpace = totalCapacity - availableSpace;

    log.info(`[DeviceDetection] Storage: total=${Math.round(totalCapacity / 1024 / 1024 / 1024)}GB, available=${Math.round(availableSpace / 1024 / 1024 / 1024)}GB, used=${Math.round(usedSpace / 1024 / 1024 / 1024)}GB`);

    // Estimate backup size based on used space
    // NOTE: This estimate is only used for first-time backups (no existing backup to reference)
    // Real-world observations:
    // - Encrypted backups include much more data than unencrypted
    // - Photos, messages with attachments can be very large
    // - "Used space" from iOS disk_usage may not include all backed-up data
    //
    // BACKLOG-2910: the premise this constant was chosen under is FALSE. It used
    // to read "apps are excluded, so real backups are 15-25% of used space".
    // Apps were never excluded. --skip-apps is a restore-only option of
    // idevicebackup2 (the `backup` command accepts only --full), so it had no
    // effect on any backup this product has ever taken: all of them are full
    // device backups, AppDomain included.
    //
    // The value is deliberately LEFT UNCHANGED rather than re-guessed, because
    // there is no measurement of it to re-guess from. All three of the founder's
    // 2026-08-26 runs took the OTHER branch: BACKLOG-2906 records
    // "Using existing backup size for estimate: 55 GB" on every one of them —
    // the line emitted by deviceSyncOrchestrator when a previous backup already
    // exists. This formula runs only on a first-ever sync, and no first-ever
    // sync has been captured. Its accuracy is therefore unknown, not bad.
    //
    // RETRACTED: an earlier version of this comment cited a 3.7 GB estimate,
    // a "15.9x underestimate", and an inference that even a ratio of 1.0 would
    // under-predict ~4x. That 3.7 GB was bytesTransferred read off a progress
    // display mid-transfer, never an estimate. The real estimate was 55 GB
    // against a ~59 GB backup — about 7% under. Any reasoning resting on the
    // 3.7 GB figure is void; do not reinstate it.
    //
    // Re-deriving the estimate is BACKLOG-2896, sequenced after the
    // BACKLOG-2894 telemetry that would supply numbers to derive it from.
    // Until then this is an UNVALIDATED figure, and anything that must not
    // under-provision (the BACKLOG-2899 disk guard) cannot safely lean on it.
    const BACKUP_SIZE_RATIO = 0.25; // UNVALIDATED — see BACKLOG-2896
    const estimatedBackupSize = Math.round(usedSpace * BACKUP_SIZE_RATIO);

    log.info(`[DeviceDetection] Estimated backup size: ${Math.round(estimatedBackupSize / 1024 / 1024)} MB (${BACKUP_SIZE_RATIO * 100}% of used space)`);

    return {
      totalCapacity,
      availableSpace,
      usedSpace,
      estimatedBackupSize,
    };
  }
}

/**
 * BACKLOG-2925: parses one `ideviceinfo` byte field into a number, or `null` when the
 * field is absent or is not a base-10 integer.
 *
 * `parseInt(undefined as never)` is `NaN` and `NaN > 0` is `false`, so an unchecked
 * parse cannot be told apart from a genuine zero by any later `> 0` test — which is
 * how the missing-field case came to be spent as a size. The three states are made
 * explicit here instead.
 */
function parseByteField(raw: string | undefined): number | null {
  if (raw === undefined) return null;
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number.parseInt(trimmed, 10);
  return Number.isSafeInteger(value) ? value : null;
}

// Export singleton instance
export const deviceDetectionService = new DeviceDetectionService();
