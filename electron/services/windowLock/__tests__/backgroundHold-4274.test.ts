/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b): the background hold — restore, the minute check, the
 * credential rule, the set sites and the end. Every effect goes through
 * injected dependencies (BackgroundHoldDeps), so each step and its order is
 * observed.
 *
 * K1  the credential rule (transient vs refused), both sides.
 * K2  the server check: getUser, then one refresh before "refused".
 * K3  restore of a LOCKED hold session: the stored tokens; held by main for
 *     that token and user only; the background resumes.
 * K4  unlocked at database-ready: no restore (the window restores it); a later
 *     minute restores it.
 * K5  the restored session names another user: not held, nothing ended.
 * K6  restore refused -> full sign-out; restore transient -> nothing ended, tried again.
 * K7  the minute check: refused -> full sign-out; transient -> still held.
 * K8  no flag (a non-Cloud session), and Windows: nothing runs.
 * K9  an end that did not finish before a restart (holdEndedAt) is finished, not restored.
 * K10 Keepr Cloud row reads off -> the hold ends.
 * K11 the end while locked: order (marker, background stopped, cloud sign-out
 *     local, local sign-out, then the lock), once.
 * K12 the end while unlocked: the flag is cleared; nobody is signed out.
 * K13 a refused credential while unlocked: full sign-out, the window told.
 * K14 two causes at once: one end. A sign-in callback running: deferred.
 * K15 pass outcomes -> cause, and the row re-read for "not_enabled".
 * K16 the set site: the flag only from a row that reads on; never a last-input time.
 * K17 the default cloud sign-out is LOCAL scope and bounded.
 * K18 install: the upgrade fixture gets the flag; a cloud sign-out event
 *     brings the next check forward.
 */
const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../../logService", () => ({ __esModule: true, default: mockLog }));
jest.mock("../../sessionService", () => ({ __esModule: true, default: {} }));

const mockAuth = {
  signOut: jest.fn(async (_opts: unknown) => ({ error: null })),
};
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: { getClient: () => ({ auth: mockAuth }), getAuthUserId: () => null },
}));

import {
  checkCredentialWithServer,
  checkHeldSession,
  classifyAuthError,
  defaultBackgroundHoldDeps,
  endHold,
  holdEndForPass,
  HOLD_CLOUD_SIGN_OUT_BOUND_MS,
  HOLD_SIGNED_OUT_RECHECK_MS,
  installBackgroundHold,
  isHeldByMain,
  markBackgroundHoldIfCloudOn,
  onHoldPassFinished,
  resetBackgroundHoldForTests,
  type BackgroundHoldDeps,
  type HeldSession,
} from "../backgroundHold";

const USER = "user-held-4274";
const OTHER = "user-other-4274";
const TOKEN = "token-held-4274";
const TOKENS = { access_token: "a-4274", refresh_token: "r-4274" };

interface World {
  stored: HeldSession | null;
  unreadable: boolean;
  locked: boolean;
  row: boolean | null;
  cloudUser: string | null;
  callbacks: number;
  calls: string[];
  updates: Array<Record<string, unknown>>;
  restoreAnswer: { userId: string | null; error: unknown } | "throw";
  getUserAnswer: { userId: string | null; error: unknown };
  refreshAnswer: { ok: boolean; error: unknown };
  resumed: string[];
}

