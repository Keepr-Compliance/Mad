/**
 * Edits of deals between computers, local reads and writes (BACKLOG-4294, wire contract part 3).
 *
 * Every function is synchronous and makes no network call. Each write is one transaction without an `await` in it, so a
 * person's edit lands before or after it, never inside, and a crash leaves either all of it or none:
 *   - one answer of a push: the outbox row, the shadow, the local value with its audit entry, the notice;
 *   - one page of a pull: every row of it, the counter, the place in the feed, and after the last page the scan.
 *
 * SHADOW (cloud_sync_deal_state): per part the value and revision last seen online.
 * RULE S: a pulled part that waits in the outbox is not written to the deal, but it is written to the shadow.
 * FIXED HERE (Amendment 6): a deal that is submitted here (every part) or was exported here (address, type and start
 *   date, transactionFreezePolicy.ts). No answer and no page writes these parts: this computer keeps its value and sends
 *   it again as held.
 * RULE W, "the screen shows the online value": the local value is set from the shadow in the same transaction. While the
 *   shadow is older than the revision the answer named, `await_rev` holds that revision: the part is left out of the scan
 *   and the pull that brings it writes it.
 * FLAGS: "not_saved" (the server refused the value for good; what the person typed stays) and "write_failed" (the local
 *   table refused the online value). A flagged part is left out of the scan. The flag goes with the next answer to an
 *   edit of the part or with a higher revision from the feed.
 */
import {
  DEAL_PART_COLUMNS,
  DEAL_PARTS,
  dealPartValues,
  isDealPart,
  localColumns,
  readPartValue,
  samePartValue,
  type DealPart,
  type PartValue,
} from "../cloudSync/deals/dealParts";
import type { DealAnswerAction } from "../cloudSync/deals/answers";
import type { DealRow } from "../cloudSync/projection";
import { SCAN_EPOCH } from "../cloudSync/todos/wire";
import { dealLockReason } from "../transactionEligibility";
import { isFrozenIdentityField, isTransactionFrozen, type FreezeState } from "../transactionFreezePolicy";
import { DEAL_USER_TABLES, eraseDealRows } from "./cloudSyncDealSql";
import { ELIGIBLE_DEAL_WHERE, SELECT_DEAL_FOR_PASS_SQL } from "./cloudSyncSql";
import type { SqlDb } from "./cloudSyncSqlDb";
import { currentInstallId, nextEditSeq } from "./cloudSyncTodoDbService";
import { NOTICE_KEEP_DAYS, NOTICE_KEEP_DISMISSED_DAYS } from "./cloudSyncTodoPullDb";

/** The audit entry of values this module writes to a deal; runs inside the transaction and throws to cancel it. */
export type DealEditAudit = (entry: { userId: string; transactionId: string; parts: DealPart[] }) => void;

function hasTables(db: SqlDb): boolean {
  return !!db.prepare("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cloud_sync_deal_cursor'").get();
}

// ================================================================ the account

export interface DealAccount {
  desktop_seen_at: string | null;
  announced_at: string | null;
  restored_at: string | null;
}

export function getDealAccount(db: SqlDb, projectRef: string, userId: string): DealAccount {
  const r = db
    .prepare("SELECT desktop_seen_at, announced_at, restored_at FROM cloud_sync_deal_account WHERE project_ref = ? AND owner_user_id = ?")
    .get(projectRef, userId) as DealAccount | undefined;
  return r ?? { desktop_seen_at: null, announced_at: null, restored_at: null };
}

function setAccount(db: SqlDb, projectRef: string, userId: string, column: keyof DealAccount, value: string | null): void {
  db.prepare(
    `INSERT INTO cloud_sync_deal_account (project_ref, owner_user_id, ${column}) VALUES (?, ?, ?)
     ON CONFLICT (project_ref, owner_user_id) DO UPDATE SET ${column} = excluded.${column}`,
  ).run(projectRef, userId, value);
}

/** A server answered this account with `desktop`: from now on a missing cloud_desktop_state is a fault of the moment. */
export function markDesktopSeen(db: SqlDb, projectRef: string, userId: string, now: Date): void {
  setAccount(db, projectRef, userId, "desktop_seen_at", now.toISOString());
}

export function markAnnounced(db: SqlDb, projectRef: string, userId: string, now: Date): void {
  setAccount(db, projectRef, userId, "announced_at", now.toISOString());
}

// ================================================================ the cursor: tracking starts, starts again, ends

/** "restore": after an older copy of this database came back, the online values win in the full pull. */
export type FullPullKind = "restore" | null;

export interface DealCursor {
  last_seq: number;
  horizon: number | null;
  full_pull_owed: number;
  full_pull_kind: FullPullKind;
}

export function getDealCursor(db: SqlDb, projectRef: string, userId: string): DealCursor | null {
  return (
    (db
      .prepare("SELECT last_seq, horizon, full_pull_owed, full_pull_kind FROM cloud_sync_deal_cursor WHERE project_ref = ? AND owner_user_id = ?")
      .get(projectRef, userId) as DealCursor | undefined) ?? null
  );
}

/**
 * Starts tracking this account's deals (nothing when it is tracked already): the cursor row, with a full pull owed. The
 * caller makes the trigger in the same transaction. Returns whether it started now.
 */
