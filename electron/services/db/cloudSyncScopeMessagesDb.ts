/**
 * Keepr Cloud "all" upload level: the local reads and writes — BACKLOG-4271 step 3, piece S3-D-1.
 *
 * Reads an owner's texts and e-mails for the "all" level (no deal needed), drains the marks the S3-C triggers wrote,
 * and keeps the local records (`cloud_sync_scope_state`) of what the server accepted. Nothing here calls a server:
 * the pass step that uses it is S3-D-2's (no caller yet). Rules that depend on the server come from
 * cloudSync/scopeContract.ts; the decisions from cloudSync/scopeMessages.ts.
 *
 * ACID: every write function is ONE synchronous transaction (no await inside). A record changes only from an accepted
 * answer; a mark is deleted only when its generation is unchanged since it was read (a change during the upload keeps
 * it). Transitions and the reconcile compare-and-set on `cloud_sync_settings.enabled = 1` (a turn-off meanwhile wins).
 *
 * Nothing here logs.
 */
import type { SqlDb } from "./cloudSyncSqlDb";
import { isText, wireIdOf, type SelectedMessage, type SelectedRow } from "./cloudSyncMessagesDb";
import { SCOPE_GENERATION_ID, SCOPE_RECONCILE_ID } from "./cloudSyncScopeSql";
import { SELECT_SWITCH_VALUE_SQL, UPSERT_SWITCH_VALUE_SQL, DELETE_SWITCH_MARKER_SQL } from "./cloudSyncSql";
import { DAY_MS, scopeWindowStartMs } from "../cloudSync/scopeContract";
import {
  SCOPE_HASH_VERSION,
  projectScopeRow,
  scopeKey,
  scopeVerdict,
  type LocalScopeFact,
  type ScopeReconcileMarker,
  type ScopeRecord,
  type ScopeRow,
  type ScopeWindow,
} from "../cloudSync/scopeMessages";

/** The SQL pre-filter starts this much before the window, so it is a superset of the projection's own check. */
export const SCOPE_PREFILTER_SLACK_MS = 2 * DAY_MS;
/** A strict `toISOString()` shape; anything else passes the pre-filter and is judged by the projection. */
const ISO_GLOB = "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*Z'";

function timePrefilter(alias: string): string {
  return `(${alias}.sent_at >= ? OR ${alias}.received_at >= ?
      OR (${alias}.sent_at IS NOT NULL AND ${alias}.sent_at NOT GLOB ${ISO_GLOB})
      OR (${alias}.received_at IS NOT NULL AND ${alias}.received_at NOT GLOB ${ISO_GLOB}))`;
}

/** A `messages` row in the deal reader's row shape (no link facts). */
const MESSAGE_COLUMNS = `m.id AS id, m.id AS message_row_id, NULL AS email_row_id, '' AS communication_id, m.user_id AS user_id,
  '' AS transaction_id, NULL AS link_source, NULL AS link_confidence, NULL AS match_reason, NULL AS linked_at,
  m.channel AS channel, m.body_text AS body_text, NULL AS email_body_html, m.subject AS subject,
  m.sent_at AS sent_at, m.received_at AS received_at, m.thread_id AS thread_id, m.direction AS direction,
  m.participants AS participants, NULL AS sender, NULL AS recipients, NULL AS cc, m.external_id AS external_id,
  m.associated_message_type AS associated_message_type, m.associated_message_guid AS associated_message_guid,
  0 AS hidden_from_export`;

/** An `emails` row in the deal reader's row shape (body_text = body_plain, as COALESCE(m.body_text, e.body_plain)). */
const EMAIL_COLUMNS = `e.id AS id, NULL AS message_row_id, e.id AS email_row_id, '' AS communication_id, e.user_id AS user_id,
  '' AS transaction_id, NULL AS link_source, NULL AS link_confidence, NULL AS match_reason, NULL AS linked_at,
  'email' AS channel, e.body_plain AS body_text, e.body_html AS email_body_html, e.subject AS subject,
  e.sent_at AS sent_at, e.received_at AS received_at, e.thread_id AS thread_id, e.direction AS direction,
  NULL AS participants, e.sender AS sender, e.recipients AS recipients, e.cc AS cc, NULL AS external_id,
  NULL AS associated_message_type, NULL AS associated_message_guid, 0 AS hidden_from_export`;

