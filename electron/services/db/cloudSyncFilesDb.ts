/**
 * Keepr Cloud: which attachments go up, and the local records of them — BACKLOG-4275 PR-5.
 *
 * WHICH: the attachments (`attachments`, schema.sql:31) of this user's emails and texts whose message record says the
 * server holds it on a deal: a `cloud_sync_state` row of entity 'message', not removed, with a cloud id, a cloud deal
 * id and a content hash (written only after cloud_upsert_messages answered applied/unchanged, runner.ts). The message
 * is matched by the server's own key (`message_channel_kind` + `message_local_id`, migration 20261221110000:296): the
 * wire id of cloudSyncMessagesDb.wireIdOf, never `attachments.message_id`.
 *
 * ELIGIBILITY IS RE-READ, never trusted from the record: a message record only names the deal; before an attachment
 * goes, its deal must be eligible NOW (readEligibleDealIds, the deal pass's own rule), carry no dirty mark (pending or
 * parked: the deal's own changes, an unlink among them, have not been answered yet), and the message must still be in
 * the deal's selection NOW (selectDealMessages, the message upload's own rule: hidden texts and Needs-review emails
 * included, as they are for the message). An email on two deals goes under the first of its deals that passes.
 *
 * RECORDS: one `cloud_sync_state` row per attachment, entity 'file', no new table and no local migration:
 *   local_id        the attachment id (the server's file `local_id`)
 *   transaction_id  the deal the row was sent under
 *   cloud_id        the server's file row id (NULL for a rejected row)
 *   cloud_deal_id   the cloud deal id it was sent under
 *   content_hash    the content hash the server echoed (NULL for a rejected row)
 *   hash_version    FILE_HASH_VERSION
 *   cloud_version   the server's version (NULL for a rejected row)
 *   last_status     'saved:<fingerprint>' | 'rejected:<fingerprint>'
 *   last_error_code the row's rejection reason, else NULL
 * A record is written only from a server answer (files.ts, ACID). The fingerprint is over local metadata only (no file
 * read): when it changes (a rename, a download that brings bytes, an extraction or OCR result, a new message link, room
 * under the quota) the attachment is a candidate again.
 * DELETE_STATE_AFTER_MOVE_SQL (cloudSyncSql.ts) already drops entity 'file' after a move; DELETE_STATE_FOR_DEAL_SQL drops
 * them with their deal.
 */
import type { SqlDb } from "./cloudSyncSqlDb";
import { isText, selectDealMessages, wireIdOf, type SelectedRow } from "./cloudSyncMessagesDb";
import { readEligibleDealIds } from "./cloudSyncDbService";
import { contentHash } from "../cloudSync/jcs";

export const FILE_ENTITY = "file" as const;
/** Bumped when the fingerprint or the sent row's shape changes: every file is a candidate again. */
export const FILE_HASH_VERSION = 1;

/** This user's message records the server holds on a deal. */
export const SELECT_SAVED_MESSAGE_RECORDS_SQL = `SELECT local_id, transaction_id, cloud_id, cloud_deal_id
  FROM cloud_sync_state
 WHERE project_ref = ? AND owner_user_id = ? AND entity = 'message' AND removed = 0
   AND cloud_id IS NOT NULL AND cloud_deal_id IS NOT NULL AND content_hash IS NOT NULL
 ORDER BY local_id`;

/**
 * Every attachment of this user's texts and emails, metadata only. `text_bytes` is octet_length (SQLite >= 3.43), read
 * from the record header without loading the text.
 */
export const SELECT_USER_ATTACHMENTS_SQL = `SELECT a.id, a.filename, a.mime_type, a.file_size_bytes,
       a.storage_path IS NOT NULL AS has_path, octet_length(a.text_content) AS text_bytes,
       m.id AS message_row_id, m.external_id, m.channel, e.id AS email_row_id
  FROM attachments a
  LEFT JOIN messages m ON m.id = a.message_id AND m.user_id = ?
  LEFT JOIN emails e ON e.id = a.email_id AND e.user_id = ?
 WHERE m.id IS NOT NULL OR e.id IS NOT NULL
 ORDER BY a.id`;

export const SELECT_FILE_RECORDS_SQL = `SELECT local_id, cloud_id, content_hash, hash_version, last_status, last_error_code
  FROM cloud_sync_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'file'`;

