/**
 * BACKLOG-4274 P5a: the menu-bar icon (macOS only).
 *
 * Installed once from `whenReady`, after the Keepr Cloud engine. The icon is
 * shown while Keepr Cloud is on here for the signed-in user (gate S-ON) and
 * removed otherwise. Its menu is built by `menuBarMenu.ts` from status only, each time the icon is clicked.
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
    // `checked` is the person's choice (the opposite of the drawn tick); the next opening reads the tick again.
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
        // The click acts on the tick this menu was drawn with (built when it opened): the person's choice is its
        // opposite. Never Electron's toggled model value, which a later write could have changed underneath.
        click: (menuItem) => {
          if (menuItem) runAction(item.action, scheduler, deps, !item.checked);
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

/**
 * Builds the menu from the state at this moment, including macOS's own answer for the login item, or null when the
 * icon should not exist.
 */
function buildMenu(scheduler: BackgroundSyncScheduler, deps: MenuBarDeps): Menu | null {
  const status = scheduler.getStatus();
  if (!status.gate.sOn) return null;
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
  return Menu.buildFromTemplate(toTemplate(items, scheduler, deps));
}

/**
 * The icon was clicked: build the menu now and show it. The menu is never set on the icon in advance, so what opens
 * is always read at the moment of opening (a change made in System Settings shows on the first opening), and nothing
 * replaces a menu while it is open.
 */
function openMenu(scheduler: BackgroundSyncScheduler, deps: MenuBarDeps): void {
  if (quitting || !tray) return;
  try {
    const menu = buildMenu(scheduler, deps);
    if (menu) tray.popUpContextMenu(menu);
  } catch {
    void logService.warn("[MenuBar] menu open failed", MODULE);
  }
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
      // Every click is a click: a quick second click must open the menu too, not arrive as a double-click.
      tray.setIgnoreDoubleClickEvents(true);
      const open = () => openMenu(scheduler, deps);
      tray.on("click", open);
      tray.on("right-click", open);
    }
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