/** The two parameters of timePrefilter (the GLOB arms take none). */
function sinceArgs(since: string): string[] {
  return [since, since];
}

/** The owner's own texts and e-mails that may be inside the window (a superset; the projection decides). Params: owner, since ×2. */
export const SELECT_SCOPE_MESSAGES_SQL = `SELECT ${MESSAGE_COLUMNS} FROM messages m
 WHERE m.user_id = ? AND m.duplicate_of IS NULL AND ${timePrefilter("m")}`;
export const SELECT_SCOPE_EMAILS_SQL = `SELECT ${EMAIL_COLUMNS} FROM emails e
 WHERE e.user_id = ? AND ${timePrefilter("e")}`;

/** The deal reader's classification, for one owner's row with no deal. */
export function toSelected(row: SelectedRow): SelectedMessage | null {
  const wireId = wireIdOf(row);
  if (!wireId) return null;
  const channelKind = isText(row) ? "text" : "email";
  return { key: `|${channelKind}|${wireId}`, channelKind, wireId, hidden: false, row };
}

function prefilterSince(w: ScopeWindow): string {
  const start = Math.min(scopeWindowStartMs(w.nowMs, w.textDays), scopeWindowStartMs(w.nowMs, w.emailDays));
  return new Date(start - SCOPE_PREFILTER_SLACK_MS).toISOString();
}

/** Every selected own row in the window (projected), newest first; the verdict uses the contract's window and skew. */
export function selectScopeRows(db: SqlDb, owner: string, w: ScopeWindow): ScopeRow[] {
  const since = prefilterSince(w);
  const raw = [
    ...(db.prepare(SELECT_SCOPE_MESSAGES_SQL).all(owner, ...sinceArgs(since)) as SelectedRow[]),
    ...(db.prepare(SELECT_SCOPE_EMAILS_SQL).all(owner, ...sinceArgs(since)) as SelectedRow[]),
  ];
  const out: ScopeRow[] = [];
  const seen = new Set<string>();
  for (const r of raw) {
    const m = toSelected(r);
    if (!m) continue;
    const p = projectScopeRow(m);
    if (scopeVerdict(p, w) !== "selected" || seen.has(p.key)) continue;
    seen.add(p.key);
    out.push(p);
  }
  return out.sort((a, b) => (b.msgAtMs as number) - (a.msgAtMs as number));
}

// ---------------------------------------------------------------- the "level all" marker and transitions (R1 §3.2)

export function scopeSeen(db: SqlDb, projectRef: string, owner: string): boolean {
  return !!db.prepare("SELECT 1 AS x FROM cloud_sync_scope_seen WHERE project_ref = ? AND owner_user_id = ?").get(projectRef, owner);
}

const MARK_SQL = `INSERT INTO cloud_sync_scope_dirty (owner_user_id, source_table, local_row_id, generation, marked_at)
  VALUES (?, ?, ?, 1, ?)
  ON CONFLICT (owner_user_id, source_table, local_row_id) DO UPDATE SET generation = generation + 1, marked_at = excluded.marked_at`;

function enabled(db: SqlDb, projectRef: string, owner: string): boolean {
  const r = db.prepare("SELECT enabled FROM cloud_sync_settings WHERE project_ref = ? AND user_id = ?").get(projectRef, owner) as
    | { enabled: number }
    | undefined;
  return !!r && r.enabled === 1;
}

/**
 * To "all" (state 'all', no marker), one transaction: the marker; a mark on every own row the pre-filter passes; every
 * live record's hash forgotten (copies written before the raise are restamped by the re-send). The generation row is
 * NOT written here (the gap step's, so a lower-then-raise seen in one pass still reconciles). Returns rows marked, or
 * -1 when Keepr Cloud is off for the owner here.
 */
