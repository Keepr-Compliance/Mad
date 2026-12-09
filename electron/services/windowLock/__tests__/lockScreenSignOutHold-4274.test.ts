/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b): the lock screen's sign-out (`lock:sign-out` ->
 * signOutFromLockScreen) ends the background hold completely, in order:
 * background stopped, this computer's cloud session signed out (LOCAL scope),
 * the local sign-out, and only then the lock cleared.
 *
 * P1 order on a Mac, and the cloud sign-out is local scope.
 * P2 the end of a hold (endLockAfterHoldEnd) clears the lock only when no
 *    stored session file is left.
 */
const order: string[] = [];
let mockPeek: { status: string; session?: Record<string, unknown> } = { status: "none" };
jest.mock("../../logService", () => ({ __esModule: true, default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() } }));
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: jest.fn(async () => mockPeek),
    clearSession: jest.fn(async () => {
      order.push("clearSession");
      mockPeek = { status: "none" };
      return true;
    }),
  },
}));
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: {
    getAuthUserId: () => null,
    getClient: () => ({
      auth: {
        signOut: async (opts: unknown) => {
          order.push(`cloudSignOut:${JSON.stringify(opts)}`);
          return { error: null };
        },
      },
    }),
  },
}));
jest.mock("../../../handlers/sessionSignOut", () => ({
  signOutLocalSession: jest.fn(async () => {
    order.push("signOutLocalSession");
    mockPeek = { status: "none" };
  }),
}));
jest.mock("../../../windowRegistry", () => ({
  getMainWindow: () => ({ webContents: { reload: () => order.push("reload") } }),
  sendToMainWindow: jest.fn(),
}));

import { endLockAfterHoldEnd, signOutFromLockScreen } from "../unlockSignIn";
import { isWindowLocked, onWindowLockChange, setWindowLocked } from "../lockState";
import { installHoldBackgroundControl, resetBackgroundHoldForTests } from "../backgroundHold";

const realPlatform = process.platform;
beforeAll(() => Object.defineProperty(process, "platform", { value: "darwin", configurable: true }));
afterAll(() => Object.defineProperty(process, "platform", { value: realPlatform, configurable: true }));

let off: () => void = () => undefined;
beforeEach(() => {
  order.length = 0;
  resetBackgroundHoldForTests();
  setWindowLocked(false);
  installHoldBackgroundControl({
    stop: async () => {
      order.push("background.stop");
    },
    resume: () => undefined,
  });
  off = onWindowLockChange((s) => {
    if (!s.locked) order.push("unlocked");
  });
});
afterEach(() => off());

it("P1 background stopped, cloud session signed out (local), local sign-out, then the lock clears", async () => {
  setWindowLocked(true);
  mockPeek = { status: "ok", session: { sessionToken: "t", user: { id: "u" }, backgroundHold: true } };
  expect(await signOutFromLockScreen()).toEqual({ success: true });
  expect(order).toEqual(["background.stop", 'cloudSignOut:{"scope":"local"}', "signOutLocalSession", "unlocked", "reload"]);
  expect(isWindowLocked()).toBe(false);
});

it("P2 the hold end clears the lock only when no stored session file is left", async () => {
  setWindowLocked(true);
  mockPeek = { status: "ok", session: { sessionToken: "t" } };
  expect(await endLockAfterHoldEnd()).toBe(false);
  mockPeek = { status: "unreadable" };
  expect(await endLockAfterHoldEnd()).toBe(false);
  expect(isWindowLocked()).toBe(true);
  mockPeek = { status: "none" };
  expect(await endLockAfterHoldEnd()).toBe(true);
  expect(isWindowLocked()).toBe(false);
});
