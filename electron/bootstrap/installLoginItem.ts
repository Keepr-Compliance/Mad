/**
 * BACKLOG-4274 P5a PR B: "open Keepr at login" — the controller (macOS only).
 *
 * Installed once from `whenReady`, after the Keepr Cloud engine. It
 *   - ASKS once, when the person turns Keepr Cloud on here (owner row 684f143e: Keepr asks, explains it is needed for
 *     Keepr Cloud sync to work properly, and turns it on only on yes). The answer is recorded in
 *     `<userData>/login-item-asked.json`; the question is never asked again on this Mac profile. Not shown while the
 *     window is locked: it waits for the unlock in this process;
 *   - removes the login item Keepr added (owner record, loginItem.ts) on the explicit turn-off events only (plan
 *     review MF-5): Keepr Cloud turned off here, an install rebind, and a `not_enabled` pass outcome confirmed by a
 *     direct row read (database open, not quitting). Never on the gate's `cloud_off_here`, which a quit can produce.
 *     Sign-out and the end of a lock hold keep it (plan C "Two states");
 *   - gives the menu-bar menu its "open at login" item (owner row 78d6392d): checked = what the system reports now.
 *
 * Off macOS nothing is created, subscribed or asked. Never throws.
 */
import * as fs from "fs";
import * as path from "path";
import type { GateState } from "../types/ipc/window-api-background-sync";
import type { CloudSyncLocalOffEvent, PassOutcomeEvent } from "../services/backgroundSync/ports";
import {
  logLoginItemAtStart,
  readOpenAtLogin,
  removeLoginItemKeeprAdded,
  setOpenAtLogin,
  type OpenAtLoginState,
  type RemovalCause,
} from "../services/backgroundSync/loginItem";
import logService from "../services/logService";
import { MENU_BAR_TEXT } from "./menuBarText";

const MODULE = "LoginItem";
export const ASKED_FILE = "login-item-asked.json";

export interface LoginItemServiceHooks {
  onCloudSyncLocalOff(l: (e: CloudSyncLocalOffEvent) => void): () => void;
  onPassOutcome(l: (e: PassOutcomeEvent) => void): () => void;
  onTurnedOnHere(l: (e: { userId: string }) => void): () => void;
}

export interface LoginItemControllerDeps {
  platform: string;
  service: LoginItemServiceHooks | null;
  gate: () => GateState | null;
  sessionUser: () => Promise<string | null>;
  /** True only when the session user's own row says enabled = 0, read now, database open, not quitting. */
  cloudOffHereForSessionUser: () => Promise<boolean>;
  isQuitting: () => boolean;
  isLocked: () => boolean;
  onLockChange: (l: () => void) => () => void;
  /** Shows the question. true = yes, false = no, null = it could not be shown. */
  ask: () => Promise<boolean | null>;
  hasAsked: () => boolean;
  recordAsked: (answer: "yes" | "no") => void;
  loginItem: {
    read: () => OpenAtLoginState;
    set: (on: boolean) => OpenAtLoginState;
    removeKeeprAdded: (cause: RemovalCause) => void;
    logAtStart: () => void;
  };
}

let deps: LoginItemControllerDeps | null = null;
let askInFlight = false;
let pendingAskUser: string | null = null;
const unsubscribers: Array<() => void> = [];
const changeListeners = new Set<() => void>();

function emitChanged(): void {
  for (const l of [...changeListeners]) {
    try {
      l();
    } catch {
      /* a listener fault never stops the others */
    }
  }
}

/** The menu bar re-reads its "open at login" item when this fires (after a switch or an answered question). */
export function onOpenAtLoginChanged(listener: () => void): () => void {
  changeListeners.add(listener);
  return () => changeListeners.delete(listener);
}

/** For the menu: whether the login item is on now, or null when there is no item (controller not installed). */
export function openAtLoginForMenu(): boolean | null {
  if (!deps) return null;
  try {
    return deps.loginItem.read().on;
  } catch {
    return null;
  }
}

