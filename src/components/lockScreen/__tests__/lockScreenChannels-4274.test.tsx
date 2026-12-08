/**
 * BACKLOG-4274 (L3) property 5: a locked window asks main for nothing but
 * allowed channels.
 *
 * `window.api` is the REAL preload (electron/preload.ts, as packaged:
 * __DEV__ = false), executed over a mocked `ipcRenderer` whose `invoke` goes
 * to an `ipcMain` transcribed from Electron 44 with the REAL L1 gate
 * installed on it and the lock set through lockState. Every invoke channel in
 * the registry has a stub handler (registered through the gate). A refused
 * call therefore rejects with KEEPR_LOCKED exactly as in the app.
 *
 * Mounted: the composition main.tsx renders above the app — NetworkProvider,
 * then WindowLockBoundary — with a stand-in app that would read data if it
 * were ever mounted. Then the person clicks Sign in and the sign-out button.
 *
 * Asserted: no call was refused; the invoked channels are exactly the five
 * the lock screen needs; each is allowed while locked; the app never mounted.
 */
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { NetworkProvider } from "../../../contexts/NetworkContext";
import { WindowLockBoundary } from "../WindowLockBoundary";
import { LOCK_SCREEN_TEXT } from "../lockScreenText";
import { lockRegistry, isAllowedWhileLocked } from "../../../../electron/services/windowLock/ipcLockPolicy";
import { installIpcLockGate, type GateTarget } from "../../../../electron/services/windowLock/ipcLockGate";
import { isWindowLocked, setWindowLocked } from "../../../../electron/services/windowLock/lockState";

const mockExposed: Record<string, unknown> = {};
const mockCalls = { invoked: [] as string[], refused: [] as string[], sent: [] as string[], subscribed: [] as string[] };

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
        mockCalls.invoked.push(channel);
        const handler = ipcMain._invokeHandlers.get(channel);
        if (!handler) throw new Error(`No handler registered for '${channel}'`);
        try {
          return await handler({ sender: { id: 1 } }, ...args);
        } catch (error) {
          if (String(error).includes("KEEPR_LOCKED")) mockCalls.refused.push(channel);
          throw new Error(`Error invoking remote method '${channel}': ${String(error)}`);
        }
      },
      send: (channel: string) => {
        mockCalls.sent.push(channel);
      },
      on: (channel: string) => {
        mockCalls.subscribed.push(channel);
      },
      once: (channel: string) => {
        mockCalls.subscribed.push(channel);
      },
      removeListener: () => undefined,
      removeAllListeners: () => undefined,
      off: () => undefined,
    },
    webUtils: { getPathForFile: () => "/x" },
  };
});

const STUB: Record<string, unknown> = {
  "lock:get-state": { locked: true },
  "lock:sign-out": { success: false },
  "system:has-encryption-key-store": { hasKeyStore: true },
  "system:initialize-secure-storage": { success: true, available: true, platform: "darwin" },
  "auth:open-in-browser": { success: true },
};

let appMounted = false;
function DataApp(): React.ReactElement {
  appMounted = true;
  void window.api.transactions.getAll("someone").catch(() => undefined);
  return <div>app</div>;
}

beforeAll(() => {
  const { __ipcMain } = jest.requireMock("electron") as { __ipcMain: GateTarget & { handle: (c: string, f: unknown) => void } };
  installIpcLockGate(__ipcMain, { isLocked: isWindowLocked, log: () => undefined });
  for (const channel of Object.keys(lockRegistry().invoke)) {
    __ipcMain.handle(channel, async () => (channel in STUB ? STUB[channel] : { data: "person data" }));
  }
  (global as unknown as { __DEV__: boolean }).__DEV__ = false;
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require("../../../../electron/preload");
  (window as unknown as { api: unknown }).api = mockExposed.api;
});

afterAll(() => setWindowLocked(false));

it("positive control: with the gate in place, a data channel IS refused while locked", async () => {
  setWindowLocked(true);
  await expect(window.api.transactions.getAll("someone")).rejects.toThrow("KEEPR_LOCKED");
  expect(mockCalls.refused).toEqual(["transactions:get-all"]);
  mockCalls.invoked.length = 0;
  mockCalls.refused.length = 0;
});

it("locked start, sign in, sign out: only allowed channels, none refused, the app never mounts", async () => {
  setWindowLocked(true);
  render(
    <NetworkProvider>
      <WindowLockBoundary>
        <DataApp />
      </WindowLockBoundary>
    </NetworkProvider>,
  );
  expect(await screen.findByText(LOCK_SCREEN_TEXT.heading)).toBeInTheDocument();
  fireEvent.click(screen.getByText("Sign in"));
  await screen.findByText("Authenticating in Browser...");
  fireEvent.click(screen.getByTestId("lock-screen-sign-out"));
  await waitFor(() => expect(screen.getByTestId("sign-in-notice")).toHaveTextContent(LOCK_SCREEN_TEXT.signOutFailed));

  expect(mockCalls.refused).toEqual([]);
  expect([...new Set(mockCalls.invoked)].sort()).toEqual([
    "auth:open-in-browser",
    "lock:get-state",
    "lock:sign-out",
    "system:has-encryption-key-store",
    "system:initialize-secure-storage",
  ]);
  for (const channel of mockCalls.invoked) expect({ channel, allowed: isAllowedWhileLocked("invoke", channel) }).toEqual({ channel, allowed: true });
  expect(mockCalls.sent.filter((c) => !isAllowedWhileLocked("send", c))).toEqual([]);
  // Listeners only (main drops refused pushes): the four sign-in outcome pushes Login listens to.
  expect([...new Set(mockCalls.subscribed)].sort()).toEqual([
    "auth:deep-link-callback",
    "auth:deep-link-device-limit",
    "auth:deep-link-error",
    "auth:deep-link-license-blocked",
  ]);
  expect(appMounted).toBe(false);
});
