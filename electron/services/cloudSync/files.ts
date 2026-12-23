/**
 * Keepr Cloud: the attachments of uploaded emails and texts go up — BACKLOG-4275 PR-5.
 *
 * One step of the upload pass (runner.ts), after the deals, messages and todos. For each attachment of a message the
 * server holds on a deal (cloudSyncFilesDb.selectFileCandidates), at most FILES_PER_PASS files and FILE_BYTES_PER_PASS
 * bytes per pass:
 *   audio or video (SKIPPED_FILE_TYPES)   skipped: no row, no read, no call;
 *   no bytes on this computer             a row with not_saved_reason no_local_file;
 *   larger than MAX_FILE_BYTES            a row with not_saved_reason too_large;
 *   the account over its storage limit    a row with not_saved_reason quota_exceeded (no register);
 *   otherwise                             the plaintext is read (readStoredAttachment: decrypted, in memory), hashed
 *                                         (sha256 of the plaintext, never of the sealed file) and registered
 *                                         (cloud_register_blob); new|pending -> confirm; object_missing -> upload
 *                                         (upsert false, to the server's storage_path) -> confirm; uploaded -> none.
 * Every row carries the text the Mac extracted (cut to TEXT_MAX_CODE_POINTS) and its text_state, so an AI app reads
 * the text even when the bytes are not online. Rows go per cloud deal through cloud_upsert_files (deal-keyed,
 * migration 20261221110000 :227-344), at most FILE_ROWS_PER_CALL rows and FILE_CALL_MAX_BYTES per call.
 *
 * Refusals (no retry storm): feature_off, files_off, too_many_pending -> the step stops for this pass and the runner
 * waits FILES_RETRY_MS before the next try (files_off also forgets every local file record, so a later turn-on sends
 * them again); quota_exceeded -> no more registers this pass, the rest go as quota_exceeded rows; not_entitled,
 * install_removed, computer_not_active, wrong_account -> the pass's own stop (stopOn, as for emails and texts); a
 * transport failure (offline, timeout) -> the step stops for this pass. Logs carry codes and 8-character ids only:
 * never a file name, a path, a hash or text.
 *
 * ACID
 * - Atomic units: one server call (one transaction); one storage object write (all or nothing); one local transaction
 *   per cloud_upsert_files answer (recordFileAnswer). No transaction spans them; every gap is closed by a later pass or
 *   by the server's hourly job.
 * - Local state is written ONLY from a cloud_upsert_files answer: a row answered applied|unchanged with the content_hash
 *   that was sent is recorded saved; a row answered rejected parent_missing|invalid_value (or a blob answered
 *   size_mismatch) is recorded rejected with its fingerprint, so it is not retried until the attachment changes.
 *   Register, upload and confirm write nothing local. A crash or a lost answer anywhere leaves no local record, and the
 *   next pass does the same work again:
 *     after register      the same sha256 registers to the same blob (ON CONFLICT, :217-219) and adds nothing to the
 *                         quota (QUOTA:same_content, :146-149): a file is never counted twice;
 *     after upload        confirm finds the object (CONFIRM:exists) or answers object_missing -> upload again;
 *     after confirm       the blob is uploaded; the row attaches it next pass (or, if the server fenced it after 24 h,
 *                         register answers a new blob);
 *     after the row       re-sent with the same content_hash -> unchanged -> recorded.
 * - Attachments turned off mid-pass: the next register or upsert answers files_off; nothing more is sent this pass,
 *   nothing is recorded for that call, every local file record is forgotten; blobs registered and not attached are
 *   fenced by the server's claim after 24 h. A release switch turned off (feature_off) stops the step and keeps the
 *   records.
 * - Isolation: one pass at a time (runner R5); the server serialises registers on the settings row (LOCK:register).
 */
import { createHash } from "crypto";
import type { CallResult, CloudClient } from "./cloudClient";
import { contentHash, type JsonValue } from "./jcs";
import { cleanText } from "./projection";
import { cutCodePoints } from "./messageProjection";
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as filesDb from "../db/cloudSyncFilesDb";
import type { AttachmentMeta, FileAnswer, FileCandidate, FileKind } from "../db/cloudSyncFilesDb";

