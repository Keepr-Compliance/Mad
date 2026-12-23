/**
 * Keepr Cloud: the attachments of uploaded emails and texts go up — BACKLOG-4275 PR-5.
 *
 * One step of the upload pass (runner.ts), after the deals, messages and todos. For each attachment of a message the
 * server holds on a deal (cloudSyncFilesDb.selectFileCandidates), at most FILES_PER_PASS files and FILE_BYTES_PER_PASS
 * bytes per pass:
 *   audio or video                        skipped: no row, no call. By type and name before any read
 *                                         (isSkippedType); by content after the read (sniffAudioVideo), recorded so the
 *                                         file is not read again until it changes;
 *   bytes already online for the row      the row is sent with the same blob_sha256 (no read, no register): NEVER a
 *                                         row that drops a saved blob (see SAVED BLOBS below);
 *   no bytes on this computer             a row with not_saved_reason no_local_file;
 *   larger than MAX_FILE_BYTES            a row with not_saved_reason too_large;
 *   0 bytes                               a row with no blob and no reason (register refuses size 0, :206-208);
 *   the account over its storage limit    a row with not_saved_reason quota_exceeded (no register);
 *   otherwise                             the plaintext is read (one open handle: size and bytes from it, decrypted, in
 *                                         memory), hashed (sha256 of the plaintext, never of the sealed file) and
 *                                         registered (cloud_register_blob); new|pending -> confirm; object_missing ->
 *                                         upload (upsert false, to the server's storage_path) -> confirm.
 * Every row carries the text the Mac extracted (cut to TEXT_MAX_CODE_POINTS) and its text_state. Rows go per cloud deal
 * through cloud_upsert_files (deal-keyed, migration 20261221110000 :227-344), at most FILE_ROWS_PER_CALL rows and
 * FILE_CALL_MAX_BYTES per call.
 *
 * ELIGIBILITY: checked with fresh reads (cloudSyncFilesDb.stillEligible) for each file right before it is read, and
 * for each row right before the upsert call that carries it, with no await between that check and the call: a row whose
 * message left the deal (or whose deal changed or became ineligible) while earlier files were read or uploaded is
 * dropped from the call.
 *
 * SAVED BLOBS: the writer nulls blob_id and fences the old blob when a row is applied without it (20261221110000
 * :326-327, :334-341), and the server's erase job then deletes the bytes. The owner's ruling is "over the limit: refuse,
 * never delete". So a file whose record names a saved blob is always sent with that blob, whatever the quota, the state
 * answer or this computer's copy of the file says; only a blob_unavailable answer (the server no longer has it) clears
 * it, after which the file registers again.
 *
 * Refusals (no retry storm): feature_off, files_off, too_many_pending -> the step stops for this pass and the runner
 * waits FILES_RETRY_MS (files_off also forgets every local file record, so a later turn-on sends them again);
 * quota_exceeded -> no more registers this pass, the rest go as quota_exceeded rows (saved blobs kept); not_entitled,
 * install_removed, computer_not_active, wrong_account -> the pass's own stop (stopOn); a transport failure of a call ->
 * the step stops for this pass. A failure of ONE file (it cannot be read, its upload failed or timed out, its row was
 * answered parent_missing or blob_unavailable) is recorded against that file with a back-off
 * (cloudSyncFilesDb.fileRetryDelayMs) and the step moves on; two upload failures in a row stop the step for the pass.
 * Logs carry codes and 8-character ids only: never a file name, a path, a hash or text.
 *
 * ACID
 * - Atomic units: one server call (one transaction); one storage object write (all or nothing); one local transaction
 *   per cloud_upsert_files answer or per local decision (recordFileAnswer). No transaction spans them; every gap is
 *   closed by a later pass or by the server's hourly job.
 * - A record that says SAVED is written only from a cloud_upsert_files answer applied|unchanged with the content_hash
 *   that was sent. Register, upload and confirm write nothing local. A crash or a lost answer anywhere leaves the record
 *   as it was, and the next pass does the same work again:
 *     after register      the same sha256 registers to the same blob (ON CONFLICT, :217-219) and adds nothing to the
 *                         quota (QUOTA:same_content, :146-149): a file is never counted twice;
 *     after upload        confirm finds the object (CONFIRM:exists) or answers object_missing -> upload again;
 *     after confirm       the blob is uploaded; the row attaches it next pass;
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
 * cap, so the type rule lives here, in three layers:
 * 1. MIME: a type starting with one of `mimePrefixes`, or equal to one of `mimeTypes`, is skipped.
 * 2. Name: a name ending with one of `extensions` is skipped unless the MIME type is a known non-audio/video type
 *    (`nonMediaMimes`, or a prefix in `nonMediaMimePrefixes`): a generic, missing or odd MIME type does not save it.
 * 3. Content (sniffAudioVideo): after the read, before any call, the first bytes are checked for the common audio and
 *    video containers. This catches a file with a generic MIME type and no or a wrong name.
 * `.ts` is NOT in `extensions`: it is also the TypeScript source extension. An MPEG transport stream is found by its
 * content (0x47 sync bytes every 188 bytes) instead.
 */
