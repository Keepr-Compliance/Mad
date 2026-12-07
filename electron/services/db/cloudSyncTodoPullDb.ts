/**
 * Keepr Cloud todos, the pull's local writes — BACKLOG-4263 PR-4b (plan §3.2 "Pull page", §3.4, §2.4; plan
 * check R3, R4, D7, E4; PR-2 review R1 / DR1 and its PR-4b carry list; PR-4a review C and "For PR-4b").
 *
 * Every function here is synchronous: one page is ONE better-sqlite3 transaction with no `await` inside, so
 * nothing else on the connection can run inside it (a user edit therefore always lands before or after a
 * page, never inside the guarded part, and always records its op). The page's transaction holds:
 *   the apply guard (capture triggers write no op), every row of the page (each in a savepoint), the retry of
 *   parked rows, the counter raise, the cursor pair (next_after, horizon), and on the last page of a pull the
 *   end of a full pull, the re-apply of failed local writes and the post-pull scan. A crash anywhere rolls the
 *   whole page back, so the cursor never moves past a page that was not applied, and a re-delivered page
 *   applies to the same result (see the rules below: nothing is written for a rev the shadow already holds).
 *
 * The rows are cloud_todo_pull's (supabase/migrations/20261118110000_backlog_4263_todo_server_core.sql
 * `cloud_todo_pull`, `_cloud_todo_item_json`, `_cloud_todo_checklist_json`; contract `pull`), observed on the
 * test database by supabase/tests/backlog-4263-pr4b/harness-4b.sql.
 *
 * Rules, per row (item or checklist), for the parts done/title/note/due/order (checklist: order):
 * - A part with an outbox row (or the entity's create still waiting) is never written: the server judges the
 *   waiting op (plan §3.3).
 * - Incremental pull: the shadow and the local row take the pulled value when its rev is above the shadow's
 *   (a rev the shadow holds — this computer's own change coming back — writes nothing and records no op).
 * - Full pull: the shadow takes every pulled value. The local row takes it too, except — outside a restore
 *   pull — a part this computer wrote last (`by` = this install): that local value is this computer's own and
 *   at least as new; the scan after the pull sends the difference against the pulled rev, so it applies
 *   causally. In a restore pull (after a backup restore) the cloud's value always wins.
 * - A locked deal (local submission status) never takes another side's value: the shadow does, and an op
 *   with this computer's value, base_rev = the pulled rev and held_locked, is queued (plan §2.4).
 * - Removed online: the local row is deleted under the guard (its BEFORE DELETE trigger archives it to trash
 *   and writes no op, D7). Restored online (the shadow knew it removed): the local row is created again from
 *   the pulled values and the trash (links whose evidence still exists); a checklist brings back its items.
 * - New online (no shadow, no local row): created locally under the guard with the cloud's local_id.
 * - Purged online: the local row, the shadow and the trash row go.
 * - A row whose deal is not on this computer is skipped. A row that cannot be applied yet (its checklist or
 *   deal unknown, a CHECK failure) is parked and retried after every page.
 * - Deal rows are not applied (deals are one-way; a deal removed online is not removed here).
 * - Conflict events become notices, once per change_seq.
 */
import type { SqlDb } from "./cloudSyncSqlDb";
import type { JsonValue } from "../cloudSync/jcs";
import { TRANSACTION_SUBMISSION_STATUS_SQL } from "./core/transactionEligibilitySql";
import { MY_ITEMS_TEMPLATE_ID } from "./checklistPrivacy";
import { authorColumns, authorFromPart, type PartAuthor } from "./checklistItemAuthor";
import { dealLockReason } from "../transactionEligibility";
import { archivedDealRemovedOnline, restoreArchivedDeal, type RestoreArgs } from "./cloudSyncDealArchive";
import {
  currentInstallId,
  getTodoCursor,
  nextEditSeq,
  scanTodos,
  stepTodoEpoch,
} from "./cloudSyncTodoDbService";
import {
  HELD_LOCKED_KEY,
  ITEM_PARTS,
  PART_COLUMNS,
  partColumns,
  partValue,
  samePart,
  type TodoPart,
} from "../cloudSync/todos/wire";

const STATE_PARTS = [
  "done",
  "title",
  "note",
  "due",
  "order",
  "removed",
] as const;
type StatePart = (typeof STATE_PARTS)[number];

export interface PulledPart {
  rev: number;
  value: JsonValue;
  by: string | null;
  /** The part's effective time as the server feed sent it (PR-6: the AI-app marker). */
  at?: string | null;
  /** PR-11c: the AI app's provider on an item's done and note parts (absent from a server without 20261119100000). */
  app?: string | null;
}

/** PR-11c: the author of a pulled part (checklistItemAuthor.ts authorFromPart). */
function pulledAuthor(p: PulledPart | undefined): PartAuthor | null {
  return p ? authorFromPart(p.by, p.app ?? null, p.at ?? null) : null;
}

export interface PullPage {
  rows: Array<Record<string, unknown>>;
  next_after: number;
  horizon: number;
  install_max_edit_seq: number | null;
}

export interface PageCounts {
  applied: number;
  unchanged: number;
  skipped: number;
  parked: number;
  unparked: number;
  events: number;
  held: number;
  localWrites: number;
  /**
   * BACKLOG-4273: the local transaction ids whose checklist or item rows this page wrote or deleted. Filled from the
   * page's own set only when the page's transaction returns (a rolled-back page carries none).
   */
  deals: string[];
  /** True on the last page of a pull (a short page). */
  complete: boolean;
  /** True when this page finished a full pull. */
  fullPullDone: boolean;
  scanned: number;
  reapplied: number;
}

export interface PullCtx {
  projectRef: string;
  userId: string;
  installId: string;
  now: Date;
  /**
   * BACKLOG-4263 PR-4c (plan §14 "Restore online", W33): a deal row that is live online again (restored elsewhere)
   * whose deal this computer archived is restored here from the archive, inside this page, with this audit entry.
   * Absent: no deal is restored by a pull.
   */
  auditRestore?: RestoreArgs["audit"];
}

type Row = Record<string, unknown>;

/** PR-6: an AI app's actor as the server writes it (`ai_app:` + the connection id). Anything else is not a marker. */
export const AI_BY = /^ai_app:[0-9A-Za-z-]{1,64}$/;

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}
function str(v: unknown): string | null {
  return typeof v === "string" ? v : null;
}
function obj(v: unknown): Record<string, unknown> | null {
  return v && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : null;
}