function world(over: Partial<World> = {}): { w: World; deps: BackgroundHoldDeps } {
  const w: World = {
    stored: { user: { id: USER }, sessionToken: TOKEN, supabaseTokens: TOKENS, backgroundHold: true },
    unreadable: false,
    locked: true,
    row: true,
    cloudUser: null,
    callbacks: 0,
    calls: [],
    updates: [],
    restoreAnswer: { userId: USER, error: null },
    getUserAnswer: { userId: USER, error: null },
    refreshAnswer: { ok: true, error: null },
    resumed: [],
    ...over,
  };
  const deps: BackgroundHoldDeps = {
    platform: "darwin",
    now: () => 1_000_000,
    peek: async () => {
      w.calls.push("peek");
      if (w.unreadable) return { status: "unreadable" };
      return w.stored ? { status: "ok", session: w.stored } : { status: "none" };
    },
    update: async (u, opts) => {
      w.calls.push(`update:${Object.keys(u).join(",")}`);
      if (!w.stored || !opts.proceed(w.stored)) return false;
      w.updates.push({ ...u });
      w.stored = { ...w.stored, ...u };
      return true;
    },
    clearSession: async () => {
      w.calls.push("clearSession");
      w.stored = null;
    },
    cloudOnHere: () => w.row,
    isLocked: () => w.locked,
    signInCallbacksInFlight: () => w.callbacks,
    cloudUserId: () => w.cloudUser,
    setCloudSession: async (t) => {
      w.calls.push(`setCloudSession:${t.access_token}`);
      if (w.restoreAnswer === "throw") throw new Error("network");
      if (!w.restoreAnswer.error) w.cloudUser = w.restoreAnswer.userId;
      return w.restoreAnswer;
    },
    getUser: async () => {
      w.calls.push("getUser");
      return w.getUserAnswer;
    },
    refresh: async () => {
      w.calls.push("refresh");
      return w.refreshAnswer;
    },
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
    notifySignedOut: () => {
      w.calls.push("notifySignedOut");
    },
    background: () => ({
      stop: async () => {
        w.calls.push("background.stop");
      },
      resume: (userId) => {
        w.resumed.push(userId);
      },
    }),
  };
  return { w, deps };
}

const authError = (status: number | undefined, name = "AuthApiError", message = "refused") => ({ name, status, message });

beforeEach(() => {
  resetBackgroundHoldForTests();
  jest.clearAllMocks();
});

describe("K1 the credential rule", () => {
  it.each([
    ["no error object", undefined],
    ["network: AuthRetryableFetchError", authError(0, "AuthRetryableFetchError", "fetch failed")],
    ["no status", authError(undefined)],
    ["status 0", authError(0)],
    ["500", authError(500)],
    ["503", authError(503)],
    ["408 timeout", authError(408)],
    ["429 rate limit", authError(429)],
    ["config: site url (400)", authError(400, "AuthApiError", "site url is improperly formatted")],
    ["config: unexpected_failure (400)", authError(400, "AuthApiError", "unexpected_failure")],
  ])("transient: %s", (_label, error) => {
    expect(classifyAuthError(error)).toBe("transient");
  });

  it.each([
    ["400 refresh token not found", authError(400, "AuthApiError", "Invalid Refresh Token: Refresh Token Not Found")],
    ["400 already used", authError(400, "AuthApiError", "Invalid Refresh Token: Already Used")],
    ["401", authError(401)],
    ["403 session not found", authError(403, "AuthApiError", "Session from session_id claim in JWT does not exist")],
    ["404", authError(404)],
    ["AuthSessionMissingError (400)", authError(400, "AuthSessionMissingError", "Auth session missing!")],
  ])("refused: %s", (_label, error) => {
    expect(classifyAuthError(error)).toBe("refused");
  });
});

