/**
 * Window-lock bridge (BACKLOG-4274 L3).
 *
 * Two invokes, no arguments: read the lock state, and sign out from the lock
 * screen. Both are allowed while the window is locked. One push, no payload
 * (BACKLOG-4274 L3b): main refused a request because the window is locked.
 */
import { ipcRenderer } from "electron";

import {
  LOCK_GET_STATE_CHANNEL,
  LOCK_REFUSED_CHANNEL,
  LOCK_SIGN_OUT_CHANNEL,
  type WindowApiLock,
  type WindowLockView,
} from "../types/ipc/window-api-lock";

export const lockBridge: WindowApiLock = {
  getState: (): Promise<WindowLockView> => ipcRenderer.invoke(LOCK_GET_STATE_CHANNEL),
  signOut: (): Promise<{ success: boolean }> => ipcRenderer.invoke(LOCK_SIGN_OUT_CHANNEL),
  onRefused: (callback: () => void): (() => void) => {
    const listener = (): void => callback();
    ipcRenderer.on(LOCK_REFUSED_CHANNEL, listener);
    return () => {
      ipcRenderer.removeListener(LOCK_REFUSED_CHANNEL, listener);
    };
  },
};
