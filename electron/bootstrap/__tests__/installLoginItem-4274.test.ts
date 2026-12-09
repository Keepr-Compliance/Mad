/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a PR B: the "open at login" controller — the question at turn-on (owner row 684f143e), the
 * menu switch (row 78d6392d), and the removal paths (review MF-5). The service hooks are a fake emitter with the
 * service's own event shapes (ports.ts:122-127, cloudSyncService onTurnedOnHere); the window lock is the REAL
 * lockState. The login item itself is a fake: nothing here reaches macOS.
 */
jest.mock("electron", () => ({ app: { isPackaged: false, getPath: () => "/unused" } }));
jest.mock("../../services/logService", () => ({ __esModule: true, default: { warn: jest.fn(), info: jest.fn() } }));

import {
  cloudOffHereByRow,
  installActivateTimingLog,
  installLoginItemWith,
  onOpenAtLoginChanged,
  openAtLoginForMenu,
  resetLoginItemForTests,
  toggleOpenAtLoginFromMenu,
  type LoginItemControllerDeps,
} from "../installLoginItem";
import type { CloudSyncLocalOffEvent, PassOutcomeEvent } from "../../services/backgroundSync/ports";
import type { GateState } from "../../types/ipc/window-api-background-sync";
import { isWindowLocked, onWindowLockChange, setWindowLocked } from "../../services/windowLock/lockState";

const ON: GateState = { sOn: true, sRun: true, reason: "running" };
const OFF: GateState = { sOn: false, sRun: false, reason: "cloud_off_here" };
const USER = "user-a";

const flush = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
};

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

function world(over: Partial<LoginItemControllerDeps> = {}) {
  const listeners = {
    localOff: new Set<(e: CloudSyncLocalOffEvent) => void>(),
    outcome: new Set<(e: PassOutcomeEvent) => void>(),
    turnedOn: new Set<(e: { userId: string }) => void>(),
  };
  const sub = <T>(set: Set<T>) => (l: T) => {
    set.add(l);
    return () => set.delete(l);
  };
  const state = { gate: ON as GateState | null, user: USER as string | null, quitting: false, asked: null as null | "yes" | "no", on: false, cloudOff: false };
  const answers: Array<ReturnType<typeof deferred<boolean | null>>> = [];
  const order: string[] = [];
  const d: LoginItemControllerDeps = {
    platform: "darwin",
    service: {
      onCloudSyncLocalOff: sub(listeners.localOff),
      onPassOutcome: sub(listeners.outcome),
      onTurnedOnHere: sub(listeners.turnedOn),
    },
    gate: () => state.gate,
    sessionUser: async () => state.user,
    cloudOffHereForSessionUser: jest.fn(async () => state.cloudOff),
    isQuitting: () => state.quitting,
    isLocked: isWindowLocked,
    onLockChange: onWindowLockChange,
    ask: jest.fn(() => {
      order.push("ask");
      const a = deferred<boolean | null>();
      answers.push(a);
      return a.promise;
    }),
    hasAsked: () => state.asked !== null,
    recordAsked: jest.fn((answer: "yes" | "no") => {
      order.push(`record:${answer}`);
      state.asked = answer;
    }),
    loginItem: {
      read: jest.fn(() => ({ on: state.on, status: state.on ? ("enabled" as const) : ("not-registered" as const), port: "recording" as const })),
      set: jest.fn((on: boolean) => {
        order.push(`set:${on}`);
        state.on = on;
        return { on, status: on ? ("enabled" as const) : ("not-registered" as const), port: "recording" as const };
      }),
      removeKeeprAdded: jest.fn(),
      logAtStart: jest.fn(),
    },
    ...over,
  };
  installLoginItemWith(d);
  const emit = {
    turnedOn: async (userId = USER) => {
      for (const l of [...listeners.turnedOn]) l({ userId });
      await flush();
    },
    localOff: async (e: CloudSyncLocalOffEvent) => {
      for (const l of [...listeners.localOff]) l(e);
      await flush();
    },
    outcome: async (e: PassOutcomeEvent) => {
      for (const l of [...listeners.outcome]) l(e);
      await flush();
    },
  };
  const answer = async (v: boolean | null, i = answers.length - 1) => {
    answers[i].resolve(v);
    await flush();
  };
  return { d, state, emit, answer, listeners, order };
}

beforeEach(() => {
  resetLoginItemForTests();
  setWindowLocked(false);
});
afterEach(() => setWindowLocked(false));

