/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a PR B: the "open at login" item in the menu-bar menu (owner row 78d6392d), driven by a REAL
 * BackgroundSyncScheduler and the real window-lock state, with the login-item controller installed over a fake login
 * item. Electron is mocked; nothing here reaches macOS.
 */
import * as path from "path";
import { EventEmitter } from "events";
import { schedulerWorld } from "../../services/backgroundSync/__tests__/helpers/schedulerWorld";

type Item = { id?: string; label?: string; enabled?: boolean; type?: string; checked?: boolean; click?: (self?: Item) => void };
/** As Electron does for a checkbox: toggle `checked`, then call click with the item. */
const electronClick = (i: Item) => {
  i.checked = !i.checked;
  i.click!(i);
};
const mockState = {
  trays: [] as MockTray[],
  appListeners: {} as Record<string, Array<(...a: unknown[]) => void>>,
  scheduler: null as unknown,
};

class MockMenu {
  handlers: Record<string, Array<() => void>> = {};
  constructor(public template: Item[]) {}
  on(ev: string, l: () => void) {
    (this.handlers[ev] ??= []).push(l);
  }
  getMenuItemById(id: string) {
    return this.template.find((i) => i.id === id) ?? null;
  }
  show() {
    for (const l of this.handlers["menu-will-show"] ?? []) l();
  }
}

const LABEL = "Open Keepr at login";
const tickOf = (m: MockMenu) => m.template.find((i) => i.label === LABEL)?.checked;

/**
 * The icon. `drawn` is the tick the person SEES: macOS draws the menu from the item as it is when it is shown, and a
 * write to the item during menu-will-show did not reach the drawing on the owner's signed build (BACKLOG-4274 row
 * 89922a85), so the drawing is taken before any menu-will-show listener runs.
 */
class MockTray {
  destroyed = false;
  menu: MockMenu | null = null;
  /** A menu set on the icon in advance (setContextMenu): macOS opens it on a click with no click event. */
  preset: MockMenu | null = null;
  drawn: boolean | undefined = undefined;
  listeners: Record<string, Array<() => void>> = {};
  popUps = 0;
  presets = 0;
  constructor(public image: unknown) {
    mockState.trays.push(this);
  }
  setToolTip() {}
  setIgnoreDoubleClickEvents() {}
  on(ev: string, l: () => void) {
    (this.listeners[ev] ??= []).push(l);
  }
  setContextMenu(m: MockMenu) {
    this.presets++;
    this.preset = m;
  }
  popUpContextMenu(m: MockMenu) {
    this.popUps++;
    this.show(m);
  }
  show(m: MockMenu) {
    this.menu = m;
    this.drawn = tickOf(m);
    m.show();
  }
  /** The person clicks the icon. */
  open(): MockMenu {
    this.menu = null;
    if (this.preset) this.show(this.preset);
    else for (const l of this.listeners["click"] ?? []) l();
    return this.menu!;
  }
  destroy() {
    this.destroyed = true;
  }
}

const mockApp = {
  getAppPath: () => path.resolve(__dirname, "../../.."),
  isPackaged: false,
  getPath: () => "/unused",
  quit: jest.fn(),
  on: jest.fn((ev: string, l: (...a: unknown[]) => void) => {
    (mockState.appListeners[ev] ??= []).push(l);
  }),
  setLoginItemSettings: jest.fn(),
  getLoginItemSettings: jest.fn(),
};

jest.mock("electron", () => ({
  app: mockApp,
  Tray: MockTray,
  Menu: { buildFromTemplate: (template: Item[]) => new MockMenu(template) },
  nativeImage: {
    createFromBuffer: () => ({ isEmpty: () => false, addRepresentation() {}, setTemplateImage() {} }),
    createEmpty: () => ({ isEmpty: () => true }),
  },
}));
jest.mock("electron-updater", () => ({ autoUpdater: new EventEmitter() }));
jest.mock("../../handlers/cloudSyncHandlers", () => ({ getBackgroundSyncScheduler: () => mockState.scheduler }));
jest.mock("../../handlers/updaterHandlers", () => ({ installDownloadedUpdate: jest.fn() }));
jest.mock("../../services/selfUpdatePolicy", () => ({ isSelfUpdateDisabled: () => false }));
jest.mock("../../services/logService", () => ({ __esModule: true, default: { warn: jest.fn(), info: jest.fn() } }));
jest.mock("../../utils/bringAppToFront", () => ({ bringAppToFront: jest.fn() }));
jest.mock("../../windowRegistry", () => ({ getMainWindow: () => null }));

