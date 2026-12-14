/**
 * BACKLOG-4274 contract C4: background sync IPC types (types and channel names only).
 *
 * The handlers and the preload bridge are a later piece's (P5a), and so is the
 * reference from `window-api.ts`. Services import these types; this file never
 * imports a service.
 */

/** Allowed values of `backgroundSync.checkMinutes` (0 = the check is off). */
export type CheckMinutes = 0 | 1 | 5 | 15;
/** Allowed values of `backgroundSync.uploadMinutes`. */
export type UploadMinutes = 1 | 5;

/**
 * Why the background check is or is not running.
 * S-ON: Keepr Cloud is on here for the signed-in user. S-RUN: S-ON and the check runs.
 */
export type GateReason =
  | "not_mac"
  | "db_not_ready"
  | "signed_out"
  | "cloud_off_here"
  | "waiting_for_settings"
  | "check_off"
  | "paused_refused"
  | "running";

export interface GateState {
  sOn: boolean;
  sRun: boolean;
  reason: GateReason;
}

export type BackgroundSyncPausedReason = "other_computer" | "offline" | "check_off" | "problem";
export type LoginItemStatus = "not-registered" | "enabled" | "requires-approval" | "not-found" | "unsupported";

export interface BackgroundSyncState {
  gate: GateState;
  checkMinutes: CheckMinutes;
  emailMinutes: number;
  uploadMinutes: UploadMinutes;
  loginItem: { status: LoginItemStatus; openAtLogin: boolean };
  lastCheckedAt: string | null;
  pausedReason: BackgroundSyncPausedReason | null;
}

export const BACKGROUND_SYNC_CHANNELS = {
  getState: "backgroundSync:get-state",
  setLoginItem: "backgroundSync:set-login-item",
  checkNow: "backgroundSync:check-now",
  stateChanged: "backgroundSync:state-changed",
} as const;

export interface WindowApiBackgroundSync {
  getState(): Promise<BackgroundSyncState>;
  setLoginItem(openAtLogin: boolean): Promise<{ success: boolean; error?: string }>;
  checkNow(): Promise<{ started: boolean; reason?: GateReason | "busy" }>;
  onStateChanged(cb: (s: BackgroundSyncState) => void): () => void;
}
