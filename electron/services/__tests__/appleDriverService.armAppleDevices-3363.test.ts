/**
 * BACKLOG-3363: checkAppleDrivers() and the installer paths on Windows on ARM
 * (website build).
 *
 * Apple Devices from the Microsoft Store is the only route there. Apple's x64
 * installer registers and its service runs, but its USB driver cannot load, so it
 * must never read as installed: that would show "Connect Your iPhone / tap Trust"
 * on a PC that can never see the iPhone.
 *
 * The ARM host is described the way it really reports itself: win32, arch x64
 * (Keepr runs under emulation), runningUnderARM64Translation true.
 */

const mockSpawn = jest.fn();
const mockExec = jest.fn();
const mockExecFile = jest.fn();
jest.mock("child_process", () => ({
  exec: (...args: unknown[]) => mockExec(...args),
  execFile: (...args: unknown[]) => mockExecFile(...args),
  spawn: (...args: unknown[]) => mockSpawn(...args),
}));

const mockApp: { isPackaged: boolean; getPath: jest.Mock; runningUnderARM64Translation?: boolean } = {
  isPackaged: false,
  getPath: jest.fn(() => "/tmp/test-user-data"),
};
jest.mock("electron", () => ({ app: mockApp }));

jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureMessage: jest.fn(),
  captureException: jest.fn(),
  setContext: jest.fn(),
}));

jest.mock("electron-log", () => ({ info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() }));

jest.mock("fs", () => ({
  existsSync: jest.fn(() => false),
  mkdirSync: jest.fn(),
  readdirSync: jest.fn(() => []),
  readFileSync: jest.fn(() => "99.0.0.0"),
  createWriteStream: jest.fn(() => ({ on: jest.fn(), close: jest.fn() })),
  unlinkSync: jest.fn(),
  mkdtempSync: jest.fn((prefix: string) => `${prefix}x`),
  copyFileSync: jest.fn(),
  rmSync: jest.fn(),
}));

jest.mock("../appleInstallerSignature", () => ({
  verifyAppleSignature: jest.fn(async () => ({ ok: true, reason: "valid", status: "Valid", subject: "CN=Apple Inc." })),
  powershellPath: () => "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
}));

const mockNetFetch = jest.fn();
jest.mock("../mainNetFetch", () => ({ mainNetFetch: (...a: unknown[]) => mockNetFetch(...a) }));

jest.mock("../distributionChannelService", () => ({
  isStoreBuild: () => false,
  getAppleDriverSource: () => "auto",
}));

const mockProbeConnectedUdids = jest.fn();
let mockDetectionRequested = true;
jest.mock("../deviceDetectionService", () => ({
  deviceDetectionService: {
    probeConnectedUdids: (...a: unknown[]) => mockProbeConnectedUdids(...a),
    isDetectionRequested: () => mockDetectionRequested,
  },
}));

import {
  checkAppleDrivers,
  checkForDriverUpdate,
  downloadAppleDrivers,
  getBundledDriverPath,
  hasBundledDrivers,
  installAppleDrivers,
  resetDriverStateLogForTests,
  STORE_INSTALL_REFUSAL_MESSAGE,
} from "../appleDriverService";

// ---------------------------------------------------------------------------
// Fixtures: the probe script's stdout.
// ---------------------------------------------------------------------------
// measured on Windows 11 ARM, 2026-12-28 (Apple Devices 1.1795.14600.0, Arm64), iPhone plugged in
const PROBE_ARM_READY_PLUGGED_MEASURED = [
  "packages=AppleInc.AppleDevices",
  "amds=True",
  "usbProvider=Apple, Inc.",
  "usbProvider=Microsoft",
  "usbProvider=",
  "usbProvider=Microsoft",
  "usbProvider=Apple, Inc.",
  "usbProvider=Microsoft",
  "usbProvider=",
].join("\r\n");
// measured on Windows 11 ARM, 2026-12-28, same machine, iPhone unplugged
const PROBE_ARM_READY_UNPLUGGED_MEASURED = ["packages=AppleInc.AppleDevices", "amds=True"].join("\r\n");
// UNVERIFIED (constructed from the script's own line shapes, not captured)
const PROBE_NOTHING = ["packages=", "amds=False"].join("\r\n");
// UNVERIFIED: Apple Devices installed, its process not started
const PROBE_NOT_STARTED = ["packages=AppleInc.AppleDevices", "amds=False"].join("\r\n");
// UNVERIFIED: iPhone on Microsoft's driver, no Apple Devices
const PROBE_NOTHING_PHONE_ON_MICROSOFT = ["packages=", "amds=False", "usbProvider=Microsoft", "usbProvider=Microsoft"].join("\r\n");
// UNVERIFIED: a process with Apple Devices' process name, but no package
const PROBE_PROCESS_ONLY = ["packages=", "amds=True"].join("\r\n");
// UNVERIFIED: the package query failed
const PROBE_PROCESS_PACKAGES_ERROR = [
  "packages=",
  "packagesError=Illegal operation attempted on a registry key that has been marked for deletion.",
  "amds=True",
].join("\r\n");
// UNVERIFIED: Apple Devices running, iPhone still on Microsoft's driver
const PROBE_USB_DRIVER_MISSING = [
  "packages=AppleInc.AppleDevices",
  "amds=True",
  "usbProvider=Microsoft",
  "usbProvider=Microsoft",
].join("\r\n");
// UNVERIFIED: iPhone on Apple's driver, neither the package nor the process seen
const PROBE_USB_DRIVER_ONLY = ["packages=", "amds=False", "usbProvider=Apple, Inc."].join("\r\n");