export function startDealTracking(db: SqlDb, projectRef: string, userId: string, now: Date): boolean {
  if (getDealCursor(db, projectRef, userId)) return false;
  const kind: FullPullKind = getDealAccount(db, projectRef, userId).restored_at ? "restore" : null;
  db.prepare("INSERT INTO cloud_sync_deal_cursor (project_ref, owner_user_id, last_seq, full_pull_owed, full_pull_kind, updated_at) VALUES (?, ?, 0, 1, ?, ?)").run(
    projectRef,
    userId,
    kind,
    now.toISOString(),
  );
  clearRestoredMark(db, projectRef, userId);
  return true;
}

/**
 * A pass whose server takes whole rows as they are: from then on the values of this database are the ones online, so an
 * older copy that came back before it is no reason to let the online values win later.
 */
export function clearRestoredMark(db: SqlDb, projectRef: string, userId: string): void {
  if (getDealAccount(db, projectRef, userId).restored_at) setAccount(db, projectRef, userId, "restored_at", null);
}

/** The feed is read again from 0. A full pull that is already owed keeps its kind. */
export function oweFullPull(db: SqlDb, projectRef: string, userId: string, now: Date, kind: FullPullKind = null): void {
  db.prepare(
    `UPDATE cloud_sync_deal_cursor SET last_seq = 0, horizon = NULL,
       full_pull_kind = coalesce(?, CASE WHEN full_pull_owed = 1 THEN full_pull_kind END), full_pull_owed = 1, updated_at = ?
     WHERE project_ref = ? AND owner_user_id = ?`,
  ).run(kind, now.toISOString(), projectRef, userId);
}

/** The trigger was missing for a while (an older version ran, or a migration): every tracked account reads again. */
export function oweFullPullEverywhere(db: SqlDb): void {
  db.exec("UPDATE cloud_sync_deal_cursor SET last_seq = 0, horizon = NULL, full_pull_kind = CASE WHEN full_pull_owed = 1 THEN full_pull_kind END, full_pull_owed = 1");
}

/** Turned off here: nothing of this account's tracked deals stays. */
export function clearDealsForUser(db: SqlDb, projectRef: string, userId: string): void {
  if (!hasTables(db)) return;
  for (const t of DEAL_USER_TABLES) db.prepare(`DELETE FROM ${t} WHERE project_ref = ? AND owner_user_id = ?`).run(projectRef, userId);
}

/** The online copy is new or was given up (turned off and on elsewhere, "save again"): shadow and outbox start afresh. */
export function restartDealsForUser(db: SqlDb, projectRef: string, userId: string, now: Date): void {
  if (!hasTables(db) || !getDealCursor(db, projectRef, userId)) return;
  db.transaction(() => {
    for (const t of ["cloud_sync_deal_outbox", "cloud_sync_deal_state"]) {
      db.prepare(`DELETE FROM ${t} WHERE project_ref = ? AND owner_user_id = ?`).run(projectRef, userId);
    }
    oweFullPull(db, projectRef, userId, now);
  })();
}

/** This database moved to another computer (a new install id): every account's rows go, and nothing was announced yet. */
export function clearDealsEverywhere(db: SqlDb): void {
  if (!hasTables(db)) return;
  db.transaction(() => {
    for (const t of DEAL_USER_TABLES) db.exec(`DELETE FROM ${t}`);
    db.exec("UPDATE cloud_sync_deal_account SET announced_at = NULL");
  })();
}

export function forgetDealsOtherProjects(db: SqlDb, projectRef: string): void {
  if (!hasTables(db)) return;
  for (const t of [...DEAL_USER_TABLES, "cloud_sync_deal_account"]) db.prepare(`DELETE FROM ${t} WHERE project_ref <> ?`).run(projectRef);
}

/**
 * The online copy of one deal is gone or another one: its shadow and waiting edits name nothing any more. The next save
 * gives the deal a new number in the feed, and what differs then is queued (applyDealPage, a part without a shadow).
 */
export function resetDeal(db: SqlDb, projectRef: string, userId: string, transactionId: string): void {
  if (!hasTables(db)) return;
  for (const t of ["cloud_sync_deal_outbox", "cloud_sync_deal_state"]) {
    db.prepare(`DELETE FROM ${t} WHERE project_ref = ? AND owner_user_id = ? AND transaction_id = ?`).run(projectRef, userId, transactionId);
  }
}

export function resetDealIfOtherCloudDeal(db: SqlDb, projectRef: string, userId: string, transactionId: string, cloudDealId: string): void {
  if (!hasTables(db)) return;
  const other = db
    .prepare("SELECT 1 FROM cloud_sync_deal_state WHERE project_ref = ? AND owner_user_id = ? AND transaction_id = ? AND cloud_id <> ? LIMIT 1")
    .get(projectRef, userId, transactionId, cloudDealId);
  if (other) resetDeal(db, projectRef, userId, transactionId);
}

/**
 * This account's database is an older copy of itself: waiting edits of deals known online go, and a full pull is owed in
 * which the online values win. The todos' own full pull, when it is still to start, is told the same: it finds this out
 * by the edit counter, which the deals raise before it.
 */
