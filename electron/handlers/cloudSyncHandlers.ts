// ============================================
// KEEPR CLOUD — IPC HANDLERS AND ENGINE ROOT (BACKLOG-4243 PR-1 + PR-2)
// ============================================
//
// `installCloudSync()` is the engine's root, called from main.ts at start. It
// registers the `cloud-sync:*` channels and, once the database is ready, runs
// one LOCAL check: a pass timer starts only when Keepr Cloud is on here. A user
// who never turned it on gets no timer and no network call from this file.
//
// Every action needs a validated session user that the Supabase SDK agrees
// with (cloudSyncService `actingUser`). Turning off is never refused for
// reasons other than a missing session.
import { app, ipcMain, net, powerMonitor, shell } from "electron";
import fs from "fs";
import path from "path";
import * as Sentry from "@sentry/electron/main";
import { CloudClient, type RpcTransport } from "../services/cloudSync/cloudClient";
import { CloudSyncService } from "../services/cloudSync/cloudSyncService";
import { desktopFileIo } from "../services/cloudSync/fileIo";
import { isAiAppId } from "../services/cloudSync/aiApps";
import { CloudTodoScreens } from "../services/cloudSync/todoScreens";
import { sendToMainWindow } from "../windowRegistry";
import { notifyChecklistsChanged } from "../services/submissionChecklistPull";
import { devGuardReason, DEV_OVERRIDE_ENV, projectRefFromUrl } from "../services/cloudSync/environment";
import { SessionIdentity } from "../services/cloudSync/session";
import type { SqlDb } from "../services/db/cloudSyncSqlDb";
import { getRawDatabase } from "../services/db/core/dbConnection";
import databaseService from "../services/databaseService";
import { initializationBroadcaster } from "../services/initializationBroadcaster";
import supabaseService from "../services/supabaseService";
import sessionService from "../services/sessionService";
import sessionSecurityService from "../services/sessionSecurityService";
import { onSessionChanged } from "../services/authEvents";
import { getDeviceId } from "../services/deviceService";
import logService from "../services/logService";
import { recordDealEditAuditSync, recordDealRestoreAuditSync } from "../services/cloudSync/restoreAudit";
import { portalOrigin, portalUrl } from "../utils/portalUrl";
import { isStrictFeatureAllowed } from "./featureGateHandlers";
import { BackgroundSyncScheduler } from "../services/backgroundSync/backgroundSyncScheduler";
import { cloudOnHereRow, sessionUserRow } from "../services/backgroundSync/backgroundSyncGate";
import { getSettings } from "../services/db/cloudSyncDbService";
import { installCloudOnHereReader } from "../services/windowLock/holdRules";
import {
  HOLD_PASS_STOP_BOUND_MS,
  installBackgroundHold,
  installHoldBackgroundControl,
  isHeldByMain,
  markBackgroundHoldForStoredUser,
  onHoldCloudOffHere,
  onHoldPassFinished,
} from "../services/windowLock/backgroundHold";
import { setBackgroundSyncSettingsSink } from "../services/backgroundSync/backgroundSyncSettings";
import { ImportLock, installImportLock } from "../services/backgroundSync/importLock";
import { installInteractiveWalkPort } from "../services/backgroundSync/interactiveWalkPort";
import { textsCheck } from "../services/backgroundSync/textsCheck";
import { emailCheck } from "../services/backgroundSync/emailCheck";
import { linkStoredRows } from "../services/backgroundSync/scopedLink";
import { autoLinkNewMessagesForUser } from "../services/autoLinkService";
import { readPreferencesCopy } from "../services/preferencesMirror";
import { isQuitting } from "../bootstrap/quitState";

const MODULE = "CloudSync";

