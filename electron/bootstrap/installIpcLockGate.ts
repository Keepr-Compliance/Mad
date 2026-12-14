/**
 * BACKLOG-4274 (L1): install the window-lock IPC gate on `ipcMain`.
 *
 * Side-effect module, imported from main.ts as import #2: after
 * `installAppDataPaths` (log path) and `installNodeCaDenylist`, and BEFORE
 * `installSentry`, whose `Sentry.init` registers six `ipcMain.on` listeners,
 * and before the reply-size patch and every handler module. Listeners that
 * exist before this import (electron-log's, Electron's own) are re-registered
 * through the gate when it installs. Pinned by `ipcLockWiring-4274.test.ts`.
 *
 * In L1 nothing in production sets the lock, so the gate never refuses.
 */
import { ipcMain, shell, type BrowserWindow } from "electron";
import log from "electron-log";
import { installIpcLockGate, verifyIpcLockGateCoverage, type GateTarget } from "../services/windowLock/ipcLockGate";
import { isWindowLocked } from "../services/windowLock/lockState";
import { attachMainWindowLockGuards, type GuardedWindow } from "../services/windowLock/mainWindowGuards";
import { noticeRefusalTo } from "../services/windowLock/refusalNotice";

const target = ipcMain as unknown as GateTarget;

installIpcLockGate(target, {
  isLocked: isWindowLocked,
  log: (line) => log.info(line),
  // BACKLOG-4274 (L3b): a window showing the app while locked switches to the lock screen.
  onRefused: (event) => {
    noticeRefusalTo(event);
  },
});

/** The push filter and the window-open handler, for a main window. Called from `createWindow()`. */
export function guardMainWindow(win: BrowserWindow): void {
  attachMainWindowLockGuards(win as unknown as GuardedWindow, {
    isLocked: isWindowLocked,
    openExternal: (url) => shell.openExternal(url),
    log: (line) => log.info(line),
  });
}

/**
 * Log whether every `ipcMain` listener and invoke handler went through the gate.
 * Called from main.ts once the handlers are registered. Never throws.
 */
export function reportIpcLockGateCoverage(): void {
  try {
    const { ungated, invokeHandlersReadable } = verifyIpcLockGateCoverage(target);
    if (ungated.length > 0) {
      log.warn(`[IpcLockGate] registered outside the gate: ${ungated.join(", ")}`);
    } else {
      log.info("[IpcLockGate] coverage: every ipcMain listener went through the gate");
    }
    if (!invokeHandlersReadable) {
      log.warn("[IpcLockGate] invoke handler table unreadable: invoke coverage UNKNOWN");
    }
  } catch {
    // Diagnostics only.
  }
}
