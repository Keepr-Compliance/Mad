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
 *   last_status     'saved:<fingerprint>|<blob sha256, n<bytes> or ->'   the server holds the row (and that blob)
 *                   'rejected:<fingerprint>'                    not sent again until the attachment changes
 *                   'failed:<fingerprint>|<blob sha256, n<bytes> or ->'  tried again after fileRetryDelayMs(attempts)
 *                   n<bytes>: no blob online; the file's real size, once it was opened here. An app that does not know
 *                   this form reads it as "no blob".
 *                   fingerprint '-' (UNSENT_FINGERPRINT): the server does not hold the row as it is now.
 *   last_error_code the reason of a rejected or failed record, else NULL
 *   updated_at      when the record was written, or a held file last tried (the back-off and the day count from it)
 * The blob sha256 is the one the server last accepted for the row. While a record names one, the row is ALWAYS sent
 * with it (files.ts): a quota refusal, an over-limit account or a file that cannot be read here never sends a row that
 * would drop bytes already online (the writer nulls blob_id and fences the old blob, 20261221110000:326-327, :334-341).
 * The fingerprint is over local metadata only (no file read); when it changes the attachment is a candidate again.
 *
 * CHECK AGAIN (reconcileFiles.ts, once a day): a saved record whose online row is gone or different becomes
 * 'failed:...|<the same sha256>' with 0 tries, so the row is sent again with that blob and the server decides. The list
 * alone never drops the sha256.
 * HELD: a record with no blob, refused for the storage limit (quota_exceeded) or whose blob the server no longer has
 * (blob_unavailable), with nothing about the file changed since. It is not a candidate; files.ts brings it back when it
 * fits, or tries it (at most HELD_TRIES_PER_DAY a day in all).
 * Two 'switch' rows (the no-migration rule of cloudSyncSql.ts, SWITCH_ENTITY), each naming its own local_id:
 *   'file_reconcile'    when the comparison last ran: last_status ok | failed, cloud_version failures in a row, updated_at
 *   'file_held_tries'   the tries of held files: cloud_version = how many since updated_at, the start of the 24 hours
 *
 * DELETE_STATE_AFTER_MOVE_SQL (cloudSyncSql.ts) already drops entity 'file' after a move; DELETE_STATE_FOR_DEAL_SQL drops
 * them with their deal.
 */
import type { SqlDb } from "./cloudSyncSqlDb";
import { isText, messageReconcileDue, sameMarker, selectDealMessages, wireIdOf, type ReconcileMarker, type SelectedRow } from "./cloudSyncMessagesDb";
import { ELIGIBLE_DEAL_WHERE, SELECT_SWITCH_VALUE_SQL, UPSERT_SWITCH_VALUE_SQL } from "./cloudSyncSql";
import { contentHash } from "../cloudSync/jcs";

export const FILE_ENTITY = "file" as const;
/** Bumped when the fingerprint or the sent row's shape changes: every file is a candidate again. */
export const FILE_HASH_VERSION = 1;
/** A failed try waits 15 min, doubling per failure in a row, at most a day. */
export const FILE_RETRY_BASE_MS = 15 * 60 * 1000;
export const FILE_RETRY_MAX_MS = 24 * 60 * 60 * 1000;
/** Held files read and registered in 24 hours although they do not seem to fit, all files together. */
export const HELD_TRIES_PER_DAY = 25;
/** One held file is tried at most once in this time; also the span HELD_TRIES_PER_DAY counts over. */
export const HELD_TRY_INTERVAL_MS = 24 * 60 * 60 * 1000;
/** In a record: the server does not hold the row as this computer would send it now. Equals no fingerprint. */
export const UNSENT_FINGERPRINT = "-";
export const FILE_RECONCILE_ID = "file_reconcile";
export const FILE_HELD_TRIES_ID = "file_held_tries";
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
       m.id AS message_row_id, m.external_id, m.channel, e.id AS email_row_id,
       COALESCE(m.sent_at, m.received_at, m.created_at, e.sent_at, e.received_at, e.created_at) AS message_at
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
  /** The message's date: sent, else received, else created (the trim's own rule, 20270103100000 TRIM:age). */
  message_at: string | null;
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
  /** The server holds the row as it was last recorded and nothing about the file has changed since. */
  rowUnchanged: boolean;
  /** A saved blob being sent again because the comparison, or a refusal after it, asked for it. */
  recheck: boolean;
}

