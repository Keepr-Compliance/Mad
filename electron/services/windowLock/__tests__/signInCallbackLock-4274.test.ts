/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3b): the lock decisions of a browser sign-in, driven through
 * the real functions with real inputs.
 *
 * D   decideLockedSignIn: the decision itself, at each point (checks 1-4).
 * R   refuseLockedSignIn: the decision with the stored account read from
 *     session.json (peekSession); nothing is read while not locked.
 * O   beginSignInCallback: the lock is read once, when the callback begins;
 *     a lock set or cleared afterwards changes nothing that callback decides.
 * I   the identity rule: the user id decides; e-mail addresses are not compared.
 *
 * Fixture provenance: the stored session is the `SessionData` shape main.ts
 * writes through saveSignInSession, read by `sessionService.peekSession()`
 * (`{ status: "ok", session }` / `none` / `unreadable`). Its `user` is the
 * users_local row `provisionDeepLinkLogin` creates: `id` and `oauth_id` are
 * both the Supabase user id (loginProvisioningService.ts, `id: u.supabaseId`,
 * `oauth_id: u.supabaseId`). LEGACY_STORED is a row whose id migration failed
 * (`provisionDeepLinkSignIn` keeps the old id; `oauth_id` is still the
 * Supabase id when it was found by `getUserByOAuthIdSync(provider, supabaseId)`).
 */
const mockPeek = jest.fn();
const mockGetAuthSession = jest.fn();

jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: (...a: unknown[]) => mockPeek(...a),
    clearSession: jest.fn(),
  },
}));
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: {
    getAuthSession: (...a: unknown[]) => mockGetAuthSession(...a),
    getClient: () => ({ auth: { setSession: jest.fn() } }),
  },
}));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../../../windowRegistry", () => ({ getMainWindow: () => null }));
jest.mock("../../../handlers/sessionSignOut", () => ({ signOutLocalSession: jest.fn() }));

import {
  beginSignInCallback,
  decideLockedSignIn,
  isLockedAccount,
  refuseLockedSignIn,
  signInCallbacksInFlight,
} from "../signInCallbackLock";
import { accountFromAccessToken } from "../unlockSignIn";
import { setWindowLocked } from "../lockState";

const STORED_A = { id: "supabase-a", email: "a@example.com", oauth_id: "supabase-a", display_name: "Person A" };
const LEGACY_STORED = { id: "local-a", email: "a@example.com", oauth_id: "supabase-a" };
const SESSION_A = {
  user: STORED_A,
  sessionToken: "session-token-a",
  provider: "google",
  expiresAt: Date.now() + 1000,
  createdAt: Date.now(),
  supabaseTokens: { access_token: "stored-at-a", refresh_token: "stored-rt-a" },
};

function jwt(payload: Record<string, unknown>): string {
  const b64 = (o: unknown) => Buffer.from(JSON.stringify(o)).toString("base64url");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
}

beforeEach(() => {
  jest.clearAllMocks();
  setWindowLocked(false);
  mockPeek.mockResolvedValue({ status: "ok", session: SESSION_A });
  mockGetAuthSession.mockResolvedValue({ userId: "supabase-a", accessToken: "live-at", refreshToken: "live-rt" });
});
afterAll(() => setWindowLocked(false));