describe("K2 the server check", () => {
  it("getUser answers the user: ok, no refresh", async () => {
    const { w, deps } = world({ cloudUser: USER });
    expect(await checkCredentialWithServer(deps)).toBe("ok");
    expect(w.calls).toEqual(["getUser"]);
  });
  it("getUser fails transiently: transient, no refresh", async () => {
    const { w, deps } = world({ getUserAnswer: { userId: null, error: authError(503) } });
    expect(await checkCredentialWithServer(deps)).toBe("transient");
    expect(w.calls).toEqual(["getUser"]);
  });
  it("getUser refused, the refresh succeeds (an expired access token): ok", async () => {
    const { deps } = world({ getUserAnswer: { userId: null, error: authError(401) }, refreshAnswer: { ok: true, error: null } });
    expect(await checkCredentialWithServer(deps)).toBe("ok");
  });
  it("getUser refused and the refresh refused: refused", async () => {
    const { deps } = world({ getUserAnswer: { userId: null, error: authError(401) }, refreshAnswer: { ok: false, error: authError(400) } });
    expect(await checkCredentialWithServer(deps)).toBe("refused");
  });
  it("getUser refused and the refresh fails on the network: transient", async () => {
    const { deps } = world({
      getUserAnswer: { userId: null, error: authError(401) },
      refreshAnswer: { ok: false, error: authError(0, "AuthRetryableFetchError") },
    });
    expect(await checkCredentialWithServer(deps)).toBe("transient");
  });
  it("a throw is transient", async () => {
    const { deps } = world();
    deps.getUser = async () => {
      throw new Error("socket hang up");
    };
    expect(await checkCredentialWithServer(deps)).toBe("transient");
  });
});

describe("K3-K6 restore", () => {
  it("K3 locked hold session, no cloud session in main: restored from the stored tokens, held by main for that token and user only", async () => {
    const { w, deps } = world();
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("restored");
    expect(w.calls).toContain(`setCloudSession:${TOKENS.access_token}`);
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(true);
    expect(isHeldByMain(TOKEN, OTHER, "darwin")).toBe(false);
    expect(isHeldByMain("another-token", USER, "darwin")).toBe(false);
    expect(isHeldByMain(TOKEN, USER, "win32")).toBe(false);
    expect(w.resumed).toEqual([USER]);
    expect(w.calls).not.toContain("signOutLocal:" + TOKEN + ":" + USER);
  });

  it("K4 unlocked at database-ready: waits for the window; a later minute restores", async () => {
    const { w, deps } = world({ locked: false });
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("waiting");
    expect(w.calls.some((c) => c.startsWith("setCloudSession"))).toBe(false);
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("restored");
  });

  it("K5 the restored session names another user: not held, nothing ended", async () => {
    const { w, deps } = world({ restoreAnswer: { userId: OTHER, error: null } });
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("other-account");
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(false);
    expect(isHeldByMain(TOKEN, OTHER, "darwin")).toBe(false);
    expect(w.resumed).toEqual([]);
    expect(w.calls.filter((c) => c.startsWith("signOutLocal"))).toEqual([]);
  });

  it("K5b the other user's cloud session is signed out locally and no background identity is left for it", async () => {
    const { w, deps } = world({ restoreAnswer: { userId: OTHER, error: null } });
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("other-account");
    expect(w.calls).toEqual(["peek", `setCloudSession:${TOKENS.access_token}`, "cloudSignOutLocal"]);
    expect(w.cloudUser).toBeNull();
    expect(w.resumed).toEqual([]);
    expect(isHeldByMain(TOKEN, OTHER, "darwin")).toBe(false);
  });

  it("K5c that sign-out is LOCAL scope (the default call), made once", async () => {
    const { deps } = world({ restoreAnswer: { userId: OTHER, error: null } });
    deps.cloudSignOutLocal = defaultBackgroundHoldDeps().cloudSignOutLocal;
    mockAuth.signOut.mockClear();
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("other-account");
    expect(mockAuth.signOut).toHaveBeenCalledTimes(1);
    expect(mockAuth.signOut).toHaveBeenCalledWith({ scope: "local" });
  });

  it("K5e an earlier restore's held-by-main mark does not outlive a mismatch", async () => {
    const { w, deps } = world();
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("restored");
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(true);
    w.cloudUser = null; // the cloud session was lost; the next restore names another user
    w.restoreAnswer = { userId: OTHER, error: null };
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("other-account");
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(false);
    expect(w.cloudUser).toBeNull();
  });

  it("K5d a sign-in callback that began during the restore keeps its own cloud session", async () => {
    const { w, deps } = world({ restoreAnswer: { userId: OTHER, error: null } });
    const restore = deps.setCloudSession;
    deps.setCloudSession = async (t) => {
      w.callbacks = 1;
      return restore(t);
    };
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("other-account");
    expect(w.calls).not.toContain("cloudSignOutLocal");
  });

  it("K5b main holds ANOTHER user's cloud session: nothing restored, nothing ended", async () => {
    const { w, deps } = world({ cloudUser: OTHER });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("other-account");
    expect(w.calls.some((c) => c.startsWith("setCloudSession") || c === "getUser")).toBe(false);
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(false);
  });

  it("K6 restore refused by the server: full sign-out to the sign-in screen", async () => {
    const { w, deps } = world({ restoreAnswer: { userId: null, error: authError(400, "AuthApiError", "Invalid Refresh Token") } });
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("ended");
    expect(w.calls).toContain(`signOutLocal:${TOKEN}:${USER}`);
    expect(w.locked).toBe(false);
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(false);
  });

  it.each([
    ["offline", { userId: null, error: authError(0, "AuthRetryableFetchError") }],
    ["server error", { userId: null, error: authError(502) }],
    ["thrown", "throw" as const],
  ])("K6b restore transient (%s): nothing ended, still locked, tried again next minute", async (_l, answer) => {
    const { w, deps } = world({ restoreAnswer: answer as World["restoreAnswer"] });
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("transient");
    expect(w.calls.filter((c) => c.startsWith("signOutLocal") || c === "cloudSignOutLocal")).toEqual([]);
    expect(w.locked).toBe(true);
    expect(w.stored).not.toBeNull();
    w.restoreAnswer = { userId: USER, error: null };
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("restored");
  });
});