const UDID = "00008110-000A1B2C3D4E5F60";

const originalPlatform = Object.getOwnPropertyDescriptor(process, "platform")!;
const originalArch = Object.getOwnPropertyDescriptor(process, "arch")!;
const fsMock = jest.requireMock("fs") as { existsSync: jest.Mock };
const logMock = jest.requireMock("electron-log") as { info: jest.Mock };

function setHost(platform: string, arch: string, translated: boolean) {
  Object.defineProperty(process, "platform", { value: platform, configurable: true });
  Object.defineProperty(process, "arch", { value: arch, configurable: true });
  mockApp.runningUnderARM64Translation = translated;
}
const onArm = () => setHost("win32", "x64", true);
const onIntel = () => setHost("win32", "x64", false);

function probeStdout(stdout: string) {
  mockExecFile.mockImplementation((_f: string, _a: string[], _o: unknown, cb: (e: Error | null, v?: unknown) => void) =>
    cb(null, { stdout, stderr: "" }),
  );
}

/** Apple's installer: registry key present; `sc query` reports `scState`. */
function appleInstallerOnPc(scState: "RUNNING" | "STOPPED") {
  mockExec.mockImplementation((cmd: string, _opts: unknown, cb: (e: Error | null, v?: unknown) => void) => {
    if (cmd.startsWith("reg query") && !cmd.includes("WOW6432Node")) {
      cb(null, { stdout: "    Version    REG_SZ    20.0.0.35\r\n", stderr: "" });
    } else if (cmd.startsWith("sc query")) {
      cb(null, { stdout: `        STATE              : 1  ${scState}\r\n`, stderr: "" });
    } else {
      cb(new Error("not found"));
    }
  });
}

const stateLines = () =>
  logMock.info.mock.calls
    .map((c) => String(c[0]))
    .filter((m) => m.startsWith("[AppleDriverService] Apple driver source/state:"));

beforeEach(() => {
  jest.clearAllMocks();
  resetDriverStateLogForTests();
  onArm();
  mockDetectionRequested = true;
  mockProbeConnectedUdids.mockResolvedValue([]);
  fsMock.existsSync.mockReturnValue(false);
  // Registry keys and service: absent, as on the measured machine.
  mockExec.mockImplementation((_cmd: string, _opts: unknown, cb: (e: Error | null) => void) => cb(new Error("not found")));
});

afterEach(() => {
  Object.defineProperty(process, "platform", originalPlatform);
  Object.defineProperty(process, "arch", originalArch);
  delete mockApp.runningUnderARM64Translation;
});

describe("measured ARM machine: Apple Devices set up, no Apple installer", () => {
  it("iPhone plugged in: ready, Apple's USB driver bound, via apple-devices", async () => {
    probeStdout(PROBE_ARM_READY_PLUGGED_MEASURED);
    // The whole result is pinned: the window suites use this shape.
    expect(await checkAppleDrivers()).toEqual({
      isInstalled: true,
      version: null,
      serviceRunning: true,
      error: null,
      installedVia: "apple-devices",
      appleDevices: {
        state: "ready",
        packageInstalled: true,
        amdsRunning: true,
        usbmuxReachable: null,
        usbDriver: "bound",
      },
      armAppleInstaller: { registered: false, serviceRunning: false },
    });
  });

  it("iPhone unplugged: still ready (no device is not a missing driver)", async () => {
    probeStdout(PROBE_ARM_READY_UNPLUGGED_MEASURED);
    expect(await checkAppleDrivers()).toEqual({
      isInstalled: true,
      version: null,
      serviceRunning: true,
      error: null,
      installedVia: "apple-devices",
      appleDevices: {
        state: "ready",
        packageInstalled: true,
        amdsRunning: true,
        usbmuxReachable: null,
        usbDriver: "no-device",
      },
      armAppleInstaller: { registered: false, serviceRunning: false },
    });
  });
});