/** The menu item's click. Refused while the window is locked. Toggles from a fresh read, never from the checkbox. */
export function toggleOpenAtLoginFromMenu(): void {
  if (!deps) return;
  try {
    if (deps.isLocked()) return;
    const now = deps.loginItem.read().on;
    deps.loginItem.set(!now);
  } catch {
    void logService.warn("[LoginItem] menu switch failed", MODULE);
  }
  emitChanged();
}

async function maybeAsk(userId: string, fromPending: boolean): Promise<void> {
  const d = deps;
  if (!d || askInFlight) return;
  try {
    if (d.hasAsked()) return;
    if (fromPending && !d.gate()?.sOn) {
      pendingAskUser = null;
      return;
    }
    if (d.isLocked()) {
      pendingAskUser = userId;
      return;
    }
    askInFlight = true;
    pendingAskUser = null;
    const answer = await d.ask();
    if (answer === null) return;
    // Answered while the window locked: the answer is discarded and the question waits for the unlock.
    if (d.isLocked()) {
      pendingAskUser = userId;
      return;
    }
    if (answer === false) {
      d.recordAsked("no");
      return;
    }
    // Yes: only while Keepr Cloud is still on here for the same person, and the app is not quitting.
    if (d.isQuitting() || !d.gate()?.sOn) return;
    if ((await d.sessionUser()) !== userId) return;
    if (d.isQuitting() || d.isLocked()) return;
    d.loginItem.set(true);
    d.recordAsked("yes");
    emitChanged();
  } catch {
    void logService.warn("[LoginItem] question failed", MODULE);
  } finally {
    askInFlight = false;
  }
}

async function onPassOutcome(e: PassOutcomeEvent): Promise<void> {
  const d = deps;
  if (!d || e.kind !== "summary" || e.outcome !== "not_enabled") return;
  try {
    if (await d.cloudOffHereForSessionUser()) {
      d.loginItem.removeKeeprAdded("not_enabled");
      emitChanged();
    }
  } catch {
    /* never a pass failure */
  }
}

// ------------------------------------------------------------ production wiring (required lazily)

/**
 * Review MF-5: "Keepr Cloud is off here" only from the session user's own row, read now: enabled = 0, with the
 * database open and the app not quitting, before and after the session read. A failed read, no row, no project or no
 * session user is NOT off. Never throws.
 */
export async function cloudOffHereByRow(r: {
  isQuitting: () => boolean;
  dbOpen: () => boolean;
  projectRef: string | null;
  sessionUser: () => Promise<string | null>;
  readRow: (projectRef: string, userId: string) => { enabled: number } | null;
}): Promise<boolean> {
  try {
    const open = () => !r.isQuitting() && r.dbOpen();
    if (!r.projectRef || !open()) return false;
    const userId = await r.sessionUser();
    if (!userId || !open()) return false;
    const row = r.readRow(r.projectRef, userId);
    return row !== null && row.enabled === 0;
  } catch {
    return false;
  }
}

function askedFile(): string {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  const { app } = require("electron") as typeof import("electron");
  return path.join(app.getPath("userData"), ASKED_FILE);
}