function pulledParts(row: Row): Partial<Record<StatePart, PulledPart>> {
  const out: Partial<Record<StatePart, PulledPart>> = {};
  const parts = obj(row.parts);
  if (!parts) return out;
  for (const p of STATE_PARTS) {
    const v = obj(parts[p]);
    const rev = v ? num(v.rev) : null;
    if (!v || rev === null) continue;
    out[p] = { rev, value: (v.value ?? null) as JsonValue, by: str(v.by), at: str(v.at), app: str(v.app) };
  }
  return out;
}

function removedValue(v: JsonValue | undefined): boolean {
  const o = obj(v);
  return !!o && o.removed_at !== null && o.removed_at !== undefined;
}

function parseJson(s: unknown): JsonValue | undefined {
  if (typeof s !== "string") return undefined;
  try {
    return JSON.parse(s) as JsonValue;
  } catch {
    return undefined;
  }
}

interface Shadow extends Row {
  local_id: string;
  cloud_id: string | null;
  transaction_id: string | null;
}

/** Is this deal locked on this computer (plan §2.4; the rule is transactionEligibility.dealLockReason). */
export function dealLockedHere(db: SqlDb, transactionId: string): boolean {
  const r = db.prepare(TRANSACTION_SUBMISSION_STATUS_SQL).get(transactionId) as
    { submission_status: string | null } | undefined;
  return dealLockReason(r?.submission_status) !== null;
}

class Page {
  readonly counts: PageCounts = {
    applied: 0,
    unchanged: 0,
    skipped: 0,
    parked: 0,
    unparked: 0,
    events: 0,
    held: 0,
    localWrites: 0,
    deals: [],
    complete: false,
    fullPullDone: false,
    scanned: 0,
    reapplied: 0,
  };
  private readonly by: string;
  private readonly at: string;
  /** BACKLOG-4273: local transaction ids whose checklist rows this page wrote or deleted (see PageCounts.deals). */
  readonly deals = new Set<string>();
  /** cloud deal id -> local transaction id, from this page's deal rows */
  private readonly dealRows = new Map<string, string>();

  constructor(
    private readonly db: SqlDb,
    private readonly ctx: PullCtx,
    private readonly full: boolean,
    /** A full pull in which the cloud's value always wins (owed after a backup restore or a resync). */
    private readonly cloudWins: boolean,
    /**
     * PR-6: a full pull after this user's todo records were cleared (turn-on, reclaim, an account reset: kind NULL
     * or 'behind'). Its conflict events are history this computer already saw or never needs; they are stored
     * already dismissed, so old conflicts do not come back as notices.
     */
    private readonly eventsSeen: boolean = false,
  ) {
    this.by = `desktop:${ctx.installId}`;
    this.at = ctx.now.toISOString();
  }

  noteDealRow(row: Row): void {
    const cid = str(row.cloud_id);
    const lid = str(row.local_id);
    if (cid && lid) this.dealRows.set(cid, lid);
  }

  // ------------------------------------------------------------ lookups

  private shadowByCloud(entity: string, cloudId: string): Shadow | null {
    return (
      (this.db
        .prepare(
          "SELECT * FROM cloud_sync_todo_state WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND cloud_id = ?",
        )
        .get(this.ctx.projectRef, this.ctx.userId, entity, cloudId) as
        Shadow | undefined) ?? null
    );
  }

  private shadowByLocal(entity: string, localId: string): Shadow | null {
    return (
      (this.db
        .prepare(
          "SELECT * FROM cloud_sync_todo_state WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND local_id = ?",
        )
        .get(this.ctx.projectRef, this.ctx.userId, entity, localId) as
        Shadow | undefined) ?? null
    );
  }

  private pending(entity: string, localId: string): Set<string> {
    return new Set(
      (
        this.db
          .prepare(
            "SELECT part FROM cloud_sync_todo_outbox WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND local_id = ?",
          )
          .all(this.ctx.projectRef, this.ctx.userId, entity, localId) as Array<{
          part: string;
        }>
      ).map((r) => r.part),
    );
  }

  private localItem(id: string): Row | null {
    return (
      (this.db
        .prepare(
          `SELECT i.*, c.transaction_id AS tx FROM transaction_checklist_items i JOIN transaction_checklists c ON c.id = i.checklist_id WHERE i.id = ?`,
        )
        .get(id) as Row | undefined) ?? null
    );
  }

  private localChecklist(id: string): Row | null {
    return (
      (this.db
        .prepare(
          "SELECT *, transaction_id AS tx FROM transaction_checklists WHERE id = ?",
        )
        .get(id) as Row | undefined) ?? null
    );
  }

  /** The local transaction of a cloud deal id: the deal's sync record, else this page's deal row. */
  private dealOf(cloudDealId: string | null): string | null {
    if (!cloudDealId) return null;
    const r = this.db
      .prepare(
        "SELECT local_id FROM cloud_sync_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'deal' AND cloud_id = ?",
      )
      .get(this.ctx.projectRef, this.ctx.userId, cloudDealId) as
      { local_id: string } | undefined;
    return r?.local_id ?? this.dealRows.get(cloudDealId) ?? null;
  }

  private dealHere(tx: string): boolean {
    const r = this.db
      .prepare("SELECT user_id FROM transactions WHERE id = ?")
      .get(tx) as { user_id: string } | undefined;
    return !!r && r.user_id === this.ctx.userId;
  }

  // ------------------------------------------------------------ writes

  private writeShadow(
    entity: string,
    localId: string,
    tx: string,
    cloudId: string,
    cloudDealId: string | null,
    parts: Partial<Record<StatePart, PulledPart>>,
    skip: Set<string>,
  ): void {
    const before = this.shadowByLocal(entity, localId);
    const next: Record<string, unknown> = {
      cloud_id: cloudId,
      cloud_deal_id: cloudDealId ?? before?.cloud_deal_id ?? null,
    };
    for (const p of STATE_PARTS) {
      const a = parts[p];
      const oldRev = before ? num(before[`${p}_rev`]) : null;
      const take =
        !!a && !skip.has(p) && (this.full || oldRev === null || a.rev > oldRev);
      next[`${p}_rev`] = take
        ? a!.rev
        : before
          ? (before[`${p}_rev`] ?? null)
          : null;
      next[`${p}_json`] = take
        ? JSON.stringify(a!.value)
        : before
          ? (before[`${p}_json`] ?? null)
          : null;
    }
    const cols = [
      "cloud_id",
      "cloud_deal_id",
      ...STATE_PARTS.flatMap((p) => [`${p}_rev`, `${p}_json`]),
    ];
    this.db
      .prepare(
        `INSERT INTO cloud_sync_todo_state (project_ref, owner_user_id, entity, local_id, transaction_id, ${cols.join(", ")}, updated_at)
         VALUES (?, ?, ?, ?, ?, ${cols.map(() => "?").join(", ")}, ?)
         ON CONFLICT (project_ref, owner_user_id, entity, local_id) DO UPDATE SET transaction_id = excluded.transaction_id,
           ${cols.map((c) => `${c} = excluded.${c}`).join(", ")}, updated_at = excluded.updated_at`,
      )
      .run(
        this.ctx.projectRef,
        this.ctx.userId,
        entity,
        localId,
        tx,
        ...cols.map((c) => next[c] as string | number | null),
        this.at,
      );
  }