describe("D: decideLockedSignIn", () => {
  const POINTS = [
    { point: "check 1 / 2 / 4 (database open)", databaseOpen: true },
    { point: "check 3 (database closed)", databaseOpen: false },
  ];

  it.each(POINTS)("not locked: every sign-in goes on — $point", ({ databaseOpen }) => {
    for (const incoming of [{ id: "supabase-a" }, { id: "supabase-b" }, null]) {
      for (const stored of [STORED_A, null]) {
        expect(decideLockedSignIn({ locked: false, stored, incoming, databaseOpen })).toBeNull();
      }
    }
  });

  it("locked, database open: the stored account goes on", () => {
    expect(decideLockedSignIn({ locked: true, stored: STORED_A, incoming: { id: "supabase-a" }, databaseOpen: true })).toBeNull();
  });

  it("locked, database closed: the stored account is refused (an unlock needs the open database)", () => {
    expect(decideLockedSignIn({ locked: true, stored: STORED_A, incoming: { id: "supabase-a" }, databaseOpen: false })).toBe(
      "database_closed",
    );
  });

  it.each(POINTS)("locked: another account is refused — $point", ({ databaseOpen }) => {
    expect(decideLockedSignIn({ locked: true, stored: STORED_A, incoming: { id: "supabase-b" }, databaseOpen })).toBe("other_account");
    expect(decideLockedSignIn({ locked: true, stored: STORED_A, incoming: null, databaseOpen })).toBe("other_account");
    expect(decideLockedSignIn({ locked: true, stored: STORED_A, incoming: { id: "" }, databaseOpen })).toBe("other_account");
  });

  it.each(POINTS)("locked: an unknown stored account refuses every account — $point", ({ databaseOpen }) => {
    for (const incoming of [{ id: "supabase-a" }, { id: "supabase-b" }, null]) {
      expect(decideLockedSignIn({ locked: true, stored: null, incoming, databaseOpen })).toBe("account_unknown");
    }
  });

  it("a lock value that is not exactly false refuses (fails closed)", () => {
    expect(
      decideLockedSignIn({ locked: undefined as unknown as boolean, stored: STORED_A, incoming: { id: "supabase-b" }, databaseOpen: true }),
    ).toBe("other_account");
  });
});

describe("I: the identity rule — the user id decides", () => {
  it("the stored user's id equal to the incoming id is the same account, whatever oauth_id holds", () => {
    expect(isLockedAccount(STORED_A, "supabase-a")).toBe(true);
    expect(isLockedAccount(LEGACY_STORED, "local-a")).toBe(true); // by id
    expect(isLockedAccount({ id: "local-a", oauth_id: "other" }, "local-a")).toBe(true);
  });

  it("a stored oauth_id equal to the incoming id is not the same account", () => {
    expect(isLockedAccount(LEGACY_STORED, "supabase-a")).toBe(false);
  });

  it("locked: an account matching only the stored oauth_id is refused as another account", () => {
    expect(
      decideLockedSignIn({ locked: true, stored: { id: "local-v", oauth_id: "supabase-a" }, incoming: { id: "supabase-a" }, databaseOpen: true }),
    ).toBe("other_account");
  });

  it("locked: the stored user's own id goes on, whatever oauth_id holds", () => {
    expect(
      decideLockedSignIn({ locked: true, stored: { id: "local-v", oauth_id: "supabase-a" }, incoming: { id: "local-v" }, databaseOpen: true }),
    ).toBeNull();
  });

  it("another id is another account, whatever its e-mail", () => {
    expect(isLockedAccount(STORED_A, "supabase-b")).toBe(false);
    expect(isLockedAccount(STORED_A, "")).toBe(false);
    expect(isLockedAccount(STORED_A, undefined)).toBe(false);
    expect(isLockedAccount({ id: "", oauth_id: "" }, "")).toBe(false);
  });

  it("locked: a different user id with the SAME e-mail is refused", async () => {
    setWindowLocked(true);
    const lock = beginSignInCallback();
    const incoming = { id: "supabase-b", email: "a@example.com" } as { id: string };
    expect(await lock.refuse(incoming)).toBe("other_account");
    expect(await refuseLockedSignIn(true, incoming)).toBe("other_account");
    lock.end();
  });

  it("locked: checks 2 and 3 with another id are refused whatever e-mail the user carries", async () => {
    setWindowLocked(true);
    const user = { id: "supabase-b", email: "", user_metadata: { email: "a@example.com" } };
    const lock = beginSignInCallback();
    expect(await lock.refuse({ id: user.id })).toBe("other_account");
    expect(await lock.refuse({ id: user.id }, { databaseOpen: false })).toBe("other_account");
    lock.end();
  });

  it("check 1's input: a token for another id carrying the locked account's e-mail is refused", async () => {
    setWindowLocked(true);
    const lock = beginSignInCallback();
    expect(await lock.refuse(accountFromAccessToken(jwt({ sub: "supabase-b", email: "a@example.com" })))).toBe("other_account");
    expect(await lock.refuse(accountFromAccessToken(jwt({ sub: "supabase-a", email: "someone@else.com" })))).toBeNull();
    lock.end();
  });
});

