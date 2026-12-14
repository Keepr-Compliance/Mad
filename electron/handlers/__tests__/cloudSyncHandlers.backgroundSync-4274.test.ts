/**
 * @jest-environment node
 *
 * BACKLOG-4274: installCloudSync's background sync wiring, through the real installer.
 * - C-WAKE-1 (M8): powerMonitor "resume" still kicks the upload, now through scheduler.wake(), with the check's
 *   gate false (database not ready, nobody signed in).
 * - will-quit → scheduler.stop() (should-fix 3); suspend → scheduler.suspend().
 * - the preferences hand-off reaches the scheduler.
 * - a scheduler that fails to build leaves the cloud sync engine installed and resume → kick as before.
 */
type Listener = (...args: unknown[]) => void;
const mockPower: Record<string, Listener[]> = {};
const mockApp: Record<string, Listener[]> = {};
const mockHandle = jest.fn();
// A registration the test makes throw, by name.
let mockThrowOn: string | null = null;
let mockSessionCalls = 0;
jest.mock("electron", () => ({
  app: {
    isPackaged: true,
    getAppPath: jest.fn(() => "/app"),
    on: jest.fn((name: string, l: Listener) => {
      if (name === mockThrowOn) throw new Error("boom");
      (mockApp[name] ??= []).push(l);
    }),
  },
  ipcMain: { handle: mockHandle },
  net: { isOnline: jest.fn(() => true) },
  powerMonitor: {
    on: jest.fn((name: string, l: Listener) => {
      if (name === mockThrowOn) throw new Error("boom");
      (mockPower[name] ??= []).push(l);
    }),
  },
  shell: { openExternal: jest.fn() },
}));
jest.mock("@sentry/electron/main", () => ({ captureMessage: jest.fn() }));
const mockWarn = jest.fn();
jest.mock("../../services/logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: mockWarn, error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../../services/db/core/dbConnection", () => ({ getRawDatabase: jest.fn() }));
jest.mock("../../services/databaseService", () => ({ __esModule: true, default: { isInitialized: jest.fn(() => false) } }));
jest.mock("../../services/initializationBroadcaster", () => ({
  initializationBroadcaster: { whenDbReady: jest.fn(() => new Promise(() => undefined)) },
}));
jest.mock("../../services/supabaseService", () => ({
  __esModule: true,
  default: { getAuthUserId: jest.fn(() => null), getClient: jest.fn() },
}));
jest.mock("../../services/sessionService", () => ({ __esModule: true, default: { loadSession: jest.fn(async () => null) } }));
jest.mock("../../services/sessionSecurityService", () => ({ __esModule: true, default: { getLastActivity: jest.fn(() => null) } }));
// The scheduler's subscription is the third one the installer makes (identity, refreshSchedule, scheduler).
jest.mock("../../services/authEvents", () => ({
  onSessionChanged: jest.fn(() => {
    mockSessionCalls++;
    if (mockThrowOn === "session change" && mockSessionCalls === 3) throw new Error("boom");
    return () => undefined;
  }),
}));
jest.mock("../../services/deviceService", () => ({ getDeviceId: jest.fn(() => "device-4274") }));
jest.mock("../featureGateHandlers", () => ({ isStrictFeatureAllowed: jest.fn(async () => false) }));

import { getBackgroundSyncScheduler, getImportLock, installCloudSync, resetCloudSyncForTests } from "../cloudSyncHandlers";
import { CloudSyncService } from "../../services/cloudSync/cloudSyncService";
import { BackgroundSyncScheduler } from "../../services/backgroundSync/backgroundSyncScheduler";
import { handOffBackgroundSyncSettings } from "../../services/backgroundSync/backgroundSyncSettings";
import { installedImportLock } from "../../services/backgroundSync/importLock";

const emit = (bag: Record<string, Listener[]>, name: string) => (bag[name] ?? []).forEach((l) => l());

