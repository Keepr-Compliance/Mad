/**
 * BACKLOG-3363: useIPhoneSync on Windows on ARM (website build).
 *
 * ARM takes the Apple Devices route: the driver check runs, re-checks while the
 * Connect screen is shown, never runs Keepr's own driver install, and every text
 * names Apple Devices. Until the first check answers, `appleDevicesCheckPending`
 * is set so the Connect / Trust screen is not shown.
 *
 * Status fixtures: the shapes pinned in
 * electron/services/__tests__/appleDriverService.armAppleDevices-3363.test.ts.
 */
import { renderHook, act } from "@testing-library/react";
import { useIPhoneSync, STORE_RECHECK_INTERVAL_MS } from "../useIPhoneSync";

jest.mock("../../contexts/PlatformContext", () => ({
  usePlatform: () => ({ isWindows: true, isMacOS: false, isLinux: false, platform: "windows" }),
}));

type UsbDriver = "bound" | "missing" | "no-device";
const ready = (usbDriver: UsbDriver) => ({
  isInstalled: true,
  version: null,
  serviceRunning: true,
  error: null,
  installedVia: "apple-devices",
  appleDevices: { state: "ready", packageInstalled: true, amdsRunning: true, usbmuxReachable: null, usbDriver },
  armAppleInstaller: { registered: false, serviceRunning: false },
});
const usbDriverMissing = {
  ...ready("missing"),
  appleDevices: { ...ready("missing").appleDevices, state: "usb-driver-missing" },
};
/** Only Apple's old x64 installer on the PC. */
const oldInstallerOnly = {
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
    usbDriver: "no-device",
  },
  armAppleInstaller: { registered: true, serviceRunning: true },
};

type Handler = (d?: unknown) => void;
let onConnected: Handler;
let onDisconnected: Handler;
let onToolsMissing: Handler;
let checkApple: jest.Mock;
let installApple: jest.Mock;
let runDiagnostics: jest.Mock;

function setupApi(first: unknown, system: Record<string, unknown> = { isWindowsArm64: true }) {
  checkApple = jest.fn().mockResolvedValue(first);
  installApple = jest.fn().mockResolvedValue({ success: true });
  runDiagnostics = jest.fn().mockResolvedValue({
    success: true,
    steps: [{ name: "libimobiledevice_check", status: "fail" }],
  });
  (window as unknown as { api: unknown }).api = {
    system,
    device: {
      startDetection: jest.fn(),
      stopDetection: jest.fn(),
      onConnected: jest.fn((cb: Handler) => {
        onConnected = cb;
        return jest.fn();
      }),
      onDisconnected: jest.fn((cb: Handler) => {
        onDisconnected = cb;
        return jest.fn();
      }),
      onToolsMissing: jest.fn((cb: Handler) => {
        onToolsMissing = cb;
        return jest.fn();
      }),
      runDiagnostics,
    },
    drivers: { checkApple, installApple },
  };
}

const flush = async () => {
  await act(async () => {
    for (let i = 0; i < 5; i++) await Promise.resolve();
  });
};
/** A check that answers only when told to. */
function deferred() {
  let resolve!: (v: unknown) => void;
  const promise = new Promise((r) => (resolve = r));
  return { promise, resolve };
}
const iPhone = {
  name: "iPhone",
  udid: "u",
  productType: "iPhone14,2",
  productVersion: "17",
  serialNumber: "s",
  isConnected: true,
};

beforeEach(() => {
  jest.useFakeTimers();
  for (const m of ["error", "warn", "log"] as const) jest.spyOn(console, m).mockImplementation(() => {});
});
afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe("Windows on ARM: what the check records", () => {
  it.each([
    ["Apple Devices set up, iPhone plugged in", ready("bound"), "ready", false],
    ["Apple Devices set up, iPhone unplugged", ready("no-device"), "ready", false],
    ["only Apple's old installer", oldInstallerOnly, "not-installed", true],
  ])("%s", async (_l, status, state, driverMissing) => {
    setupApi(status);
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    expect(result.current.appleDevicesState).toBe(state);
    expect(result.current.driverMissing).toBe(driverMissing);
    expect(result.current.appleDevicesCheckPending).toBe(false);
  });

  it("iPhone plugged in later on Microsoft's driver: the 15 s re-check picks it up", async () => {
    setupApi(ready("no-device"));
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    act(() => result.current.setConnectScreenActive(true));
    expect(result.current.appleDevicesState).toBe("ready");
    checkApple.mockResolvedValue(usbDriverMissing);
    await act(async () => {
      jest.advanceTimersByTime(STORE_RECHECK_INTERVAL_MS);
    });
    await flush();
    expect(result.current.appleDevicesState).toBe("usb-driver-missing");
    expect(result.current.driverMissing).toBe(true);
  });
});

