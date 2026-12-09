/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b): the background hold on the REAL CloudSyncService (real
 * schema, real runner, fake server).
 *
 * E1 locked and restored by main (no window request validated the session):
 *    a pass uploads, exactly as unlocked. Without main's restore: zero calls.
 * E2 every finished pass reports the server's reason class: a licence reason
 *    and a new notice are told apart (both are "paused").
 *    A licence reason alone does NOT end the hold (owner's decision): E2, E6-E9.
 * E3 turned off for the account elsewhere: the pass turns it off here, the
 *    row reads off, and the hold ends with the full sign-out.
 * E4 a running upload stops before its next call (stopPassNow + the identity
 *    suspended): the call in flight finishes, nothing after it is sent.
 *    E4b: the pass stop alone (without the identity suspend) also stops it.
 * E5 stopPassNow is bounded: a call that never answers does not hold it.
 */
import { DRIVER } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertDeal, PROJECT, USER_A } from "./helpers/fixtures";
import { makeEngine, pass } from "./helpers/engine";
import { cloudOnHereRow, sessionUserRow } from "../../backgroundSync/backgroundSyncGate";
import {
  checkHeldSession,
  isHeldByMain,
  onHoldPassFinished,
  resetBackgroundHoldForTests,
  type BackgroundHoldDeps,
  type HeldSession,
} from "../../windowLock/backgroundHold";
import { isWindowLocked, setWindowLocked } from "../../windowLock/lockState";
import type { PassFinishedEvent } from "../cloudSyncService";
import type { TestDb } from "./helpers/sqlite";

jest.mock("../../logService", () => ({ __esModule: true, default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() } }));

const TOKEN = "tok-1"; // the engine helper's session token

function holdDeps(db: TestDb, stored: { value: HeldSession | null }, calls: string[]): BackgroundHoldDeps {
  return {
    platform: "darwin",
    now: () => 1_000,
    peek: async () => (stored.value ? { status: "ok", session: stored.value } : { status: "none" }),
    update: async (u, o) => {
      if (!stored.value || !o.proceed(stored.value)) return false;
      stored.value = { ...stored.value, ...u };
      return true;
    },
    clearSession: async () => {
      stored.value = null;
    },
    cloudOnHere: (u) => cloudOnHereRow(PROJECT, sessionUserRow(db, PROJECT, u)),
    isLocked: () => isWindowLocked(),
    signInCallbacksInFlight: () => 0,
    cloudUserId: () => null,
    setCloudSession: async () => ({ userId: USER_A, error: null }),
    getUser: async () => ({ userId: USER_A, error: null }),
    refresh: async () => ({ ok: true, error: null }),
    cloudSignOutLocal: async () => {
      calls.push("cloudSignOutLocal");
    },
    signOutLocal: async () => {
      calls.push("signOutLocal");
      stored.value = null;
    },
    endLock: async () => {
      calls.push("endLock");
      setWindowLocked(false);
      return true;
    },
    notifySignedOut: () => undefined,
    background: () => null,
  };
}

const heldStored = (): HeldSession => ({
  user: { id: USER_A },
  sessionToken: TOKEN,
  supabaseTokens: { access_token: "a", refresh_token: "r" },
  backgroundHold: true,
});

beforeEach(() => {
  resetBackgroundHoldForTests();
  setWindowLocked(false);
});
afterEach(() => setWindowLocked(false));