describe("Apple's x64 installer never counts on ARM", () => {
  it.each([
    ["iPhone unplugged", PROBE_NOTHING, "no-device"],
    ["iPhone plugged in, on Microsoft's driver", PROBE_NOTHING_PHONE_ON_MICROSOFT, "missing"],
  ])("installer registered, its service RUNNING, no Apple Devices (%s): not-installed", async (_l, stdout, usbDriver) => {
    appleInstallerOnPc("RUNNING");
    probeStdout(stdout);
    expect(await checkAppleDrivers()).toEqual({
      isInstalled: false,
      version: null,
      serviceRunning: false,
      error: null,
      installedVia: null,
      appleDevices: {
        state: "not-installed",
        packageInstalled: false,
        amdsRunning: false,
        usbmuxReachable: false,
        usbDriver,
      },
      armAppleInstaller: { registered: true, serviceRunning: true },
    });
    expect(mockExecFile).toHaveBeenCalledTimes(1); // the probe ran
    expect(mockProbeConnectedUdids).toHaveBeenCalledTimes(1); // and the iPhone list was asked: empty
  });

  it("Apple Devices installed but not started: not-running, via apple-devices", async () => {
    probeStdout(PROBE_NOT_STARTED);
    // The whole result is pinned: the Settings suite uses this shape.
    expect(await checkAppleDrivers()).toEqual({
      isInstalled: true,
      version: null,
      serviceRunning: false,
      error: null,
      installedVia: "apple-devices",
      appleDevices: {
        state: "not-running",
        packageInstalled: true,
        amdsRunning: false,
        usbmuxReachable: false,
        usbDriver: "no-device",
      },
      armAppleInstaller: { registered: false, serviceRunning: false },
    });
  });

  it("installer service RUNNING, Apple Devices present, iPhone on Microsoft's driver: usb-driver-missing", async () => {
    appleInstallerOnPc("RUNNING");
    probeStdout(PROBE_USB_DRIVER_MISSING);
    const status = await checkAppleDrivers();
    expect(status.appleDevices?.state).toBe("usb-driver-missing");
    expect(status.installedVia).toBe("apple-devices");
  });

  it("Intel/AMD PC, same inputs: ready via the installer, no probe (unchanged)", async () => {
    onIntel();
    appleInstallerOnPc("RUNNING");
    probeStdout(PROBE_NOTHING);
    expect(await checkAppleDrivers()).toEqual({
      isInstalled: true,
      version: "20.0.0.35",
      serviceRunning: true,
      error: null,
      installedVia: "msi",
    });
    expect(mockExecFile).not.toHaveBeenCalled();
  });
});

describe("a running AppleMobileDeviceProcess on ARM", () => {
  it("does NOT count when Apple's installer is registered and Apple Devices is absent: not-installed", async () => {
    appleInstallerOnPc("RUNNING");
    probeStdout(PROBE_PROCESS_ONLY);
    const status = await checkAppleDrivers();
    expect(status).toMatchObject({ isInstalled: false, serviceRunning: false, installedVia: null });
    expect(status.appleDevices).toMatchObject({ state: "not-installed", amdsRunning: true, usbmuxReachable: false });
    // The process does not count, so the iPhone list was asked.
    expect(mockProbeConnectedUdids).toHaveBeenCalledTimes(1);
  });

  it("same PC, but Keepr can list the iPhone: installed and running", async () => {
    appleInstallerOnPc("RUNNING");
    probeStdout(PROBE_PROCESS_ONLY);
    mockProbeConnectedUdids.mockResolvedValue([UDID]);
    const status = await checkAppleDrivers();
    expect(status).toMatchObject({ isInstalled: true, serviceRunning: true, installedVia: "apple-devices" });
  });

  it.each([
    ["the Apple Devices package is present", PROBE_ARM_READY_UNPLUGGED_MEASURED, true],
    ["the package query failed", PROBE_PROCESS_PACKAGES_ERROR, true],
    ["no Apple installer is registered", PROBE_PROCESS_ONLY, false],
  ])("counts when %s", async (_l, stdout, installerRegistered) => {
    if (installerRegistered) appleInstallerOnPc("RUNNING");
    probeStdout(stdout);
    const status = await checkAppleDrivers();
    expect(status).toMatchObject({ isInstalled: true, serviceRunning: true, installedVia: "apple-devices" });
    expect(status.appleDevices?.state).toBe("ready");
    expect(mockProbeConnectedUdids).not.toHaveBeenCalled();
  });

  it("Intel/AMD PC: the process alone still counts beside a stopped installer (unchanged)", async () => {
    onIntel();
    appleInstallerOnPc("STOPPED");
    probeStdout(PROBE_PROCESS_ONLY);
    const status = await checkAppleDrivers();
    expect(status).toMatchObject({ isInstalled: true, serviceRunning: true, installedVia: "apple-devices" });
    expect(status.armAppleInstaller).toBeUndefined();
  });
});

