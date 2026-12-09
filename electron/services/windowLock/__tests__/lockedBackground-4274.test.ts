/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b): background work while the window is locked, on the REAL
 * background scheduler, the REAL background identity (cloudSync/session.ts),
 * the REAL lock (lockWindow / lockState) and the REAL sessionSecurityService.
 * The stored session, the cloud session and the check/upload work are fakes.
 *
 * A fresh process after a locked restart: no window request has validated the
 * session (getLastActivity is null) and main holds no cloud session.
 *
 * B1 locked, restored by main: the scheduler runs its checks every minute and
 *    the upload pass sees the user, exactly as unlocked; the gate is "running".
 * B2 without main's restore (today's identity rule): nothing runs (the gate
 *    reads signed_out) — the feature would be absent.
 * B3 ten minutes of background checks record no activity and never unlock.
 * B4 the gate decisions are the same as unlocked: Keepr Cloud off here, timing
 *    Off, another user in the cloud session -> not running, locked or not.
 * B5 the hold ends (another computer active): checks stop, the upload pass
 *    sees nobody, the window ends at the sign-in screen.
 */
const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../../logService", () => ({ __esModule: true, default: mockLog }));
jest.mock("../../sessionService", () => ({ __esModule: true, default: {} }));
jest.mock("../lockEntry", () => ({ reportWindowLockEntry: jest.fn() }));
jest.mock("../../supabaseService", () => ({ __esModule: true, default: {} }));

import { BackgroundSyncScheduler } from "../../backgroundSync/backgroundSyncScheduler";
import { ImportLock } from "../../backgroundSync/importLock";
import { SessionIdentity } from "../../cloudSync/session";
import sessionSecurityService from "../../sessionSecurityService";
import { isWindowLocked, setWindowLocked } from "../lockState";
import { lockWindow } from "../lockWindow";
import {
  checkHeldSession,
  endHold,
  isHeldByMain,
  resetBackgroundHoldForTests,
  type BackgroundHoldDeps,
  type HeldSession,
} from "../backgroundHold";

const USER = "user-locked-bg-4274";
const TOKEN = "token-locked-bg-4274";
const MIN = 60_000;

function harness(opts: { heldRule: boolean }) {
  const state = {
    stored: { user: { id: USER }, sessionToken: TOKEN, supabaseTokens: { access_token: "a", refresh_token: "r" }, backgroundHold: true } as HeldSession | null,
    cloudUser: null as string | null,
    row: { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" } as { enabled: number; local_confirmed_at: string | null } | null,
    uploadsSeen: [] as Array<string | null>,
    signedOutToScreen: false,
  };
  const listeners = new Set<(c: { kind: "saved" | "cleared"; userId: string | null }) => void>();
  const identity = new SessionIdentity({
    loadSession: async () => (state.stored ? { user: state.stored.user, sessionToken: state.stored.sessionToken } : null),
    getLastActivity: (t) => sessionSecurityService.getLastActivity(t),
    ...(opts.heldRule ? { isHeldByMain: (t: string, u: string) => isHeldByMain(t, u, "darwin") } : {}),
    onSessionChanged: (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
  });
  const texts = {
    run: jest.fn(async () => ({
      available: true,
      skipped: null,
      stored: 0,
      storedRows: { messageIds: [], emailIds: [] },
      ranFullWalk: false,
      cancelled: false,
      batchFilled: false,
      heldEscalation: false,
    })),
  };
  const email = { run: jest.fn(async () => ({ available: true, skipped: null, stored: 0, storedRows: { messageIds: [], emailIds: [] }, full: false })) };
  const linkResult = { pairsSelected: 0, pairsProcessed: 0, pairsNotReached: 0, pairsAborted: 0, aborted: false, emailsLinked: 0, messagesLinked: 0, alreadyLinked: 0, errors: 0, durationMs: 1 };
  const fullResult = { pairsProcessed: 0, totalEmailsLinked: 0, totalMessagesLinked: 0, totalAlreadyLinked: 0, totalErrors: 0, durationMs: 1, aborted: false, pairsNotReached: 0, pairsAborted: 0, failed: false };
  // The upload pass's own first check (runner.passOnce): the same identity and the cloud session's user.
  const upload = {
    kick: jest.fn(async () => {
      const s = await identity.current();
      state.uploadsSeen.push(s && state.cloudUser === s.userId ? s.userId : null);
      return null;
    }),
    setPassIntervalMs: jest.fn(),
  };
  const scheduler = new BackgroundSyncScheduler({
    platform: "darwin",
    dbReady: () => true,
    projectRef: "test-project.supabase.co",
    currentSession: () => identity.current(),
    getAuthUserId: () => state.cloudUser,
    readRow: () => state.row,
    readSettingsCopy: async () => null,
    texts,
    email,
    linker: { scoped: jest.fn(async () => linkResult), full: jest.fn(async () => fullResult) },
    upload,
    lock: new ImportLock({ setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout) }),
    isQuitting: () => false,
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    now: () => Date.now(),
  });
  const deps: BackgroundHoldDeps = {
    platform: "darwin",
    now: () => Date.now(),
    peek: async () => (state.stored ? { status: "ok", session: state.stored } : { status: "none" }),
    update: async (u, o) => {
      if (!state.stored || !o.proceed(state.stored)) return false;
      state.stored = { ...state.stored, ...u };
      return true;
    },
    clearSession: async () => {
      state.stored = null;
      listeners.forEach((l) => l({ kind: "cleared", userId: null }));
    },
    cloudOnHere: () => state.row !== null && state.row.enabled === 1,
    isLocked: () => isWindowLocked(),
    signInCallbacksInFlight: () => 0,
    cloudUserId: () => state.cloudUser,
    setCloudSession: async () => {
      state.cloudUser = USER;
      return { userId: USER, error: null };
    },
    getUser: async () => ({ userId: USER, error: null }),
    refresh: async () => ({ ok: true, error: null }),
    cloudSignOutLocal: async () => {
      state.cloudUser = null;
    },
    signOutLocal: async () => {
      state.stored = null;
      listeners.forEach((l) => l({ kind: "cleared", userId: null }));
    },
    endLock: async () => {
      if (state.stored) return false;
      setWindowLocked(false);
      state.signedOutToScreen = true;
      return true;
    },
    notifySignedOut: () => undefined,
    background: () => ({
      // The cloud engine's control (cloudSyncHandlers installWindowLockBackgroundHold).
      stop: async () => {
        identity.invalidate();
        await scheduler.onSessionChanged();
      },
      resume: (userId) => {
        void scheduler.onSessionChanged({ kind: "saved", userId });
      },
    }),
  };
  const settle = async () => {
    for (let i = 0; i < 6; i++) await jest.advanceTimersByTimeAsync(0);
  };
  const lock = () =>
    lockWindow("idle", {
      mainWindow: () => null,
      allWindows: () => [],
      cancelInteractiveWaits: () => undefined,
      persistMarker: async () => true,
      now: () => Date.now(),
    });
  const settings = async (checkMinutes: number) => {
    await scheduler.handOffSettings({ userId: USER, bag: { backgroundSync: { checkMinutes, uploadMinutes: 1 } }, source: "cloud" });
    await settle();
  };
  return { state, identity, scheduler, texts, upload, deps, settle, lock, settings };
}

beforeEach(() => {
  jest.useFakeTimers();
  resetBackgroundHoldForTests();
  setWindowLocked(false);
});
afterEach(() => {
  jest.useRealTimers();
  setWindowLocked(false);
});

/** A locked restart: the start rule locked, then main's restore at database-ready. */
async function lockedRestart(h: ReturnType<typeof harness>) {
  await h.scheduler.start();
  await h.lock();
  expect(isWindowLocked()).toBe(true);
  expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, h.deps)).toBe("restored");
  await h.settle();
  await h.settings(1);
}

