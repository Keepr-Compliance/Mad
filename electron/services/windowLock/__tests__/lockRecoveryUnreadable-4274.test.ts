/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): the way out of a lock taken because the stored session
 * could not be read (a pending sign-in dropped at database open). The lock
 * screen offers sign-out only (the sign-in's wait is still set); its sign-out
 * removes the unreadable file and ends the lock, so the sign-in screen and a
 * normal sign-in follow.
 */
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
let mockFileExists = true;
const mockClear = jest.fn(async () => {
  mockFileExists = false;
  return true;
});
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: async () =>
      // As sessionService: while the sign-in's wait is set every read is "unreadable", file or not.
      require("../../sessionFileState").isSessionFileAwaitingWrite() || mockFileExists
        ? { status: "unreadable" }
        : { status: "none" },
    clearSession: () => mockClear(),
  },
}));
const mockSignOut = jest.fn();
jest.mock("../../../handlers/sessionSignOut", () => ({ signOutLocalSession: () => mockSignOut() }));
jest.mock("../../supabaseService", () => ({ __esModule: true, default: {} }));
jest.mock("../../../windowRegistry", () => ({ getMainWindow: () => null }));

import { setSessionFileAwaitingWrite } from "../../sessionFileState";
import { isWindowLocked, setWindowLocked } from "../lockState";
import { lockStateForWindow, signOutFromLockScreen } from "../unlockSignIn";
import { lockForUndecidedStoredSession } from "../holdTriggers";

afterEach(() => {
  setSessionFileAwaitingWrite(false);
  setWindowLocked(false);
});

it("locked for an unreadable stored session: sign-out only; its sign-out clears the file and ends the lock", async () => {
  setSessionFileAwaitingWrite(true); // a pending sign-in was dropped; its wait stays
  await lockForUndecidedStoredSession(async () => setWindowLocked(true));
  expect(isWindowLocked()).toBe(true);
  expect(await lockStateForWindow(false)).toEqual({ locked: true, signOutOnly: true });
  const reload = jest.fn();
  expect(await signOutFromLockScreen({ reloadWindow: reload })).toEqual({ success: true });
  expect(mockClear).toHaveBeenCalledTimes(1);
  expect(mockSignOut).not.toHaveBeenCalled();
  expect(isWindowLocked()).toBe(false);
  expect(reload).toHaveBeenCalledTimes(1);
});