export function restartDealsAfterReplacement(db: SqlDb, projectRef: string, userId: string, now: Date): void {
  db.transaction(() => {
    db.prepare(
      `DELETE FROM cloud_sync_deal_outbox WHERE project_ref = ? AND owner_user_id = ? AND (
         EXISTS (SELECT 1 FROM cloud_sync_deal_state st WHERE st.project_ref = cloud_sync_deal_outbox.project_ref AND st.owner_user_id = cloud_sync_deal_outbox.owner_user_id
                    AND st.transaction_id = cloud_sync_deal_outbox.transaction_id AND st.cloud_id IS NOT NULL)
         OR EXISTS (SELECT 1 FROM cloud_sync_state ds WHERE ds.project_ref = cloud_sync_deal_outbox.project_ref AND ds.owner_user_id = cloud_sync_deal_outbox.owner_user_id
                    AND ds.entity = 'deal' AND ds.local_id = cloud_sync_deal_outbox.transaction_id AND ds.cloud_id IS NOT NULL))`,
    ).run(projectRef, userId);
    oweFullPull(db, projectRef, userId, now, "restore");
    db.prepare(
      "UPDATE cloud_sync_todo_cursor SET full_pull_kind = 'behind' WHERE project_ref = ? AND owner_user_id = ? AND full_pull_owed = 1 AND full_pull_kind IS NULL AND last_seq = 0",
    ).run(projectRef, userId);
  })();
}

/** After a backup was restored (inside resetSyncStateAfterRestore's transaction): every account with Keepr Cloud on. */
export function resetDealsAfterRestore(db: SqlDb, now: Date): void {
  if (!hasTables(db)) return;
  db.transaction(() => {
    for (const s of db.prepare("SELECT project_ref, user_id FROM cloud_sync_settings WHERE enabled = 1").all() as Array<{ project_ref: string; user_id: string }>) {
      if (getDealCursor(db, s.project_ref, s.user_id)) restartDealsAfterReplacement(db, s.project_ref, s.user_id, now);
      else setAccount(db, s.project_ref, s.user_id, "restored_at", now.toISOString());
    }
  })();
}

// ================================================================ rows

interface Shadow {
  part: string;
  rev: number | null;
  value_json: string | null;
  flag: string | null;
  await_rev: number | null;
}

export interface DealOutboxRow {
  project_ref: string;
  owner_user_id: string;
  entity: string;
  local_id: string;
  part: DealPart;
  transaction_id: string;
  value_json: string;
  base_rev: number | null;
  edit_seq: number | null;
  edited_at: string;
  clock_epoch: number | null;
  op_id: string;
  generation: number;
  held_locked: number;
  last_answer: string | null;
  cloud_id: string;
}

function parseValue(part: DealPart, json: string | null): PartValue | null {
  if (json === null) return null;
  try {
    return readPartValue(part, JSON.parse(json));
  } catch {
    return null;
  }
}

type LocalDeal = DealRow & FreezeState;

function localDeal(db: SqlDb, transactionId: string, userId: string): LocalDeal | null {
  const r = db.prepare(SELECT_DEAL_FOR_PASS_SQL).get(transactionId) as (LocalDeal & { user_id?: unknown }) | undefined;
  if (!r || r.user_id !== userId) return null;
  return { ...r, ...(db.prepare("SELECT first_exported_at FROM transactions WHERE id = ?").get(transactionId) as FreezeState) };
}

/** ELIGIBLE_DEAL_WHERE on a row that was read: a deal that is saved online. */
function eligibleHere(db: SqlDb, transactionId: string): boolean {
  return !!db.prepare(`SELECT 1 FROM transactions t WHERE t.id = ? AND ${ELIGIBLE_DEAL_WHERE}`).get(transactionId);
}

const lockedHere = (deal: DealRow): boolean => dealLockReason(typeof deal.submission_status === "string" ? deal.submission_status : null) !== null;

/** This computer keeps its value of the part: the deal is submitted here, or exported here and the part is frozen since. */
const fixedHere = (deal: LocalDeal, part: DealPart): boolean =>
  lockedHere(deal) || (isTransactionFrozen(deal) && DEAL_PART_COLUMNS[part].some((c) => isFrozenIdentityField(c)));

/** Everything one write of this module needs to know about where it is. */
class Tracked {
  readonly at: string;
  constructor(
    readonly db: SqlDb,
    readonly projectRef: string,
    readonly userId: string,
    now: Date,
    readonly audit: DealEditAudit,
  ) {
    this.at = now.toISOString();
  }

  guarded<T>(fn: () => T): T {
    return this.db.transaction(() => {
      this.db.prepare("INSERT OR REPLACE INTO cloud_sync_applying (id, started_at) VALUES (1, ?)").run(this.at);
      const out = fn();
      this.db.exec("DELETE FROM cloud_sync_applying");
      return out;
    })();
  }

  shadows(localId: string): Map<string, Shadow> {
    const rows = this.db
      .prepare("SELECT part, rev, value_json, flag, await_rev FROM cloud_sync_deal_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND local_id = ?")
      .all(this.projectRef, this.userId, localId) as Shadow[];
    return new Map(rows.map((r) => [r.part, r]));
  }

  waiting(localId: string): Set<string> {
    const rows = this.db
      .prepare("SELECT part FROM cloud_sync_deal_outbox WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND local_id = ?")
      .all(this.projectRef, this.userId, localId) as Array<{ part: string }>;
    return new Set(rows.map((r) => r.part));
  }