describe("K7 the minute check", () => {
  it("credential refused by the server while locked: full sign-out", async () => {
    const { w, deps } = world({
      cloudUser: USER,
      getUserAnswer: { userId: null, error: authError(403, "AuthApiError", "session_not_found") },
      refreshAnswer: { ok: false, error: authError(400, "AuthSessionMissingError") },
    });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("ended");
    expect(w.calls).toContain(`signOutLocal:${TOKEN}:${USER}`);
    expect(w.locked).toBe(false);
  });

  it.each([
    ["offline", { userId: null, error: authError(0, "AuthRetryableFetchError") }],
    ["5xx", { userId: null, error: authError(500) }],
    ["429", { userId: null, error: authError(429) }],
  ])("transient (%s): still held, nobody signed out, locked", async (_l, answer) => {
    const { w, deps } = world({ cloudUser: USER, getUserAnswer: answer });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("held");
    expect(w.calls.filter((c) => c.startsWith("signOutLocal") || c === "cloudSignOutLocal" || c === "background.stop")).toEqual([]);
    expect(w.locked).toBe(true);
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(true);
  });

  it("main already holds the stored user's session (a window restored it): held by main, checked with the server", async () => {
    const { w, deps } = world({ cloudUser: USER, locked: false });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("held");
    expect(w.calls).toContain("getUser");
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(true);
  });
});

describe("K8 not a hold session: nothing runs", () => {
  it("no stored flag (Keepr Cloud never on): no restore, no server check, no write", async () => {
    const { w, deps } = world({ stored: { user: { id: USER }, sessionToken: TOKEN, supabaseTokens: TOKENS } });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("not-held");
    expect(w.calls).toEqual(["peek"]);
    expect(await endHold("other_computer", { ...deps, isLocked: () => false })).toBe("not-held");
    expect(w.calls.filter((c) => c !== "peek")).toEqual([]);
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(false);
  });

  it("Windows: every entry point returns before reading anything", async () => {
    const { w, deps } = world();
    const win = { ...deps, platform: "win32" };
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, win)).toBe("not-held");
    expect(await endHold("revoked", win)).toBe("not-held");
    expect(await markBackgroundHoldIfCloudOn(USER, win)).toBe(false);
    expect(await onHoldPassFinished({ outcome: "other_computer", reasonClass: null }, win)).toBeNull();
    expect(await installBackgroundHold(win, null)).toBeNull();
    expect(w.calls).toEqual([]);
  });
});