function productionDeps(): LoginItemControllerDeps {
  /* eslint-disable @typescript-eslint/no-var-requires */
  const { dialog } = require("electron") as typeof import("electron");
  const handlers = require("../handlers/cloudSyncHandlers") as typeof import("../handlers/cloudSyncHandlers");
  const { isQuitting } = require("./quitState") as typeof import("./quitState");
  const lock = require("../services/windowLock/lockState") as typeof import("../services/windowLock/lockState");
  /* eslint-enable @typescript-eslint/no-var-requires */
  const service = handlers.getCloudSyncService();
  const scheduler = handlers.getBackgroundSyncScheduler();
  return {
    platform: process.platform,
    service,
    gate: () => scheduler?.getStatus().gate ?? null,
    sessionUser: async () => (service ? service.localSessionUser() : null),
    cloudOffHereForSessionUser: () => {
      /* eslint-disable @typescript-eslint/no-var-requires */
      const databaseService = (require("../services/databaseService") as typeof import("../services/databaseService")).default;
      const { getRawDatabase } = require("../services/db/core/dbConnection") as typeof import("../services/db/core/dbConnection");
      const { getSettings } = require("../services/db/cloudSyncDbService") as typeof import("../services/db/cloudSyncDbService");
      const { projectRefFromUrl } = require("../services/cloudSync/environment") as typeof import("../services/cloudSync/environment");
      /* eslint-enable @typescript-eslint/no-var-requires */
      return cloudOffHereByRow({
        isQuitting,
        dbOpen: () => databaseService.isInitialized(),
        projectRef: projectRefFromUrl(process.env.SUPABASE_URL),
        sessionUser: async () => (service ? service.localSessionUser() : null),
        readRow: (ref, userId) => getSettings(getRawDatabase() as unknown as Parameters<typeof getSettings>[0], ref, userId),
      });
    },
    isQuitting,
    isLocked: lock.isWindowLocked,
    onLockChange: lock.onWindowLockChange,
    ask: async () => {
      try {
        const r = await dialog.showMessageBox({
          type: "question",
          message: MENU_BAR_TEXT.askMessage,
          detail: MENU_BAR_TEXT.askDetail,
          buttons: [MENU_BAR_TEXT.askYes, MENU_BAR_TEXT.askNo],
          defaultId: 0,
          cancelId: 1,
          noLink: true,
        });
        return r.response === 0;
      } catch {
        return null;
      }
    },
    hasAsked: () => {
      try {
        return fs.statSync(askedFile()).isFile();
      } catch {
        return false;
      }
    },
    recordAsked: (answer) => {
      const file = askedFile();
      const tmp = `${file}.${process.pid}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify({ v: 1, answer, at: new Date().toISOString() }) + "\n");
      fs.renameSync(tmp, file);
    },
    loginItem: {
      read: () => readOpenAtLogin(),
      set: (on) => setOpenAtLogin(on),
      removeKeeprAdded: (cause) => removeLoginItemKeeprAdded(cause),
      logAtStart: () => logLoginItemAtStart(),
    },
  };
}

/** Installs the controller from main.ts. Idempotent; inert off macOS and when Keepr Cloud is not installed. Never throws. */
export function installLoginItem(): void {
  if (deps || process.platform !== "darwin") return;
  try {
    installLoginItemWith(productionDeps());
  } catch {
    void logService.warn("[LoginItem] not installed this launch", MODULE);
  }
}

/** The controller with its dependencies given (tests drive this directly). */
export function installLoginItemWith(d: LoginItemControllerDeps): void {
  if (deps) return;
  try {
    if (d.platform !== "darwin") return;
    d.loginItem.logAtStart();
    if (!d.service) return;
    deps = d;
    unsubscribers.push(
      d.service.onCloudSyncLocalOff((e) => {
        pendingAskUser = null;
        d.loginItem.removeKeeprAdded(e.cause);
        emitChanged();
      }),
    );
    unsubscribers.push(d.service.onPassOutcome((e) => void onPassOutcome(e)));
    unsubscribers.push(d.service.onTurnedOnHere((e) => void maybeAsk(e.userId, false)));
    unsubscribers.push(
      d.onLockChange(() => {
        if (pendingAskUser !== null && !d.isLocked()) void maybeAsk(pendingAskUser, true);
      }),
    );
  } catch {
    void logService.warn("[LoginItem] not installed this launch", MODULE);
  }
}

/** Tests only. */
export function resetLoginItemForTests(): void {
  for (const off of unsubscribers.splice(0)) off();
  changeListeners.clear();
  deps = null;
  askInFlight = false;
  pendingAskUser = null;
}

/**
 * Review MF-8: one log line per `activate`, with the time since start and whether the main window already exists.
 * Registered at module load in main.ts (before whenReady), so an `activate` that arrives before the window is created
 * is seen. Logs only: it shows and creates nothing (main.ts's own handler does that). macOS only.
 */
export function installActivateTimingLog(
  appLike: { on(event: "activate", l: () => void): unknown },
  hasMainWindow: () => boolean,
  startedAt: number,
  platform: string = process.platform,
): void {
  if (platform !== "darwin") return;
  try {
    appLike.on("activate", () => {
      try {
        void logService.info("[LoginItem] activate", MODULE, { msSinceStart: Date.now() - startedAt, mainWindow: hasMainWindow() });
      } catch {
        /* logging only */
      }
    });
  } catch {
    /* logging only */
  }
}
