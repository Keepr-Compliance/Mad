/**
 * Keepr Cloud bridge — BACKLOG-4243. `window.api.cloudSync`.
 * Every method is one `ipcRenderer.invoke` of one channel; main decides everything.
 */
import { ipcRenderer } from "electron";

import type { AiAppId, WindowApiCloudSync } from "../types/ipc/window-api-cloud-sync";

export const cloudSyncBridge: WindowApiCloudSync = {
  getView: () => ipcRenderer.invoke("cloud-sync:get-view"),
  turnOn: (args: { noticeVersion: number }) => ipcRenderer.invoke("cloud-sync:turn-on", args),
  confirmComputer: () => ipcRenderer.invoke("cloud-sync:confirm-computer"),
  turnOff: () => ipcRenderer.invoke("cloud-sync:turn-off"),
  forgetOtherProject: () => ipcRenderer.invoke("cloud-sync:forget-other-project"),
  retry: () => ipcRenderer.invoke("cloud-sync:retry"),
  pullNow: () => ipcRenderer.invoke("cloud-sync:pull-now"),
  syncNow: () => ipcRenderer.invoke("cloud-sync:sync-now"),
  syncStatus: () => ipcRenderer.invoke("cloud-sync:sync-status"),
  openAiApps: () => ipcRenderer.invoke("cloud-sync:open-ai-apps"),
  aiAppsStatus: (args: { refreshAddress: boolean }) => ipcRenderer.invoke("cloud-sync:ai-apps-status", args),
  aiAppsDisconnect: (args: { app: AiAppId }) => ipcRenderer.invoke("cloud-sync:ai-apps-disconnect", args),
  aiAppsOpen: (args: { app: AiAppId }) => ipcRenderer.invoke("cloud-sync:ai-apps-open", args),
  deleteOnlineNotHere: () => ipcRenderer.invoke("cloud-sync:delete-online-not-here"),
  deleteOldInstalls: () => ipcRenderer.invoke("cloud-sync:delete-old-installs"),
  reclaimInstall: () => ipcRenderer.invoke("cloud-sync:reclaim-install"),
  useThisComputer: () => ipcRenderer.invoke("cloud-sync:use-this-computer"),
  listRemovedDeals: () => ipcRenderer.invoke("cloud-sync:list-removed-deals"),
  restoreDeal: (args: { transactionId: string }) => ipcRenderer.invoke("cloud-sync:restore-deal", args),
  deleteDealForGood: (args: { transactionId: string }) => ipcRenderer.invoke("cloud-sync:delete-deal-for-good", args),
  localState: () => ipcRenderer.invoke("cloud-sync:local-state"),
  listRemovedOnline: () => ipcRenderer.invoke("cloud-sync:list-removed-online"),
  restoreOnlineDeal: (args: { cloudId: string }) => ipcRenderer.invoke("cloud-sync:restore-online-deal", args),
};
