/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L1): the main window's push filter (C-DOOR-3) and its
 * window-open handler (MF-1, the L1 part).
 */
import { attachMainWindowLockGuards, droppedPushCounts, externalUrlFor, resetDroppedPushLog, type GuardedWindow } from "../mainWindowGuards";
import { sendToMainWindow, setMainWindow } from "../../../windowRegistry";
import type { BrowserWindow } from "electron";

type OpenHandler = (details: { url: string }) => { action: string };

function fakeWindow(): { win: GuardedWindow & { isDestroyed: () => boolean }; delivered: Array<[string, unknown[]]>; openHandler: () => OpenHandler } {
  const delivered: Array<[string, unknown[]]> = [];
  let handler: OpenHandler | null = null;
  const win = {
    isDestroyed: () => false,
    webContents: {
      send: (channel: string, ...args: unknown[]) => {
        delivered.push([channel, args]);
      },
      setWindowOpenHandler: (h: OpenHandler) => {
        handler = h;
      },
    },
  };
  return { win: win as unknown as GuardedWindow & { isDestroyed: () => boolean }, delivered, openHandler: () => handler! };
}

let locked = false;
const lines: string[] = [];
const openExternal = jest.fn();
const deps = { isLocked: () => locked, openExternal, log: (l: string) => lines.push(l) };

beforeEach(() => {
  locked = false;
  lines.length = 0;
  openExternal.mockReset();
  resetDroppedPushLog();
});

describe("C-DOOR-3: pushes while locked", () => {
  it("unlocked: every push is delivered unchanged", () => {
    const { win, delivered } = fakeWindow();
    attachMainWindowLockGuards(win, deps);
    win.webContents.send("sync:progress", { a: 1 });
    win.webContents.send("device:tools-missing");
    expect(delivered).toEqual([
      ["sync:progress", [{ a: 1 }]],
      ["device:tools-missing", []],
    ]);
  });

  it("locked: a refused push through sendToMainWindow does not reach the window; an allowed push does", () => {
    const { win, delivered } = fakeWindow();
    attachMainWindowLockGuards(win, deps);
    setMainWindow(win as unknown as BrowserWindow);
    try {
      locked = true;
      sendToMainWindow("sync:progress", { device: "SECRET-PAYLOAD" });
      win.webContents.send("cloud-todos:changed");
      sendToMainWindow("update-available", { version: "9.9.9" });
      expect(delivered).toEqual([["update-available", [{ version: "9.9.9" }]]]);
    } finally {
      setMainWindow(null);
    }
  });

  it("an unknown push channel is dropped while locked", () => {
    const { win, delivered } = fakeWindow();
    attachMainWindowLockGuards(win, deps);
    locked = true;
    win.webContents.send("brand-new:push");
    expect(delivered).toEqual([]);
  });

  it("drops are logged once per channel, by name only, then counted", () => {
    const { win } = fakeWindow();
    attachMainWindowLockGuards(win, deps);
    locked = true;
    for (let i = 0; i < 3; i += 1) win.webContents.send("sync:progress", "SECRET-PAYLOAD");
    expect(lines.filter((l) => l.includes("push dropped"))).toHaveLength(1);
    expect(lines.join("\n")).not.toContain("SECRET-PAYLOAD");
    expect(droppedPushCounts().get("sync:progress")).toBe(2);
  });

  it("attaching twice filters once (the original send is not wrapped twice)", () => {
    const { win, delivered } = fakeWindow();
    attachMainWindowLockGuards(win, deps);
    attachMainWindowLockGuards(win, deps);
    win.webContents.send("sync:progress");
    expect(delivered).toHaveLength(1);
  });
});

describe("MF-1 (L1 part): the window-open handler", () => {
  it.each([
    ["https://www.keeprcompliance.com/legal#terms", true],
    ["http://example.com/x", true],
    ["mailto:someone@example.com", true],
    ["", false],
    ["about:blank", false],
    ["javascript:alert(1)", false],
    ["file:///etc/passwd", false],
    ["keepr://callback?x=1", false],
    ["data:text/html,<b>x</b>", false],
    ["https://" + "a".repeat(2100), false],
  ])("%s → denied; opened in the browser: %s", (url, external) => {
    const { win, openHandler } = fakeWindow();
    attachMainWindowLockGuards(win, deps);
    expect(openHandler()({ url })).toEqual({ action: "deny" });
    if (external) expect(openExternal).toHaveBeenCalledWith(url);
    else expect(openExternal).not.toHaveBeenCalled();
  });

  it("a failing browser open still denies the child window", () => {
    const { win, openHandler } = fakeWindow();
    openExternal.mockImplementation(() => {
      throw new Error("no browser");
    });
    attachMainWindowLockGuards(win, deps);
    expect(openHandler()({ url: "https://example.com" })).toEqual({ action: "deny" });
  });

  it("externalUrlFor rejects non-strings", () => {
    expect(externalUrlFor(undefined)).toBeNull();
    expect(externalUrlFor(42)).toBeNull();
  });
});
