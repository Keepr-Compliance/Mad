/**
 * Keepr Cloud: which attachments go up, and the local records of them — BACKLOG-4275 PR-5.
 *
 * WHICH: the attachments (`attachments`, schema.sql:31) of this user's emails and texts whose message record says the
 * server holds it on a deal: a `cloud_sync_state` row of entity 'message', not removed, with a cloud id, a cloud deal
 * id and a content hash (written only after cloud_upsert_messages answered applied/unchanged, runner.ts). The message
 * is matched by the server's own key (`message_channel_kind` + `message_local_id`, migration 20261221110000:296): the
 * wire id of cloudSyncMessagesDb.wireIdOf, never `attachments.message_id`.
 *
 * ELIGIBILITY IS NEVER TRUSTED FROM THE RECORD. A message record only names the deal. An attachment is a candidate,
 * and is checked again with fresh reads (stillEligible) right before its file is read and right before the upsert call
 * that carries its row, only while: its deal is eligible (SELECT_ELIGIBLE_DEAL_IDS_SQL, the deal pass's own rule), the
 * deal carries no dirty mark (pending or parked: the deal's own changes, an unlink among them, are not answered yet),
 * and the message is in the deal's selection (selectDealMessages, the message upload's own rule: hidden texts and
 * Needs-review emails included, as they are for the message). An email on two deals goes under the first deal that
 * passes.
 *
 * RECORDS: one `cloud_sync_state` row per attachment, entity 'file', no new table and no local migration:
 *   local_id        the attachment id (the server's file `local_id`)
 *   transaction_id  the deal the row was sent under
 *   cloud_id        the server's file row id (kept from an earlier answer; NULL when never saved)
 *   cloud_deal_id   the cloud deal id it was sent under
 *   content_hash    the content hash the server echoed (NULL unless saved)
 *   hash_version    FILE_HASH_VERSION
 *   cloud_version   saved: the server's version; failed: the number of failed tries in a row
 *   last_status     'saved:<fingerprint>|<blob sha256 or ->'   the server holds the row (and that blob)
 *                   'rejected:<fingerprint>'                    not sent again until the attachment changes
 *                   'failed:<fingerprint>|<blob sha256 or ->'  tried again after fileRetryDelayMs(attempts)
 *   last_error_code the reason of a rejected or failed record, else NULL
 *   updated_at      when the record was written (the failed back-off counts from it)
 * The blob sha256 is the one the server last accepted for the row. While a record names one, the row is ALWAYS sent
 * with it (files.ts): a quota refusal, an over-limit account or a file that cannot be read here never sends a row that
 * would drop bytes already online (the writer nulls blob_id and fences the old blob, 20261221110000:326-327, :334-341).
 * The fingerprint is over local metadata only (no file read); when it changes the attachment is a candidate again.
 * DELETE_STATE_AFTER_MOVE_SQL (cloudSyncSql.ts) already drops entity 'file' after a move; DELETE_STATE_FOR_DEAL_SQL drops
 * them with their deal.
 */
import type { SqlDb } from "./cloudSyncSqlDb";
import { isText, selectDealMessages, wireIdOf, type SelectedRow } from "./cloudSyncMessagesDb";
import { ELIGIBLE_DEAL_WHERE } from "./cloudSyncSql";
import { contentHash } from "../cloudSync/jcs";

export const FILE_ENTITY = "file" as const;
/** Bumped when the fingerprint or the sent row's shape changes: every file is a candidate again. */
export const FILE_HASH_VERSION = 1;
/** A failed try waits 15 min, doubling per failure in a row, at most a day. */
export const FILE_RETRY_BASE_MS = 15 * 60 * 1000;
export const FILE_RETRY_MAX_MS = 24 * 60 * 60 * 1000;
/** A file answered quota_exceeded by register is registered again no sooner than this (unless the state says over). */
export const QUOTA_RETRY_MS = 60 * 60 * 1000;
/**
 * The version of the content rule (files.ts sniffAudioVideo). A file recorded skipped as audio/video under another
 * version is looked at again, so a corrected rule is never stuck behind an old verdict.
 */