it("B1+B3 locked: checks every minute, uploads see the user, no activity recorded, never unlocked", async () => {
  const h = harness({ heldRule: true });
  await lockedRestart(h);
  expect(h.scheduler.getGate()).toEqual({ sOn: true, sRun: true, reason: "running" });
  for (let m = 1; m <= 10; m++) {
    await jest.advanceTimersByTimeAsync(MIN);
    await h.upload.kick();
    expect(isWindowLocked()).toBe(true);
  }
  expect(h.texts.run.mock.calls.length).toBeGreaterThanOrEqual(10);
  expect(h.state.uploadsSeen.length).toBe(10);
  expect(h.state.uploadsSeen.every((u) => u === USER)).toBe(true);
  expect(sessionSecurityService.getLastActivity(TOKEN)).toBeNull();
  h.scheduler.stop();
});

it("B2 without main's restore rule: nothing runs while locked (signed_out)", async () => {
  const h = harness({ heldRule: false });
  await lockedRestart(h);
  expect(h.scheduler.getGate().reason).toBe("signed_out");
  await jest.advanceTimersByTimeAsync(5 * MIN);
  await h.upload.kick();
  expect(h.texts.run).not.toHaveBeenCalled();
  expect(h.state.uploadsSeen).toEqual([null]);
  h.scheduler.stop();
});

it("B4 the same gate decisions as unlocked: Keepr Cloud off here, timing Off, another user in the cloud session", async () => {
  const h = harness({ heldRule: true });
  await lockedRestart(h);
  expect(h.scheduler.getGate().sRun).toBe(true);
  await h.settings(0);
  expect(h.scheduler.getGate().reason).toBe("check_off");
  await h.settings(1);
  h.state.cloudUser = "someone-else";
  await h.scheduler.onSessionChanged({ kind: "saved", userId: USER });
  await h.settle();
  expect(h.scheduler.getGate().reason).toBe("signed_out");
  h.state.cloudUser = USER;
  h.state.row = { enabled: 0, local_confirmed_at: null };
  await h.scheduler.onSessionChanged({ kind: "saved", userId: USER });
  await h.settle();
  expect(h.scheduler.getGate().reason).toBe("cloud_off_here");
  h.scheduler.stop();
});

it("B5 the hold ends (another computer active): checks stop, uploads see nobody, sign-in screen", async () => {
  const h = harness({ heldRule: true });
  await lockedRestart(h);
  await jest.advanceTimersByTimeAsync(2 * MIN);
  const before = h.texts.run.mock.calls.length;
  expect(before).toBeGreaterThan(0);
  expect(await endHold("other_computer", h.deps)).toBe("ended");
  await h.settle();
  expect(h.scheduler.getGate().reason).toBe("signed_out");
  await jest.advanceTimersByTimeAsync(5 * MIN);
  await h.upload.kick();
  expect(h.texts.run.mock.calls.length).toBe(before);
  expect(h.state.uploadsSeen[h.state.uploadsSeen.length - 1]).toBeNull();
  expect(h.state.cloudUser).toBeNull();
  expect(isWindowLocked()).toBe(false);
  expect(h.state.signedOutToScreen).toBe(true);
  h.scheduler.stop();
});
