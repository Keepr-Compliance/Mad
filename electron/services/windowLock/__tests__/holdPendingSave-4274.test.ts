/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): the lock while the last sign-in's session is not saved
 * (the awaiting-write flag: session.json still holds the previous session and
 * every normal read of it answers "unreadable").
 *
 * P1  Keepr Cloud on, a Mac, 31 min without input -> locked; lock:get-state
 *     answers sign-out only.
 * P2  input every few minutes keeps it open (the heartbeat counts).
 * P3  24 h after the sign-in that is waiting for its write -> locked ("day").
 * P4  no sign-in time known -> locked.
 * P5  Keepr Cloud off, or Windows: today's answer ("unreadable"), nothing
 *     happens (no sign-out, no lock) — as today.
 * P6  no signed-in user known (no cloud session): nothing happens, as today.
 */
const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../../logService", () => ({ __esModule: true, default: mockLog }));

const TOKEN = "token-hold-4274";
const USER = "user-hold-4274";

type Stored = Record<string, unknown> & { sessionToken: string };
let mockStored: Stored | null = null;
const mockUpdates: Array<Record<string, unknown>> = [];
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: async () =>
      require("../../sessionFileState").isSessionFileAwaitingWrite()
        ? { status: "unreadable" }
        : mockStored
          ? { status: "ok", session: mockStored }
          : { status: "none" },
    updateSession: async (u: Record<string, unknown>) => {
      mockUpdates.push(u);
      if (!mockStored) return false;
      mockStored = { ...mockStored, ...u };
      return true;
    },
    clearSession: async () => {
      mockStored = null;
      return true;
    },
  },
}));

let mockRow: { user_id: string; created_at: string; last_accessed_at: string; expires_at: string } | null = null;
jest.mock("../../databaseService", () => ({
  __esModule: true,
  default: {
    isInitialized: () => true,
    getSessionTimes: (t: string) => (t === TOKEN ? mockRow : null),
  },
}));

const mockSignOut = jest.fn(async () => {
  mockStored = null;
  mockRow = null;
});
jest.mock("../../../handlers/sessionSignOut", () => ({ signOutLocalSession: () => mockSignOut() }));

const mockWin = {
  reloads: 0,
  isDestroyed: () => false,
  isVisible: () => true,
  close: jest.fn(),
  webContents: {
    reload: () => {
      mockWin.reloads += 1;
    },
    once: () => undefined,
    navigationHistory: { clear: () => undefined },
  },
};
jest.mock("../../../windowRegistry", () => ({
  getMainWindow: () => mockWin,
  sendToMainWindow: jest.fn(() => false),
}));
type PowerListener = () => void;
const mockPower = new Map<string, PowerListener[]>();
jest.mock("electron", () => ({
  BrowserWindow: { getAllWindows: () => [mockWin] },
  powerMonitor: {
    on: (event: string, l: PowerListener) => {
      mockPower.set(event, [...(mockPower.get(event) ?? []), l]);
    },
  },
}));
jest.mock("../lockEntry", () => ({ reportWindowLockEntry: jest.fn() }));
let mockAuthUserId: string | null = null;
jest.mock("../../supabaseService", () => ({ __esModule: true, default: { getAuthUserId: () => mockAuthUserId } }));
jest.mock("../../backgroundSync/interactiveWait", () => ({ cancelInteractiveWaiters: jest.fn(() => 0) }));

import { enforceSessionIdle, startSessionIdleEnforcement, stopSessionIdleEnforcement } from "../../sessionIdleEnforcer";
import sessionSecurityService from "../../sessionSecurityService";
import { isWindowLocked, setWindowLocked } from "../lockState";
import { installCloudOnHereReader, resetCloudOnHereReaderForTests } from "../holdRules";
import { lockIfHoldDue, resetHoldTriggersForTests, resetHoldWakeCheckForTests } from "../holdTriggers";
import { windowLockReason } from "../lockWindow";
import { schedulerWorld } from "../../backgroundSync/__tests__/helpers/schedulerWorld";

const MIN = 60 * 1000;
const HOUR = 60 * MIN;
const T0 = Date.UTC(2026, 11, 8, 12, 0, 0);
const realPlatform = process.platform;

