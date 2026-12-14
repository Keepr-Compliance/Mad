/**
 * BACKLOG-4274 (L2a): lock the window. The only production caller of
 * `setWindowLocked` (pinned by `ipcLockWiring-4274.test.ts`).
 *
 * Order, all in one synchronous run, so there is no moment where the app is on
 * screen and requests are still served:
 *   1. the in-memory lock (`setWindowLocked(true)`): from here every IPC
 *      request and push not allowed while locked is refused, and the menu-bar
 *      icon (subscribed to `onWindowLockChange`) rebuilds;
 *   2. `reportWindowLockEntry()` (sign-out-only state, callbacks in flight);
 *   3. every window other than the main window that is visible is closed;
 *      hidden windows (an export being rendered) are left to finish;
 *   4. interactive waits of both lanes are cancelled;
 *   5. the main window reloads: the renderer's memory is discarded and the
 *      new document asks `lock:get-state` and shows the lock screen; its
 *      back/forward history is cleared once the reload has loaded;
 *   6. the marker (`lockedAt`, `lockReason`, `backgroundHold: true`) is
 *      written to session.json through the serialized `updateSession`. It is
 *      started after the reload is issued and awaited last; a failed write
 *      keeps the lock in memory and is logged.
 * With no window, steps 3 and 5 do nothing.
 *
 * Idempotent: while locked, a second call changes nothing (no second reload).
 * It never signs out, never clears the session, never ends the cloud
 * session and never stops background work.
 */
import logService from "../logService";
import { isWindowLocked, onWindowLockChange, setWindowLocked } from "./lockState";
import { reportWindowLockEntry } from "./lockEntry";
import { resetIpcLockRefusalLog } from "./ipcLockGate";
import { resetDroppedPushLog } from "./mainWindowGuards";
import type { HoldLockReason } from "./holdRules";

export interface LockableWebContents {
  reload(): void;
  once(event: "did-finish-load", listener: () => void): unknown;
  navigationHistory?: { clear(): void };
}

export interface LockableWindow {
  isDestroyed(): boolean;
  isVisible(): boolean;
  close(): void;
  webContents: LockableWebContents;
}

export interface LockWindowDeps {
  mainWindow: () => LockableWindow | null;
  allWindows: () => LockableWindow[];
  cancelInteractiveWaits: () => void;
  persistMarker: (marker: { lockedAt: number; lockReason: HoldLockReason; backgroundHold: true }) => Promise<boolean>;
  now: () => number;
}

let currentReason: HoldLockReason | null = null;
let markerPersisted = false;

onWindowLockChange((state) => {
  if (!state.locked) {
    currentReason = null;
    markerPersisted = false;
  }
});

/** Why the window is locked now, or null when it is not. */
export function windowLockReason(): HoldLockReason | null {
  return isWindowLocked() ? currentReason : null;
}

/** Whether the current lock's marker is confirmed written to session.json. */
export function windowLockMarkerPersisted(): boolean {
  return isWindowLocked() && markerPersisted;
}

function defaultDeps(): LockWindowDeps {
  /* eslint-disable @typescript-eslint/no-require-imports */
  return {
    mainWindow: () => require("../../windowRegistry").getMainWindow() as LockableWindow | null,
    allWindows: () => require("electron").BrowserWindow.getAllWindows() as LockableWindow[],
    cancelInteractiveWaits: () => {
      const { cancelInteractiveWaiters } = require("../backgroundSync/interactiveWait");
      cancelInteractiveWaiters("texts");
      cancelInteractiveWaiters("email");
    },
    persistMarker: (marker) => require("../sessionService").default.updateSession(marker),
    now: () => Date.now(),
  };
  /* eslint-enable @typescript-eslint/no-require-imports */
}

function step(what: string, fn: () => void): void {
  try {
    fn();
  } catch (error) {
    void logService.warn(`[WindowLock] lock step failed: ${what}`, "WindowLock", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
  }
}

/** Lock the window. Returns false when it was already locked (nothing done). */
export async function lockWindow(reason: HoldLockReason, deps: LockWindowDeps = defaultDeps()): Promise<boolean> {
  if (isWindowLocked()) return false;
  // 1. Doors closed first.
  setWindowLocked(true);
  currentReason = reason;
  markerPersisted = false;
  const lockedAt = deps.now();
  // 2.
  reportWindowLockEntry();
  resetIpcLockRefusalLog();
  resetDroppedPushLog();
  const main = (() => {
    try {
      return deps.mainWindow();
    } catch {
      return null;
    }
  })();
  // 3. Other visible windows.
  step("close other windows", () => {
    for (const win of deps.allWindows()) {
      if (win === main || win.isDestroyed() || !win.isVisible()) continue;
      win.close();
    }
  });
  // 4.
  step("cancel interactive waits", () => deps.cancelInteractiveWaits());
  // 5. Discard the renderer's memory.
  if (main && !main.isDestroyed()) {
    step("reload", () => {
      main.webContents.once("did-finish-load", () => {
        try {
          main.webContents.navigationHistory?.clear();
        } catch {
          // History is cleared best-effort; the gate refuses every data request anyway.
        }
      });
      main.webContents.reload();
    });
  }
  void logService.info("[WindowLock] window locked", "WindowLock", { reason });
  // 6. The marker, last.
  try {
    const ok = await deps.persistMarker({ lockedAt, lockReason: reason, backgroundHold: true });
    if (isWindowLocked()) markerPersisted = ok === true;
    if (ok !== true) void logService.warn("[WindowLock] lock marker not written; locked in memory", "WindowLock");
  } catch (error) {
    void logService.warn("[WindowLock] lock marker write failed; locked in memory", "WindowLock", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
  }
  return true;
}
