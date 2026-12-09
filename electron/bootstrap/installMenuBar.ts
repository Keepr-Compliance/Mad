/**
 * BACKLOG-4274 P5a: the menu-bar icon (macOS only).
 *
 * Installed once from `whenReady`, after the Keepr Cloud engine. The icon is
 * shown while Keepr Cloud is on here for the signed-in user (gate S-ON) and
 * removed otherwise. Its menu is built by `menuBarMenu.ts` from status only.
 * "Open Keepr" shows the existing main window (or creates it, as the Dock
 * icon does); "Quit Keepr" is `app.quit()`, the same quit as Cmd-Q.
 *
 * On any other platform nothing is created or subscribed. Never throws.
 */
import * as fs from "fs";
import * as path from "path";
import { app, Menu, Tray, nativeImage } from "electron";
import type { MenuItemConstructorOptions, NativeImage } from "electron";
import { autoUpdater } from "electron-updater";
import { getBackgroundSyncScheduler } from "../handlers/cloudSyncHandlers";
import { installDownloadedUpdate } from "../handlers/updaterHandlers";
import type { BackgroundSyncScheduler } from "../services/backgroundSync/backgroundSyncScheduler";
import { isSelfUpdateDisabled } from "../services/selfUpdatePolicy";
import { isWindowLocked, onWindowLockChange } from "../services/windowLock/lockState";
import logService from "../services/logService";
import { bringAppToFront } from "../utils/bringAppToFront";
import { getMainWindow } from "../windowRegistry";
import { MENU_BAR_TEXT } from "./menuBarText";
import { onOpenAtLoginChanged, openAtLoginForMenu, toggleOpenAtLoginFromMenu } from "./installLoginItem";
import { buildMenuBarItems, type MenuBarAction, type MenuBarItem } from "./menuBarMenu";

const MODULE = "MenuBar";
/** P5a PR B: the "open at login" checkbox's menu id. */
const OPEN_AT_LOGIN_ID = "open-at-login";

export interface MenuBarDeps {
  /** main.ts createWindow: used by "Open Keepr" only when no main window exists. */
  createWindow: () => void;
}

/** Module-level, so the icon is never garbage-collected and never created twice. */
let tray: Tray | null = null;
let installed = false;
let updateReady = false;
let imageUnavailableLogged = false;
/** Set at will-quit, before the icon is destroyed: a status event after that must not create it again. */
let quitting = false;
/** Tests only: what install subscribed, so a reset can remove it. */
const unsubscribers: Array<() => void> = [];

/** Reads the template image (1x and 2x) from the app's own files. An unreadable file gives an empty image. */
export function loadMenuBarImage(): NativeImage {
  const dir = path.join(app.getAppPath(), "electron", "assets");
  let image: NativeImage;
  try {
    image = nativeImage.createFromBuffer(fs.readFileSync(path.join(dir, "trayTemplate.png")));
  } catch {
    return nativeImage.createEmpty();
  }
  try {
    image.addRepresentation({ scaleFactor: 2, buffer: fs.readFileSync(path.join(dir, "trayTemplate@2x.png")) });
  } catch {
    /* the 1x image is enough */
  }
  image.setTemplateImage(true);
  return image;
}