import { installMenuBar, resetMenuBarForTests } from "../installMenuBar";
import { installLoginItemWith, resetLoginItemForTests, type LoginItemControllerDeps } from "../installLoginItem";
import { isWindowLocked, onWindowLockChange, setWindowLocked } from "../../services/windowLock/lockState";

const live = () => mockState.trays.filter((t) => !t.destroyed);
const icon = () => {
  const l = live();
  expect(l).toHaveLength(1);
  return l[0];
};
/** Opens the menu as the person does (a click on the icon) and returns what opened. */
const menu = () => icon().open();
const item = () => menu().template.find((i) => i.label === LABEL);

async function world(over: Parameters<typeof schedulerWorld>[0] = {}) {
  const h = schedulerWorld(over);
  mockState.scheduler = h.scheduler;
  await h.scheduler.start();
  await h.settle();
  return h;
}

function controller(h: Awaited<ReturnType<typeof world>>, init: { answer?: "yes" | "no" | null; available?: boolean; ask?: () => Promise<boolean | null> } = {}) {
  const state = { on: false, answer: (init.answer === undefined ? "no" : init.answer) as "yes" | "no" | null, available: init.available ?? true };
  const turnedOn = new Set<(e: { userId: string }) => void>();
  const d: LoginItemControllerDeps = {
    platform: "darwin",
    service: {
      onCloudSyncLocalOff: () => () => undefined,
      onPassOutcome: () => () => undefined,
      onTurnedOnHere: (l) => {
        turnedOn.add(l);
        return () => turnedOn.delete(l);
      },
    },
    gate: () => h.scheduler.getStatus().gate,
    onGateChanged: (l) => h.scheduler.onGateChanged(l),
    sessionUser: async () => h.world.session?.userId ?? null,
    cloudOffHereForSessionUser: async () => null,
    isQuitting: () => false,
    isLocked: isWindowLocked,
    onLockChange: onWindowLockChange,
    windowVisible: () => true,
    onWindowShown: () => () => undefined,
    ask: jest.fn(init.ask ?? (async () => true)),
    readAnswer: () => state.answer,
    recordAnswer: jest.fn((a: "yes" | "no" | null) => {
      state.answer = a;
    }),
    loginItem: {
      available: () => state.available,
      read: jest.fn(() =>
        state.available
          ? { on: state.on, status: state.on ? ("enabled" as const) : ("not-registered" as const), port: "real" as const }
          : { on: false, status: "unavailable" as const, port: "none" as const },
      ),
      set: jest.fn((on: boolean) => {
        state.on = on;
        return { on, status: on ? ("enabled" as const) : ("not-registered" as const), port: "real" as const };
      }),
      removeKeeprAdded: jest.fn(() => false),
      logAtStart: jest.fn(),
    },
  };
  installLoginItemWith(d);
  return { d, state, turnedOn };
}

const realPlatform = process.platform;
beforeEach(() => {
  jest.useFakeTimers();
  Object.defineProperty(process, "platform", { value: "darwin", configurable: true });
  mockState.trays = [];
  mockState.appListeners = {};
  mockState.scheduler = null;
  resetMenuBarForTests();
  resetLoginItemForTests();
  setWindowLocked(false);
});
afterEach(() => {
  Object.defineProperty(process, "platform", { value: realPlatform, configurable: true });
  setWindowLocked(false);
  jest.useRealTimers();
});

