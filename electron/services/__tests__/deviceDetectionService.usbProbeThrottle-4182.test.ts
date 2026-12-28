/**
 * BACKLOG-4182: the Windows USB probe runs one at a time, at most once per 5 minutes
 * for empty listings, and a diagnostics run never waits on it for more than 15 s.
 *
 * child_process is the seam: the real service runs, on fake timers, and every command it
 * starts is recorded in `mockStarts`. Nothing is spawned.
 */

import { EventEmitter } from "events";

type ExecCallback = (err: Error | null, result?: { stdout: string; stderr: string }) => void;
interface Started {
  via: "exec" | "execFile";
  file: string;
  args: string[];
  options: Record<string, unknown>;
  finished: boolean;
}

const mockStarts: Started[] = [];

/** `null` for a command time = it never returns. */
const DEFAULTS = {
  powershellMs: 100 as number | null,
  scMs: 50 as number | null,
  /** What `idevice_id -l` prints; "" = no phone. */
  listedUdid: "",
  listExitCode: 0,
};
const mockWorld = { ...DEFAULTS };

// Outputs as in iphoneSyncDiagnostics.test.ts.
const mockPnpWithIphone = "FriendlyName : Apple iPhone\nStatus       : OK\n";
const mockScRunning = "STATE : 4 RUNNING";

function mockStart(
  via: Started["via"],
  file: string,
  args: string[],
  options: Record<string, unknown>,
  callback: ExecCallback,
): void {
  const started: Started = { via, file, args, options, finished: false };
  mockStarts.push(started);
  const isPowershell = /powershell/i.test(file);
  const ms = isPowershell ? mockWorld.powershellMs : mockWorld.scMs;
  if (ms === null) return;
  setTimeout(() => {
    started.finished = true;
    callback(null, { stdout: isPowershell ? mockPnpWithIphone : mockScRunning, stderr: "" });
  }, ms);
}

jest.mock("child_process", () => ({
  // idevice_id: `--version` exits 0; `-l` prints the listed phone, if any.
  spawn: (_cmd: string, args: string[]) => {
    const stdout = new EventEmitter();
    const proc = Object.assign(new EventEmitter(), {
      stdout,
      stderr: new EventEmitter(),
      pid: 7001,
      exitCode: null as number | null,
      signalCode: null,
      kill: () => true,
    });
    setTimeout(() => {
      const isList = args[0] === "-l";
      if (isList && mockWorld.listedUdid) stdout.emit("data", `${mockWorld.listedUdid}\n`);
      proc.exitCode = isList ? mockWorld.listExitCode : 0;
      proc.emit("close", proc.exitCode);
    }, 1);
    return proc;
  },
  exec: (cmd: string, options: Record<string, unknown>, callback: ExecCallback) =>
    mockStart("exec", cmd, [], options, callback),
  execFile: (
    file: string,
    args: string[],
    options: Record<string, unknown>,
    callback: ExecCallback,
  ) => mockStart("execFile", file, args, options, callback),
}));

jest.mock("@sentry/electron/main", () => ({
  addBreadcrumb: jest.fn(),
  captureMessage: jest.fn(),
}));

jest.mock("electron-log", () => ({
  info: jest.fn(),
  warn: jest.fn(),
  error: jest.fn(),
  debug: jest.fn(),
}));

jest.mock("../libimobiledeviceService", () => ({
  canUseLibimobiledevice: () => true,
  getCommand: (name: string) => name,
}));

// No stat of real tool files: a non-zero listing exit is only "the listing failed".
jest.mock("../iphoneToolBlock", () => ({
  checkToolFilesForBlock: () => null,
  detectToolBlock: () => null,
  keeprInstallFolder: () => "",
}));

import { DeviceDetectionService } from "../deviceDetectionService";
import type { IphoneSyncDiagnostic } from "../deviceDetectionService";

const TEST_UDID = "a1b2c3d4e5f6789012345678901234567890abcd";

const powershellStarts = () => mockStarts.filter((c) => /powershell/i.test(c.file));
const powershellAlive = () => powershellStarts().filter((c) => !c.finished).length;
const advance = (ms: number) => jest.advanceTimersByTimeAsync(ms);
const plugIn = () => {
  mockWorld.listedUdid = TEST_UDID;
};
const unplug = () => {
  mockWorld.listedUdid = "";
};

