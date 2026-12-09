/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a PR B: the "open at login" controller — the question (owner row 684f143e, who-is-asked policy in
 * loginItemAskPolicy.ts), the menu switch (row 78d6392d), and the removal paths (review MF-5, PR 3715 SF-3). The
 * service hooks are a fake emitter with the service's own event shapes (ports.ts:122-127, cloudSyncService
 * onTurnedOnHere); the window lock is the REAL lockState. The login item is a fake that keeps an owner record like
 * loginItem.ts does; nothing here reaches macOS.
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
import type { LoginItemStatus } from "../../services/backgroundSync/loginItem";
import type { GateState } from "../../types/ipc/window-api-background-sync";
import type { RecordedAnswer } from "../loginItemAskPolicy";
import { isWindowLocked, onWindowLockChange, setWindowLocked } from "../../services/windowLock/lockState";

const ON: GateState = { sOn: true, sRun: true, reason: "running" };
const OFF: GateState = { sOn: false, sRun: false, reason: "cloud_off_here" };
const USER = "user-a";

const flush = async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
};

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

interface WorldState {
  gate: GateState | null;
  user: string | null;
  quitting: boolean;
  answer: RecordedAnswer;
  available: boolean;
  on: boolean;
  /** Keepr's owner record: the account that switched it on, or false (none). */
  owner: string | false;
  /** Forces what the system reports (e.g. requires-approval); null = derived from `on`. */
  status: LoginItemStatus | null;
  cloudOffFor: string | null;
  windowVisible: boolean;
}

