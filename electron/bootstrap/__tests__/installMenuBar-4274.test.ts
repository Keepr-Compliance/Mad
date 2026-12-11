/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a: the menu-bar icon's controller, driven by a REAL BackgroundSyncScheduler (fake ports) and the
 * real window-lock state. Electron, the updater and the window helpers are mocked.
 */
import * as path from "path";
import { EventEmitter } from "events";
import { schedulerWorld } from "../../services/backgroundSync/__tests__/helpers/schedulerWorld";

const mockState = {
  trays: [] as MockTray[],
  appListeners: {} as Record<string, Array<(...a: unknown[]) => void>>,
  emptyImage: false,
  scheduler: null as unknown,
  mainWindow: null as null | { isDestroyed: () => boolean; id: string },
};

class MockTray {
  destroyed = false;
  tooltip: string | null = null;
  listeners: Record<string, Array<() => void>> = {};
  popped: { template: MockTray["template"] } | null = null;
  constructor(public image: unknown) {
    mockState.trays.push(this);
  }
  setToolTip(t: string) {
    this.tooltip = t;
  }
  setIgnoreDoubleClickEvents() {}
  on(ev: string, l: () => void) {
    (this.listeners[ev] ??= []).push(l);
  }
  popUpContextMenu(m: { template: MockTray["template"] }) {
    this.popped = m;
  }
  /** The menu the person sees: the icon is clicked and the menu it pops up is read (the menu is built at opening). */
  get template(): Array<{ label?: string; enabled?: boolean; type?: string; click?: () => void }> {
    this.popped = null;
    for (const l of this.listeners["click"] ?? []) l();
    return this.popped ? (this.popped as { template: MockTray["template"] }).template : [];
  }
  destroy() {
    this.destroyed = true;
  }
}

const mockApp = {
  getAppPath: () => path.resolve(__dirname, "../../.."),
  quit: jest.fn(() => {
    for (const ev of ["before-quit", "will-quit"]) for (const l of mockState.appListeners[ev] ?? []) l();
  }),
  exit: jest.fn(),
  on: jest.fn((ev: string, l: (...a: unknown[]) => void) => {
    (mockState.appListeners[ev] ??= []).push(l);
  }),
  setLoginItemSettings: jest.fn(),
  getLoginItemSettings: jest.fn(),
};

jest.mock("electron", () => ({
  app: mockApp,
  Tray: MockTray,
  Menu: { buildFromTemplate: (template: unknown) => ({ template }) },
  nativeImage: {
    createFromBuffer: (buf: Buffer) => ({
      bytes: buf.length,
      reps: [] as unknown[],
      template: false,
      isEmpty: () => mockState.emptyImage,
      addRepresentation(r: unknown) {
        this.reps.push(r);
      },
      setTemplateImage(v: boolean) {
        this.template = v;
      },
    }),
    createEmpty: () => ({ isEmpty: () => true }),
  },
}));

const mockUpdater = new EventEmitter();
jest.mock("electron-updater", () => ({ autoUpdater: mockUpdater }));
jest.mock("../../handlers/cloudSyncHandlers", () => ({ getBackgroundSyncScheduler: () => mockState.scheduler }));
const mockInstallUpdate = jest.fn();
jest.mock("../../handlers/updaterHandlers", () => ({ installDownloadedUpdate: () => mockInstallUpdate() }));
jest.mock("../../services/selfUpdatePolicy", () => ({ isSelfUpdateDisabled: () => false }));
jest.mock("../../services/logService", () => ({ __esModule: true, default: { warn: jest.fn(), info: jest.fn() } }));
const mockBringAppToFront = jest.fn();
jest.mock("../../utils/bringAppToFront", () => ({ bringAppToFront: (w: unknown) => mockBringAppToFront(w) }));
jest.mock("../../windowRegistry", () => ({ getMainWindow: () => mockState.mainWindow }));