export function applyScopeToAll(db: SqlDb, projectRef: string, owner: string, w: ScopeWindow, now: Date): number {
  return db.transaction(() => {
    if (!enabled(db, projectRef, owner)) return -1;
    if (scopeSeen(db, projectRef, owner)) return 0;
    const iso = now.toISOString();
    db.prepare("INSERT INTO cloud_sync_scope_seen (project_ref, owner_user_id, seen_at) VALUES (?, ?, ?)").run(projectRef, owner, iso);
    const since = prefilterSince(w);
    const a = db
      .prepare(
        `INSERT INTO cloud_sync_scope_dirty (owner_user_id, source_table, local_row_id, generation, marked_at)
         SELECT m.user_id, 'messages', m.id, 1, ? FROM messages m
          WHERE m.user_id = ? AND m.duplicate_of IS NULL AND ${timePrefilter("m")}
         ON CONFLICT (owner_user_id, source_table, local_row_id) DO UPDATE SET generation = generation + 1, marked_at = excluded.marked_at`,
      )
      .run(iso, owner, ...sinceArgs(since)) as { changes: number };
    const b = db
      .prepare(
        `INSERT INTO cloud_sync_scope_dirty (owner_user_id, source_table, local_row_id, generation, marked_at)
         SELECT e.user_id, 'emails', e.id, 1, ? FROM emails e
          WHERE e.user_id = ? AND ${timePrefilter("e")}
         ON CONFLICT (owner_user_id, source_table, local_row_id) DO UPDATE SET generation = generation + 1, marked_at = excluded.marked_at`,
      )
      .run(iso, owner, ...sinceArgs(since)) as { changes: number };
    db.prepare("UPDATE cloud_sync_scope_state SET content_hash = NULL WHERE project_ref = ? AND owner_user_id = ? AND removed = 0").run(projectRef, owner);
    return a.changes + b.changes;
  })();
}

/**
 * To "deal" (state exactly 'deal', marker present), one transaction: the marker goes (the triggers stop marking) and
 * this owner's marks go. Records stay live until a tombstone answer removes them.
 */
export function applyScopeToDeal(db: SqlDb, projectRef: string, owner: string): boolean {
  return db.transaction(() => {
    if (!scopeSeen(db, projectRef, owner)) return false;
    db.prepare("DELETE FROM cloud_sync_scope_seen WHERE project_ref = ? AND owner_user_id = ?").run(projectRef, owner);
    db.prepare("DELETE FROM cloud_sync_scope_dirty WHERE owner_user_id = ?").run(owner);
    return true;
  })();
}

// ---------------------------------------------------------------- marks (R1 §2.5) and their resolution (SF-2)

export interface ScopeMark {
  sourceTable: "messages" | "emails";
  localRowId: string;
  generation: number;
}

export function readScopeMarks(db: SqlDb, owner: string, limit: number): ScopeMark[] {
  return (
    db
      .prepare(
        "SELECT source_table, local_row_id, generation FROM cloud_sync_scope_dirty WHERE owner_user_id = ? ORDER BY marked_at DESC, source_table, local_row_id LIMIT ?",
      )
      .all(owner, limit) as Array<{ source_table: "messages" | "emails"; local_row_id: string; generation: number }>
  ).map((r) => ({ sourceTable: r.source_table, localRowId: r.local_row_id, generation: r.generation }));
}

