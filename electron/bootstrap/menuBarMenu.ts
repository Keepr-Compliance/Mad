/**
 * BACKLOG-4274 P5a: the menu-bar icon's menu, as data. Pure: its only inputs
 * are the gate, the check interval, the last check time, the last upload
 * outcome, the window-lock state and whether an update is downloaded.
 */
import type { GateState } from "../types/ipc/window-api-background-sync";
import { MENU_BAR_TEXT } from "./menuBarText";

export type MenuBarAction = "check-now" | "open" | "quit" | "install-update" | "toggle-open-at-login";

export type MenuBarItem =
  | { kind: "status"; label: string }
  | { kind: "action"; label: string; action: MenuBarAction; enabled: boolean; checked?: boolean }
  | { kind: "separator" };

export interface MenuBarInput {
  gate: GateState;
  /** The session user's check interval in minutes, or null when not resolved. */
  checkMinutes: number | null;
  lastCheckedAt: number | null;
  /** The last upload pass outcome for the session user, or null. */
  lastOutcome: string | null;
  locked: boolean;
  updateReady: boolean;
  /**
   * P5a PR B: whether the login item is on, as the system reports it now; null or absent = no "open at login" item
   * (the login-item controller is not installed, e.g. off macOS).
   */
  openAtLogin?: boolean | null;
}

/** One status line for the gate, or null when there is none to show. */
export function statusLine(input: MenuBarInput): string | null {
  if (input.locked) return MENU_BAR_TEXT.locked;
  switch (input.gate.reason) {
    case "running":
      if (input.lastOutcome === "offline") return MENU_BAR_TEXT.pausedOffline;
      return input.checkMinutes !== null ? MENU_BAR_TEXT.checking.replace("{n}", String(input.checkMinutes)) : null;
    case "check_off":
      return MENU_BAR_TEXT.checkOff;
    case "paused_refused":
      return input.lastOutcome === "other_computer" ? MENU_BAR_TEXT.pausedOtherComputer : MENU_BAR_TEXT.problem;
    default:
      return null;
  }
}

/** The menu's items. While the window is locked: the locked line, Open and Quit only. */
export function buildMenuBarItems(input: MenuBarInput, formatTime: (at: number) => string): MenuBarItem[] {
  const items: MenuBarItem[] = [];
  const status = statusLine(input);
  if (status !== null) items.push({ kind: "status", label: status });
  if (!input.locked && input.lastCheckedAt !== null) {
    items.push({ kind: "status", label: MENU_BAR_TEXT.lastChecked.replace("{time}", formatTime(input.lastCheckedAt)) });
  }
  if (items.length > 0) items.push({ kind: "separator" });
  if (!input.locked) {
    items.push({ kind: "action", label: MENU_BAR_TEXT.checkNow, action: "check-now", enabled: input.gate.sRun });
  }
  items.push({ kind: "action", label: MENU_BAR_TEXT.open, action: "open", enabled: true });
  if (!input.locked && input.updateReady) {
    items.push({ kind: "action", label: MENU_BAR_TEXT.restartToUpdate, action: "install-update", enabled: true });
  }
  // P5a PR B: a switch that changes this Mac's login items is not offered from a locked window.
  if (!input.locked && typeof input.openAtLogin === "boolean") {
    items.push({ kind: "separator" });
    items.push({
      kind: "action",
      label: MENU_BAR_TEXT.openAtLogin,
      action: "toggle-open-at-login",
      enabled: true,
      checked: input.openAtLogin,
    });
  }
  items.push({ kind: "separator" });
  items.push({ kind: "action", label: MENU_BAR_TEXT.quit, action: "quit", enabled: true });
  return items;
}