export const SKIPPED_FILE_TYPES = {
  mimePrefixes: ["audio/", "video/"],
  mimeTypes: [
    "application/mp4",
    "application/ogg",
    "application/x-matroska",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "application/dash+xml",
    "application/vnd.rn-realmedia",
    "application/x-shockwave-flash",
    "application/mxf",
  ],
  extensions: [
    ".aac", ".aif", ".aifc", ".aiff", ".amr", ".ape", ".au", ".caf", ".flac", ".m4a", ".m4b", ".m4p", ".m4r", ".mid",
    ".midi", ".mka", ".mp2", ".mp3", ".mpga", ".oga", ".ogg", ".opus", ".ra", ".wav", ".weba", ".wma",
    ".3g2", ".3gp", ".asf", ".avi", ".f4v", ".flv", ".m2ts", ".m2v", ".m3u8", ".m4v", ".mkv", ".mov", ".mp4", ".mpe",
    ".mpeg", ".mpg", ".mts", ".mxf", ".ogv", ".qt", ".rm", ".rmvb", ".vob", ".webm", ".wmv",
  ],
  nonMediaMimes: [
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/rtf",
    "application/json",
    "application/xml",
    "application/zip",
    "message/rfc822",
  ],
  nonMediaMimePrefixes: ["image/", "text/"],
} as const;

export function isSkippedType(mimeType: string | null, filename: string | null): boolean {
  const mime = (mimeType ?? "").trim().toLowerCase();
  if (SKIPPED_FILE_TYPES.mimePrefixes.some((p) => mime.startsWith(p))) return true;
  if ((SKIPPED_FILE_TYPES.mimeTypes as readonly string[]).includes(mime)) return true;
  const knownNonMedia =
    (SKIPPED_FILE_TYPES.nonMediaMimes as readonly string[]).includes(mime) || SKIPPED_FILE_TYPES.nonMediaMimePrefixes.some((p) => mime.startsWith(p));
  if (knownNonMedia) return false;
  const name = (filename ?? "").trim().toLowerCase();
  return SKIPPED_FILE_TYPES.extensions.some((e) => name.endsWith(e));
}

/** ISO-BMFF brands that are still images (HEIC/HEIF/AVIF): `ftyp` with one of these is not audio/video. */
export const IMAGE_FTYP_BRANDS = ["heic", "heix", "heim", "heis", "hevc", "hevx", "mif1", "msf1", "avif", "avis"];

