/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b), SF1 of the L2a review (the named test): a hold session
 * whose lock marker write fails within the first minute after a sign-in save
 * (before any minute check stored the flag) -> restart -> comes up LOCKED.
 *
 * Real: sessionService (mocked fs + safeStorage, an in-memory disk that
 * survives the "restart"), signInState.saveSignInSession, the set site, the
 * start rule. The restart is a fresh module registry over the same disk.
 *
 * S1 the sign-in save is followed by backgroundHold: true in session.json
 *    (and no last-input time is invented).
 * S2 lock in the first minute, marker write fails, restart -> locked ("idle").
 * S3 Keepr Cloud off: the save stores no flag; the same restart starts unlocked.
 * S4 Windows: no flag, unlocked.
 * S5 the SAME process after the save: the first hold check (get-current-user's
 *    lockIfHoldDue) keeps the window open — the newly written flag is not
 *    read as a stored lock state.
 * S6 the database-ready set site on a file saved before the flag existed (no
 *    last-input time): the first hold check locks ("input unknown").
 * S7 a restarted session stored WITHOUT the flag: the flag set at
 *    database-ready (or on a Keepr Cloud turn-on/retry) does not let the first
 *    hold check skip the stored state: last input 31 min old -> locked; last
 *    sign-in 25 h old -> locked.
 */
const mockDisk = new Map<string, string>();
jest.mock("fs", () => ({
  promises: {
    writeFile: jest.fn(async (p: string, d: string) => {
      mockDisk.set(p, d);
    }),
    rename: jest.fn(async (from: string, to: string) => {
      const d = mockDisk.get(from);
      if (d === undefined) throw Object.assign(new Error("ENOENT"), { code: "ENOENT" });
      mockDisk.set(to, d);
      mockDisk.delete(from);
    }),
    readFile: jest.fn(async (p: string) => {
      const d = mockDisk.get(p);
      if (d === undefined) throw Object.assign(new Error("ENOENT"), { code: "ENOENT" });
      return d;
    }),
    unlink: jest.fn(async (p: string) => {
      if (!mockDisk.delete(p)) throw Object.assign(new Error("ENOENT"), { code: "ENOENT" });
    }),
  },
}));
jest.mock("electron", () => ({
  app: { getPath: jest.fn(() => "/mock/user/data") },
  safeStorage: {
    isEncryptionAvailable: jest.fn(() => true),
    encryptString: jest.fn((str: string) => Buffer.from(`encrypted:${str}`)),
    decryptString: jest.fn((buf: Buffer) => {
      const str = buf.toString();
      if (str.startsWith("encrypted:")) return str.slice("encrypted:".length);
      throw new Error("Cannot decrypt");
    }),
  },
}));
const mockLog = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
jest.mock("../../logService", () => ({ __esModule: true, default: mockLog, logService: mockLog }));
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: { getAuthSession: async () => null, getAuthUserId: () => null },
}));
jest.mock("../../desktopSessionRevoke", () => ({ revokeOtherDesktopSessionsAfterSave: jest.fn(async () => undefined) }));

const USER = "user-sf1-4274";
const realPlatform = process.platform;
const setPlatform = (p: string) => Object.defineProperty(process, "platform", { value: p, configurable: true });

function decode(): Record<string, unknown> | null {
  const raw = [...mockDisk.entries()].find(([k]) => k.endsWith("session.json"))?.[1];
  if (!raw) return null;
  const decoded = Buffer.from(JSON.parse(raw).encrypted, "base64").toString();
  return JSON.parse(decoded.slice("encrypted:".length));
}

async function signInAndLockWithFailingMarker(cloudOn: boolean): Promise<void> {
  /* eslint-disable @typescript-eslint/no-require-imports */
  const { installCloudOnHereReader } = require("../holdRules");
  const { saveSignInSession } = require("../../signInState");
  const { lockWindow } = require("../lockWindow");
  /* eslint-enable @typescript-eslint/no-require-imports */
  installCloudOnHereReader(() => cloudOn);
  const now = Date.now();
  const saved = await saveSignInSession({
    user: { id: USER, email: "sf1@example.com" },
    sessionToken: "tok-sf1",
    provider: "google",
    expiresAt: now + 24 * 3600_000,
    createdAt: now,
    supabaseTokens: { access_token: "a", refresh_token: "r" },
  });
  expect(saved).toBe(true);
  // A lock in the first minute (no minute check has run); its marker write fails.
  const locked = await lockWindow("idle", {
    mainWindow: () => null,
    allWindows: () => [],
    cancelInteractiveWaits: () => undefined,
    persistMarker: async () => {
      throw new Error("disk full");
    },
    now: () => Date.now(),
  });
  expect(locked).toBe(true);
}

