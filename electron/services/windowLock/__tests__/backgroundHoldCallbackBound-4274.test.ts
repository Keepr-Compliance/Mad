/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b fix-up): the hold's end is deferred while a sign-in
 * callback runs — for at most 2 minutes per callback.
 *
 * Real modules: `signInCallbackLock` (the callback counter, through
 * `defaultBackgroundHoldDeps().signInCallbacksInFlight`), `backgroundHold`
 * (the end and the minute check) and `refuseLockedSignIn` (what a late
 * callback decides). Everything the end touches (session file, cloud client,
 * lock) is a recording double, with fake timers for the clock.
 *
 * C1 a callback that never finishes: the end is deferred up to 2 minutes, then
 *    runs in full order (marker, background stopped, cloud sign-out, local
 *    sign-out, lock cleared). The boundary is swept at 119999 / 120000 / 120001 ms.
 * C2 a callback that finishes inside 2 minutes defers, and the end runs right after it.
 * C3 the same through the minute check (checkHeldSession).
 * C4 a callback that finishes after the forced end: a locked-start callback is
 *    refused (no stored account) and counts out; an unlocked-start callback is
 *    a fresh sign-in through the normal path (nothing refuses it).
 */
const mockPeek = jest.fn();
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: { peekSession: (...a: unknown[]) => mockPeek(...a), clearSession: jest.fn() },
}));
// The SDK boundary: it ACCEPTS any session it is given (the worst case for a late restore).
const sdk = { user: null as string | null, calls: [] as string[] };
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: {
    getAuthSession: jest.fn(async () => null),
    getAuthUserId: () => sdk.user,
    getClient: () => ({
      auth: {
        setSession: async (t: { access_token: string }) => {
          sdk.calls.push(`setSession:${t.access_token}`);
          sdk.user = "user-held-4274";
          return { data: { user: { id: sdk.user } }, error: null };
        },
        signOut: async (o: { scope: string }) => {
          sdk.calls.push(`signOut:${o.scope}`);
          sdk.user = null;
          return { error: null };
        },
      },
    }),
  },
}));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../../../windowRegistry", () => ({ getMainWindow: () => null }));
jest.mock("../../../handlers/sessionSignOut", () => ({ signOutLocalSession: jest.fn() }));

import {
  checkHeldSession,
  defaultBackgroundHoldDeps,
  endHold,
  HOLD_SIGN_IN_CALLBACK_MAX_AGE_MS,
  resetBackgroundHoldForTests,
  type BackgroundHoldDeps,
  type HeldSession,
} from "../backgroundHold";
import { beginSignInCallback, refuseLockedSignIn, signInCallbacksInFlight } from "../signInCallbackLock";
import { restoreLockedSdkSession } from "../unlockSignIn";
import { setWindowLocked } from "../lockState";

const USER = "user-held-4274";
const TOKEN = "token-held-4274";
const TWO_MINUTES = 120_000;

interface World {
  stored: HeldSession | null;
  locked: boolean;
  cloudUser: string | null;
  calls: string[];
}

