/**
 * BACKLOG-4274 P5a PR B: "open Keepr at login" — the controller (macOS only).
 *
 * Installed once from `whenReady`, after the Keepr Cloud engine. It
 *   - ASKS (owner row 684f143e: Keepr asks, explains it is needed for Keepr Cloud sync to work properly, and turns it
 *     on only on yes) when the policy in loginItemAskPolicy.ts says so: a run that can register the item sees Keepr
 *     Cloud on here with no recorded answer. The answer is recorded in `<userData>/login-item-asked.json`. Not shown
 *     while the window is locked: it waits for the unlock in this process. A packaged copy that cannot register the
 *     item (outside /Applications, no release marker) asks nothing, shows no item and writes no login-item file;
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
  loginItemAvailable,
  logLoginItemAtStart,
  readOpenAtLogin,
  removeLoginItemKeeprAdded,
  setOpenAtLogin,
  type OpenAtLoginState,
  type RemovalCause,
} from "../services/backgroundSync/loginItem";
import logService from "../services/logService";
import { MENU_BAR_TEXT } from "./menuBarText";
import { answerAfterTurnOffRemoval, askDecision, tickFor, type RecordedAnswer } from "./loginItemAskPolicy";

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
  onGateChanged: (l: (g: GateState) => void) => () => void;
  sessionUser: () => Promise<string | null>;
  /**
   * The session user's id when their own row says enabled = 0, read now, database open, not quitting; otherwise
   * null.
   */
  cloudOffHereForSessionUser: () => Promise<string | null>;
  isQuitting: () => boolean;
  isLocked: () => boolean;
  onLockChange: (l: () => void) => () => void;
  /** A Keepr window is shown now (PR C seam: hidden start keeps this false until the window is shown). */
  windowVisible: () => boolean;
  /** Fires when a Keepr window is shown or focused, so a held question can be shown then. */
  onWindowShown: (l: () => void) => () => void;
  /** Shows the question. true = yes, false = no, null = it could not be shown. */
  ask: () => Promise<boolean | null>;
  readAnswer: () => RecordedAnswer;
  /** Records the answer; null clears it. */
  recordAnswer: (answer: RecordedAnswer) => void;
  loginItem: {
    /** Whether this run offers the item at all (a refused packaged copy: false). */
    available: () => boolean;
    read: () => OpenAtLoginState;
    set: (on: boolean, addedBy: string | null) => OpenAtLoginState;
    removeKeeprAdded: (cause: RemovalCause, forUser: string | null) => boolean;
    logAtStart: () => void;
  };
}

let deps: LoginItemControllerDeps | null = null;
let askInFlight = false;
let pendingAsk = false;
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

/**
 * For the menu: whether the login item is on now (the system's answer), or null when there is no item: controller
 * not installed, or a run that cannot register it (a refused packaged copy).
 */
export function openAtLoginForMenu(): boolean | null {
  if (!deps) return null;
  try {
    if (!deps.loginItem.available()) return null;
    const r = deps.loginItem.read();
    return r.status === "unavailable" ? null : tickFor(r.status);
  } catch {
    return null;
  }
}

/**
 * The menu item's click. `checked` is the person's choice: the opposite of the tick the menu was drawn with. It is
 * applied as is (never inverted from a fresh read, which a stale tick would turn into the opposite of their choice);
 * the next opening of the menu shows macOS's read-back. Refused while the window is locked.
 */
export function toggleOpenAtLoginFromMenu(checked: boolean): void {
  const d = deps;
  if (!d) return;
  void (async () => {
    try {
      if (d.isLocked() || !d.loginItem.available()) return;
      const user = checked ? await d.sessionUser() : null;
      if (d.isLocked()) return;
      d.loginItem.set(checked, user);
    } catch {
      void logService.warn("[LoginItem] menu switch failed", MODULE);
    }
    emitChanged();
  })();
}

/** Applies the policy (loginItemAskPolicy.ts) and, when it says so, shows the question. */
async function maybeAsk(cloudOnHere: boolean): Promise<void> {
  const d = deps;
  if (!d) return;
  try {
    const decision = askDecision({
      platform: d.platform,
      available: d.loginItem.available(),
      cloudOnHere,
      locked: d.isLocked(),
      windowVisible: d.windowVisible(),
      inFlight: askInFlight,
      answer: d.readAnswer(),
      status: d.loginItem.read().status,
    });
    if (decision === "wait_for_unlock" || decision === "wait_for_window") pendingAsk = true;
    if (decision !== "ask") return;
  } catch {
    return;
  }
  askInFlight = true;
  pendingAsk = false;
  try {
    const userId = await d.sessionUser();
    if (!userId) return;
    const answer = await d.ask();
    if (answer === null) return;
    // Answered while the window locked: the answer is discarded and the question waits for the unlock.
    if (d.isLocked()) {
      pendingAsk = true;
      return;
    }
    if (answer === false) {
      d.recordAnswer("no");
      return;
    }
    // Yes: only while Keepr Cloud is still on here for the same person, and the app is not quitting.
    if (d.isQuitting() || !d.gate()?.sOn) return;
    if ((await d.sessionUser()) !== userId) return;
    if (d.isQuitting() || d.isLocked()) return;
    d.loginItem.set(true, userId);
    d.recordAnswer("yes");
    emitChanged();
  } catch {
    void logService.warn("[LoginItem] question failed", MODULE);
  } finally {
    askInFlight = false;
  }
}