describe("K9-K10", () => {
  it("K9 an end that did not finish before a restart is finished, not restored", async () => {
    const { w, deps } = world({ stored: { user: { id: USER }, sessionToken: TOKEN, supabaseTokens: TOKENS, backgroundHold: true, holdEndedAt: 5 } });
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("ended");
    expect(w.calls.some((c) => c.startsWith("setCloudSession"))).toBe(false);
    expect(w.calls).toContain(`signOutLocal:${TOKEN}:${USER}`);
    expect(w.locked).toBe(false);
  });

  it("K9b an unfinished end with the window UNLOCKED is still a full sign-out", async () => {
    const { w, deps } = world({ locked: false, stored: { user: { id: USER }, sessionToken: TOKEN, supabaseTokens: TOKENS, backgroundHold: false, holdEndedAt: 5 } });
    expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps)).toBe("ended");
    expect(w.calls).toContain(`signOutLocal:${TOKEN}:${USER}`);
    expect(w.calls).toContain("notifySignedOut");
  });

  it("K10 the Keepr Cloud row reads off (turned off elsewhere) while locked: the hold ends with a full sign-out", async () => {
    const { w, deps } = world({ row: false, cloudUser: USER });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("ended");
    expect(w.calls).toContain(`signOutLocal:${TOKEN}:${USER}`);
    expect(w.calls).not.toContain("getUser");
  });

  it("K10b an unknown row read keeps the hold (no end)", async () => {
    const { w, deps } = world({ row: null, cloudUser: USER });
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("held");
    expect(w.calls.filter((c) => c.startsWith("signOutLocal"))).toEqual([]);
  });
});

describe("K11-K14 the end", () => {
  it("K11 locked: marker, background stopped, cloud sign-out (local), local sign-out, THEN the lock — once", async () => {
    const { w, deps } = world({ cloudUser: USER });
    expect(await endHold("other_computer", deps)).toBe("ended");
    const steps = w.calls.filter((c) => c !== "peek");
    expect(steps).toEqual([
      "update:holdEndedAt",
      "background.stop",
      "cloudSignOutLocal",
      `signOutLocal:${TOKEN}:${USER}`,
      "endLock",
    ]);
    expect(w.updates).toEqual([{ holdEndedAt: 1_000_000 }]);
    expect(w.locked).toBe(false);
    expect(w.stored).toBeNull();
    expect(w.cloudUser).toBeNull();
  });

  it("K11b the local sign-out throws (database closed): the stored session is removed anyway, then the lock", async () => {
    const { w, deps } = world();
    deps.signOutLocal = async () => {
      w.calls.push("signOutLocal:throws");
      throw new Error("database closed");
    };
    expect(await endHold("cloud_off", deps)).toBe("ended");
    const steps = w.calls.filter((c) => c !== "peek");
    expect(steps.slice(-2)).toEqual(["clearSession", "endLock"]);
    expect(w.locked).toBe(false);
  });

  it("K11c a cloud session set for the user while the end ran is signed out too", async () => {
    const { w, deps } = world();
    deps.signOutLocal = async () => {
      w.calls.push("signOutLocal");
      w.stored = null;
      w.cloudUser = USER; // a sign-in that lost the race set it again
    };
    await endHold("revoked", deps);
    expect(w.calls.filter((c) => c === "cloudSignOutLocal")).toHaveLength(2);
    expect(w.cloudUser).toBeNull();
  });

  it.each(["cloud_off", "other_computer", "other_account", "install_removed", "other_project", "access_ended"] as const)(
    "K12 unlocked, cause %s: the flag is cleared; nobody is signed out; the cloud session stays",
    async (cause) => {
      const { w, deps } = world({ locked: false, cloudUser: USER });
      expect(await endHold(cause, deps)).toBe("released");
      expect(w.updates).toEqual([{ backgroundHold: false }]);
      expect(w.calls.filter((c) => /signOut|background.stop|endLock|notify/.test(c))).toEqual([]);
      expect(w.cloudUser).toBe(USER);
    },
  );

  it("K13 a refused credential while unlocked: full sign-out, the window told, the lock untouched", async () => {
    const { w, deps } = world({ locked: false, cloudUser: USER });
    expect(await endHold("revoked", deps)).toBe("ended");
    expect(w.calls).toContain(`signOutLocal:${TOKEN}:${USER}`);
    expect(w.calls).toContain("notifySignedOut");
    expect(w.calls).not.toContain("endLock");
  });

  it("K14 two causes at once: one end", async () => {
    const { w, deps } = world();
    const [a, b] = await Promise.all([endHold("other_computer", deps), endHold("revoked", deps)]);
    expect([a, b]).toEqual(["ended", "ended"]);
    expect(w.calls.filter((c) => c.startsWith("signOutLocal"))).toHaveLength(1);
  });

  it("K14b a sign-in callback running: deferred, nothing done", async () => {
    const { w, deps } = world({ callbacks: 1 });
    expect(await endHold("other_computer", deps)).toBe("deferred");
    expect(await checkHeldSession({ allowUnlockedRestore: true, poll: true }, deps)).toBe("deferred");
    expect(w.calls).toEqual([]);
  });

  it("K14c held by main ends before the background is stopped", async () => {
    const { w, deps } = world();
    await checkHeldSession({ allowUnlockedRestore: false, poll: false }, deps);
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(true);
    let heldDuringStop: boolean | null = null;
    deps.background = () => ({
      stop: async () => {
        heldDuringStop = isHeldByMain(TOKEN, USER, "darwin");
      },
      resume: () => undefined,
    });
    await endHold("other_computer", deps);
    expect(heldDuringStop).toBe(false);
    expect(isHeldByMain(TOKEN, USER, "darwin")).toBe(false);
    expect(w.locked).toBe(false);
  });
});