/** True when the first bytes are a common audio or video container. */
export function sniffAudioVideo(b: Buffer): boolean {
  const ascii = (from: number, to: number) => (b.length >= to ? b.toString("latin1", from, to) : "");
  if (ascii(4, 8) === "ftyp") return !IMAGE_FTYP_BRANDS.includes(ascii(8, 12).toLowerCase()); // MP4, MOV, M4A, 3GP
  if (b.length >= 4 && b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3) return true; // Matroska, WebM
  if (ascii(0, 4) === "RIFF" && ["AVI ", "WAVE", "RMID"].includes(ascii(8, 12))) return true; // RIFF AVI, WAV (not WEBP)
  if (ascii(0, 4) === "FORM" && ["AIFF", "AIFC"].includes(ascii(8, 12))) return true;
  if (["OggS", "fLaC", "caff", ".snd", ".RMF", "MThd"].includes(ascii(0, 4))) return true;
  if (ascii(0, 3) === "ID3" || ascii(0, 3) === "FLV" || ascii(0, 5) === "#!AMR") return true;
  if (b.length >= 2 && b[0] === 0xff && (b[1] & 0xe0) === 0xe0) return true; // MPEG audio / AAC ADTS frame sync
  if (b.length >= 4 && b[0] === 0x00 && b[1] === 0x00 && b[2] === 0x01 && (b[3] === 0xba || b[3] === 0xb3)) return true; // MPEG-PS
  if (b.length >= 4 && b[0] === 0x30 && b[1] === 0x26 && b[2] === 0xb2 && b[3] === 0x75) return true; // ASF, WMV, WMA
  if (b.length > 376 && b[0] === 0x47 && b[188] === 0x47 && b[376] === 0x47) return true; // MPEG-TS
  if (b.length > 384 && b[4] === 0x47 && b[196] === 0x47 && b[388] === 0x47) return true; // M2TS (192-byte packets)
  return false;
}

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
/** Upload failures in a row that end the step for this pass (the link is likely down). */
export const UPLOAD_FAILURES_TO_STOP = 2;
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

export function uploadContentType(mimeType: string | null): string {
  const mime = (mimeType ?? "").trim().toLowerCase();
  return (UPLOAD_CONTENT_TYPES as readonly string[]).includes(mime) ? mime : "application/octet-stream";
}

/** One stored file opened once: its plaintext size and bytes come from the same handle. */
export interface OpenedFile {
  size: number;
  read(): Promise<Buffer>;
  close(): Promise<void>;
}

