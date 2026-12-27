/**
 * Edits of deals between computers, local side (BACKLOG-4294, local database v87): five tables and one trigger.
 *
 *   cloud_sync_deal_account  per account: when a server first answered with `desktop`, when this computer last announced
 *                            itself, and whether this database was replaced by an older copy since
 *   cloud_sync_deal_cursor   the place in the deal feed. A row exists only while this account's deals are tracked: from
 *                            the first pass whose server takes edits of deals
 *   cloud_sync_deal_outbox   edits still to be sent, one row per deal and part
 *   cloud_sync_deal_state    the shadow: per part the value and revision last seen online
 *   cloud_sync_deal_notices  what a person has to be told
 *
 * The trigger is made only while a cursor row exists (cloudSyncTriggers.ts), so on a server that does not take edits
 * nothing is recorded and the edit counter shared with the todos does not move.
 *
 * It writes the outbox row inside the statement that changed the deal, so inside the caller's transaction. It does not
 * write the value: the value is read through the upload's projection and stored in the row when the row is first read
 * for sending (cloudSyncDealDbService.readDealOutbox). A later edit clears the value and takes a new op_id. It keeps
 * the rules of the todo triggers: built-in functions only, nothing that can raise, nothing under the apply guard.
 */
import { DEAL_PART_COLUMNS, DEAL_PARTS } from "../cloudSync/deals/dealParts";
import { tableColumns, type SqlDb } from "./cloudSyncSqlDb";
import { counterStep, NOT_APPLYING, TODO_NOW } from "./cloudSyncTodoSql";

/** Mirrors schema.sql byte for byte (the v87 test compares the catalog text of a fresh and an upgraded database). */
export const CLOUD_SYNC_DEAL_DDL = `CREATE TABLE IF NOT EXISTS cloud_sync_deal_account (
  project_ref     TEXT NOT NULL,
  owner_user_id   TEXT NOT NULL,
  desktop_seen_at TEXT,
  announced_at    TEXT,
  restored_at     TEXT,
  PRIMARY KEY (project_ref, owner_user_id)
);
CREATE TABLE IF NOT EXISTS cloud_sync_deal_cursor (
  project_ref    TEXT NOT NULL,
  owner_user_id  TEXT NOT NULL,
  last_seq       INTEGER NOT NULL DEFAULT 0,
  horizon        INTEGER,
  full_pull_owed INTEGER NOT NULL DEFAULT 1,
  full_pull_kind TEXT,
  updated_at     TEXT,
  PRIMARY KEY (project_ref, owner_user_id)
);
CREATE TABLE IF NOT EXISTS cloud_sync_deal_outbox (
  project_ref    TEXT NOT NULL,
  owner_user_id  TEXT NOT NULL,
  entity         TEXT NOT NULL,
  local_id       TEXT NOT NULL,
  part           TEXT NOT NULL,
  transaction_id TEXT,
  value_json     TEXT,
  base_rev       INTEGER,
  edit_seq       INTEGER,
  edited_at      TEXT NOT NULL,
  clock_epoch    INTEGER,
  op_id          TEXT NOT NULL,
  generation     INTEGER NOT NULL DEFAULT 1,
  held_locked    INTEGER NOT NULL DEFAULT 0,
  last_answer    TEXT,
  PRIMARY KEY (project_ref, owner_user_id, entity, local_id, part)
);
CREATE TABLE IF NOT EXISTS cloud_sync_deal_state (
  project_ref    TEXT NOT NULL,
  owner_user_id  TEXT NOT NULL,
  entity         TEXT NOT NULL,
  local_id       TEXT NOT NULL,
  part           TEXT NOT NULL,
  transaction_id TEXT,
  cloud_id       TEXT,
  rev            INTEGER,
  value_json     TEXT,
  changed_by     TEXT,
  flag           TEXT,
  await_rev      INTEGER,
  updated_at     TEXT NOT NULL,
  PRIMARY KEY (project_ref, owner_user_id, entity, local_id, part)
);
CREATE TABLE IF NOT EXISTS cloud_sync_deal_notices (
  id             INTEGER PRIMARY KEY,
  project_ref    TEXT NOT NULL,
  owner_user_id  TEXT NOT NULL,
  entity         TEXT NOT NULL,
  local_id       TEXT NOT NULL,
  part           TEXT,
  kind           TEXT NOT NULL,
  transaction_id TEXT,
  detail_json    TEXT,
  seq            INTEGER,
  created_at     TEXT NOT NULL,
  dismissed_at   TEXT
);`;

/** Rows of one account's tracked deals; they go when Keepr Cloud is turned off here. */
export const DEAL_USER_TABLES = ["cloud_sync_deal_outbox", "cloud_sync_deal_state", "cloud_sync_deal_cursor", "cloud_sync_deal_notices"] as const;
export const CLOUD_SYNC_DEAL_TABLES = ["cloud_sync_deal_account", ...DEAL_USER_TABLES] as const;

