/**
 * Window-lock IPC (BACKLOG-4274 L3). Both channels are allowed while the
 * window is locked (`ipcLockRegistry.json`).
 *
 * - `lock:get-state`: no arguments; returns `{ locked }`, plus, while locked,
 *   the stored account's masked e-mail (never the full address or a display
 *   name).
 * - `lock:sign-out`: no arguments; signs out the session stored on this
 *   computer and ends the lock; returns `{ success }`.
 * Neither handler reads anything the renderer sends.
 */
import { ipcMain } from "electron";

import { lockStateForWindow, signOutFromLockScreen } from "../services/windowLock/unlockSignIn";
import { LOCK_GET_STATE_CHANNEL, LOCK_SIGN_OUT_CHANNEL } from "../types/ipc/window-api-lock";

export function registerWindowLockHandlers(): void {
  ipcMain.handle(LOCK_GET_STATE_CHANNEL, () => lockStateForWindow());
  ipcMain.handle(LOCK_SIGN_OUT_CHANNEL, () => signOutFromLockScreen());
}
