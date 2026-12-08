/**
 * BACKLOG-4274 (L3b): the start's wait for `lock:get-state` is bounded, and a
 * window that started as unlocked while main is locked switches to the lock
 * screen.
 *
 * `window.api` is the REAL preload (electron/preload.ts), executed over a
 * mocked `ipcRenderer` whose `invoke` goes to an `ipcMain` transcribed from
 * Electron 44 with the REAL L1 gate installed, wired as
 * electron/bootstrap/installIpcLockGate.ts wires it (`onRefused` ->
 * `noticeRefusalTo`). The window's webContents (`event.sender`) carries the
 * REAL push filter; its `send` delivers to the listeners the preload
 * registered with `ipcRenderer.on`, as Electron does.
 *
 * S1  unlocked main, `lock:get-state` never answers: the app starts once the
 *     bound passes, and stays (no lock screen, ever).
 * S2  locked main, `lock:get-state` never answers: the app starts once the
 *     bound passes; its first data request is refused; the lock screen
 *     replaces the app (unmounted).
 * S3  `lock:get-state` answers "locked" after the bound: the lock screen (the
 *     gate is left unlocked here, so only the late answer can switch).
 * S4  unlocked main, a request fails with an unrelated error: no switch.
 * S5  locked main, `lock:get-state` rejects: as S2.
 * S6  StrictMode (effects run twice): as S2; the database is opened once.
 * S7  unlocked main answering in time: the app at once, no wait.
 * S8  `lock:get-state` answers "not locked" after the bound: the app stays, no
 *     lock screen, the database is not opened (also under StrictMode).
 * R1  `lock:refused`: the state is read again; `signOutOnly: true` shows no
 *     Sign in and the sign-out-only notice (also under StrictMode).
 * R2  `lock:refused`, the re-read fails or never answers: the lock screen with
 *     Sign in; the app is not left mounted.
 */
import React from "react";
import { render, screen, act } from "@testing-library/react";
import { NetworkProvider } from "../../../contexts/NetworkContext";
import { WindowLockBoundary } from "../WindowLockBoundary";
import { LOCK_SCREEN_TEXT } from "../lockScreenText";
import { LOCK_STATE_START_TIMEOUT_MS } from "../../../services/windowLockService";
import { lockRegistry } from "../../../../electron/services/windowLock/ipcLockPolicy";
import { installIpcLockGate, type GateTarget } from "../../../../electron/services/windowLock/ipcLockGate";
import { attachPushFilter } from "../../../../electron/services/windowLock/mainWindowGuards";
import { noticeRefusalTo } from "../../../../electron/services/windowLock/refusalNotice";
import { isWindowLocked, setWindowLocked } from "../../../../electron/services/windowLock/lockState";

type Listener = (...args: unknown[]) => void;
const mockExposed: Record<string, unknown> = {};
const mockListeners = new Map<string, Set<Listener>>();
const mockSender = {
  send: (channel: string, ...args: unknown[]) => {
    mockListeners.get(channel)?.forEach((l) => l({}, ...args));
  },
  setWindowOpenHandler: () => undefined,
  isDestroyed: () => false,
};

jest.mock("electron", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { IpcMainImpl } = require("../../../../electron/services/windowLock/__tests__/helpers/electronIpcMain44");
  const ipcMain = new IpcMainImpl();
  return {
    __ipcMain: ipcMain,
    contextBridge: {
      exposeInMainWorld: (key: string, value: unknown) => {
        mockExposed[key] = value;
      },
    },
    ipcRenderer: {
      invoke: async (channel: string, ...args: unknown[]) => {
        const handler = ipcMain._invokeHandlers.get(channel);
        if (!handler) throw new Error(`No handler registered for '${channel}'`);
        try {
          return await handler({ sender: mockSender }, ...args);
        } catch (error) {
          throw new Error(`Error invoking remote method '${channel}': ${String(error)}`);
        }
      },
      send: () => undefined,
      on: (channel: string, listener: Listener) => {
        if (!mockListeners.has(channel)) mockListeners.set(channel, new Set());
        mockListeners.get(channel)!.add(listener);
      },
      once: () => undefined,
      removeListener: (channel: string, listener: Listener) => {
        mockListeners.get(channel)?.delete(listener);
      },
      removeAllListeners: () => undefined,
      off: () => undefined,
    },
    webUtils: { getPathForFile: () => "/x" },
  };
});