describe("R: refuseLockedSignIn reads the stored account only while locked", () => {
  it("not locked: null, and session.json is not read", async () => {
    expect(await refuseLockedSignIn(false, { id: "supabase-b" })).toBeNull();
    expect(await refuseLockedSignIn(false, null, { databaseOpen: false })).toBeNull();
    expect(mockPeek).not.toHaveBeenCalled();
  });

  it("locked: the stored account from session.json decides", async () => {
    expect(await refuseLockedSignIn(true, { id: "supabase-a" })).toBeNull();
    expect(await refuseLockedSignIn(true, { id: "supabase-b" })).toBe("other_account");
    expect(await refuseLockedSignIn(true, { id: "supabase-a" }, { databaseOpen: false })).toBe("database_closed");
    expect(mockPeek).toHaveBeenCalledTimes(3);
  });

  it("locked: an unreadable, missing, malformed or failing read refuses every account", async () => {
    for (const answer of [
      () => mockPeek.mockResolvedValueOnce({ status: "unreadable" }),
      () => mockPeek.mockResolvedValueOnce({ status: "none" }),
      () => mockPeek.mockResolvedValueOnce({ status: "ok", session: null }),
      () => mockPeek.mockResolvedValueOnce(null),
      () => mockPeek.mockRejectedValueOnce(new Error("read failed")),
    ]) {
      answer();
      expect(await refuseLockedSignIn(true, { id: "supabase-a" })).toBe("account_unknown");
    }
  });
});

describe("O: beginSignInCallback reads the lock once", () => {
  it("begun NOT locked, then locked part-way: the callback goes on as not locked", async () => {
    const lock = beginSignInCallback();
    setWindowLocked(true);
    expect(lock.locked).toBe(false);
    expect(lock.refusesLegacyFormat()).toBe(false);
    expect(await lock.refuse({ id: "supabase-b" })).toBeNull();
    expect(await lock.snapshotSdkSession()).toBeNull();
    expect(lock.keepPreviousFileOnFailure()).toBe(false);
    expect(await lock.refuse({ id: "supabase-b" }, { databaseOpen: false })).toBeNull();
    expect(mockPeek).not.toHaveBeenCalled();
    expect(mockGetAuthSession).not.toHaveBeenCalled();
    lock.end();
  });

  it("begun locked, then cleared part-way: the callback goes on as locked", async () => {
    setWindowLocked(true);
    const lock = beginSignInCallback();
    setWindowLocked(false);
    expect(lock.locked).toBe(true);
    expect(lock.refusesLegacyFormat()).toBe(true);
    expect(await lock.refuse({ id: "supabase-b" })).toBe("other_account");
    expect(await lock.refuse({ id: "supabase-a" })).toBeNull();
    expect(await lock.snapshotSdkSession()).toEqual({ accessToken: "live-at", refreshToken: "live-rt" });
    expect(lock.keepPreviousFileOnFailure()).toBe(true);
    expect(await lock.refuse({ id: "supabase-a" }, { databaseOpen: false })).toBe("database_closed");
    lock.end();
  });

  it("not locked throughout: exactly today's answers (go on, no legacy refusal, no snapshot, normal save)", async () => {
    const lock = beginSignInCallback();
    expect(lock.locked).toBe(false);
    expect(lock.refusesLegacyFormat()).toBe(false);
    expect(await lock.refuse(accountFromAccessToken(jwt({ sub: "anyone" })))).toBeNull();
    expect(await lock.refuse(null)).toBeNull();
    expect(lock.keepPreviousFileOnFailure()).toBe(false);
    expect(await lock.snapshotSdkSession()).toBeNull();
    lock.end();
  });

  it("the object cannot be changed by its caller", () => {
    const lock = beginSignInCallback();
    expect(Object.isFrozen(lock)).toBe(true);
    expect(() => {
      (lock as { locked: boolean }).locked = true;
    }).toThrow();
    lock.end();
  });

  it("counts callbacks in flight; end() is idempotent", () => {
    const before = signInCallbacksInFlight();
    const a = beginSignInCallback();
    const b = beginSignInCallback();
    expect(signInCallbacksInFlight()).toBe(before + 2);
    a.end();
    a.end();
    expect(signInCallbacksInFlight()).toBe(before + 1);
    b.end();
    expect(signInCallbacksInFlight()).toBe(before);
  });
});
