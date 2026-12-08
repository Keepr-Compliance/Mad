/**
 * Window-lock service — BACKLOG-4274 (L3).
 *
 * The renderer's abstraction over `window.api.lock` and the two database-open
 * calls a locked start makes. Every call here is allowed while the window is
 * locked (`electron/services/windowLock/ipcLockRegistry.json`).
 *
 * A missing bridge or a failed call reads as NOT locked: the main process
 * refuses every data request while locked, so the renderer never has to fail
 * closed — and a start must never be refused because the answer was unknown.
 */
import type { WindowLockView } from "../../electron/types/ipc/window-api-lock";

export type { WindowLockView };

const NOT_LOCKED: WindowLockView = { locked: false };

export const windowLockService = {
  /** `{ locked: false }` unless main answered `locked: true`. */
  async getState(): Promise<WindowLockView> {
    const bridge = typeof window !== "undefined" ? window.api?.lock : undefined;
    if (!bridge || typeof bridge.getState !== "function") return NOT_LOCKED;
    try {
      const view = await bridge.getState();
      if (!view || view.locked !== true) return NOT_LOCKED;
      const name = view.account?.name;
      return typeof name === "string" && name.length > 0 ? { locked: true, account: { name } } : { locked: true };
    } catch {
      return NOT_LOCKED;
    }
  },

  /** Sign out from the lock screen. Main ends the lock and reloads the window on success. */
  async signOut(): Promise<boolean> {
    const bridge = typeof window !== "undefined" ? window.api?.lock : undefined;
    if (!bridge || typeof bridge.signOut !== "function") return false;
    try {
      const result = await bridge.signOut();
      return result?.success === true;
    } catch {
      return false;
    }
  },

  /**
   * A locked start still opens the database (key store check, then the open),
   * so work that runs while the window is locked has it. Never throws: a
   * failure leaves the lock screen up with sign-out available.
   */
  async openDatabaseForLockedStart(): Promise<void> {
    const system = typeof window !== "undefined" ? window.api?.system : undefined;
    if (!system) return;
    try {
      const store = await system.hasEncryptionKeyStore();
      if (!store?.hasKeyStore) return;
      await system.initializeSecureStorage();
    } catch {
      // The lock screen shows either way.
    }
  },
};
