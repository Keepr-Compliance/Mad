/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): `lockWindow`, the one production setter of the lock.
 *
 * W1  order: the lock is set BEFORE any window is touched (no moment where
 *     content is removed while requests are still served), the reload is
 *     issued before the marker write starts, and the marker is written last.
 * W2  every visible window other than main is closed; a hidden export window
 *     and the main window are not.
 * W3  the main window reloads once; its back/forward history is cleared when
 *     the reload has loaded.
 * W4  both interactive-wait lanes are cancelled.
 * W5  idempotent: a second call while locked changes nothing (no second reload).
 * W6  a failed marker write keeps the lock (in memory) and reports it.
 * W7  no window: locked, marker written.
 * W8  the menu bar's subscription (`onWindowLockChange`) hears the lock.
 * W9  it never signs out or clears the session (only the marker is written).
 */
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
const mockReport = jest.fn();
jest.mock("../lockEntry", () => ({ reportWindowLockEntry: () => mockReport() }));
jest.mock("../ipcLockGate", () => ({ resetIpcLockRefusalLog: jest.fn() }));

import { isWindowLocked, onWindowLockChange, setWindowLocked } from "../lockState";
import { lockWindow, windowLockMarkerPersisted, windowLockReason, type LockableWindow, type LockWindowDeps } from "../lockWindow";

type Win = LockableWindow & { closed: number; reloads: number; finishLoad: () => void; historyCleared: number; name: string };

const events: string[] = [];

function makeWindow(name: string, visible: boolean): Win {
  let onLoad: (() => void) | null = null;
  const win: Win = {
    name,
    closed: 0,
    reloads: 0,
    historyCleared: 0,
    finishLoad: () => onLoad?.(),
    isDestroyed: () => false,
    isVisible: () => visible,
    close: () => {
      win.closed += 1;
      events.push(`close:${name}:locked=${isWindowLocked()}`);
    },
    webContents: {
      reload: () => {
        win.reloads += 1;
        events.push(`reload:${name}:locked=${isWindowLocked()}`);
      },
      once: (_e: "did-finish-load", listener: () => void) => {
        onLoad = listener;
      },
      navigationHistory: {
        clear: () => {
          win.historyCleared += 1;
        },
      },
    },
  };
  return win;
}

function deps(over: Partial<LockWindowDeps> = {}, wins?: { main: Win | null; all: Win[] }): LockWindowDeps & { waits: number; markers: unknown[] } {
  const d = {
    waits: 0,
    markers: [] as unknown[],
    mainWindow: () => wins?.main ?? null,
    allWindows: () => wins?.all ?? [],
    cancelInteractiveWaits: () => {
      d.waits += 1;
      events.push(`waits:locked=${isWindowLocked()}`);
    },
    persistMarker: async (marker: unknown) => {
      d.markers.push(marker);
      events.push(`marker:locked=${isWindowLocked()}`);
      return true;
    },
    now: () => 1_000_000,
    ...over,
  };
  return d;
}

beforeEach(() => {
  events.length = 0;
  mockReport.mockClear();
  setWindowLocked(false);
});
afterAll(() => setWindowLocked(false));

it("W1 the lock is set first; the reload is issued before the marker; the marker is last", async () => {
  const main = makeWindow("main", true);
  const child = makeWindow("child", true);
  const unsub = onWindowLockChange((s) => events.push(`listener:locked=${s.locked}`));
  await lockWindow("idle", deps({}, { main, all: [main, child] }));
  unsub();
  expect(events[0]).toBe("listener:locked=true");
  expect(events).toEqual([
    "listener:locked=true",
    "close:child:locked=true",
    "waits:locked=true",
    "reload:main:locked=true",
    "marker:locked=true",
  ]);
  expect(mockReport).toHaveBeenCalledTimes(1);
});

it("W2 visible windows other than main close; a hidden export window and main do not", async () => {
  const main = makeWindow("main", true);
  const popup = makeWindow("popup", true);
  const exportWin = makeWindow("export", false);
  await lockWindow("idle", deps({}, { main, all: [main, popup, exportWin] }));
  expect(popup.closed).toBe(1);
  expect(exportWin.closed).toBe(0);
  expect(main.closed).toBe(0);
});

it("W3 the main window reloads once; history is cleared after the reload loaded", async () => {
  const main = makeWindow("main", true);
  await lockWindow("day", deps({}, { main, all: [main] }));
  expect(main.reloads).toBe(1);
  expect(main.historyCleared).toBe(0);
  main.finishLoad();
  expect(main.historyCleared).toBe(1);
});

it("W4 both wait lanes are cancelled", async () => {
  const d = deps();
  await lockWindow("idle", d);
  expect(d.waits).toBe(1);
});

it("W5 a second call while locked does nothing", async () => {
  const main = makeWindow("main", true);
  const d = deps({}, { main, all: [main] });
  expect(await lockWindow("idle", d)).toBe(true);
  expect(await lockWindow("day", d)).toBe(false);
  expect(main.reloads).toBe(1);
  expect(d.markers).toHaveLength(1);
  expect(windowLockReason()).toBe("idle");
});

it("W6 a failed marker write keeps the lock", async () => {
  await lockWindow("idle", deps({ persistMarker: async () => false }));
  expect(isWindowLocked()).toBe(true);
  expect(windowLockMarkerPersisted()).toBe(false);
  setWindowLocked(false);
  await lockWindow("idle", deps({ persistMarker: async () => { throw new Error("disk"); } }));
  expect(isWindowLocked()).toBe(true);
});

it("W7 no window: locked and the marker written with the reason and the hold flag", async () => {
  const d = deps();
  await lockWindow("day", d);
  expect(isWindowLocked()).toBe(true);
  expect(windowLockMarkerPersisted()).toBe(true);
  expect(d.markers).toEqual([{ lockedAt: 1_000_000, lockReason: "day", backgroundHold: true }]);
});

it("W8/W9 the change is announced; nothing but the marker is written", async () => {
  const seen: boolean[] = [];
  const unsub = onWindowLockChange((s) => seen.push(s.locked));
  const d = deps();
  await lockWindow("idle", d);
  unsub();
  expect(seen).toEqual([true]);
  expect(Object.keys(d.markers[0] as object).sort()).toEqual(["backgroundHold", "lockReason", "lockedAt"]);
});
