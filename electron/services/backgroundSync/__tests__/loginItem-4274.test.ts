/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a PR B: the login-item port and its operations (C-LOGIN, C-LOGIN-2, C-LOGIN-3 / C-SWITCH-1, owner
 * record). Electron's app is mocked: the real macOS login item is never touched by this suite. The marker is read by
 * the REAL reader from temp directories (fixtures transcribed in releaseMarkerReader-4274).
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";

const mockApp = {
  isPackaged: true,
  getPath: jest.fn(() => "/unused"),
  setLoginItemSettings: jest.fn(),
  getLoginItemSettings: jest.fn(() => ({ openAtLogin: false, wasOpenedAtLogin: false, status: "not-registered" })),
};
jest.mock("electron", () => ({ app: mockApp }));
jest.mock("../../logService", () => ({ __esModule: true, default: { warn: jest.fn(), info: jest.fn() } }));

import {
  currentLoginItemEnv,
  OWNER_FILE,
  RECORDING_FILE,
  hasOwnerRecord,
  loginItemPort,
  logLoginItemAtStart,
  portRefusal,
  readOpenAtLogin,
  removeLoginItemKeeprAdded,
  setOpenAtLogin,
  type LoginItemEnv,
} from "../loginItem";
import { MARKER_FILE, readReleaseMarker } from "../releaseMarker";
// eslint-disable-next-line @typescript-eslint/no-var-requires
const logService = require("../../logService").default as { info: jest.Mock; warn: jest.Mock };

const REL_PLIST = `<plist version="1.0"><dict>
    <key>CFBundleExecutable</key>
    <string>Keepr</string>
    <key>CFBundleIdentifier</key>
    <string>com.keeprcompliance.keepr</string>
</dict></plist>`;
const REL_MARKER = { release: true, appId: "com.keeprcompliance.keepr", productName: "Keepr", runId: "1" };
const REL_EXE = "/Applications/Keepr.app/Contents/MacOS/Keepr";

const dirs: string[] = [];
const tmp = () => {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), "li4274-"));
  dirs.push(d);
  return d;
};
afterAll(() => {
  for (const d of dirs) fs.rmSync(d, { recursive: true, force: true });
});

/** A packaged release in /Applications with a valid marker, unless overridden. Resources and userData are temp dirs. */
function env(over: Partial<LoginItemEnv> & { markerFile?: unknown | null } = {}): LoginItemEnv {
  const root = tmp();
  const res = path.join(root, "Contents", "Resources");
  fs.mkdirSync(res, { recursive: true });
  fs.writeFileSync(path.join(root, "Contents", "Info.plist"), REL_PLIST);
  const marker = over.markerFile === undefined ? REL_MARKER : over.markerFile;
  if (marker !== null) fs.writeFileSync(path.join(res, MARKER_FILE), JSON.stringify(marker));
  const base: LoginItemEnv = {
    platform: "darwin",
    isPackaged: true,
    exePath: REL_EXE,
    userDataDirEnv: undefined,
    userDataDirSwitch: false,
    userData: tmp(),
    marker: () =>
      readReleaseMarker({
        platform: base.platform,
        isPackaged: base.isPackaged,
        resourcesPath: res,
        exePath: base.exePath,
        readText: (f) => fs.readFileSync(f, "utf8"),
      }),
  };
  const { markerFile: _m, ...rest } = over;
  return Object.assign(base, rest);
}

/** What macOS would say, kept by the fake real port. */
let macStatus: string;
beforeEach(() => {
  macStatus = "not-registered";
  mockApp.setLoginItemSettings.mockReset();
  mockApp.setLoginItemSettings.mockImplementation((s: { openAtLogin: boolean }) => {
    macStatus = s.openAtLogin ? "enabled" : "not-registered";
  });
  mockApp.getLoginItemSettings.mockReset();
  mockApp.getLoginItemSettings.mockImplementation(() => ({ openAtLogin: macStatus === "enabled", wasOpenedAtLogin: false, status: macStatus }));
  logService.info.mockClear();
});

const recorded = (e: LoginItemEnv) => {
  try {
    return JSON.parse(fs.readFileSync(path.join(e.userData, RECORDING_FILE), "utf8"));
  } catch {
    return null;
  }
};