describe("Windows on ARM: the first check", () => {
  it("is pending until it answers", async () => {
    setupApi(null);
    const d = deferred();
    checkApple.mockReturnValue(d.promise);
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    expect(result.current.appleDevicesCheckPending).toBe(true);
    d.resolve(ready("no-device"));
    await flush();
    expect(result.current.appleDevicesCheckPending).toBe(false);
  });

  it("a check that fails also ends it", async () => {
    setupApi(null);
    checkApple.mockRejectedValue(new Error("bridge gone"));
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    expect(result.current.appleDevicesCheckPending).toBe(false);
    expect(result.current.appleDevicesState).toBeNull();
  });

  it("is never pending while iPhone checking is off, and no check runs", async () => {
    setupApi(ready("no-device"));
    const { result } = renderHook(() => useIPhoneSync(false));
    await flush();
    expect(result.current.appleDevicesCheckPending).toBe(false);
    expect(checkApple).not.toHaveBeenCalled();
  });

  it("iPhone connects and is unplugged while the check runs: its answer still counts", async () => {
    setupApi(null);
    const d = deferred();
    checkApple.mockReturnValue(d.promise);
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    act(() => onConnected(iPhone));
    expect(result.current.appleDevicesCheckPending).toBe(false);
    act(() => onDisconnected(iPhone));
    expect(result.current.appleDevicesCheckPending).toBe(true);
    d.resolve(ready("no-device"));
    await flush();
    expect(checkApple).toHaveBeenCalledTimes(1);
    expect(result.current.appleDevicesCheckPending).toBe(false);
    expect(result.current.appleDevicesState).toBe("ready");
  });

  it("answer arrives while the iPhone is connected: ignored, and unplugging starts a new check", async () => {
    setupApi(null);
    const first = deferred();
    checkApple.mockReturnValue(first.promise);
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    act(() => onConnected(iPhone));

    first.resolve(oldInstallerOnly);
    await flush();
    expect(result.current.appleDevicesState).toBeNull();
    expect(result.current.driverMissing).toBe(false);

    const second = deferred();
    checkApple.mockReturnValue(second.promise);
    act(() => onDisconnected(iPhone));
    expect(checkApple).toHaveBeenCalledTimes(2);
    expect(result.current.appleDevicesCheckPending).toBe(true);
    second.resolve(ready("no-device"));
    await flush();
    expect(result.current.appleDevicesCheckPending).toBe(false);
    expect(result.current.appleDevicesState).toBe("ready");
  });

  it.each([
    ["Intel/AMD PC", {}],
    ["Store build on an Intel/AMD PC", { isStoreBuild: true }],
  ])("%s: never pending (unchanged)", async (_l, system) => {
    setupApi(null, system);
    checkApple.mockReturnValue(deferred().promise);
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    expect(result.current.appleDevicesCheckPending).toBe(false);
  });
});

describe("Windows on ARM: Keepr's own installer and iTunes are never named or run", () => {
  it("recoverInstallDriver does nothing", async () => {
    setupApi(oldInstallerOnly);
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    await act(async () => {
      await result.current.recoverInstallDriver();
    });
    expect(installApple).not.toHaveBeenCalled();
    expect(result.current.installDriverStatus).toBe("idle");
  });

  it("Sync pressed with no iPhone and setup unfinished: Apple Devices text and the state recorded", async () => {
    setupApi(ready("no-device"));
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    // The iPhone is plugged in but on Microsoft's driver: installed, not ready.
    checkApple.mockResolvedValue(usbDriverMissing);
    await act(async () => {
      await result.current.startSync();
    });
    expect(result.current.userError?.title).toBe("Apple Devices isn't ready yet");
    expect(JSON.stringify(result.current.userError)).not.toMatch(/Click Install below/i);
    expect(result.current.appleDevicesState).toBe("usb-driver-missing");
  });

  it.each([
    ["Windows on ARM", { isWindowsArm64: true }, /Apple Devices/, /iTunes/],
    ["Intel/AMD PC (unchanged)", {}, /iTunes/, /Apple Devices/],
  ])("%s: tools-missing and diagnostics name the right app", async (_l, system, names, notNames) => {
    setupApi(ready("no-device"), system);
    const { result } = renderHook(() => useIPhoneSync(true));
    await flush();
    await act(async () => {
      await result.current.startSync();
    });
    expect(runDiagnostics).toHaveBeenCalled();
    expect(result.current.userError?.actionSuggestion).toMatch(names);
    expect(result.current.userError?.actionSuggestion).not.toMatch(notNames);

    act(() => onToolsMissing());
    expect(result.current.toolsMissing).toBe(true);
    expect(result.current.userError?.actionSuggestion).toMatch(names);
    expect(result.current.userError?.actionSuggestion).not.toMatch(notNames);
  });
});