describe(`Keepr Cloud and the background hold [${DRIVER}]`, () => {
  it("E1 locked, restored by main: a pass uploads; without the restore: zero calls", async () => {
    const db = freshDb();
    enableUser(db);
    insertDeal(db, dealId());
    const held = makeEngine(db, { isHeldByMain: (t, u) => isHeldByMain(t, u, "darwin") });
    held.session.lastActivity = null; // no window request in this process
    setWindowLocked(true);
    const stored = { value: heldStored() as HeldSession | null };
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, holdDeps(db, stored, []))).toBe("restored");
    held.service.refreshSchedule();
    await held.service.runner!.whenIdle();
    expect(held.service.runner!.lastSummary?.outcome).toBe("done");
    expect(held.server.callsTo("cloud_upsert_deal")).toHaveLength(1);

    const db2 = freshDb();
    enableUser(db2);
    insertDeal(db2, dealId());
    const plain = makeEngine(db2);
    plain.session.lastActivity = null;
    plain.service.refreshSchedule();
    await plain.service.runner!.whenIdle();
    expect(plain.service.runner!.lastSummary?.outcome).toBe("signed_out");
    expect(plain.server.calls).toHaveLength(0);
  });

  it("E2 the reason class of each finished pass: licence and a new notice are told apart", async () => {
    const db = freshDb();
    enableUser(db);
    const e = makeEngine(db);
    const seen: PassFinishedEvent[] = [];
    e.service.onPassFinished((x) => seen.push(x));
    e.service.refreshSchedule();
    await e.service.runner!.whenIdle();
    e.server.licensed = false;
    await e.service.kick();
    e.server.licensed = true;
    e.server.currentNoticeVersion = 2;
    await e.service.kick();
    expect(seen.slice(-2)).toEqual([
      { outcome: "paused", reasonClass: "licence" },
      { outcome: "paused", reasonClass: "notice_outdated" },
    ]);
    const stored = { value: heldStored() as HeldSession | null };
    setWindowLocked(true);
    const calls: string[] = [];
    expect(await onHoldPassFinished(seen[seen.length - 1], holdDeps(db, stored, calls))).toBeNull();
    // A licence reason alone ends nothing.
    expect(await onHoldPassFinished(seen[seen.length - 2], holdDeps(db, stored, calls))).toBeNull();
    expect(calls).toEqual([]);
    expect(stored.value).toEqual(heldStored());
  });

  /** Locked, restored by main, then the licence ends: the pass event the hold sees. */
  async function lockedThenLicenceEnds() {
    const db = freshDb();
    enableUser(db);
    insertDeal(db, dealId());
    const e = makeEngine(db, { isHeldByMain: (t, u) => isHeldByMain(t, u, "darwin") });
    e.session.lastActivity = null;
    setWindowLocked(true);
    const stored = { value: heldStored() as HeldSession | null };
    const calls: string[] = [];
    const deps = holdDeps(db, stored, calls);
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("restored");
    const seen: PassFinishedEvent[] = [];
    e.service.onPassFinished((x) => seen.push(x));
    e.server.licensed = false;
    e.service.refreshSchedule();
    await e.service.runner!.whenIdle();
    return { db, e, stored, calls, deps, seen };
  }

  it("E6 locked, the licence ends: the hold stays (locked, file intact, no sign-out, no end marker), nothing is uploaded", async () => {
    const { e, stored, calls, deps, seen } = await lockedThenLicenceEnds();
    expect(seen[seen.length - 1]).toEqual({ outcome: "paused", reasonClass: "licence" });
    expect(await onHoldPassFinished(seen[seen.length - 1], deps)).toBeNull();
    expect(isWindowLocked()).toBe(true);
    expect(stored.value).toEqual(heldStored());
    expect(stored.value?.holdEndedAt).toBeUndefined();
    expect(calls).toEqual([]);
    expect(isHeldByMain(TOKEN, USER_A, "darwin")).toBe(true);
    expect(e.server.callsTo("cloud_upsert_deal")).toHaveLength(0);
    // The minute check agrees.
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: false }, deps)).not.toMatch(/ended|released/);
    expect(calls).toEqual([]);
    expect(stored.value).toEqual(heldStored());
  });

  it("E7 the licence returns: the next pass uploads again, with no sign-in", async () => {
    const { e, stored, seen } = await lockedThenLicenceEnds();
    e.server.licensed = true;
    await e.service.kick();
    await e.service.runner!.whenIdle();
    expect(seen[seen.length - 1].outcome).toBe("done");
    expect(e.server.callsTo("cloud_upsert_deal")).toHaveLength(1);
    expect(stored.value).toEqual(heldStored());
    expect(isWindowLocked()).toBe(true);
  });

  it("E8 a licence reason together with Keepr Cloud turned off here: the end still happens", async () => {
    const { db, stored, calls, deps, seen } = await lockedThenLicenceEnds();
    expect(await onHoldPassFinished(seen[seen.length - 1], deps)).toBeNull();
    db.prepare("UPDATE cloud_sync_settings SET enabled = 0 WHERE project_ref = ? AND user_id = ?").run(PROJECT, USER_A);
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("ended");
    expect(calls).toEqual(["cloudSignOutLocal", "signOutLocal", "endLock"]);
    expect(stored.value).toBeNull();
  });

  it("E9 a licence reason together with a refused credential: the end still happens", async () => {
    const { stored, calls, deps, seen } = await lockedThenLicenceEnds();
    expect(await onHoldPassFinished(seen[seen.length - 1], deps)).toBeNull();
    let cloudUser: string | null = USER_A;
    deps.cloudUserId = () => cloudUser;
    const signOut = deps.cloudSignOutLocal;
    deps.cloudSignOutLocal = async () => {
      await signOut();
      cloudUser = null;
    };
    deps.getUser = async () => ({ userId: null, error: { name: "AuthApiError", status: 401, message: "refused" } });
    deps.refresh = async () => ({ ok: false, error: { name: "AuthApiError", status: 400, message: "Invalid Refresh Token" } });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("ended");
    expect(calls).toEqual(["cloudSignOutLocal", "signOutLocal", "endLock"]);
    expect(stored.value).toBeNull();
  });

  it("E10 every other end cause still arrives with its pass outcome while a licence reason is in the state", async () => {
    const { deps, stored, calls } = await lockedThenLicenceEnds();
    // The pass event for another computer / another account is independent of the reason class.
    expect(await onHoldPassFinished({ outcome: "other_computer", reasonClass: "licence" }, deps)).toBe("ended");
    expect(calls).toEqual(["cloudSignOutLocal", "signOutLocal", "endLock"]);
    expect(stored.value).toBeNull();
  });

  it("E3 turned off for the account elsewhere: off here, the row reads off, the locked hold ends", async () => {
    const db = freshDb();
    enableUser(db);
    const e = makeEngine(db);
    const seen: PassFinishedEvent[] = [];
    e.service.onPassFinished((x) => seen.push(x));
    e.server.enabled = false;
    e.service.refreshSchedule();
    await e.service.runner!.whenIdle();
    expect(seen[seen.length - 1]).toEqual({ outcome: "not_enabled", reasonClass: "not_enabled" });
    expect(cloudOnHereRow(PROJECT, sessionUserRow(db, PROJECT, USER_A))).toBe(false);
    setWindowLocked(true);
    const calls: string[] = [];
    const stored = { value: heldStored() as HeldSession | null };
    expect(await onHoldPassFinished(seen[seen.length - 1], holdDeps(db, stored, calls))).toBe("ended");
    expect(calls).toEqual(["cloudSignOutLocal", "signOutLocal", "endLock"]);
    expect(stored.value).toBeNull();
  });

  it("E4 a running upload stops before its next call; the call in flight finishes", async () => {
    const db = freshDb();
    enableUser(db);
    insertDeal(db, dealId());
    insertDeal(db, dealId());
    const e = makeEngine(db);
    let release: () => void = () => undefined;
    let blocked = false;
    e.server.override = (fn, args) => {
      if (fn !== "cloud_upsert_deal" || blocked) return undefined;
      blocked = true;
      const answer = e.server.respond(fn, args);
      return new Promise((resolve) => {
        release = () => resolve({ data: answer, error: null, status: 200 });
      }) as never;
    };
    const running = pass(e);
    for (let i = 0; i < 50 && !blocked; i++) await new Promise((r) => setTimeout(r, 0));
    expect(blocked).toBe(true);
    // The hold's stop: no user for the background, then the pass stops before its next call.
    e.identity.invalidate();
    const stopped = e.service.stopPassNow(5_000);
    release();
    await stopped;
    const summary = await running;
    expect(summary.outcome).toBe("stopped");
    expect(e.server.callsTo("cloud_upsert_deal")).toHaveLength(1);
  });

  it("E4b stopPassNow alone (identity not suspended) also stops the pass before its next call", async () => {
    const db = freshDb();
    enableUser(db);
    insertDeal(db, dealId());
    insertDeal(db, dealId());
    const e = makeEngine(db);
    let release: () => void = () => undefined;
    let blocked = false;
    e.server.override = (fn, args) => {
      if (fn !== "cloud_upsert_deal" || blocked) return undefined;
      blocked = true;
      const answer = e.server.respond(fn, args);
      return new Promise((resolve) => {
        release = () => resolve({ data: answer, error: null, status: 200 });
      }) as never;
    };
    const running = pass(e);
    for (let i = 0; i < 50 && !blocked; i++) await new Promise((r) => setTimeout(r, 0));
    expect(blocked).toBe(true);
    const stopped = e.service.stopPassNow(5_000);
    release();
    await stopped;
    expect((await running).outcome).toBe("stopped");
    expect(e.server.callsTo("cloud_upsert_deal")).toHaveLength(1);
  });

  it("E5 stopPassNow is bounded", async () => {
    const db = freshDb();
    enableUser(db);
    insertDeal(db, dealId());
    const e = makeEngine(db);
    let blocked = false;
    e.server.override = (fn) => {
      if (fn !== "cloud_upsert_deal") return undefined;
      blocked = true;
      return new Promise(() => undefined) as never;
    };
    void pass(e);
    for (let i = 0; i < 50 && !blocked; i++) await new Promise((r) => setTimeout(r, 0));
    expect(blocked).toBe(true);
    const t0 = Date.now();
    await e.service.stopPassNow(50);
    expect(Date.now() - t0).toBeLessThan(2_000);
  });
});