export function countScopeMarks(db: SqlDb, owner: string): number {
  return (db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_scope_dirty WHERE owner_user_id = ?").get(owner) as { n: number }).n;
}

const CHUNK = 500;

function byIds(db: SqlDb, sql: (ph: string) => string, owner: string, ids: string[]): SelectedRow[] {
  const out: SelectedRow[] = [];
  for (let i = 0; i < ids.length; i += CHUNK) {
    const part = ids.slice(i, i + CHUNK);
    out.push(...(db.prepare(sql(part.map(() => "?").join(", "))).all(owner, ...part) as SelectedRow[]));
  }
  return out;
}

export interface ResolvedMarks {
  /** Marked rows that exist for the owner, projected (any verdict). */
  rows: Array<{ mark: ScopeMark; row: ScopeRow | null }>;
  /** Marks whose row is gone or no longer this owner's (the record-vs-row sweep resolves their records). */
  gone: ScopeMark[];
}

/** Marks → their source rows by primary key (one statement per 500 ids). */
export function resolveScopeMarks(db: SqlDb, owner: string, marks: ScopeMark[]): ResolvedMarks {
  const msgIds = marks.filter((m) => m.sourceTable === "messages").map((m) => m.localRowId);
  const emailIds = marks.filter((m) => m.sourceTable === "emails").map((m) => m.localRowId);
  const found = new Map<string, SelectedRow>();
  for (const r of byIds(db, (ph) => `SELECT ${MESSAGE_COLUMNS} FROM messages m WHERE m.user_id = ? AND m.duplicate_of IS NULL AND m.id IN (${ph})`, owner, msgIds)) {
    found.set(`messages|${r.message_row_id}`, r);
  }
  for (const r of byIds(db, (ph) => `SELECT ${EMAIL_COLUMNS} FROM emails e WHERE e.user_id = ? AND e.id IN (${ph})`, owner, emailIds)) {
    found.set(`emails|${r.email_row_id}`, r);
  }
  const out: ResolvedMarks = { rows: [], gone: [] };
  for (const mark of marks) {
    const r = found.get(`${mark.sourceTable}|${mark.localRowId}`);
    if (!r) {
      out.gone.push(mark);
      continue;
    }
    const m = toSelected(r);
    out.rows.push({ mark, row: m ? projectScopeRow(m) : null });
  }
  return out;
}

// ---------------------------------------------------------------- records

interface RecordRow {
  channel_kind: "text" | "email";
  wire_id: string;
  local_row_id: string;
  cloud_id: string | null;
  content_hash: string | null;
  msg_at: string;
  removed: number;
}

function toRecord(r: RecordRow): ScopeRecord {
  return {
    channelKind: r.channel_kind,
    wireId: r.wire_id,
    localRowId: r.local_row_id,
    cloudId: r.cloud_id,
    contentHash: r.content_hash,
    msgAt: r.msg_at,
    removed: r.removed !== 0,
  };
}

const RECORD_COLS = "channel_kind, wire_id, local_row_id, cloud_id, content_hash, msg_at, removed";

export function scopeRecordsOf(db: SqlDb, projectRef: string, owner: string): ScopeRecord[] {
  return (db.prepare(`SELECT ${RECORD_COLS} FROM cloud_sync_scope_state WHERE project_ref = ? AND owner_user_id = ?`).all(projectRef, owner) as RecordRow[]).map(
    toRecord,
  );
}

/** Records of these keys (primary-key lookups). */
export function scopeRecordsByKey(db: SqlDb, projectRef: string, owner: string, keys: Array<{ channelKind: string; wireId: string }>): Map<string, ScopeRecord> {
  const out = new Map<string, ScopeRecord>();
  const stmt = db.prepare(`SELECT ${RECORD_COLS} FROM cloud_sync_scope_state WHERE project_ref = ? AND owner_user_id = ? AND channel_kind = ? AND wire_id = ?`);
  for (const k of keys) {
    const r = stmt.get(projectRef, owner, k.channelKind, k.wireId) as RecordRow | undefined;
    if (r) out.set(scopeKey(r.channel_kind, r.wire_id), toRecord(r));
  }
  return out;
}

/** Live records past the window (the index `idx_cloud_sync_scope_state_age` gives the superset; the contract decides). */
export function scopeAgeCandidates(db: SqlDb, projectRef: string, owner: string, w: ScopeWindow): ScopeRecord[] {
  const latest = new Date(Math.max(scopeWindowStartMs(w.nowMs, w.textDays), scopeWindowStartMs(w.nowMs, w.emailDays)) + 1000).toISOString();
  return (
    db
      .prepare(`SELECT ${RECORD_COLS} FROM cloud_sync_scope_state WHERE project_ref = ? AND owner_user_id = ? AND removed = 0 AND msg_at < ?`)
      .all(projectRef, owner, latest) as RecordRow[]
  ).map(toRecord);
}

/**
 * The record-vs-row sweep (R1 §2.9, SF-2): live records whose local row is gone or is no longer this owner's (a
 * delete with the triggers missing, a user-id change). One statement; primary-key lookups into messages and emails.
 */
export const SCOPE_RECORD_VS_ROW_SQL = `SELECT ${RECORD_COLS} FROM cloud_sync_scope_state s
 WHERE s.project_ref = ? AND s.owner_user_id = ? AND s.removed = 0
   AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.id = s.local_row_id AND m.user_id = s.owner_user_id AND m.duplicate_of IS NULL)
   AND NOT EXISTS (SELECT 1 FROM emails e WHERE e.id = s.local_row_id AND e.user_id = s.owner_user_id)`;

export function scopeRecordsWithoutRow(db: SqlDb, projectRef: string, owner: string): ScopeRecord[] {
  return (db.prepare(SCOPE_RECORD_VS_ROW_SQL).all(projectRef, owner) as RecordRow[]).map(toRecord);
}

/**
 * Re-resolve a record whose row is gone by its wire id (SF-2 of the plan: a force re-import inserts the same text with
 * a NEW row id and the same external_id). E-mails: the wire id IS emails.id (a Re-cache's new id never resolves, by
 * design: rev 2 §4). Returns the row now holding the wire id, or null.
 */
export function reresolveByWireId(db: SqlDb, owner: string, rec: ScopeRecord): { sourceTable: "messages" | "emails"; localRowId: string } | null {
  const candidates = [
    ...(db.prepare(`SELECT ${MESSAGE_COLUMNS} FROM messages m WHERE m.user_id = ? AND m.duplicate_of IS NULL AND (m.external_id = ? OR m.id = ?)`).all(
      owner,
      rec.wireId,
      rec.wireId,
    ) as SelectedRow[]),
    ...(db.prepare(`SELECT ${EMAIL_COLUMNS} FROM emails e WHERE e.user_id = ? AND e.id = ?`).all(owner, rec.wireId) as SelectedRow[]),
  ];
  for (const r of candidates) {
    const m = toSelected(r);
    if (m && m.channelKind === rec.channelKind && m.wireId === rec.wireId) {
      return m.row.message_row_id !== null ? { sourceTable: "messages", localRowId: m.row.message_row_id } : { sourceTable: "emails", localRowId: m.row.email_row_id as string };
    }
  }
  return null;
}

/** The local facts the reconcile needs, for every wire key this owner can send now. */
export function scopeLocalFacts(rows: ScopeRow[], w: ScopeWindow): Map<string, LocalScopeFact> {
  const out = new Map<string, LocalScopeFact>();
  for (const r of rows) {
    const selected = scopeVerdict(r, w) === "selected";
    out.set(r.key, { sourceTable: r.sourceTable, localRowId: r.localRowId, selected, msgAt: r.msgAtMs === null ? null : new Date(r.msgAtMs).toISOString() });
  }
  return out;
}

// ---------------------------------------------------------------- answers → records (R1 §3.2)

const CLEAR_MARK_IF_GENERATION_SQL = `DELETE FROM cloud_sync_scope_dirty
 WHERE owner_user_id = ? AND source_table = ? AND local_row_id = ? AND generation = ?`;

const UPSERT_RECORD_SQL = `INSERT INTO cloud_sync_scope_state
  (project_ref, owner_user_id, channel_kind, wire_id, local_row_id, cloud_id, content_hash, hash_version, msg_at, removed, last_status, last_error_code, updated_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'saved', NULL, ?)
ON CONFLICT (project_ref, owner_user_id, channel_kind, wire_id) DO UPDATE SET
  local_row_id = excluded.local_row_id, cloud_id = excluded.cloud_id, content_hash = excluded.content_hash,
  hash_version = excluded.hash_version, msg_at = excluded.msg_at, removed = 0, last_status = 'saved', last_error_code = NULL,
  updated_at = excluded.updated_at`;

export interface ScopeAnswerWrites {
  /** Rows the server accepted (applied or unchanged), each with the generation its mark had when read. */
  accepted: Array<{ row: ScopeRow; cloudId: string; markGeneration: number | null }>;
  /** Rows refused for good (final / until_change): the mark goes, the record is untouched but for its last code. */
  dropMark: Array<{ row: ScopeRow; reason: string; markGeneration: number | null }>;
}

/** One upsert answer, one transaction. Returns false (nothing written) when Keepr Cloud is off here for the owner. */
export function applyScopeUpsertAnswer(db: SqlDb, projectRef: string, owner: string, w: ScopeAnswerWrites, now: Date): boolean {
  return db.transaction(() => {
    if (!enabled(db, projectRef, owner)) return false;
    const iso = now.toISOString();
    const up = db.prepare(UPSERT_RECORD_SQL);
    const clr = db.prepare(CLEAR_MARK_IF_GENERATION_SQL);
    for (const a of w.accepted) {
      if (a.row.msgAtMs === null) continue;
      up.run(projectRef, owner, a.row.channelKind, a.row.wireId, a.row.localRowId, a.cloudId, a.row.hash, SCOPE_HASH_VERSION, new Date(a.row.msgAtMs).toISOString(), iso);
      if (a.markGeneration !== null) clr.run(owner, a.row.sourceTable, a.row.localRowId, a.markGeneration);
    }
    const code = db.prepare(
      "UPDATE cloud_sync_scope_state SET last_error_code = ? WHERE project_ref = ? AND owner_user_id = ? AND channel_kind = ? AND wire_id = ?",
    );
    for (const d of w.dropMark) {
      code.run(/^[a-z_]{1,40}$/.test(d.reason) ? d.reason : "unknown", projectRef, owner, d.row.channelKind, d.row.wireId);
      if (d.markGeneration !== null) clr.run(owner, d.row.sourceTable, d.row.localRowId, d.markGeneration);
    }
    return true;
  })();
}

/**
 * One tombstone answer, one transaction: each record whose cloud id was answered done is recorded removed (and the
 * mark of its row cleared at the generation read); others are unchanged.
 */
export function applyScopeTombstoneAnswer(
  db: SqlDb,
  projectRef: string,
  owner: string,
  done: Array<{ cloudId: string; mark: ScopeMark | null }>,
  now: Date,
): number {
  return db.transaction(() => {
    const iso = now.toISOString();
    const rm = db.prepare(
      "UPDATE cloud_sync_scope_state SET removed = 1, last_status = 'removed', content_hash = NULL, updated_at = ? WHERE project_ref = ? AND owner_user_id = ? AND cloud_id = ? AND removed = 0",
    );
    const clr = db.prepare(CLEAR_MARK_IF_GENERATION_SQL);
    let n = 0;
    for (const d of done) {
      n += (rm.run(iso, projectRef, owner, d.cloudId) as { changes: number }).changes;
      if (d.mark) clr.run(owner, d.mark.sourceTable, d.mark.localRowId, d.mark.generation);
    }
    return n;
  })();
}

/** Marks with nothing to do (unchanged hash, a gone row with no record, a NULL date): deleted at their generation. */
export function clearScopeMarks(db: SqlDb, owner: string, marks: ScopeMark[]): void {
  db.transaction(() => {
    const clr = db.prepare(CLEAR_MARK_IF_GENERATION_SQL);
    for (const m of marks) clr.run(owner, m.sourceTable, m.localRowId, m.generation);
  })();
}

/** A re-resolved record follows its row (force re-import), and the new row is marked, in one transaction. */
export function repointScopeRecord(db: SqlDb, projectRef: string, owner: string, rec: ScopeRecord, to: { sourceTable: "messages" | "emails"; localRowId: string }, now: Date): void {
  db.transaction(() => {
    db.prepare("UPDATE cloud_sync_scope_state SET local_row_id = ? WHERE project_ref = ? AND owner_user_id = ? AND channel_kind = ? AND wire_id = ?").run(
      to.localRowId,
      projectRef,
      owner,
      rec.channelKind,
      rec.wireId,
    );
    db.prepare(MARK_SQL).run(owner, to.sourceTable, to.localRowId, now.toISOString());
  })();
}

// ---------------------------------------------------------------- the generation row and the reconcile marker

export function readScopeGeneration(db: SqlDb, projectRef: string, owner: string): number | null {
  const r = db.prepare(SELECT_SWITCH_VALUE_SQL).get(projectRef, owner, SCOPE_GENERATION_ID) as { cloud_version: unknown } | undefined;
  return r && typeof r.cloud_version === "number" && Number.isInteger(r.cloud_version) && r.cloud_version >= 0 ? r.cloud_version : null;
}

export function readScopeReconcileMarker(db: SqlDb, projectRef: string, owner: string): ScopeReconcileMarker | null {
  const r = db.prepare(SELECT_SWITCH_VALUE_SQL).get(projectRef, owner, SCOPE_RECONCILE_ID) as
    | { last_status: unknown; cloud_version: unknown; updated_at: unknown }
    | undefined;
  if (!r) return null;
  if (r.last_status !== "ok" && r.last_status !== "failed" && r.last_status !== "due_more" && r.last_status !== "held") return null;
  if (typeof r.updated_at !== "string" || !Number.isFinite(Date.parse(r.updated_at))) return null;
  const failures = typeof r.cloud_version === "number" && Number.isInteger(r.cloud_version) && r.cloud_version >= 0 ? r.cloud_version : 0;
  return { status: r.last_status, failures, at: r.updated_at };
}

function sameMarker(a: ScopeReconcileMarker | null, b: ScopeReconcileMarker | null): boolean {
  if (a === null || b === null) return a === b;
  return a.status === b.status && a.failures === b.failures && a.at === b.at;
}

export interface ScopeReconcileWrites {
  adopt: Array<{ channelKind: "text" | "email"; wireId: string; localRowId: string; cloudId: string; msgAt: string }>;
  forgetHash: string[];
  mark: Array<{ sourceTable: "messages" | "emails"; localRowId: string }>;
  removedLocally: string[];
  /** The generation the run acted on (written in the same transaction), or null to leave the row as it is. */
  generation: number | null;
  marker: ScopeReconcileMarker["status"];
}

/**
 * The reconcile's local writes, ONE transaction, after a compare-and-set: Keepr Cloud still on for the owner, the
 * generation row and the reconcile marker still what the step read before listing. Otherwise nothing is written.
 */
export function applyScopeReconcile(
  db: SqlDb,
  projectRef: string,
  owner: string,
  readBefore: { generation: number | null; marker: ScopeReconcileMarker | null },
  w: ScopeReconcileWrites,
  now: Date,
): boolean {
  return db.transaction(() => {
    if (!enabled(db, projectRef, owner)) return false;
    if (readScopeGeneration(db, projectRef, owner) !== readBefore.generation) return false;
    if (!sameMarker(readScopeReconcileMarker(db, projectRef, owner), readBefore.marker)) return false;
    const iso = now.toISOString();
    const adopt = db.prepare(
      `INSERT INTO cloud_sync_scope_state
        (project_ref, owner_user_id, channel_kind, wire_id, local_row_id, cloud_id, content_hash, hash_version, msg_at, removed, last_status, last_error_code, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, 0, 'saved', NULL, ?)
       ON CONFLICT (project_ref, owner_user_id, channel_kind, wire_id) DO NOTHING`,
    );
    for (const a of w.adopt) adopt.run(projectRef, owner, a.channelKind, a.wireId, a.localRowId, a.cloudId, a.msgAt, iso);
    const keyParts = (k: string) => {
      const i = k.indexOf("|");
      return [k.slice(0, i), k.slice(i + 1)];
    };
    const forget = db.prepare("UPDATE cloud_sync_scope_state SET content_hash = NULL WHERE project_ref = ? AND owner_user_id = ? AND channel_kind = ? AND wire_id = ?");
    for (const k of w.forgetHash) forget.run(projectRef, owner, ...keyParts(k));
    const gone = db.prepare(
      "UPDATE cloud_sync_scope_state SET removed = 1, last_status = 'removed', content_hash = NULL, updated_at = ? WHERE project_ref = ? AND owner_user_id = ? AND channel_kind = ? AND wire_id = ?",
    );
    for (const k of w.removedLocally) gone.run(iso, projectRef, owner, ...keyParts(k));
    const mark = db.prepare(MARK_SQL);
    for (const m of w.mark) mark.run(owner, m.sourceTable, m.localRowId, iso);
    if (w.generation !== null) db.prepare(UPSERT_SWITCH_VALUE_SQL).run(projectRef, owner, SCOPE_GENERATION_ID, null, w.generation, iso);
    db.prepare(UPSERT_SWITCH_VALUE_SQL).run(projectRef, owner, SCOPE_RECONCILE_ID, w.marker, 0, iso);
    return true;
  })();
}

/** A failed listing: counted on the marker so the next try waits for the back-off. */
export function recordScopeReconcileFailure(db: SqlDb, projectRef: string, owner: string, readBefore: ScopeReconcileMarker | null, now: Date): void {
  db.transaction(() => {
    if (!sameMarker(readScopeReconcileMarker(db, projectRef, owner), readBefore)) return;
    const failures = readBefore?.status === "failed" ? readBefore.failures + 1 : 1;
    db.prepare(UPSERT_SWITCH_VALUE_SQL).run(projectRef, owner, SCOPE_RECONCILE_ID, "failed", failures, now.toISOString());
  })();
}

export function deleteScopeReconcileMarker(db: SqlDb, projectRef: string, owner: string): void {
  db.prepare(DELETE_SWITCH_MARKER_SQL).run(projectRef, owner, SCOPE_RECONCILE_ID);
}
