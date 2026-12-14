/**
 * BACKLOG-4274 PR-C (M8) — the preload bridges send the launch-sync origin only when it is "auto".
 *
 * A person's call (no origin) must cross to main with today's exact arguments, so main runs the person's own
 * import; only the automatic sync's call adds "auto". The REAL bridges, with `ipcRenderer.invoke` recorded.
 */
const invoke = jest.fn(async () => ({ success: true }));

jest.mock("electron", () => ({
  ipcRenderer: {
    invoke: (...a: unknown[]) => (invoke as unknown as (...x: unknown[]) => unknown)(...a),
    send: jest.fn(),
    on: jest.fn(),
    removeListener: jest.fn(),
  },
}));

import { messageBridge } from "../preload/messageBridge";
import { transactionBridge } from "../preload/transactionBridge";

beforeEach(() => invoke.mockClear());

describe("launch-sync origin across the preload bridges (BACKLOG-4274 PR-C)", () => {
  it("importMacOSMessages: no origin → today's arguments; 'auto' → appended", async () => {
    await messageBridge.importMacOSMessages("user-pc");
    await messageBridge.importMacOSMessages("user-pc", true);
    await messageBridge.importMacOSMessages("user-pc", false, "auto");
    expect(invoke.mock.calls).toEqual([
      ["messages:import-macos", "user-pc", false],
      ["messages:import-macos", "user-pc", true],
      ["messages:import-macos", "user-pc", false, "auto"],
    ]);
  });

  it("precacheEmails: no origin → today's arguments; 'auto' → appended", async () => {
    await transactionBridge.precacheEmails("user-pc");
    await transactionBridge.precacheEmails("user-pc", true);
    await transactionBridge.precacheEmails("user-pc", false, "auto");
    expect(invoke.mock.calls).toEqual([
      ["emails:precache", "user-pc", false],
      ["emails:precache", "user-pc", true],
      ["emails:precache", "user-pc", false, "auto"],
    ]);
  });
});