/** Real callback counter (from the default deps); everything else records. */
function world(): { w: World; deps: BackgroundHoldDeps } {
  const w: World = {
    stored: { user: { id: USER }, sessionToken: TOKEN, supabaseTokens: { access_token: "a", refresh_token: "r" }, backgroundHold: true },
    locked: true,
    cloudUser: USER,
    calls: [],
  };
  const real = defaultBackgroundHoldDeps();
  const deps: BackgroundHoldDeps = {
    ...real,
    platform: "darwin",
    now: () => Date.now(),
    peek: async () => (w.stored ? { status: "ok", session: w.stored } : { status: "none" }),
    update: async (u, opts) => {
      w.calls.push(`update:${Object.keys(u).join(",")}`);
      if (!w.stored || !opts.proceed(w.stored)) return false;
      w.stored = { ...w.stored, ...u };
      return true;
    },
    clearSession: async () => {
      w.calls.push("clearSession");
      w.stored = null;
    },
    cloudOnHere: () => false, // the end cause: Keepr Cloud reads off on this computer
    isLocked: () => w.locked,
    cloudUserId: () => w.cloudUser,
    setCloudSession: async () => ({ userId: USER, error: null }),
    getUser: async () => ({ userId: USER, error: null }),
    refresh: async () => ({ ok: true, error: null }),
    cloudSignOutLocal: async () => {
      w.calls.push("cloudSignOutLocal");
      w.cloudUser = null;
    },
    signOutLocal: async ({ token, userId }) => {
      w.calls.push(`signOutLocal:${token}:${userId}`);
      w.stored = null;
    },
    endLock: async () => {
      w.calls.push("endLock");
      if (w.stored) return false;
      w.locked = false;
      return true;
    },
    notifySignedOut: () => w.calls.push("notifySignedOut"),
    background: () => ({
      stop: async () => {
        w.calls.push("background.stop");
      },
      resume: () => undefined,
    }),
  };
  // The counter must be the real one: the bound lives behind it.
  expect(deps.signInCallbacksInFlight).toBe(real.signInCallbacksInFlight);
  return { w, deps };
}

const FULL_ORDER = ["update:holdEndedAt", "background.stop", "cloudSignOutLocal", `signOutLocal:${TOKEN}:${USER}`, "endLock"];
const effects = (w: World) => w.calls.filter((c) => c !== "peek");

let open: Array<{ end(): void }> = [];
function startCallback() {
  const cb = beginSignInCallback();
  open.push(cb);
  return cb;
}

beforeEach(() => {
  jest.useFakeTimers();
  jest.setSystemTime(new Date("2026-12-09T00:00:00Z"));
  resetBackgroundHoldForTests();
  setWindowLocked(false);
  mockPeek.mockReset();
  open = [];
  sdk.user = null;
  sdk.calls = [];
});
afterEach(() => {
  for (const cb of open) cb.end();
  setWindowLocked(false);
  jest.useRealTimers();
});

it("the bound is 2 minutes", () => {
  expect(HOLD_SIGN_IN_CALLBACK_MAX_AGE_MS).toBe(TWO_MINUTES);
});

describe("C1 a callback that never finishes", () => {
  it("defers the end until the callback is older than 2 minutes, then runs the full order (boundary swept)", async () => {
    const { w, deps } = world();
    startCallback();
    expect(await endHold("cloud_off", deps)).toBe("deferred");
    expect(effects(w)).toEqual([]);

    jest.setSystemTime(Date.now() + TWO_MINUTES - 1); // 119999 ms old
    expect(await endHold("cloud_off", deps)).toBe("deferred");
    expect(effects(w)).toEqual([]);

    jest.setSystemTime(Date.now() + 1); // 120000 ms old: still not older than 2 minutes
    expect(await endHold("cloud_off", deps)).toBe("deferred");
    expect(effects(w)).toEqual([]);

    jest.setSystemTime(Date.now() + 1); // 120001 ms old
    expect(await endHold("cloud_off", deps)).toBe("ended");
    expect(effects(w)).toEqual(FULL_ORDER);
    expect(w.stored).toBeNull();
    expect(w.locked).toBe(false);
  });
});

describe("C2 a callback that finishes inside 2 minutes", () => {
  it("still defers while running; the end runs right after it", async () => {
    const { w, deps } = world();
    const cb = startCallback();
    jest.setSystemTime(Date.now() + 119_000);
    expect(await endHold("cloud_off", deps)).toBe("deferred");
    expect(effects(w)).toEqual([]);
    cb.end();
    expect(signInCallbacksInFlight()).toBe(0);
    expect(await endHold("cloud_off", deps)).toBe("ended");
    expect(effects(w)).toEqual(FULL_ORDER);
  });
});

describe("C3 the minute check", () => {
  it("is deferred under a young callback and ends the held session after 2 minutes", async () => {
    const { w, deps } = world();
    startCallback();
    jest.setSystemTime(Date.now() + 60_000);
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("deferred");
    expect(effects(w)).toEqual([]);
    jest.setSystemTime(Date.now() + 60_001); // 120001 ms old
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("ended");
    expect(effects(w)).toEqual(FULL_ORDER);
  });
});

