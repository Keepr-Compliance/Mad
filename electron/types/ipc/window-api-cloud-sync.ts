/**
 * `window.api.cloudSync` — Keepr Cloud (BACKLOG-4243). Type-only, so the
 * renderer can import it.
 */

export type CloudSyncStatus =
  | "hidden"
  | "off"
  | "needs_confirmation"
  | "on"
  | "paused"
  | "not_active"
  | "update_needed"
  | "turning_off"
  | "error"
  /** BACKLOG-4263 P2: another computer is the account's active one; nothing from this computer is saved online. */
  | "other_computer";

export type CloudSyncPausedReason =
  | "signed_out"
  | "offline"
  | "identity"
  | "other_project"
  | "not_active"
  | "unknown"
  | "dev_blocked";

export interface CloudSyncView {
  /** The upload engine is installed in this build (the switch renders only then). */
  engineInstalled: boolean;
  status: CloudSyncStatus;
  pausedReason: CloudSyncPausedReason | null;
  /** The notice version to show when turning on (null when none). */
  noticeVersion: number | null;
  /** Deals waiting to be saved on this computer. */
  pendingDeals: number;
  /** Deals that could not be saved and will not be retried until they change. */
  notSavedDeals: number;
  /** Online deals saved from this install that this computer has no record of (never deleted automatically). */
  onlineNotHereDeals: number;
  /** Other installs of this account idle for 30+ days, summed; null when none or unknown. */
  otherInstalls: { deals: number; lastSavedAt: string } | null;
  /** ISO time of the last pass that finished with work done, or null. */
  lastSavedAt: string | null;
  /** True when "Manage AI apps" can open the portal page. */
  aiAppsAvailable: boolean;
  /**
   * BACKLOG-4263 PR-4b: this computer's online copy was removed from another computer; nothing is saved until
   * the user chooses to save this computer's deals again (`reclaimInstall`). Settings › Keepr Cloud shows it (PR-6).
   */
  installRemoved?: boolean;
  /** BACKLOG-4263 PR-6: changes from other devices or AI apps not applied here yet (locked deal / anything else). */
  parked?: { locked: number; other: number };
  /** BACKLOG-4263 PR-6: online deals of this install the owner restored online ("Online only"), from the last check. */
  restoredOnlineOnly?: number;
  /**
   * BACKLOG-4263 P2: with status `off` (the notice changed), another computer is the account's active one. Turning on
   * re-accepts the notice; then "Use this computer instead" is offered.
   */
  otherComputerActive?: boolean;
  /** BACKLOG-4263 P2: a turn-off made here offline was dropped because another computer became active first. */
  turnOffDropped?: boolean;
  /** BACKLOG-4294: this version of Keepr is too old to save to an account with more than one computer. */
  tooOld?: boolean;
}

export interface CloudSyncResult {
  success: boolean;
  /** A fixed code, never a message from the server. */
  error?: string;
  /** Turn-off: the online copy is deleted later, when Keepr can reach the internet. */
  pendingOnline?: boolean;
}

/** BACKLOG-4263 PR-4c: one deal this user deleted on this computer, restorable here (Settings › Keepr Cloud › Removed). */
export interface CloudSyncRemovedDeal {
  transactionId: string;
  propertyAddress: string | null;
  /** ISO time of the delete. */
  removedAt: string;
  /** ISO time after which it can no longer be restored (30 days after the delete). */
  restorableUntil: string;
  /** "Delete for good" was asked and is not finished yet (shown as "Deleting…"; Restore is refused). */
  deleting: boolean;
}

/**
 * BACKLOG-4263 PR-4c: the answer to a restore. `error` codes: not_found, not_owner, purge_owed, deal_exists, cloud_off,
 * restore_failed, archive_not_understood (written by another Keepr version; kept, Delete for good still erases it),
 * signed_out, invalid_input (cloudSyncDealArchive RestoreRefusal).
 */
export interface CloudSyncRestoreResult extends CloudSyncResult {
  /** Rows that could not come back (a link whose email, text, attachment or contact no longer exists). */
  skippedLinks?: number;
  /** Another deal on this computer has the same address (restored anyway). */
  otherDealAtAddress?: boolean;
}

/** BACKLOG-4263 PR-4c (Q8): the answer to "Delete for good". */
export interface CloudSyncDeleteForGoodResult extends CloudSyncResult {
  /** done: erased online and here; pending: will finish when Keepr is online; restored_elsewhere: nothing erased. */
  status?: "done" | "pending" | "restored_elsewhere";
}

import type { CloudSyncRemovedOnlineDeal, CloudTodoResult } from "./window-api-cloud-todos";

/** BACKLOG-4285: an AI app the desktop can connect. The renderer sends only this name, never an id or a URL. */
export type AiAppId = "claude" | "chatgpt";

/** BACKLOG-4285: the answer to `cloud-sync:ai-apps-status`. */
export interface AiAppsStatus {
  success: boolean;
  error?: "signed_out";
  /** The AI connection: switched on (metadata 200), off (404), or could not be checked. */
  service: "on" | "off" | "unreachable";
  /** The address to paste into the app; null unless service is "on". */
  address: string | null;
  /** Which apps this user has connected; null when unknown (never read as "not connected"). */
  connected: Record<AiAppId, boolean> | null;
  /**
   * BACKLOG-4297: this user's brokerage has turned AI app connections off. There only when the server said exactly that;
   * a server without the function, a failure or any other answer leaves it out.
   */
  brokerageOff?: true;
}

