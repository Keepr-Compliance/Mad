/**
 * @jest-environment node
 *
 * BACKLOG-4273 (H1) — main sends one per-deal `transaction-checklists-changed` per deal a pass wrote (deduplicated,
 * through submissionChecklistPull.notifyChecklistsChanged), and the deal-less `cloud-todos:changed` as before.
 * Mocks copied from cloudSyncHandlers.sessionOrder-4263.test.ts; the window registry is the only new one.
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
jest.mock("../../services/logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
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
type SessionListener = (change: { kind: "saved" | "cleared"; userId: string | null }) => void;
const mockListeners: SessionListener[] = [];
jest.mock("../../services/authEvents", () => ({
  // Same contract as the real registry: listeners are called in the order they subscribed.
  onSessionChanged: jest.fn((l: SessionListener) => {
    mockListeners.push(l);
    return () => undefined;
  }),
}));
jest.mock("../../services/deviceService", () => ({ getDeviceId: jest.fn(() => "device-4243") }));
const mockSend = jest.fn((_channel: string, ..._args: unknown[]) => true);
jest.mock("../../windowRegistry", () => ({ sendToMainWindow: (channel: string, ...args: unknown[]) => mockSend(channel, ...args) }));

import { installCloudSync, resetCloudSyncForTests } from "../cloudSyncHandlers";

type Deps = { onTodosChanged: () => void; onTodoDealsChanged: (ids: string[]) => void };

describe("installCloudSync: the pass's todo signals reach the window (BACKLOG-4273)", () => {
  beforeEach(() => {
    resetCloudSyncForTests();
    mockHandle.mockImplementation(() => undefined);
    mockSend.mockClear();
  });

  it("H1: deals [A, A, B] -> transaction-checklists-changed once for A and once for B, through notifyChecklistsChanged", () => {
    const service = installCloudSync();
    const deps = (service as unknown as { deps: Deps }).deps;
    deps.onTodoDealsChanged(["txn-a", "txn-a", "txn-b"]);
    expect(mockSend.mock.calls).toEqual([
      ["transaction-checklists-changed", { transactionId: "txn-a" }],
      ["transaction-checklists-changed", { transactionId: "txn-b" }],
    ]);
  });

  it("the deal-less signal is unchanged: cloud-todos:changed, no payload", () => {
    const service = installCloudSync();
    (service as unknown as { deps: Deps }).deps.onTodosChanged();
    expect(mockSend.mock.calls).toEqual([["cloud-todos:changed"]]);
  });
});