describe("K15 pass outcomes", () => {
  it.each([
    [{ outcome: "not_enabled", reasonClass: "not_enabled" }, "row"],
    [{ outcome: "other_computer", reasonClass: "entitled" }, "other_computer"],
    [{ outcome: "wrong_account", reasonClass: "entitled" }, "other_account"],
    [{ outcome: "install_removed", reasonClass: null }, "install_removed"],
    [{ outcome: "other_project", reasonClass: null }, "other_project"],
    [{ outcome: "paused", reasonClass: "licence" }, "access_ended"],
    [{ outcome: "paused", reasonClass: "entitled" }, null],
    [{ outcome: "paused", reasonClass: "notice_outdated" }, null],
    [{ outcome: "paused", reasonClass: "unknown_reason" }, null],
    [{ outcome: "paused", reasonClass: null }, null],
    [{ outcome: "offline", reasonClass: null }, null],
    [{ outcome: "unknown_state", reasonClass: null }, null],
    [{ outcome: "identity_mismatch", reasonClass: null }, null],
    [{ outcome: "signed_out", reasonClass: null }, null],
    [{ outcome: "stopped", reasonClass: null }, null],
    [{ outcome: "done", reasonClass: "entitled" }, null],
    [{ outcome: "blocked", reasonClass: null }, null],
    [{ outcome: "needs_confirmation", reasonClass: null }, null],
    [{ outcome: "idle", reasonClass: null }, null],
  ])("%j -> %s", (e, cause) => {
    expect(holdEndForPass(e)).toBe(cause);
  });

  it("not_enabled ends the hold only when the row now reads off", async () => {
    const on = world({ row: true });
    expect(await onHoldPassFinished({ outcome: "not_enabled", reasonClass: "not_enabled" }, on.deps)).toBeNull();
    expect(on.w.calls.filter((c) => c.startsWith("signOutLocal"))).toEqual([]);
    const off = world({ row: false });
    expect(await onHoldPassFinished({ outcome: "not_enabled", reasonClass: "not_enabled" }, off.deps)).toBe("ended");
    expect(off.w.locked).toBe(false);
  });

  it("a definite cause for a session WITHOUT the flag does nothing", async () => {
    const { w, deps } = world({ stored: { user: { id: USER }, sessionToken: TOKEN }, locked: false });
    expect(await onHoldPassFinished({ outcome: "other_computer", reasonClass: "entitled" }, deps)).toBeNull();
    expect(w.calls).toEqual(["peek"]);
  });
});

