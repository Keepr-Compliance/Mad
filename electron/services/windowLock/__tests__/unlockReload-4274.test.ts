/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3): the window is reloaded after the lock ends, through the
 * default reload (nothing injected). Only the main window registry is faked:
 * its window's `webContents.reload` is the spy. Every other unlock test
 * injects its own reload, so this is the one that reads the real call.
 */
const mockReload = jest.fn();
const mockGetMainWindow = jest.fn();
const mockPeek = jest.fn();
const mockClearSession = jest.fn();
const mockSignOutLocal = jest.fn();

jest.mock("../../../windowRegistry", () => ({ getMainWindow: (...a: unknown[]) => mockGetMainWindow(...a) }));
jest.mock("../../sessionService", () => ({
  __esModule: true,
  default: {
    peekSession: (...a: unknown[]) => mockPeek(...a),
    clearSession: (...a: unknown[]) => mockClearSession(...a),
  },
}));
jest.mock("../../supabaseService", () => ({
  __esModule: true,
  default: { getAuthSession: jest.fn(), getClient: () => ({ auth: { setSession: jest.fn() } }) },
}));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../../../handlers/sessionSignOut", () => ({
  signOutLocalSession: (...a: unknown[]) => mockSignOutLocal(...a),
}));

import { finishLockedSignIn, signOutFromLockScreen } from "../unlockSignIn";
import { isWindowLocked, setWindowLocked } from "../lockState";

const SESSION = {
  user: { id: "local-a", email: "a@example.com" },
  sessionToken: "session-token-a",
  provider: "google",
  expiresAt: Date.now() + 1000,
  createdAt: Date.now(),
  supabaseTokens: { access_token: "stored-at-a", refresh_token: "stored-rt-a" },
};

beforeEach(() => {
  jest.clearAllMocks();
  setWindowLocked(true);
  mockGetMainWindow.mockReturnValue({ webContents: { reload: mockReload } });
  mockSignOutLocal.mockResolvedValue(undefined);
  mockClearSession.mockResolvedValue(true);
});

afterAll(() => setWindowLocked(false));

describe("the default reload after the lock ends", () => {
  it("a saved sign-in at the lock screen clears the lock and reloads the main window once", () => {
    const send = jest.fn();
    finishLockedSignIn(true, send);
    expect(isWindowLocked()).toBe(false);
    expect(mockReload).toHaveBeenCalledTimes(1);
    expect(send).not.toHaveBeenCalled();
  });

  it("a sign-in that was not saved neither clears the lock nor reloads", () => {
    finishLockedSignIn(false, jest.fn());
    expect(isWindowLocked()).toBe(true);
    expect(mockReload).not.toHaveBeenCalled();
  });

  it("lock:sign-out clears the lock and reloads the main window once", async () => {
    mockPeek.mockResolvedValueOnce({ status: "ok", session: SESSION }).mockResolvedValueOnce({ status: "none" });
    await expect(signOutFromLockScreen()).resolves.toEqual({ success: true });
    expect(isWindowLocked()).toBe(false);
    expect(mockReload).toHaveBeenCalledTimes(1);
  });

  it("with no main window the lock still clears and nothing throws", () => {
    mockGetMainWindow.mockReturnValue(null);
    expect(() => finishLockedSignIn(true, jest.fn())).not.toThrow();
    expect(isWindowLocked()).toBe(false);
    expect(mockReload).not.toHaveBeenCalled();
  });
});