/** BACKLOG-4273: accepted, or skipped with the reason (off, a pass running, backed off, a pass started < 15 s ago). */
export type CloudSyncPullNowResult =
  | { accepted: true }
  | { accepted: false; reason: "off" | "running" | "backoff" | "recent" };

/** BACKLOG-4274: why "Sync now" could not run a pass (nothing was started). */
export type CloudSyncCannotSyncReason =
  | "off"
  | "needs_confirmation"
  | "signed_out"
  /** The person is signed in to Keepr, but the cloud session belongs to another account. */
  | "other_account"
  | "offline"
  | "other_computer"
  | "install_removed"
  | "other_project"
  | "turning_off"
  | "update_needed"
  /** The licence is not active, the account's state is on hold, or this build must not upload. */
  | "paused";

/**
 * BACKLOG-4274: the answer to "Sync now", once the pass ended. "stopped": Keepr Cloud was turned off, or the person
 * signed out or locked Keepr, during the pass. "recent": nothing was run, the last "Sync now" ended moments ago
 * (CloudSyncSyncStatus.waitMs).
 */
export type CloudSyncNowResult =
  | { state: "synced" | "failed" | "stopped" | "recent" }
  | { state: "cannot_run"; reason: CloudSyncCannotSyncReason };

/** BACKLOG-4274: the "Sync now" row. */
export interface CloudSyncSyncStatus {
  /** ISO time this user's last successful pass finished, or null. */
  lastSyncedAt: string | null;
  /** Milliseconds until "Sync now" can run a pass again; 0 when it can. */
  waitMs: number;
}

export interface WindowApiCloudSync {
  getView: () => Promise<CloudSyncView>;
  turnOn: (args: { noticeVersion: number }) => Promise<CloudSyncResult>;
  confirmComputer: () => Promise<CloudSyncResult>;
  turnOff: () => Promise<CloudSyncResult>;
  forgetOtherProject: () => Promise<CloudSyncResult>;
  retry: () => Promise<CloudSyncResult>;
  /** BACKLOG-4273: a deal was opened; ask main for one cloud pass now (main decides; the answer is for logging). */
  pullNow: () => Promise<CloudSyncPullNowResult>;
  /** BACKLOG-4274: one pass now (or the running one), answered when it ended. */
  syncNow: () => Promise<CloudSyncNowResult>;
  /** BACKLOG-4274: local read only, no server call. */
  syncStatus: () => Promise<CloudSyncSyncStatus>;
  openAiApps: () => Promise<CloudSyncResult>;
  /**
   * BACKLOG-4285: the AI apps block. `refreshAddress` false reuses the address main read last (polling); true reads
   * it again (Settings opened, an app opened).
   */
  aiAppsStatus: (args: { refreshAddress: boolean }) => Promise<AiAppsStatus>;
  /** BACKLOG-4285: disconnect every connection of one app (error "impersonating" during a support session). */
  aiAppsDisconnect: (args: { app: AiAppId }) => Promise<CloudSyncResult>;
  /** BACKLOG-4285: open the app's own page where a connector is added. */
  aiAppsOpen: (args: { app: AiAppId }) => Promise<CloudSyncResult>;
  deleteOnlineNotHere: () => Promise<CloudSyncResult>;
  deleteOldInstalls: () => Promise<CloudSyncResult>;
  /** BACKLOG-4263 PR-4b: "Save this computer's deals again" after its online copy was removed elsewhere. */
  reclaimInstall: () => Promise<CloudSyncResult>;
  /** BACKLOG-4263 P2: "Use this computer instead" (Settings › Keepr Cloud, status other_computer). */
  useThisComputer: () => Promise<CloudSyncResult>;
  /** BACKLOG-4263 PR-4c: this user's deals deleted on this computer in the last 30 days (Settings › Keepr Cloud › Removed). */
  listRemovedDeals: () => Promise<CloudSyncRemovedDeal[]>;
  /** BACKLOG-4263 PR-4c: restore one of them on this computer. Settings › Keepr Cloud › Removed. */
  restoreDeal: (args: { transactionId: string }) => Promise<CloudSyncRestoreResult>;
  /** BACKLOG-4263 PR-4c (Q8): erase one of them now, online and here. Settings › Keepr Cloud › Removed. */
  deleteDealForGood: (args: { transactionId: string }) => Promise<CloudSyncDeleteForGoodResult>;
  /** BACKLOG-4263 PR-6: local only: Keepr Cloud is on for this user here; this computer is online. */
  localState: () => Promise<{ on: boolean; online: boolean }>;
  /** BACKLOG-4263 PR-6: deals removed online in the last 30 days with no archive here (Settings › Removed). */
  listRemovedOnline: () => Promise<{ success: boolean; error?: string; deals: CloudSyncRemovedOnlineDeal[] }>;
  /** BACKLOG-4263 PR-6: make one of them live online again ("Online only"). */
  restoreOnlineDeal: (args: { cloudId: string }) => Promise<CloudTodoResult>;
}