function sqlite(ms: number): string {
  return new Date(ms).toISOString().replace("T", " ").slice(0, 19);
}

function signIn(at: number, extra: Record<string, unknown> = {}): void {
  mockStored = { sessionToken: TOKEN, user: { id: USER }, createdAt: at, windowAuthorizedAt: at, expiresAt: at + 24 * HOUR, ...extra };
  mockRow = { user_id: USER, created_at: sqlite(at), last_accessed_at: sqlite(at), expires_at: new Date(at + 24 * HOUR).toISOString() };
}

function setPlatform(p: string): void {
  Object.defineProperty(process, "platform", { value: p, configurable: true });
}

let cloudOn: boolean | null = true;

beforeEach(() => {
  jest.useFakeTimers({ now: T0 });
  setPlatform("darwin");
  setWindowLocked(false);
  sessionSecurityService.clearAllActivity();
  resetHoldTriggersForTests();
  resetCloudOnHereReaderForTests();
  cloudOn = true;
  installCloudOnHereReader(() => cloudOn);
  mockSignOut.mockClear();
  mockUpdates.length = 0;
  mockWin.reloads = 0;
  signIn(T0);
});
afterEach(() => {
  jest.useRealTimers();
  setPlatform(realPlatform);
  setWindowLocked(false);
  stopSessionIdleEnforcement();
});

const heartbeat = () => enforceSessionIdle({ recordActivity: true });
const tick = () => enforceSessionIdle({ recordActivity: false });
const at = (ms: number) => jest.setSystemTime(T0 + ms);


import { setSessionFileAwaitingWrite } from "../../sessionFileState";
import { lockStateForWindow } from "../unlockSignIn";

afterEach(() => setSessionFileAwaitingWrite(false));

function awaitingWriteAt(ms: number): void {
  jest.setSystemTime(T0 + ms);
  setSessionFileAwaitingWrite(true);
  mockAuthUserId = USER;
}

it("P1 31 min without input while the sign-in is unsaved: locked, sign-out only", async () => {
  awaitingWriteAt(0);
  expect(await heartbeat()).toBe("active");
  at(31 * MIN);
  expect(await tick()).toBe("locked");
  expect(isWindowLocked()).toBe(true);
  expect(mockSignOut).not.toHaveBeenCalled();
  expect(await lockStateForWindow(false)).toEqual({ locked: true, signOutOnly: true });
});

it("P2 input keeps it open", async () => {
  awaitingWriteAt(0);
  for (let m = 5; m <= 60; m += 5) {
    at(m * MIN);
    expect(await heartbeat()).toBe("active");
  }
  expect(isWindowLocked()).toBe(false);
});

it("P3 24 h after the unsaved sign-in: locked (day)", async () => {
  awaitingWriteAt(0);
  for (let m = 1; m < 24 * 60; m += 20) {
    at(m * MIN);
    await heartbeat();
  }
  expect(isWindowLocked()).toBe(false);
  at(24 * HOUR + 2 * MIN);
  expect(await heartbeat()).toBe("locked");
  expect(windowLockReason()).toBe("day");
});

it("P4 no sign-in time known: locked", async () => {
  mockAuthUserId = USER;
  require("../../sessionFileState").resetSessionFileAwaitingSinceForTests?.();
  setSessionFileAwaitingWrite(true);
  require("../../sessionFileState").resetSessionFileAwaitingSinceForTests?.();
  expect(await tick()).toBe("locked");
});

it.each([
  ["Keepr Cloud off", "darwin", false],
  ["Windows", "win32", true],
])("P5 %s: today's answer, nothing happens", async (_n, platform, cloud) => {
  setPlatform(platform);
  cloudOn = cloud;
  awaitingWriteAt(0);
  at(25 * HOUR);
  expect(await tick()).toBe("unreadable");
  expect(await heartbeat()).toBe("unreadable");
  expect(isWindowLocked()).toBe(false);
  expect(mockSignOut).not.toHaveBeenCalled();
});

it("P6 no signed-in user known: nothing happens", async () => {
  awaitingWriteAt(0);
  mockAuthUserId = null;
  at(25 * HOUR);
  expect(await tick()).toBe("unreadable");
  expect(isWindowLocked()).toBe(false);
});
