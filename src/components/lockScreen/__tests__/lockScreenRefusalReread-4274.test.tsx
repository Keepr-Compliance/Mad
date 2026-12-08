/**
 * BACKLOG-4274 (L2a): what the window does after main refuses a request
 * (`lock:refused`), conditions 7 and 8 of the L3b review.
 *
 * Same harness as lockScreenStartBound-4274 (REAL preload over a transcribed
 * Electron 44 ipcMain with the REAL gate and push filter).
 *
 * U1  (8) on the refusal the app is unmounted AT ONCE and the plain loading
 *     screen shows while main is asked again; nothing of the app stays on
 *     screen during the re-read's bound.
 * U2  (7) the re-read answers "not locked": main's state is trusted, the app
 *     is mounted again and the lock screen never shows (also StrictMode).
 * U3  the re-read answers "locked": the lock screen.
 * U4  the re-read fails (rejects): the lock screen, never the app.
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


function lockHeading() {
  return screen.queryByText(LOCK_SCREEN_TEXT.heading);
}

it("U1 on a refusal the app is unmounted at once; the loading screen shows during the re-read", async () => {
  setWindowLocked(true);
  let calls = 0;
  getState = () => {
    calls += 1;
    return never();
  };
  mount();
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  expect(appMounts).toBe(1);
  // The app's first request was refused; well inside the re-read's bound:
  await advance(10);
  expect(calls).toBe(2);
  expect(screen.queryByTestId("the-app")).toBeNull();
  expect(lockHeading()).toBeNull();
  await advance(LOCK_STATE_START_TIMEOUT_MS / 2);
  expect(screen.queryByTestId("the-app")).toBeNull();
  await advance(LOCK_STATE_START_TIMEOUT_MS);
  expect(lockHeading()).toBeInTheDocument();
  expect(screen.queryByTestId("the-app")).toBeNull();
});

describe.each([
  ["plain", false],
  ["StrictMode", true],
])("U2 (%s)", (_name, strict) => {
  it("U2 the re-read answers not locked: the app is mounted again, no lock screen", async () => {
    setWindowLocked(true);
    let calls = 0;
    getState = async () => {
      calls += 1;
      if (calls <= (strict ? 2 : 1)) return never();
      // Main is no longer locked when it answers the re-read.
      setWindowLocked(false);
      return { locked: false };
    };
    mount(strict);
    await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
    await advance(10);
    await advance(10);
    // Mounted, unmounted at the refusal, mounted again (StrictMode runs each mount's effect twice).
    expect(appMounts).toBe(strict ? 4 : 2);
    expect(screen.getByTestId("the-app")).toBeInTheDocument();
    await advance(LOCK_STATE_START_TIMEOUT_MS * 3);
    expect(lockHeading()).toBeNull();
    expect(screen.getByTestId("the-app")).toBeInTheDocument();
    expect(opened.database).toBe(0);
  });
});

it("U3 the re-read answers locked: the lock screen", async () => {
  setWindowLocked(true);
  let calls = 0;
  getState = async () => {
    calls += 1;
    return calls === 1 ? never() : { locked: true };
  };
  mount();
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  await advance(10);
  await advance(0);
  expect(lockHeading()).toBeInTheDocument();
  expect(screen.queryByTestId("the-app")).toBeNull();
});

it("U4 the re-read fails: the lock screen, never the app", async () => {
  setWindowLocked(true);
  let calls = 0;
  getState = async () => {
    calls += 1;
    if (calls === 1) return never();
    throw new Error("broken");
  };
  mount();
  await advance(LOCK_STATE_START_TIMEOUT_MS + 10);
  await advance(10);
  await advance(0);
  expect(lockHeading()).toBeInTheDocument();
  expect(screen.queryByTestId("the-app")).toBeNull();
});
