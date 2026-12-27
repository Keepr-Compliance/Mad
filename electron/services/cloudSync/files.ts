/**
 * Keepr Cloud: the attachments of uploaded emails and texts go up — BACKLOG-4275 PR-5.
 *
 * One step of the upload pass (runner.ts), after the deals, messages and todos. For each attachment of a message the
 * server holds on a deal (cloudSyncFilesDb.selectFileCandidates), at most FILES_PER_PASS files and FILE_BYTES_PER_PASS
 * bytes per pass:
 *   audio or video                        skipped: no row, no call. By type and name before any read
 *                                         (isSkippedType); by content after the read (sniffAudioVideo, only when the
 *                                         type or name does not already say document or image), recorded under the rule
 *                                         version so the file is not read again until it or the rule changes;
 *   bytes already online for the row      the row is sent with the same blob_sha256 (no read, no register): NEVER a
 *                                         row that drops a saved blob (see SAVED BLOBS below);
 *   no stored path on this computer       a row with not_saved_reason no_local_file;
 *   a stored path whose file is gone      no row (an earlier upload may be online): tried again after the back-off;
 *   larger than MAX_FILE_BYTES            a row with not_saved_reason too_large;
 *   0 bytes                               a row with no blob and no reason (register refuses size 0, :206-208);
 *   otherwise (over the limit or not)                                 the plaintext is read (one open handle: size and bytes from it, decrypted, in
 *                                         memory), hashed (sha256 of the plaintext, never of the sealed file) and
 *                                         registered (cloud_register_blob); new|pending -> confirm; object_missing ->
 *                                         upload (upsert false, to the server's storage_path) -> confirm. Only a real
 *                                         quota_exceeded ANSWER from register makes a quota_exceeded row (the same
 *                                         content adds nothing, so a file already online answers "uploaded").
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
 * it, after which the file registers again when there is room (HELD FILES).
 *
 * HELD FILES (cloudSyncFilesDb, HELD): files refused for the storage limit, or taken away online after the limit was
 * lowered. After the new and the changed files of a pass, newest message first, each that fits the room left (the state
 * answer's quota less counted, less what this pass registered) goes up again. Its real size decides, taken by opening
 * the file, before anything is read; a size once learned is kept in the record. Only the pass limits hold back a file
 * that fits. Register stays the judge. Files that do not fit are left alone, except HELD_TRIES_PER_DAY tries a day in
 * all, longest untried first: a file whose bytes are online after all (a lost answer, the same content in another
 * message) is found that way.
 *
 * Refusals (no retry storm): feature_off, files_off, too_many_pending, impersonating -> the step stops for this pass and
 * the runner waits FILES_RETRY_MS (files_off also forgets every local file record, so a later turn-on sends them again);
 * quota_exceeded -> that file goes as a quota_exceeded row and is held; not_entitled,
 * install_removed, computer_not_active, wrong_account -> the pass's own stop (stopOn); a transport failure of a call ->
 * the step stops for this pass. A failure of ONE file (it cannot be read, its upload failed or timed out, its row was
 * answered parent_missing or blob_unavailable) is recorded against that file with a back-off
 * (cloudSyncFilesDb.fileRetryDelayMs) and the step moves on; two upload failures in a row stop the step for the pass.
 * Logs carry codes and 8-character ids only: never a file name, a path, a hash or text.
 *
 * ACID
 * - Atomic units: one server call (one transaction); one storage object write (all or nothing); one local transaction
 *   per cloud_upsert_files answer or per local decision (recordFileAnswer, recordHeldSize, noteHeldTry). No transaction
 *   spans them; every gap is closed by a later pass or by the server's hourly job.
 * - A try of a held file is counted before the file is read: a crash in between costs a try, never an extra read. A size
 *   learned and not recorded is learned again by the next opening.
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
import type { StorageState } from "./stateReader";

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

/** Names that identify a document or image (the content check is not run for them). `.ts` is deliberately absent. */
export const NON_MEDIA_EXTENSIONS = [
  ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".rtf", ".txt", ".csv", ".tsv", ".json", ".xml", ".html",
  ".htm", ".eml", ".msg", ".zip", ".jpg", ".jpeg", ".png", ".gif", ".heic", ".heif", ".webp", ".tif", ".tiff", ".bmp",
  ".avif", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".raf", ".rw2", ".pages", ".numbers", ".key",
] as const;

