/**
 * BACKLOG-3927: in the Microsoft Store build, `drivers:install-apple` and
 * `drivers:download` refuse before anything is downloaded or installed. Before
 * this, install-apple DOWNLOADED Apple's installer whenever nothing was
 * bundled — so a Store build without the MSI would still have installed a
 * non-Microsoft driver. `drivers:open-apple-devices-store` opens Apple Devices.
 */

const handlers = new Map<string, (...args: unknown[]) => unknown>();
const mockOpenExternal = jest.fn();
const mockApp: { runningUnderARM64Translation?: boolean } = {};
jest.mock("electron", () => ({
  app: mockApp,
  ipcMain: { handle: (ch: string, fn: (...a: unknown[]) => unknown) => handlers.set(ch, fn) },
  shell: { openExternal: (...a: unknown[]) => mockOpenExternal(...a) },
  BrowserWindow: { fromWebContents: () => null },
}));
jest.mock("electron-log", () => ({ info: jest.fn(), warn: jest.fn(), error: jest.fn() }));

const mockInstall = jest.fn(async () => ({ success: true, error: null, rebootRequired: false }));
const mockDownload = jest.fn(async () => ({ success: true }));
const mockHasBundled = jest.fn(() => false);
jest.mock("../../services/appleDriverService", () => ({
  checkAppleDrivers: jest.fn(),
  installAppleDrivers: () => mockInstall(),
  hasBundledDrivers: () => mockHasBundled(),
  getITunesDownloadUrl: () => "ms-windows-store://pdp/?ProductId=9PB2MZ1ZMB1S",
  getITunesWebUrl: () => "https://www.apple.com/itunes/download/win64",
  checkForDriverUpdate: jest.fn(),
  downloadAppleDrivers: () => mockDownload(),
  getAppleDevicesStoreUrl: () => "ms-windows-store://pdp/?ProductId=9NP83LWLPZ9K",
  getAppleDevicesWebUrl: () => "https://apps.microsoft.com/detail/9NP83LWLPZ9K",
  STORE_INSTALL_REFUSAL_MESSAGE: "Install Apple Devices from the Microsoft Store to set up your iPhone.",
}));

let mockStore = false;
let mockSource: "auto" | "msi" | "appledevices" = "auto";
jest.mock("../../services/distributionChannelService", () => ({
  isStoreBuild: () => mockStore,
  getAppleDriverSource: () => mockSource,
}));

import { registerDriverHandlers } from "../driverHandlers";

const event = { sender: {} };
const call = (ch: string, ...args: unknown[]) => {
  const fn = handlers.get(ch);
  if (!fn) throw new Error(`no handler for ${ch}`);
  return fn(event, ...args);
};

const originalPlatform = Object.getOwnPropertyDescriptor(process, "platform")!;
const originalArch = Object.getOwnPropertyDescriptor(process, "arch")!;
/** Both kinds of PC run the x64 build; only the translation flag differs. */
function setWindowsHost(arm: boolean) {
  Object.defineProperty(process, "platform", { value: "win32", configurable: true });
  Object.defineProperty(process, "arch", { value: "x64", configurable: true });
  mockApp.runningUnderARM64Translation = arm;
}

beforeAll(() => registerDriverHandlers());
beforeEach(() => {
  jest.clearAllMocks();
  setWindowsHost(false);
});
afterEach(() => {
  Object.defineProperty(process, "platform", originalPlatform);
  Object.defineProperty(process, "arch", originalArch);
  delete mockApp.runningUnderARM64Translation;
});

describe("Store build (BACKLOG-3927)", () => {
  beforeEach(() => {
    mockStore = true;
    mockSource = "auto";
  });

  it("KEEPR_APPLE_DRIVER_SOURCE=msi does not unlock install or download IPC", async () => {
    mockSource = "msi";
    mockHasBundled.mockReturnValue(true);
    const install = await call("drivers:install-apple");
    expect(install).toEqual({
      success: false,
      error: "Install Apple Devices from the Microsoft Store to set up your iPhone.",
      rebootRequired: false,
    });
    const download = (await call("drivers:download")) as { success: boolean };
    expect(download.success).toBe(false);
    expect(mockInstall).not.toHaveBeenCalled();
    expect(mockDownload).not.toHaveBeenCalled();
    mockHasBundled.mockReturnValue(false);
  });

  it("drivers:install-apple refuses without downloading or installing", async () => {
    const result = await call("drivers:install-apple");
    expect(result).toEqual({
      success: false,
      error: "Install Apple Devices from the Microsoft Store to set up your iPhone.",
      rebootRequired: false,
    });
    expect(mockDownload).not.toHaveBeenCalled();
    expect(mockInstall).not.toHaveBeenCalled();
  });

  it("drivers:download refuses without downloading", async () => {
    const result = (await call("drivers:download")) as { success: boolean };
    expect(result.success).toBe(false);
    expect(mockDownload).not.toHaveBeenCalled();
  });
});