function world(init: Partial<WorldState> = {}, over: Partial<LoginItemControllerDeps> = {}) {
  const listeners = {
    localOff: new Set<(e: CloudSyncLocalOffEvent) => void>(),
    outcome: new Set<(e: PassOutcomeEvent) => void>(),
    turnedOn: new Set<(e: { userId: string }) => void>(),
    gate: new Set<(g: GateState) => void>(),
    windowShown: new Set<() => void>(),
  };
  const sub = <T>(set: Set<T>) => (l: T) => {
    set.add(l);
    return () => set.delete(l);
  };
  const state: WorldState = {
    gate: OFF,
    user: USER,
    quitting: false,
    answer: null,
    available: true,
    on: false,
    owner: false,
    status: null,
    cloudOffFor: null,
    windowVisible: true,
    ...init,
  };
  const answers: Array<ReturnType<typeof deferred<boolean | null>>> = [];
  const order: string[] = [];
  const status = (): LoginItemStatus | "unavailable" =>
    !state.available ? "unavailable" : state.status ?? (state.on ? "enabled" : "not-registered");
  const d: LoginItemControllerDeps = {
    platform: "darwin",
    service: {
      onCloudSyncLocalOff: sub(listeners.localOff),
      onPassOutcome: sub(listeners.outcome),
      onTurnedOnHere: sub(listeners.turnedOn),
    },
    gate: () => state.gate,
    onGateChanged: sub(listeners.gate),
    sessionUser: async () => state.user,
    cloudOffHereForSessionUser: jest.fn(async () => state.cloudOffFor),
    isQuitting: () => state.quitting,
    isLocked: isWindowLocked,
    onLockChange: onWindowLockChange,
    windowVisible: () => state.windowVisible,
    onWindowShown: sub(listeners.windowShown),
    ask: jest.fn(() => {
      order.push("ask");
      const a = deferred<boolean | null>();
      answers.push(a);
      return a.promise;
    }),
    readAnswer: () => state.answer,
    recordAnswer: jest.fn((answer: RecordedAnswer) => {
      order.push(`record:${answer}`);
      state.answer = answer;
    }),
    loginItem: {
      available: () => state.available,
      read: jest.fn(() => ({ on: status() === "enabled", status: status(), port: state.available ? ("real" as const) : ("none" as const) })),
      set: jest.fn((on: boolean, addedBy: string | null) => {
        order.push(`set:${on}`);
        state.on = on;
        state.owner = on ? (addedBy ?? "?") : false;
        return { on, status: status(), port: "real" as const };
      }),
      removeKeeprAdded: jest.fn((cause: string, forUser: string | null) => {
        order.push(`remove:${cause}`);
        if (state.owner === false) return false;
        if (forUser !== null && state.owner !== forUser) return false;
        state.on = false;
        state.owner = false;
        return true;
      }),
      logAtStart: jest.fn(),
    },
    ...over,
  };
  installLoginItemWith(d);
  const emit = {
    /** As the service and the scheduler do at a turn-on here: the event, then the gate re-read. */
    turnedOn: async (userId = USER) => {
      state.gate = ON;
      for (const l of [...listeners.turnedOn]) l({ userId });
      await flush();
      for (const l of [...listeners.gate]) l(ON);
      await flush();
    },
    gate: async (g: GateState) => {
      state.gate = g;
      for (const l of [...listeners.gate]) l(g);
      await flush();
    },
    localOff: async (e: CloudSyncLocalOffEvent) => {
      state.gate = OFF;
      for (const l of [...listeners.localOff]) l(e);
      await flush();
    },
    outcome: async (e: PassOutcomeEvent) => {
      for (const l of [...listeners.outcome]) l(e);
      await flush();
    },
    windowShown: async () => {
      state.windowVisible = true;
      for (const l of [...listeners.windowShown]) l();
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
  it("asks when Keepr Cloud is turned on here; yes → switched on for that account, then the answer recorded", async () => {
    const w = world();
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
    expect(w.d.loginItem.set).not.toHaveBeenCalled();
    await w.answer(true);
    expect(w.order).toEqual(["ask", "set:true", "record:yes"]);
    expect(w.d.loginItem.set).toHaveBeenCalledWith(true, USER);
  });

  it("not now → nothing switched on; the answer recorded", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.answer(false);
    expect(w.d.loginItem.set).not.toHaveBeenCalled();
    expect(w.order).toEqual(["ask", "record:no"]);
  });

  it("nothing is recorded before the person answers (the question is open)", async () => {
    const w = world();
    await w.emit.turnedOn();
    expect(w.d.recordAnswer).not.toHaveBeenCalled();
  });

  it("the turn-on event and the gate re-read together: one question; a second turn-on while it is open: still one", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("the question could not be shown: nothing recorded, asked at the next turn-on", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.answer(null);
    expect(w.d.recordAnswer).not.toHaveBeenCalled();
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(2);
  });

  it("no question from pass outcomes or turn-off events", async () => {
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
      expect(w.d.recordAnswer).not.toHaveBeenCalled();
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
      expect(w.d.recordAnswer).not.toHaveBeenCalled();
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

describe("who is asked (loginItemAskPolicy.ts)", () => {
  it("Keepr Cloud already on with no recorded answer (turned on from a copy that could not register): asked at start", async () => {
    const w = world({ gate: ON });
    await flush();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("…or when the gate first reads on (sign-in, database open)", async () => {
    const w = world();
    await w.emit.gate(ON);
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("not now is never re-asked: not at the next start, not at a later turn-on [AWAITS OWNER: ASK_AGAIN_AFTER_NOT_NOW]", async () => {
    const w = world({ gate: ON, answer: "no" });
    await flush();
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    await w.emit.turnedOn();
    await w.emit.gate(ON);
    expect(w.d.ask).not.toHaveBeenCalled();
    expect(w.state.answer).toBe("no");
  });

  it("yes, then Keepr removed the item on a Keepr Cloud turn-off: the answer is cleared and the next turn-on asks [AWAITS OWNER: ASK_AGAIN_AFTER_KEEPR_REMOVED_IT]", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.answer(true);
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    expect(w.state.on).toBe(false);
    expect(w.state.answer).toBeNull();
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(2);
  });

  it("yes, then the PERSON removed the item in System Settings: Keepr Cloud off/on asks nothing (their choice)", async () => {
    const w = world();
    await w.emit.turnedOn();
    await w.answer(true);
    // Removed in System Settings: macOS reports not-registered; the read repair deleted the owner record.
    w.state.on = false;
    w.state.owner = false;
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    expect(w.state.answer).toBe("yes");
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("already enabled when Keepr Cloud is turned on (added by hand): no question, nothing recorded", async () => {
    const w = world({ on: true });
    await w.emit.turnedOn();
    expect(w.d.ask).not.toHaveBeenCalled();
    expect(w.d.recordAnswer).not.toHaveBeenCalled();
  });

  it("requires-approval: the question is asked (yes registers again)", async () => {
    const w = world({ status: "requires-approval" });
    await w.emit.turnedOn();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("PR 3715 must-fix 2: a copy that cannot register the item never asks, never records, has no menu item", async () => {
    const w = world({ available: false, gate: ON });
    await flush();
    await w.emit.turnedOn();
    await w.emit.gate(ON);
    expect(w.d.ask).not.toHaveBeenCalled();
    expect(w.d.recordAnswer).not.toHaveBeenCalled();
    expect(openAtLoginForMenu()).toBeNull();
    toggleOpenAtLoginFromMenu(true);
    await flush();
    expect(w.d.loginItem.set).not.toHaveBeenCalled();
  });

  it("C1: an unknown status (unrecognised value) asks nothing and shows no tick", async () => {
    const w = world({ status: "unknown" });
    await w.emit.turnedOn();
    expect(w.d.ask).not.toHaveBeenCalled();
    expect(openAtLoginForMenu()).toBe(false);
  });
});

describe("no visible window (seam for PR C, hidden start)", () => {
  it("Keepr Cloud on at a start with no visible window: no question until a window is shown", async () => {
    const w = world({ gate: ON, windowVisible: false });
    await flush();
    expect(w.d.ask).not.toHaveBeenCalled();
    await w.emit.windowShown();
    expect(w.d.ask).toHaveBeenCalledTimes(1);
  });

  it("a window shown with nothing held: no question", async () => {
    const w = world({ answer: "no" });
    await w.emit.windowShown();
    expect(w.d.ask).not.toHaveBeenCalled();
  });

  it("held for a window, then Keepr Cloud turned off: no question when the window shows", async () => {
    const w = world({ gate: ON, windowVisible: false });
    await flush();
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    await w.emit.windowShown();
    expect(w.d.ask).not.toHaveBeenCalled();
  });
});

describe("removal of the login item (review MF-5: explicit events only)", () => {
  it("Keepr Cloud turned off here → removed for that account (turn_off)", async () => {
    const w = world({ on: true, owner: USER });
    await w.emit.localOff({ scope: "user", userId: USER, cause: "turn_off" });
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("turn_off", USER);
    expect(w.state.on).toBe(false);
  });

  it("SF-3: another account's turn-off keeps the item this account switched on", async () => {
    const w = world({ on: true, owner: USER });
    await w.emit.localOff({ scope: "user", userId: "user-b", cause: "turn_off" });
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("turn_off", "user-b");
    expect(w.state.on).toBe(true);
  });

  it("an install rebind turned every user off → removed for every account", async () => {
    const w = world({ on: true, owner: USER });
    await w.emit.localOff({ scope: "all", cause: "install_rebound" });
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("install_rebound", null);
  });

  it("not_enabled AND the row read says off → removed for the account the row belongs to", async () => {
    const w = world({ on: true, owner: USER, cloudOffFor: USER });
    await w.emit.outcome({ kind: "summary", outcome: "not_enabled" });
    expect(w.d.cloudOffHereForSessionUser).toHaveBeenCalledTimes(1);
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("not_enabled", USER);
  });

  it("C-LOGIN-4: not_enabled but the row read does not confirm off (quit race, read failed) → kept, even with the gate at cloud_off_here", async () => {
    const w = world({ cloudOffFor: null });
    w.state.gate = OFF;
    await w.emit.outcome({ kind: "summary", outcome: "not_enabled" });
    expect(w.d.loginItem.removeKeeprAdded).not.toHaveBeenCalled();
  });

  it("other outcomes never remove it, and never read the row", async () => {
    const w = world({ cloudOffFor: USER });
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
    expect(w.d.loginItem.removeKeeprAdded).toHaveBeenCalledWith("turn_off", USER);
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
  it("enabled = 0 for the session user → off, for that user", async () => {
    expect(await cloudOffHereByRow(base())).toBe(USER);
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
    expect(await cloudOffHereByRow(b)).toBeNull();
  });
  it("quitting starts while the session is read → not off, and the row is not read", async () => {
    const b = base();
    let quitting = false;
    b.isQuitting = () => quitting;
    b.sessionUser = async () => {
      quitting = true;
      return USER;
    };
    expect(await cloudOffHereByRow(b)).toBeNull();
    expect(b.readRow).not.toHaveBeenCalled();
  });
});

describe("the menu switch (owner row 78d6392d)", () => {
  it("no controller → no menu item (null)", () => {
    expect(openAtLoginForMenu()).toBeNull();
  });

  it("C2: a click applies the item's new checked value, with the account on switch-on, and announces the change", async () => {
    const w = world({ answer: "no" });
    const changed = jest.fn();
    onOpenAtLoginChanged(changed);
    expect(openAtLoginForMenu()).toBe(false);
    toggleOpenAtLoginFromMenu(true);
    await flush();
    expect(w.d.loginItem.set).toHaveBeenLastCalledWith(true, USER);
    expect(openAtLoginForMenu()).toBe(true);
    toggleOpenAtLoginFromMenu(false);
    await flush();
    expect(w.d.loginItem.set).toHaveBeenLastCalledWith(false, null);
    expect(openAtLoginForMenu()).toBe(false);
    expect(changed).toHaveBeenCalledTimes(2);
  });

  it("C2 stale tick: removed in System Settings while the menu still shows it ticked; the person unticks → OFF", async () => {
    const w = world({ answer: "no", on: true, owner: USER });
    // The menu was built while on (ticked). The person removes it in System Settings; no refresh in between.
    w.state.on = false;
    w.state.owner = false;
    toggleOpenAtLoginFromMenu(false); // they unticked
    await flush();
    expect(w.d.loginItem.set).toHaveBeenLastCalledWith(false, null);
    expect(w.state.on).toBe(false);
  });

  it("C2 mirror: added in System Settings while the menu still shows it unticked; the person ticks → ON for that account", async () => {
    const w = world({ answer: "no" });
    w.state.on = true; // added by hand; the menu still shows unticked
    toggleOpenAtLoginFromMenu(true); // they ticked
    await flush();
    expect(w.d.loginItem.set).toHaveBeenLastCalledWith(true, USER);
    expect(w.state.on).toBe(true);
  });

  it("requires-approval shows unticked (must-fix 3)", () => {
    world({ answer: "no", status: "requires-approval" });
    expect(openAtLoginForMenu()).toBe(false);
  });

  it("a click while the window is locked changes nothing", async () => {
    const w = world({ answer: "no" });
    setWindowLocked(true);
    toggleOpenAtLoginFromMenu(true);
    await flush();
    expect(w.d.loginItem.set).not.toHaveBeenCalled();
  });
});

describe("Windows: no item, no question", () => {
  it("installLoginItemWith off macOS subscribes nothing, logs nothing and the menu has no item", async () => {
    const w = world({}, { platform: "win32" });
    const n =
      w.listeners.turnedOn.size + w.listeners.localOff.size + w.listeners.outcome.size + w.listeners.gate.size + w.listeners.windowShown.size;
    expect(n).toBe(0);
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
    expect(w.listeners.gate.size).toBe(1);
  });

  it("logs the start-time line once (MF-8)", () => {
    const w = world();
    expect(w.d.loginItem.logAtStart).toHaveBeenCalledTimes(1);
  });
});