export const CLOUD_SYNC_CHANNELS = [
  "cloud-sync:get-view",
  "cloud-sync:turn-on",
  "cloud-sync:confirm-computer",
  "cloud-sync:turn-off",
  "cloud-sync:forget-other-project",
  "cloud-sync:retry",
  "cloud-sync:pull-now",
  // BACKLOG-4274: the "Sync now" button and the "last synced" label (Settings › Keepr Cloud).
  "cloud-sync:sync-now",
  "cloud-sync:sync-status",
  "cloud-sync:open-ai-apps",
  // BACKLOG-4285: the AI apps block (Settings › Keepr Cloud).
  "cloud-sync:ai-apps-status",
  "cloud-sync:ai-apps-disconnect",
  "cloud-sync:ai-apps-open",
  "cloud-sync:delete-online-not-here",
  "cloud-sync:delete-old-installs",
  "cloud-sync:reclaim-install",
  "cloud-sync:use-this-computer",
  "cloud-sync:list-removed-deals",
  "cloud-sync:restore-deal",
  "cloud-sync:delete-deal-for-good",
  "cloud-sync:local-state",
  "cloud-sync:list-removed-online",
  "cloud-sync:restore-online-deal",
] as const;

/** BACKLOG-4263 PR-6: the todo screens (window.api.cloudTodos). */
export const CLOUD_TODOS_CHANNELS = [
  "cloud-todos:get-for-deal",
  "cloud-todos:dismiss-notice",
  "cloud-todos:history",
  "cloud-todos:list-removed",
  "cloud-todos:restore",
] as const;

/** An id a renderer sends (a string of sane length). */
function idArg(args: unknown, key: string): string | null {
  const v = (args as Record<string, unknown> | null)?.[key];
  return typeof v === "string" && v.length > 0 && v.length <= 200 ? v : null;
}

/** The transaction id a renderer sends (a string of sane length; main reads everything else itself). */
function transactionIdArg(args: unknown): string | null {
  const v = (args as { transactionId?: unknown } | null)?.transactionId;
  return typeof v === "string" && v.length > 0 && v.length <= 200 ? v : null;
}

/** BACKLOG-4263 PR-6: registers the todo screens' channels. */
export function registerCloudTodosHandlers(screens: CloudTodoScreens): void {
  ipcMain.handle("cloud-sync:local-state", () => screens.localState());
  ipcMain.handle("cloud-sync:list-removed-online", () => screens.listRemovedOnline());
  ipcMain.handle("cloud-sync:restore-online-deal", (_event, args: unknown) => {
    const id = idArg(args, "cloudId");
    return id ? screens.restoreOnlineDeal(id) : { success: false, error: "invalid_input" };
  });
  ipcMain.handle("cloud-todos:get-for-deal", (_event, args: unknown) => {
    const id = transactionIdArg(args);
    return id ? screens.forDeal(id) : { on: false, online: false, notices: [], markers: {} };
  });
  ipcMain.handle("cloud-todos:dismiss-notice", (_event, args: unknown) => {
    const n = (args as { noticeId?: unknown } | null)?.noticeId;
    return typeof n === "number" && Number.isInteger(n) && n > 0 ? screens.dismissNotice(n) : { success: false, error: "invalid_input" };
  });
  ipcMain.handle("cloud-todos:history", (_event, args: unknown) => {
    const id = idArg(args, "itemId");
    return id ? screens.history(id) : { success: false, error: "invalid_input", rows: [] };
  });
  ipcMain.handle("cloud-todos:list-removed", (_event, args: unknown) => {
    const id = transactionIdArg(args);
    return id ? screens.listRemovedTodos(id) : { success: false, error: "invalid_input", items: [] };
  });
  ipcMain.handle("cloud-todos:restore", (_event, args: unknown) => {
    const tx = transactionIdArg(args);
    const cloudId = idArg(args, "cloudId");
    const entity = (args as { entity?: unknown } | null)?.entity;
    if (!tx || !cloudId || (entity !== "item" && entity !== "checklist")) return { success: false, error: "invalid_input" };
    return screens.restoreTodo(tx, entity, cloudId);
  });
}

