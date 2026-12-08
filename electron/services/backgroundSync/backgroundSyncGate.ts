/**
 * BACKLOG-4274: the one gate (plan B1, D). Pure.
 *
 *   S-ON  = a Mac, the database open, a project, a signed-in session whose user the
 *           SDK agrees with, and THAT user's own cloud_sync_settings row has
 *           enabled = 1 and local_confirmed_at set. Never `anyActiveSettings`: that
 *           is true for another user's row and for an owed turn-off.
 *   S-RUN = S-ON, settings resolved for that user, checkMinutes > 0, and the last
 *           pass outcome is not a refusal in the back-off set.
 */
import { getSettings, type SettingsRow } from "../db/cloudSyncDbService";
import type { SqlDb } from "../db/cloudSyncSqlDb";
import type { SettingsResolution } from "./backgroundSyncSettings";
import type { GateState } from "./ports";

/** The gate's row: the session user's own settings row only. Never throws (a failed read is "off"). */
export function sessionUserRow(
  db: SqlDb,
  projectRef: string,
  userId: string,
): Pick<SettingsRow, "enabled" | "local_confirmed_at"> | null {
  try {
    const row = getSettings(db, projectRef, userId);
    return row ? { enabled: row.enabled, local_confirmed_at: row.local_confirmed_at } : null;
  } catch {
    return null;
  }
}

/**
 * BACKLOG-4274 (L2a): "Keepr Cloud on here" for a user, from their own row: a project, the row present,
 * enabled = 1 and local_confirmed_at set. The gate's own test; the window lock reads it through
 * `installCloudOnHereReader` (cloudSyncHandlers.ts).
 */
export function cloudOnHereRow(
  projectRef: string | null,
  row: Pick<SettingsRow, "enabled" | "local_confirmed_at"> | null,
): boolean {
  return !!projectRef && row !== null && row.enabled === 1 && row.local_confirmed_at !== null;
}

export interface GateInputs {
  platform: string;
  dbReady: boolean;
  projectRef: string | null;
  sessionUserId: string | null;
  authUserId: string | null;
  /** The session user's own row (getSettings(db, ref, sessionUserId)), or null. */
  row: Pick<SettingsRow, "enabled" | "local_confirmed_at"> | null;
  settings: SettingsResolution;
  pausedByOutcome: boolean;
}

export function backgroundSyncGate(i: GateInputs): GateState {
  if (i.platform !== "darwin") return { sOn: false, sRun: false, reason: "not_mac" };
  if (!i.dbReady) return { sOn: false, sRun: false, reason: "db_not_ready" };
  if (i.sessionUserId === null || i.authUserId !== i.sessionUserId) return { sOn: false, sRun: false, reason: "signed_out" };
  if (!cloudOnHereRow(i.projectRef, i.row)) {
    return { sOn: false, sRun: false, reason: "cloud_off_here" };
  }
  if (i.settings.state !== "resolved" || i.settings.userId !== i.sessionUserId) {
    return { sOn: true, sRun: false, reason: "waiting_for_settings" };
  }
  if (i.settings.settings.checkMinutes === 0) return { sOn: true, sRun: false, reason: "check_off" };
  if (i.pausedByOutcome) return { sOn: true, sRun: false, reason: "paused_refused" };
  return { sOn: true, sRun: true, reason: "running" };
}