async function restartAndApplyStartRule(): Promise<{ reason: string | null; locked: boolean }> {
  freshModules();
  /* eslint-disable @typescript-eslint/no-require-imports */
  const { applyStartWindowLock } = require("../holdTriggers");
  const { isWindowLocked } = require("../lockState");
  /* eslint-enable @typescript-eslint/no-require-imports */
  expect(isWindowLocked()).toBe(false); // a new process starts unlocked
  const reason = await applyStartWindowLock();
  return { reason, locked: isWindowLocked() };
}

/** A fresh module registry has no secret store installed (tests/setup.js installs it once); put it back. */
function freshModules(): void {
  jest.resetModules();
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require("../../../../tests/helpers/installTestSecretStore").installTestSecretStore();
}

beforeEach(() => {
  mockDisk.clear();
  freshModules();
});
afterAll(() => setPlatform(realPlatform));

it("S1+S2 sign-in save sets the flag at once; a failed marker in the first minute; restart comes up LOCKED", async () => {
  setPlatform("darwin");
  await signInAndLockWithFailingMarker(true);
  const stored = decode();
  expect(stored?.backgroundHold).toBe(true);
  expect(stored?.lastInputAt).toBeUndefined();
  expect(stored?.lockedAt).toBeUndefined(); // the marker write failed
  const after = await restartAndApplyStartRule();
  expect(after).toEqual({ reason: "idle", locked: true });
});

it("S3 Keepr Cloud off: no flag is stored; the same restart starts unlocked (today's start)", async () => {
  setPlatform("darwin");
  await signInAndLockWithFailingMarker(false);
  expect(decode()?.backgroundHold).toBeUndefined();
  expect(await restartAndApplyStartRule()).toEqual({ reason: null, locked: false });
});

it("S4 Windows: no flag is stored; unlocked", async () => {
  setPlatform("win32");
  await signInAndLockWithFailingMarker(true);
  expect(decode()?.backgroundHold).toBeUndefined();
  expect(await restartAndApplyStartRule()).toEqual({ reason: null, locked: false });
});

async function firstHoldCheckAfter(setFlag: () => Promise<unknown>): Promise<{ locked: boolean; due: boolean; stored: Record<string, unknown> | null }> {
  /* eslint-disable @typescript-eslint/no-require-imports */
  const { lockIfHoldDue } = require("../holdTriggers");
  const { isWindowLocked } = require("../lockState");
  const sessionService = require("../../sessionService").default;
  /* eslint-enable @typescript-eslint/no-require-imports */
  await setFlag();
  const stored = decode();
  const peek = await sessionService.peekSession();
  expect(peek.status).toBe("ok");
  const now = new Date();
  const row = { user_id: USER, created_at: now.toISOString(), expires_at: new Date(now.getTime() + 23 * 3600_000).toISOString() };
  const due = await lockIfHoldDue(peek.session, () => row);
  return { locked: isWindowLocked(), due, stored };
}

it("S5 same process, right after the sign-in save: the first hold check keeps the window open", async () => {
  setPlatform("darwin");
  /* eslint-disable @typescript-eslint/no-require-imports */
  const { installCloudOnHereReader } = require("../holdRules");
  const { saveSignInSession } = require("../../signInState");
  /* eslint-enable @typescript-eslint/no-require-imports */
  installCloudOnHereReader(() => true);
  const now = Date.now();
  const r = await firstHoldCheckAfter(() =>
    saveSignInSession({
      user: { id: USER, email: "sf1@example.com" },
      sessionToken: "tok-s5",
      provider: "google",
      expiresAt: now + 24 * 3600_000,
      createdAt: now,
      supabaseTokens: { access_token: "a", refresh_token: "r" },
    }),
  );
  expect(r.stored?.backgroundHold).toBe(true);
  expect(r).toMatchObject({ locked: false, due: false });
});