/** Registers the channels against one service. */
export function registerCloudSyncHandlers(service: CloudSyncService): void {
  ipcMain.handle("cloud-sync:get-view", () => service.getView());
  ipcMain.handle("cloud-sync:turn-on", (_event, args: unknown) => {
    const v = (args as { noticeVersion?: unknown } | null)?.noticeVersion;
    if (typeof v !== "number" || !Number.isInteger(v)) return { success: false, error: "invalid_input" };
    return service.turnOn(v);
  });
  ipcMain.handle("cloud-sync:confirm-computer", () => service.confirmComputer());
  ipcMain.handle("cloud-sync:turn-off", () => service.turnOff());
  ipcMain.handle("cloud-sync:forget-other-project", () => service.forgetOtherProject());
  ipcMain.handle("cloud-sync:retry", () => service.retry());
  // BACKLOG-4273: a deal was opened. No arguments: the pass is the scheduled pass, never scoped or forced.
  ipcMain.handle("cloud-sync:pull-now", () => service.requestPull());
  ipcMain.handle("cloud-sync:sync-now", () => service.syncNow());
  ipcMain.handle("cloud-sync:sync-status", () => service.syncStatus());
  ipcMain.handle("cloud-sync:open-ai-apps", () => service.openAiApps());
  // BACKLOG-4285: the renderer sends an app name ("claude" | "chatgpt") or a boolean, never an id or a URL.
  ipcMain.handle("cloud-sync:ai-apps-status", (_event, args: unknown) => {
    const r = (args as { refreshAddress?: unknown } | null)?.refreshAddress;
    return service.aiAppsStatus(r !== false);
  });
  ipcMain.handle("cloud-sync:ai-apps-disconnect", (_event, args: unknown) => {
    const app = (args as { app?: unknown } | null)?.app;
    return isAiAppId(app) ? service.aiAppsDisconnect(app) : { success: false, error: "invalid_input" };
  });
  ipcMain.handle("cloud-sync:ai-apps-open", (_event, args: unknown) => {
    const app = (args as { app?: unknown } | null)?.app;
    return isAiAppId(app) ? service.aiAppsOpen(app) : { success: false, error: "invalid_input" };
  });
  ipcMain.handle("cloud-sync:delete-online-not-here", () => service.deleteOnlineNotHere());
  ipcMain.handle("cloud-sync:delete-old-installs", () => service.deleteOldInstalls());
  ipcMain.handle("cloud-sync:reclaim-install", () => service.reclaimInstall());
  ipcMain.handle("cloud-sync:use-this-computer", () => service.useThisComputer());
  // BACKLOG-4263 PR-4c: deals deleted on this computer, restorable 30 days (Settings › Keepr Cloud › Removed, PR-6).
  ipcMain.handle("cloud-sync:list-removed-deals", () => service.listRemovedDeals());
  ipcMain.handle("cloud-sync:restore-deal", (_event, args: unknown) => {
    const id = transactionIdArg(args);
    return id ? service.restoreDeal(id) : { success: false, error: "invalid_input" };
  });
  ipcMain.handle("cloud-sync:delete-deal-for-good", (_event, args: unknown) => {
    const id = transactionIdArg(args);
    return id ? service.deleteDealForGood(id) : { success: false, error: "invalid_input" };
  });
}

const supabaseTransport: RpcTransport = async (fn, args, signal) => {
  const res = await supabaseService.getClient().rpc(fn, args).abortSignal(signal);
  return {
    data: res.data,
    error: res.error ? { code: (res.error as { code?: unknown }).code } : null,
    status: res.status,
  };
};

function readProductionEnv(): string | null {
  try {
    return fs.readFileSync(path.join(app.getAppPath(), ".env.production"), "utf8");
  } catch {
    return null;
  }
}

let installed: CloudSyncService | null = null;
let backgroundSync: BackgroundSyncScheduler | null = null;
let importLock: ImportLock | null = null;

/** BACKLOG-4274 P5a PR B: the installed Keepr Cloud service (the login item's turn-off and turn-on hooks), or null. */
export function getCloudSyncService(): CloudSyncService | null {
  return installed;
}

/** BACKLOG-4274: the background sync scheduler, or null (not installed, or it failed to install). */
export function getBackgroundSyncScheduler(): BackgroundSyncScheduler | null {
  return backgroundSync;
}