export const SNIFF_RULE_VERSION = 2;
export const AUDIO_VIDEO_REASON = `audio_video:v${SNIFF_RULE_VERSION}`;

export function fileRetryDelayMs(attempts: number): number {
  if (attempts <= 0) return 0;
  return Math.min(FILE_RETRY_BASE_MS * 2 ** Math.max(0, attempts - 1), FILE_RETRY_MAX_MS);
}

/** This user's message records the server holds on a deal. */
export const SELECT_SAVED_MESSAGE_RECORDS_SQL = `SELECT local_id, transaction_id, cloud_id, cloud_deal_id, cloud_version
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

export const SELECT_FILE_RECORDS_SQL = `SELECT local_id, cloud_id, content_hash, hash_version, cloud_version, last_status, last_error_code, updated_at
  FROM cloud_sync_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'file'`;

export const SELECT_FILE_RECORD_SQL = `SELECT local_id, cloud_id, content_hash, hash_version, cloud_version, last_status, last_error_code, updated_at
  FROM cloud_sync_state WHERE project_ref = ? AND owner_user_id = ? AND entity = 'file' AND local_id = ?`;

export const SELECT_ATTACHMENT_BODY_SQL = `SELECT storage_path, text_content FROM attachments WHERE id = ?`;

/** Fresh, per deal: is it this user's and eligible now. */
export const SELECT_DEAL_ELIGIBLE_SQL = `SELECT 1 FROM transactions t WHERE t.id = ? AND t.user_id = ? AND ${ELIGIBLE_DEAL_WHERE}`;
/** Fresh, per deal: a dirty mark, pending or parked. */
export const SELECT_DEAL_MARKED_SQL = `SELECT 1 FROM cloud_sync_dirty WHERE transaction_id = ?`;

export const UPSERT_FILE_RECORD_SQL = `INSERT INTO cloud_sync_state
  (project_ref, owner_user_id, entity, local_id, transaction_id, cloud_id, cloud_deal_id, content_hash,
   hash_version, cloud_version, removed, last_status, last_error_code, updated_at)