export const SELECT_ATTACHMENT_BODY_SQL = `SELECT storage_path, text_content FROM attachments WHERE id = ?`;

export const UPSERT_FILE_RECORD_SQL = `INSERT INTO cloud_sync_state
  (project_ref, owner_user_id, entity, local_id, transaction_id, cloud_id, cloud_deal_id, content_hash,
   hash_version, cloud_version, removed, last_status, last_error_code, updated_at)
VALUES (?, ?, 'file', ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
ON CONFLICT (project_ref, owner_user_id, entity, local_id) DO UPDATE SET
  transaction_id = excluded.transaction_id, cloud_id = COALESCE(excluded.cloud_id, cloud_sync_state.cloud_id),
  cloud_deal_id = excluded.cloud_deal_id, content_hash = excluded.content_hash, hash_version = excluded.hash_version,
  cloud_version = excluded.cloud_version, removed = 0, last_status = excluded.last_status,
  last_error_code = excluded.last_error_code, updated_at = excluded.updated_at`;

/** Deals with a dirty mark, pending or parked. */
export const SELECT_MARKED_DEALS_SQL = `SELECT transaction_id FROM cloud_sync_dirty`;

export const DELETE_FILE_RECORDS_OF_USER_SQL = `DELETE FROM cloud_sync_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'file'`;

export interface AttachmentMeta {
  id: string;
  filename: string | null;
  mime_type: string | null;
  file_size_bytes: number | null;
  has_path: number | boolean;
  text_bytes: number | null;
  message_row_id: string | null;
  external_id: string | null;
  channel: string | null;
  email_row_id: string | null;
}

export interface FileCandidate {
  attachment: AttachmentMeta;
  transactionId: string;
  cloudDealId: string;
  /** The message record's cloud id (its online link row). */
  messageCloudId: string;
  channelKind: "email" | "text";
  wireId: string;
  /** Recorded before (a change), or never sent. */
  recorded: boolean;
}

export interface FileRecord {
  local_id: string;
  cloud_id: string | null;
  content_hash: string | null;
  hash_version: number | null;
  last_status: string | null;
  last_error_code: string | null;
}

/** How a file is meant to go: with its bytes, or as a row naming why not. */
export type FileKind = "blob" | "too_large" | "no_local_file" | "quota_exceeded";

/**
 * The fingerprint of what this computer would send for an attachment now (local metadata only). `kind` is what the
 * row says about the bytes: a file recorded as quota_exceeded is a candidate again once the account is under quota.
 */
export function fingerprint(c: Omit<FileCandidate, "recorded">, kind: FileKind): string {
  const a = c.attachment;
  return contentHash({
    v: FILE_HASH_VERSION,
    deal: c.cloudDealId,
    parent: c.messageCloudId,
    name: a.filename,
    mime: a.mime_type,
    size: a.file_size_bytes,
    stored: !!a.has_path,
    text: a.text_bytes,
    kind,
  }).slice(0, 32);
}

export function recordedFingerprint(r: FileRecord | undefined): string | null {
  const s = r?.last_status ?? "";
  const i = s.indexOf(":");
  return i > 0 ? s.slice(i + 1) : null;
}

/**
 * The attachments to look at in this pass, new ones first, then changed ones (each list in attachment id order).
 * `desiredKind` answers the kind this computer would send now, from metadata only. One candidate per attachment: an
 * email on two deals is sent under the first of its message records (key order).
 */
