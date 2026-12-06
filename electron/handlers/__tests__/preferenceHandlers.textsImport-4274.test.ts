/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2 (MF2): the texts check's per-user filters/source cache follows
 * every preferences read and write for the session user, a read loses to a write
 * made while it ran, it falls back cloud → local copy → cached entry → nothing
 * (never the defaults), and it is dropped on sign-out or a user change.
 *
 * Real handlers, real preferencesMirror, real authEvents; the cloud
 * (supabaseService) and the session file are stand-ins.
 *
 * Controls (each mutation run before this file was committed; see the P2 run-A hand-over):
 *   C-PREF-P2-1 (handler half)  update naming messageImport → entry carries skipAttachments
 *   C-PREF-P2-2 (handler half)  update naming messages.source → entry carries the source
 *   C-PREF-P2-3                 a read in flight loses to an update made meanwhile (handler get, and the walk read)
 *   C-PREF-P2-4 (cache half)    sign-out / another user drops the entry; a same-user event keeps it
 *   C-PREF-P2-5 (cache half)    the walk read: cloud → copy → cached → none, never defaults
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
import { emitSessionChanged } from "../../services/authEvents";
import { readPreferencesCopy } from "../../services/preferencesMirror";
import {
  getTextsImportPrefs,
  handOffTextsImportPrefs,
  onTextsImportPrefsCleared,
  readTextsImportPrefsForWalk,
  resetTextsImportPrefsForTests,
} from "../../services/backgroundSync/textsImportPrefs";
import { macMessagesSyncOnMain } from "../../services/backgroundSync/macMessagesSourcePolicy";

const cloud = supabaseService as jest.Mocked<typeof supabaseService>;
// pii-allow-uuid: invented, not from any live row
const USER = "00000000-0000-4000-8000-000000004274";
// pii-allow-uuid: invented, not from any live row
const OTHER = "00000000-0000-4000-8000-000000004275";

const STORED = {
  theme: "dark",
  messageImport: { filters: { lookbackMonths: 6, maxMessages: null, skipAttachments: true } },
  messages: { source: "macos-native" },
};

const walkDeps = {
  getPreferences: (u: string) => supabaseService.getPreferences(u),
  readCopy: (u: string) => readPreferencesCopy(u),
};