VALUES (?, ?, 'file', ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
ON CONFLICT (project_ref, owner_user_id, entity, local_id) DO UPDATE SET
  transaction_id = excluded.transaction_id, cloud_id = COALESCE(excluded.cloud_id, cloud_sync_state.cloud_id),
  cloud_deal_id = excluded.cloud_deal_id, content_hash = excluded.content_hash, hash_version = excluded.hash_version,
  cloud_version = excluded.cloud_version, removed = 0, last_status = excluded.last_status,
  last_error_code = excluded.last_error_code, updated_at = excluded.updated_at`;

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
  /**
   * The message record's online version. A message removed online and sent again (unlink then relink, a deal rejected
   * then eligible again) comes back with a new version, and the server removed its file rows and fenced their blobs
   * when it went (20261221110000:466-467 -> 20261203100000:325-334): a new version makes every file of it a candidate.
   */
  messageVersion: number | null;
  channelKind: "email" | "text";
  wireId: string;
  /** Recorded before (a change), or never sent. */
  recorded: boolean;
  /** The blob the server last accepted for this row (sent again as it is), or null. */
  savedBlobSha: string | null;
  /** Failed tries in a row before this one. */
  attempts: number;
}

export interface FileRecord {
  local_id: string;
  cloud_id: string | null;
  content_hash: string | null;
  hash_version: number | null;
  cloud_version: number | null;
  last_status: string | null;
  last_error_code: string | null;
  updated_at: string | null;
}

/** How a file is meant to go: with its bytes, as a row naming why not, or (0 bytes) a row with no bytes and no reason. */
export type FileKind = "blob" | "too_large" | "no_local_file" | "quota_exceeded" | "empty";

/**
 * The fingerprint of what this computer would send for an attachment now (local metadata only). `kind` is what the
 * row says about the bytes: a file recorded as quota_exceeded is a candidate again once the account is under quota.
 */
export function fingerprint(c: Pick<FileCandidate, "attachment" | "cloudDealId" | "messageCloudId" | "messageVersion">, kind: FileKind): string {
  const a = c.attachment;
  return contentHash({
    v: FILE_HASH_VERSION,
    deal: c.cloudDealId,
    parent: c.messageCloudId,
    parent_version: c.messageVersion,
    name: a.filename,
    mime: a.mime_type,
    size: a.file_size_bytes,
    stored: !!a.has_path,
    text: a.text_bytes,
    kind,
  }).slice(0, 32);
}

function statusParts(r: FileRecord | undefined): { state: string; fp: string | null; sha: string | null } {
  const s = r?.last_status ?? "";
  const i = s.indexOf(":");
  if (i <= 0) return { state: "", fp: null, sha: null };
  const rest = s.slice(i + 1);
  const j = rest.indexOf("|");
  const sha = j >= 0 ? rest.slice(j + 1) : "";
  return { state: s.slice(0, i), fp: j >= 0 ? rest.slice(0, j) : rest, sha: /^[0-9a-f]{64}$/.test(sha) ? sha : null };
}

export function recordedFingerprint(r: FileRecord | undefined): string | null {
  return statusParts(r).fp;
}

/** The blob the server last accepted for this attachment's row (saved, or failed since), or null. */
export function recordedBlob(r: FileRecord | undefined): string | null {
  const p = statusParts(r);
  return p.state === "saved" || p.state === "failed" ? p.sha : null;
}

/** A failed record still waiting out its back-off. */
export function inBackoff(r: FileRecord | undefined, now: Date): boolean {
  const state = statusParts(r).state;
  const at = Date.parse(r?.updated_at ?? "");
  if (!Number.isFinite(at)) return false;
  if (state === "failed") return now.getTime() < at + fileRetryDelayMs(r?.cloud_version ?? 1);
  // a row saved as quota_exceeded after a real register refusal: registered again no sooner than QUOTA_RETRY_MS
  if (state === "saved" && r?.last_error_code === "quota_exceeded") return now.getTime() < at + QUOTA_RETRY_MS;
  return false;
}

/** A file recorded skipped as audio/video under an older content rule: looked at again. */
export function staleSniffVerdict(r: FileRecord | undefined): boolean {
  const code = r?.last_error_code ?? "";
  return statusParts(r).state === "rejected" && code.startsWith("audio_video") && code !== AUDIO_VIDEO_REASON;
}

/**
 * Fresh reads, no cache: the deal is this user's and eligible now, has no dirty mark, and the message (`<kind>|<wire
 * id>`) is in its selection now. Synchronous: called with no await between it and the use it guards.
 */
export function stillEligible(db: SqlDb, userId: string, transactionId: string, messageKey: string, selection?: Map<string, Set<string>>): boolean {
  if (!db.prepare(SELECT_DEAL_ELIGIBLE_SQL).get(transactionId, userId)) return false;
  if (db.prepare(SELECT_DEAL_MARKED_SQL).get(transactionId)) return false;
  let keys = selection?.get(transactionId);
  if (!keys) {
    keys = new Set(selectDealMessages(db, transactionId).map((m) => m.key));
    selection?.set(transactionId, keys);
  }
  return keys.has(`${transactionId}|${messageKey}`);
}

/**
 * The attachments to look at in this pass, new ones first, then changed ones (each list in attachment id order).
 * `desiredKind` answers the kind this computer would send now, from metadata only; a file whose record names a saved
 * blob is kind "blob" whatever it says (its bytes stay online). Files waiting out a failed back-off are left out.
 */
export function selectFileCandidates(
  db: SqlDb,
  projectRef: string,
  userId: string,
  desiredKind: (a: AttachmentMeta) => FileKind | "skip",
  now: Date,
): FileCandidate[] {
  type MsgRec = { transactionId: string; cloudDealId: string; cloudId: string; version: number | null };
  const messages = new Map<string, MsgRec[]>();
  const recs = db.prepare(SELECT_SAVED_MESSAGE_RECORDS_SQL).all(projectRef, userId) as Array<{
    local_id: string;
    transaction_id: string;
    cloud_id: string;
    cloud_deal_id: string;
    cloud_version: number | null;
  }>;
  for (const r of recs) {
    const tx = r.transaction_id;
    if (!r.local_id.startsWith(`${tx}|`)) continue;
    const rest = r.local_id.slice(tx.length + 1);
    const list = messages.get(rest) ?? [];
    list.push({ transactionId: tx, cloudDealId: r.cloud_deal_id, cloudId: r.cloud_id, version: typeof r.cloud_version === "number" ? r.cloud_version : null });
    messages.set(rest, list);
  }
  if (messages.size === 0) return [];
  const records = new Map((db.prepare(SELECT_FILE_RECORDS_SQL).all(projectRef, userId) as FileRecord[]).map((r) => [r.local_id, r]));
  const selection = new Map<string, Set<string>>();
  const fresh: FileCandidate[] = [];
  const changed: FileCandidate[] = [];
  for (const a of db.prepare(SELECT_USER_ATTACHMENTS_SQL).all(userId, userId) as AttachmentMeta[]) {
    const row = { message_row_id: a.message_row_id, email_row_id: a.email_row_id, external_id: a.external_id, channel: a.channel } as SelectedRow;
    const wireId = wireIdOf(row);
    if (!wireId) continue;
    const channelKind: "email" | "text" = isText(row) ? "text" : "email";
    const key = `${channelKind}|${wireId}`;
    const msgs = messages.get(key);
    if (!msgs) continue;
    const want = desiredKind(a);
    if (want === "skip") continue;
    const rec = records.get(a.id);
    if (inBackoff(rec, now)) continue;
    const savedBlobSha = recordedBlob(rec);
    const kind: FileKind = savedBlobSha ? "blob" : want;
    const baseOf = (m: MsgRec) => ({
      attachment: a,
      transactionId: m.transactionId,
      cloudDealId: m.cloudDealId,
      messageCloudId: m.cloudId,
      messageVersion: m.version,
      channelKind,
      wireId,
    });
    // Unchanged since its record (under one of its message records): nothing to send, no eligibility read.
    if (
      rec &&
      statusParts(rec).state !== "failed" &&
      !staleSniffVerdict(rec) &&
      rec.hash_version === FILE_HASH_VERSION &&
      msgs.some((m) => recordedFingerprint(rec) === fingerprint(baseOf(m), kind))
    ) {
      continue;
    }
    const msg = msgs.find((m) => stillEligible(db, userId, m.transactionId, key, selection));
    if (!msg) continue;
    const attempts = statusParts(rec).state === "failed" ? Math.max(1, rec?.cloud_version ?? 1) : 0;
    (rec ? changed : fresh).push({ ...baseOf(msg), recorded: !!rec, savedBlobSha, attempts });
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
  /** saved: cloudId/hash/version from the answer and the blob the row carried. */
  saved: { cloudId: string; hash: string; version: number | null; blobSha: string | null } | null;
  /** failed: tried again after the back-off; keeps the blob the server still holds for the row. */
  failed?: { attempts: number; keepBlobSha: string | null };
  reason: string | null;
}

/** One answer's rows (or one local decision), recorded together (one local transaction). */
export function recordFileAnswer(db: SqlDb, projectRef: string, userId: string, rows: FileAnswer[], now: Date): void {
  if (rows.length === 0) return;
  db.transaction(() => {
    const st = db.prepare(UPSERT_FILE_RECORD_SQL);
    for (const r of rows) {
      const status = r.saved
        ? `saved:${r.fingerprint}|${r.saved.blobSha ?? "-"}`
        : r.failed
          ? `failed:${r.fingerprint}|${r.failed.keepBlobSha ?? "-"}`
          : `rejected:${r.fingerprint}`;
      st.run(
        projectRef,
        userId,
        r.localId,
        r.transactionId,
        r.saved?.cloudId ?? null,
        r.cloudDealId,
        r.saved?.hash ?? null,
        FILE_HASH_VERSION,
        r.saved ? r.saved.version : r.failed ? r.failed.attempts : null,
        status,
        r.reason,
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