describe("a phone Keepr can already list is never refused on ARM", () => {
  it("no package, no process, idevice_id lists the iPhone: installed, running, via apple-devices", async () => {
    probeStdout(PROBE_USB_DRIVER_ONLY);
    mockProbeConnectedUdids.mockResolvedValue([UDID]);
    const status = await checkAppleDrivers();
    expect(mockProbeConnectedUdids).toHaveBeenCalledTimes(1);
    expect(status).toMatchObject({ isInstalled: true, serviceRunning: true, installedVia: "apple-devices" });
    expect(status.appleDevices).toMatchObject({ state: "ready", usbmuxReachable: true });
  });

  it("same, but the list is empty: not-installed", async () => {
    probeStdout(PROBE_USB_DRIVER_ONLY);
    const status = await checkAppleDrivers();
    expect(status).toMatchObject({ isInstalled: false, serviceRunning: false, installedVia: null });
    expect(status.appleDevices?.state).toBe("not-installed");
  });

  it("iPhone checking off: the iPhone helper is not started", async () => {
    mockDetectionRequested = false;
    probeStdout(PROBE_USB_DRIVER_ONLY);
    mockProbeConnectedUdids.mockResolvedValue([UDID]);
    const status = await checkAppleDrivers();
    expect(mockProbeConnectedUdids).not.toHaveBeenCalled();
    expect(status.isInstalled).toBe(false);
  });

  it("Intel/AMD PC, same inputs: not asked, not installed (unchanged)", async () => {
    onIntel();
    probeStdout(PROBE_USB_DRIVER_ONLY);
    mockProbeConnectedUdids.mockResolvedValue([UDID]);
    const status = await checkAppleDrivers();
    expect(mockProbeConnectedUdids).not.toHaveBeenCalled();
    expect(status).toMatchObject({ isInstalled: false, installedVia: null });
  });
});

describe("Apple's installer is never offered, fetched or run on ARM, even with one on disk", () => {
  beforeEach(() => fsMock.existsSync.mockReturnValue(true));

  it("getBundledDriverPath / hasBundledDrivers offer nothing", () => {
    expect(getBundledDriverPath()).toBeNull();
    expect(hasBundledDrivers()).toBe(false);
  });

  it("no driver update is offered", async () => {
    probeStdout(PROBE_ARM_READY_PLUGGED_MEASURED);
    expect(await checkForDriverUpdate()).toMatchObject({ updateAvailable: false, bundledVersion: null });
  });

  it("downloadAppleDrivers refuses before touching the disk or the network", async () => {
    const onProgress = jest.fn();
    expect(await downloadAppleDrivers(onProgress)).toEqual({ success: false, error: STORE_INSTALL_REFUSAL_MESSAGE });
    expect(mockNetFetch).not.toHaveBeenCalled();
    expect(onProgress).not.toHaveBeenCalled();
  });

  it("installAppleDrivers refuses before any installer runs", async () => {
    expect(await installAppleDrivers()).toEqual({
      success: false,
      error: STORE_INSTALL_REFUSAL_MESSAGE,
      rebootRequired: false,
    });
    expect(mockSpawn).not.toHaveBeenCalled();
  });

  it("Intel/AMD PC: the bundled installer is still offered (unchanged)", () => {
    onIntel();
    expect(getBundledDriverPath()).toMatch(/AppleMobileDeviceSupport64\.msi$/);
  });
});

describe("driver state log line on ARM", () => {
  it("names the ARM host and what Apple's installer left", async () => {
    probeStdout(PROBE_ARM_READY_PLUGGED_MEASURED);
    await checkAppleDrivers();
    appleInstallerOnPc("RUNNING");
    probeStdout(PROBE_NOTHING);
    await checkAppleDrivers();
    expect(stateLines()).toEqual([
      "[AppleDriverService] Apple driver source/state: channel=website source=apple-devices state=ready usbDriver=bound service=running host=arm64 installer=not-registered installerService=not-running",
      "[AppleDriverService] Apple driver source/state: channel=website source=none state=not-installed usbDriver=no-device service=not-running host=arm64 installer=registered installerService=running",
    ]);
  });

  it("Intel/AMD PC: the line is unchanged", async () => {
    onIntel();
    appleInstallerOnPc("RUNNING");
    await checkAppleDrivers();
    expect(stateLines()).toEqual([
      "[AppleDriverService] Apple driver source/state: channel=website source=msi state=ready usbDriver=not-probed service=running",
    ]);
  });
});