/** What each invoke answers. `lock:get-state` is replaced per test. */
let getState: () => Promise<unknown>;
let dataCall: () => Promise<unknown>;
const opened = { keyStore: 0, database: 0 };

let appMounts = 0;
function DataApp(): React.ReactElement {
  React.useEffect(() => {
    appMounts += 1;
    void window.api.transactions.getAll("someone").catch(() => undefined);
  }, []);
  return <div data-testid="the-app">app</div>;
}

beforeAll(() => {
  const { __ipcMain } = jest.requireMock("electron") as { __ipcMain: GateTarget & { handle: (c: string, f: unknown) => void } };
  installIpcLockGate(__ipcMain, {
    isLocked: isWindowLocked,
    log: () => undefined,
    onRefused: (event) => {
      noticeRefusalTo(event);
    },
  });
  attachPushFilter(mockSender, { isLocked: isWindowLocked, log: () => undefined });
  for (const channel of Object.keys(lockRegistry().invoke)) {
    __ipcMain.handle(channel, async () => {
      if (channel === "lock:get-state") return getState();
      if (channel === "system:has-encryption-key-store") {
        opened.keyStore += 1;
        return { hasKeyStore: true };
      }
      if (channel === "system:initialize-secure-storage") {
        opened.database += 1;
        return { success: true };
      }
      if (channel === "transactions:get-all") return dataCall();
      return { success: true };
    });
  }
  (global as unknown as { __DEV__: boolean }).__DEV__ = false;
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require("../../../../electron/preload");
  (window as unknown as { api: unknown }).api = mockExposed.api;
});

const never = () => new Promise<never>(() => undefined);

beforeEach(() => {
  jest.useFakeTimers();
  appMounts = 0;
  opened.keyStore = 0;
  opened.database = 0;
  dataCall = async () => ({ data: [] });
  setWindowLocked(false);
});
afterEach(() => {
  jest.useRealTimers();
  setWindowLocked(false);
});

function mount(strict = false) {
  const tree = (
    <NetworkProvider>
      <WindowLockBoundary>
        <DataApp />
      </WindowLockBoundary>
    </NetworkProvider>
  );
  return render(strict ? <React.StrictMode>{tree}</React.StrictMode> : tree);
}

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await jest.advanceTimersByTimeAsync(ms);
  });
}

it("S7 unlocked main answering in time: the app at once", async () => {
  getState = async () => ({ locked: false });
  mount();
  await advance(0);
  expect(screen.getByTestId("the-app")).toBeInTheDocument();
});

it("S1 unlocked main, get-state never answers: the app starts once the bound passes, and stays", async () => {
  getState = never;
  mount();
  await advance(LOCK_STATE_START_TIMEOUT_MS - 50);
  expect(screen.queryByTestId("the-app")).toBeNull();
  expect(screen.queryByText(LOCK_SCREEN_TEXT.heading)).toBeNull();
  await advance(100);
  expect(screen.getByTestId("the-app")).toBeInTheDocument();
  await advance(60_000);
  expect(screen.getByTestId("the-app")).toBeInTheDocument();
  expect(screen.queryByText(LOCK_SCREEN_TEXT.heading)).toBeNull();
  expect(opened.database).toBe(0);
});

