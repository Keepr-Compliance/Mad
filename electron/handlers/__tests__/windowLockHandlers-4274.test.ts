/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3): the two lock channels take nothing from the window. The
 * one piece of user data returned is, while locked, the stored account's
 * masked e-mail. Each handler is called with no arguments and with junk
 * arguments (a path, a URL, a query object); the answers are the same.
 */
const mockHandle = jest.fn();
jest.mock("electron", () => ({ ipcMain: { handle: (...a: unknown[]) => mockHandle(...a) } }));
const mockPeek = jest.fn();
jest.mock("../../services/sessionService", () => ({
  __esModule: true,
  default: { peekSession: (...a: unknown[]) => mockPeek(...a), clearSession: jest.fn() },
}));
jest.mock("../../services/supabaseService", () => ({ __esModule: true, default: {} }));
jest.mock("../../services/logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../../windowRegistry", () => ({ getMainWindow: () => null }));
jest.mock("../sessionSignOut", () => ({ signOutLocalSession: jest.fn() }));

import { registerWindowLockHandlers } from "../windowLockHandlers";
import { setWindowLocked } from "../../services/windowLock/lockState";

const STORED = {
  status: "ok",
  session: { user: { id: "local-a", email: "a@example.com", display_name: "Person A" }, sessionToken: "t" },
};

describe("lock:get-state and lock:sign-out", () => {
  const handlers: Record<string, (...a: unknown[]) => Promise<unknown>> = {};
  beforeAll(() => {
    registerWindowLockHandlers();
    for (const [channel, fn] of mockHandle.mock.calls) handlers[channel as string] = fn as never;
  });
  beforeEach(() => {
    setWindowLocked(false);
    mockPeek.mockReset();
    mockPeek.mockResolvedValue(STORED);
  });
  afterAll(() => setWindowLocked(false));

  const JUNK = [{}, "/Users/someone/secret.db", "https://evil.example.test/?q=1", { path: "/x", query: "select" }];

  it("registers exactly the two channels", () => {
    expect(Object.keys(handlers).sort()).toEqual(["lock:get-state", "lock:sign-out"]);
  });

  it("lock:get-state: the lock flag and the masked e-mail only, whatever the window sends", async () => {
    expect(await handlers["lock:get-state"]({})).toEqual({ locked: false });
    expect(await handlers["lock:get-state"](...JUNK)).toEqual({ locked: false });
    expect(mockPeek).not.toHaveBeenCalled();
    setWindowLocked(true);
    const locked = { locked: true, account: { name: "a***@example.com" } };
    const payload = await handlers["lock:get-state"]({});
    expect(payload).toEqual(locked);
    expect(await handlers["lock:get-state"](...JUNK)).toEqual(locked);
    // What crosses to the window: no full address, no display name, no token.
    for (const secret of ["a@example.com", "Person A", "local-a", '"t"']) {
      expect(JSON.stringify(payload)).not.toContain(secret);
    }
  });

  it("lock:sign-out: only { success }, whatever the window sends", async () => {
    expect(await handlers["lock:sign-out"](...JUNK)).toEqual({ success: false });
    setWindowLocked(true);
    const r = await handlers["lock:sign-out"](...JUNK);
    expect(Object.keys(r as object)).toEqual(["success"]);
  });
});