/**
 * The owner's rule (row 6eb1ea41): every file type up to 50 MB except audio and video. The server has only the 50 MB
 * cap, so the type rule lives here. A type is skipped when its MIME type starts with one of `mimePrefixes`, or when it
 * has no specific MIME type (missing or application/octet-stream) and its name ends with one of `extensions`.
 */
export const SKIPPED_FILE_TYPES = {
  mimePrefixes: ["audio/", "video/"],
  extensions: [
    ".aac", ".aif", ".aiff", ".amr", ".caf", ".flac", ".m4a", ".mp3", ".oga", ".ogg", ".opus", ".wav", ".wma",
    ".3gp", ".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm", ".wmv",
  ],
} as const;

/** The bucket's and the register's cap (cloud-deal-files 52428800, 20261112190000:360; CAP:blob 20261221110000:209). */
export const MAX_FILE_BYTES = 52_428_800;
export const FILES_PER_PASS = 25;
export const FILE_BYTES_PER_PASS = 200 * 1024 * 1024;
/** The server's text cap (char_length(text_content) > 200000 is invalid, 20261221110000:288). */
export const TEXT_MAX_CODE_POINTS = 200_000;
export const FILENAME_MAX_CODE_POINTS = 1_000;
export const MIME_MAX_CODE_POINTS = 255;
export const FILE_ROWS_PER_CALL = 25;
/** Under the server's 16 MB batch cap (CAP:bytes:files, :255). */
export const FILE_CALL_MAX_BYTES = 12 * 1024 * 1024;
/** After a gate refusal (feature_off, files_off, too_many_pending): no file step before this much time. */
export const FILES_RETRY_MS = 15 * 60 * 1000;
/** Refusals that end the step for this pass (and start the FILES_RETRY_MS wait). */
export const FILE_STEP_STOP_CODES = ["feature_off", "files_off", "too_many_pending"] as const;
/** Content types sent to storage as they are; any other type is stored as application/octet-stream. */
export const UPLOAD_CONTENT_TYPES = [
  "application/pdf",
  "image/jpeg",
  "image/png",
  "image/gif",
  "image/heic",
  "image/webp",
  "text/plain",
  "text/csv",
  "application/msword",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/vnd.ms-excel",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
] as const;

export function isSkippedType(mimeType: string | null, filename: string | null): boolean {
  const mime = (mimeType ?? "").trim().toLowerCase();
  if (SKIPPED_FILE_TYPES.mimePrefixes.some((p) => mime.startsWith(p))) return true;
  if (mime !== "" && mime !== "application/octet-stream") return false;
  const name = (filename ?? "").trim().toLowerCase();
  return SKIPPED_FILE_TYPES.extensions.some((e) => name.endsWith(e));
}

export function uploadContentType(mimeType: string | null): string {
  const mime = (mimeType ?? "").trim().toLowerCase();
  return (UPLOAD_CONTENT_TYPES as readonly string[]).includes(mime) ? mime : "application/octet-stream";
}

/** What the file step needs from outside: the stored file and the storage upload. Codes only, never a message. */
export interface FileIo {
  /** Plaintext size of a stored file, or null when it cannot be read. */
  stat(storagePath: string): Promise<{ size: number } | null>;
  /** The whole plaintext of a stored file (throws when it cannot be read). */
  read(storagePath: string): Promise<Buffer>;
  /** One storage object write with upsert false: "ok", "exists" (an object is already there), or a failure code. */
  upload(objectPath: string, bytes: Buffer, contentType: string): Promise<"ok" | "exists" | { failed: string }>;
}

export interface FileStepLog {
  info(message: string, meta?: Record<string, unknown>): void;
  warn(message: string, meta?: Record<string, unknown>): void;
}

export interface FileStepDeps {
  db: SqlDb;
  client: CloudClient;
  io: FileIo;
  projectRef: string;
  userId: string;
  installId: string;
  /** The last state answer's storage.over_quota. */
  overQuota: boolean;
  now: () => Date;
  /** Throws to stop the pass (session or user changed). Called before every server call and upload. */
  guard: () => void;
  /** The pass's shared stop codes (wrong_account, not_entitled, install_removed, computer_not_active). Throws. */
  stopOn: (res: CallResult) => void;
  log: FileStepLog;
}