  writeShadow(localId: string, cloudId: string, part: DealPart, s: { rev: number | null; value_json: string | null; by?: string | null; flag: string | null; await_rev: number | null }): void {
    this.db
      .prepare(
        `INSERT INTO cloud_sync_deal_state (project_ref, owner_user_id, entity, local_id, part, transaction_id, cloud_id, rev, value_json, changed_by, flag, await_rev, updated_at)
         VALUES (?, ?, 'deal', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT (project_ref, owner_user_id, entity, local_id, part) DO UPDATE SET cloud_id = excluded.cloud_id, rev = excluded.rev,
           value_json = excluded.value_json, changed_by = coalesce(excluded.changed_by, changed_by), flag = excluded.flag,
           await_rev = excluded.await_rev, updated_at = excluded.updated_at`,
      )
      .run(this.projectRef, this.userId, localId, part, localId, cloudId, s.rev, s.value_json, s.by ?? null, s.flag, s.await_rev, this.at);
  }

  /**
   * Values from online onto the deal, with their audit entry, together. A value the local table refuses is flagged.
   * A part that is fixed here is not written: this computer keeps the value it submitted or exported and queues it as
   * held, on the revision just seen. `overFixed` only for an older database that came back, where the online values win.
   */
  writeLocal(localId: string, cloudId: string, values: Array<{ part: DealPart; value: PartValue }>, overFixed = false): { written: number; queued: number } {
    let queued = 0;
    let written = 0;
    const deal = localDeal(this.db, localId, this.userId);
    if (!deal) return { written, queued };
    const shadows = this.shadows(localId);
    const done: DealPart[] = [];
    for (const { part, value } of values) {
      if (!overFixed && fixedHere(deal, part)) {
        queued += this.queue(localId, part, shadows.get(part)?.rev ?? null, true);
        continue;
      }
      const cols = localColumns(part, value);
      const names = Object.keys(cols);
      try {
        this.db.transaction(() => {
          this.db.prepare(`UPDATE transactions SET ${names.map((c) => `${c} = ?`).join(", ")} WHERE id = ? AND user_id = ?`).run(...names.map((c) => cols[c]), localId, this.userId);
        })();
        done.push(part);
        written++;
      } catch {
        const s = shadows.get(part);
        this.writeShadow(localId, cloudId, part, { rev: s?.rev ?? null, value_json: s?.value_json ?? null, flag: "write_failed", await_rev: null });
      }
    }
    // outside the inner savepoints on purpose: an audit entry that fails takes the whole write with it
    if (done.length > 0) this.audit({ userId: this.userId, transactionId: localId, parts: done });
    return { written, queued };
  }