function knownNonMediaMime(mime: string): boolean {
  return (SKIPPED_FILE_TYPES.nonMediaMimes as readonly string[]).includes(mime) || SKIPPED_FILE_TYPES.nonMediaMimePrefixes.some((p) => mime.startsWith(p));
}

/** The type or the name already says document or image: the content check is not run (its verdict could only be wrong). */
export function isKnownNonMedia(mimeType: string | null, filename: string | null): boolean {
  const mime = (mimeType ?? "").trim().toLowerCase();
  if (knownNonMediaMime(mime)) return true;
  const name = (filename ?? "").trim().toLowerCase();
  return NON_MEDIA_EXTENSIONS.some((e) => name.endsWith(e));
}

export function isSkippedType(mimeType: string | null, filename: string | null): boolean {
  const mime = (mimeType ?? "").trim().toLowerCase();
  if (SKIPPED_FILE_TYPES.mimePrefixes.some((p) => mime.startsWith(p))) return true;
  if ((SKIPPED_FILE_TYPES.mimeTypes as readonly string[]).includes(mime)) return true;
  if (knownNonMediaMime(mime)) return false;
  const name = (filename ?? "").trim().toLowerCase();
  return SKIPPED_FILE_TYPES.extensions.some((e) => name.endsWith(e));
}

/**
 * ISO-BMFF major or compatible brands of audio and video (an allowlist: any other brand, HEIC/AVIF/CR3 photos and JPEG
 * 2000 among them, is not audio/video).
 */
export const AV_FTYP_BRANDS = [
  "isom", "iso2", "iso3", "iso4", "iso5", "iso6", "mp41", "mp42", "mp71", "avc1", "M4V ", "M4VH", "M4VP", "M4A ", "M4B ",
  "M4P ", "qt  ", "f4v ", "f4a ", "f4b ", "f4p ", "dash", "msnv", "MSNV", "NDAS", "mmp4", "XAVC", "MQT ",
] as const;

/** ISO-BMFF major brands of still images (HEIC/HEIF, AVIF, JPEG 2000, Canon CR3). */
export const STILL_FTYP_BRANDS = ["heic", "heix", "heim", "heis", "hevc", "hevx", "mif1", "msf1", "avif", "avis", "jp2 ", "jpx ", "jpm ", "crx "] as const;