describe("K16 the set site", () => {
  it("row reads on: the flag only (never a last-input time), only into this user's file", async () => {
    const { w, deps } = world({ stored: { user: { id: USER }, sessionToken: TOKEN } });
    expect(await markBackgroundHoldIfCloudOn(USER, deps)).toBe(true);
    expect(w.updates).toEqual([{ backgroundHold: true }]);
    const other = world({ stored: { user: { id: OTHER }, sessionToken: TOKEN } });
    expect(await markBackgroundHoldIfCloudOn(USER, other.deps)).toBe(false);
    expect(other.w.updates).toEqual([]);
  });
  it.each([
    ["off", false],
    ["unknown", null],
  ])("row reads %s: nothing written", async (_l, row) => {
    const { w, deps } = world({ stored: { user: { id: USER }, sessionToken: TOKEN }, row: row as boolean | null });
    expect(await markBackgroundHoldIfCloudOn(USER, deps)).toBe(false);
    expect(w.calls).toEqual([]);
  });
  it("never over an end in progress", async () => {
    const { w, deps } = world({ stored: { user: { id: USER }, sessionToken: TOKEN, holdEndedAt: 3 } });
    expect(await markBackgroundHoldIfCloudOn(USER, deps)).toBe(false);
    expect(w.updates).toEqual([]);
  });
});

describe("K17 the default cloud sign-out", () => {
  it("LOCAL scope (this computer only)", async () => {
    await defaultBackgroundHoldDeps().cloudSignOutLocal();
    expect(mockAuth.signOut).toHaveBeenCalledTimes(1);
    expect(mockAuth.signOut).toHaveBeenCalledWith({ scope: "local" });
  });
  it("bounded: a call that never answers does not hold the end", async () => {
    jest.useFakeTimers();
    try {
      mockAuth.signOut.mockImplementationOnce(() => new Promise(() => undefined));
      let done = false;
      void defaultBackgroundHoldDeps()
        .cloudSignOutLocal()
        .then(() => {
          done = true;
        });
      await jest.advanceTimersByTimeAsync(HOLD_CLOUD_SIGN_OUT_BOUND_MS + 1);
      expect(done).toBe(true);
    } finally {
      jest.useRealTimers();
    }
  });
});

describe("K18 install", () => {
  it("upgrade fixture: a stored hold-less session with the row on gets the flag at database-ready (C-HOLD-2)", async () => {
    const { w, deps } = world({ stored: { user: { id: USER }, sessionToken: TOKEN, supabaseTokens: TOKENS }, locked: false });
    await installBackgroundHold(deps, null);
    expect(w.updates[0]).toEqual({ backgroundHold: true });
    resetBackgroundHoldForTests();
  });

  it("a cloud sign-out event brings the check forward (restore from the stored tokens)", async () => {
    jest.useFakeTimers();
    try {
      const { w, deps } = world({ cloudUser: USER });
      let fire: () => void = () => undefined;
      await installBackgroundHold(deps, (cb) => {
        fire = cb;
        return () => undefined;
      });
      w.calls.length = 0;
      w.cloudUser = null;
      fire();
      await jest.advanceTimersByTimeAsync(HOLD_SIGNED_OUT_RECHECK_MS + 1);
      expect(w.calls).toContain(`setCloudSession:${TOKENS.access_token}`);
    } finally {
      resetBackgroundHoldForTests();
      jest.useRealTimers();
    }
  });
});