/**
 * A copy of the deal is erased (not only removed: a removed deal can come back for 30 days): its waiting edits, shadow
 * and notices go too. They hold values of the deal: an address, amounts, dates. Without `of`: for every account.
 */
export function eraseDealRows(db: SqlDb, transactionId: string, of?: { projectRef: string; userId: string }): void {
  if (tableColumns(db, "cloud_sync_deal_notices").size === 0) return;
  db.transaction(() => {
    for (const t of ["cloud_sync_deal_outbox", "cloud_sync_deal_state", "cloud_sync_deal_notices"]) {
      if (of) db.prepare(`DELETE FROM ${t} WHERE transaction_id = ? AND project_ref = ? AND owner_user_id = ?`).run(transactionId, of.projectRef, of.userId);
      else db.prepare(`DELETE FROM ${t} WHERE transaction_id = ?`).run(transactionId);
    }
  })();
}

const changed = (cols: readonly string[]) => `(${cols.map((c) => `OLD.${c} IS NOT NEW.${c}`).join(" OR ")})`;
const COLUMNS = DEAL_PARTS.flatMap((p) => [...DEAL_PART_COLUMNS[p]]);
const TRACKED = "EXISTS (SELECT 1 FROM cloud_sync_deal_cursor WHERE owner_user_id = NEW.user_id)";

export const DEAL_EDIT_TRIGGER = {
  name: "trg_cloud_sync_deal_edit",
  table: "transactions",
  requires: {
    cloud_sync_settings: ["project_ref", "user_id", "enabled"],
    cloud_sync_install: ["project_ref", "install_id"],
    cloud_sync_applying: ["id"],
    cloud_sync_todo_counter: ["project_ref", "install_id", "edit_seq", "max_wall_seen", "clock_epoch"],
    cloud_sync_deal_cursor: ["project_ref", "owner_user_id"],
    cloud_sync_deal_state: ["project_ref", "owner_user_id", "entity", "local_id", "part", "rev"],
    cloud_sync_deal_outbox: [
      "project_ref", "owner_user_id", "entity", "local_id", "part", "transaction_id", "value_json", "base_rev", "edit_seq",
      "edited_at", "clock_epoch", "op_id", "generation", "held_locked", "last_answer",
    ],
    transactions: ["id", "user_id", ...COLUMNS],
  } as Record<string, readonly string[]>,
  sql: `CREATE TRIGGER trg_cloud_sync_deal_edit
AFTER UPDATE OF ${COLUMNS.join(", ")} ON transactions
WHEN ${NOT_APPLYING} AND ${TRACKED}
  AND ${changed(COLUMNS)}
BEGIN
  ${counterStep("NEW.user_id", "1 = 1")}
  INSERT INTO cloud_sync_deal_outbox
    (project_ref, owner_user_id, entity, local_id, part, transaction_id, value_json, base_rev, edit_seq, edited_at, clock_epoch, op_id, generation, held_locked, last_answer)
  SELECT c.project_ref, c.owner_user_id, 'deal', NEW.id, p.part, NEW.id, NULL,
         (SELECT st.rev FROM cloud_sync_deal_state st WHERE st.project_ref = c.project_ref AND st.owner_user_id = c.owner_user_id
             AND st.entity = 'deal' AND st.local_id = NEW.id AND st.part = p.part),
         k.edit_seq, ${TODO_NOW}, k.clock_epoch, lower(hex(randomblob(16))), 1, 0, NULL
    FROM cloud_sync_deal_cursor c
    JOIN cloud_sync_settings s ON s.project_ref = c.project_ref AND s.user_id = c.owner_user_id AND s.enabled = 1
    LEFT JOIN cloud_sync_install i ON i.project_ref = c.project_ref
    LEFT JOIN cloud_sync_todo_counter k ON k.project_ref = i.project_ref AND k.install_id = i.install_id
    JOIN (${DEAL_PARTS.map((p, n) => `SELECT '${p}'${n === 0 ? " AS part" : ""}, ${changed(DEAL_PART_COLUMNS[p])}${n === 0 ? " AS edited" : ""}`).join("\n      UNION ALL ")}) p
   WHERE c.owner_user_id = NEW.user_id AND p.edited
  ON CONFLICT (project_ref, owner_user_id, entity, local_id, part) DO UPDATE SET
    transaction_id = excluded.transaction_id, value_json = NULL, edit_seq = excluded.edit_seq, edited_at = excluded.edited_at,
    clock_epoch = excluded.clock_epoch, op_id = excluded.op_id, generation = cloud_sync_deal_outbox.generation + 1,
    held_locked = 0, last_answer = NULL;
END;`,
};