describe("the question at turn-on (owner row 684f143e)", () => {
  it("asks once when Keepr Cloud is turned on here; yes → the login item is switched on, then the answer recorded", async () => {
    const w = world();
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
    expect(w.d.loginItem.set).not.toHaveBeenCalled();
    await w.answer(true);
    expect(w.order).toEqual(["ask", "set:true", "record:yes"]);
    expect(w.state.on).toBe(true);
  });

  it("no → nothing switched on; the answer recorded", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.answer(false);
    expect(w.d.loginItem.set).not.toHaveBeenCalled();
    expect(w.order).toEqual(["ask", "record:no"]);
  });

  it("asked once per Mac profile: a later turn-on asks nothing (after yes and after no)", async () => {
    for (const first of [true, false]) {
      resetLoginItemForTests();
      const w = world();
      await w.emit.turnedOn();
      await w.answer(first);
      await w.emit.turnedOn();
      await w.emit.turnedOn();
      expect(w.d.ask).toHaveBeenCalledTimes(1);
    }
  });

  it("nothing is recorded before the person answers (the question is open)", async () => {
    const w = world();
    await w.emit.turnedOn();
    expect(w.d.recordAsked).not.toHaveBeenCalled();
  });

  it("two turn-on events while the question is open: one question", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("the question could not be shown: nothing recorded, asked at the next turn-on", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.answer(null);
    expect(w.d.recordAsked).not.toHaveBeenCalled();
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(2);
  });

  it("no question without a turn-on: gate changes, sign-in, pass outcomes and a start never ask", async () => {
    const w = world();
    await w.emit.outcome({ kind: "summary", outcome: "done" });
    await w.emit.outcome({ kind: "summary", outcome: "not_enabled" });
    await w.emit.localOff({ scope: "all", cause: "install_rebound" });
    expect(w.d.ask).not.toHaveBeenCalled();
  });

  describe("the answer arrives after the state changed", () => {
    it("Keepr Cloud turned off before yes: nothing switched on, nothing recorded", async () => {
      const w = world();
      await w.emit.turnedOn();
      w.state.gate = OFF;
      await w.answer(true);
      expect(w.d.loginItem.set).not.toHaveBeenCalled();
      expect(w.d.recordAsked).not.toHaveBeenCalled();
    });

    it("another person signed in before yes: nothing switched on", async () => {
      const w = world();
      await w.emit.turnedOn();
      w.state.user = "user-b";
      await w.answer(true);
      expect(w.d.loginItem.set).not.toHaveBeenCalled();
    });

    it("the app is quitting when yes arrives: nothing switched on", async () => {
      const w = world();
      await w.emit.turnedOn();
      w.state.quitting = true;
      await w.answer(true);
      expect(w.d.loginItem.set).not.toHaveBeenCalled();
    });

    it("the window locked before the answer: the answer is discarded and the question comes back after the unlock", async () => {
      const w = world();
      await w.emit.turnedOn();
      setWindowLocked(true);
      await w.answer(true);
      expect(w.d.loginItem.set).not.toHaveBeenCalled();
      expect(w.d.recordAsked).not.toHaveBeenCalled();
      setWindowLocked(false);
      await flush();
      expect(w.d.ask).toHaveBeenCalledTimes(2);
      await w.answer(true);
      expect(w.state.on).toBe(true);
    });
  });

  it("locked at turn-on: no question while locked; asked after the unlock", async () => {
    const w = world();
    setWindowLocked(true);
    await w.emit.turnedOn();
    expect(w.d.ask).not.toHaveBeenCalled();
    setWindowLocked(false);
    await flush();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("locked at turn-on, then Keepr Cloud turned off: no question after the unlock", async () => {
    const w = world();
    setWindowLocked(true);
    await w.emit.turnedOn();
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    setWindowLocked(false);
    await flush();
    expect(w.d.ask).not.toHaveBeenCalled();
  });

  it("locked at turn-on, gate no longer on at the unlock: no question", async () => {
    const w = world();
    setWindowLocked(true);
    await w.emit.turnedOn();
    w.state.gate = OFF;
    setWindowLocked(false);
    await flush();
    expect(w.d.ask).not.toHaveBeenCalled();
  });
});

describe("removal of the login item (review MF-5: explicit events only)", () => {
  it("Keepr Cloud turned off here → removed (turn_off)", async () => {
    const w = world();
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("turn_off");
  });

  it("an install rebind turned every user off → removed (install_rebound)", async () => {
    const w = world();
    await w.emit.localOff({ scope: "all", cause: "install_rebound" });
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("install_rebound");
  });

  it("not_enabled AND the row read says off → removed", async () => {
    const w = world();
    w.state.cloudOff = true;
    await w.emit.outcome({ kind: "summary", outcome: "not_enabled" });
    expect(w.d.cloudOffHereForSessionUser).toHaveBeenCalledTimes(1);
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("not_enabled");
  });

  it("C-LOGIN-4: not_enabled but the row read does not confirm off (quit race, read failed) → kept", async () => {
    const w = world();
    w.state.cloudOff = false;
    // The gate reads cloud_off_here (a quit racing a read gives that): it must not decide removal.
    w.state.gate = OFF;
    await w.emit.outcome({ kind: "summary", outcome: "not_enabled" });
    expect(w.d.loginItem.removeKeeprAdded).not.toHaveBeenCalled();
  });

  it("other outcomes never remove it, and never read the row", async () => {
    const w = world();
    w.state.cloudOff = true;
    for (const outcome of ["done", "other_computer", "paused", "blocked", "offline", "signed_out", "wrong_account", "install_removed"] as const) {
      await w.emit.outcome({ kind: "summary", outcome } as PassOutcomeEvent);
    }
    await w.emit.outcome({ kind: "thrown" });
    expect(w.d.loginItem.removeKeeprAdded).not.toHaveBeenCalled();
    expect(w.d.cloudOffHereForSessionUser).not.toHaveBeenCalled();
  });

  it("removal still happens while the window is locked", async () => {
    const w = world();
    setWindowLocked(true);
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("turn_off");
  });
});

describe("C-LOGIN-4: cloudOffHereByRow — off only from the row, read now", () => {
  const base = () => ({
    isQuitting: () => false,
    dbOpen: () => true,
    projectRef: "proj" as string | null,
    sessionUser: async () => USER as string | null,
    readRow: jest.fn((): { enabled: number } | null => ({ enabled: 0 })),
  });
  it("enabled = 0 for the session user → off", async () => {
    expect(await cloudOffHereByRow(base())).toBe(true);
  });
  it.each<[string, (b: ReturnType<typeof base>) => void]>([
    ["enabled = 1", (b) => b.readRow.mockReturnValue({ enabled: 1 })],
    ["no row", (b) => b.readRow.mockReturnValue(null)],
    ["the read throws (database closing under it)", (b) => b.readRow.mockImplementation(() => { throw new Error("closed"); })],
    ["quitting", (b) => (b.isQuitting = () => true)],
    ["database not open", (b) => (b.dbOpen = () => false)],
    ["no project", (b) => (b.projectRef = null)],
    ["no session user", (b) => (b.sessionUser = async () => null)],
  ])("%s → not off", async (_l, change) => {
    const b = base();
    change(b);
    expect(await cloudOffHereByRow(b)).toBe(false);
  });
  it("quitting starts while the session is read → not off, and the row is not read", async () => {
    const b = base();
    let quitting = false;
    b.isQuitting = () => quitting;
    b.sessionUser = async () => {
      quitting = true;
      return USER;
    };
    expect(await cloudOffHereByRow(b)).toBe(false);
    expect(b.readRow).not.toHaveBeenCalled();
  });
});

describe("the menu switch (owner row 78d6392d)", () => {
  it("no controller → no menu item (null)", () => {
    expect(openAtLoginForMenu()).toBeNull();
  });

  it("reads what the system says; a click toggles from a fresh read and announces the change", () => {
    const w = world();
    const changed = jest.fn();
    onOpenAtLoginChanged(changed);
    expect(openAtLoginForMenu()).toBe(false);
    toggleOpenAtLoginFromMenu();
    expect(w.d.loginItem.set).toHaveBeenLastCalledWith(true);
    expect(openAtLoginForMenu()).toBe(true);
    w.state.on = false; // the person removed it in System Settings
    toggleOpenAtLoginFromMenu();
    expect(w.d.loginItem.set).toHaveBeenLastCalledWith(true);
    expect(changed).toHaveBeenCalledTimes(2);
  });

  it("a click while the window is locked changes nothing", () => {
    const w = world();
    setWindowLocked(true);
    toggleOpenAtLoginFromMenu();
    expect(w.d.loginItem.set).not.toHaveBeenCalled();
  });
});

describe("Windows: no item, no question", () => {
  it("installLoginItemWith off macOS subscribes nothing, logs nothing and the menu has no item", async () => {
    const w = world({ platform: "win32" });
    expect(w.listeners.turnedOn.size + w.listeners.localOff.size + w.listeners.outcome.size).toBe(0);
    await w.emit.turnedOn();
    expect(w.d.ask).not.toHaveBeenCalled();
    expect(w.d.loginItem.logAtStart).not.toHaveBeenCalled();
    expect(openAtLoginForMenu()).toBeNull();
  });

  it("the activate timing log is not registered off macOS", () => {
    const on = jest.fn();
    installActivateTimingLog({ on }, () => true, 0, "win32");
    expect(on).not.toHaveBeenCalled();
    installActivateTimingLog({ on }, () => true, 0, "darwin");
    expect(on).toHaveBeenCalledWith("activate", expect.any(Function));
  });
});

describe("install", () => {
  it("is idempotent: a second install subscribes nothing more", () => {
    const w = world();
    installLoginItemWith(w.d);
    expect(w.listeners.turnedOn.size).toBe(1);
    expect(w.listeners.localOff.size).toBe(1);
    expect(w.listeners.outcome.size).toBe(1);
  });

  it("logs the start-time line once (MF-8)", () => {
    const w = world();
    expect(w.d.loginItem.logAtStart).toHaveBeenCalledTimes(1);
  });
});