describe("C-LOGIN: only an installed release build gets the real login item", () => {
  it("packaged + darwin + /Applications + valid marker → the real port (mainAppService)", () => {
    const e = env();
    expect(portRefusal(e)).toBeNull();
    expect(loginItemPort(e).kind).toBe("real");
    expect(setOpenAtLogin(true, e)).toEqual({ on: true, status: "enabled", port: "real" });
    expect(mockApp.setLoginItemSettings).toHaveBeenCalledWith({ openAtLogin: true, type: "mainAppService" });
    expect(recorded(e)).toBeNull();
  });

  const REFUSED: Array<[string, Partial<LoginItemEnv> & { markerFile?: unknown | null }, string]> = [
    ["Windows", { platform: "win32" }, "not_mac"],
    ["unpackaged (npm run dev)", { isPackaged: false, exePath: "/x/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron" }, "not_packaged"],
    ["KEEPR_USER_DATA_DIR set", { userDataDirEnv: "/tmp/fixture" }, "user_data_dir_env"],
    ["--user-data-dir switch", { userDataDirSwitch: true }, "user_data_dir_switch"],
    ["a local package in dist/mac-arm64", { exePath: "/Users/someone/Mad/dist/mac-arm64/Keepr.app/Contents/MacOS/Keepr" }, "not_in_applications"],
    ["release/mac-arm64 (electron-builder output)", { exePath: "/Users/someone/Mad/release/mac-arm64/Keepr.app/Contents/MacOS/Keepr" }, "not_in_applications"],
    ["translocated from Downloads", { exePath: "/private/var/folders/xx/AppTranslocation/ABC/d/Keepr.app/Contents/MacOS/Keepr" }, "not_in_applications"],
    ["a path that only contains /Applications/", { exePath: "/Users/someone/Applications/Keepr.app/Contents/MacOS/Keepr" }, "not_in_applications"],
    ["packaged + /Applications + NO marker (a locally packaged build copied there)", { markerFile: null }, "no_release_marker"],
    ["packaged + /Applications + a QA marker in a release bundle", { markerFile: { ...REL_MARKER, appId: "com.keeprcompliance.keepr.qa", productName: "Keepr QA" } }, "no_release_marker"],
    ["packaged + /Applications + marker release:false", { markerFile: { ...REL_MARKER, release: false } }, "no_release_marker"],
  ];
  it.each(REFUSED)("%s → recording port; switching on never calls setLoginItemSettings", (_l, over, reason) => {
    const e = env(over);
    expect(portRefusal(e)).toBe(reason);
    expect(loginItemPort(e).kind).toBe("recording");
    expect(setOpenAtLogin(true, e)).toEqual({ on: true, status: "enabled", port: "recording" });
    expect(recorded(e)).toEqual({ v: 1, openAtLogin: true });
    expect(setOpenAtLogin(false, e)).toEqual({ on: false, status: "not-registered", port: "recording" });
    expect(recorded(e)).toEqual({ v: 1, openAtLogin: false });
    expect(mockApp.setLoginItemSettings).not.toHaveBeenCalled();
    expect(mockApp.getLoginItemSettings).not.toHaveBeenCalled();
  });

  it("the port is chosen at every call: the same process moves from recording to real when its marker appears", () => {
    const e = env({ markerFile: null });
    expect(loginItemPort(e).kind).toBe("recording");
    // Point the marker read at a bundle that has one.
    const withMarker = env();
    e.marker = withMarker.marker;
    expect(loginItemPort(e).kind).toBe("real");
  });

  it("the marker is read only after the cheaper checks refuse nothing (unpackaged never reads it)", () => {
    const marker = jest.fn(() => ({ release: true as const, appId: "a", productName: "Keepr", runId: null }));
    expect(portRefusal({ ...env(), isPackaged: false, marker })).toBe("not_packaged");
    expect(marker).not.toHaveBeenCalled();
  });
});

describe("the process's own environment (production wiring)", () => {
  it("the marker is read from process.resourcesPath (the packaged Resources), never from the app folder or cwd", () => {
    const root = tmp();
    const res = path.join(root, "Contents", "Resources");
    const appDir = path.join(res, "app.asar.unpacked-like");
    fs.mkdirSync(appDir, { recursive: true });
    fs.writeFileSync(path.join(root, "Contents", "Info.plist"), REL_PLIST);
    // A marker beside the app code (where a local checkout's stray file would sit) must not count.
    fs.writeFileSync(path.join(appDir, MARKER_FILE), JSON.stringify(REL_MARKER));
    const saved = { resourcesPath: (process as { resourcesPath?: string }).resourcesPath, platform: process.platform };
    Object.defineProperty(process, "resourcesPath", { value: res, configurable: true, writable: true });
    Object.defineProperty(process, "platform", { value: "darwin", configurable: true });
    mockApp.getPath.mockImplementation(((name: string) => (name === "exe" ? REL_EXE : name === "userData" ? tmp() : appDir)) as never);
    (mockApp as { getAppPath?: () => string }).getAppPath = () => appDir;
    try {
      expect(currentLoginItemEnv().marker()).toEqual({ release: false, reason: "unreadable" });
      fs.writeFileSync(path.join(res, MARKER_FILE), JSON.stringify(REL_MARKER));
      expect(currentLoginItemEnv().marker().release).toBe(true);
    } finally {
      Object.defineProperty(process, "resourcesPath", { value: saved.resourcesPath, configurable: true, writable: true });
      Object.defineProperty(process, "platform", { value: saved.platform, configurable: true });
      mockApp.getPath.mockImplementation(() => "/unused");
    }
  });
});