/** BACKLOG-4274 contract C3: the one import lock (P2 / P3 / P4 use it), or null when not installed. */
export function getImportLock(): ImportLock | null {
  return importLock;
}

const BG_MODULE = "BackgroundSync";

/** A registration that throws is logged and skipped; the cloud sync engine still starts. */
function registerGuarded(what: string, register: () => unknown): void {
  try {
    register();
  } catch (error) {
    void logService.warn(`[BackgroundSync] could not register ${what}`, BG_MODULE, { code: error instanceof Error ? error.name : "unknown" });
  }
}

/**
 * BACKLOG-4274: builds the scheduler beside the service. Never throws: a failure logs one warning, and the caller
 * keeps today's wiring (resume kicks the upload) so the cloud sync engine is never lost with it.
 */
function createBackgroundSync(service: CloudSyncService, identity: SessionIdentity, projectRef: string | null): BackgroundSyncScheduler | null {
  try {
    const lock = new ImportLock({
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (handle) => clearTimeout(handle as NodeJS.Timeout),
      log: { warn: (message) => void logService.warn(message, BG_MODULE) },
    });
    const scheduler = new BackgroundSyncScheduler({
      platform: process.platform,
      dbReady: () => databaseService.isInitialized(),
      projectRef,
      currentSession: () => identity.current(),
      getAuthUserId: () => supabaseService.getAuthUserId(),
      readRow: (userId) => sessionUserRow(getRawDatabase() as unknown as SqlDb, projectRef as string, userId),
      readSettingsCopy: async (userId) => (await readPreferencesCopy(userId))?.preferences ?? null,
      texts: textsCheck,
      email: emailCheck,
      linker: {
        scoped: (userId, rows, signal) => linkStoredRows(userId, rows, { signal }),
        full: (userId, signal) => autoLinkNewMessagesForUser(userId, { signal }),
      },
      upload: service,
      lock,
      isQuitting,
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (handle) => clearTimeout(handle as NodeJS.Timeout),
      now: () => Date.now(),
      log: {
        info: (message, meta) => void logService.info(message, BG_MODULE, meta),
        warn: (message, meta) => void logService.warn(message, BG_MODULE, meta),
      },
    });
    service.onPassOutcome((e) => scheduler.onPassOutcome(e));
    service.onCloudSyncLocalOff((e) => scheduler.onCloudSyncLocalOff(e));
    service.onBackOffReset(() => scheduler.onBackOffReset());
    // BACKLOG-4273: a requested pull is skipped while the upload is backed off.
    service.setBackOffReader(() => scheduler.uploadBackedOff());
    setBackgroundSyncSettingsSink((h) => void scheduler.handOffSettings(h));
    importLock = lock;
    // BACKLOG-4274 P3: the interactive callers' wait reads the lock from here.
    installImportLock(lock);
    // BACKLOG-4274 PR-C: the interactive callers' adoption and launch reuse read the scheduler from here.
    installInteractiveWalkPort(scheduler);
    return scheduler;
  } catch (error) {
    void logService.warn("[BackgroundSync] Not installed this launch", BG_MODULE, {
      code: error instanceof Error ? error.name : "unknown",
    });
    return null;
  }
}

/**
 * BACKLOG-4274 (L2a): the window lock reads "Keepr Cloud on here" from the same row and test as the
 * scheduler's gate. Unknown (quitting, database closed, a failed read) answers null, so the lock keeps
 * the flag it stored; no row answers off.
 */
function installWindowLockCloudReader(projectRef: string | null): void {
  installCloudOnHereReader((userId) => {
    if (isQuitting() || !databaseService.isInitialized()) return null;
    if (!projectRef) return false;
    try {
      const row = getSettings(getRawDatabase() as unknown as SqlDb, projectRef, userId);
      return cloudOnHereRow(projectRef, row ? { enabled: row.enabled, local_confirmed_at: row.local_confirmed_at } : null);
    } catch {
      return null;
    }
  });
}

