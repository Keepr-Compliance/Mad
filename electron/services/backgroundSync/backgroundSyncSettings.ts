/**
 * BACKLOG-4274 contract C1: the background sync settings in the preferences bag.
 *
 *   bag.backgroundSync.checkMinutes  ∈ {0, 1, 5, 15}  (0 = off; default 1)
 *   bag.backgroundSync.uploadMinutes ∈ {1, 5}         (default 1)
 *
 * Also the hand-off from the preference handlers to the scheduler (MF5): the
 * handlers pass every bag they read or wrote for the session user, and a
 * change counter lets a slow read drop a value that a newer write replaced.
 */
import type { CheckMinutes, UploadMinutes } from "../../types/ipc/window-api-background-sync";

export type { CheckMinutes, UploadMinutes };

export const CHECK_MINUTES: readonly CheckMinutes[] = [0, 1, 5, 15];
export const UPLOAD_MINUTES: readonly UploadMinutes[] = [1, 5];
export const DEFAULT_CHECK_MINUTES: CheckMinutes = 1;
export const DEFAULT_UPLOAD_MINUTES: UploadMinutes = 1;
/** S3 floor. Lowered only by a separate PR that links the cited limits and the measured request count. */
export const EMAIL_FLOOR_MINUTES = 5;
/** bag.backgroundSync.{checkMinutes, uploadMinutes} */
export const PREFERENCES_KEY = "backgroundSync";

export interface BackgroundSyncSettings {
  checkMinutes: CheckMinutes;
  uploadMinutes: UploadMinutes;
}

export const DEFAULT_BACKGROUND_SYNC_SETTINGS: BackgroundSyncSettings = {
  checkMinutes: DEFAULT_CHECK_MINUTES,
  uploadMinutes: DEFAULT_UPLOAD_MINUTES,
};

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

/** Per key: absent or not in the allowed set → that key's default. Never throws. */
export function parseBackgroundSyncSettings(bag: unknown): BackgroundSyncSettings {
  const section = isPlainObject(bag) ? bag[PREFERENCES_KEY] : undefined;
  const s = isPlainObject(section) ? section : {};
  const check = s.checkMinutes;
  const upload = s.uploadMinutes;
  return {
    checkMinutes: (CHECK_MINUTES as readonly unknown[]).includes(check) ? (check as CheckMinutes) : DEFAULT_CHECK_MINUTES,
    uploadMinutes: (UPLOAD_MINUTES as readonly unknown[]).includes(upload) ? (upload as UploadMinutes) : DEFAULT_UPLOAD_MINUTES,
  };
}

/** 0 when the check is off; otherwise max(checkMinutes, EMAIL_FLOOR_MINUTES). */
export function emailMinutes(s: BackgroundSyncSettings): number {
  return s.checkMinutes === 0 ? 0 : Math.max(s.checkMinutes, EMAIL_FLOOR_MINUTES);
}

/** Did this partial update name the backgroundSync key at all. */
export function namesBackgroundSync(partial: unknown): boolean {
  return isPlainObject(partial) && Object.prototype.hasOwnProperty.call(partial, PREFERENCES_KEY);
}

export type SettingsSource = "copy" | "cloud" | "write";

export type SettingsResolution =
  /** No copy and no successful read yet: nothing runs. */
  | { state: "waiting" }
  | { state: "resolved"; userId: string; settings: BackgroundSyncSettings; source: SettingsSource };

// ------------------------------------------------------------ hand-off (MF5)

export interface SettingsHandOff {
  userId: string;
  bag: unknown;
  source: SettingsSource;
}

let sink: ((h: SettingsHandOff) => void) | null = null;
let changeCount = 0;

/** The scheduler registers here (cloudSyncHandlers). Returns an unsubscribe. */
export function setBackgroundSyncSettingsSink(fn: ((h: SettingsHandOff) => void) | null): () => void {
  sink = fn;
  return () => {
    if (sink === fn) sink = null;
  };
}

/** Hands a bag to the scheduler. Never throws. The caller has checked the user is the session user. */
export function handOffBackgroundSyncSettings(h: SettingsHandOff): void {
  try {
    sink?.(h);
  } catch {
    /* a scheduler fault never fails a preferences call */
  }
}

/** A write naming backgroundSync, or a session change, happened: a read that started before it is stale. */
export function noteBackgroundSyncChange(): void {
  changeCount++;
}

export function backgroundSyncChangeCount(): number {
  return changeCount;
}