  notice(localId: string, part: string | null, kind: string, detail: unknown, seq: number | null = null, seen = false): void {
    this.db
      .prepare(
        `INSERT INTO cloud_sync_deal_notices (project_ref, owner_user_id, entity, local_id, part, kind, transaction_id, detail_json, seq, created_at, dismissed_at)
         VALUES (?, ?, 'deal', ?, ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(this.projectRef, this.userId, localId, part, kind, localId, JSON.stringify(detail), seq, this.at, seen ? this.at : null);
  }

  /** An edit this module queues itself: `held` keeps this computer's value of a part that is fixed here. Its time is unknown. */
  queue(localId: string, part: DealPart, baseRev: number | null, held: boolean): number {
    return this.db.transaction(() => {
      const r = this.db
        .prepare(
          `INSERT INTO cloud_sync_deal_outbox (project_ref, owner_user_id, entity, local_id, part, transaction_id, value_json, base_rev, edit_seq, edited_at, clock_epoch, op_id, generation, held_locked)
           VALUES (?, ?, 'deal', ?, ?, ?, NULL, ?, ?, ?, ?, lower(hex(randomblob(16))), 1, ?)
           ON CONFLICT (project_ref, owner_user_id, entity, local_id, part) DO NOTHING`,
        )
        .run(this.projectRef, this.userId, localId, part, localId, baseRev, nextEditSeq(this.db, this.projectRef), this.at, SCAN_EPOCH, held ? 1 : 0) as { changes?: number | bigint };
      return Number(r?.changes ?? 0);
    })();
  }
}

// ================================================================ sending

/**
 * This account's edits that can go now, in the order they were made. In the same transaction the value of a row that is
 * read for the first time is stored in it: a repeat sends the same bytes under the same op_id.
 *  - a deal that never got online: its rows go, the first save of the whole row carries the values;
 *  - a deal that is deleted here, or not saved online for another reason (rejected): its rows wait for the deal step.
 * `fresh`: only rows the server has not answered yet.
 */
export function readDealOutbox(db: SqlDb, projectRef: string, userId: string, fresh = false): DealOutboxRow[] {
  return db.transaction(() => {
    const rows = db
      .prepare(
        `SELECT o.*, coalesce(ds.cloud_id, (SELECT st.cloud_id FROM cloud_sync_deal_state st WHERE st.project_ref = o.project_ref AND st.owner_user_id = o.owner_user_id
                    AND st.entity = o.entity AND st.local_id = o.local_id AND st.cloud_id IS NOT NULL LIMIT 1)) AS cloud_id
           FROM cloud_sync_deal_outbox o
           LEFT JOIN cloud_sync_state ds ON ds.project_ref = o.project_ref AND ds.owner_user_id = o.owner_user_id AND ds.entity = 'deal' AND ds.local_id = o.transaction_id
          WHERE o.project_ref = ? AND o.owner_user_id = ? AND o.entity = 'deal'
          ORDER BY o.edit_seq IS NULL, o.edit_seq, o.edited_at, o.local_id, o.part`,
      )
      .all(projectRef, userId) as Array<Omit<DealOutboxRow, "cloud_id" | "value_json"> & { cloud_id: string | null; value_json: string | null }>;
    const drop = db.prepare("DELETE FROM cloud_sync_deal_outbox WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND local_id = ? AND part = ?");
    const store = db.prepare("UPDATE cloud_sync_deal_outbox SET value_json = ?, held_locked = ? WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND local_id = ? AND part = ?");
    const values = new Map<string, { parts: Record<DealPart, PartValue>; deal: LocalDeal }>();
    const out: DealOutboxRow[] = [];
    for (const r of rows) {
      if (!r.cloud_id) {
        drop.run(projectRef, userId, r.local_id, r.part);
        continue;
      }
      if (fresh && r.last_answer !== null) continue;
      if (!isDealPart(r.part) || !eligibleHere(db, r.local_id)) continue;
      let json = r.value_json;
      let held = r.held_locked;
      let v = values.get(r.local_id);
      if (!v) {
        const deal = localDeal(db, r.local_id, userId);
        if (!deal) continue;
        v = { parts: dealPartValues(deal), deal };
        values.set(r.local_id, v);
      }
      // an edit that waits for the end of a submission, on a deal that is submitted here with another value: it goes on
      // waiting. Taken now, it would change online what this computer submitted.
      if (lockedHere(v.deal) && r.last_answer === "locked" && held !== 1 && !samePartValue(r.part, v.parts[r.part], parseValue(r.part, json))) continue;
      if (json === null) {
        json = JSON.stringify(v.parts[r.part]);
        // submitted or exported here before the edit was sent: this computer keeps that value
        held = held === 1 || fixedHere(v.deal, r.part) ? 1 : 0;
        store.run(json, held, projectRef, userId, r.local_id, r.part);
      }
      out.push({ ...r, cloud_id: r.cloud_id, value_json: json, held_locked: held });
    }
    return out;
  })();
}

/** Every edit was answered at least once (a kept answer counts) and nothing of the feed is owed. */
export function dealsCaughtUp(db: SqlDb, projectRef: string, userId: string): { ready: boolean; seq: number } {
  const c = getDealCursor(db, projectRef, userId);
  const open = db
    .prepare("SELECT 1 FROM cloud_sync_deal_outbox WHERE project_ref = ? AND owner_user_id = ? AND last_answer IS NULL LIMIT 1")
    .get(projectRef, userId);
  return { ready: c !== null && c.full_pull_owed === 0 && !open, seq: c?.last_seq ?? 0 };
}

export interface DealAnswerResult {
  /** The row left the outbox. */
  settled: boolean;
  /** Parts written to the deal on this computer. */
  written: number;
}

/**
 * One answer, one transaction. `sent` is the row as it was sent: when the person edited the part again meanwhile (another
 * generation), the row stays, a value the server took becomes its base, and the deal keeps what the person typed.
 */
export function applyDealAnswer(
  db: SqlDb,
  sent: DealOutboxRow,
  answer: Record<string, unknown>,
  action: DealAnswerAction,
  audit: DealEditAudit,
  now: Date,
): DealAnswerResult {
  const { part, local_id: localId, cloud_id: cloudId } = sent;
  const t = new Tracked(db, sent.project_ref, sent.owner_user_id, now, audit);
  const parts = answer.parts as Record<string, { rev?: unknown }> | undefined;
  const answered = parts && typeof parts === "object" ? parts[part]?.rev : undefined;
  const rev = typeof answered === "number" ? answered : null;
  const status = typeof answer.status === "string" ? answer.status.slice(0, 64) : "unknown";
  const key = [sent.project_ref, sent.owner_user_id, localId, part] as const;
  const row = (sql: string) => db.prepare(`${sql} WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND local_id = ? AND part = ?`);
  return db.transaction(() =>
    t.guarded(() => {
      const cur = row("SELECT generation, op_id FROM cloud_sync_deal_outbox").get(...key) as { generation: number; op_id: string } | undefined;
      const same = !!cur && cur.generation === sent.generation && cur.op_id === sent.op_id;
      const shadow = t.shadows(localId).get(part) ?? { part, rev: null, value_json: null, flag: null, await_rev: null };
      const sentValue = parseValue(part, sent.value_json) as PartValue;
      const deal = localDeal(db, localId, sent.owner_user_id);
      const keep: DealAnswerResult = { settled: false, written: 0 };
      const settle = () => row("DELETE FROM cloud_sync_deal_outbox").run(...key);
      /** The value this computer has to show now (rule W, or a value that was taken); a part that is fixed here keeps its own. */
      const show = (value: PartValue | null): number => {
        if (!value || !deal || samePartValue(part, dealPartValues(deal)[part], value)) return 0;
        return t.writeLocal(localId, cloudId, [{ part, value }]).written;
      };

      if (action === "keep" || ((action === "taken" || action === "same" || action === "lost") && rev === null)) {
        if (same) row("UPDATE cloud_sync_deal_outbox SET last_answer = ?").run(status, ...key);
        return keep;
      }

      if (action === "locked") {
        if (!same) return keep;
        if (deal && fixedHere(deal, part)) {
          if (sent.held_locked !== 1 && samePartValue(part, dealPartValues(deal)[part], sentValue)) {
            // submitted or exported here with this value, after the row was stored: sent again as the value this computer
            // keeps, read anew from the deal, a new operation
            row("UPDATE cloud_sync_deal_outbox SET held_locked = 1, value_json = NULL, op_id = lower(hex(randomblob(16))), generation = generation + 1").run(...key);
          } else row("UPDATE cloud_sync_deal_outbox SET last_answer = ?").run(status, ...key);
          return keep;
        }
        row("UPDATE cloud_sync_deal_outbox SET last_answer = ?").run(status, ...key);
        return { settled: false, written: show(parseValue(part, shadow.value_json)) };
      }

      if (action === "taken" || action === "same") {
        const newer = shadow.rev !== null && shadow.rev > (rev as number);
        if (!newer) {
          // "same" at the revision the shadow has says nothing new
          const value_json = action === "same" && shadow.rev === rev && shadow.value_json !== null ? shadow.value_json : JSON.stringify(sentValue);
          t.writeShadow(localId, cloudId, part, { rev, value_json, by: `desktop:${currentInstallId(db, sent.project_ref) ?? ""}`, flag: null, await_rev: null });
        } else if (shadow.flag !== null) t.writeShadow(localId, cloudId, part, { ...shadow, flag: null });
        if (!same) {
          if (cur) row("UPDATE cloud_sync_deal_outbox SET base_rev = ?").run(rev, ...key);
          return keep;
        }
        settle();
        // the answer can be older than what the feed brought meanwhile: then that is the online value
        if (newer) return { settled: true, written: show(parseValue(part, shadow.value_json)) };
        // a value that waited while the deal was locked comes back onto the screen
        return { settled: true, written: show(sentValue) };
      }

      if (action === "unsaved") {
        if (!same) return keep;
        settle();
        t.writeShadow(localId, cloudId, part, { ...shadow, flag: "not_saved" });
        return { settled: true, written: 0 };
      }

      // lost, or refused for good: the online value is shown, one notice
      t.notice(localId, part, status, { sent: sentValue, field: typeof answer.field === "string" ? answer.field : null });
      if (!same) return keep;
      settle();
      if (action === "lost" && (shadow.rev === null || shadow.rev < (rev as number))) {
        t.writeShadow(localId, cloudId, part, { ...shadow, flag: null, await_rev: rev });
        return { settled: true, written: 0 };
      }
      if (action === "online" && deal && fixedHere(deal, part)) {
        // refused for good, and submitted or exported here with this value: it stays, marked, and is not queued again
        t.writeShadow(localId, cloudId, part, { ...shadow, flag: "not_saved" });
        return { settled: true, written: 0 };
      }
      if (shadow.flag !== null) t.writeShadow(localId, cloudId, part, { ...shadow, flag: null });
      return { settled: true, written: show(parseValue(part, shadow.value_json)) };
    }),
  )();
}

/** An operation the server cannot read at all: set aside like a refused value, the person's text stays. */
export function setDealEditAside(db: SqlDb, sent: DealOutboxRow, code: string, audit: DealEditAudit, now: Date): void {
  db.transaction(() => {
    applyDealAnswer(db, sent, { status: "rejected", reason: "invalid_value" }, "unsaved", audit, now);
    new Tracked(db, sent.project_ref, sent.owner_user_id, now, audit).notice(sent.local_id, sent.part, "set_aside", { code });
  })();
}

// ================================================================ the scan

/**
 * Queues every part whose local value is not the online one: edits made while nobody recorded them (before tracking
 * began, or while an older version of the app ran). Their time is not known, so they never win by time; their base is the
 * revision last seen, so they apply when nobody else changed the part since. Never replaces a waiting edit.
 */
function scanDeals(t: Tracked, only?: ReadonlySet<string>): number {
  const ids = (
    t.db
      .prepare(
        `SELECT t.id FROM transactions t WHERE t.user_id = ? AND ${ELIGIBLE_DEAL_WHERE}
            AND t.id IN (SELECT local_id FROM cloud_sync_deal_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal') ORDER BY t.id`,
      )
      .all(t.userId, t.projectRef, t.userId) as Array<{ id: string }>
  ).map((r) => r.id);
  let n = 0;
  for (const id of ids) {
    if (only && !only.has(id)) continue;
    const deal = localDeal(t.db, id, t.userId);
    if (!deal) continue;
    const local = dealPartValues(deal);
    const waiting = t.waiting(id);
    for (const [part, s] of t.shadows(id)) {
      if (!isDealPart(part) || waiting.has(part) || s.flag !== null || s.await_rev !== null) continue;
      const online = parseValue(part, s.value_json);
      if (online && !samePartValue(part, local[part], online)) n += t.queue(id, part, s.rev, fixedHere(deal, part));
    }
  }
  return n;
}

// ================================================================ the pull

export interface DealPage {
  rows: Array<Record<string, unknown>>;
  head: number;
  next_after: number;
  horizon: number;
  install_max_edit_seq: number | null;
}

export interface DealPageResult {
  /** Nothing was applied, the feed is read from 0: the server asked for it, or this database is an older copy of itself. */
  again?: "resync" | "older";
  /** The last page of this pull. */
  complete: boolean;
  /** This page ended a full pull; the scan ran in its transaction. */
  fullPullDone: boolean;
  /** Edits this page queued (the scan, a part seen for the first time, a value that is fixed here). */
  queued: number;
  /** Parts written to deals on this computer. */
  written: number;
}

/** As the todos: a dismissed notice is kept 30 days, any notice 90. */
function pruneNotices(db: SqlDb, projectRef: string, userId: string, now: Date): void {
  const before = (days: number) => new Date(now.getTime() - days * 86_400_000).toISOString();
  db.prepare(
    "DELETE FROM cloud_sync_deal_notices WHERE project_ref = ? AND owner_user_id = ? AND ((dismissed_at IS NOT NULL AND created_at < ?) OR created_at < ?)",
  ).run(projectRef, userId, before(NOTICE_KEEP_DISMISSED_DAYS), before(NOTICE_KEEP_DAYS));
}

/** The edit numbers of this computer online are above its own counter: this file is older than its own history. */
function dealsBehind(db: SqlDb, projectRef: string, installMax: number | null): boolean {
  const install = currentInstallId(db, projectRef);
  if (installMax === null || !install) return false;
  const k = db.prepare("SELECT edit_seq, rewound_at FROM cloud_sync_todo_counter WHERE project_ref = ? AND install_id = ?").get(projectRef, install) as
    | { edit_seq: number; rewound_at: string | null }
    | undefined;
  return !!k && !k.rewound_at && k.edit_seq < installMax;
}

/**
 * One page of cloud_deal_pull, with its place in the feed, in one transaction (wire contract part 3 section 7).
 * A part is written when its revision is above the shadow's, except:
 *  - it waits in the outbox (rule S), or it is fixed here (the local value stays and goes back as "held");
 *  - it is seen for the first time, or a full pull meets a local value that is neither the one last seen online nor the
 *    pulled one: an edit nobody recorded. It stays and is queued on the pulled revision.
 * In a full pull after an older database came back the online value always wins.
 */
function applyDealPage(db: SqlDb, ctx: { projectRef: string; userId: string; audit: DealEditAudit; now: Date }, page: DealPage): DealPageResult {
  const { projectRef, userId } = ctx;
  const t = new Tracked(db, projectRef, userId, ctx.now, ctx.audit);
  return db.transaction(() => {
    const cur = getDealCursor(db, projectRef, userId);
    if (!cur) return { complete: true, fullPullDone: false, queued: 0, written: 0 };
    const full = cur.full_pull_owed === 1;
    const onlineWins = full && cur.full_pull_kind === "restore";
    const complete = page.next_after >= page.head;
    const firstSeen = new Set<string>();
    let queued = 0;
    let written = 0;

    const applyDeal = (r: Record<string, unknown>): void => {
      const localId = typeof r.local_id === "string" ? r.local_id : "";
      const cloudId = typeof r.cloud_id === "string" ? r.cloud_id : "";
      if (!localId || !cloudId) return;
      const removed = r.removed_at !== null && r.removed_at !== undefined;
      if (r.purged === true) {
        eraseDealRows(db, localId, { projectRef, userId });
        return;
      }
      if (removed) {
        // gone online, as these answers had said
        db.prepare("DELETE FROM cloud_sync_deal_outbox WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND local_id = ? AND last_answer IN ('not_found', 'refused_removed')").run(projectRef, userId, localId);
      }
      const deal = localDeal(db, localId, userId);
      const pulled = r.parts as Record<string, { rev?: unknown; value?: unknown; by?: unknown }> | undefined;
      if (removed && (!deal || !eligibleHere(db, localId))) {
        // Deleted here (an older version leaves the rows of its edits), or rejected here, so removed online by this
        // computer. Saved again later, the deal gets a new number and is seen for the first time: what differs then is
        // queued. An edit that waited for ever would keep "ready" from being said.
        resetDeal(db, projectRef, userId, localId);
        return;
      }
      if (!deal || !pulled || typeof pulled !== "object") return;
      const local = dealPartValues(deal);
      const shadows = t.shadows(localId);
      const waiting = t.waiting(localId);
      const writes: Array<{ part: DealPart; value: PartValue }> = [];
      for (const part of DEAL_PARTS) {
        const p = pulled[part];
        const value = readPartValue(part, p?.value);
        if (!p || typeof p.rev !== "number" || !value) continue;
        const s = shadows.get(part);
        const newer = !s || s.rev === null || p.rev > s.rev;
        // a full pull also repairs a shadow above the server's revision (the online copy was made anew)
        if (!newer && (!full || (s.flag !== null && !onlineWins))) continue;
        const known = s ? parseValue(part, s.value_json) : null;
        const awaited = !!s && s.await_rev !== null;
        t.writeShadow(localId, cloudId, part, {
          rev: p.rev,
          value_json: JSON.stringify(value),
          by: typeof p.by === "string" ? p.by : null,
          flag: null,
          await_rev: awaited && p.rev < (s.await_rev as number) && !full ? s.await_rev : null,
        });
        if (waiting.has(part) || samePartValue(part, local[part], value)) continue;
        const unrecorded = full ? !awaited && (s?.flag ?? null) === null && !(newer && samePartValue(part, local[part], known)) : !s;
        if (!onlineWins && unrecorded) firstSeen.add(localId);
        else writes.push({ part, value });
      }
      if (writes.length === 0) return;
      const done = t.writeLocal(localId, cloudId, writes, onlineWins);
      written += done.written;
      queued += done.queued;
    };

    const applyEvent = (r: Record<string, unknown>): void => {
      const seq = typeof r.seq === "number" ? r.seq : null;
      if (r.about !== "deal" || r.outcome !== "lost" || seq === null || typeof r.cloud_id !== "string") return;
      if (db.prepare("SELECT 1 FROM cloud_sync_deal_notices WHERE project_ref = ? AND owner_user_id = ? AND seq = ?").get(projectRef, userId, seq)) return;
      const localId = (
        db.prepare("SELECT local_id FROM cloud_sync_deal_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND cloud_id = ? LIMIT 1").get(projectRef, userId, r.cloud_id) as
          | { local_id: string }
          | undefined
      )?.local_id;
      if (!localId) return;
      const part = typeof r.part === "string" ? r.part : null;
      const sent = isDealPart(part) ? readPartValue(part, r.loser_value) : null;
      // the answer to the edit may have told it already: that notice gets the number, no second one is made
      const told = (
        db.prepare("SELECT id, detail_json FROM cloud_sync_deal_notices WHERE project_ref = ? AND owner_user_id = ? AND local_id = ? AND part IS ? AND kind = 'lost' AND seq IS NULL").all(projectRef, userId, localId, part) as Array<{
          id: number;
          detail_json: string;
        }>
      ).find((n) => isDealPart(part) && samePartValue(part, readPartValue(part, (JSON.parse(n.detail_json) as { sent?: unknown }).sent), sent));
      if (told) db.prepare("UPDATE cloud_sync_deal_notices SET seq = ? WHERE id = ?").run(seq, told.id);
      else t.notice(localId, part, "lost", { sent, by: typeof r.other_by === "string" ? r.other_by : null }, seq, full);
    };

    t.guarded(() => {
      for (const r of page.rows) if (r.entity === "deal") applyDeal(r);
      for (const r of page.rows) if (r.entity === "event") applyEvent(r);
      // any other entity: this build does not know it; the place in the feed moves on
      const install = currentInstallId(db, projectRef);
      if (install && page.install_max_edit_seq !== null) {
        db.prepare("UPDATE cloud_sync_todo_counter SET edit_seq = max(edit_seq, ?) WHERE project_ref = ? AND install_id = ?").run(page.install_max_edit_seq, projectRef, install);
      }
      db.prepare("UPDATE cloud_sync_deal_cursor SET last_seq = ?, horizon = ?, updated_at = ? WHERE project_ref = ? AND owner_user_id = ?").run(page.next_after, page.horizon, t.at, projectRef, userId);
      if (!complete) return;
      pruneNotices(db, projectRef, userId, ctx.now);
      if (full) {
        db.prepare("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 0, full_pull_kind = NULL WHERE project_ref = ? AND owner_user_id = ?").run(projectRef, userId);
        // everything the server has was read: nothing is awaited any more
        db.prepare("UPDATE cloud_sync_deal_state SET await_rev = NULL WHERE project_ref = ? AND owner_user_id = ? AND await_rev IS NOT NULL").run(projectRef, userId);
      } else if (db.prepare("SELECT 1 FROM cloud_sync_deal_state WHERE project_ref = ? AND owner_user_id = ? AND await_rev IS NOT NULL LIMIT 1").get(projectRef, userId)) {
        // the feed is at its end and did not bring the value that won: read it from the start
        oweFullPull(db, projectRef, userId, ctx.now);
      }
    });
    if (complete && full) queued += scanDeals(t);
    else if (firstSeen.size > 0) queued += scanDeals(t, firstSeen);
    return { complete, fullPullDone: complete && full, queued, written };
  })();
}

/**
 * What an answer of cloud_deal_pull does here, in one transaction: a page is applied; null (the server asks to start
 * again), or a page that shows this database to be an older copy of itself, starts the feed from 0 and applies nothing.
 */
export function takeDealPage(db: SqlDb, ctx: { projectRef: string; userId: string; audit: DealEditAudit; now: Date }, page: DealPage | null): DealPageResult {
  const { projectRef, userId, now } = ctx;
  return db.transaction((): DealPageResult => {
    const none = { complete: false, fullPullDone: false, queued: 0, written: 0 };
    if (!page) {
      oweFullPull(db, projectRef, userId, now);
      return { ...none, again: "resync" };
    }
    if (getDealCursor(db, projectRef, userId)?.full_pull_kind !== "restore" && dealsBehind(db, projectRef, page.install_max_edit_seq)) {
      restartDealsAfterReplacement(db, projectRef, userId, now);
      return { ...none, again: "older" };
    }
    return applyDealPage(db, ctx, page);
  })();
}
