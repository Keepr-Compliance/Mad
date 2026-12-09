/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): the two lock triggers through the REAL idle check
 * (`enforceSessionIdle`), the REAL sessionSecurityService, holdTriggers and
 * lockWindow. Storage, the window and the shared sign-out are mocked; the
 * sign-out is observed, not run (the 3833 suites run it for real).
 *
 * Who locks: a Mac with Keepr Cloud on here (the settings-row reader the
 * cloud engine installs). Everyone else: today's sign-out.
 *
 * H1  C-IDLE-1   hold, 31 min without input: LOCKED, not signed out; the stored
 *                session stays; the window reloads; the marker is written.
 * H2  C-LOCK-3   the idle lock does not delete the activity record.
 * H3  C-NONCLOUD Keepr Cloud off: 31 min -> signed out, never locked.
 * H4  Windows, Keepr Cloud on: signed out, never locked.
 * H5  no reader (Keepr Cloud engine not installed yet / failed): the stored
 *                flag decides — none: signed out (H5); stored: locked (H5b).
 * H6  C-DAY-1    each 24-hour arm on its own locks ("day"), with fresh input:
 *                row expires_at; row created_at; the last sign-in.
 * H7  input every minute keeps a hold session open (no lock before 24 h).
 * H8  C-LOCK-2   a heartbeat while locked: still locked, no activity recorded.
 * H9  wake: a deadline that passed while asleep locks at once on `resume`
 *                (no minute tick); a non-hold session is not signed out by it.
 * H10 a clock set back by more than 5 minutes locks.
 * H11 the flag: a hold tick stores backgroundHold (and a last-input time
 *                when none is stored); a heartbeat stores lastInputAt at
 *                most every 5 minutes; Keepr Cloud read as off
 *                clears the flag (unlocked).
 * H12 an unknown Cloud read: the stored flag decides.
 * H13 upgrade fixture: no stored flag, Keepr Cloud on -> locked, not signed out.
 * H14 lockIfHoldDue (auth:get-current-user): hold past idle -> locked; not hold -> false.
 * H15 a busy operation waiting on a save sheet does not hold off the lock;
 *                for a non-hold session it still holds off the sign-out.
 * H16 C-IDLE-BG  the REAL background scheduler ticking every minute does not
 *                count as activity: locked at 31 min.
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
    peekSession: async () => (mockStored ? { status: "ok", session: mockStored } : { status: "none" }),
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

it("H1 C-IDLE-1 hold, 31 min without input: locked, not signed out; session kept; reload; marker", async () => {
  expect(await heartbeat()).toBe("active");
  at(31 * MIN);
  expect(await tick()).toBe("locked");
  expect(isWindowLocked()).toBe(true);
  expect(windowLockReason()).toBe("idle");
  expect(mockSignOut).not.toHaveBeenCalled();
  expect(mockStored).not.toBeNull();
  expect(mockRow).not.toBeNull();
  expect(mockWin.reloads).toBe(1);
  expect(mockStored).toMatchObject({ lockedAt: T0 + 31 * MIN, lockReason: "idle", backgroundHold: true });
});

it("H1b 29 min without input: still open", async () => {
  await heartbeat();
  at(29 * MIN);
  expect(await tick()).toBe("active");
  expect(isWindowLocked()).toBe(false);
});

it("H2 C-LOCK-3 the idle lock keeps the activity record", async () => {
  await heartbeat();
  at(31 * MIN);
  await tick();
  expect(sessionSecurityService.getLastActivity(TOKEN)).not.toBeNull();
});

it("H3 C-NONCLOUD Keepr Cloud off: signed out at 31 min, never locked", async () => {
  cloudOn = false;
  await heartbeat();
  at(31 * MIN);
  expect(await tick()).toBe("expired");
  expect(mockSignOut).toHaveBeenCalledTimes(1);
  expect(isWindowLocked()).toBe(false);
  expect(mockWin.reloads).toBe(0);
});

it("H4 Windows with Keepr Cloud on: signed out, never locked", async () => {
  setPlatform("win32");
  await heartbeat();
  at(31 * MIN);
  expect(await tick()).toBe("expired");
  expect(mockSignOut).toHaveBeenCalledTimes(1);
  expect(isWindowLocked()).toBe(false);
});