  /**
   * PR-6 (v84): the AI-app marker. The ONLY writer of `changed_json` other than the confirm path's clear. Values come
   * from the server feed only: a written part's `by` (kept only when it is `ai_app:<id>` with a plain id) and `at`.
   * The latest such part becomes `{"part", "by", "at"}`; a later write of that part by any other side clears it.
   */
  private markChanged(localId: string, written: Array<{ part: TodoPart | "create"; pulled: PulledPart | undefined }>): void {
    if (written.length === 0) return;
    const cur = this.db
      .prepare("SELECT changed_json FROM cloud_sync_todo_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'item' AND local_id = ?")
      .get(this.ctx.projectRef, this.ctx.userId, localId) as { changed_json: string | null } | undefined;
    if (!cur) return;
    const prev = obj(parseJson(cur.changed_json));
    let next: Record<string, string> | null = prev ? (prev as Record<string, string>) : null;
    let best: { part: string; by: string; at: string } | null = null;
    for (const w of written) {
      const by = w.pulled?.by ?? null;
      const at = w.pulled?.at ?? null;
      if (by && AI_BY.test(by) && at && !Number.isNaN(Date.parse(at))) {
        if (!best || Date.parse(at) >= Date.parse(best.at)) best = { part: w.part, by, at: new Date(Date.parse(at)).toISOString() };
      } else if (next && next.part === w.part) next = null;
    }
    if (best) next = best;
    const text = next ? JSON.stringify({ part: next.part, by: next.by, at: next.at }) : null;
    if (text === cur.changed_json) return;
    this.db
      .prepare("UPDATE cloud_sync_todo_state SET changed_json = ? WHERE project_ref = ? AND owner_user_id = ? AND entity = 'item' AND local_id = ?")
      .run(text, this.ctx.projectRef, this.ctx.userId, localId);
  }

  /**
   * PR-11c: an item's done or note value and its author in ONE statement. `author` null (a re-applied failed write)
   * writes NULL into the part's author columns. The stamp is the `checked_at` of this same `set`.
   */
  /** BACKLOG-4273: a local checklist or item row of deal `tx` was written or deleted in this page. */
  private touched(tx: string): void {
    this.deals.add(tx);
  }

  private writeLocal(
    tx: string,
    entity: string,
    localId: string,
    part: TodoPart,
    value: JsonValue,
    author: PartAuthor | null,
  ): void {
    const values = partColumns(part, value);
    const set = entity === "item" ? { ...values, ...authorColumns(part, values, author) } : values;
    const table =
      entity === "item"
        ? "transaction_checklist_items"
        : "transaction_checklists";
    this.db
      .prepare(
        `UPDATE ${table} SET ${Object.keys(set)
          .map((c) => `${c} = ?`)
          .join(", ")} WHERE id = ?`,
      )
      .run(...Object.values(set), localId);
    this.counts.localWrites++;
    this.touched(tx);
  }

  /** plan §2.4: keep this computer's value on a locked deal; the op wins causally against the pulled rev. */
  private queueHeld(
    entity: string,
    localId: string,
    tx: string,
    part: TodoPart,
    local: Row,
    rev: number,
  ): void {
    const cols: Record<string, unknown> = {};
    for (const c of PART_COLUMNS[part]) cols[c] = local[c] ?? null;
    cols[HELD_LOCKED_KEY] = true;
    // the counter steps and the op insert commit together (a savepoint inside the page's transaction)
    this.db.transaction(() => {
      const epoch = stepTodoEpoch(this.db, this.ctx.projectRef, this.ctx.now);
      this.db
        .prepare(
          `INSERT INTO cloud_sync_todo_outbox
           (project_ref, owner_user_id, entity, local_id, part, transaction_id, value_json, base_rev, edit_seq, edited_at, clock_epoch, op_id, generation)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, lower(hex(randomblob(16))), 1)
         ON CONFLICT (project_ref, owner_user_id, entity, local_id, part) DO NOTHING`,
        )
        .run(
          this.ctx.projectRef,
          this.ctx.userId,
          entity,
          localId,
          part,
          tx,
          JSON.stringify(cols),
          rev,
          nextEditSeq(this.db, this.ctx.projectRef),
          this.at,
          epoch,
        );
    })();
    this.counts.held++;
  }

  private park(row: Row, code: string): void {
    const entity = str(row.entity) ?? "unknown";
    const cloudId = str(row.cloud_id) ?? "unknown";
    const seq = num(row.change_seq);
    this.db
      .prepare(
        `INSERT INTO cloud_sync_todo_parked (project_ref, owner_user_id, entity, cloud_id, change_seq, row_json, error_code, attempts, parked_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
         ON CONFLICT (project_ref, owner_user_id, entity, cloud_id) DO UPDATE SET
           change_seq = CASE WHEN excluded.change_seq >= coalesce(cloud_sync_todo_parked.change_seq, -1) THEN excluded.change_seq ELSE cloud_sync_todo_parked.change_seq END,
           row_json = CASE WHEN excluded.change_seq >= coalesce(cloud_sync_todo_parked.change_seq, -1) THEN excluded.row_json ELSE cloud_sync_todo_parked.row_json END,
           error_code = excluded.error_code, attempts = cloud_sync_todo_parked.attempts + 1`,
      )
      .run(
        this.ctx.projectRef,
        this.ctx.userId,
        entity,
        cloudId,
        seq,
        JSON.stringify(row),
        code.slice(0, 64),
        this.at,
      );
    this.counts.parked++;
  }