describe("C-LOGIN-3 / C-SWITCH-1: the switch reports what the system says", () => {
  it("requires-approval after registering: reported as not on, owner record kept (Keepr did register it)", () => {
    const e = env();
    mockApp.setLoginItemSettings.mockImplementation(() => {
      macStatus = "requires-approval";
    });
    expect(setOpenAtLogin(true, e)).toEqual({ on: false, status: "requires-approval", port: "real" });
    expect(hasOwnerRecord(e)).toBe(true);
  });

  it("registering silently did nothing (still not-registered): not on, owner record deleted", () => {
    const e = env();
    mockApp.setLoginItemSettings.mockImplementation(() => undefined);
    expect(setOpenAtLogin(true, e)).toEqual({ on: false, status: "not-registered", port: "real" });
    expect(hasOwnerRecord(e)).toBe(false);
  });

  it("order on: the owner record exists before macOS is asked", () => {
    const e = env();
    let ownerAtCall: boolean | null = null;
    mockApp.setLoginItemSettings.mockImplementation((s: { openAtLogin: boolean }) => {
      ownerAtCall = hasOwnerRecord(e);
      macStatus = s.openAtLogin ? "enabled" : "not-registered";
    });
    setOpenAtLogin(true, e);
    expect(ownerAtCall).toBe(true);
  });

  it("off: unregisters, reads back, deletes the owner record only when macOS no longer reports it enabled", () => {
    const e = env();
    setOpenAtLogin(true, e);
    mockApp.setLoginItemSettings.mockImplementation(() => undefined); // unregister fails: still enabled
    expect(setOpenAtLogin(false, e)).toEqual({ on: true, status: "enabled", port: "real" });
    expect(hasOwnerRecord(e)).toBe(true);
    mockApp.setLoginItemSettings.mockImplementation((s: { openAtLogin: boolean }) => {
      macStatus = s.openAtLogin ? "enabled" : "not-registered";
    });
    expect(setOpenAtLogin(false, e)).toEqual({ on: false, status: "not-registered", port: "real" });
    expect(hasOwnerRecord(e)).toBe(false);
  });

  it("read: an item removed by the person in System Settings deletes the owner record (repair N3)", () => {
    const e = env();
    setOpenAtLogin(true, e);
    macStatus = "not-registered";
    expect(readOpenAtLogin(e)).toEqual({ on: false, status: "not-registered", port: "real" });
    expect(hasOwnerRecord(e)).toBe(false);
  });

  it("an unknown status from macOS is treated as not registered", () => {
    const e = env();
    macStatus = "something-new";
    expect(readOpenAtLogin(e).on).toBe(false);
  });

  it("never throws: a failing getLoginItemSettings reads as off", () => {
    const e = env();
    mockApp.getLoginItemSettings.mockImplementation(() => {
      throw new Error("boom");
    });
    expect(readOpenAtLogin(e)).toEqual({ on: false, status: "not-registered", port: "recording" });
    expect(setOpenAtLogin(true, e).on).toBe(false);
  });
});

describe("removal of the item Keepr added", () => {
  it("with the owner record: unregistered and the record deleted", () => {
    const e = env();
    setOpenAtLogin(true, e);
    mockApp.setLoginItemSettings.mockClear();
    removeLoginItemKeeprAdded("turn_off", e);
    expect(mockApp.setLoginItemSettings).toHaveBeenCalledWith({ openAtLogin: false, type: "mainAppService" });
    expect(macStatus).toBe("not-registered");
    expect(hasOwnerRecord(e)).toBe(false);
    expect(fs.existsSync(path.join(e.userData, OWNER_FILE))).toBe(false);
  });

  it("without the owner record (an item the person added by hand): untouched, zero login-item calls", () => {
    const e = env();
    macStatus = "enabled";
    removeLoginItemKeeprAdded("turn_off", e);
    expect(mockApp.setLoginItemSettings).not.toHaveBeenCalled();
    expect(mockApp.getLoginItemSettings).not.toHaveBeenCalled();
    expect(macStatus).toBe("enabled");
  });

  it("off macOS: nothing", () => {
    const e = env({ platform: "win32" });
    fs.writeFileSync(path.join(e.userData, OWNER_FILE), "{}");
    removeLoginItemKeeprAdded("reset", e);
    expect(mockApp.setLoginItemSettings).not.toHaveBeenCalled();
    expect(hasOwnerRecord(e)).toBe(true);
  });
});

describe("MF-8: the start-time line", () => {
  it("packaged macOS: logs what getLoginItemSettings says (wasOpenedAtLogin included); registers nothing", () => {
    const e = env();
    mockApp.getLoginItemSettings.mockImplementation(() => ({ openAtLogin: false, wasOpenedAtLogin: true, status: "enabled" }));
    logLoginItemAtStart(e);
    expect(mockApp.setLoginItemSettings).not.toHaveBeenCalled();
    expect(logService.info).toHaveBeenCalledWith(
      "[LoginItem] at start",
      "LoginItem",
      expect.objectContaining({ wasOpenedAtLogin: true, status: "enabled", port: "real" }),
    );
  });

  it("unpackaged or off macOS: no read at all", () => {
    logLoginItemAtStart(env({ isPackaged: false }));
    logLoginItemAtStart(env({ platform: "win32" }));
    expect(mockApp.getLoginItemSettings).not.toHaveBeenCalled();
  });
});