function formatTime(at: number): string {
  return new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function openMainWindow(deps: MenuBarDeps): void {
  const existing = getMainWindow();
  if (existing && !existing.isDestroyed()) {
    bringAppToFront(existing);
    return;
  }
  deps.createWindow();
}

function runAction(action: MenuBarAction, scheduler: BackgroundSyncScheduler, deps: MenuBarDeps, checked = false): void {
  try {
    if (action === "open") openMainWindow(deps);
    else if (action === "quit") app.quit();
    // A menu built before the window locked never runs the other actions.
    else if (isWindowLocked()) return;
    else if (action === "check-now") scheduler.checkNow();
    else if (action === "install-update") installDownloadedUpdate();
    // The checkbox's new checked value is the person's choice; it is applied, then the tick is re-read.
    else if (action === "toggle-open-at-login") toggleOpenAtLoginFromMenu(checked);
  } catch {
    void logService.warn("[MenuBar] action failed", MODULE, { action });
  }
}

function toTemplate(items: MenuBarItem[], scheduler: BackgroundSyncScheduler, deps: MenuBarDeps): MenuItemConstructorOptions[] {
  return items.map((item): MenuItemConstructorOptions => {
    if (item.kind === "separator") return { type: "separator" };
    if (item.kind === "status") return { label: item.label, enabled: false };
    if (item.checked !== undefined) {
      return {
        id: OPEN_AT_LOGIN_ID,
        type: "checkbox",
        label: item.label,
        checked: item.checked,
        enabled: item.enabled,
        // Electron passes the clicked item, already toggled: its `checked` is the person's choice.
        click: (menuItem) => {
          if (menuItem && typeof menuItem.checked === "boolean") runAction(item.action, scheduler, deps, menuItem.checked);
        },
      };
    }
    return { label: item.label, enabled: item.enabled, click: () => runAction(item.action, scheduler, deps) };
  });
}

function destroyTray(): void {
  if (!tray) return;
  try {
    tray.destroy();
  } catch {
    /* already gone */
  }
  tray = null;
}

function refresh(scheduler: BackgroundSyncScheduler, deps: MenuBarDeps): void {
  if (quitting) return;
  try {
    const status = scheduler.getStatus();
    if (!status.gate.sOn) {
      destroyTray();
      return;
    }
    if (!tray) {
      const image = loadMenuBarImage();
      if (image.isEmpty()) {
        if (!imageUnavailableLogged) {
          imageUnavailableLogged = true;
          void logService.warn("[MenuBar] icon image unavailable; no menu-bar icon", MODULE);
        }
        return;
      }
      tray = new Tray(image);
      tray.setToolTip(MENU_BAR_TEXT.tooltip);
    }
    const items = buildMenuBarItems(
      {
        gate: status.gate,
        checkMinutes: status.settings ? status.settings.checkMinutes : null,
        lastCheckedAt: status.lastCheckedAt,
        lastOutcome: status.lastOutcome,
        locked: isWindowLocked(),
        updateReady: updateReady && !isSelfUpdateDisabled(),
        openAtLogin: openAtLoginForMenu(),
      },
      formatTime,
    );
    const menu = Menu.buildFromTemplate(toTemplate(items, scheduler, deps));
    // P5a PR B: the checkbox shows what the system says when the menu opens (System Settings may have changed it).
    menu.on?.("menu-will-show", () => {
      const item = menu.getMenuItemById?.(OPEN_AT_LOGIN_ID);
      const on = item ? openAtLoginForMenu() : null;
      if (item && on !== null) item.checked = on;
    });
    tray.setContextMenu(menu);
  } catch {
    void logService.warn("[MenuBar] refresh failed", MODULE);
  }
}

/** Installs the menu-bar icon's controller. Idempotent; inert off macOS and when the scheduler is not installed. */
export function installMenuBar(deps: MenuBarDeps): void {
  if (installed) return;
  if (process.platform !== "darwin") return;
  try {
    const scheduler = getBackgroundSyncScheduler();
    if (!scheduler) return;
    installed = true;
    const update = () => refresh(scheduler, deps);
    unsubscribers.push(scheduler.onGateChanged(update));
    unsubscribers.push(scheduler.onStatusChanged(update));
    unsubscribers.push(onWindowLockChange(update));
    unsubscribers.push(onOpenAtLoginChanged(update));
    const onDownloaded = () => {
      updateReady = true;
      update();
    };
    autoUpdater.on("update-downloaded", onDownloaded);
    unsubscribers.push(() => autoUpdater.removeListener("update-downloaded", onDownloaded));
    // will-quit, not before-quit: a quit cancelled with "Keep running" keeps the icon.
    app.on("will-quit", () => {
      quitting = true;
      destroyTray();
    });
    update();
  } catch {
    void logService.warn("[MenuBar] not installed this launch", MODULE);
  }
}

/** Tests only. */
export function resetMenuBarForTests(): void {
  for (const off of unsubscribers.splice(0)) off();
  destroyTray();
  installed = false;
  updateReady = false;
  imageUnavailableLogged = false;
  quitting = false;
}
