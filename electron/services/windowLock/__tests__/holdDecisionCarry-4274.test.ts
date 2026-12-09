/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b): three items carried from the L2a review.
 *
 * D1 (SF1) a sign-in whose session is not saved yet: an unknown Keepr Cloud
 *    read uses the last definite answer for that user in this process; with
 *    none known, not hold; a last answer "off" is not hold.
 * D2 (SF2) a session service without the lock-decision read: the stored-lock
 *    decision at database open is "unknown" (never "not-locked").
 * D3 (SF3) the stored-lock decision at database open is bounded at 2 s: no
 *    answer in time is "unknown"; a lock set meanwhile stays "locked".
 */
const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../../logService", () => ({ __esModule: true, default: mockLog }));
// D2: a session service that has the normal reads but NOT peekPreviousSessionForLockDecision.
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: async () => ({ status: "none" }),
    updateSession: async () => true,
  },
}));

import {
  applyStoredWindowLockAtDatabaseOpen,
  enforceHoldWhileSignInUnsaved,
  resetHoldTriggersForTests,
  STORED_LOCK_DECISION_TIMEOUT_MS,
} from "../holdTriggers";
import { cloudOnHereFor, installCloudOnHereReader, resetCloudOnHereReaderForTests } from "../holdRules";
import { isWindowLocked, setWindowLocked } from "../lockState";
import sessionSecurityService from "../../sessionSecurityService";

const USER = "user-unsaved-4274";
const MIN = 60_000;

let readerAnswer: boolean | null = null;
let clock = 10_000_000;
const locks: string[] = [];
const unsavedDeps = () => ({
  platform: "darwin",
  now: () => clock,
  lock: async (reason: string) => {
    locks.push(reason);
    setWindowLocked(true);
  },
  persist: async () => true,
  signedInUserId: () => USER,
  waitingSince: () => clock - 5 * MIN,
});

beforeEach(() => {
  resetCloudOnHereReaderForTests();
  resetHoldTriggersForTests();
  setWindowLocked(false);
  locks.length = 0;
  readerAnswer = null;
  installCloudOnHereReader(() => readerAnswer);
});

afterEach(() => {
  jest.restoreAllMocks();
});

describe("D1 unsaved sign-in: the last definite Keepr Cloud answer", () => {
  it("answered ON earlier, unknown now: still hold -> locks at 31 min idle", async () => {
    readerAnswer = true;
    expect(cloudOnHereFor(USER)).toBe(true);
    readerAnswer = null;
    jest.spyOn(sessionSecurityService, "holdIdleExceeded").mockReturnValue(true);
    expect(await enforceHoldWhileSignInUnsaved({ recordActivity: false }, unsavedDeps())).toBe("locked");
    expect(locks).toEqual(["idle"]);
  });

  it("never answered: not hold (a non-Cloud user is not locked by a failed read)", async () => {
    readerAnswer = null;
    jest.spyOn(sessionSecurityService, "holdIdleExceeded").mockReturnValue(true);
    expect(await enforceHoldWhileSignInUnsaved({ recordActivity: false }, unsavedDeps())).toBeNull();
    expect(locks).toEqual([]);
  });

  it("answered OFF last, unknown now: not hold", async () => {
    readerAnswer = true;
    cloudOnHereFor(USER);
    readerAnswer = false;
    cloudOnHereFor(USER);
    readerAnswer = null;
    jest.spyOn(sessionSecurityService, "holdIdleExceeded").mockReturnValue(true);
    expect(await enforceHoldWhileSignInUnsaved({ recordActivity: false }, unsavedDeps())).toBeNull();
    expect(locks).toEqual([]);
  });

  it("an answer for ANOTHER user does not count", async () => {
    readerAnswer = true;
    cloudOnHereFor("someone-else");
    readerAnswer = null;
    jest.spyOn(sessionSecurityService, "holdIdleExceeded").mockReturnValue(true);
    expect(await enforceHoldWhileSignInUnsaved({ recordActivity: false }, unsavedDeps())).toBeNull();
  });
});

describe("D2 a session service without the lock-decision read", () => {
  it("the decision is 'unknown', not 'not-locked' (the caller drops a pending sign-in and locks)", async () => {
    const realPlatform = process.platform;
    Object.defineProperty(process, "platform", { value: "darwin", configurable: true });
    try {
      expect(await applyStoredWindowLockAtDatabaseOpen()).toBe("unknown");
    } finally {
      Object.defineProperty(process, "platform", { value: realPlatform, configurable: true });
    }
  });
});

describe("D3 the stored-lock decision at database open is bounded", () => {
  const base = { platform: "darwin", now: () => clock, persist: async () => true };

  it("no answer within 2 s: 'unknown'", async () => {
    jest.useFakeTimers();
    try {
      let answer: string | null = null;
      void applyStoredWindowLockAtDatabaseOpen({
        ...base,
        lock: async () => undefined,
        peekPrevious: () => new Promise(() => undefined),
      }).then((a) => {
        answer = a;
      });
      await jest.advanceTimersByTimeAsync(STORED_LOCK_DECISION_TIMEOUT_MS - 1);
      expect(answer).toBeNull();
      await jest.advanceTimersByTimeAsync(2);
      expect(answer).toBe("unknown");
      expect(isWindowLocked()).toBe(false);
    } finally {
      jest.useRealTimers();
    }
  });

  it("the lock was set but its marker write never answers: 'locked' at the bound", async () => {
    jest.useFakeTimers();
    try {
      let answer: string | null = null;
      void applyStoredWindowLockAtDatabaseOpen({
        ...base,
        lock: () => {
          setWindowLocked(true);
          return new Promise(() => undefined);
        },
        peekPrevious: async () => ({ status: "ok", session: { backgroundHold: true, lockedAt: 1, lockReason: "idle" } }),
      }).then((a) => {
        answer = a;
      });
      await jest.advanceTimersByTimeAsync(STORED_LOCK_DECISION_TIMEOUT_MS + 1);
      expect(answer).toBe("locked");
    } finally {
      jest.useRealTimers();
    }
  });

  it("an answer in time is unchanged ('not-locked' for a session without the flag)", async () => {
    expect(
      await applyStoredWindowLockAtDatabaseOpen({
        ...base,
        lock: async () => undefined,
        peekPrevious: async () => ({ status: "ok", session: {} }),
      }),
    ).toBe("not-locked");
  });
});