/** What the file step needs from outside: the stored file and the storage upload. Codes only, never a message. */
export interface FileIo {
  /** Opens a stored file, or null when it is not there or cannot be opened. */
  open(storagePath: string): Promise<OpenedFile | null>;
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
  /** Records written this pass (saved, rejected, failed). */
  recorded: number;
  /** Bytes uploaded this pass. */
  uploadedBytes: number;
  /** The refusal or failure that ended the step early, or null. "step_error": an unexpected error (runner.ts). */
  stopped: string | null;
  /** With stopped "step_error": the error's class name (never its message). */
  errorClass?: string;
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
  blobSha: string | null;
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

/** The kind this computer would send now, from metadata only (no file read). A saved blob overrides it (selection). */
export function desiredKind(a: AttachmentMeta, overQuota: boolean): FileKind | "skip" {
  if (isSkippedType(a.mime_type, a.filename)) return "skip";
  if (!a.has_path) return "no_local_file";
  if (typeof a.file_size_bytes === "number" && a.file_size_bytes > MAX_FILE_BYTES) return "too_large";
  return overQuota ? "quota_exceeded" : "blob";
}

/** The row sent to cloud_upsert_files, its content hash over exactly what is sent (JCS). */
export function buildRow(
  c: Pick<FileCandidate, "attachment" | "channelKind" | "wireId">,
  kind: FileKind,
  blob: { sha256: string; size: number | null } | null,
  rawText: string | null,
): { hash: string; payload: { [key: string]: JsonValue } } {
  const a = c.attachment;
  const text = textOf(rawText);
  const localSize = typeof a.file_size_bytes === "number" && a.file_size_bytes >= 0 ? a.file_size_bytes : null;
  const body: { [key: string]: JsonValue } = {
    local_id: a.id,
    message_channel_kind: c.channelKind,
    message_local_id: c.wireId,
    filename: cleanField(a.filename, FILENAME_MAX_CODE_POINTS) ?? "attachment",
    mime_type: cleanField(a.mime_type, MIME_MAX_CODE_POINTS),
    size_bytes: kind === "empty" ? 0 : blob && blob.size !== null ? blob.size : localSize,
    not_saved_reason: kind === "blob" || kind === "empty" ? null : kind,
    blob_sha256: kind === "blob" && blob ? blob.sha256 : null,
    text_content: text.text,
    text_state: text.state,
  };
  const hash = contentHash({ v: filesDb.FILE_HASH_VERSION, row: body });
  return { hash, payload: { ...body, content_hash: hash } };
}

type BytesOutcome =
  | { kind: FileKind; blob: { sha256: string; size: number } | null }
  /** Recorded rejected (not tried again until the attachment changes). */
  | { reject: string }
  /** Recorded failed (tried again after the back-off). */
  | { fail: string }
  /** Left for a later pass with no record (budget, or a refusal tried again next pass). */
  | { later: string | null };

/** Runs the file step once. Throws only the pass's own stops (guard, stopOn) and unexpected errors (runner.ts). */
export async function syncFiles(deps: FileStepDeps): Promise<FileStepSummary> {
  const summary: FileStepSummary = { considered: 0, recorded: 0, uploadedBytes: 0, stopped: null, budgetExhausted: false };
  const { db, client, io, log } = deps;
  const candidates = filesDb.selectFileCandidates(db, deps.projectRef, deps.userId, (a) => desiredKind(a, deps.overQuota), deps.now());
  if (candidates.length === 0) return summary;

  const prepared: PreparedRow[] = [];
  let quotaHit = deps.overQuota;
  let bytesUsed = 0;
  let uploadFailures = 0;

  const record = (rows: FileAnswer[]) => {
    filesDb.recordFileAnswer(db, deps.projectRef, deps.userId, rows, deps.now());
    summary.recorded += rows.length;
  };

  /** A refusal of a register, confirm or upsert: the pass's stops, then the step's. */
  const refusal = (res: CallResult): void => {
    deps.stopOn(res);
    if (res.kind === "transport") throw new StopStep(res.code);
    if (res.kind === "refused" && (FILE_STEP_STOP_CODES as readonly string[]).includes(res.code)) throw new StopStep(res.code);
  };

  /** Bytes online for one file with no saved blob. The buffer is not kept past this call. */
  const putBytes = async (c: FileCandidate, storagePath: string): Promise<BytesOutcome> => {
    const file = storagePath ? await io.open(storagePath) : null;
    if (!file) return { kind: "no_local_file", blob: null };
    let bytes: Buffer | null = null;
    try {
      if (file.size > MAX_FILE_BYTES) return { kind: "too_large", blob: null };
      if (file.size === 0) return { kind: "empty", blob: null };
      if (bytesUsed > 0 && bytesUsed + file.size > FILE_BYTES_PER_PASS) {
        summary.budgetExhausted = true;
        return { later: null };
      }
      try {
        bytes = await file.read();
      } catch {
        log.warn("[CloudSync] Attachment not readable", { code: "read_failed", att: shortId(c.attachment.id) });
        return { fail: "read_failed" };
      }
    } finally {
      await file.close().catch(() => undefined);
    }
    if (bytes.length > MAX_FILE_BYTES) return { kind: "too_large", blob: null };
    if (bytes.length === 0) return { kind: "empty", blob: null };
    bytesUsed += bytes.length;
    if (sniffAudioVideo(bytes)) return { reject: "audio_video" };
    const sha256 = createHash("sha256").update(bytes).digest("hex");
    const size = bytes.length;
    deps.guard();
    const reg = await client.registerBlob(deps.userId, deps.installId, sha256, size, cleanField(c.attachment.mime_type, MIME_MAX_CODE_POINTS));
    if (reg.kind !== "ok") {
      refusal(reg);
      const code = reg.kind === "refused" ? reg.code : "unknown";
      if (code === "quota_exceeded") {
        quotaHit = true;
        return { kind: "quota_exceeded", blob: null };
      }
      if (code === "too_large") return { kind: "too_large", blob: null };
      if (code === "invalid_input") return { reject: code };
      return { later: code };
    }
    const blobId = typeof reg.body.blob_id === "string" ? reg.body.blob_id : null;
    const objectPath = typeof reg.body.storage_path === "string" ? reg.body.storage_path : null;
    if (!blobId || !objectPath) throw new StopStep("no_envelope");
    if (reg.body.state === "uploaded") return { kind: "blob", blob: { sha256, size } };
    const confirm = async (): Promise<CallResult> => {
      deps.guard();
      return client.confirmBlob(deps.userId, deps.installId, blobId);
    };
    let conf = await confirm();
    if (conf.kind === "refused" && conf.code === "object_missing") {
      deps.guard();
      const up = await io.upload(objectPath, bytes, uploadContentType(c.attachment.mime_type));
      bytes = null; // not held past the upload, whatever it answered
      if (typeof up === "object") {
        uploadFailures++;
        log.warn("[CloudSync] Attachment upload failed", { code: up.failed.slice(0, 64), att: shortId(c.attachment.id) });
        if (uploadFailures >= UPLOAD_FAILURES_TO_STOP) {
          summary.stopped = up.failed.slice(0, 64);
          return { fail: up.failed.slice(0, 64) };
        }
        return { fail: up.failed.slice(0, 64) };
      }
      uploadFailures = 0;
      if (up === "ok") summary.uploadedBytes += size;
      conf = await confirm();
    }
    if (conf.kind === "ok" && conf.body.state === "uploaded") return { kind: "blob", blob: { sha256, size } };
    refusal(conf);
    const code = conf.kind === "refused" ? conf.code : "unknown";
    return code === "size_mismatch" ? { reject: code } : { later: code };
  };

  try {
    for (const c of candidates) {
      if (summary.considered >= FILES_PER_PASS) {
        summary.budgetExhausted = true;
        break;
      }
      const key = `${c.channelKind}|${c.wireId}`;
      // Fresh: the message is still on this deal, the deal eligible and unmarked, right before the file is read.
      if (!filesDb.stillEligible(db, deps.userId, c.transactionId, key)) continue;
      const body = filesDb.readAttachmentBody(db, c.attachment.id);
      if (!body) continue;
      const want = desiredKind(c.attachment, deps.overQuota) as FileKind;
      const base = { localId: c.attachment.id, transactionId: c.transactionId, cloudDealId: c.cloudDealId };
      let kind: FileKind;
      let blob: { sha256: string; size: number | null } | null = null;
      let recordedKind: FileKind;
      if (c.savedBlobSha) {
        // SAVED BLOB: sent again as it is. No read, no register, whatever the quota or this computer's copy says.
        kind = "blob";
        blob = { sha256: c.savedBlobSha, size: null };
        recordedKind = "blob";
      } else {
        kind = want === "blob" && quotaHit ? "quota_exceeded" : want;
        if (kind === "blob") {
          const got = await putBytes(c, body.storage_path ?? "");
          if ("later" in got) {
            if (got.later === null) break; // byte budget
            summary.considered++;
            log.warn("[CloudSync] Attachment not saved", { code: got.later.slice(0, 64), att: shortId(c.attachment.id) });
            continue;
          }
          if ("reject" in got) {
            summary.considered++;
            log.warn("[CloudSync] Attachment not saved", { code: got.reject, att: shortId(c.attachment.id) });
            record([{ ...base, fingerprint: filesDb.fingerprint(c, want), saved: null, reason: got.reject }]);
            continue;
          }
          if ("fail" in got) {
            summary.considered++;
            record([{ ...base, fingerprint: filesDb.fingerprint(c, want), saved: null, failed: { attempts: c.attempts + 1, keepBlobSha: null }, reason: got.fail }]);
            if (summary.stopped !== null) break;
            continue;
          }
          kind = got.kind;
          blob = got.blob;
        }
        // A quota refusal is retried once there is room (its own fingerprint kind); any other outcome waits for a change.
        recordedKind = kind === "quota_exceeded" ? "quota_exceeded" : want;
      }
      summary.considered++;
      const row = buildRow(c, kind, blob, body.text_content);
      prepared.push({
        candidate: c,
        fingerprint: filesDb.fingerprint(c, recordedKind),
        hash: row.hash,
        blobSha: kind === "blob" && blob ? blob.sha256 : null,
        payload: row.payload,
      });
    }
  } catch (error) {
    if (!(error instanceof StopStep)) throw error;
    summary.stopped = error.code;
  }

  // Rows already built still go after a too_many_pending refusal or an upload-failure stop (each was decided before
  // it). After a gate refusal or a transport failure of a call they are not sent: the server would refuse them too, or
  // the link is down.
  const sendBuilt = summary.stopped === null || summary.stopped === "too_many_pending" || uploadFailures >= UPLOAD_FAILURES_TO_STOP;
  if (sendBuilt) {
    try {
      await sendRows(deps, prepared, summary, record);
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

async function sendRows(deps: FileStepDeps, prepared: PreparedRow[], summary: FileStepSummary, record: (rows: FileAnswer[]) => void): Promise<void> {
  const byDeal = new Map<string, PreparedRow[]>();
  for (const p of prepared) {
    const list = byDeal.get(p.candidate.cloudDealId) ?? [];
    list.push(p);
    byDeal.set(p.candidate.cloudDealId, list);
  }
  for (const [cloudDealId, rows] of byDeal) {
    for (const chunk of chunks(rows)) {
      // Fresh, synchronous, with no await before the call below: a row whose message left the deal (or whose deal
      // changed or became ineligible) while earlier files were read or uploaded is dropped from this call.
      const selection = new Map<string, Set<string>>();
      const live = chunk.filter((p) =>
        filesDb.stillEligible(deps.db, deps.userId, p.candidate.transactionId, `${p.candidate.channelKind}|${p.candidate.wireId}`, selection),
      );
      if (live.length === 0) continue;
      deps.guard();
      const res = await deps.client.upsertFiles(deps.userId, deps.installId, cloudDealId, live.map((p) => p.payload));
      deps.stopOn(res);
      if (res.kind === "transport") throw new StopStep(res.code);
      if (res.kind === "refused") {
        if ((FILE_STEP_STOP_CODES as readonly string[]).includes(res.code)) throw new StopStep(res.code);
        // not_found (the deal is gone online), invalid_input, batch_too_large: nothing recorded, the next pass decides.
        deps.log.warn("[CloudSync] Attachments not saved", { code: res.code, rows: live.length });
        break;
      }
      const byLocal = new Map<string, Record<string, unknown>>();
      for (const r of Array.isArray(res.body.results) ? (res.body.results as Array<Record<string, unknown>>) : []) {
        if (r && typeof r === "object" && typeof r.local_id === "string") byLocal.set(r.local_id, r);
      }
      const answers: FileAnswer[] = [];
      for (const p of live) {
        const c = p.candidate;
        const r = byLocal.get(c.attachment.id);
        const status = typeof r?.status === "string" ? r.status : "missing";
        const base = { localId: c.attachment.id, transactionId: c.transactionId, cloudDealId: c.cloudDealId, fingerprint: p.fingerprint };
        if ((status === "applied" || status === "unchanged") && r?.content_hash === p.hash && typeof r?.cloud_id === "string") {
          answers.push({ ...base, saved: { cloudId: r.cloud_id, hash: p.hash, version: typeof r.version === "number" ? r.version : null, blobSha: p.blobSha }, reason: null });
          continue;
        }
        const reason = (typeof r?.reason === "string" ? r.reason : status).slice(0, 64);
        deps.log.warn("[CloudSync] Attachment not saved", { code: reason, att: shortId(c.attachment.id) });
        if (status !== "rejected") continue; // missing or unknown: tried again next pass
        if (reason === "invalid_value") {
          answers.push({ ...base, saved: null, reason });
        } else if (reason === "parent_missing") {
          // The link may be missing only briefly: tried again after the back-off; a saved blob stays remembered.
          answers.push({ ...base, saved: null, failed: { attempts: c.attempts + 1, keepBlobSha: c.savedBlobSha }, reason });
        } else if (reason === "blob_unavailable") {
          // The server no longer has that blob: forget it, so the file registers again after the back-off.
          answers.push({ ...base, saved: null, failed: { attempts: c.attempts + 1, keepBlobSha: null }, reason });
        }
      }
      if (answers.length > 0) record(answers);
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