describe("C4 a callback that finishes after the forced end", () => {
  it("began locked: refused for want of a stored account, and it counts out", async () => {
    const { w, deps } = world();
    setWindowLocked(true);
    const late = startCallback() as ReturnType<typeof beginSignInCallback>;
    expect(late.locked).toBe(true);
    jest.setSystemTime(Date.now() + TWO_MINUTES + 1);
    expect(await endHold("cloud_off", deps)).toBe("ended");
    setWindowLocked(false); // what endLock does
    expect(w.stored).toBeNull();
    mockPeek.mockResolvedValue({ status: "none" }); // the real file is gone

    // The late callback's check 2 (main.ts: `signInLock.refuse({ id })`).
    expect(await late.refuse({ id: USER })).toBe("account_unknown");
    late.end();
    expect(signInCallbacksInFlight()).toBe(0);
    expect(w.stored).toBeNull(); // nothing was written back
  });

  it("began unlocked: nothing refuses it, so it is a fresh sign-in through the normal path", async () => {
    const { w, deps } = world();
    w.locked = false;
    const late = startCallback();
    expect(late.locked).toBe(false);
    jest.setSystemTime(Date.now() + TWO_MINUTES + 1);
    expect(await endHold("cloud_off", deps)).toBe("released"); // unlocked end: no sign-out
    expect(await late.refuse({ id: USER })).toBeNull();
    expect(await refuseLockedSignIn(false, { id: USER })).toBeNull();
    late.end();
    expect(signInCallbacksInFlight()).toBe(0);
  });
});

describe("C5 the late refusal's restore of the ended user's cloud session", () => {
  it("the SDK accepts the snapshot, yet no cloud session of the ended user is left in main and the hold is not held by main", async () => {
    const { w, deps } = world();
    setWindowLocked(true);
    const late = startCallback();
    jest.setSystemTime(Date.now() + TWO_MINUTES + 1);
    expect(await endHold("cloud_off", deps)).toBe("ended");
    setWindowLocked(false);
    mockPeek.mockResolvedValue({ status: "none" });
    expect(await late.refuse({ id: USER })).toBe("account_unknown");

    // main.ts: restoreLockedSdkSession(snapshot) after the refusal.
    await restoreLockedSdkSession({ accessToken: "snap-at", refreshToken: "snap-rt" });
    expect(sdk.user).toBeNull();
    expect(sdk.calls).toEqual([]); // not even set
    expect(sdk.calls.filter((c) => c.startsWith("signOut") && c !== "signOut:local")).toEqual([]);
    expect(w.stored).toBeNull();
    // Nothing for the minute check to pick up either.
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("not-held");
    late.end();
  });

  it("a hold end that lands while the restore runs: the restored session is signed out, local scope", async () => {
    mockPeek
      .mockResolvedValueOnce({ status: "ok", session: { user: { id: USER }, sessionToken: TOKEN } })
      .mockResolvedValue({ status: "none" });
    await restoreLockedSdkSession({ accessToken: "snap-at", refreshToken: "snap-rt" });
    expect(sdk.calls).toEqual(["setSession:snap-at", "signOut:local"]);
    expect(sdk.user).toBeNull();
  });

  it("an unreadable stored session is not 'gone': the snapshot is put back, no sign-out", async () => {
    mockPeek.mockResolvedValue({ status: "unreadable" });
    await restoreLockedSdkSession({ accessToken: "snap-at", refreshToken: "snap-rt" });
    expect(sdk.calls).toEqual(["setSession:snap-at"]);
  });

  it("a restore that begins while the stored session still exists is unchanged (puts the snapshot back, no sign-out)", async () => {
    mockPeek.mockResolvedValue({ status: "ok", session: { user: { id: USER }, sessionToken: TOKEN } });
    await restoreLockedSdkSession({ accessToken: "snap-at", refreshToken: "snap-rt" });
    expect(sdk.calls).toEqual(["setSession:snap-at"]);
    expect(sdk.user).toBe(USER);
  });
});