export interface FileStepSummary {
  /** Files looked at this pass. */
  considered: number;
  /** Rows the server answered (saved or rejected) and that were recorded. */
  recorded: number;
  /** Bytes uploaded this pass. */
  uploadedBytes: number;
  /** The refusal or failure that ended the step early, or null. */
  stopped: string | null;
  /** Files were left for a later pass because the per-pass budget was used up. */
  budgetExhausted: boolean;
}

const shortId = (id: string) => id.slice(0, 8);

class StopStep extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

interface PreparedRow {
  candidate: FileCandidate;
  fingerprint: string;
  hash: string;
  payload: { [key: string]: JsonValue };
}

function textOf(raw: string | null): { text: string | null; state: "extracted" | "empty" | "not_extracted" } {
  if (raw === null || raw === undefined) return { text: null, state: "not_extracted" };
  const cleaned = cleanText(raw) ?? "";
  if (cleaned.trim().length === 0) return { text: null, state: "empty" };
  return { text: cutCodePoints(cleaned, TEXT_MAX_CODE_POINTS), state: "extracted" };
}

function cleanField(value: string | null, max: number): string | null {
  const c = cleanText(value);
  if (c === null || c.trim().length === 0) return null;
  return cutCodePoints(c, max);
}

/** The kind this computer would send now, from metadata only (no file read). */
export function desiredKind(a: AttachmentMeta, overQuota: boolean): FileKind | "skip" {
  if (isSkippedType(a.mime_type, a.filename)) return "skip";
  if (!a.has_path) return "no_local_file";
  if (typeof a.file_size_bytes === "number" && a.file_size_bytes > MAX_FILE_BYTES) return "too_large";
  return overQuota ? "quota_exceeded" : "blob";
}

/** The row sent to cloud_upsert_files, its content hash over exactly what is sent (JCS). */
export function buildRow(
  c: FileCandidate,
  kind: FileKind,
  blob: { sha256: string; size: number } | null,
  rawText: string | null,
): { hash: string; payload: { [key: string]: JsonValue } } {
  const a = c.attachment;
  const text = textOf(rawText);
  const body: { [key: string]: JsonValue } = {
    local_id: a.id,
    message_channel_kind: c.channelKind,
    message_local_id: c.wireId,
    filename: cleanField(a.filename, FILENAME_MAX_CODE_POINTS) ?? "attachment",
    mime_type: cleanField(a.mime_type, MIME_MAX_CODE_POINTS),
    size_bytes: blob ? blob.size : typeof a.file_size_bytes === "number" && a.file_size_bytes >= 0 ? a.file_size_bytes : null,
    not_saved_reason: kind === "blob" ? null : kind,
    blob_sha256: kind === "blob" && blob ? blob.sha256 : null,
    text_content: text.text,
    text_state: text.state,
  };
  const hash = contentHash({ v: filesDb.FILE_HASH_VERSION, row: body });
  return { hash, payload: { ...body, content_hash: hash } };
}