describe("installCloudSync: background sync wiring (BACKLOG-4274)", () => {
  beforeEach(() => {
    resetCloudSyncForTests();
    for (const k of Object.keys(mockPower)) delete mockPower[k];
    for (const k of Object.keys(mockApp)) delete mockApp[k];
    mockHandle.mockImplementation(() => undefined);
    jest.restoreAllMocks();
    mockWarn.mockClear();
    mockThrowOn = null;
    mockSessionCalls = 0;
  });

  it("C-WAKE-1: resume kicks the upload once, through the scheduler, while the check gate is false", async () => {
    const kick = jest.spyOn(CloudSyncService.prototype, "kick").mockResolvedValue(null);
    const wake = jest.spyOn(BackgroundSyncScheduler.prototype, "wake");
    expect(installCloudSync()).not.toBeNull();
    expect(getBackgroundSyncScheduler()).not.toBeNull();
    expect(getImportLock()).not.toBeNull();
    expect(mockPower.resume).toHaveLength(1);
    emit(mockPower, "resume");
    await Promise.resolve();
    expect(wake).toHaveBeenCalledTimes(1);
    expect(kick).toHaveBeenCalledTimes(1);
    expect(getBackgroundSyncScheduler()!.getGate().sOn).toBe(false);
  });

  it("BACKLOG-4274 P3: the lock the interactive wait reads is the installed one; a reset clears it", () => {
    jest.spyOn(CloudSyncService.prototype, "kick").mockResolvedValue(null);
    expect(installedImportLock()).toBeNull();
    expect(installCloudSync()).not.toBeNull();
    expect(getImportLock()).not.toBeNull();
    expect(installedImportLock()).toBe(getImportLock());
    resetCloudSyncForTests();
    expect(installedImportLock()).toBeNull();
  });

  it("will-quit stops the scheduler; suspend suspends it", () => {
    const stop = jest.spyOn(BackgroundSyncScheduler.prototype, "stop");
    const suspend = jest.spyOn(BackgroundSyncScheduler.prototype, "suspend");
    installCloudSync();
    expect(mockApp["will-quit"]).toHaveLength(1);
    expect(mockApp["before-quit"]).toBeUndefined();
    emit(mockPower, "suspend");
    expect(suspend).toHaveBeenCalledTimes(1);
    expect(stop).not.toHaveBeenCalled();
    emit(mockApp, "will-quit");
    expect(stop).toHaveBeenCalledTimes(1);
  });

  it("the preferences hand-off reaches the installed scheduler", () => {
    const handOff = jest.spyOn(BackgroundSyncScheduler.prototype, "handOffSettings");
    installCloudSync();
    handOffBackgroundSyncSettings({ userId: "u-4274", bag: { backgroundSync: { checkMinutes: 0 } }, source: "write" });
    expect(handOff).toHaveBeenCalledWith({ userId: "u-4274", bag: { backgroundSync: { checkMinutes: 0 } }, source: "write" });
  });

  it.each(["session change", "resume", "suspend", "will-quit"])(
    "S4: a throwing %s registration is logged and the engine and the other registrations still start",
    (name) => {
      mockThrowOn = name;
      expect(installCloudSync()).not.toBeNull();
      expect(getBackgroundSyncScheduler()).not.toBeNull();
      expect(mockWarn).toHaveBeenCalledWith(`[BackgroundSync] could not register ${name}`, "BackgroundSync", { code: "Error" });
      if (name !== "resume") expect(mockPower.resume).toHaveLength(1);
      if (name !== "suspend") expect(mockPower.suspend).toHaveLength(1);
      if (name !== "will-quit") expect(mockApp["will-quit"]).toHaveLength(1);
    },
  );

  it("a scheduler that fails to build: the engine stays installed and resume still kicks the upload", async () => {
    const kick = jest.spyOn(CloudSyncService.prototype, "kick").mockResolvedValue(null);
    jest.spyOn(CloudSyncService.prototype, "onPassOutcome").mockImplementation(() => {
      throw new Error("boom");
    });
    expect(installCloudSync()).not.toBeNull();
    expect(getBackgroundSyncScheduler()).toBeNull();
    expect(mockWarn).toHaveBeenCalledWith("[BackgroundSync] Not installed this launch", "BackgroundSync", { code: "Error" });
    expect(mockApp["will-quit"]).toBeUndefined();
    emit(mockPower, "resume");
    await Promise.resolve();
    expect(kick).toHaveBeenCalledTimes(1);
  });
});