it("S2 locked main, get-state never answers: app after the bound, then the lock screen replaces it", async () => {
  setWindowLocked(true);
  getState = never;
  mount();
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  expect(appMounts).toBe(1);
  // The refusal re-reads the state; it stays silent too, so the lock screen shows after one more bound.
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  await advance(0);
  expect(screen.getByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
  expect(screen.queryByTestId("the-app")).toBeNull();
  expect(opened.database).toBe(1);
});

it("S3 a late answer that says locked switches on its own (no refused request)", async () => {
  // Main says locked late, while the gate still sees unlocked: only the late answer can switch.
  let answer!: (v: unknown) => void;
  getState = () => new Promise((r) => (answer = r));
  mount();
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  expect(screen.getByTestId("the-app")).toBeInTheDocument();
  await act(async () => {
    answer({ locked: true });
  });
  await advance(0);
  expect(screen.getByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
  expect(screen.queryByTestId("the-app")).toBeNull();
});

it("S4 unlocked main, a request fails with an unrelated error: the app stays", async () => {
  getState = never;
  dataCall = async () => {
    throw new Error("KEEPR_LOCKED appears in this unrelated message");
  };
  mount();
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  await advance(5_000);
  expect(screen.getByTestId("the-app")).toBeInTheDocument();
  expect(screen.queryByText(LOCK_SCREEN_TEXT.heading)).toBeNull();
});

it("S5 locked main, get-state rejects: the app, then the lock screen", async () => {
  setWindowLocked(true);
  getState = async () => {
    throw new Error("main failed");
  };
  mount();
  await advance(0);
  await advance(0);
  expect(screen.getByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
  expect(screen.queryByTestId("the-app")).toBeNull();
});

it("S6 StrictMode: locked main, get-state never answers: the lock screen; the database opened once", async () => {
  setWindowLocked(true);
  getState = never;
  mount(true);
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  await advance(0);
  expect(screen.getByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
  expect(screen.queryByTestId("the-app")).toBeNull();
  expect(opened.database).toBe(1);
  expect(opened.keyStore).toBe(1);
  expect(mockListeners.get("lock:refused")?.size ?? 0).toBe(0);
});

describe("S8 a late answer that says NOT locked leaves the app alone", () => {
  it.each([
    ["plain", false],
    ["StrictMode", true],
  ])("%s", async (_name, strict) => {
    let answer!: (v: unknown) => void;
    getState = () => new Promise((r) => (answer = r));
    mount(strict);
    await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
    expect(screen.getByTestId("the-app")).toBeInTheDocument();
    await act(async () => {
      answer({ locked: false });
    });
    await advance(0);
    await advance(5_000);
    expect(screen.getByTestId("the-app")).toBeInTheDocument();
    expect(screen.queryByText(LOCK_SCREEN_TEXT.heading)).toBeNull();
    expect(opened.database).toBe(0);
    expect(opened.keyStore).toBe(0);
  });
});

describe("R `lock:refused` re-reads the state for the lock screen", () => {
  /** First read never answers (the start goes on); later reads answer with `second`. */
  function refusedStart(second: () => Promise<unknown>) {
    setWindowLocked(true);
    let reads = 0;
    getState = () => (++reads === 1 ? never() : second());
    return () => reads;
  }

  it.each([
    ["plain", false],
    ["StrictMode", true],
  ])("R1 signOutOnly answered by the re-read: no Sign in, the notice (%s)", async (_name, strict) => {
    const reads = refusedStart(async () => ({ locked: true, signOutOnly: true }));
    mount(strict);
    await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
    await advance(0);
    await advance(0);
    expect(screen.getByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
    expect(screen.queryByText("Sign in")).toBeNull();
    expect(screen.getByTestId("sign-in-notice")).toHaveTextContent(LOCK_SCREEN_TEXT.signOutOnly);
    expect(screen.queryByTestId("the-app")).toBeNull();
    expect(reads()).toBeGreaterThanOrEqual(2);
    expect(opened.database).toBe(1);
  });

  it("R2a the re-read fails: the lock screen with Sign in", async () => {
    refusedStart(async () => {
      throw new Error("main failed");
    });
    mount();
    await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
    await advance(0);
    await advance(0);
    expect(screen.getByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
    expect(screen.getByText("Sign in")).toBeInTheDocument();
    expect(screen.queryByTestId("the-app")).toBeNull();
  });

  it("R2b the re-read never answers: after the bound, the lock screen with Sign in", async () => {
    refusedStart(never);
    mount();
    await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
    expect(screen.queryByText(LOCK_SCREEN_TEXT.heading)).toBeNull();
    await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
    await advance(0);
    expect(screen.getByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
    expect(screen.getByText("Sign in")).toBeInTheDocument();
    expect(screen.queryByTestId("the-app")).toBeNull();
  });
});