/** Runs the file step once. Throws only the pass's own stops (guard, stopOn). */
export async function syncFiles(deps: FileStepDeps): Promise<FileStepSummary> {
  const summary: FileStepSummary = { considered: 0, recorded: 0, uploadedBytes: 0, stopped: null, budgetExhausted: false };
  const { db, client, io, log } = deps;
  const candidates = filesDb.selectFileCandidates(db, deps.projectRef, deps.userId, (a) => desiredKind(a, deps.overQuota));
  if (candidates.length === 0) return summary;

  const prepared: PreparedRow[] = [];
  const localRejects: FileAnswer[] = [];
  let quotaHit = deps.overQuota;
  let bytesUsed = 0;

  /** A refusal of a register, confirm or upsert: the pass's stops, then the step's. */
  const refusal = (res: CallResult): void => {
    deps.stopOn(res);
    if (res.kind === "transport") throw new StopStep(res.code);
    if (res.kind === "refused" && (FILE_STEP_STOP_CODES as readonly string[]).includes(res.code)) throw new StopStep(res.code);
  };

  /** Bytes online for one file: its blob, or the kind it goes as instead. */
  const putBytes = async (c: FileCandidate, storagePath: string): Promise<{ kind: FileKind; blob: { sha256: string; size: number } | null } | { reject: string } | "later"> => {
    const st = await io.stat(storagePath);
    if (!st) return { kind: "no_local_file", blob: null };
    if (st.size > MAX_FILE_BYTES) return { kind: "too_large", blob: null };
    if (bytesUsed > 0 && bytesUsed + st.size > FILE_BYTES_PER_PASS) {
      summary.budgetExhausted = true;
      return "later";
    }
    let bytes: Buffer;
    try {
      bytes = await io.read(storagePath);
    } catch {
      log.warn("[CloudSync] Attachment not readable", { code: "read_failed", att: shortId(c.attachment.id) });
      return { kind: "no_local_file", blob: null };
    }
    if (bytes.length > MAX_FILE_BYTES) return { kind: "too_large", blob: null };
    bytesUsed += bytes.length;
    const sha256 = createHash("sha256").update(bytes).digest("hex");
    deps.guard();
    const reg = await client.registerBlob(deps.userId, deps.installId, sha256, bytes.length, cleanField(c.attachment.mime_type, MIME_MAX_CODE_POINTS));
    if (reg.kind !== "ok") {
      refusal(reg);
      const code = reg.kind === "refused" ? reg.code : "unknown";
      if (code === "quota_exceeded") {
        quotaHit = true;
        return { kind: "quota_exceeded", blob: null };
      }
      if (code === "too_large") return { kind: "too_large", blob: null };
      return { reject: code };
    }
    const blobId = typeof reg.body.blob_id === "string" ? reg.body.blob_id : null;
    const objectPath = typeof reg.body.storage_path === "string" ? reg.body.storage_path : null;
    if (!blobId || !objectPath) throw new StopStep("no_envelope");
    if (reg.body.state === "uploaded") return { kind: "blob", blob: { sha256, size: bytes.length } };
    const confirm = async (): Promise<CallResult> => {
      deps.guard();
      return client.confirmBlob(deps.userId, deps.installId, blobId);
    };
    let conf = await confirm();
    if (conf.kind === "refused" && conf.code === "object_missing") {
      deps.guard();
      const up = await io.upload(objectPath, bytes, uploadContentType(c.attachment.mime_type));
      if (typeof up === "object") throw new StopStep(up.failed);
      if (up === "ok") summary.uploadedBytes += bytes.length;
      conf = await confirm();
    }
    if (conf.kind === "ok" && conf.body.state === "uploaded") return { kind: "blob", blob: { sha256, size: bytes.length } };
    refusal(conf);
    return { reject: conf.kind === "refused" ? conf.code : "unknown" };
  };

  /** Refusals recorded against the file (not tried again until it changes); any other one is tried next pass. */
  const keepsUntilChanged = (code: string): boolean => code === "size_mismatch" || code === "invalid_input";

  try {
    for (const c of candidates) {
      if (summary.considered >= FILES_PER_PASS) {
        summary.budgetExhausted = true;
        break;
      }
      const want = desiredKind(c.attachment, deps.overQuota) as FileKind;
      const fp = filesDb.fingerprint(c, want);
      const body = filesDb.readAttachmentBody(db, c.attachment.id);
      if (!body) continue;
      let kind: FileKind = want === "blob" && quotaHit ? "quota_exceeded" : want;
      let blob: { sha256: string; size: number } | null = null;
      if (kind === "blob") {
        const got = await putBytes(c, body.storage_path ?? "");
        if (got === "later") break;
        if ("reject" in got) {
          summary.considered++;
          log.warn("[CloudSync] Attachment not saved", { code: got.reject, att: shortId(c.attachment.id) });
          if (keepsUntilChanged(got.reject)) localRejects.push({ localId: c.attachment.id, transactionId: c.transactionId, cloudDealId: c.cloudDealId, fingerprint: fp, saved: null, reason: got.reject });
          continue;
        }
        kind = got.kind;
        blob = got.blob;
      }
      summary.considered++;
      // A quota refusal is retried once there is room (its own fingerprint kind); any other outcome waits for a change.
      const recordedKind: FileKind = kind === "quota_exceeded" ? "quota_exceeded" : want;
      const row = buildRow(c, kind, blob, body.text_content);
      prepared.push({ candidate: c, fingerprint: filesDb.fingerprint(c, recordedKind), hash: row.hash, payload: row.payload });
    }
  } catch (error) {
    if (!(error instanceof StopStep)) throw error;
    summary.stopped = error.code;
  }

  // Rows already built still go after a too_many_pending refusal (each was decided before it). After a gate refusal
  // or a transport failure they are not sent: the server would refuse them too, or the link is down.
  const sendBuilt = summary.stopped === null || summary.stopped === "too_many_pending";
  if (localRejects.length > 0) {
    filesDb.recordFileAnswer(db, deps.projectRef, deps.userId, localRejects, deps.now());
    summary.recorded += localRejects.length;
  }
  if (sendBuilt) {
    try {
      await sendRows(deps, prepared, summary);
    } catch (error) {
      if (!(error instanceof StopStep)) throw error;
      summary.stopped = error.code;
    }
  }
  if (summary.stopped === "files_off") filesDb.forgetFileRecords(db, deps.projectRef, deps.userId);
  log.info("[CloudSync] Attachments step", {
    considered: summary.considered,
    recorded: summary.recorded,
    uploaded_bytes: summary.uploadedBytes,
    code: summary.stopped,
    budget: summary.budgetExhausted,
  });
  return summary;
}