const MPEG_BITRATES: Record<string, number[]> = {
  "1-1": [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
  "1-2": [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
  "1-3": [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
  "2-1": [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
  "2-2": [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
  "2-3": [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
};
const MPEG_RATES: Record<number, number[]> = { 3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000] };

/** The length of an MPEG audio frame whose header starts at `i`, or 0 when it is not a valid header. */
function mpegFrameLength(b: Buffer, i: number): number {
  if (i + 4 > b.length || b[i] !== 0xff || (b[i + 1] & 0xe0) !== 0xe0) return 0;
  const version = (b[i + 1] >> 3) & 3; // 0 = 2.5, 1 = reserved, 2 = 2, 3 = 1
  const layer = (b[i + 1] >> 1) & 3; // 1 = III, 2 = II, 3 = I, 0 = reserved
  const bitrateIndex = b[i + 2] >> 4;
  const rateIndex = (b[i + 2] >> 2) & 3;
  if (version === 1 || layer === 0 || bitrateIndex === 0 || bitrateIndex === 15 || rateIndex === 3) return 0;
  const layerNo = 4 - layer;
  const kbps = MPEG_BITRATES[`${version === 3 ? 1 : 2}-${layerNo}`][bitrateIndex];
  const rate = MPEG_RATES[version][rateIndex];
  const pad = (b[i + 2] >> 1) & 1;
  if (layerNo === 1) return Math.floor((12 * kbps * 1000) / rate + pad) * 4;
  if (layerNo === 3 && version !== 3) return Math.floor((72 * kbps * 1000) / rate) + pad;
  return Math.floor((144 * kbps * 1000) / rate) + pad;
}

/** The length of an AAC ADTS frame at `i`, or 0. */
function adtsFrameLength(b: Buffer, i: number): number {
  if (i + 7 > b.length || b[i] !== 0xff || (b[i + 1] & 0xf6) !== 0xf0) return 0;
  if (((b[i + 2] >> 2) & 0xf) > 12) return 0; // sampling frequency index
  const len = ((b[i + 3] & 0x03) << 11) | (b[i + 4] << 3) | (b[i + 5] >> 5);
  return len >= 7 ? len : 0;
}

/** Two consecutive valid frames: the first header, and another one exactly where its length says. */
function twoFrames(b: Buffer, lengthAt: (b: Buffer, i: number) => number): boolean {
  const n = lengthAt(b, 0);
  return n > 0 && lengthAt(b, n) > 0;
}

/**
 * Transport-stream packets of `size` bytes (sync at `offset`): five syncs, a valid header on each, and the continuity
 * counter of each PID that carries a payload stepping by one (text that happens to hold 'G' every 188 bytes repeats the
 * same "counter").
 */
function tsPackets(b: Buffer, size: number, offset: number): boolean {
  if (b.length < offset + size * 4 + 4) return false;
  const lastCounter = new Map<number, number>();
  for (let k = 0; k < 5; k++) {
    const i = offset + k * size;
    if (b[i] !== 0x47) return false;
    if ((b[i + 1] & 0x80) !== 0) return false; // transport error indicator
    const afc = (b[i + 3] >> 4) & 3;
    if (afc === 0) return false; // adaptation field control 00 is reserved
    if (afc === 2 && b[i + 4] !== 183) return false; // adaptation field only: it fills the 188-byte packet
    if (afc === 3 && b[i + 4] > 182) return false; // adaptation field and payload
    if (afc & 1) {
      const pid = ((b[i + 1] & 0x1f) << 8) | b[i + 2];
      const cc = b[i + 3] & 0x0f;
      const prev = lastCounter.get(pid);
      if (prev !== undefined && cc !== ((prev + 1) & 0x0f)) return false;
      lastCounter.set(pid, cc);
    }
  }
  return true;
}

/** True when the first bytes are a common audio or video container, each by a structural check (not one magic). */
export function sniffAudioVideo(b: Buffer): boolean {
  const ascii = (from: number, to: number) => (b.length >= to ? b.toString("latin1", from, to) : "");
  const be32 = (i: number) => (b.length >= i + 4 ? b.readUInt32BE(i) : -1);
  if (ascii(4, 8) === "ftyp") {
    const size = be32(0);
    if (size < 16 || size > 4096) return false;
    const isAv = (x: string) => (AV_FTYP_BRANDS as readonly string[]).includes(x) || /^3g[p2]/.test(x);
    const major = ascii(8, 12);
    if (isAv(major)) return true;
    // A still-image major brand decides, whatever it lists as compatible (Canon CR3 lists "isom").
    if ((STILL_FTYP_BRANDS as readonly string[]).includes(major.toLowerCase())) return false;
    const compatible: string[] = [];
    for (let i = 16; i + 4 <= Math.min(size, b.length); i += 4) compatible.push(ascii(i, i + 4));
    return compatible.some(isAv);
  }
  if (b.length >= 4 && b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3) return true; // EBML: Matroska, WebM
  if (ascii(0, 4) === "RIFF" && ["AVI ", "WAVE", "RMID"].includes(ascii(8, 12))) return true; // not WEBP
  if (ascii(0, 4) === "FORM" && ["AIFF", "AIFC"].includes(ascii(8, 12))) return true;
  if (ascii(0, 4) === "OggS" && b.length > 5 && b[4] === 0) return true; // stream structure version 0
  if (ascii(0, 4) === "fLaC" && b.length > 4 && (b[4] & 0x7f) === 0) return true; // first block is STREAMINFO
  if (ascii(0, 4) === "caff" && be32(4) >>> 16 === 1) return true; // version 1
  if (ascii(0, 4) === "MThd" && be32(4) === 6) return true;
  if (ascii(0, 4) === ".snd" && be32(4) >= 24) return true;
  if (ascii(0, 3) === "ID3" && b.length >= 10 && [2, 3, 4].includes(b[3]) && b[4] !== 0xff && [6, 7, 8, 9].every((i) => b[i] < 0x80)) return true;
  if (ascii(0, 3) === "FLV" && b.length >= 9 && b[3] === 1 && be32(5) === 9) return true;
  if (ascii(0, 6) === "#!AMR\n" || ascii(0, 9) === "#!AMR-WB\n") return true;
  if (b.length >= 16 && b.toString("hex", 0, 16) === "3026b2758e66cf11a6d900aa0062ce6c") return true; // ASF: WMV, WMA
  if (b.length >= 14 && b[0] === 0 && b[1] === 0 && b[2] === 1 && b[3] === 0xba && (b[4] & 0xc4) === 0x44) return true; // MPEG-2 PS pack
  if (twoFrames(b, mpegFrameLength) || twoFrames(b, adtsFrameLength)) return true; // MP3 / MPEG audio, AAC ADTS
  return tsPackets(b, 188, 0) || tsPackets(b, 192, 4); // MPEG-TS, M2TS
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
/** Held files opened in one pass only to learn that they do not fit. */
export const HELD_OPENS_PER_PASS = 25;
/** After a gate refusal (FILE_STEP_STOP_CODES): no file step before this much time. */
export const FILES_RETRY_MS = 15 * 60 * 1000;
/** Refusals that end the step for this pass (and start the FILES_RETRY_MS wait). */
export const FILE_STEP_STOP_CODES = ["feature_off", "files_off", "too_many_pending", "impersonating"] as const;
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
  /** False while another upload of this user holds the one upload slot (checked before register). */
  uploadSlotFree?(ownerUserId: string): boolean;
  /** Releases the upload slot (sign-out). */
  reset?(): void;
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
  /** Bytes that still fit at the last state answer (storageRoom), or null when it named no numbers. */
  room: number | null;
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
  /** Files whose bytes are only on this computer for want of online storage, after this pass. */
  held?: number;
}

/** The room the state answer leaves: its quota less what it counts (negative when over), or null without numbers. */
export function storageRoom(s: StorageState | undefined): number | null {
  return s && s.quotaBytes !== null && s.countedBytes !== null ? s.quotaBytes - s.countedBytes : null;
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
  /** Kept on the saved record: "quota_exceeded" makes it a held file. */
  savedReason: string | null;
  /** The size read from the file itself, or null when it was not opened. */
  realSize: number | null;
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
  | { kind: FileKind; blob: { sha256: string; size: number } | null; size?: number }
  /** Opened, not read: larger than the room left. */
  | { noRoom: number }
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
  const { candidates, held } = filesDb.selectFileCandidates(db, deps.projectRef, deps.userId, (a) => desiredKind(a, deps.overQuota), deps.now());
  if (candidates.length === 0 && held.length === 0) return summary;
  const heldIds = new Set(held.map((h) => h.attachment.id));
  let room = deps.room;

  const prepared: PreparedRow[] = [];
  let bytesUsed = 0;
  let uploadFailures = 0;

  const record = (rows: FileAnswer[]) => {
    filesDb.recordFileAnswer(db, deps.projectRef, deps.userId, rows, deps.now());
    summary.recorded += rows.length;
    for (const x of rows) if (x.saved?.blobSha) heldIds.delete(x.localId);
  };

  /** A refusal of a register, confirm or upsert: the pass's stops, then the step's. */
  const refusal = (res: CallResult): void => {
    deps.stopOn(res);
    if (res.kind === "transport") throw new StopStep(res.code);
    if (res.kind === "refused" && (FILE_STEP_STOP_CODES as readonly string[]).includes(res.code)) throw new StopStep(res.code);
  };

  /**
   * Bytes online for one file with no saved blob. The buffer is not kept past this call. With `fits`, a file larger than
   * that is not read.
   */
  const putBytes = async (c: FileCandidate, storagePath: string, fits: number | null): Promise<BytesOutcome> => {
    // A stored path whose file cannot be opened: maybe gone for good, maybe for now; either way no row is sent (an
    // earlier upload of it may be online), and the file is tried again after the back-off.
    const file = storagePath ? await io.open(storagePath) : null;
    if (!file) return { fail: "missing" };
    let bytes: Buffer | null = null;
    try {
      if (file.size > MAX_FILE_BYTES) return { kind: "too_large", blob: null };
      if (file.size === 0) return { kind: "empty", blob: null };
      if (fits !== null && file.size > fits) return { noRoom: file.size };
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
    if (!isKnownNonMedia(c.attachment.mime_type, c.attachment.filename) && sniffAudioVideo(bytes)) return { reject: filesDb.AUDIO_VIDEO_REASON };
    const sha256 = createHash("sha256").update(bytes).digest("hex");
    const size = bytes.length;
    // No register while the upload slot is taken: a busy file leaves no pending blob behind.
    if (io.uploadSlotFree && !io.uploadSlotFree(deps.userId)) return { fail: "busy" };
    deps.guard();
    const reg = await client.registerBlob(deps.userId, deps.installId, sha256, size, cleanField(c.attachment.mime_type, MIME_MAX_CODE_POINTS));
    if (reg.kind !== "ok") {
      refusal(reg);
      const code = reg.kind === "refused" ? reg.code : "unknown";
      if (code === "quota_exceeded") {
        if (room !== null) room = Math.min(room, size - 1); // the server counts more than its last state answer said
        // Refused although it seemed to fit: kept as larger than that room, so the same numbers do not try it again.
        return { kind: "quota_exceeded", blob: null, size: fits !== null && size <= fits ? fits + 1 : size };
      }
      if (code === "too_large") return { kind: "too_large", blob: null };
      if (code === "invalid_input") return { reject: code };
      return { later: code };
    }
    const blobId = typeof reg.body.blob_id === "string" ? reg.body.blob_id : null;
    const objectPath = typeof reg.body.storage_path === "string" ? reg.body.storage_path : null;
    if (!blobId || !objectPath) throw new StopStep("no_envelope");
    if (reg.body.state === "new" && room !== null) room -= size;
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

  /** One file, up to its built row. "no_room": opened, larger than `fits`, not read. "stop": nothing more this pass. */
  const takeFile = async (c: FileCandidate, fits: number | null): Promise<"done" | "no_room" | "stop"> => {
    // Fresh: the message is still on this deal, the deal eligible and unmarked, right before the file is read.
    if (!filesDb.stillEligible(db, deps.userId, c.transactionId, `${c.channelKind}|${c.wireId}`)) return "done";
    const body = filesDb.readAttachmentBody(db, c.attachment.id);
    if (!body) return "done";
    const want = desiredKind(c.attachment, deps.overQuota) as FileKind;
    const base = { localId: c.attachment.id, transactionId: c.transactionId, cloudDealId: c.cloudDealId };
    let kind: FileKind;
    let blob: { sha256: string; size: number | null } | null = null;
    let realSize: number | null = null;
    let recordedKind: FileKind;
    if (c.savedBlobSha) {
      // SAVED BLOB: sent again as it is. No read, no register, whatever the quota or this computer's copy says.
      kind = "blob";
      blob = { sha256: c.savedBlobSha, size: null };
      recordedKind = "blob";
    } else {
      // NO SHORTCUT PAST REGISTER. A file with no saved blob may still have one online (an upsert whose answer was
      // lost); a row without a blob would null and fence it (:326-341). So a file this computer can upload is
      // registered whatever the quota says: the same content adds nothing and answers "uploaded" (QUOTA:same_content
      // :146-149), and only a real quota_exceeded ANSWER makes a quota_exceeded row. The rows sent without
      // registering cannot hold a blob online: too_large (metadata > 50 MB; register refuses > 50 MB, CAP:blob :209),
      // no_local_file with no stored path (storage_path is never cleared once set: no writer of storage_path = NULL
      // in electron/, so this computer never had bytes to upload for it), 0 bytes (register refuses size 0, :206-208).
      kind = want === "quota_exceeded" ? "blob" : want;
      if (kind === "blob") {
        const got = await putBytes(c, body.storage_path ?? "", fits);
        if ("noRoom" in got) {
          filesDb.recordHeldSize(db, deps.projectRef, deps.userId, c.attachment.id, got.noRoom);
          return "no_room";
        }
        if ("later" in got) {
          if (got.later === null) return "stop"; // byte budget
          summary.considered++;
          log.warn("[CloudSync] Attachment not saved", { code: got.later.slice(0, 64), att: shortId(c.attachment.id) });
          return "done";
        }
        if ("reject" in got) {
          summary.considered++;
          log.warn("[CloudSync] Attachment not saved", { code: got.reject, att: shortId(c.attachment.id) });
          record([{ ...base, fingerprint: filesDb.fingerprint(c, want), saved: null, reason: got.reject }]);
          return "done";
        }
        if ("fail" in got) {
          summary.considered++;
          record([{ ...base, fingerprint: filesDb.fingerprint(c, want), saved: null, failed: { attempts: c.attempts + 1, keepBlobSha: null }, reason: got.fail }]);
          return summary.stopped !== null ? "stop" : "done";
        }
        kind = got.kind;
        blob = got.blob;
        realSize = got.size ?? null;
      }
      // A quota refusal makes a held file (its own fingerprint kind); bytes saved are "blob" whatever the
      // state said; any other outcome waits for a change.
      recordedKind = kind === "quota_exceeded" || kind === "blob" ? kind : want;
    }
    summary.considered++;
    const row = buildRow(c, kind, blob, body.text_content);
    prepared.push({
      candidate: c,
      fingerprint: filesDb.fingerprint(c, recordedKind),
      hash: row.hash,
      blobSha: kind === "blob" && blob ? blob.sha256 : null,
      savedReason: kind === "quota_exceeded" ? "quota_exceeded" : null,
      realSize,
      payload: row.payload,
    });
    return "done";
  };

  const placeLeft = (): boolean => {
    if (summary.considered < FILES_PER_PASS) return true;
    summary.budgetExhausted = true;
    return false;
  };

  /** New and changed files first, then the held ones that fit, then the day's tries of those that do not. */
  const takeAll = async (): Promise<void> => {
    for (const c of candidates) {
      if (!placeLeft()) return;
      if ((await takeFile(c, null)) === "stop") return;
    }
    const selection = new Map<string, Set<string>>();
    const taken = new Set<string>();
    let opens = 0;
    for (const h of held) {
      if (room === null || room <= 0) break;
      const localSize = h.attachment.file_size_bytes;
      const size = h.knownSize ?? localSize;
      const seemsToFit = typeof size === "number" && size > 0 && size <= room;
      // A size learned here is the file's own; the row's size, or none, is checked by opening the file.
      if (!seemsToFit && (h.knownSize !== null || opens >= HELD_OPENS_PER_PASS)) continue;
      if (!placeLeft()) return;
      const c = filesDb.pickHeld(db, deps.userId, h, selection);
      if (!c) continue;
      const got = await takeFile(c, room);
      if (got === "stop") return;
      if (got === "no_room") opens++;
      else taken.add(h.attachment.id);
    }
    let tries = filesDb.heldTriesLeft(db, deps.projectRef, deps.userId, deps.now());
    const now = deps.now().getTime();
    // Not tried for a day (a time that is not in the past day is unreadable or from a clock since set back).
    const due = held.filter((h) => !taken.has(h.attachment.id) && !(now - h.lastAt >= 0 && now - h.lastAt < filesDb.HELD_TRY_INTERVAL_MS));
    due.sort((x, y) => x.lastAt - y.lastAt || (x.attachment.id < y.attachment.id ? -1 : 1));
    for (const h of due) {
      if (tries <= 0 || !placeLeft()) return;
      const c = filesDb.pickHeld(db, deps.userId, h, selection);
      if (!c) continue;
      tries--;
      filesDb.noteHeldTry(db, deps.projectRef, deps.userId, h.attachment.id, deps.now());
      if ((await takeFile(c, null)) === "stop") return;
    }
  };

  try {
    await takeAll();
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
  summary.held = heldIds.size;
  // Held files that stay held are no news: one line a minute for as long as the storage is full would say nothing.
  if (candidates.length === 0 && summary.considered === 0 && summary.stopped === null) return summary;
  log.info("[CloudSync] Attachments step", {
    considered: summary.considered,
    recorded: summary.recorded,
    uploaded_bytes: summary.uploadedBytes,
    code: summary.stopped,
    budget: summary.budgetExhausted,
    held: summary.held,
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
        // A file being checked again waits its back-off (its blob stays remembered): its deal may be gone online, and
        // only the comparison of deals brings that one back.
        const again = live.filter((p) => p.candidate.recheck && res.code === "not_found").map((p) => p.candidate);
        record(
          again.map((c) => ({
            localId: c.attachment.id,
            transactionId: c.transactionId,
            cloudDealId: c.cloudDealId,
            fingerprint: c.rowUnchanged ? filesDb.fingerprint(c, "blob") : filesDb.UNSENT_FINGERPRINT,
            saved: null,
            failed: { attempts: c.attempts + 1, keepBlobSha: c.savedBlobSha },
            reason: res.code,
          })),
        );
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
          answers.push({ ...base, saved: { cloudId: r.cloud_id, hash: p.hash, version: typeof r.version === "number" ? r.version : null, blobSha: p.blobSha }, reason: p.savedReason, size: p.realSize });
          continue;
        }
        const reason = (typeof r?.reason === "string" ? r.reason : status).slice(0, 64);
        deps.log.warn("[CloudSync] Attachment not saved", { code: reason, att: shortId(c.attachment.id) });
        if (status !== "rejected") continue; // missing or unknown: tried again next pass
        // What the server refused is not online: only a row that did not change since it was recorded still is.
        const known = c.rowUnchanged ? p.fingerprint : filesDb.UNSENT_FINGERPRINT;
        if (reason === "invalid_value") {
          answers.push({ ...base, saved: null, reason });
        } else if (reason === "parent_missing") {
          // The link may be missing only briefly: tried again after the back-off; a saved blob stays remembered.
          answers.push({ ...base, fingerprint: known, saved: null, failed: { attempts: c.attempts + 1, keepBlobSha: c.savedBlobSha }, reason });
        } else if (reason === "blob_unavailable") {
          // The server no longer has that blob (the message was removed online and its blobs fenced, or a fence won a
          // race, or the storage limit's trim took it): forget it, with no back-off. A file whose row is online as it is
          // now is held until it fits; any other registers in the next pass, so its name and text go up either way.
          answers.push({ ...base, fingerprint: known, saved: null, failed: { attempts: 0, keepBlobSha: null }, reason });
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
