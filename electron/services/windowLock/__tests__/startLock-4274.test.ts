/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): a start of a locked Keepr comes up locked.
 *
 * S1  the start rule's arms (`applyStartWindowLock`, awaited before the first
 *     window): lockedAt; the last sign-in older than 24 h, unknown or in the
 *     future; the last input older than 30 min or unknown. Fresh -> unlocked.
 * S2  no hold flag, no file, Windows: unlocked (today's start).
 * S3  the start read does not answer in time / rejects / answers late: the
 *     decision is applied when the answer comes (never dropped).
 * S4  the runtime check enforces the stored state when the in-memory state
 *     was lost: a stored `lockedAt` locks; a stored last input older than
 *     30 min locks in a process with no activity record yet.
 * S6  the start rule runs once the database is open (polled), not before.
 * S5  a hold session just signed in (no lastInputAt yet) is not locked by
 *     the runtime check, and its first hold tick stores a last-input time.
 */
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../lockEntry", () => ({ reportWindowLockEntry: jest.fn() }));

import {
  applyStartWindowLock,
  enforceHold,
  installStartLockAtDbReady,
  resetHoldTriggersForTests,
  resetStartLockForTests,
  type HoldDeps,
} from "../holdTriggers";
import { installCloudOnHereReader, resetCloudOnHereReaderForTests, type HoldSessionFields } from "../holdRules";
import { isWindowLocked, setWindowLocked } from "../lockState";
import sessionSecurityService from "../../sessionSecurityService";

const MIN = 60 * 1000;
const HOUR = 60 * MIN;
const NOW = Date.UTC(2026, 11, 8, 12, 0, 0);

function deps(peek: () => Promise<{ status: string; session?: HoldSessionFields }>, platform = "darwin") {
  const locks: string[] = [];
  const persisted: Array<Partial<HoldSessionFields>> = [];
  const d: HoldDeps & { peek: typeof peek; timeoutMs: number } = {
    platform,
    now: () => NOW,
    lock: async (reason) => {
      locks.push(reason);
      setWindowLocked(true);
    },
    persist: async (u) => {
      persisted.push(u);
    },
    peek,
    timeoutMs: 50,
  };
  return { d, locks, persisted };
}

const fresh: HoldSessionFields = { backgroundHold: true, windowAuthorizedAt: NOW - HOUR, createdAt: NOW - HOUR, lastInputAt: NOW - 2 * MIN };
const ok = (session: HoldSessionFields) => async () => ({ status: "ok", session });

beforeEach(() => {
  jest.useFakeTimers({ now: NOW });
  setWindowLocked(false);
  resetHoldTriggersForTests();
  sessionSecurityService.clearAllActivity();
  resetCloudOnHereReaderForTests();
  installCloudOnHereReader(() => true);
});
afterEach(() => {
  jest.useRealTimers();
  setWindowLocked(false);
});

describe("S1 the start rule's arms", () => {
  it.each([
    ["lockedAt set (idle)", { ...fresh, lockedAt: NOW - 3 * HOUR, lockReason: "idle" }, "idle"],
    ["lockedAt set (day)", { ...fresh, lockedAt: NOW - 3 * HOUR, lockReason: "day" }, "day"],
    ["last sign-in 24 h 1 min ago", { ...fresh, windowAuthorizedAt: NOW - 24 * HOUR - MIN }, "day"],
    ["last sign-in in the future", { ...fresh, windowAuthorizedAt: NOW + 10 * MIN }, "day"],
    ["no sign-in time at all", { ...fresh, windowAuthorizedAt: undefined, createdAt: undefined }, "day"],
    ["last input 31 min ago", { ...fresh, lastInputAt: NOW - 31 * MIN }, "idle"],
    ["no last input", { ...fresh, lastInputAt: undefined }, "idle"],
  ] as Array<[string, HoldSessionFields, string]>)("%s -> locked", async (_n, session, reason) => {
    const { d, locks } = deps(ok(session));
    expect(await applyStartWindowLock(d)).toBe(reason);
    expect(locks).toEqual([reason]);
  });
  it("fresh -> unlocked", async () => {
    const { d, locks } = deps(ok(fresh));
    expect(await applyStartWindowLock(d)).toBeNull();
    expect(locks).toEqual([]);
  });
});

describe("S2 not a hold start", () => {
  it.each([
    ["no hold flag", ok({ ...fresh, backgroundHold: undefined, lockedAt: NOW }), "darwin"],
    ["no file", async () => ({ status: "none" }), "darwin"],
    ["Windows, flag and marker stored", ok({ ...fresh, lockedAt: NOW }), "win32"],
  ] as Array<[string, () => Promise<{ status: string; session?: HoldSessionFields }>, string]>)("%s -> unlocked", async (_n, peek, platform) => {
    const { d, locks } = deps(peek, platform);
    expect(await applyStartWindowLock(d)).toBeNull();
    expect(locks).toEqual([]);
  });
});

describe("S3 a start read that does not answer in time", () => {
  const locked = { ...fresh, lockedAt: NOW - HOUR, lockReason: "idle" as const };
  it("answers after the bound: the lock is applied when it answers", async () => {
    let answer: (v: { status: string; session: HoldSessionFields }) => void = () => undefined;
    const { d, locks } = deps(() => new Promise((r) => { answer = r; }));
    const start = applyStartWindowLock(d);
    await jest.advanceTimersByTimeAsync(60);
    expect(await start).toBeNull(); // the window is not held up
    answer({ status: "ok", session: locked });
    await jest.advanceTimersByTimeAsync(0);
    expect(locks).toEqual(["idle"]);
    expect(isWindowLocked()).toBe(true);
  });
  it("rejects: nothing is decided at start (the runtime check reads the stored marker, S4)", async () => {
    const { d, locks } = deps(async () => {
      throw new Error("read failed");
    });
    expect(await applyStartWindowLock(d)).toBeNull();
    expect(locks).toEqual([]);
  });
});

describe("S4 the runtime check enforces the stored state", () => {
  const row = { created_at: new Date(NOW - HOUR).toISOString().replace("T", " ").slice(0, 19), expires_at: new Date(NOW + 23 * HOUR).toISOString() };
  it("a stored lockedAt locks, with input just recorded in memory", async () => {
    const { d, locks } = deps(ok(fresh));
    sessionSecurityService.recordActivity("t");
    const r = await enforceHold({ token: "t", userId: "u", row, session: { ...fresh, lockedAt: NOW - HOUR, lockReason: "day" }, recordActivity: true }, d);
    expect(r).toBe("locked");
    expect(locks).toEqual(["day"]);
  });
  it("a stored last input 2 h old locks in a process with no activity record", async () => {
    const { d, locks } = deps(ok(fresh));
    const r = await enforceHold({ token: "t2", userId: "u", row, session: { ...fresh, lastInputAt: NOW - 2 * HOUR }, recordActivity: false }, d);
    expect(r).toBe("locked");
    expect(locks).toEqual(["idle"]);
  });
  it("no stored flag (Keepr Cloud read as on), a stored last input 2 h old, no activity record: locked", async () => {
    const { d, locks } = deps(ok(fresh));
    const r = await enforceHold(
      { token: "t2b", userId: "u", row, session: { ...fresh, backgroundHold: undefined, lastInputAt: NOW - 2 * HOUR }, recordActivity: false },
      d,
    );
    expect(r).toBe("locked");
    expect(locks).toEqual(["idle"]);
  });
  it("a stored last input 2 min old: open", async () => {
    const { d, locks } = deps(ok(fresh));
    const r = await enforceHold({ token: "t3", userId: "u", row, session: fresh, recordActivity: false }, d);
    expect(r).toBe("active");
    expect(locks).toEqual([]);
  });
});

it("S5 just signed in (no lastInputAt): open, and the first hold tick stores one", async () => {
  const { d, locks, persisted } = deps(ok(fresh));
  const row = { created_at: new Date(NOW).toISOString().replace("T", " ").slice(0, 19), expires_at: new Date(NOW + 24 * HOUR).toISOString() };
  const r = await enforceHold(
    { token: "t4", userId: "u", row, session: { windowAuthorizedAt: NOW, createdAt: NOW }, recordActivity: false },
    d,
  );
  expect(r).toBe("active");
  expect(locks).toEqual([]);
  expect(persisted).toEqual([{ backgroundHold: true, lastInputAt: NOW }]);
});

it("S6 the start rule runs once the database is open, and only once", async () => {
  resetStartLockForTests();
  let ready = false;
  const apply = jest.fn(async () => null);
  installStartLockAtDbReady(() => ready, apply, 1000);
  installStartLockAtDbReady(() => true, apply, 1000); // installed once
  await jest.advanceTimersByTimeAsync(5000);
  expect(apply).not.toHaveBeenCalled();
  ready = true;
  await jest.advanceTimersByTimeAsync(1000);
  expect(apply).toHaveBeenCalledTimes(1);
  await jest.advanceTimersByTimeAsync(10_000);
  expect(apply).toHaveBeenCalledTimes(1);
});

describe("S7 the first check of a session in a process holds a stored hold session to the start rule", () => {
  const row = { created_at: new Date(NOW - HOUR).toISOString().replace("T", " ").slice(0, 19), expires_at: new Date(NOW + 23 * HOUR).toISOString() };
  it("stored flag, no last-input time, no activity record: locked", async () => {
    const { d, locks } = deps(ok(fresh));
    const r = await enforceHold({ token: "s7a", userId: "u", row, session: { ...fresh, lastInputAt: undefined }, recordActivity: false }, d);
    expect(r).toBe("locked");
    expect(locks).toEqual(["idle"]);
  });
  it("the same with an activity record already in this process: not the start rule (open)", async () => {
    const { d, locks } = deps(ok(fresh));
    sessionSecurityService.recordActivity("s7b");
    const r = await enforceHold({ token: "s7b", userId: "u", row, session: { ...fresh, lastInputAt: undefined }, recordActivity: false }, d);
    expect(r).toBe("active");
    expect(locks).toEqual([]);
  });
});

describe("S8 lockIfStoredHoldLocks (answers given without the local session check)", () => {
  it.each([
    ["stored lock marker", { status: "ok", session: { ...fresh, lockedAt: NOW - HOUR } }, true],
    ["stored, input 31 min old", { status: "ok", session: { ...fresh, lastInputAt: NOW - 31 * MIN } }, true],
    ["stored, fresh", { status: "ok", session: fresh }, false],
    ["no flag, marker", { status: "ok", session: { ...fresh, backgroundHold: undefined, lockedAt: NOW } }, false],
    ["unreadable", { status: "unreadable" }, false],
    ["none", { status: "none" }, false],
  ] as Array<[string, { status: string; session?: HoldSessionFields }, boolean]>)("%s -> %s", async (_n, answer, expected) => {
    const { lockIfStoredHoldLocks } = await import("../holdTriggers");
    const { d } = deps(async () => answer);
    expect(await lockIfStoredHoldLocks(d)).toBe(expected);
    expect(isWindowLocked()).toBe(expected);
  });
  it("Windows -> false", async () => {
    const { lockIfStoredHoldLocks } = await import("../holdTriggers");
    const { d } = deps(async () => ({ status: "ok", session: { ...fresh, lockedAt: NOW } }), "win32");
    expect(await lockIfStoredHoldLocks(d)).toBe(false);
  });
});