async function sendRows(deps: FileStepDeps, prepared: PreparedRow[], summary: FileStepSummary): Promise<void> {
  const byDeal = new Map<string, PreparedRow[]>();
  for (const p of prepared) {
    const list = byDeal.get(p.candidate.cloudDealId) ?? [];
    list.push(p);
    byDeal.set(p.candidate.cloudDealId, list);
  }
  for (const [cloudDealId, rows] of byDeal) {
    for (const chunk of chunks(rows)) {
      deps.guard();
      const res = await deps.client.upsertFiles(deps.userId, deps.installId, cloudDealId, chunk.map((p) => p.payload));
      deps.stopOn(res);
      if (res.kind === "transport") throw new StopStep(res.code);
      if (res.kind === "refused") {
        if ((FILE_STEP_STOP_CODES as readonly string[]).includes(res.code)) throw new StopStep(res.code);
        // not_found (the deal is gone online), invalid_input, batch_too_large: nothing recorded, the next pass decides.
        deps.log.warn("[CloudSync] Attachments not saved", { code: res.code, rows: chunk.length });
        break;
      }
      const byLocal = new Map<string, Record<string, unknown>>();
      for (const r of Array.isArray(res.body.results) ? (res.body.results as Array<Record<string, unknown>>) : []) {
        if (r && typeof r === "object" && typeof r.local_id === "string") byLocal.set(r.local_id, r);
      }
      const answers: FileAnswer[] = [];
      for (const p of chunk) {
        const c = p.candidate;
        const r = byLocal.get(c.attachment.id);
        const status = typeof r?.status === "string" ? r.status : "missing";
        const base = { localId: c.attachment.id, transactionId: c.transactionId, cloudDealId: c.cloudDealId, fingerprint: p.fingerprint };
        if ((status === "applied" || status === "unchanged") && r?.content_hash === p.hash && typeof r?.cloud_id === "string") {
          answers.push({ ...base, saved: { cloudId: r.cloud_id, hash: p.hash, version: typeof r.version === "number" ? r.version : null }, reason: null });
          continue;
        }
        const reason = typeof r?.reason === "string" ? r.reason : status;
        deps.log.warn("[CloudSync] Attachment not saved", { code: reason.slice(0, 64), att: shortId(c.attachment.id) });
        // parent_missing and invalid_value wait for a change; blob_unavailable and anything unknown are tried again.
        if (status === "rejected" && (reason === "parent_missing" || reason === "invalid_value")) {
          answers.push({ ...base, saved: null, reason });
        }
      }
      if (answers.length > 0) {
        filesDb.recordFileAnswer(deps.db, deps.projectRef, deps.userId, answers, deps.now());
        summary.recorded += answers.length;
      }
    }
  }
}

function* chunks(rows: PreparedRow[]): Generator<PreparedRow[]> {
  let cur: PreparedRow[] = [];
  let bytes = 2;
  for (const p of rows) {
    const n = Buffer.byteLength(JSON.stringify(p.payload), "utf8") + 1;
    if (cur.length > 0 && (cur.length >= FILE_ROWS_PER_CALL || bytes + n > FILE_CALL_MAX_BYTES)) {
      yield cur;
      cur = [];
      bytes = 2;
    }
    cur.push(p);
    bytes += n;
  }
  if (cur.length > 0) yield cur;
}