/** A file with no bytes online that waits for room (see HELD above). */
export interface HeldFile {
  attachment: AttachmentMeta;
  /** The deals its message is saved on, each a possible candidate (pickHeld). */
  options: FileCandidate[];
  /** `<kind>|<wire id>`, as stillEligible takes it. */
  messageKey: string;
  /** The file's real size when this computer opened it before, else null. */
  knownSize: number | null;
  /** The message's date in ms (0 when unreadable): newest first. */
  messageAt: number;
  /** When the record was written or the file last tried, in ms (NaN when unreadable). */
  lastAt: number;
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
 * row says about the bytes.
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

function statusParts(r: Pick<FileRecord, "last_status"> | undefined): { state: string; fp: string | null; sha: string | null; size: number | null } {
  const s = r?.last_status ?? "";
  const i = s.indexOf(":");
  if (i <= 0) return { state: "", fp: null, sha: null, size: null };
  const rest = s.slice(i + 1);
  const j = rest.indexOf("|");
  const tail = j >= 0 ? rest.slice(j + 1) : "";
  return {
    state: s.slice(0, i),
    fp: j >= 0 ? rest.slice(0, j) : rest,
    sha: /^[0-9a-f]{64}$/.test(tail) ? tail : null,
    size: /^n\d{1,15}$/.test(tail) ? Number(tail.slice(1)) : null,
  };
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
  return state === "failed" && now.getTime() < at + fileRetryDelayMs(r?.cloud_version ?? 1);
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

/** ISO, or SQLite's CURRENT_TIMESTAMP form (UTC without a zone). */
function dateMs(v: string | null): number {
  const t = Date.parse(v && /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/.test(v) ? `${v.replace(" ", "T")}Z` : (v ?? ""));
  return Number.isFinite(t) ? t : 0;
}

/**
 * The attachments to look at in this pass, new ones first, then changed ones (each list in attachment id order), and
 * the held ones apart (newest message first): they take no place in the pass.
 * `desiredKind` answers the kind this computer would send now, from metadata only; a file whose record names a saved
 * blob is kind "blob" whatever it says (its bytes stay online). Files waiting out a failed back-off are left out.
 */
export function selectFileCandidates(
  db: SqlDb,
  projectRef: string,
  userId: string,
  desiredKind: (a: AttachmentMeta) => FileKind | "skip",
  now: Date,
): { candidates: FileCandidate[]; held: HeldFile[] } {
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
  if (messages.size === 0) return { candidates: [], held: [] };
  const records = new Map((db.prepare(SELECT_FILE_RECORDS_SQL).all(projectRef, userId) as FileRecord[]).map((r) => [r.local_id, r]));
  const selection = new Map<string, Set<string>>();
  const fresh: FileCandidate[] = [];
  const changed: FileCandidate[] = [];
  const held: HeldFile[] = [];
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
    const failed = statusParts(rec).state === "failed";
    const attempts = failed ? Math.max(1, rec?.cloud_version ?? 1) : 0;
    const candidateOf = (m: MsgRec): FileCandidate => {
      const base = baseOf(m);
      const recordedAs: FileKind = !savedBlobSha && rec?.last_error_code === "quota_exceeded" ? "quota_exceeded" : "blob";
      const rowUnchanged = rec?.hash_version === FILE_HASH_VERSION && recordedFingerprint(rec) === fingerprint(base, recordedAs);
      return { ...base, recorded: !!rec, savedBlobSha, attempts, rowUnchanged, recheck: failed && savedBlobSha !== null };
    };
    // Held: no bytes online for want of room, and the server has everything else about the file. Before the check below,
    // which reads a refused file of an account over its limit as unchanged.
    if (
      rec &&
      !savedBlobSha &&
      (want === "blob" || want === "quota_exceeded") &&
      (rec.last_error_code === "quota_exceeded" || rec.last_error_code === "blob_unavailable")
    ) {
      const options = msgs.map(candidateOf);
      if (options.some((o) => o.rowUnchanged)) {
        held.push({ attachment: a, options, messageKey: key, knownSize: statusParts(rec).size, messageAt: dateMs(a.message_at), lastAt: Date.parse(rec.updated_at ?? "") });
        continue;
      }
    }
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
    (rec ? changed : fresh).push(candidateOf(msg));
  }
  held.sort((x, y) => y.messageAt - x.messageAt || (x.attachment.id < y.attachment.id ? -1 : 1));
  return { candidates: [...fresh, ...changed], held };
}

/** A held file as a candidate, under the first deal of its message that passes the fresh reads now; else null. */
export function pickHeld(db: SqlDb, userId: string, h: HeldFile, selection: Map<string, Set<string>>): FileCandidate | null {
  return h.options.find((o) => stillEligible(db, userId, o.transactionId, h.messageKey, selection)) ?? null;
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
  /** The file's real size, kept while no blob is online (see n<bytes> above). */
  size?: number | null;
}

/** One answer's rows (or one local decision), recorded together (one local transaction). */
export function recordFileAnswer(db: SqlDb, projectRef: string, userId: string, rows: FileAnswer[], now: Date): void {
  if (rows.length === 0) return;
  db.transaction(() => {
    const st = db.prepare(UPSERT_FILE_RECORD_SQL);
    for (const r of rows) {
      const size = typeof r.size === "number" ? `n${r.size}` : "-";
      const status = r.saved
        ? `saved:${r.fingerprint}|${r.saved.blobSha ?? size}`
        : r.failed
          ? `failed:${r.fingerprint}|${r.failed.keepBlobSha ?? size}`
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

// ---------------------------------------------------------------- held files

/** Keeps a held file's real size in its record, so it is not opened again to learn it. One statement. */
export function recordHeldSize(db: SqlDb, projectRef: string, userId: string, attachmentId: string, size: number): void {
  const rec = db.prepare(SELECT_FILE_RECORD_SQL).get(projectRef, userId, attachmentId) as FileRecord | undefined;
  const p = statusParts(rec);
  if (!rec || p.sha !== null || (p.state !== "saved" && p.state !== "failed")) return;
  db.prepare("UPDATE cloud_sync_state SET last_status = ? WHERE project_ref = ? AND owner_user_id = ? AND entity = 'file' AND local_id = ?").run(
    `${p.state}:${p.fp}|n${size}`,
    projectRef,
    userId,
    attachmentId,
  );
}

/** The tries counted in the running 24 hours. A start in the future (the clock was set back) begins a new day. */
function heldTries(db: SqlDb, projectRef: string, userId: string, now: Date): { used: number; since: string } {
  const r = db.prepare(SELECT_SWITCH_VALUE_SQL).get(projectRef, userId, FILE_HELD_TRIES_ID) as { cloud_version: unknown; updated_at: unknown } | undefined;
  const since = typeof r?.updated_at === "string" ? Date.parse(r.updated_at) : NaN;
  const age = now.getTime() - since;
  if (!r || !(age >= 0 && age < HELD_TRY_INTERVAL_MS)) return { used: 0, since: now.toISOString() };
  return { used: typeof r.cloud_version === "number" ? r.cloud_version : HELD_TRIES_PER_DAY, since: r.updated_at as string };
}

export function heldTriesLeft(db: SqlDb, projectRef: string, userId: string, now: Date): number {
  return Math.max(0, HELD_TRIES_PER_DAY - heldTries(db, projectRef, userId, now).used);
}

/** Counts one try before the file is read, and moves the file to the end of the line, in one transaction. */
export function noteHeldTry(db: SqlDb, projectRef: string, userId: string, attachmentId: string, now: Date): void {
  db.transaction(() => {
    const t = heldTries(db, projectRef, userId, now);
    db.prepare(UPSERT_SWITCH_VALUE_SQL).run(projectRef, userId, FILE_HELD_TRIES_ID, "day", t.used + 1, t.since);
    db.prepare("UPDATE cloud_sync_state SET updated_at = ? WHERE project_ref = ? AND owner_user_id = ? AND entity = 'file' AND local_id = ?").run(
      now.toISOString(),
      projectRef,
      userId,
      attachmentId,
    );
  })();
}

// ---------------------------------------------------------------- the daily comparison (reconcileFiles.ts)

export function readFileReconcileMarker(db: SqlDb, projectRef: string, userId: string): ReconcileMarker | null {
  const r = db.prepare(SELECT_SWITCH_VALUE_SQL).get(projectRef, userId, FILE_RECONCILE_ID) as
    | { last_status: unknown; cloud_version: unknown; updated_at: unknown }
    | undefined;
  if (!r || (r.last_status !== "ok" && r.last_status !== "failed")) return null;
  if (typeof r.updated_at !== "string" || !Number.isFinite(Date.parse(r.updated_at))) return null;
  return { status: r.last_status, failures: typeof r.cloud_version === "number" && r.cloud_version > 0 ? r.cloud_version : 0, at: r.updated_at };
}

/** As the email and text comparison; a marker in the future (the clock was set back) is due, not a stall. */
export function fileReconcileDue(marker: ReconcileMarker | null, now: Date): boolean {
  return (marker !== null && Date.parse(marker.at) > now.getTime()) || messageReconcileDue(marker, now);
}

/** A record that says its bytes are online. */
export interface SavedFileRecord {
  localId: string;
  cloudId: string | null;
  hash: string | null;
  status: string;
}

export function savedFileRecords(db: SqlDb, projectRef: string, userId: string): SavedFileRecord[] {
  return (db.prepare(SELECT_FILE_RECORDS_SQL).all(projectRef, userId) as FileRecord[])
    .filter((r) => {
      const p = statusParts(r);
      return p.state === "saved" && p.sha !== null;
    })
    .map((r) => ({ localId: r.local_id, cloudId: r.cloud_id, hash: r.content_hash, status: r.last_status as string }));
}

/**
 * The comparison's local writes, in ONE synchronous transaction, after checking that Keepr Cloud is still on and the
 * marker is the one read before the list (else nothing is written, false). Each record is marked only while it still
 * says what was compared. `rowOnline` false: the server's row is gone, so its name and text must go up again too.
 */
export function applyFileReconcile(
  db: SqlDb,
  projectRef: string,
  userId: string,
  readBefore: ReconcileMarker | null,
  marks: Array<{ record: SavedFileRecord; rowOnline: boolean }>,
  now: Date,
): boolean {
  return db.transaction(() => {
    const on = db.prepare("SELECT enabled FROM cloud_sync_settings WHERE project_ref = ? AND user_id = ?").get(projectRef, userId) as { enabled: number } | undefined;
    if (!on || on.enabled !== 1) return false;
    if (!sameMarker(readFileReconcileMarker(db, projectRef, userId), readBefore)) return false;
    const st = db.prepare(
      `UPDATE cloud_sync_state SET last_status = ?, cloud_version = 0, content_hash = NULL, last_error_code = NULL, updated_at = ?
        WHERE project_ref = ? AND owner_user_id = ? AND entity = 'file' AND local_id = ? AND last_status = ?`,
    );
    for (const { record, rowOnline } of marks) {
      const p = statusParts({ last_status: record.status });
      st.run(`failed:${rowOnline ? p.fp : UNSENT_FINGERPRINT}|${p.sha}`, now.toISOString(), projectRef, userId, record.localId, record.status);
    }
    db.prepare(UPSERT_SWITCH_VALUE_SQL).run(projectRef, userId, FILE_RECONCILE_ID, "ok", 0, now.toISOString());
    return true;
  })();
}

/** A failed list: only the marker is written, with its count, so the next try waits (15 minutes, doubling, a day). */
export function recordFileReconcileFailure(db: SqlDb, projectRef: string, userId: string, readBefore: ReconcileMarker | null, now: Date): void {
  db.transaction(() => {
    if (!sameMarker(readFileReconcileMarker(db, projectRef, userId), readBefore)) return;
    const failures = readBefore?.status === "failed" ? readBefore.failures + 1 : 1;
    db.prepare(UPSERT_SWITCH_VALUE_SQL).run(projectRef, userId, FILE_RECONCILE_ID, "failed", failures, now.toISOString());
  })();
}