it("H4b Windows at 24 h: signed out, never locked", async () => {
  setPlatform("win32");
  at(24 * HOUR + MIN);
  await heartbeat();
  expect(mockSignOut).toHaveBeenCalledTimes(1);
  expect(isWindowLocked()).toBe(false);
});

it("H5b no reader installed, flag stored: locked (the stored flag decides)", async () => {
  resetCloudOnHereReaderForTests();
  mockStored!.backgroundHold = true;
  await heartbeat();
  at(31 * MIN);
  expect(await tick()).toBe("locked");
  expect(mockSignOut).not.toHaveBeenCalled();
});

it("H5 no reader installed, no flag stored: signed out", async () => {
  resetCloudOnHereReaderForTests();
  await heartbeat();
  at(31 * MIN);
  expect(await tick()).toBe("expired");
  expect(isWindowLocked()).toBe(false);
});

describe("H6 C-DAY-1 each 24-hour arm on its own locks", () => {
  async function freshInputThen(setup: () => void) {
    setup();
    expect(await heartbeat()).toBe("locked");
    expect(windowLockReason()).toBe("day");
    expect(mockSignOut).not.toHaveBeenCalled();
    expect(mockStored).not.toBeNull();
  }
  it("row expires_at past (created_at and the last sign-in recent)", async () => {
    await freshInputThen(() => {
      mockRow!.expires_at = new Date(T0 - MIN).toISOString();
    });
  });
  it("row created_at older than 24 h (expires_at and the last sign-in recent)", async () => {
    await freshInputThen(() => {
      mockRow!.created_at = sqlite(T0 - 24 * HOUR - MIN);
    });
  });
  it("the last sign-in older than 24 h (row recent)", async () => {
    await freshInputThen(() => {
      mockStored!.windowAuthorizedAt = T0 - 24 * HOUR - MIN;
    });
  });
  it("no windowAuthorizedAt: the file's createdAt counts", async () => {
    await freshInputThen(() => {
      delete mockStored!.windowAuthorizedAt;
      mockStored!.createdAt = T0 - 24 * HOUR - MIN;
    });
  });
  it("a sign-in time in the future locks", async () => {
    await freshInputThen(() => {
      mockStored!.windowAuthorizedAt = T0 + 10 * MIN;
    });
  });
  it("all three recent: open", async () => {
    expect(await heartbeat()).toBe("active");
  });
});

it("H7 input every minute keeps a hold session open until 24 h, then the day lock", async () => {
  for (let m = 1; m < 24 * 60; m += 30) {
    at(m * MIN);
    expect(await heartbeat()).toBe("active");
  }
  at(24 * HOUR + MIN);
  expect(await heartbeat()).toBe("locked");
  expect(windowLockReason()).toBe("day");
});

it("H8 C-LOCK-2 a heartbeat while locked: still locked, no activity recorded", async () => {
  await heartbeat();
  at(31 * MIN);
  await tick();
  const recorded = sessionSecurityService.getLastActivity(TOKEN);
  at(32 * MIN);
  expect(await heartbeat()).toBe("locked");
  expect(isWindowLocked()).toBe(true);
  expect(sessionSecurityService.getLastActivity(TOKEN)).toBe(recorded);
  expect(mockWin.reloads).toBe(1);
});

describe("H9 wake", () => {
  beforeEach(() => {
    mockPower.clear();
    resetHoldWakeCheckForTests();
    startSessionIdleEnforcement();
  });
  it("a deadline passed while asleep locks at once on resume", async () => {
    await heartbeat();
    jest.setSystemTime(T0 + 2 * HOUR); // asleep: no timer ran
    for (const l of mockPower.get("resume") ?? []) l();
    await jest.advanceTimersByTimeAsync(0);
    expect(isWindowLocked()).toBe(true);
  });
  it("the same on the Mac's screen unlock", async () => {
    await heartbeat();
    jest.setSystemTime(T0 + 2 * HOUR);
    for (const l of mockPower.get("unlock-screen") ?? []) l();
    await jest.advanceTimersByTimeAsync(0);
    expect(isWindowLocked()).toBe(true);
  });
  it("a non-hold session is not signed out by the wake check", async () => {
    cloudOn = false;
    await heartbeat();
    jest.setSystemTime(T0 + 2 * HOUR);
    for (const l of mockPower.get("resume") ?? []) l();
    await jest.advanceTimersByTimeAsync(0);
    expect(mockSignOut).not.toHaveBeenCalled();
    expect(isWindowLocked()).toBe(false);
  });
});

