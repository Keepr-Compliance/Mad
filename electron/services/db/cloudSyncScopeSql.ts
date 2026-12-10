/**
 * Keepr Cloud "all" upload level, local side — BACKLOG-4271 step 3, piece S3-C (local database v86).
 *
 * Three tables and six triggers that record which of a user's texts and emails changed, for the later "all"
 * upload level (texts and emails uploaded with or without a deal). Nothing here uploads, selects or calls a
 * server: the pass step that reads these tables is S3-D's. Nothing reads them yet except the clears and tests.
 *
 *   cloud_sync_scope_dirty  one mark per (owner, source table, local row); written only by the triggers below.
 *                           Keyed by SOURCE TABLE, not channel: the reader classifies text vs email itself.
 *   cloud_sync_scope_state  what the cloud last confirmed for an owner's message at the "all" level.
 *   cloud_sync_scope_seen   the "level all" marker: a row exists only while this owner's level is "all".
 *                           Without it the triggers mark nothing, so a profile at the deal level, and a profile
 *                           with Keepr Cloud off, behaves exactly as before v86.
 *
 * The tables are declared in schema.sql (mirror: CLOUD_SYNC_SCOPE_DDL below; the v86 test compares their
 * catalog text) and created on existing databases by migration v86. The triggers follow the Keepr Cloud trigger
 * lifecycle (cloudSyncTriggers.ts): they are listed in CLOUD_SYNC_TRIGGERS, so their names start with
 * `trg_cloud_sync_` — the only prefix that lifecycle creates, drops and repairs.
 *
 * Each trigger:
 * - fires on its own table only (messages or emails); INSERT and UPDATE mark NEW.user_id, DELETE marks OLD.user_id;
 * - is gated per owner: the owner has Keepr Cloud on (`cloud_sync_settings.enabled = 1`) AND the owner's
 *   "level all" marker row exists — another user's settings or marker never makes it fire;
 * - is an UPSERT that cannot violate a constraint (guarded by `IS NOT NULL`), so it never fails the statement
 *   that fired it; it runs inside that statement's transaction (a rolled-back import leaves no mark).
 */
import type { SqlDb } from "./cloudSyncSqlDb";

export const SCOPE_DIRTY_TABLE = "cloud_sync_scope_dirty";
export const SCOPE_STATE_TABLE = "cloud_sync_scope_state";
export const SCOPE_SEEN_TABLE = "cloud_sync_scope_seen";
export const CLOUD_SYNC_SCOPE_TABLES = [SCOPE_DIRTY_TABLE, SCOPE_STATE_TABLE, SCOPE_SEEN_TABLE] as const;
export const SCOPE_STATE_INDEX = "idx_cloud_sync_scope_state_age";

/** Mirrors schema.sql byte-for-byte (the v86 test compares the catalog text of a fresh and an upgraded database). */
export const CLOUD_SYNC_SCOPE_DDL = `CREATE TABLE IF NOT EXISTS cloud_sync_scope_dirty (
  owner_user_id TEXT NOT NULL,
  source_table  TEXT NOT NULL CHECK (source_table IN ('messages', 'emails')),
  local_row_id  TEXT NOT NULL,
  generation    INTEGER NOT NULL,
  marked_at     TEXT NOT NULL,
  PRIMARY KEY (owner_user_id, source_table, local_row_id)
);
CREATE TABLE IF NOT EXISTS cloud_sync_scope_state (
  project_ref     TEXT NOT NULL,
  owner_user_id   TEXT NOT NULL,
  channel_kind    TEXT NOT NULL CHECK (channel_kind IN ('text', 'email')),
  wire_id         TEXT NOT NULL,
  local_row_id    TEXT NOT NULL,
  cloud_id        TEXT,
  content_hash    TEXT,
  hash_version    INTEGER,
  msg_at          TEXT NOT NULL,
  removed         INTEGER NOT NULL DEFAULT 0 CHECK (removed IN (0, 1)),
  last_status     TEXT,
  last_error_code TEXT,
  updated_at      TEXT NOT NULL,
  PRIMARY KEY (project_ref, owner_user_id, channel_kind, wire_id)
);
CREATE INDEX IF NOT EXISTS idx_cloud_sync_scope_state_age
  ON cloud_sync_scope_state (project_ref, owner_user_id, removed, msg_at);
CREATE TABLE IF NOT EXISTS cloud_sync_scope_seen (
  project_ref   TEXT NOT NULL,
  owner_user_id TEXT NOT NULL,
  seen_at       TEXT NOT NULL,
  PRIMARY KEY (project_ref, owner_user_id)
);`;