/**
 * BACKLOG-4274 (L2b): the background hold (windowLock/backgroundHold.ts) gets the controls it needs to stop and
 * resume background work, and hears pass outcomes, Keepr Cloud turned off here, and Keepr Cloud turned on. Its
 * restore and minute check start once the database is open (polled: the open is renderer-driven and can happen
 * after the engine's own database-ready wait gives up). Registration failures are logged and skipped.
 */
function installWindowLockBackgroundHold(
  service: CloudSyncService,
  identity: SessionIdentity,
  scheduler: BackgroundSyncScheduler | null,
): void {
  registerGuarded("background hold", () => {
    installHoldBackgroundControl({
      stop: async () => {
        // Order: no user for the background first, then the running check is aborted, then the upload pass.
        identity.invalidate();
        void scheduler?.onSessionChanged();
        await service.stopPassNow(HOLD_PASS_STOP_BOUND_MS);
      },
      resume: (userId) => {
        void scheduler?.onSessionChanged({ kind: "saved", userId });
        service.refreshSchedule();
      },
    });
    service.onPassFinished((e) => void onHoldPassFinished(e));
    service.onCloudSyncLocalOff(() => void onHoldCloudOffHere());
    service.onBackOffReset(() => void markBackgroundHoldForStoredUser());
    const startWhenDbOpen = (): void => {
      let ready = false;
      try {
        ready = databaseService.isInitialized();
      } catch {
        ready = false;
      }
      if (ready) {
        void installBackgroundHold().catch(() => undefined);
        return;
      }
      const t = setTimeout(startWhenDbOpen, 1_000);
      if (typeof t === "object" && t && "unref" in t) t.unref();
    };
    if (process.platform === "darwin") startWhenDbOpen();
  });
}

/**
 * The engine root. Idempotent. Never throws: a failure here logs one WARN and
 * leaves Keepr Cloud off for this launch; the rest of startup continues.
 */
export function installCloudSync(): CloudSyncService | null {
  if (installed) return installed;
  try {
    return installCloudSyncUnguarded();
  } catch (error) {
    void logService.warn("[CloudSync] Not installed this launch", MODULE, {
      code: error instanceof Error ? error.name : "unknown",
    });
    return null;
  }
}