it("H10 a clock set back by more than 5 minutes locks", async () => {
  at(20 * MIN);
  expect(await heartbeat()).toBe("active");
  at(10 * MIN);
  expect(await heartbeat()).toBe("locked");
  expect(windowLockReason()).toBe("idle");
});

it("H11 the stored flag and the last-input time", async () => {
  await tick();
  // Just signed in (no stored last input): the first hold tick stores the flag and a last-input time.
  expect(mockUpdates).toEqual([{ backgroundHold: true, lastInputAt: T0 }]);
  mockUpdates.length = 0;
  at(MIN);
  await heartbeat();
  expect(mockUpdates).toEqual([]);
  at(3 * MIN);
  await heartbeat();
  expect(mockUpdates).toEqual([]);
  at(7 * MIN);
  await heartbeat();
  expect(mockUpdates).toEqual([{ lastInputAt: T0 + 7 * MIN }]);
  mockUpdates.length = 0;
  cloudOn = false;
  await tick();
  expect(mockUpdates).toEqual([{ backgroundHold: false }]);
});

it("H12 an unknown Cloud read: the stored flag decides", async () => {
  cloudOn = null;
  mockStored!.backgroundHold = true;
  await heartbeat();
  at(31 * MIN);
  expect(await tick()).toBe("locked");
  expect(mockSignOut).not.toHaveBeenCalled();
});

it("H12b an unknown Cloud read with no stored flag: signed out as today", async () => {
  cloudOn = null;
  await heartbeat();
  at(31 * MIN);
  expect(await tick()).toBe("expired");
  expect(isWindowLocked()).toBe(false);
});

it("H13 upgrade fixture: no stored flag, Keepr Cloud on -> locked, not signed out", async () => {
  expect(mockStored!.backgroundHold).toBeUndefined();
  await heartbeat();
  mockUpdates.length = 0;
  at(31 * MIN);
  expect(await tick()).toBe("locked");
  expect(mockSignOut).not.toHaveBeenCalled();
});

it("H14 lockIfHoldDue: hold past idle locks; not hold answers false", async () => {
  const read = (t: string) => (t === TOKEN ? mockRow : null);
  await heartbeat();
  at(31 * MIN);
  expect(await lockIfHoldDue(mockStored!, read)).toBe(true);
  expect(isWindowLocked()).toBe(true);
  setWindowLocked(false);
  cloudOn = false;
  expect(await lockIfHoldDue(mockStored!, read)).toBe(false);
  expect(isWindowLocked()).toBe(false);
});

describe("H15 a busy operation waiting on a save sheet", () => {
  it("hold: does not hold off the lock", async () => {
    await heartbeat();
    const token = sessionSecurityService.beginBusy("privacy:export-data");
    sessionSecurityService.setBusyWaitingOnDialog(token, true);
    at(31 * MIN);
    expect(await tick()).toBe("locked");
    sessionSecurityService.endBusy(token);
  });
  it("hold: a running (not waiting) operation still holds off the lock", async () => {
    await heartbeat();
    const token = sessionSecurityService.beginBusy("sync:start");
    at(31 * MIN);
    expect(await tick()).toBe("active");
    sessionSecurityService.endBusy(token);
  });
  it("not hold: the waiting token still holds off today's sign-out", async () => {
    cloudOn = false;
    await heartbeat();
    const token = sessionSecurityService.beginBusy("privacy:export-data");
    sessionSecurityService.setBusyWaitingOnDialog(token, true);
    at(31 * MIN);
    expect(await tick()).toBe("active");
    expect(mockSignOut).not.toHaveBeenCalled();
    sessionSecurityService.endBusy(token);
  });
});

it("H16 C-IDLE-BG the real scheduler ticking every minute is not activity: locked at 31 min", async () => {
  const h = schedulerWorld();
  await h.scheduler.start();
  await h.onSettings(1);
  await heartbeat();
  for (let m = 1; m <= 31; m++) {
    await jest.advanceTimersByTimeAsync(MIN);
  }
  expect(h.texts.run.mock.calls.length).toBeGreaterThanOrEqual(25);
  expect(await tick()).toBe("locked");
  h.scheduler.stop();
});