// ---------------------------------------------------------------- triggers

/** Same shape as CloudSyncTriggerSpec (cloudSyncSql.ts), declared here so this file imports nothing from it. */
export interface ScopeTriggerSpec {
  name: string;
  table: string;
  requires: Record<string, readonly string[]>;
  sql: string;
}

type SourceTable = "messages" | "emails";

/** The owner has Keepr Cloud on here AND the owner's "level all" marker exists. */
export function scopeOwnerGate(owner: string): string {
  return `EXISTS (SELECT 1 FROM cloud_sync_settings WHERE enabled = 1 AND user_id = ${owner})
  AND EXISTS (SELECT 1 FROM cloud_sync_scope_seen WHERE owner_user_id = ${owner})`;
}

function markScope(source: SourceTable, ref: "NEW" | "OLD"): string {
  return `INSERT INTO cloud_sync_scope_dirty (owner_user_id, source_table, local_row_id, generation, marked_at)
  SELECT ${ref}.user_id, '${source}', ${ref}.id, 1, CURRENT_TIMESTAMP WHERE ${ref}.user_id IS NOT NULL AND ${ref}.id IS NOT NULL
  ON CONFLICT (owner_user_id, source_table, local_row_id) DO UPDATE SET generation = generation + 1, marked_at = excluded.marked_at;`;
}

function scopeSpec(name: string, source: SourceTable, event: string, ref: "NEW" | "OLD", cols: readonly string[], extraWhen = ""): ScopeTriggerSpec {
  return {
    name,
    table: source,
    requires: {
      cloud_sync_settings: ["enabled", "user_id"],
      cloud_sync_scope_seen: ["owner_user_id"],
      cloud_sync_scope_dirty: ["owner_user_id", "source_table", "local_row_id", "generation", "marked_at"],
      [source]: ["id", "user_id", ...cols.filter((c) => c !== "id" && c !== "user_id")],
    },
    sql: `CREATE TRIGGER ${name}\nAFTER ${event} ON ${source}\nWHEN ${scopeOwnerGate(`${ref}.user_id`)}${extraWhen}\nBEGIN\n  ${markScope(source, ref)}\nEND;`,
  };
}

/**
 * The six scope triggers. `messageCols` / `emailCols` are the content columns the deal path already watches
 * (MESSAGE_TRIGGER_COLUMNS / EMAIL_TRIGGER_COLUMNS in cloudSyncSql.ts: what the selection and the projection read);
 * an UPDATE marks only when one of them actually changed.
 */
export function buildScopeTriggers(messageCols: readonly string[], emailCols: readonly string[]): ScopeTriggerSpec[] {
  const changed = (cols: readonly string[]) => `\n  AND (${cols.map((c) => `OLD.${c} IS NOT NEW.${c}`).join(" OR ")})`;
  return [
    scopeSpec("trg_cloud_sync_scope_msg_insert", "messages", "INSERT", "NEW", []),
    scopeSpec("trg_cloud_sync_scope_msg_update", "messages", `UPDATE OF ${messageCols.join(", ")}`, "NEW", messageCols, changed(messageCols)),
    scopeSpec("trg_cloud_sync_scope_msg_delete", "messages", "DELETE", "OLD", []),
    scopeSpec("trg_cloud_sync_scope_email_insert", "emails", "INSERT", "NEW", []),
    scopeSpec("trg_cloud_sync_scope_email_update", "emails", `UPDATE OF ${emailCols.join(", ")}`, "NEW", emailCols, changed(emailCols)),
    scopeSpec("trg_cloud_sync_scope_email_delete", "emails", "DELETE", "OLD", []),
  ];
}