describe("BACKLOG-4182: Windows USB probe", () => {
  const originalPlatform = Object.getOwnPropertyDescriptor(process, "platform")!;
  const originalSystemRoot = process.env.SystemRoot;
  const originalMockDevice = process.env.MOCK_DEVICE;
  let service: DeviceDetectionService;

  beforeEach(() => {
    jest.useFakeTimers();
    mockStarts.length = 0;
    Object.assign(mockWorld, DEFAULTS);
    Object.defineProperty(process, "platform", { value: "win32", configurable: true });
    // Not the default, so a hard-coded C:\Windows cannot pass C15.
    process.env.SystemRoot = "D:\\WinRoot";
    delete process.env.MOCK_DEVICE;
    service = new DeviceDetectionService();
    jest.spyOn(service, "getDeviceInfo").mockResolvedValue({
      udid: TEST_UDID,
      name: "Test iPhone",
      productType: "iPhone14,2",
      productVersion: "17.0",
      serialNumber: "Unknown",
      isConnected: true,
    });
  });

  afterEach(() => {
    service.stop();
    jest.useRealTimers();
    Object.defineProperty(process, "platform", originalPlatform);
    if (originalSystemRoot === undefined) delete process.env.SystemRoot;
    else process.env.SystemRoot = originalSystemRoot;
    if (originalMockDevice !== undefined) process.env.MOCK_DEVICE = originalMockDevice;
  });

  it("C1: a probe that never returns is started once in 60 s of empty polls", async () => {
    mockWorld.powershellMs = null;
    service.start();
    await advance(60_000);
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C2: a probe that never returns is not joined by a second one across 3 replugs", async () => {
    mockWorld.powershellMs = null;
    service.start();
    await advance(4_000);
    for (let i = 0; i < 3; i++) {
      plugIn();
      await advance(4_000);
      unplug();
      await advance(4_000);
    }
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C3: with no phone, the second probe comes after 5 minutes and not before", async () => {
    service.start();
    await advance(299_000);
    expect(powershellStarts()).toHaveLength(1);
    await advance(4_000);
    expect(powershellStarts()).toHaveLength(2);
  });

  it("C4: an unplug after a listed phone gets a new probe inside the 5 minutes", async () => {
    service.start();
    await advance(10_000);
    expect(powershellStarts()).toHaveLength(1);
    plugIn();
    await advance(6_000);
    unplug();
    await advance(10_000);
    expect(powershellStarts()).toHaveLength(2);
  });

  it("C5: moving the PC's clock back an hour does not delay the next probe", async () => {
    service.start();
    await advance(3_000);
    jest.setSystemTime(Date.now() - 3_600_000);
    await advance(300_000);
    expect(powershellStarts()).toHaveLength(2);
  });

  it("C6: a diagnostics run inside the 5 minutes runs its own probe", async () => {
    service.start();
    await advance(5_000);
    expect(powershellStarts()).toHaveLength(1);
    const diagnostics = service.collectIphoneSyncDiagnostics();
    await advance(1_000);
    expect((await diagnostics).windows).toEqual({
      appleUsbDriverService: "running",
      pnpDeviceFound: true,
      pnpStatus: mockPnpWithIphone.trim(),
    });
    expect(powershellStarts()).toHaveLength(2);
  });

  it("C7: a diagnostics run joins the probe already running and gets its result", async () => {
    mockWorld.powershellMs = 10_000;
    service.start();
    await advance(5_000);
    const diagnostics = service.collectIphoneSyncDiagnostics();
    await advance(1_000);
    expect(powershellAlive()).toBe(1);
    await advance(20_000);
    expect((await diagnostics).windows?.pnpDeviceFound).toBe(true);
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C8: stop/start does not start a second probe beside one that never returns", async () => {
    mockWorld.powershellMs = null;
    service.start();
    await advance(5_000);
    for (let i = 0; i < 3; i++) {
      service.stop();
      service.start();
      await advance(5_000);
    }
    expect(powershellStarts()).toHaveLength(1);
    // Past the 5 minutes only the running probe holds the next one back.
    await advance(300_000);
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C9: both commands start without a shell, with a 5 s timeout", async () => {
    service.start();
    await advance(1_000);
    expect(mockStarts.map((c) => c.via)).toEqual(["execFile", "execFile"]);
    expect(mockStarts.map((c) => c.options.timeout)).toEqual([5000, 5000]);
  });

  it("C10: a probe that rejects releases the slot", async () => {
    const probe = jest
      .spyOn(
        service as unknown as { checkCorporateUsbRestrictions: () => Promise<unknown> },
        "checkCorporateUsbRestrictions",
      )
      .mockRejectedValue(new Error("probe failed"));
    service.start();
    await advance(303_000);
    expect(probe).toHaveBeenCalledTimes(2);
  });

  it("C11: stop/start does not restart the 5 minutes", async () => {
    service.start();
    await advance(5_000);
    for (let i = 0; i < 3; i++) {
      service.stop();
      service.start();
      await advance(5_000);
    }
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C12: listings made outside the poll share the same 5 minutes", async () => {
    service.start();
    await advance(5_000);
    service.stop();
    for (let i = 0; i < 5; i++) {
      const probed = service.probeConnectedUdids();
      await advance(500);
      // Anti-vacuity: the listing ran and was a successful empty one.
      expect(await probed).toEqual([]);
      const listed = service.listDevices();
      await advance(500);
      expect(await listed).toEqual([]);
    }
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C13: a failed listing is not a state change", async () => {
    service.start();
    await advance(10_000);
    mockWorld.listExitCode = 1;
    await advance(6_000);
    mockWorld.listExitCode = 0;
    await advance(10_000);
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C14: a diagnostics run's probe restarts the 5 minutes", async () => {
    service.start();
    await advance(200_000);
    const diagnostics = service.collectIphoneSyncDiagnostics();
    await advance(1_000);
    await diagnostics;
    expect(powershellStarts()).toHaveLength(2);
    await advance(150_000);
    expect(powershellStarts()).toHaveLength(2);
  });

  it("C15: the exact programs, arguments and options", async () => {
    // Copied from the command line this service ran before BACKLOG-4182.
    const script =
      "Get-PnpDevice | Where-Object { $_.FriendlyName -like '*Apple*' -or $_.FriendlyName -like '*iPhone*' -or $_.InstanceId -like '*VID_05AC*' } | Select-Object FriendlyName, Status | Format-List";
    expect(script).toHaveLength(189);

    service.start();
    await advance(1_000);
    expect(mockStarts.map(({ file, args, options }) => ({ file, args, options }))).toEqual([
      {
        file: "D:\\WinRoot\\System32\\sc.exe",
        args: ["query", "Apple Mobile Device USB Driver"],
        options: { timeout: 5000, windowsHide: true },
      },
      {
        file: "D:\\WinRoot\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
        args: ["-NoProfile", "-Command", script],
        options: { timeout: 5000, windowsHide: true },
      },
    ]);
  });

  describe("C16: the diagnostics wait is limited to 15 s", () => {
    it("a probe that never returns: windows is null at the limit, and the slot stays taken", async () => {
      mockWorld.powershellMs = null;
      let result: IphoneSyncDiagnostic | undefined;
      service.start();
      await advance(5_000);
      void service.collectIphoneSyncDiagnostics().then((r) => {
        result = r;
      });
      await advance(14_000);
      expect(result).toBeUndefined();
      await advance(2_000);
      expect(result).toBeDefined();
      expect(result?.windows).toBeNull();

      // The process is still there, so nothing may start another: not the poll once the
      // 5 minutes are over, not a second diagnostics run.
      await advance(310_000);
      void service.collectIphoneSyncDiagnostics();
      await advance(16_000);
      expect(powershellStarts()).toHaveLength(1);
    });

    it("a probe that returns leaves no timer behind", async () => {
      const diagnostics = service.collectIphoneSyncDiagnostics();
      await advance(1_000);
      expect((await diagnostics).windows).not.toBeNull();
      expect(jest.getTimerCount()).toBe(0);
    });
  });

  it("C17: a listing with only an invalid id is not a state change", async () => {
    service.start();
    await advance(10_000);
    mockWorld.listedUdid = "not-a-udid";
    await advance(6_000);
    unplug();
    await advance(10_000);
    expect(powershellStarts()).toHaveLength(1);
  });

  it("C18: off Windows, an empty listing starts no probe", async () => {
    Object.defineProperty(process, "platform", { value: "darwin", configurable: true });
    service.start();
    await advance(10_000);
    const listed = service.probeConnectedUdids();
    await advance(500);
    // Anti-vacuity: the listing ran and was a successful empty one.
    expect(await listed).toEqual([]);
    expect(mockStarts).toEqual([]);
  });

  it("C19: an empty SystemRoot still gives absolute program paths", async () => {
    process.env.SystemRoot = "";
    service.start();
    await advance(1_000);
    expect(mockStarts.map((c) => c.file)).toEqual([
      "C:\\Windows\\System32\\sc.exe",
      "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
    ]);
  });
});
