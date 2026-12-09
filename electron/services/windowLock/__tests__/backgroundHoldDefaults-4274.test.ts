/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b): the background hold on its PRODUCTION dependencies
 * (defaultBackgroundHoldDeps) over module mocks: a locked restart whose stored
 * cloud session the server refuses ends at the sign-in screen.
 *
 * F1 restore refused (400): the end marker is written first, the cloud
 *    session is signed out with LOCAL scope, the local sign-out runs with
 *    reason "hold_ended", and only then the real endLockAfterHoldEnd clears
 *    the lock and reloads the window.
 * F2 restore offline: nothing ended, still locked, nobody signed out.
 */
const order: string[] = [];
let mockStored: Record<string, unknown> | null = null;
let mockSetSessionError: unknown = null;
jest.mock("../../logService", () => ({ __esModule: true, default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() } }));
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: async () => (mockStored ? { status: "ok", session: mockStored } : { status: "none" }),
    updateSession: async (u: Record<string, unknown>, o?: { proceed?: (c: Record<string, unknown>) => boolean }) => {
      if (!mockStored || (o?.proceed && !o.proceed(mockStored))) return false;
      order.push(`update:${Object.keys(u).join(",")}`);
      mockStored = { ...mockStored, ...u };
      return true;
    },
    clearSession: async () => {
      order.push("clearSession");
      mockStored = null;
      return true;
    },
  },
}));
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: {
    getAuthUserId: () => null,
    getClient: () => ({
      auth: {
        setSession: async () => {
          order.push("setSession");
          return { data: { user: null, session: null }, error: mockSetSessionError };
        },
        signOut: async (opts: unknown) => {
          order.push(`signOut:${JSON.stringify(opts)}`);
          return { error: null };
        },
      },
    }),
  },
}));
jest.mock("../../../handlers/sessionSignOut", () => ({
  signOutLocalSession: async (opts: { reason: string }) => {
    order.push(`signOutLocalSession:${opts.reason}`);
    mockStored = null;
  },
}));
jest.mock("../../../windowRegistry", () => ({
  getMainWindow: () => ({ webContents: { reload: () => order.push("reload") } }),
  sendToMainWindow: jest.fn(),
}));

import { checkHeldSession, resetBackgroundHoldForTests } from "../backgroundHold";
import { installCloudOnHereReader, resetCloudOnHereReaderForTests } from "../holdRules";
import { isWindowLocked, onWindowLockChange, setWindowLocked } from "../lockState";

const realPlatform = process.platform;
beforeAll(() => Object.defineProperty(process, "platform", { value: "darwin", configurable: true }));
afterAll(() => Object.defineProperty(process, "platform", { value: realPlatform, configurable: true }));

let off: () => void = () => undefined;
beforeEach(() => {
  order.length = 0;
  resetBackgroundHoldForTests();
  resetCloudOnHereReaderForTests();
  installCloudOnHereReader(() => true);
  setWindowLocked(false);
  mockStored = {
    user: { id: "user-f-4274" },
    sessionToken: "tok-f",
    supabaseTokens: { access_token: "a", refresh_token: "r" },
    backgroundHold: true,
  };
  off = onWindowLockChange((s) => {
    if (!s.locked) order.push("unlocked");
  });
});
afterEach(() => off());

it("F1 a refused stored credential at a locked restart: full sign-out in order, local scope, then the sign-in screen", async () => {
  setWindowLocked(true);
  mockSetSessionError = { name: "AuthApiError", status: 400, message: "Invalid Refresh Token: Refresh Token Not Found" };
  expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false })).toBe("ended");
  expect(order).toEqual([
    "setSession",
    "update:holdEndedAt",
    'signOut:{"scope":"local"}',
    "signOutLocalSession:hold_ended",
    "unlocked",
    "reload",
  ]);
  expect(isWindowLocked()).toBe(false);
});

it("F2 offline at a locked restart: nothing ended, still locked", async () => {
  setWindowLocked(true);
  mockSetSessionError = { name: "AuthRetryableFetchError", status: 0, message: "fetch failed" };
  expect(await checkHeldSession({ allowUnlockedRestore: false, poll: false })).toBe("transient");
  expect(order).toEqual(["setSession"]);
  expect(isWindowLocked()).toBe(true);
  expect(mockStored).not.toBeNull();
});