import { installMenuBar, resetMenuBarForTests } from "../installMenuBar";
import { setWindowLocked, isWindowLocked } from "../../services/windowLock/lockState";

const realPlatform = process.platform;
function setPlatform(p: string) {
  Object.defineProperty(process, "platform", { value: p, configurable: true });
}

const liveTrays = () => mockState.trays.filter((t) => !t.destroyed);
const tray = () => {
  const live = liveTrays();
  expect(live).toHaveLength(1);
  return live[0];
};
const labels = () => tray().template.filter((i) => i.type !== "separator").map((i) => i.label);
const click = (label: string) => {
  const item = tray().template.find((i) => i.label === label);
  expect(item).toBeDefined();
  item!.click!();
};

let createWindow: jest.Mock;

beforeEach(() => {
  jest.useFakeTimers();
  setPlatform("darwin");
  mockState.trays = [];
  mockState.appListeners = {};
  mockState.emptyImage = false;
  mockState.scheduler = null;
  mockState.mainWindow = { isDestroyed: () => false, id: "main" };
  mockUpdater.removeAllListeners();
  mockApp.quit.mockClear();
  mockApp.on.mockClear();
  mockApp.exit.mockClear();
  mockApp.setLoginItemSettings.mockClear();
  mockInstallUpdate.mockClear();
  mockBringAppToFront.mockClear();
  createWindow = jest.fn();
  resetMenuBarForTests();
  setWindowLocked(false);
});

afterEach(() => {
  setPlatform(realPlatform);
  setWindowLocked(false);
  jest.useRealTimers();
});

/** A real scheduler, installed as the app's scheduler, started; Keepr Cloud on here unless overridden. */
async function world(over: Parameters<typeof schedulerWorld>[0] = {}) {
  const h = schedulerWorld(over);
  mockState.scheduler = h.scheduler;
  await h.scheduler.start();
  await h.settle();
  return h;
}

describe("C-GATE-1: the icon follows the real scheduler's gate", () => {
  it("installed before Keepr Cloud is on: no icon; the icon appears when the gate turns on and goes when it turns off", async () => {
    const h = await world({ row: null });
    installMenuBar({ createWindow });
    expect(liveTrays()).toHaveLength(0);

    h.world.row = { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" };
    await h.reevaluate();
    expect(tray().tooltip).toBe("Keepr");

    await h.onSettings(1);
    expect(labels()[0]).toBe("Checking for new messages every 1 min");

    h.world.row = { enabled: 0, local_confirmed_at: null };
    await h.reevaluate();
    expect(liveTrays()).toHaveLength(0);
  });

  it("sign-out removes the icon", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    tray();
    h.world.session = null;
    h.world.auth = null;
    await h.scheduler.onSessionChanged({ kind: "cleared", userId: null });
    await h.settle();
    expect(liveTrays()).toHaveLength(0);
  });

  it("a paused pass shows the paused line; the status updates after a tick", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    await h.onSettings(5);
    await h.outcome("other_computer");
    expect(labels()[0]).toBe("Paused. Another computer is saving to Keepr Cloud.");
  });
});

describe("the status line follows a pass outcome that leaves the gate unchanged", () => {
  it("paused after a thrown pass, then another computer: the line changes with no tick in between", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    await h.onSettings(5);
    await h.outcome("thrown");
    expect(labels()[0]).toBe("There is a problem. Open Keepr.");
    const ticks = h.texts.run.mock.calls.length;
    await h.outcome("other_computer");
    expect(h.scheduler.getGate().reason).toBe("paused_refused");
    expect(h.texts.run.mock.calls.length).toBe(ticks);
    expect(labels()[0]).toBe("Paused. Another computer is saving to Keepr Cloud.");
  });
});