/** Keepr Cloud turned off: remove the item Keepr added, then let the policy decide what the recorded answer becomes. */
function removeOnTurnOff(d: LoginItemControllerDeps, cause: RemovalCause, forUser: string | null): void {
  const removed = d.loginItem.removeKeeprAdded(cause, forUser);
  const before = d.readAnswer();
  const after = answerAfterTurnOffRemoval(before, removed);
  if (after !== before) d.recordAnswer(after);
  emitChanged();
}

async function onPassOutcome(e: PassOutcomeEvent): Promise<void> {
  const d = deps;
  if (!d || e.kind !== "summary" || e.outcome !== "not_enabled") return;
  try {
    const offFor = await d.cloudOffHereForSessionUser();
    if (offFor) removeOnTurnOff(d, "not_enabled", offFor);
  } catch {
    /* never a pass failure */
  }
}

// ------------------------------------------------------------ production wiring (required lazily)

/**
 * Review MF-5: "Keepr Cloud is off here" only from the session user's own row, read now: enabled = 0, with the
 * database open and the app not quitting, before and after the session read. A failed read, no row, no project or no
 * session user is NOT off. Returns the user whose row says off, or null. Never throws.
 */
export async function cloudOffHereByRow(r: {
  isQuitting: () => boolean;
  dbOpen: () => boolean;
  projectRef: string | null;
  sessionUser: () => Promise<string | null>;
  readRow: (projectRef: string, userId: string) => { enabled: number } | null;
}): Promise<string | null> {
  try {
    const open = () => !r.isQuitting() && r.dbOpen();
    if (!r.projectRef || !open()) return null;
    const userId = await r.sessionUser();
    if (!userId || !open()) return null;
    const row = r.readRow(r.projectRef, userId);
    return row !== null && row.enabled === 0 ? userId : null;
  } catch {
    return null;
  }
}

/** The recorded answer. A file that exists but cannot be read as yes counts as "no" (never nag). */
export function readAnswerFile(file: string): RecordedAnswer {
  let text: string;
  try {
    text = fs.readFileSync(file, "utf8");
  } catch {
    return null;
  }
  try {
    return (JSON.parse(text) as { answer?: unknown }).answer === "yes" ? "yes" : "no";
  } catch {
    return "no";
  }
}

function askedFile(): string {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  const { app } = require("electron") as typeof import("electron");
  return path.join(app.getPath("userData"), ASKED_FILE);
}

function productionDeps(): LoginItemControllerDeps {
  /* eslint-disable @typescript-eslint/no-var-requires */
  const { app, dialog } = require("electron") as typeof import("electron");
  const { getMainWindow } = require("../windowRegistry") as typeof import("../windowRegistry");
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
    onGateChanged: (l) => (scheduler ? scheduler.onGateChanged(l) : () => undefined),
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
    windowVisible: () => {
      const w = getMainWindow();
      return !!w && !w.isDestroyed() && w.isVisible();
    },
    onWindowShown: (l) => {
      const handler = () => l();
      app.on("browser-window-focus", handler);
      return () => app.removeListener("browser-window-focus", handler);
    },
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
    readAnswer: () => readAnswerFile(askedFile()),
    recordAnswer: (answer) => {
      const file = askedFile();
      if (answer === null) {
        fs.rmSync(file, { force: true });
        return;
      }
      const tmp = `${file}.${process.pid}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify({ v: 1, answer, at: new Date().toISOString() }) + "\n");
      fs.renameSync(tmp, file);
    },
    loginItem: {
      available: () => loginItemAvailable(),
      read: () => readOpenAtLogin(),
      set: (on, addedBy) => setOpenAtLogin(on, undefined, addedBy),
      removeKeeprAdded: (cause, forUser) => removeLoginItemKeeprAdded(cause, forUser),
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
        pendingAsk = false;
        removeOnTurnOff(d, e.cause, e.scope === "user" ? e.userId : null);
      }),
    );
    unsubscribers.push(d.service.onPassOutcome((e) => void onPassOutcome(e)));
    // The turn-on event itself says Keepr Cloud is on here, before the gate has re-read the row.
    unsubscribers.push(d.service.onTurnedOnHere(() => void maybeAsk(true)));
    // Keepr Cloud seen on here (a start, a sign-in, or a turn-on made by a copy that could not register the item).
    unsubscribers.push(
      d.onGateChanged((g) => {
        if (g.sOn) void maybeAsk(true);
      }),
    );
    unsubscribers.push(
      d.onLockChange(() => {
        if (pendingAsk && !d.isLocked()) void maybeAsk(d.gate()?.sOn === true);
      }),
    );
    unsubscribers.push(
      d.onWindowShown(() => {
        if (pendingAsk) void maybeAsk(d.gate()?.sOn === true);
      }),
    );
    if (d.gate()?.sOn) void maybeAsk(true);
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
  pendingAsk = false;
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