export function selectFileCandidates(
  db: SqlDb,
  projectRef: string,
  userId: string,
  desiredKind: (a: AttachmentMeta) => FileKind | "skip",
): FileCandidate[] {
  const messages = new Map<string, Array<{ transactionId: string; cloudDealId: string; cloudId: string }>>();
  const recs = db.prepare(SELECT_SAVED_MESSAGE_RECORDS_SQL).all(projectRef, userId) as Array<{
    local_id: string;
    transaction_id: string;
    cloud_id: string;
    cloud_deal_id: string;
  }>;
  for (const r of recs) {
    const tx = r.transaction_id;
    if (!r.local_id.startsWith(`${tx}|`)) continue;
    const rest = r.local_id.slice(tx.length + 1);
    const list = messages.get(rest) ?? [];
    list.push({ transactionId: tx, cloudDealId: r.cloud_deal_id, cloudId: r.cloud_id });
    messages.set(rest, list);
  }
  if (messages.size === 0) return [];
  // Read lazily, only for the deals of attachments that are looked at.
  let eligible: Set<string> | null = null;
  let marked: Set<string> | null = null;
  const selection = new Map<string, Set<string>>();
  const liveNow = (tx: string, key: string): boolean => {
    eligible ??= readEligibleDealIds(db, userId);
    marked ??= new Set((db.prepare(SELECT_MARKED_DEALS_SQL).all() as Array<{ transaction_id: string }>).map((x) => x.transaction_id));
    if (!eligible.has(tx) || marked.has(tx)) return false;
    let keys = selection.get(tx);
    if (!keys) {
      keys = new Set(selectDealMessages(db, tx).map((m) => m.key));
      selection.set(tx, keys);
    }
    return keys.has(`${tx}|${key}`);
  };
  const records = new Map((db.prepare(SELECT_FILE_RECORDS_SQL).all(projectRef, userId) as FileRecord[]).map((r) => [r.local_id, r]));
  const fresh: FileCandidate[] = [];
  const changed: FileCandidate[] = [];
  for (const a of db.prepare(SELECT_USER_ATTACHMENTS_SQL).all(userId, userId) as AttachmentMeta[]) {
    const row = { message_row_id: a.message_row_id, email_row_id: a.email_row_id, external_id: a.external_id, channel: a.channel } as SelectedRow;
    const wireId = wireIdOf(row);
    if (!wireId) continue;
    const channelKind = isText(row) ? "text" : "email";
    const key = `${channelKind}|${wireId}`;
    const recs = messages.get(key);
    if (!recs) continue;
    const kind = desiredKind(a);
    if (kind === "skip") continue;
    const baseOf = (m: { transactionId: string; cloudDealId: string; cloudId: string }) =>
      ({ attachment: a, transactionId: m.transactionId, cloudDealId: m.cloudDealId, messageCloudId: m.cloudId, channelKind, wireId }) as const;
    const rec = records.get(a.id);
    // Unchanged since its record (under one of its message records): nothing to send, no eligibility read.
    if (rec && rec.hash_version === FILE_HASH_VERSION && recs.some((m) => recordedFingerprint(rec) === fingerprint(baseOf(m), kind))) continue;
    const msg = recs.find((m) => liveNow(m.transactionId, key));
    if (!msg) continue;
    (rec ? changed : fresh).push({ ...baseOf(msg), recorded: !!rec });
  }
  return [...fresh, ...changed];
}

export function readAttachmentBody(db: SqlDb, attachmentId: string): { storage_path: string | null; text_content: string | null } | null {
  return (db.prepare(SELECT_ATTACHMENT_BODY_SQL).get(attachmentId) as { storage_path: string | null; text_content: string | null } | undefined) ?? null;
}

export interface FileAnswer {
  localId: string;
  transactionId: string;
  cloudDealId: string;
  fingerprint: string;
  /** saved: cloudId/hash/version from the answer; rejected: the reason. */
  saved: { cloudId: string; hash: string; version: number | null } | null;
  reason: string | null;
}

/** One server answer's rows, recorded together (one local transaction per answer). */
export function recordFileAnswer(db: SqlDb, projectRef: string, userId: string, rows: FileAnswer[], now: Date): void {
  if (rows.length === 0) return;
  db.transaction(() => {
    const st = db.prepare(UPSERT_FILE_RECORD_SQL);
    for (const r of rows) {
      st.run(
        projectRef,
        userId,
        r.localId,
        r.transactionId,
        r.saved?.cloudId ?? null,
        r.cloudDealId,
        r.saved?.hash ?? null,
        FILE_HASH_VERSION,
        r.saved?.version ?? null,
        `${r.saved ? "saved" : "rejected"}:${r.fingerprint}`,
        r.saved ? null : r.reason,
        now.toISOString(),
      );
    }
  })();
}

/**
 * Forgets every file record of the user, so the files are sent again (the attachments setting answered off: the server
 * scrubs its rows, PR-2b). Exported for the attachments switch (PR-6).
 */
export function forgetFileRecords(db: SqlDb, projectRef: string, userId: string): number {
  return (db.prepare(DELETE_FILE_RECORDS_OF_USER_SQL).run(projectRef, userId) as { changes: number }).changes;
}