  private unpark(entity: string, cloudId: string, seq: number | null): void {
    const r = this.db
      .prepare(
        "DELETE FROM cloud_sync_todo_parked WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND cloud_id = ? AND coalesce(change_seq, -1) <= ?",
      )
      .run(
        this.ctx.projectRef,
        this.ctx.userId,
        entity,
        cloudId,
        seq ?? Number.MAX_SAFE_INTEGER,
      );
    this.counts.unparked += Number(
      (r as { changes?: number } | undefined)?.changes ?? 0,
    );
  }

  /**
   * BACKLOG-4263 PR-4c: a deal live online (removed_at null) that is not on this computer but is in this user's
   * archive, and whose removal by this computer the server confirmed, was restored elsewhere: restore it here, inside this page (the page holds the apply guard, so the
   * restore neither inserts nor deletes it). Refused, changing nothing, while Delete for good is owed or while this
   * computer's own removal of it is still to be sent. The deal's todo rows later in the pull then apply to it.
   */
  private restoreFromArchive(row: Row): boolean {
    const audit = this.ctx.auditRestore;
    const localId = str(row.local_id);
    if (!audit || !localId || row.removed_at !== null || !("removed_at" in row)) return false;
    // Only a deal whose removal by this computer the server confirmed: a live copy then means restored elsewhere.
    if (!archivedDealRemovedOnline(this.db, this.ctx.userId, localId)) return false;
    const r = restoreArchivedDeal(this.db, {
      userId: this.ctx.userId,
      transactionId: localId,
      now: this.ctx.now,
      audit,
      guardHeld: true,
      refuseWhileRemovalPending: true,
    });
    // BACKLOG-4273: the restored deal's checklists are back on this computer.
    if (r.ok) this.touched(localId);
    return r.ok;
  }

  // ------------------------------------------------------------ one row

  /** Applies one row inside a savepoint; a failure rolls back that row alone and parks it. */
  applyRow(row: Row, fromParked = false): void {
    const entity = str(row.entity);
    if (entity === "deal") {
      this.noteDealRow(row);
      if (this.restoreFromArchive(row)) {
        this.counts.applied++;
        return;
      }
      this.counts.skipped++;
      return;
    }
    if (entity === "event") {
      this.applyEvent(row);
      return;
    }
    if (entity !== "item" && entity !== "checklist") {
      this.counts.skipped++;
      return;
    }
    try {
      const outcome = this.applyTodo(entity, row);
      if (outcome === "park_parent") throw new ParkError("parent_not_here");
      if (outcome === "park_deal") throw new ParkError("deal_unknown");
      if (outcome === "park_locked") throw new ParkError("deal_locked");
      if (outcome === "park_conflict") throw new ParkError("local_id_conflict");
      this.unpark(entity, str(row.cloud_id) ?? "", num(row.change_seq));
    } catch (error) {
      const code =
        error instanceof ParkError
          ? error.code
          : ((error as { code?: string })?.code ?? "apply_failed");
      if (fromParked) {
        this.db
          .prepare(
            "UPDATE cloud_sync_todo_parked SET attempts = attempts + 1, error_code = ? WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND cloud_id = ?",
          )
          .run(
            String(code).slice(0, 64),
            this.ctx.projectRef,
            this.ctx.userId,
            entity,
            str(row.cloud_id) ?? "",
          );
      } else this.park(row, String(code));
    }
  }