describe("the menu-bar item", () => {
  it("Keepr Cloud on, unlocked: a checkbox item that shows what the system says", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    await h.onSettings(5);
    expect(item()).toMatchObject({ id: "open-at-login", type: "checkbox", checked: false, enabled: true });
    c.state.on = true;
    await h.outcome("done"); // a status event (pass outcome) rebuilds the menu
    expect(item()!.checked).toBe(true);
  });

  it("a click switches it on, then off; the menu is rebuilt with the system's answer", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    electronClick(item()!);
    await h.settle();
    expect(c.d.loginItem.set).toHaveBeenLastCalledWith(true, h.world.session!.userId);
    expect(item()!.checked).toBe(true);
    electronClick(item()!);
    await h.settle();
    expect(c.d.loginItem.set).toHaveBeenLastCalledWith(false, null);
    expect(item()!.checked).toBe(false);
  });

  it("when the menu opens, the checkbox is re-read (changed in System Settings since the last refresh)", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    expect(item()!.checked).toBe(false);
    c.state.on = true;
    expect(item()!.checked).toBe(true);
    expect(icon().drawn).toBe(true);
  });

  it("locked: the item is not in the menu (Open and Quit only)", async () => {
    const h = await world();
    controller(h);
    installMenuBar({ createWindow: jest.fn() });
    expect(item()).toBeDefined();
    setWindowLocked(true);
    expect(item()).toBeUndefined();
    expect(menu().template.filter((i) => i.type !== "separator").map((i) => i.label)).toEqual([
      "Locked. Still saving in the background.",
      "Open Keepr",
      "Quit Keepr",
    ]);
  });

  it("a menu built before the window locked: its click changes nothing", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    const stale = item()!;
    setWindowLocked(true);
    electronClick(stale);
    await h.settle();
    expect(c.d.loginItem.set).not.toHaveBeenCalled();
  });

  it("C2: a tick drawn on, removed in System Settings, unticked by the person → switched OFF, then re-read", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    electronClick(item()!); // on
    await h.settle();
    const ticked = item()!;
    expect(ticked.checked).toBe(true);
    c.state.on = false; // removed in System Settings; the open menu still shows a tick
    electronClick(ticked); // the person unticks
    await h.settle();
    expect(c.d.loginItem.set).toHaveBeenLastCalledWith(false, null);
    expect(c.state.on).toBe(false);
    expect(item()!.checked).toBe(false);
  });

  it("F1: removed in System Settings, the FIRST opening draws it unticked; added back, the next opening draws it ticked", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    electronClick(item()!); // on
    await h.settle();
    menu();
    expect(icon().drawn).toBe(true);
    c.state.on = false; // minus button in System Settings; nothing in Keepr hears it
    menu();
    expect(icon().drawn).toBe(false);
    c.state.on = true; // added back in System Settings
    menu();
    expect(icon().drawn).toBe(true);
  });

  it("F1 (the owner's step 16): removed in System Settings, menu opened, line clicked → the setter gets the opposite of what was drawn, never the drawn value", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    electronClick(item()!); // on
    await h.settle();
    c.state.on = false;
    const shown = item()!;
    const seen = icon().drawn;
    (c.d.loginItem.set as jest.Mock).mockClear();
    electronClick(shown);
    await h.settle();
    expect(c.d.loginItem.set).toHaveBeenCalledTimes(1);
    expect((c.d.loginItem.set as jest.Mock).mock.calls[0][0]).toBe(!seen);
    expect(seen).toBe(false); // and what was drawn is the truth
  });

  it("F1: the line is drawn ticked, the item is removed in System Settings while the menu is open (70 s), click → set(false), never set(true)", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    electronClick(item()!); // on
    await h.settle();
    const shown = item()!;
    expect(icon().drawn).toBe(true);
    c.state.on = false; // removed while the menu is up
    jest.advanceTimersByTime(70_000); // the menu stays open; a refresh of any kind may run meanwhile
    await h.settle();
    (c.d.loginItem.set as jest.Mock).mockClear();
    electronClick(shown);
    await h.settle();
    expect(c.d.loginItem.set).toHaveBeenCalledTimes(1);
    expect(c.d.loginItem.set).toHaveBeenCalledWith(false, null);
    expect(c.d.loginItem.set).not.toHaveBeenCalledWith(true, expect.anything());
    expect(c.state.on).toBe(false);
    menu(); // after the click the next opening shows the real state
    expect(icon().drawn).toBe(false);
  });

  it("F1: the drawn item's model is rewritten after drawing (as a refresh would) → the click still acts on the drawn tick", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    electronClick(item()!); // on
    await h.settle();
    const shown = item()!;
    expect(icon().drawn).toBe(true);
    c.state.on = false;
    shown.checked = false; // a model refresh that does not reach the drawing
    (c.d.loginItem.set as jest.Mock).mockClear();
    electronClick(shown); // Electron toggles the model (false → true) before the click
    await h.settle();
    expect(c.d.loginItem.set).toHaveBeenCalledTimes(1);
    expect(c.d.loginItem.set).toHaveBeenCalledWith(false, null);
    expect(c.state.on).toBe(false);
  });

  it("F1 mirror: drawn unticked, added back in System Settings meanwhile (model refreshed) → click → set(true)", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    const shown = item()!;
    expect(icon().drawn).toBe(false);
    c.state.on = true;
    shown.checked = true;
    electronClick(shown);
    await h.settle();
    expect(c.d.loginItem.set).toHaveBeenCalledTimes(1);
    expect(c.d.loginItem.set).toHaveBeenCalledWith(true, h.world.session!.userId);
    menu();
    expect(icon().drawn).toBe(true);
  });

  it("F1: status changes while the menu is open replace nothing: no menu is set in advance, one menu per opening", async () => {
    const h = await world();
    controller(h);
    installMenuBar({ createWindow: jest.fn() });
    const t = icon();
    t.open();
    await h.outcome("done");
    await h.onSettings(5);
    expect(t.presets).toBe(0);
    expect(t.popUps).toBe(1);
  });

  it("a click with no item passed (not how Electron calls it) does nothing", async () => {
    const h = await world();
    const c = controller(h);
    installMenuBar({ createWindow: jest.fn() });
    item()!.click!();
    await h.settle();
    expect(c.d.loginItem.set).not.toHaveBeenCalled();
  });

  it("no controller installed (as in PR A): no item", async () => {
    const h = await world();
    void h;
    installMenuBar({ createWindow: jest.fn() });
    expect(item()).toBeUndefined();
  });

  it("Keepr Cloud off here: no icon, so no item", async () => {
    const h = await world({ row: null });
    controller(h);
    installMenuBar({ createWindow: jest.fn() });
    expect(live()).toHaveLength(0);
  });

  it("after yes to the question the menu shows it on, without a tick (REAL gate turning on)", async () => {
    const h = await world({ row: null });
    const c = controller(h, { answer: null });
    installMenuBar({ createWindow: jest.fn() });
    expect(live()).toHaveLength(0);
    h.world.row = { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" };
    await h.reevaluate();
    await h.settle();
    expect(c.d.ask).toHaveBeenCalledTimes(1);
    expect(c.d.loginItem.set).toHaveBeenCalledWith(true, h.world.session!.userId);
    expect(item()!.checked).toBe(true);
  });

  it("the question with the REAL gate: Keepr Cloud turned off before the answer → nothing switched on", async () => {
    const h = await world();
    let answer!: (v: boolean) => void;
    const c = controller(h, { answer: null, ask: () => new Promise<boolean>((r) => (answer = r)) });
    await h.settle();
    expect(c.d.ask).toHaveBeenCalledTimes(1);
    h.world.row = { enabled: 0, local_confirmed_at: null };
    await h.reevaluate();
    expect(h.scheduler.getStatus().gate.sOn).toBe(false);
    answer(true);
    await h.settle();
    expect(c.d.loginItem.set).not.toHaveBeenCalled();
  });

  it("must-fix 2: a copy that cannot register the item has no item in the menu", async () => {
    const h = await world();
    controller(h, { available: false });
    installMenuBar({ createWindow: jest.fn() });
    expect(live()).toHaveLength(1);
    expect(item()).toBeUndefined();
  });
});