describe("C-OFF-tray: Keepr Cloud off or not a Mac", () => {
  it("Keepr Cloud off here: no Tray is constructed", async () => {
    await world({ row: null });
    installMenuBar({ createWindow });
    expect(mockState.trays).toHaveLength(0);
  });

  it("on Windows nothing is created or subscribed, even with a scheduler reporting Keepr Cloud on", async () => {
    const h = await world();
    expect(h.scheduler.getGate().sOn).toBe(true);
    setPlatform("win32");
    installMenuBar({ createWindow });
    await h.onSettings(1);
    await h.reevaluate();
    mockUpdater.emit("update-downloaded", {});
    expect(mockState.trays).toHaveLength(0);
    expect(mockUpdater.listenerCount("update-downloaded")).toBe(0);
    expect(mockApp.on).not.toHaveBeenCalledWith("will-quit", expect.anything());
  });

  it("no scheduler installed: nothing", () => {
    installMenuBar({ createWindow });
    expect(mockState.trays).toHaveLength(0);
  });

  it("an empty image: no icon", async () => {
    mockState.emptyImage = true;
    await world();
    installMenuBar({ createWindow });
    expect(mockState.trays).toHaveLength(0);
  });
});

describe("one icon only", () => {
  it("installing twice and gate changes within Keepr Cloud on keep exactly one Tray", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    installMenuBar({ createWindow });
    await h.onSettings(1);
    await h.outcome("other_computer");
    await h.outcome("done");
    await h.onSettings(5);
    setWindowLocked(true);
    setWindowLocked(false);
    expect(mockState.trays).toHaveLength(1);
    expect(liveTrays()).toHaveLength(1);
    // The second install subscribed nothing.
    expect(mockUpdater.listenerCount("update-downloaded")).toBe(1);
    expect(mockApp.on.mock.calls.filter(([ev]) => ev === "will-quit")).toHaveLength(1);
  });

  it("off then on again: the old icon is destroyed before a new one exists", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    h.world.row = null;
    await h.reevaluate();
    h.world.row = { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" };
    await h.reevaluate();
    expect(mockState.trays).toHaveLength(2);
    expect(liveTrays()).toHaveLength(1);
  });

  it("the image is the template image with its 2x representation", async () => {
    await world();
    installMenuBar({ createWindow });
    const image = tray().image as { bytes: number; reps: Array<{ scaleFactor: number }>; template: boolean };
    expect(image.bytes).toBeGreaterThan(0);
    expect(image.template).toBe(true);
    expect(image.reps.map((r) => r.scaleFactor)).toEqual([2]);
  });
});

describe("after quit the icon is not created again", () => {
  const emptyTexts = {
    available: true,
    skipped: null,
    stored: 0,
    storedRows: { messageIds: [], emailIds: [] },
    ranFullWalk: false,
    cancelled: false,
    batchFilled: false,
    heldEscalation: false,
  };

  it("a check that was running at quit finishes after will-quit: one icon was ever created, none exists", async () => {
    const h = await world();
    mockApp.on("will-quit", () => h.scheduler.stop());
    installMenuBar({ createWindow });
    await h.onSettings(15);
    let release: () => void = () => undefined;
    h.texts.run.mockImplementationOnce(() => new Promise((resolve) => (release = () => resolve(emptyTexts))));
    expect(h.scheduler.checkNow()).toEqual({ started: true });
    await h.settle();
    click("Quit Keepr");
    expect(liveTrays()).toHaveLength(0);
    release();
    await h.settle();
    expect(mockState.trays).toHaveLength(1);
    expect(liveTrays()).toHaveLength(0);
  });

  it("an upload pass result arrives after will-quit: one icon was ever created, none exists", async () => {
    const h = await world();
    mockApp.on("will-quit", () => h.scheduler.stop());
    installMenuBar({ createWindow });
    await h.onSettings(15);
    click("Quit Keepr");
    expect(liveTrays()).toHaveLength(0);
    await h.outcome("done");
    await h.outcome("other_computer");
    expect(mockState.trays).toHaveLength(1);
    expect(liveTrays()).toHaveLength(0);
  });
});