  private applyEvent(row: Row): void {
    const seq = num(row.change_seq);
    if (seq === null) return;
    const dup = this.db
      .prepare(
        "SELECT 1 FROM cloud_sync_todo_notices WHERE project_ref = ? AND owner_user_id = ? AND kind = 'conflict' AND change_seq = ?",
      )
      .get(this.ctx.projectRef, this.ctx.userId, seq);
    if (dup) return;
    const about = str(row.about) ?? "item";
    const cid = str(row.cloud_id);
    const sh = cid ? this.shadowByCloud(about, cid) : null;
    const by = str(row.by) ?? "";
    const other = {
      about,
      cloud_id: cid,
      part: row.part ?? null,
      outcome: row.outcome ?? null,
      loser_value: row.loser_value ?? null,
      winner_value: row.winner_value ?? null,
      by,
      other_by: row.other_by ?? null,
      effective_at: row.effective_at ?? null,
    };
    this.db
      .prepare(
        `INSERT INTO cloud_sync_todo_notices (project_ref, owner_user_id, entity, local_id, part, kind, transaction_id, other_json, actor_kind, actor_label, change_seq, created_at, dismissed_at)
         VALUES (?, ?, ?, ?, ?, 'conflict', ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(
        this.ctx.projectRef,
        this.ctx.userId,
        about,
        sh?.local_id ?? cid ?? "",
        str(row.part),
        sh?.transaction_id ?? this.dealOf(str(row.cloud_deal_id)),
        JSON.stringify(other),
        by.split(":")[0] || null,
        str(row.label),
        seq,
        this.at,
        this.eventsSeen ? this.at : null,
      );
    this.counts.events++;
  }

  /** One todo row, in its own savepoint (a failure rolls back this row alone; the caller parks it). */
  private applyTodo(entity: "item" | "checklist", row: Row): Outcome {
    return this.db.transaction((): Outcome => {
      const cloudId = str(row.cloud_id);
      if (!cloudId) return "ok";
      const byCloud = this.shadowByCloud(entity, cloudId);
      const localId = byCloud?.local_id ?? str(row.local_id) ?? cloudId;
      const shadow = byCloud ?? this.shadowByLocal(entity, localId);
      const local =
        entity === "item"
          ? this.localItem(localId)
          : this.localChecklist(localId);
      let tx: string | null = local
        ? (str(local.tx) as string)
        : (this.dealOf(str(row.cloud_deal_id)) ??
          shadow?.transaction_id ??
          null);
      if (!tx) {
        // The deal is not known here at all: it may be uploaded later in a pass; parked and retried.
        if (!shadow) return "park_deal";
        tx = shadow.transaction_id;
      }
      if (!tx || !this.dealHere(tx)) {
        this.counts.skipped++;
        return "ok";
      }
      // SR2 PD: a pulled row whose local_id names a local row of ANOTHER deal, or whose local row is already bound to
      // another cloud id, is not this todo (a well-behaved server cannot emit it): parked, nothing written.
      if (!byCloud && local) {
        const rowDeal = this.dealOf(str(row.cloud_deal_id));
        if (
          (rowDeal && rowDeal !== tx) ||
          (shadow?.cloud_id && shadow.cloud_id !== cloudId)
        )
          return "park_conflict";
      }
      // SR2 S3 (plan §2.4): a locked deal takes no other side's change. A removal, a purge, an add and a restore of
      // a todo of a locked deal are parked with deal_locked and applied by the parked retry once the deal unlocks;
      // nothing is written meanwhile (no shadow move, so nothing echoes and nothing is lost), the cursor advances.
      const locked = dealLockedHere(this.db, tx);

      if (row.purged === true) {
        // A purge waits too: the server no longer holds the content, so the local row is its only copy while the
        // deal is locked; once unlocked the purge applies like any other.
        if (local && locked) return "park_locked";
        if (local) this.deleteLocal(tx, entity, localId);
        this.db
          .prepare(
            "DELETE FROM cloud_sync_todo_state WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND local_id = ?",
          )
          .run(this.ctx.projectRef, this.ctx.userId, entity, localId);
        this.db
          .prepare(
            "DELETE FROM cloud_sync_todo_trash WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND local_id = ?",
          )
          .run(this.ctx.projectRef, this.ctx.userId, entity, localId);
        if (entity === "checklist") {
          this.db
            .prepare(
              "DELETE FROM cloud_sync_todo_trash WHERE project_ref = ? AND owner_user_id = ? AND removed_with = ?",
            )
            .run(this.ctx.projectRef, this.ctx.userId, localId);
        }
        this.counts.applied++;
        return "ok";
      }

      const parts = pulledParts(row);
      const pending = this.pending(entity, localId);
      const createWaiting = pending.has("create");
      const skip = new Set<string>([...pending].filter((p) => p !== "create"));
      if (createWaiting) for (const p of STATE_PARTS) skip.add(p);
      const removedOnline = removedValue(parts.removed?.value);
      const shadowSaysRemoved =
        !!shadow && removedValue(parseJson(shadow.removed_json));
      const cloudDealId = str(row.cloud_deal_id);

      if (removedOnline) {
        if (local && locked && !pending.has("removed")) return "park_locked";
        this.writeShadow(
          entity,
          localId,
          tx,
          cloudId,
          cloudDealId,
          parts,
          skip,
        );
        if (local && !pending.has("removed")) this.deleteLocal(tx, entity, localId);
        this.counts.applied++;
        return "ok";
      }

      if (!local) {
        if (pending.has("removed")) {
          // Deleted here, the removal not sent yet: the server decides; the local row is not brought back.
          this.writeShadow(
            entity,
            localId,
            tx,
            cloudId,
            cloudDealId,
            parts,
            skip,
          );
          this.counts.applied++;
          return "ok";
        }
        if (shadow && !shadowSaysRemoved) {
          // Gone locally with its checklist or deal (no op of its own): only the shadow moves.
          this.writeShadow(
            entity,
            localId,
            tx,
            cloudId,
            cloudDealId,
            parts,
            skip,
          );
          this.counts.applied++;
          return "ok";
        }
        // Restored online (the shadow knew it removed), or new from another side (no shadow): create it here.
        if (locked) return "park_locked";
        const made =
          entity === "item"
            ? this.createItem(localId, row, parts, cloudId, tx)
            : this.createChecklist(localId, row, parts, cloudId, tx);
        if (made === "park_parent") return "park_parent";
        this.counts.applied++;
        return "ok";
      }

      // The local row exists: per part (sets on a locked deal are held, below).
      const names: readonly TodoPart[] =
        entity === "item" ? ITEM_PARTS : (["order"] as const);
      const writes: Array<{ part: TodoPart; value: JsonValue }> = [];
      let changed = false;
      for (const p of names) {
        const a = parts[p];
        if (!a || skip.has(p)) continue;
        const oldRev = shadow ? num(shadow[`${p}_rev`]) : null;
        const newer = oldRev === null || a.rev > oldRev;
        if (!this.full && !newer) continue;
        changed = changed || newer;
        if (samePart(p, partValue(p, local), a.value)) continue;
        // Only in the full pull a turn-on, the one-time step or an account reset owes: this computer's own value
        // stays (it may be an edit no outbox row holds any more); the scan after the pull sends it.
        if (this.full && !this.cloudWins && a.by === this.by) continue;
        if (locked && a.by !== this.by) {
          this.queueHeld(entity, localId, tx, p, local, a.rev);
          continue;
        }
        writes.push({ part: p, value: a.value });
      }
      this.writeShadow(entity, localId, tx, cloudId, cloudDealId, parts, skip);
      for (const w of writes) this.writeLocal(tx, entity, localId, w.part, w.value, pulledAuthor(parts[w.part]));
      if (entity === "item") this.markChanged(localId, writes.map((w) => ({ part: w.part, pulled: parts[w.part] })));
      if (changed || writes.length > 0) this.counts.applied++;
      else this.counts.unchanged++;
      return "ok";
    })();
  }

  /** BACKLOG-4273: a removal is a local write too (the deal and the deal-less signal both follow it). */
  private deleteLocal(tx: string, entity: string, localId: string): void {
    const table =
      entity === "item"
        ? "transaction_checklist_items"
        : "transaction_checklists";
    this.db.prepare(`DELETE FROM ${table} WHERE id = ?`).run(localId);
    this.counts.localWrites++;
    this.touched(tx);
  }

  private trash(entity: string, localId: string): Row | null {
    const r = this.db
      .prepare(
        "SELECT payload_json FROM cloud_sync_todo_trash WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND local_id = ?",
      )
      .get(this.ctx.projectRef, this.ctx.userId, entity, localId) as
      { payload_json: string | null } | undefined;
    return r ? (obj(parseJson(r.payload_json)) ?? {}) : null;
  }

  private dropTrash(entity: string, localId: string): void {
    this.db
      .prepare(
        "DELETE FROM cloud_sync_todo_trash WHERE project_ref = ? AND owner_user_id = ? AND entity = ? AND local_id = ?",
      )
      .run(this.ctx.projectRef, this.ctx.userId, entity, localId);
  }

  /** The local checklist an item's cloud checklist id maps to (its shadow), or null. */
  private localChecklistOf(cloudChecklistId: string | null): string | null {
    if (!cloudChecklistId) return null;
    const sh = this.shadowByCloud("checklist", cloudChecklistId);
    if (sh && this.localChecklist(sh.local_id)) return sh.local_id;
    return null;
  }

  private createItem(
    localId: string,
    row: Row,
    parts: Partial<Record<StatePart, PulledPart>>,
    cloudId: string,
    tx: string,
  ): "ok" | "park_parent" {
    const checklist = this.localChecklistOf(str(row.cloud_checklist_id));
    if (!checklist) return "park_parent";
    const trash = this.trash("item", localId);
    const old = obj(trash?.item) ?? {};
    this.insertItem(tx, localId, checklist, row, parts, old);
    this.restoreLinks(localId, trash);
    this.dropTrash("item", localId);
    this.writeShadow(
      "item",
      localId,
      tx,
      cloudId,
      str(row.cloud_deal_id),
      parts,
      new Set(),
    );
    // an item an AI app added: the marker says so (its title part carries the add's actor and time)
    // an item restored from this computer's trash was not added by anyone now: no marker (any earlier one is dropped)
    if (!trash) this.markChanged(localId, [{ part: "create", pulled: parts.title }]);
    else
      this.db
        .prepare("UPDATE cloud_sync_todo_state SET changed_json = NULL WHERE project_ref = ? AND owner_user_id = ? AND entity = 'item' AND local_id = ?")
        .run(this.ctx.projectRef, this.ctx.userId, localId);
    return "ok";
  }

  private insertItem(
    tx: string,
    localId: string,
    checklist: string,
    row: Row,
    parts: Partial<Record<StatePart, PulledPart>>,
    old: Row,
  ): void {
    const v = (p: TodoPart): Record<string, string | number | null> =>
      parts[p]
        ? partColumns(p, parts[p]!.value)
        : partColumns(p, partValue(p, old));
    const done = v("done");
    const note = v("note");
    // PR-11c: a part from the page carries its author; a part filled from the trash has none (NULL).
    const doneBy = authorColumns("done", done, pulledAuthor(parts.done));
    const noteBy = authorColumns("note", note, pulledAuthor(parts.note));
    this.db
      .prepare(
        `INSERT INTO transaction_checklist_items (id, checklist_id, title, description, is_required, expected_document_type, is_checked, checked_at, note, due_date, sort_order, created_at,
           done_by_kind, done_by_app, done_by_at, done_by_stamp, note_by_kind, note_by_app, note_by_at, note_by_digest)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, coalesce(?, CURRENT_TIMESTAMP), ?, ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(
        localId,
        checklist,
        v("title").title,
        str(row.description) ?? str(old.description),
        row.is_required === true || old.is_required === 1 ? 1 : 0,
        str(row.expected_document_type) ?? str(old.expected_document_type),
        done.is_checked,
        done.checked_at,
        note.note,
        v("due").due_date,
        v("order").sort_order ?? 0,
        str(old.created_at) ?? str(row.local_created_at) ?? null,
        doneBy.done_by_kind,
        doneBy.done_by_app,
        doneBy.done_by_at,
        doneBy.done_by_stamp,
        noteBy.note_by_kind,
        noteBy.note_by_app,
        noteBy.note_by_at,
        noteBy.note_by_digest,
      );
    this.counts.localWrites++;
    this.touched(tx);
  }

  /** Links and members from the trash, where the evidence they point to still exists (plan W35). */
  private restoreLinks(itemId: string, trash: Row | null): void {
    const links = Array.isArray(trash?.links)
      ? (trash!.links as unknown[])
      : [];
    // SR2 S2 (plan W35): a link comes back only with at least one member whose evidence still exists (the app never
    // holds an empty link: schema.sql's trg_checklist_link_members_drop_empty_link); the rest are counted.
    let dropped = 0;
    for (const l of links) {
      const link = obj(l);
      if (!link || typeof link.id !== "string") continue;
      try {
        this.db.transaction(() => {
          let members = 0;
          this.db
            .prepare(
              `INSERT OR IGNORE INTO transaction_checklist_links (id, item_id, kind, label, sort_order, created_at, include_outside_dates)
               VALUES (?, ?, ?, ?, ?, coalesce(?, CURRENT_TIMESTAMP), ?)`,
            )
            .run(
              link.id,
              itemId,
              link.kind as string,
              link.label as string,
              num(link.sort_order) ?? 0,
              str(link.created_at),
              num(link.include_outside_dates) ?? 0,
            );
          for (const m of Array.isArray(link.members)
            ? (link.members as unknown[])
            : []) {
            const mem = obj(m);
            if (!mem || typeof mem.id !== "string") continue;
            const exists =
              mem.kind === "attachment"
                ? this.db
                    .prepare("SELECT 1 FROM attachments WHERE id = ?")
                    .get(mem.attachment_id)
                : mem.kind === "email"
                  ? this.db
                      .prepare("SELECT 1 FROM emails WHERE id = ?")
                      .get(mem.email_id)
                  : mem.kind === "text"
                    ? this.db
                        .prepare("SELECT 1 FROM messages WHERE id = ?")
                        .get(mem.message_id)
                    : undefined;
            if (!exists) continue;
            members += this.changes(
              this.db
                .prepare(
                  "INSERT OR IGNORE INTO transaction_checklist_link_members (id, link_id, kind, attachment_id, email_id, message_id) VALUES (?, ?, ?, ?, ?, ?)",
                )
                .run(
                  mem.id,
                  link.id,
                  mem.kind as string,
                  str(mem.attachment_id),
                  str(mem.email_id),
                  str(mem.message_id),
                ),
            );
          }
          if (members === 0) throw new ParkError("link_without_evidence");
        })();
      } catch {
        dropped++; /* that link stays out; the item is restored */
      }
    }
    if (dropped > 0) {
      this.db
        .prepare(
          `INSERT INTO cloud_sync_todo_notices (project_ref, owner_user_id, entity, local_id, part, kind, other_json, actor_kind, created_at)
           VALUES (?, ?, 'item', ?, NULL, 'links_not_restored', ?, 'desktop', ?)`,
        )
        .run(
          this.ctx.projectRef,
          this.ctx.userId,
          itemId,
          JSON.stringify({ count: dropped }),
          this.at,
        );
    }
  }

  private changes(r: unknown): number {
    return Number((r as { changes?: number } | undefined)?.changes ?? 0);
  }

  private createChecklist(
    localId: string,
    row: Row,
    parts: Partial<Record<StatePart, PulledPart>>,
    cloudId: string,
    tx: string,
  ): "ok" | "park_parent" {
    const templateId = str(row.template_id) ?? "";
    // W27: a checklist of the same template already on this deal (UNIQUE (transaction_id, template_id)): the
    // pulled one maps to it when that one has no other online record.
    const same = this.db
      .prepare(
        "SELECT id FROM transaction_checklists WHERE transaction_id = ? AND template_id = ?",
      )
      .get(tx, templateId) as { id: string } | undefined;
    if (same) {
      const sh = this.shadowByLocal("checklist", same.id);
      if (sh?.cloud_id && sh.cloud_id !== cloudId) {
        this.counts.skipped++;
        return "ok";
      }
      this.writeShadow(
        "checklist",
        same.id,
        tx,
        cloudId,
        str(row.cloud_deal_id),
        parts,
        this.pending("checklist", same.id),
      );
      return "ok";
    }
    const trash = this.trash("checklist", localId);
    const old = obj(trash?.checklist) ?? {};
    const name =
      str(row.template_name) ??
      str(old.template_name) ??
      (templateId === MY_ITEMS_TEMPLATE_ID ? "My items" : null);
    if (!name) throw new ParkError("no_name");
    const order = parts.order
      ? partColumns("order", parts.order.value).sort_order
      : num(old.sort_order);
    this.db
      .prepare(
        "INSERT INTO transaction_checklists (id, transaction_id, template_id, template_name, sort_order, selected_at) VALUES (?, ?, ?, ?, ?, coalesce(?, CURRENT_TIMESTAMP))",
      )
      .run(localId, tx, templateId, name, order ?? 0, str(old.selected_at));
    this.counts.localWrites++;
    this.touched(tx);
    this.dropTrash("checklist", localId);
    this.writeShadow(
      "checklist",
      localId,
      tx,
      cloudId,
      str(row.cloud_deal_id),
      parts,
      new Set(),
    );
    // A restored checklist brings back the items removed with it (their own online rows keep their numbers,
    // so they are not in this pull): from their shadow (the cloud's last values) and the trash.
    const items = this.db
      .prepare(
        "SELECT local_id, payload_json FROM cloud_sync_todo_trash WHERE project_ref = ? AND owner_user_id = ? AND entity = 'item' AND removed_with = ?",
      )
      .all(this.ctx.projectRef, this.ctx.userId, localId) as Array<{
      local_id: string;
      payload_json: string | null;
    }>;
    for (const it of items) {
      const payload = obj(parseJson(it.payload_json)) ?? {};
      const sh = this.shadowByLocal("item", it.local_id);
      if (sh && removedValue(parseJson(sh.removed_json))) continue; // removed on its own online: stays removed
      const shParts: Partial<Record<StatePart, PulledPart>> = {};
      for (const p of ITEM_PARTS) {
        const v = sh ? parseJson(sh[`${p}_json`]) : undefined;
        if (sh && v !== undefined && num(sh[`${p}_rev`]) !== null)
          shParts[p] = {
            rev: num(sh[`${p}_rev`]) as number,
            value: v,
            by: null,
          };
      }
      try {
        this.db.transaction(() => {
          this.insertItem(
            tx,
            it.local_id,
            localId,
            {},
            shParts,
            obj(payload.item) ?? {},
          );
          this.restoreLinks(it.local_id, payload);
          this.dropTrash("item", it.local_id);
        })();
      } catch {
        /* that item stays in the trash */
      }
    }
    return "ok";
  }

  // ------------------------------------------------------------ parked rows, failed writes

  retryParked(): void {
    const rows = this.db
      .prepare(
        "SELECT row_json FROM cloud_sync_todo_parked WHERE project_ref = ? AND owner_user_id = ? ORDER BY coalesce(change_seq, 0)",
      )
      .all(this.ctx.projectRef, this.ctx.userId) as Array<{
      row_json: string | null;
    }>;
    for (const r of rows) {
      const row = obj(parseJson(r.row_json));
      if (row) this.applyRow(row, true);
    }
  }

  /**
   * A confirm whose local write-back failed (PR-4a: notice `local_write_failed`) left the shadow on the
   * server's value and the local row on the old one. Re-applied here from the shadow, before any scan (else
   * the scan would send the old value against the matching base and overwrite the winner).
   */
  reapplyFailedWrites(): void {
    const rows = this.db
      .prepare(
        "SELECT id, entity, local_id, part FROM cloud_sync_todo_notices WHERE project_ref = ? AND owner_user_id = ? AND kind = 'local_write_failed' AND dismissed_at IS NULL",
      )
      .all(this.ctx.projectRef, this.ctx.userId) as Array<{
      id: number;
      entity: string;
      local_id: string;
      part: string;
    }>;
    const dismiss = this.db.prepare(
      "UPDATE cloud_sync_todo_notices SET dismissed_at = ? WHERE id = ?",
    );
    for (const n of rows) {
      const part = n.part as TodoPart;
      if (!(ITEM_PARTS as readonly string[]).includes(part)) {
        dismiss.run(this.at, n.id);
        continue;
      }
      const pend = this.pending(n.entity, n.local_id);
      if (pend.has(part) || pend.has("create")) continue;
      const sh = this.shadowByLocal(n.entity, n.local_id);
      const local =
        n.entity === "item"
          ? this.localItem(n.local_id)
          : this.localChecklist(n.local_id);
      const v = sh ? parseJson(sh[`${part}_json`]) : undefined;
      if (!sh || !local || v === undefined) {
        dismiss.run(this.at, n.id);
        continue;
      }
      try {
        this.db.transaction(() => {
          if (!samePart(part, partValue(part, local), v))
            this.writeLocal(str(local.tx) as string, n.entity, n.local_id, part, v, null);
          dismiss.run(this.at, n.id);
        })();
        this.counts.reapplied++;
      } catch {
        /* stays; tried again after the next pull */
      }
    }
  }
}

type Outcome =
  "ok" | "park_parent" | "park_deal" | "park_locked" | "park_conflict";

class ParkError extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

/**
 * Applies one pull page (see the header), and stores (next_after, horizon) with it, in ONE transaction.
 * `limit` is the page size asked for: a page with fewer rows is the last page of this pull.
 */
export function applyTodoPage(
  db: SqlDb,
  ctx: PullCtx,
  page: PullPage,
  limit: number,
): PageCounts {
  return db.transaction(() => {
    const cur = getTodoCursor(db, ctx.projectRef, ctx.userId);
    const full = cur?.full_pull_owed === 1;
    // The full pull's kind (cloudSyncTodoDbService.writeCursorOwed / resetTodoCursorForFullPull): 'restore' and
    // 'resync' let the cloud's value win everywhere; NULL (turn-on, the one-time step, an account reset) keeps a
    // part this computer wrote last.
    // SR review 1, R6: a database file older than this computer's own online history (rolled back by a copy or
    // Time Machine, not seen as a restore). The FIRST page of a keep-local full pull (kind NULL) reports the
    // highest edit_seq this install stored online; when it is above the local counter's (read before the raise,
    // counter not marked rewound), this file has not seen its own later edits, so the pull becomes cloud-wins
    // ('behind'), stored with the cursor in this page's transaction so a crash between pages cannot flip it.
    // Old-engine rows carry no edit_seq (NULL max), a rebind has a new install id, and a file that is not behind
    // has counter >= that max: those stay keep-local.
    let kind = cur?.full_pull_kind ?? null;
    const installNow = currentInstallId(db, ctx.projectRef);
    if (
      full &&
      kind === null &&
      cur?.last_seq === 0 &&
      page.install_max_edit_seq !== null &&
      installNow
    ) {
      const k = db
        .prepare(
          "SELECT edit_seq, rewound_at FROM cloud_sync_todo_counter WHERE project_ref = ? AND install_id = ?",
        )
        .get(ctx.projectRef, installNow) as
        { edit_seq: number; rewound_at: string | null } | undefined;
      if (k && !k.rewound_at && k.edit_seq < page.install_max_edit_seq) {
        kind = "behind";
        db.prepare(
          "UPDATE cloud_sync_todo_cursor SET full_pull_kind = 'behind' WHERE project_ref = ? AND owner_user_id = ?",
        ).run(ctx.projectRef, ctx.userId);
      }
    }
    const cloudWins =
      full && (kind === "restore" || kind === "resync" || kind === "behind");
    db.prepare(
      "INSERT OR REPLACE INTO cloud_sync_applying (id, started_at) VALUES (1, ?)",
    ).run(ctx.now.toISOString());
    const p = new Page(db, ctx, full, cloudWins, full && (kind === null || kind === "behind"));
    for (const r of page.rows) if (str(r.entity) === "deal") p.noteDealRow(r);
    for (const r of page.rows) p.applyRow(r);
    p.retryParked();
    // R3: a restored backup rewinds the counter; it is raised from what the cloud holds for this install.
    const install = currentInstallId(db, ctx.projectRef);
    if (install && page.install_max_edit_seq !== null) {
      db.prepare(
        "UPDATE cloud_sync_todo_counter SET edit_seq = max(edit_seq, ?) WHERE project_ref = ? AND install_id = ?",
      ).run(page.install_max_edit_seq, ctx.projectRef, install);
    }
    db.prepare(
      "UPDATE cloud_sync_todo_cursor SET last_seq = ?, horizon = ?, updated_at = ? WHERE project_ref = ? AND owner_user_id = ?",
    ).run(
      page.next_after,
      page.horizon,
      ctx.now.toISOString(),
      ctx.projectRef,
      ctx.userId,
    );
    const counts = p.counts;
    counts.complete = page.rows.length < limit;
    if (counts.complete) {
      if (full) {
        db.prepare(
          "UPDATE cloud_sync_todo_cursor SET full_pull_owed = 0, full_pull_kind = NULL WHERE project_ref = ? AND owner_user_id = ?",
        ).run(ctx.projectRef, ctx.userId);
        counts.fullPullDone = true;
        // The counter stays marked rewound until every user's restore pull is done (it is per install).
        const owedRestore = db
          .prepare(
            "SELECT 1 FROM cloud_sync_todo_cursor WHERE project_ref = ? AND full_pull_owed = 1 AND full_pull_kind = 'restore' LIMIT 1",
          )
          .get(ctx.projectRef);
        if (!owedRestore)
          db.prepare(
            "UPDATE cloud_sync_todo_counter SET rewound_at = NULL WHERE project_ref = ?",
          ).run(ctx.projectRef);
      }
      p.reapplyFailedWrites();
      pruneTodoNotices(db, ctx.projectRef, ctx.userId, ctx.now);
    }
    db.exec("DELETE FROM cloud_sync_applying");
    // The scan after a full pull (plan §2.2, §3.4; PR-4a review C order), in this same transaction, after the
    // guard is gone (the scan writes its ops itself; the guard only matters to the capture triggers).
    if (counts.fullPullDone)
      counts.scanned = scanTodos(db, ctx.projectRef, ctx.userId, ctx.now);
    // BACKLOG-4273: a copy, taken after the last local write of this page (the re-applied failed writes above
    // included) and handed out with the counts when this transaction returns, after its commit.
    counts.deals = [...p.deals];
    return counts;
  })();
}

/**
 * resync_required / horizon_required / a stored last_seq without its horizon: nothing of that answer is applied;
 * the cursor owes a full pull from 0 with no horizon. Its kind: 'resync' (the cloud's value wins: every unsent
 * local edit is still in the outbox and is judged by the server, so nothing local is lost, and a profile rolled
 * back on this computer cannot push its older values over newer online ones). A full pull already owed keeps its
 * kind: a restore pull stays a restore pull, and the pull a turn-on owes stays one (its outbox was cleared, so
 * this computer's own values must not be overwritten).
 */
export function resetTodoCursorForFullPull(
  db: SqlDb,
  projectRef: string,
  userId: string,
  now: Date,
): void {
  db.prepare(
    "UPDATE cloud_sync_todo_cursor SET last_seq = 0, horizon = NULL, full_pull_kind = CASE WHEN full_pull_owed = 1 THEN full_pull_kind ELSE 'resync' END, full_pull_owed = 1, updated_at = ? WHERE project_ref = ? AND owner_user_id = ?",
  ).run(now.toISOString(), projectRef, userId);
}

/** Days a dismissed notice is kept, and days any notice is kept (PR-6: notices were never pruned). */
export const NOTICE_KEEP_DISMISSED_DAYS = 30;
export const NOTICE_KEEP_DAYS = 90;

/**
 * PR-6: drops this user's dismissed notices older than 30 days and every notice older than 90 days, by
 * `created_at` (ISO text, this computer's clock). Runs at the end of a pull, in its transaction.
 */
export function pruneTodoNotices(db: SqlDb, projectRef: string, userId: string, now: Date): number {
  const day = 86_400_000;
  const dismissedBefore = new Date(now.getTime() - NOTICE_KEEP_DISMISSED_DAYS * day).toISOString();
  const anyBefore = new Date(now.getTime() - NOTICE_KEEP_DAYS * day).toISOString();
  const r = db
    .prepare(
      `DELETE FROM cloud_sync_todo_notices WHERE project_ref = ? AND owner_user_id = ?
         AND ((dismissed_at IS NOT NULL AND created_at < ?) OR created_at < ?)`,
    )
    .run(projectRef, userId, dismissedBefore, anyBefore) as { changes?: number };
  return typeof r.changes === "number" ? r.changes : 0;
}