it("S6 database-ready set site on an older file (no flag, no last input): the first hold check locks (input unknown)", async () => {
  setPlatform("darwin");
  /* eslint-disable @typescript-eslint/no-require-imports */
  const { installCloudOnHereReader } = require("../holdRules");
  const sessionService = require("../../sessionService").default;
  const { markBackgroundHoldForStoredUser } = require("../backgroundHold");
  /* eslint-enable @typescript-eslint/no-require-imports */
  const now = Date.now();
  expect(
    await sessionService.saveSession({
      user: { id: USER, email: "sf1@example.com" },
      sessionToken: "tok-s6",
      provider: "google",
      expiresAt: now + 24 * 3600_000,
      createdAt: now,
    }),
  ).toBe(true);
  expect(decode()?.backgroundHold).toBeUndefined();
  installCloudOnHereReader(() => true);
  const r = await firstHoldCheckAfter(() => markBackgroundHoldForStoredUser());
  expect(r.stored?.backgroundHold).toBe(true);
  expect(r).toMatchObject({ locked: true, due: true });
});

/** Process 1 stores a session without the flag; the app restarts; L2a decides at database open; then the set site. */
async function restartedWithoutFlag(stored: { lastInputAt?: number; windowAuthorizedAt?: number }): Promise<{ startDecision: string; locked: boolean; due: boolean }> {
  setPlatform("darwin");
  /* eslint-disable @typescript-eslint/no-require-imports */
  const first = require("../../sessionService").default;
  /* eslint-enable @typescript-eslint/no-require-imports */
  const now = Date.now();
  expect(
    await first.saveSession({
      user: { id: USER, email: "sf1@example.com" },
      sessionToken: "tok-s7",
      provider: "google",
      expiresAt: now + 24 * 3600_000,
      createdAt: now,
      supabaseTokens: { access_token: "a", refresh_token: "r" },
      ...stored,
    }),
  ).toBe(true);
  expect(decode()?.backgroundHold).toBeUndefined();
  freshModules(); // restart
  /* eslint-disable @typescript-eslint/no-require-imports */
  const { installCloudOnHereReader } = require("../holdRules");
  const { applyStoredWindowLockAtDatabaseOpen, lockIfHoldDue } = require("../holdTriggers");
  const { markBackgroundHoldForStoredUser } = require("../backgroundHold");
  const { isWindowLocked } = require("../lockState");
  const sessionService = require("../../sessionService").default;
  /* eslint-enable @typescript-eslint/no-require-imports */
  installCloudOnHereReader(() => true);
  const startDecision = await applyStoredWindowLockAtDatabaseOpen();
  await markBackgroundHoldForStoredUser(); // database-ready (and the turn-on / retry site)
  const peek = await sessionService.peekSession();
  const row = { user_id: USER, created_at: new Date(now).toISOString(), expires_at: new Date(now + 23 * 3600_000).toISOString() };
  const due = await lockIfHoldDue(peek.session, () => row);
  return { startDecision, locked: isWindowLocked(), due };
}

it("S7a restarted, no stored flag, last input 31 min old: locked at the first hold check", async () => {
  const r = await restartedWithoutFlag({ lastInputAt: Date.now() - 31 * 60_000 });
  expect(r).toMatchObject({ locked: true, due: true });
});

it("S7b restarted, no stored flag, last sign-in 25 h old: locked at the first hold check", async () => {
  const r = await restartedWithoutFlag({ lastInputAt: Date.now() - 60_000, windowAuthorizedAt: Date.now() - 25 * 3600_000 });
  expect(r).toMatchObject({ locked: true, due: true });
});

it("S7c restarted, no stored flag, recent input and sign-in: stays open (the other side)", async () => {
  const r = await restartedWithoutFlag({ lastInputAt: Date.now() - 60_000, windowAuthorizedAt: Date.now() - 3600_000 });
  expect(r).toMatchObject({ locked: false, due: false });
});

export {};