describe("BACKLOG-4274 P2: texts import preferences cache", () => {
  let handlers: IpcHandlerRegistry;
  const event = {} as IpcMainInvokeEvent;
  const call = (channel: string, ...args: unknown[]) => handlers.get(channel)(event, ...args);

  beforeAll(() => {
    handlers = createIpcHandlerRegistry();
    mockIpcHandle.mockImplementation((channel: string, handler: RegisteredIpcHandler) => {
      handlers.set(channel, handler);
    });
    registerPreferenceHandlers();
  });

  beforeEach(() => {
    jest.clearAllMocks();
    // The session subscription is the one registerPreferenceHandlers installed (beforeAll).
    resetTextsImportPrefsForTests();
    mockSessionUser = USER;
    mockStored = { user: { id: USER } };
    cloud.syncPreferences.mockResolvedValue(undefined);
  });

  describe("the four hand-off points", () => {
    it("get (cloud read) records filters and source for the session user", async () => {
      cloud.getPreferences.mockResolvedValue(STORED);
      expect(await call("preferences:get", USER)).toMatchObject({ success: true, source: "cloud" });
      expect(getTextsImportPrefs(USER)).toEqual({ filters: STORED.messageImport.filters, source: "macos-native", origin: "cloud" });
    });

    it("get (cloud failed, local copy served) records the copy", async () => {
      mockStored = { user: { id: USER }, preferencesCopy: { userId: USER, preferences: STORED, copiedAt: "2026-12-01T00:00:00.000Z" } };
      cloud.getPreferences.mockRejectedValue(new Error("fetch failed"));
      expect(await call("preferences:get", USER)).toMatchObject({ success: true, source: "copy" });
      expect(getTextsImportPrefs(USER)).toEqual({ filters: STORED.messageImport.filters, source: "macos-native", origin: "copy" });
    });

    it("save records the saved bag; a failed save records nothing", async () => {
      cloud.syncPreferences.mockRejectedValueOnce(new Error("offline"));
      expect((await call("preferences:save", USER, STORED)).success).toBe(false);
      expect(getTextsImportPrefs(USER)).toBeNull();
      expect(await call("preferences:save", USER, STORED)).toEqual({ success: true });
      expect(getTextsImportPrefs(USER)).toMatchObject({ source: "macos-native", origin: "write" });
    });

    it("C-PREF-P2-1: update turning skip attachments on → the entry says skipAttachments true", async () => {
      cloud.getPreferences.mockResolvedValue({ messageImport: { filters: { lookbackMonths: 6 } } });
      await call("preferences:update", USER, { messageImport: { filters: { skipAttachments: true } } });
      expect(getTextsImportPrefs(USER)?.filters).toEqual({ lookbackMonths: 6, skipAttachments: true });
    });

    it("C-PREF-P2-2: update switching the source to iPhone Sync → the entry turns this Mac off", async () => {
      cloud.getPreferences.mockResolvedValue(STORED);
      await call("preferences:update", USER, { messages: { source: "iphone-sync" } });
      const entry = getTextsImportPrefs(USER);
      expect(entry?.source).toBe("iphone-sync");
      expect(macMessagesSyncOnMain(entry?.source)).toBe(false);
    });

    it("update records the MERGED bag: a source-only update keeps the stored filters", async () => {
      cloud.getPreferences.mockResolvedValue(STORED);
      await call("preferences:update", USER, { messages: { source: "macos-native" } });
      expect(getTextsImportPrefs(USER)?.filters).toEqual(STORED.messageImport.filters);
    });

    it("an update naming neither key records nothing", async () => {
      cloud.getPreferences.mockResolvedValue(STORED);
      await call("preferences:update", USER, { theme: "light" });
      expect(getTextsImportPrefs(USER)).toBeNull();
    });

    it("another user's bag is never recorded (get, save, update)", async () => {
      mockSessionUser = OTHER;
      cloud.getPreferences.mockResolvedValue(STORED);
      await call("preferences:get", USER);
      await call("preferences:save", USER, STORED);
      await call("preferences:update", USER, { messages: { source: "iphone-sync" } });
      expect(getTextsImportPrefs(USER)).toBeNull();
    });
  });

  describe("C-PREF-P2-3: a read loses to a write made while it ran", () => {
    it("handler get: in flight, an update switches the source, the get resolves with the old bag → the update stays", async () => {
      let releaseRead: (v: Record<string, unknown>) => void = () => undefined;
      cloud.getPreferences.mockImplementationOnce(() => new Promise((r) => (releaseRead = r)));
      const pendingGet = call("preferences:get", USER);
      await new Promise((r) => setImmediate(r));
      cloud.getPreferences.mockResolvedValueOnce(STORED);
      await call("preferences:update", USER, { messages: { source: "iphone-sync" } });
      expect(getTextsImportPrefs(USER)?.source).toBe("iphone-sync");
      releaseRead(STORED);
      await pendingGet;
      expect(getTextsImportPrefs(USER)?.source).toBe("iphone-sync");
    });

    it("the full walk's read: in flight, an update switches the source → the walk gets the update, not its own read", async () => {
      let releaseRead: (v: Record<string, unknown>) => void = () => undefined;
      cloud.getPreferences.mockImplementationOnce(() => new Promise((r) => (releaseRead = r)));
      const walk = readTextsImportPrefsForWalk(USER, walkDeps);
      await new Promise((r) => setImmediate(r));
      cloud.getPreferences.mockResolvedValueOnce(STORED);
      await call("preferences:update", USER, { messages: { source: "iphone-sync" } });
      releaseRead(STORED);
      const got = await walk;
      expect(got.prefs?.source).toBe("iphone-sync");
      expect(got.outcome).toBe("cached");
      expect(getTextsImportPrefs(USER)?.source).toBe("iphone-sync");
    });

    it("handler get, copy path: cloud in flight, an update meanwhile, the cloud then fails and the old copy is served → the update stays", async () => {
      mockStored = { user: { id: USER }, preferencesCopy: { userId: USER, preferences: STORED, copiedAt: "2026-12-01T00:00:00.000Z" } };
      let failRead: (e: Error) => void = () => undefined;
      cloud.getPreferences.mockImplementationOnce(() => new Promise((_r, rej) => (failRead = rej)));
      const pendingGet = call("preferences:get", USER);
      await new Promise((r) => setImmediate(r));
      cloud.getPreferences.mockResolvedValueOnce(STORED);
      await call("preferences:update", USER, { messages: { source: "iphone-sync" } });
      failRead(new Error("fetch failed"));
      expect(await pendingGet).toMatchObject({ success: true, source: "copy" });
      expect(getTextsImportPrefs(USER)?.source).toBe("iphone-sync");
    });

    it("the full walk's read, copy path: cloud in flight, an update meanwhile, the cloud then fails → the update, not the old copy", async () => {
      mockStored = { user: { id: USER }, preferencesCopy: { userId: USER, preferences: STORED, copiedAt: "2026-12-01T00:00:00.000Z" } };
      let failRead: (e: Error) => void = () => undefined;
      cloud.getPreferences.mockImplementationOnce(() => new Promise((_r, rej) => (failRead = rej)));
      const walk = readTextsImportPrefsForWalk(USER, walkDeps);
      await new Promise((r) => setImmediate(r));
      cloud.getPreferences.mockResolvedValueOnce(STORED);
      await call("preferences:update", USER, { messages: { source: "iphone-sync" } });
      failRead(new Error("fetch failed"));
      const got = await walk;
      expect(got.prefs?.source).toBe("iphone-sync");
      expect(getTextsImportPrefs(USER)?.source).toBe("iphone-sync");
    });

    it("the full walk's read with no write meanwhile is recorded", async () => {
      cloud.getPreferences.mockResolvedValueOnce(STORED);
      const got = await readTextsImportPrefsForWalk(USER, walkDeps);
      expect(got).toEqual({ prefs: { filters: STORED.messageImport.filters, source: "macos-native", origin: "cloud" }, outcome: "cloud" });
    });
  });

  describe("C-PREF-P2-4: cleared on sign-out or another user, kept for the same user", () => {
    const dropped: Array<string | null> = [];
    beforeEach(() => {
      // The producer's shapes (sessionService.ts): "saved" with the session's user id on sign-in,
      // refresh and the preferences-copy write; "cleared" with null on sign-out.
      emitSessionChanged({ kind: "saved", userId: USER });
      dropped.length = 0;
      onTextsImportPrefsCleared((keep) => dropped.push(keep));
      handOffTextsImportPrefs({ userId: USER, bag: STORED, origin: "cloud" });
    });

    it("sign-out drops the entry and tells the texts check to keep no one", () => {
      emitSessionChanged({ kind: "cleared", userId: null });
      expect(getTextsImportPrefs(USER)).toBeNull();
      expect(dropped).toEqual([null]);
    });

    it("another user signing in drops the old user's entry and keeps only the new user", () => {
      emitSessionChanged({ kind: "saved", userId: OTHER });
      expect(getTextsImportPrefs(USER)).toBeNull();
      expect(dropped).toEqual([OTHER]);
    });

    it("a same-user saved event (refresh, or the local copy written by a read) keeps the entry", () => {
      emitSessionChanged({ kind: "saved", userId: USER });
      expect(getTextsImportPrefs(USER)).toMatchObject({ source: "macos-native" });
      expect(dropped).toEqual([]);
    });

    it("a saved event with no user (unknown) is treated as a sign-out", () => {
      emitSessionChanged({ kind: "saved", userId: null });
      expect(getTextsImportPrefs(USER)).toBeNull();
      expect(dropped).toEqual([null]);
    });

    it("another user signs in with no sign-out first, while the walk's read for the first user is in flight → that read is not recorded", async () => {
      resetTextsImportPrefsForTests(); // empty cache: the first user has no entry yet
      emitSessionChanged({ kind: "saved", userId: USER });
      let releaseRead: (v: Record<string, unknown>) => void = () => undefined;
      cloud.getPreferences.mockImplementationOnce(() => new Promise((r) => (releaseRead = r)));
      const walk = readTextsImportPrefsForWalk(USER, walkDeps);
      await new Promise((r) => setImmediate(r));
      emitSessionChanged({ kind: "saved", userId: OTHER });
      releaseRead(STORED);
      expect(await walk).toEqual({ prefs: null, outcome: "none" });
      expect(getTextsImportPrefs(USER)).toBeNull();
    });

    it("after sign-out, the same user's next walk reads again rather than using a dropped entry", async () => {
      emitSessionChanged({ kind: "cleared", userId: null });
      cloud.getPreferences.mockRejectedValueOnce(new Error("offline"));
      const got = await readTextsImportPrefsForWalk(USER, walkDeps);
      expect(got).toEqual({ prefs: null, outcome: "none" });
    });

    it("a sign-out while the walk's read is in flight: the read is not recorded", async () => {
      let releaseRead: (v: Record<string, unknown>) => void = () => undefined;
      cloud.getPreferences.mockImplementationOnce(() => new Promise((r) => (releaseRead = r)));
      const walk = readTextsImportPrefsForWalk(USER, walkDeps);
      await new Promise((r) => setImmediate(r));
      emitSessionChanged({ kind: "cleared", userId: null });
      releaseRead(STORED);
      expect(await walk).toEqual({ prefs: null, outcome: "none" });
      expect(getTextsImportPrefs(USER)).toBeNull();
    });
  });

  describe("C-PREF-P2-5: the walk's fallbacks never resolve to defaults", () => {
    it("cloud fails, local copy present → the copy", async () => {
      mockStored = { user: { id: USER }, preferencesCopy: { userId: USER, preferences: { messages: { source: "iphone-sync" } }, copiedAt: "2026-12-01T00:00:00.000Z" } };
      cloud.getPreferences.mockRejectedValueOnce(new Error("fetch failed"));
      const got = await readTextsImportPrefsForWalk(USER, walkDeps);
      expect(got).toEqual({ prefs: { filters: null, source: "iphone-sync", origin: "copy" }, outcome: "copy" });
    });

    it("cloud fails, no copy, a cached entry → the cached entry", async () => {
      handOffTextsImportPrefs({ userId: USER, bag: { messages: { source: "android-companion" } }, origin: "write" });
      cloud.getPreferences.mockRejectedValueOnce(new Error("fetch failed"));
      const got = await readTextsImportPrefsForWalk(USER, walkDeps);
      expect(got).toEqual({ prefs: { filters: null, source: "android-companion", origin: "write" }, outcome: "cached" });
    });

    it("cloud fails, no copy, nothing cached → nothing (hold), and nothing is recorded", async () => {
      cloud.getPreferences.mockRejectedValueOnce(new Error("fetch failed"));
      expect(await readTextsImportPrefsForWalk(USER, walkDeps)).toEqual({ prefs: null, outcome: "none" });
      expect(getTextsImportPrefs(USER)).toBeNull();
    });

    it("an empty bag from the cloud is a real answer: no filters, no source (the Mac default)", async () => {
      cloud.getPreferences.mockResolvedValueOnce({});
      const got = await readTextsImportPrefsForWalk(USER, walkDeps);
      expect(got.prefs).toEqual({ filters: null, source: undefined, origin: "cloud" });
      expect(macMessagesSyncOnMain(got.prefs?.source)).toBe(true);
    });
  });
});