describe("C-TRAY-2: the actions", () => {
  it("Open Keepr shows the existing main window", async () => {
    await world();
    installMenuBar({ createWindow });
    click("Open Keepr");
    expect(mockBringAppToFront).toHaveBeenCalledWith(mockState.mainWindow);
    expect(createWindow).not.toHaveBeenCalled();
  });

  it("Open Keepr with no main window creates it", async () => {
    await world();
    mockState.mainWindow = null;
    installMenuBar({ createWindow });
    click("Open Keepr");
    expect(createWindow).toHaveBeenCalledTimes(1);
    expect(mockBringAppToFront).not.toHaveBeenCalled();
  });

  it("Quit Keepr is app.quit(); the scheduler's quit wiring then stops it, and the icon goes at will-quit", async () => {
    const h = await world();
    // The same wiring installCloudSync registers (pinned by cloudSyncHandlers.backgroundSync-4274).
    mockApp.on("will-quit", () => h.scheduler.stop());
    installMenuBar({ createWindow });
    await h.onSettings(1);
    click("Quit Keepr");
    expect(mockApp.quit).toHaveBeenCalledTimes(1);
    expect(mockApp.exit).not.toHaveBeenCalled();
    expect(h.scheduler.checkNow()).toEqual({ started: false, reason: "stopped" });
    expect(liveTrays()).toHaveLength(0);
  });

  it("Check now runs one check", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    await h.onSettings(15);
    const before = h.texts.run.mock.calls.length;
    click("Check now");
    await h.settle();
    expect(h.texts.run.mock.calls.length).toBe(before + 1);
  });

  it("Restart to update appears after a download and installs through the updater's install path", async () => {
    await world();
    installMenuBar({ createWindow });
    expect(labels()).not.toContain("Restart to update");
    mockUpdater.emit("update-downloaded", { version: "9.9.9" });
    click("Restart to update");
    expect(mockInstallUpdate).toHaveBeenCalledTimes(1);
  });
});

describe("while the window is locked", () => {
  it("the menu shows the locked line, Open and Quit only, and follows the lock both ways", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    await h.onSettings(1);
    mockUpdater.emit("update-downloaded", {});
    setWindowLocked(true);
    expect(labels()).toEqual(["Locked. Still saving in the background.", "Open Keepr", "Quit Keepr"]);
    setWindowLocked(false);
    expect(labels()[0]).toBe("Checking for new messages every 1 min");
  });

  it("Open Keepr only shows the window and leaves the lock set", async () => {
    await world();
    installMenuBar({ createWindow });
    setWindowLocked(true);
    click("Open Keepr");
    expect(mockBringAppToFront).toHaveBeenCalledWith(mockState.mainWindow);
    expect(createWindow).not.toHaveBeenCalled();
    expect(isWindowLocked()).toBe(true);
  });

  it("an item from a menu built before the lock does nothing but Open and Quit", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    await h.onSettings(15);
    mockUpdater.emit("update-downloaded", {});
    const stale = [...tray().template];
    // Locking rebuilds the menu; the stale items' click handlers are still callable.
    setWindowLocked(true);
    const before = h.texts.run.mock.calls.length;
    stale.find((i) => i.label === "Check now")!.click!();
    stale.find((i) => i.label === "Restart to update")!.click!();
    await h.settle();
    expect(h.texts.run.mock.calls.length).toBe(before);
    expect(mockInstallUpdate).not.toHaveBeenCalled();
  });
});

describe("login items", () => {
  it("nothing here registers or reads a login item", async () => {
    const h = await world();
    installMenuBar({ createWindow });
    await h.onSettings(1);
    for (const label of ["Check now", "Open Keepr"]) click(label);
    setWindowLocked(true);
    click("Quit Keepr");
    expect(mockApp.setLoginItemSettings).not.toHaveBeenCalled();
    expect(mockApp.getLoginItemSettings).not.toHaveBeenCalled();
  });
});
