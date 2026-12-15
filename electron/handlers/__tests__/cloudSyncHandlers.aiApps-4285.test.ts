/**
 * @jest-environment node
 *
 * BACKLOG-4285 M7b: the three ai-apps channels pass the service only an exact app name ("claude" | "chatgpt") or a
 * boolean; anything else is invalid_input and reaches no service method. Electron mocks: the install-4243 header.
 */
const mockHandle = jest.fn();
jest.mock("electron", () => ({
  // BACKLOG-4274: installCloudSync stops the background sync scheduler on will-quit.
  app: { isPackaged: true, getAppPath: jest.fn(() => "/app"), on: jest.fn() },
  ipcMain: { handle: mockHandle },
  net: { isOnline: jest.fn(() => true) },
  powerMonitor: { on: jest.fn() },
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
jest.mock("../../services/authEvents", () => ({ onSessionChanged: jest.fn(() => () => undefined) }));
jest.mock("../../services/deviceService", () => ({ getDeviceId: jest.fn(() => "device-4243") }));
jest.mock("../featureGateHandlers", () => ({ isStrictFeatureAllowed: jest.fn(async () => false) }));

import { registerCloudSyncHandlers } from "../cloudSyncHandlers";
import type { CloudSyncService } from "../../services/cloudSync/cloudSyncService";

function registered() {
  const svc = {
    aiAppsStatus: jest.fn(async () => ({ success: true })),
    aiAppsDisconnect: jest.fn(async () => ({ success: true })),
    aiAppsOpen: jest.fn(async () => ({ success: true })),
  };
  mockHandle.mockReset();
  registerCloudSyncHandlers(svc as unknown as CloudSyncService);
  const handlers = new Map<string, (e: unknown, a?: unknown) => unknown>(mockHandle.mock.calls.map((c) => [c[0], c[1]]));
  return { svc, handlers };
}

describe("BACKLOG-4285 M7b: ai-apps channel arguments", () => {
  it.each(["cloud-sync:ai-apps-open", "cloud-sync:ai-apps-disconnect"])("%s: an exact app name reaches the service", async (ch) => {
    const { svc, handlers } = registered();
    await handlers.get(ch)!({}, { app: "claude" });
    await handlers.get(ch)!({}, { app: "chatgpt" });
    const fn = ch.endsWith("open") ? svc.aiAppsOpen : svc.aiAppsDisconnect;
    expect(fn.mock.calls).toEqual([["claude"], ["chatgpt"]]);
  });

  it.each(["cloud-sync:ai-apps-open", "cloud-sync:ai-apps-disconnect"])("%s: anything else is invalid_input and calls nothing", async (ch) => {
    const { svc, handlers } = registered();
    const bad: unknown[] = [{ app: "https://x" }, {}, null, undefined, { app: "constructor" }, { app: "__proto__" }, "claude", { app: ["claude"] }];
    for (const args of bad) {
      expect(await handlers.get(ch)!({}, args)).toEqual({ success: false, error: "invalid_input" });
    }
    expect(svc.aiAppsOpen).not.toHaveBeenCalled();
    expect(svc.aiAppsDisconnect).not.toHaveBeenCalled();
  });

  it("status: only an explicit false reuses the address; anything else reads it again", async () => {
    const { svc, handlers } = registered();
    const h = handlers.get("cloud-sync:ai-apps-status")!;
    await h({}, { refreshAddress: false });
    await h({}, { refreshAddress: true });
    await h({}, { refreshAddress: "false" });
    await h({}, null);
    expect(svc.aiAppsStatus.mock.calls).toEqual([[false], [true], [true], [true]]);
  });
});