describe("website build on Windows on ARM (BACKLOG-3363)", () => {
  beforeEach(() => {
    mockStore = false;
    mockSource = "auto";
    setWindowsHost(true);
  });

  it.each([false, true])(
    "drivers:install-apple refuses before downloading or installing (bundled installer on disk: %s)",
    async (bundled) => {
      mockHasBundled.mockReturnValue(bundled);
      const result = await call("drivers:install-apple");
      mockHasBundled.mockReturnValue(false);
      expect(result).toEqual({
        success: false,
        error: "Install Apple Devices from the Microsoft Store to set up your iPhone.",
        rebootRequired: false,
      });
      expect(mockDownload).not.toHaveBeenCalled();
      expect(mockInstall).not.toHaveBeenCalled();
    },
  );

  it("drivers:download refuses without downloading", async () => {
    expect(await call("drivers:download")).toEqual({
      success: false,
      error: "Install Apple Devices from the Microsoft Store to set up your iPhone.",
    });
    expect(mockDownload).not.toHaveBeenCalled();
  });
});

describe("website build is unchanged (BACKLOG-3927)", () => {
  beforeEach(() => {
    mockStore = false;
  });

  it("drivers:install-apple downloads when nothing is bundled, then installs", async () => {
    await call("drivers:install-apple");
    expect(mockDownload).toHaveBeenCalledTimes(1);
    expect(mockInstall).toHaveBeenCalledTimes(1);
  });
});

describe("drivers:open-windows-update (BACKLOG-3927)", () => {
  it.each([
    ["check", "ms-settings:windowsupdate-action"],
    ["optional", "ms-settings:windowsupdate-optionalupdates"],
  ])("%s opens only its Settings page", async (target, uri) => {
    mockOpenExternal.mockResolvedValueOnce(undefined);
    expect(await call("drivers:open-windows-update", target)).toEqual({ success: true });
    expect(mockOpenExternal).toHaveBeenCalledTimes(1);
    expect(mockOpenExternal).toHaveBeenCalledWith(uri);
    expect(mockInstall).not.toHaveBeenCalled();
    expect(mockDownload).not.toHaveBeenCalled();
  });

  it.each(["https://evil.example", "toString", undefined, 5])("refuses target %p without opening anything", async (target) => {
    expect(await call("drivers:open-windows-update", target)).toEqual({
      success: false,
      error: "Unknown Windows Update target",
    });
    expect(mockOpenExternal).not.toHaveBeenCalled();
  });

  it("reports failure when Settings cannot be opened", async () => {
    mockOpenExternal.mockRejectedValueOnce(new Error("no handler"));
    expect(await call("drivers:open-windows-update", "check")).toEqual({
      success: false,
      error: "Failed to open Windows Update",
    });
  });
});

describe("drivers:open-apple-devices-store (BACKLOG-3927)", () => {
  it("opens the Apple Devices product page in the Microsoft Store app", async () => {
    mockOpenExternal.mockResolvedValueOnce(undefined);
    expect(await call("drivers:open-apple-devices-store")).toEqual({ success: true });
    expect(mockOpenExternal).toHaveBeenCalledWith("ms-windows-store://pdp/?ProductId=9NP83LWLPZ9K");
  });

  it("falls back to the web product page", async () => {
    mockOpenExternal.mockRejectedValueOnce(new Error("no handler")).mockResolvedValueOnce(undefined);
    expect(await call("drivers:open-apple-devices-store")).toEqual({ success: true });
    expect(mockOpenExternal).toHaveBeenLastCalledWith("https://apps.microsoft.com/detail/9NP83LWLPZ9K");
  });
});