function installCloudSyncUnguarded(): CloudSyncService {
  const identity = new SessionIdentity({
    loadSession: () => sessionService.loadSession(),
    getLastActivity: (token) => sessionSecurityService.getLastActivity(token),
    onSessionChanged,
    // BACKLOG-4274 (L2b): a background-hold session main restored itself (the window may be locked).
    isHeldByMain: (token, userId) => isHeldByMain(token, userId),
  });
  const configuredUrl = process.env.SUPABASE_URL;
  const log = {
    info: (message: string, meta?: Record<string, unknown>) => void logService.info(message, MODULE, meta),
    warn: (message: string, meta?: Record<string, unknown>) => void logService.warn(message, MODULE, meta),
  };
  const client = new CloudClient(supabaseTransport);
  const service = new CloudSyncService({
    db: () => getRawDatabase() as unknown as SqlDb,
    dbReady: () => databaseService.isInitialized(),
    client,
    identity,
    getAuthUserId: () => supabaseService.getAuthUserId(),
    projectRef: projectRefFromUrl(configuredUrl),
    deviceId: () => getDeviceId(),
    blockedReason: () =>
      devGuardReason({
        isPackaged: app.isPackaged,
        configuredUrl,
        productionEnvText: app.isPackaged ? null : readProductionEnv(),
        devOverride: process.env[DEV_OVERRIDE_ENV],
      }),
    isOnline: () => net.isOnline(),
    cloudFeatureAllowed: async () =>
      (await isStrictFeatureAllowed("cloud_autosave")) || (await isStrictFeatureAllowed("cloud_autosave_assignable")),
    openAiApps: async () => {
      const url = portalUrl("aiApps");
      if (!url) return false;
      try {
        await shell.openExternal(url);
        return true;
      } catch {
        return false;
      }
    },
    aiAppsAvailable: () => portalUrl("aiApps") !== null,
    // BACKLOG-4285: net.fetch is read at call time (never at install, where a test's electron mock lacks it).
    aiAppsFetch: (url, init) => net.fetch(url, init),
    portalOrigin: () => portalOrigin(),
    openExternal: (url) => shell.openExternal(url),
    setInterval: (fn, ms) => setInterval(fn, ms),
    clearInterval: (handle) => clearInterval(handle as NodeJS.Timeout),
    log,
    reportFailure: (code) => {
      Sentry.captureMessage("cloud-sync pass failed", { tags: { code } });
    },
    // BACKLOG-4263 PR-4c (plan §14 F3): a restored deal is recorded as TRANSACTION_CREATE, inside the restore.
    auditRestore: recordDealRestoreAuditSync,
    auditDealEdit: recordDealEditAuditSync,
    appInfo: () => ({ version: app.getVersion().slice(0, 40), platform: process.platform }),
    // BACKLOG-4263 PR-6: open screens refresh when a pass changed todos here, or the server answered this computer's
    // todo changes.
    onTodosChanged: () => {
      sendToMainWindow("cloud-todos:changed");
    },
    // BACKLOG-4273: an open deal whose checklist rows the pass wrote re-reads them on any tab (the deal screen's
    // existing per-deal listener filters by id). One event per deal.
    onTodoDealsChanged: (transactionIds) => {
      for (const id of new Set(transactionIds)) notifyChecklistsChanged(id);
    },
    // BACKLOG-4275 PR-5: the attachments step's file reads and storage upload.
    files: desktopFileIo,
  });
  registerCloudSyncHandlers(service);
  registerCloudTodosHandlers(
    new CloudTodoScreens({
      db: () => getRawDatabase() as unknown as SqlDb,
      dbReady: () => databaseService.isInitialized(),
      client,
      projectRef: projectRefFromUrl(configuredUrl),
      sessionUser: () => service.sessionUser(),
      localSessionUser: () => service.localSessionUser(),
      isOnline: () => net.isOnline(),
      installId: () => service.installIdForScreens(),
      archivedDealIds: async () => new Set((await service.listRemovedDeals()).map((d) => d.transactionId)),
      onlineDealLocalIds: () => service.onlineDealLocalIds(),
      kick: () => service.kick(),
    }),
  );
  installed = service;
  installWindowLockCloudReader(projectRefFromUrl(configuredUrl));
  const scheduler = createBackgroundSync(service, identity, projectRefFromUrl(configuredUrl));
  backgroundSync = scheduler;
  installWindowLockBackgroundHold(service, identity, scheduler);

  // Local check only, once the database is open: a timer only when Keepr Cloud is on here.
  void (async () => {
    try {
      if (!databaseService.isInitialized()) {
        const ready = await initializationBroadcaster.whenDbReady();
        if (!ready.ready) return;
      }
      service.refreshSchedule();
      void scheduler?.start();
    } catch {
      /* the next session event retries */
    }
  })();
  onSessionChanged(() => service.refreshSchedule());
  if (scheduler) {
    // Subscribed after the identity and refreshSchedule (cloudSyncHandlers.sessionOrder-4263).
    registerGuarded("session change", () => onSessionChanged((change) => void scheduler.onSessionChanged(change)));
    // BACKLOG-4274: wake kicks the upload first (always), then a full check if the gate allows (C-WAKE-1).
    registerGuarded("resume", () => powerMonitor.on("resume", () => void scheduler.wake()));
    registerGuarded("suspend", () => powerMonitor.on("suspend", () => scheduler.suspend()));
    // will-quit, not before-quit: a quit cancelled with "Keep running" never reaches it (plan change 5).
    registerGuarded("will-quit", () => app.on("will-quit", () => scheduler.stop()));
  } else {
    powerMonitor.on("resume", () => void service.kick());
  }
  return service;
}

/** Tests only. */
export function resetCloudSyncForTests(): void {
  installed?.stop();
  installed = null;
  backgroundSync?.stop();
  backgroundSync = null;
  importLock = null;
  installImportLock(null);
  setBackgroundSyncSettingsSink(null);
}