// ---------------------------------------------------------------- clears (called by cloudSyncDbService.ts)
// Each is its own transaction (nested as a savepoint inside the caller's), so the three tables clear together.

/** Machine re-bind (every install id replaced): every row of the three tables, every user. */
export function clearScopeEverywhere(db: SqlDb): void {
  db.transaction(() => {
    db.prepare("DELETE FROM cloud_sync_scope_dirty").run();
    db.prepare("DELETE FROM cloud_sync_scope_state").run();
    db.prepare("DELETE FROM cloud_sync_scope_seen").run();
  })();
}

/**
 * Another Keepr Cloud project is forgotten: its records and markers go; the marks (which carry no project) go only
 * when no user is enabled any more — the caller decides that, as it does for cloud_sync_dirty.
 */
export function clearScopeOtherProjects(db: SqlDb, projectRef: string, anyEnabled: boolean): void {
  db.transaction(() => {
    db.prepare("DELETE FROM cloud_sync_scope_state WHERE project_ref <> ?").run(projectRef);
    db.prepare("DELETE FROM cloud_sync_scope_seen WHERE project_ref <> ?").run(projectRef);
    if (!anyEnabled) db.prepare("DELETE FROM cloud_sync_scope_dirty").run();
  })();
}

/** One user's Keepr Cloud is turned off here: that user's records and marker for this project, and all its marks. */
export function clearScopeForUser(db: SqlDb, projectRef: string, userId: string): void {
  db.transaction(() => {
    db.prepare("DELETE FROM cloud_sync_scope_state WHERE project_ref = ? AND owner_user_id = ?").run(projectRef, userId);
    db.prepare("DELETE FROM cloud_sync_scope_seen WHERE project_ref = ? AND owner_user_id = ?").run(projectRef, userId);
    db.prepare("DELETE FROM cloud_sync_scope_dirty WHERE owner_user_id = ?").run(userId);
  })();
}

// ---------------------------------------------------------------- S3-D-1: two 'switch' rows of one user, and the restore clear
//
//   'switch' / 'scope_generation'  the last scope_generation the "all" step acted on: cloud_version = generation.
//                                  Absent = never seen (a gap). Same no-migration rule as messages_upload.
//   'switch' / 'scope_reconcile'   when the "all" reconcile last ran: last_status 'ok' | 'failed' | 'due_more' | 'held',
//                                  cloud_version = failed runs in a row, updated_at = the run. Absent = due.

export const SCOPE_GENERATION_ID = "scope_generation";
export const SCOPE_RECONCILE_ID = "scope_reconcile";

/**
 * After this database was replaced by a restored copy (called inside resetSyncStateAfterRestore's transaction): the
 * file's "all" records describe what an older file uploaded, so every user's scope records, marks and "level all"
 * markers go, and the generation and reconcile rows go, so the next pass at "all" re-marks every row in the window and
 * the reconcile runs. A file without the scope tables (older than v86) is left as it is.
 */
export function clearScopeAfterRestore(db: SqlDb, hasScopeTables: boolean): void {
  db.transaction(() => {
    if (hasScopeTables) {
      db.prepare("DELETE FROM cloud_sync_scope_dirty").run();
      db.prepare("DELETE FROM cloud_sync_scope_state").run();
      db.prepare("DELETE FROM cloud_sync_scope_seen").run();
    }
    db.prepare(
      `DELETE FROM cloud_sync_state WHERE entity = 'switch' AND local_id IN ('${SCOPE_GENERATION_ID}', '${SCOPE_RECONCILE_ID}')`,
    ).run();
  })();
}
