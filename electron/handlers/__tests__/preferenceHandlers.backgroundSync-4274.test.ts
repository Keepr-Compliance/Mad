/**
 * @jest-environment node
 *
 * BACKLOG-4274 C-PREF-1 (MF5): every preferences hand-off point passes the bag to the background sync scheduler,
 * for the session user only, and a slow read never overwrites a newer write.
 *
 * Real handlers, real preferencesMirror; the cloud (supabaseService) and the session file are stand-ins.
 * Hand-off points: get (cloud read), get (local copy), save, update (the merged bag).
 */
import type { IpcMainInvokeEvent } from "electron";
import {
  createIpcHandlerRegistry,
  type IpcHandlerRegistry,
  type RegisteredIpcHandler,
} from "../../../tests/support/ipcHandlerRegistry";

let mockStored: Record<string, unknown> | null = null;
let mockSessionUser: string | null = null;
jest.mock("../../services/sessionService", () => ({
  __esModule: true,
  default: {
    loadSession: jest.fn(async () => mockStored),
    peekSession: jest.fn(async () => (mockSessionUser ? { status: "ok", session: { user: { id: mockSessionUser } } } : { status: "none" })),
    updateSession: jest.fn(async () => true),
    getGeneration: () => 1,
  },
}));
const mockIpcHandle = jest.fn();
jest.mock("electron", () => ({ ipcMain: { handle: mockIpcHandle } }));
jest.mock("../../services/supabaseService", () => ({
  __esModule: true,
  default: { getPreferences: jest.fn(), syncPreferences: jest.fn() },
}));

import { registerPreferenceHandlers } from "../preferenceHandlers";
import supabaseService from "../../services/supabaseService";
import { setBackgroundSyncSettingsSink, type SettingsHandOff } from "../../services/backgroundSync/backgroundSyncSettings";

const cloud = supabaseService as jest.Mocked<typeof supabaseService>;
// pii-allow-uuid: invented, not from any live row
const USER = "00000000-0000-4000-8000-000000004274";
// pii-allow-uuid: invented, not from any live row
const OTHER = "00000000-0000-4000-8000-000000004275";
const OFF = { backgroundSync: { checkMinutes: 0, uploadMinutes: 5 } };
const ON = { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } };

describe("BACKLOG-4274 C-PREF-1: preferences hand-off to the background sync scheduler", () => {
  let handlers: IpcHandlerRegistry;
  const event = {} as IpcMainInvokeEvent;
  const got: SettingsHandOff[] = [];
  const call = (channel: string, ...args: unknown[]) => handlers.get(channel)(event, ...args);

  beforeAll(() => {
    handlers = createIpcHandlerRegistry();
    mockIpcHandle.mockImplementation((channel: string, handler: RegisteredIpcHandler) => {
      handlers.set(channel, handler);
    });
    registerPreferenceHandlers();
    setBackgroundSyncSettingsSink((h) => got.push(h));
  });
  afterAll(() => setBackgroundSyncSettingsSink(null));

  beforeEach(() => {
    jest.clearAllMocks();
    got.length = 0;
    mockSessionUser = USER;
    mockStored = { user: { id: USER } };
    cloud.syncPreferences.mockResolvedValue(undefined);
  });

  it("get (cloud read) hands the read bag over, source cloud", async () => {
    cloud.getPreferences.mockResolvedValue(OFF);
    expect(await call("preferences:get", USER)).toMatchObject({ success: true, source: "cloud" });
    expect(got).toEqual([{ userId: USER, bag: OFF, source: "cloud" }]);
  });

  it("get (cloud read failed, local copy served) hands the copy over, source copy", async () => {
    mockStored = { user: { id: USER }, preferencesCopy: { userId: USER, preferences: OFF, copiedAt: "2026-12-01T00:00:00.000Z" } };
    cloud.getPreferences.mockRejectedValue(new Error("fetch failed"));
    expect(await call("preferences:get", USER)).toMatchObject({ success: true, source: "copy" });
    expect(got).toEqual([{ userId: USER, bag: OFF, source: "copy" }]);
  });

  it("save hands the saved bag over after the cloud accepted it, source write", async () => {
    expect(await call("preferences:save", USER, OFF)).toEqual({ success: true });
    expect(got).toEqual([{ userId: USER, bag: OFF, source: "write" }]);
  });

  it("a failed save hands nothing over", async () => {
    cloud.syncPreferences.mockRejectedValue(new Error("offline"));
    expect((await call("preferences:save", USER, OFF)).success).toBe(false);
    expect(got).toEqual([]);
  });

  it("update hands the MERGED bag over (not the partial), source write", async () => {
    cloud.getPreferences.mockResolvedValue({ theme: "dark", backgroundSync: { uploadMinutes: 5 } });
    const r = await call("preferences:update", USER, { backgroundSync: { checkMinutes: 0 } });
    expect(r.success).toBe(true);
    expect(got).toEqual([{ userId: USER, bag: { theme: "dark", backgroundSync: { uploadMinutes: 5, checkMinutes: 0 } }, source: "write" }]);
  });

  it("an update that does not name backgroundSync hands nothing over", async () => {
    cloud.getPreferences.mockResolvedValue({ theme: "dark" });
    await call("preferences:update", USER, { theme: "light" });
    expect(got).toEqual([]);
  });

  it("another user's bag is never handed over (get, save, update)", async () => {
    mockSessionUser = OTHER;
    cloud.getPreferences.mockResolvedValue(OFF);
    await call("preferences:get", USER);
    await call("preferences:save", USER, OFF);
    await call("preferences:update", USER, { backgroundSync: { checkMinutes: 0 } });
    expect(got).toEqual([]);
  });

  it("stale-read guard: a get in flight, an update sets Off, the get resolves with the old bag → only the Off is handed over", async () => {
    let releaseRead: (v: Record<string, unknown>) => void = () => undefined;
    cloud.getPreferences.mockImplementationOnce(() => new Promise((r) => (releaseRead = r)));
    const pendingGet = call("preferences:get", USER);
    cloud.getPreferences.mockResolvedValueOnce(ON);
    await call("preferences:update", USER, { backgroundSync: { checkMinutes: 0 } });
    releaseRead(ON);
    await pendingGet;
    expect(got).toEqual([{ userId: USER, bag: { backgroundSync: { checkMinutes: 0, uploadMinutes: 1 } }, source: "write" }]);
  });

  it("stale-read guard on the copy branch too: a save during a failing read wins", async () => {
    mockStored = { user: { id: USER }, preferencesCopy: { userId: USER, preferences: ON, copiedAt: "2026-12-01T00:00:00.000Z" } };
    let failRead: (e: unknown) => void = () => undefined;
    cloud.getPreferences.mockImplementationOnce(() => new Promise((_r, j) => (failRead = j)));
    const pendingGet = call("preferences:get", USER);
    await call("preferences:save", USER, OFF);
    failRead(new Error("fetch failed"));
    await pendingGet;
    expect(got).toEqual([{ userId: USER, bag: OFF, source: "write" }]);
  });
});
