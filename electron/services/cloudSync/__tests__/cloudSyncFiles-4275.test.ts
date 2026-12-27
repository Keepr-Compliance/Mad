/**
 * @jest-environment node
 *
 * BACKLOG-4275 PR-5 — the attachments of uploaded emails and texts go up (text, and bytes where allowed).
 *
 * Local rows are written with the producers' own statements: emails and texts through helpers/messageFixtures.ts; an
 * email attachment with the statement of attachmentDbService.ts:74 (downloaded) or :219 (metadata only); a text
 * attachment with the statement of syncDbService.ts:316; extracted text with SET_ATTACHMENT_TEXT_IF_NULL_SQL
 * (attachmentTextExtractionSql.ts:201). The server is the FakeServer plus helpers/fakeFiles.ts, whose three functions
 * are transcribed from supabase/migrations/20261221110000_backlog_4275_file_writes.sql (parity test at the end).
 * Ids are all-zero-style; file names are invented. No network, no Electron.
 */
import fs from "fs";
import path from "path";
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertDeal, PROJECT, USER_A } from "./helpers/fixtures";
import { makeEngine, pass, startAndPass, type Engine } from "./helpers/engine";
import { FakeServer } from "./helpers/fakeServer";
import { FakeDisk, FakeFiles, sha256 } from "./helpers/fakeFiles";
import { addEmail, addText, fz, hideText, linkEmail, linkText, unlink } from "./helpers/messageFixtures";
import { AUDIO_VIDEO_REASON, FILE_RETRY_BASE_MS, HELD_TRY_INTERVAL_MS, selectFileCandidates } from "../../db/cloudSyncFilesDb";
import { boundedUpload } from "../boundedUpload";
import { SET_ATTACHMENT_TEXT_IF_NULL_SQL } from "../../db/attachmentTextExtractionSql";
import {
  FILES_PER_PASS,
  FILES_RETRY_MS,
  FILE_BYTES_PER_PASS,
  buildRow,
  desiredKind,
  sniffAudioVideo,
  isSkippedType,
  MAX_FILE_BYTES,
  SKIPPED_FILE_TYPES,
  TEXT_MAX_CODE_POINTS,
} from "../files";
import { parseState } from "../stateReader";

// ---------------------------------------------------------------- producers (transcribed statements)

/** attachmentDbService.ts:74-89, a downloaded email attachment. */
function addEmailAttachment(db: TestDb, id: string, emailId: string, o: { name?: string; mime?: string | null; size?: number | null; path?: string | null } = {}): void {
  if (o.path === null) {
    // attachmentDbService.ts:219-231, metadata only (no bytes on this computer)
    db.prepare(
      `INSERT INTO attachments (
      id, email_id, external_message_id, filename, mime_type, file_size_bytes, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)`,
    ).run(id, emailId, `ext-${emailId}`, o.name ?? "inspection-summary.pdf", o.mime === undefined ? "application/pdf" : o.mime, o.size ?? 1000);
    return;
  }
  db.prepare(
    `
    INSERT INTO attachments (
      id, email_id, external_message_id, filename, mime_type, file_size_bytes, storage_path,
      provider_attachment_id, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
  `,
  ).run(id, emailId, `ext-${emailId}`, o.name ?? "inspection-summary.pdf", o.mime === undefined ? "application/pdf" : o.mime, o.size ?? null, o.path ?? `/fake/attachments/${id}.bin`, null);
}

/** syncDbService.ts:316-330, a text attachment. */
function addTextAttachment(db: TestDb, id: string, messageId: string, o: { name?: string; mime?: string; size?: number; path?: string } = {}): void {
  db.prepare(
    `INSERT OR IGNORE INTO attachments (
      id, message_id, external_message_id, filename, mime_type, file_size_bytes, storage_path, sync_session_id, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)`,
  ).run(id, messageId, `guid-${messageId}`, o.name ?? "photo-of-porch.jpg", o.mime ?? "image/jpeg", o.size ?? 3, o.path ?? `/fake/message-attachments/${id}.jpg`, null);
}

const setText = (db: TestDb, id: string, text: string) => db.prepare(SET_ATTACHMENT_TEXT_IF_NULL_SQL).run(text, id);

// ---------------------------------------------------------------- harness

interface Rig {
  db: TestDb;
  e: Engine;
  ff: FakeFiles;
  disk: FakeDisk;
  deal: string;
}

function setup(): Rig {
  const db = freshDb();
  enableUser(db);
  const deal = dealId();
  insertDeal(db, deal);
  const server = new FakeServer(USER_A);
  const ff = new FakeFiles(server);
  const disk = new FakeDisk(ff);
  const e = makeEngine(db, { server, files: disk });
  e.server.messagesUpload = true;
  return { db, e, ff, disk, deal };
}

/** One email on the deal with one downloaded attachment of `bytes` (and optional extracted text). */
function emailWithFile(r: Rig, n: number, bytes: Buffer, o: { name?: string; mime?: string | null; text?: string; size?: number | null } = {}): string {
  addEmail(r.db, fz(1, n));
  linkEmail(r.db, fz(2, n), r.deal, fz(1, n));
  const att = fz(5, n);
  const p = `/fake/attachments/${att}.bin`;
  addEmailAttachment(r.db, att, fz(1, n), { name: o.name, mime: o.mime, size: o.size === undefined ? bytes.length : o.size, path: p });
  r.disk.files.set(p, bytes);
  if (o.text !== undefined) setText(r.db, att, o.text);
  return att;
}

const fileCalls = (e: Engine) => e.server.calls.filter((c) => ["cloud_register_blob", "cloud_confirm_blob", "cloud_upsert_files"].includes(c.fn));
const calls = (e: Engine, fn: string) => e.server.callsTo(fn).length;
const sentRows = (e: Engine) => e.server.callsTo("cloud_upsert_files").flatMap((c) => c.args.p_rows as Array<Record<string, unknown>>);
const records = (db: TestDb) =>
  db.prepare("SELECT local_id, cloud_id, content_hash, last_status, last_error_code FROM cloud_sync_state WHERE entity = 'file' ORDER BY local_id").all() as Array<{
    local_id: string;
    cloud_id: string | null;
    content_hash: string | null;
    last_status: string;
    last_error_code: string | null;
  }>;
const advance = (e: Engine, ms: number) => (e.clock.now = new Date(e.clock.now.getTime() + ms));

/** Adds storage keys to every state answer (migration 20261221110000 :517-520). */
function stateStorage(e: Engine, storage: Record<string, unknown>): void {
  const prev = e.server.override;
  e.server.override = (fn, args) =>
    fn === "get_my_cloud_autosave_state"
      ? { data: { ...(e.server.respond(fn, args) as Record<string, unknown>), storage }, error: null, status: 200 }
      : prev?.(fn, args);
}

describe(`Keepr Cloud attachments up [${DRIVER}]`, () => {
  // ================================================================ the happy path
  it("F-1: a downloaded PDF with text: register, upload, confirm, row with blob and text; a second pass sends nothing", async () => {
    const r = setup();
    const bytes = Buffer.from("%PDF-1.7 fake bytes");
    const att = emailWithFile(r, 1, bytes, { text: "Roof: replace within 2 years." });
    await startAndPass(r.e);
    expect(calls(r.e, "cloud_register_blob")).toBe(1);
    expect(r.ff.uploads).toEqual([{ path: r.ff.blobs[0].path, size: bytes.length, contentType: "application/pdf" }]);
    expect(r.ff.blobs).toHaveLength(1);
    expect(r.ff.blobs[0]).toMatchObject({ sha256: sha256(bytes), size: bytes.length, uploaded: true });
    expect(r.ff.rows).toHaveLength(1);
    expect(r.ff.rows[0].row).toMatchObject({
      local_id: att,
      message_channel_kind: "email",
      message_local_id: fz(1, 1),
      filename: "inspection-summary.pdf",
      blob_sha256: sha256(bytes),
      not_saved_reason: null,
      text_content: "Roof: replace within 2 years.",
      text_state: "extracted",
    });
    expect(records(r.db)).toEqual([expect.objectContaining({ local_id: att, cloud_id: r.ff.rows[0].id, content_hash: r.ff.rows[0].hash, last_error_code: null })]);
    const before = fileCalls(r.e).length;
    const reads = r.disk.reads.length;
    const s = await pass(r.e);
    expect(fileCalls(r.e).length).toBe(before);
    expect(r.disk.reads.length).toBe(reads);
    expect(s?.files).toMatchObject({ considered: 0, recorded: 0, stopped: null });
  });

  it("F-2: a text's attachment is keyed by the text's wire id (its guid), not by messages.id", async () => {
    const r = setup();
    addText(r.db, fz(3, 1), { externalId: "guid-text-one" });
    linkText(r.db, fz(2, 1), r.deal, fz(3, 1));
    addTextAttachment(r.db, fz(5, 1), fz(3, 1), { size: 3 });
    r.disk.files.set(`/fake/message-attachments/${fz(5, 1)}.jpg`, Buffer.from([1, 2, 3]));
    await startAndPass(r.e);
    expect(sentRows(r.e)).toHaveLength(1);
    expect(sentRows(r.e)[0]).toMatchObject({ message_channel_kind: "text", message_local_id: "guid-text-one", text_state: "not_extracted" });
    expect(r.ff.rows).toHaveLength(1);
    expect(records(r.db)[0].cloud_id).toBe(r.ff.rows[0].id);
  });

  it("F-3: nothing to send makes no file call and reads no file (messages switch off: no message saved)", async () => {
    const r = setup();
    r.e.server.messagesUpload = false;
    emailWithFile(r, 1, Buffer.from("abc"));
    await startAndPass(r.e);
    expect(fileCalls(r.e)).toHaveLength(0);
    expect(r.disk.reads).toHaveLength(0);
  });

  // ================================================================ types and sizes
  it("F-4: SKIPPED_FILE_TYPES boundary sweep (MIME x name)", () => {
    for (const p of SKIPPED_FILE_TYPES.mimePrefixes) {
      expect(isSkippedType(`${p}x-anything`, "a.pdf")).toBe(true);
      expect(isSkippedType(`${p.toUpperCase()}MP4`, null)).toBe(true);
      expect(isSkippedType(p.slice(0, -1), null)).toBe(false); // "audio" without the slash
      expect(isSkippedType(`${p.slice(0, -1)}x/y`, null)).toBe(false);
    }
    for (const t of SKIPPED_FILE_TYPES.mimeTypes) {
      expect(isSkippedType(t, "anything.bin")).toBe(true);
      expect(isSkippedType(`${t}x`, "anything.bin")).toBe(false);
    }
    // a listed extension is skipped under every MIME type that is not a known non-audio/video type
    const generic = [null, "", "application/octet-stream", "binary/octet-stream", "application/x-unknown", "application/x-whatever"];
    for (const ext of SKIPPED_FILE_TYPES.extensions) {
      for (const m of generic) {
        expect(isSkippedType(m, `clip${ext}`)).toBe(true);
        expect(isSkippedType(m, `CLIP${ext.toUpperCase()}`)).toBe(true);
      }
      expect(isSkippedType("application/pdf", `clip${ext}`)).toBe(false);
      expect(isSkippedType("image/jpeg", `clip${ext}`)).toBe(false);
      expect(isSkippedType(null, `clip${ext}.pdf`)).toBe(false);
      expect(isSkippedType(null, `clip${ext}x`)).toBe(false);
    }
    for (const ext of [".flv", ".ogv", ".m2ts", ".3g2", ".m4b", ".weba", ".mov"]) expect(SKIPPED_FILE_TYPES.extensions as readonly string[]).toContain(ext);
    // .ts is TypeScript source too: decided by content (sniffAudioVideo), never by name
    expect(isSkippedType(null, "stream.ts")).toBe(false);
    for (const t of ["application/pdf", "image/jpeg", "image/heic", "text/plain", "application/vnd.ms-excel"]) {
      expect(isSkippedType(t, "file.bin")).toBe(false);
    }
  });

  /** Real-shaped byte prefixes for the content table. */
  const bytesOf = (...parts: Array<string | number[] | Buffer>) =>
    Buffer.concat(parts.map((p) => (typeof p === "string" ? Buffer.from(p, "latin1") : Buffer.isBuffer(p) ? p : Buffer.from(p))));
  const ftyp = (major: string, compat: string[] = []) => {
    const size = 16 + 4 * compat.length;
    const h = Buffer.alloc(4);
    h.writeUInt32BE(size);
    return bytesOf(h, "ftyp", major, [0, 0, 0, 0], ...compat, Buffer.alloc(200, 0));
  };
  /** MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417-byte frames. */
  const mp3Frames = (n: number) => Buffer.concat(Array.from({ length: n }, () => bytesOf([0xff, 0xfb, 0x90, 0x00], Buffer.alloc(413, 0x11))));
  /** AAC ADTS frames of 100 bytes. */
  const adts = (n: number) => {
    const f = Buffer.alloc(100, 0x22);
    f[0] = 0xff; f[1] = 0xf1; f[2] = 0x50; f[3] = 0x80 | ((100 >> 11) & 3); f[4] = (100 >> 3) & 0xff; f[5] = ((100 & 7) << 5) | 0x1f; f[6] = 0xfc;
    return Buffer.concat(Array.from({ length: n }, () => f));
  };
  const tsStream = (size: number, offset: number) => {
    const b = Buffer.alloc(offset + size * 6, 0xff);
    for (let k = 0; k < 6; k++) { const i = offset + k * size; b[i] = 0x47; b[i + 1] = 0x40; b[i + 2] = 0x00; b[i + 3] = 0x10 | (k & 0x0f); }
    return b;
  };
  const textWithG = () => {
    const b = Buffer.alloc(1200, 0x61); // "aaaa..."
    for (let k = 0; k < 6; k++) b[k * 188] = 0x47;
    return b;
  };

  it("F-4b: sniffAudioVideo content table: real positives, and the known false positives stay negative", () => {
    const yes: Array<[string, Buffer]> = [
      ["mp4 isom", ftyp("isom", ["isom", "avc1"])],
      ["mov qt", ftyp("qt  ")],
      ["m4a", ftyp("M4A ", ["M4A ", "mp42"])],
      ["3gp", ftyp("3gp5")],
      ["webm/mkv", bytesOf([0x1a, 0x45, 0xdf, 0xa3], Buffer.alloc(50))],
      ["avi", bytesOf("RIFF", [0, 0, 0, 0], "AVI LIST")],
      ["wav", bytesOf("RIFF", [0, 0, 0, 0], "WAVEfmt ")],
      ["aiff", bytesOf("FORM", [0, 0, 0, 0], "AIFFCOMM")],
      ["ogg", bytesOf("OggS", [0, 2], Buffer.alloc(30))],
      ["flac", bytesOf("fLaC", [0, 0, 0, 0x22], Buffer.alloc(40))],
      ["mp3 id3", bytesOf("ID3", [4, 0, 0, 0, 0, 0x02, 0x01], Buffer.alloc(300))],
      ["mp3 frames", mp3Frames(3)],
      ["aac adts", adts(3)],
      ["flv", bytesOf("FLV", [1, 5, 0, 0, 0, 9], Buffer.alloc(20))],
      ["amr", bytesOf("#!AMR\n", Buffer.alloc(20))],
      ["caf", bytesOf("caff", [0, 1, 0, 0], Buffer.alloc(20))],
      ["midi", bytesOf("MThd", [0, 0, 0, 6, 0, 1, 0, 2, 0, 96])],
      ["mpeg-ps", bytesOf([0, 0, 1, 0xba, 0x44, 0, 4, 0, 4, 1, 1, 0x89, 0xc3, 0xf8])],
      ["asf", bytesOf(Buffer.from("3026b2758e66cf11a6d900aa0062ce6c", "hex"), Buffer.alloc(20))],
      ["mpeg-ts", tsStream(188, 0)],
      ["m2ts", tsStream(192, 4)],
    ];
    const no: Array<[string, Buffer]> = [
      ["UTF-16LE text with BOM", Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from("Name,Amount\r\nSmith,100\r\n".repeat(30), "utf16le")])],
      ["UTF-16BE text with BOM", Buffer.concat([Buffer.from([0xfe, 0xff]), Buffer.from("Name,Amount".repeat(30), "latin1")])],
      ["csv starting FLV", Buffer.from("FLV,Unit,Price\nA,1,2\n".repeat(20), "latin1")],
      ["csv starting ID3", Buffer.from("ID3,Value\nx,1\n".repeat(20), "latin1")],
      ["text with G at 0/188/376/...", textWithG()],
      ["Canon CR3 (ftyp crx)", ftyp("crx ", ["crx ", "isom"])],
      ["heic", ftyp("heic", ["mif1", "heic"])],
      ["avif", ftyp("avif", ["avif", "mif1"])],
      ["jpeg 2000", ftyp("jp2 ", ["jp2 "])],
      ["pdf", Buffer.from("%PDF-1.7\n%\xe2\xe3", "latin1")],
      ["jpeg", bytesOf([0xff, 0xd8, 0xff, 0xe0], Buffer.alloc(50))],
      ["png", bytesOf([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])],
      ["webp", bytesOf("RIFF", [0, 0, 0, 0], "WEBPVP8 ")],
      ["zip/docx", bytesOf("PK", [3, 4], Buffer.alloc(30))],
      ["typescript source", Buffer.from("export const x = 1;\n".repeat(30), "latin1")],
      ["one mp3 frame header, no second frame", bytesOf([0xff, 0xfb, 0x90, 0x00], Buffer.alloc(600, 0x41))],
      ["ts syncs without valid headers", (() => { const b = tsStream(188, 0); b[188 * 2 + 3] = 0x00; return b; })()],
      ["empty", Buffer.alloc(0)],
    ];
    for (const [name, b] of yes) expect([name, sniffAudioVideo(b)]).toEqual([name, true]);
    for (const [name, b] of no) expect([name, sniffAudioVideo(b)]).toEqual([name, false]);
  });

  it("F-4c: a video with a generic type and no telling name is found by its content after the read: no register, no row, not read again", async () => {
    const r = setup();
    emailWithFile(r, 1, ftyp("isom", ["isom", "avc1"]), { name: "clip", mime: "application/octet-stream" });
    await startAndPass(r.e);
    expect(r.disk.reads).toHaveLength(1);
    expect(calls(r.e, "cloud_register_blob")).toBe(0);
    expect(sentRows(r.e)).toHaveLength(0);
    expect(records(r.db)).toEqual([expect.objectContaining({ cloud_id: null, last_error_code: AUDIO_VIDEO_REASON })]);
    await pass(r.e);
    expect(r.disk.reads).toHaveLength(1);
  });

  it("F-4d: a declared document or image is never content-checked: a UTF-16 CSV (FF FE BOM) goes up", async () => {
    const r = setup();
    const csv = Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from("a,b\r\n".repeat(200), "utf16le")]);
    emailWithFile(r, 1, csv, { name: "export.csv", mime: "text/csv" });
    emailWithFile(r, 2, ftyp("isom", ["isom"]), { name: "scan.pdf", mime: "application/pdf" }); // odd bytes, declared PDF
    await startAndPass(r.e);
    expect(r.ff.rows).toHaveLength(2);
    expect(r.ff.uploads).toHaveLength(2);
  });

  it("F-4e: a file skipped under an older content rule is looked at again", async () => {
    const r = setup();
    const att = emailWithFile(r, 1, Buffer.from("plain bytes"), { name: "note", mime: null });
    await startAndPass(r.e);
    expect(r.ff.rows).toHaveLength(1);
    // as if an older rule had flagged it
    r.db.prepare("UPDATE cloud_sync_state SET last_status = 'rejected:' || substr(last_status, 7, 32), last_error_code = 'audio_video', cloud_id = NULL WHERE entity = 'file' AND local_id = ?").run(att);
    r.ff.rows.length = 0;
    await pass(r.e);
    expect(r.ff.rows).toHaveLength(1);
  });

  it("F-5: an audio and a video attachment: no row, no read, no register; the PDF beside them goes", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.from("voice"), { name: "voicemail.m4a", mime: "audio/mp4" });
    emailWithFile(r, 2, Buffer.from("video"), { name: "walkthrough.mov", mime: null });
    const pdf = emailWithFile(r, 3, Buffer.from("%PDF"));
    await startAndPass(r.e);
    expect(sentRows(r.e).map((x) => x.local_id)).toEqual([pdf]);
    expect(r.disk.reads).toEqual([`/fake/attachments/${pdf}.bin`]);
    expect(calls(r.e, "cloud_register_blob")).toBe(1);
  });

  it("F-6: metadata only (no bytes here) -> no_local_file row with no read; over 50 MB -> too_large row with no read", async () => {
    const r = setup();
    addEmail(r.db, fz(1, 1));
    linkEmail(r.db, fz(2, 1), r.deal, fz(1, 1));
    addEmailAttachment(r.db, fz(5, 1), fz(1, 1), { path: null });
    emailWithFile(r, 2, Buffer.from("x"), { size: MAX_FILE_BYTES + 1 });
    await startAndPass(r.e);
    const by = new Map(sentRows(r.e).map((x) => [x.local_id, x]));
    expect(by.get(fz(5, 1))).toMatchObject({ not_saved_reason: "no_local_file", blob_sha256: null });
    expect(by.get(fz(5, 2))).toMatchObject({ not_saved_reason: "too_large", blob_sha256: null });
    expect(r.disk.reads).toHaveLength(0);
    expect(calls(r.e, "cloud_register_blob")).toBe(0);
    expect(records(r.db).every((x) => x.cloud_id !== null)).toBe(true);
  });

  it("F-7: exactly 50 MB goes with its bytes (the cap is inclusive)", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.alloc(MAX_FILE_BYTES, 7));
    await startAndPass(r.e);
    expect(sentRows(r.e)[0]).toMatchObject({ not_saved_reason: null, size_bytes: MAX_FILE_BYTES });
    expect(r.ff.uploads).toHaveLength(1);
  });

  it("F-8a: buildRow drops NUL and lone surrogates from text and name (a NUL fails the whole call as jsonb)", () => {
    const c = {
      attachment: { id: fz(5, 1), filename: "a\u0000b.pdf", mime_type: "application/pdf", file_size_bytes: 1, has_path: 1, text_bytes: 3, message_row_id: null, external_id: null, channel: null, email_row_id: fz(1, 1), message_at: null },
      transactionId: "t", cloudDealId: "d", messageCloudId: "m", channelKind: "email" as const, wireId: fz(1, 1), recorded: false,
    };
    const { payload } = buildRow(c, "no_local_file", null, "x\u0000y\ud800z");
    expect(payload.filename).toBe("ab.pdf");
    expect(payload.text_content).toBe("xyz");
  });

  it("F-8: text is cut to 200,000 code points; an empty extraction is text_state empty", async () => {
    const r = setup();
    const long = "a".repeat(TEXT_MAX_CODE_POINTS) + "TAIL";
    emailWithFile(r, 1, Buffer.from("1"), { text: long });
    emailWithFile(r, 2, Buffer.from("2"), { text: "" });
    await startAndPass(r.e);
    const by = new Map(sentRows(r.e).map((x) => [x.local_id, x]));
    const t = by.get(fz(5, 1))!.text_content as string;
    expect([...t].length).toBe(TEXT_MAX_CODE_POINTS);
    expect(t.endsWith("TAIL")).toBe(false);
    expect(by.get(fz(5, 2))).toMatchObject({ text_content: null, text_state: "empty" });
    expect(r.ff.rows.every((x) => x.version === 1)).toBe(true);
  });

  it("F-9: text extracted later re-sends the row (applied, version 2), with no second upload", async () => {
    const r = setup();
    const att = emailWithFile(r, 1, Buffer.from("%PDF scanned"));
    await startAndPass(r.e);
    expect(r.ff.rows[0].row.text_state).toBe("not_extracted");
    setText(r.db, att, "OCR text of the scan");
    await pass(r.e);
    expect(r.ff.rows[0]).toMatchObject({ version: 2 });
    expect(r.ff.rows[0].row).toMatchObject({ text_content: "OCR text of the scan", text_state: "extracted" });
    expect(r.ff.uploads).toHaveLength(1);
  });

  // ================================================================ budget
  it(`F-10: at most ${FILES_PER_PASS} files per pass; the rest go next pass`, async () => {
    const r = setup();
    for (let i = 1; i <= FILES_PER_PASS + 5; i++) emailWithFile(r, i, Buffer.from(`file-${i}`));
    const s1 = await startAndPass(r.e);
    expect(sentRows(r.e)).toHaveLength(FILES_PER_PASS);
    expect(calls(r.e, "cloud_register_blob")).toBe(FILES_PER_PASS);
    expect(s1?.files).toMatchObject({ considered: FILES_PER_PASS, budgetExhausted: true });
    const s2 = await pass(r.e);
    expect(r.ff.rows).toHaveLength(FILES_PER_PASS + 5);
    expect(s2?.files).toMatchObject({ considered: 5, budgetExhausted: false });
  });

  it(`F-11: at most ${FILE_BYTES_PER_PASS / 1048576} MB read per pass`, async () => {
    const r = setup();
    const big = Buffer.alloc(MAX_FILE_BYTES, 1); // one content: one blob, so only reads are counted here
    for (let i = 1; i <= 5; i++) emailWithFile(r, i, big);
    await startAndPass(r.e);
    expect(r.disk.reads).toHaveLength(Math.floor(FILE_BYTES_PER_PASS / MAX_FILE_BYTES));
    expect(r.ff.uploads).toHaveLength(1);
    await pass(r.e);
    expect(r.ff.rows).toHaveLength(5);
  });

  // ================================================================ refusals
  // Changed on purpose with the held files: this test used to assert that refused files are read and registered again
  // every hour.
  it("F-12: quota_exceeded: every new file is registered (only a real refusal makes a quota_exceeded row); refused files are not read again in the next 24 hours, then once", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    for (let i = 1; i <= 3; i++) emailWithFile(r, i, Buffer.from(`too-big-${i}`), { text: `text ${i}` });
    await startAndPass(r.e);
    expect(calls(r.e, "cloud_register_blob")).toBe(3);
    expect(sentRows(r.e)).toHaveLength(3);
    expect(sentRows(r.e).every((x) => x.not_saved_reason === "quota_exceeded" && typeof x.text_content === "string")).toBe(true);
    expect(r.ff.uploads).toHaveLength(0);
    for (let hour = 1; hour <= 23; hour++) {
      advance(r.e, 60 * 60 * 1000);
      await pass(r.e);
    }
    expect(calls(r.e, "cloud_register_blob")).toBe(3);
    expect(r.disk.reads).toHaveLength(3);
    advance(r.e, HELD_TRY_INTERVAL_MS - 23 * 60 * 60 * 1000);
    await pass(r.e);
    expect(calls(r.e, "cloud_register_blob")).toBe(6);
    // the server says the account is over its limit: nothing more before the next day
    stateStorage(r.e, { used_bytes: 10, quota_bytes: 4, counted_bytes: 10, over_quota: true });
    advance(r.e, 60 * 60 * 1000);
    const before = fileCalls(r.e).length;
    await pass(r.e);
    expect(fileCalls(r.e).length).toBe(before);
  });

  it("F-13: files_off: the step stops, nothing more is sent, local file records are forgotten, and it waits before trying again", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.from("one"));
    await startAndPass(r.e);
    expect(records(r.db)).toHaveLength(1);
    emailWithFile(r, 2, Buffer.from("two"));
    emailWithFile(r, 3, Buffer.from("three"));
    r.ff.filesEnabled = false;
    const s = await pass(r.e);
    expect(s?.files?.stopped).toBe("files_off");
    expect(calls(r.e, "cloud_register_blob")).toBe(2);
    expect(calls(r.e, "cloud_upsert_files")).toBe(1);
    expect(records(r.db)).toHaveLength(0);
    advance(r.e, 60_000);
    const n = fileCalls(r.e).length;
    await pass(r.e);
    expect(fileCalls(r.e).length).toBe(n);
    r.ff.filesEnabled = true;
    advance(r.e, FILES_RETRY_MS);
    await pass(r.e);
    expect(r.ff.rows).toHaveLength(3);
    expect(records(r.db)).toHaveLength(3);
  });

  it("F-14: feature_off (the files switch or the erase job): the step stops, records are kept, no budgetExhausted", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.from("one"));
    await startAndPass(r.e);
    emailWithFile(r, 2, Buffer.from("two"));
    r.ff.eraseLive = false;
    const s = await pass(r.e);
    expect(s?.files).toMatchObject({ stopped: "feature_off", budgetExhausted: false });
    expect(s?.budgetExhausted).toBeFalsy();
    expect(records(r.db)).toHaveLength(1);
    expect(calls(r.e, "cloud_upsert_files")).toBe(1);
  });

  it("F-15: too_many_pending: no more registers this pass; rows already decided still go", async () => {
    const r = setup();
    addEmail(r.db, fz(1, 1));
    linkEmail(r.db, fz(2, 1), r.deal, fz(1, 1));
    addEmailAttachment(r.db, fz(5, 1), fz(1, 1), { path: null });
    emailWithFile(r, 2, Buffer.from("two"));
    emailWithFile(r, 3, Buffer.from("three"));
    for (let i = 0; i < 40; i++) r.ff.blobs.push({ id: `b${i}`, owner: USER_A, sha256: String(i).padStart(64, "0"), size: 1, path: `p${i}`, uploaded: false, fenced: false });
    const s = await startAndPass(r.e);
    expect(s?.files?.stopped).toBe("too_many_pending");
    expect(calls(r.e, "cloud_register_blob")).toBe(1);
    expect(sentRows(r.e).map((x) => x.local_id)).toEqual([fz(5, 1)]);
  });

  // ================================================================ ACID
  it("F-16: the upsert answer is lost: no local record; the next pass re-registers the same blob (counted once, not uploaded again)", async () => {
    const r = setup();
    const bytes = Buffer.from("%PDF retry");
    emailWithFile(r, 1, bytes);
    r.ff.intercept = (fn) => (fn === "cloud_upsert_files" ? new Error("socket hang up") : undefined);
    const s = await startAndPass(r.e);
    expect(s?.files?.stopped).toBe("network");
    expect(records(r.db)).toHaveLength(0);
    expect(r.ff.blobs).toHaveLength(1);
    r.ff.intercept = null;
    await pass(r.e);
    expect(r.ff.blobs).toHaveLength(1);
    expect(r.ff.countedBytes(USER_A)).toBe(bytes.length);
    expect(r.ff.uploads).toHaveLength(1);
    expect(records(r.db)).toHaveLength(1);
  });

  it("F-17: a crash after register (confirm never answered): the next pass confirms the same blob; one blob, one upload", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.from("%PDF crash"));
    let failConfirm = true;
    r.ff.intercept = (fn) => (fn === "cloud_confirm_blob" && failConfirm ? new Error("timeout") : undefined);
    await startAndPass(r.e);
    expect(r.ff.blobs).toHaveLength(1);
    expect(r.ff.uploads).toHaveLength(0);
    expect(records(r.db)).toHaveLength(0);
    failConfirm = false;
    await pass(r.e);
    expect(r.ff.blobs).toHaveLength(1);
    expect(r.ff.uploads).toHaveLength(1);
    expect(r.ff.rows[0].blobId).toBe(r.ff.blobs[0].id);
  });

  it("F-18: an upload that already exists (an earlier attempt) goes to confirm, not to a second write", async () => {
    const r = setup();
    const bytes = Buffer.from("%PDF exists");
    emailWithFile(r, 1, bytes);
    r.ff.intercept = (fn, args) => {
      if (fn === "cloud_register_blob") {
        // the object is already there from an attempt whose answer was lost
        const b = r.ff.blobs.find((x) => x.sha256 === args.p_sha256);
        if (b) r.ff.objects.set(b.path, bytes.length);
      }
      return undefined;
    };
    r.ff.blobs.push({ id: fz(9, 1), owner: USER_A, sha256: sha256(bytes), size: bytes.length, path: `${USER_A}/${fz(9, 1)}`, uploaded: false, fenced: false });
    await startAndPass(r.e);
    expect(r.ff.uploads).toHaveLength(0);
    expect(r.ff.blobs[0].uploaded).toBe(true);
    expect(r.ff.rows).toHaveLength(1);
  });

  it("F-19 (S4): a row rejected parent_missing is retried after a back-off, not only after a change", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.from("%PDF orphan"));
    let reject = true;
    r.ff.intercept = (fn, args) => {
      if (fn !== "cloud_upsert_files" || !reject) return undefined;
      const rows = args.p_rows as Array<Record<string, unknown>>;
      return { data: { ok: true, results: rows.map((x) => ({ local_id: x.local_id, status: "rejected", reason: "parent_missing" })) }, error: null, status: 200 };
    };
    await startAndPass(r.e);
    expect(records(r.db)).toEqual([expect.objectContaining({ cloud_id: null, last_error_code: "parent_missing" })]);
    const n = fileCalls(r.e).length;
    await pass(r.e);
    expect(fileCalls(r.e).length).toBe(n); // waiting out the back-off
    reject = false;
    advance(r.e, FILE_RETRY_BASE_MS);
    await pass(r.e);
    expect(r.ff.rows).toHaveLength(1);
    expect(records(r.db)[0]).toMatchObject({ cloud_id: r.ff.rows[0].id, last_error_code: null });
  });

  // ================================================================ B1: a saved blob is never dropped
  describe("B1: an upsert never drops bytes already online (over quota: refuse, never delete)", () => {
    it("Q1: over_quota in the state after a file is saved with its bytes: nothing re-sent, the blob stays", async () => {
      const r = setup();
      emailWithFile(r, 1, Buffer.from("aaa"));
      await startAndPass(r.e);
      const blob = r.ff.rows[0].blobId;
      expect(blob).not.toBeNull();
      stateStorage(r.e, { used_bytes: 9, quota_bytes: 5, counted_bytes: 9, over_quota: true });
      const n = calls(r.e, "cloud_upsert_files");
      await pass(r.e);
      expect(calls(r.e, "cloud_upsert_files")).toBe(n);
      expect(r.ff.rows[0]).toMatchObject({ blobId: blob, version: 1 });
      expect(r.ff.blobs.find((b) => b.id === blob)!.fenced).toBe(false);
    });

    it("Q1b: over_quota and the saved file's text arrives: re-sent WITH its blob, no register, nothing fenced", async () => {
      const r = setup();
      const att = emailWithFile(r, 1, Buffer.from("aaa"));
      await startAndPass(r.e);
      const blob = r.ff.rows[0].blobId;
      stateStorage(r.e, { used_bytes: 9, quota_bytes: 5, counted_bytes: 9, over_quota: true });
      setText(r.db, att, "late text");
      const regs = calls(r.e, "cloud_register_blob");
      await pass(r.e);
      expect(calls(r.e, "cloud_register_blob")).toBe(regs);
      expect(r.ff.rows[0]).toMatchObject({ blobId: blob, version: 2 });
      expect(r.ff.rows[0].row).toMatchObject({ text_content: "late text", not_saved_reason: null, blob_sha256: r.ff.blobs[0].sha256 });
      expect(r.ff.blobs[0].fenced).toBe(false);
    });

    it("Q2: the saved file's text arrives while its stored file cannot be read (or is gone): re-sent WITH its blob", async () => {
      const r = setup();
      const att = emailWithFile(r, 1, Buffer.from("aaa"));
      await startAndPass(r.e);
      const blob = r.ff.rows[0].blobId;
      setText(r.db, att, "late text");
      r.disk.failRead.add(`/fake/attachments/${att}.bin`);
      r.disk.files.delete(`/fake/attachments/${att}.bin`);
      await pass(r.e);
      expect(r.ff.rows[0]).toMatchObject({ blobId: blob, version: 2 });
      expect(r.ff.rows[0].row).toMatchObject({ text_content: "late text", not_saved_reason: null });
      expect(r.ff.blobs[0].fenced).toBe(false);
    });

    it("Q3: quota exactly full, a new file B, and saved file A changes in the same pass: B refused, A keeps its blob", async () => {
      const r = setup();
      const a = Buffer.from("aaaa");
      const attA = emailWithFile(r, 1, a);
      await startAndPass(r.e);
      r.ff.quotaBytes = a.length; // exactly full
      const blobA = r.ff.rows[0].blobId;
      const attB = emailWithFile(r, 2, Buffer.from("bbbb"));
      setText(r.db, attA, "late text for A");
      await pass(r.e);
      const rowA = r.ff.rows.find((x) => x.localId === attA)!;
      const rowB = r.ff.rows.find((x) => x.localId === attB)!;
      expect(rowB.row).toMatchObject({ not_saved_reason: "quota_exceeded", blob_sha256: null });
      expect(rowA).toMatchObject({ blobId: blobA, version: 2 });
      expect(rowA.row).toMatchObject({ not_saved_reason: null, text_content: "late text for A" });
      expect(r.ff.blobs.find((b) => b.id === blobA)!.fenced).toBe(false);
    });

    it("the fake fences a replaced blob on applied (FILE:fence), so a dropped blob is visible to this suite", async () => {
      const r = setup();
      emailWithFile(r, 1, Buffer.from("aaa"));
      await startAndPass(r.e);
      const row = r.ff.rows[0];
      const payload = { ...row.row, blob_sha256: null, not_saved_reason: "quota_exceeded", content_hash: "f".repeat(64) };
      await r.e.client.upsertFiles(USER_A, r.e.server.calls.find((c) => c.fn === "cloud_upsert_files")!.args.p_source_install_id as string, r.e.server.deals[0].id, [payload]);
      expect(r.ff.blobs[0].fenced).toBe(true);
    });

    it("blob_unavailable for a saved blob forgets it; after the back-off the file registers again", async () => {
      const r = setup();
      const att = emailWithFile(r, 1, Buffer.from("aaa"));
      await startAndPass(r.e);
      r.ff.blobs[0].fenced = true; // the server lost it (e.g. a size_mismatch fence)
      setText(r.db, att, "late");
      await pass(r.e);
      expect(records(r.db)[0]).toMatchObject({ last_error_code: "blob_unavailable" });
      advance(r.e, FILE_RETRY_BASE_MS);
      await pass(r.e);
      expect(r.ff.blobs.filter((b) => !b.fenced)).toHaveLength(1);
      expect(r.ff.rows[0].blobId).toBe(r.ff.blobs.find((b) => !b.fenced)!.id);
    });
  });

  // ================================================================ N1, N2, D2: more paths that must not lose online bytes
  describe("N1/N2/D2: a file stays online across relink, deal reject/eligible, lost answers and parent_missing", () => {
    const liveBlob = (r: Rig, att: string) => {
      const row = r.ff.rows.find((x) => x.localId === att && !x.removed);
      const blob = row?.blobId ? r.ff.blobs.find((b) => b.id === row.blobId) : undefined;
      return blob && !blob.fenced && blob.uploaded ? blob : null;
    };

    it("P1 (N1): unlink, then relink the same email: the attachment is online again with its bytes", async () => {
      const r = setup();
      const att = emailWithFile(r, 1, Buffer.from("%PDF relink"));
      await startAndPass(r.e);
      expect(liveBlob(r, att)).not.toBeNull();
      unlink(r.db, fz(2, 1));
      await pass(r.e);
      expect(r.ff.rows[0].removed).toBe(true); // the server removed the file row and fenced its blob
      expect(r.ff.blobs[0].fenced).toBe(true);
      linkEmail(r.db, fz(2, 9), r.deal, fz(1, 1));
      await pass(r.e); // message re-sent (new version); the file is re-sent with its old blob -> blob_unavailable
      await pass(r.e); // no back-off: registered again, uploaded, attached
      expect(liveBlob(r, att)).not.toBeNull();
      expect(records(r.db)[0]).toMatchObject({ last_error_code: null });
    });

    it("N1: a deal rejected, then eligible again: its attachment is online with its bytes", async () => {
      const r = setup();
      const att = emailWithFile(r, 1, Buffer.from("%PDF reject"));
      await startAndPass(r.e);
      r.db.prepare("UPDATE transactions SET status = 'rejected' WHERE id = ?").run(r.deal);
      await pass(r.e);
      r.db.prepare("UPDATE transactions SET status = 'active' WHERE id = ?").run(r.deal);
      await pass(r.e);
      await pass(r.e);
      expect(liveBlob(r, att)).not.toBeNull();
      expect(sentRows(r.e).filter((x) => x.local_id === att).length).toBeGreaterThanOrEqual(2);
    });

    it("L1 (N2): an upsert answer lost after the server saved the row; next pass the quota is full and a new file comes first: the blob is kept", async () => {
      const r = setup();
      const a = emailWithFile(r, 1, Buffer.from("%PD"));
      let commitThenLose = true;
      r.ff.intercept = (fn, args) => {
        if (fn === "cloud_upsert_files" && commitThenLose) {
          commitThenLose = false;
          (r.ff as unknown as { handle(f: string, x: unknown): unknown }).handle(fn, args);
          return new Error("socket hang up");
        }
        return undefined;
      };
      await startAndPass(r.e);
      const blob = r.ff.rows[0].blobId;
      expect(blob).toBeTruthy();
      expect(records(r.db)).toHaveLength(0);
      r.ff.quotaBytes = r.ff.countedBytes(USER_A);
      addEmailAttachment(r.db, fz(5, 0), fz(1, 1), { size: 4, path: `/fake/attachments/${fz(5, 0)}.bin` });
      r.disk.files.set(`/fake/attachments/${fz(5, 0)}.bin`, Buffer.from("bbbb"));
      await pass(r.e);
      expect(r.ff.rows.find((x) => x.localId === fz(5, 0))!.row.not_saved_reason).toBe("quota_exceeded");
      expect(r.ff.rows.find((x) => x.localId === a)!.blobId).toBe(blob);
      expect(r.ff.blobs.find((b) => b.id === blob)!.fenced).toBe(false);
    });

    it("L1b (N2): the same lost answer, then the state says over_quota: the file is registered (same content), its blob kept", async () => {
      const r = setup();
      const a = emailWithFile(r, 1, Buffer.from("%PD"));
      let commitThenLose = true;
      r.ff.intercept = (fn, args) => {
        if (fn === "cloud_upsert_files" && commitThenLose) {
          commitThenLose = false;
          (r.ff as unknown as { handle(f: string, x: unknown): unknown }).handle(fn, args);
          return new Error("socket hang up");
        }
        return undefined;
      };
      await startAndPass(r.e);
      const blob = r.ff.rows[0].blobId;
      stateStorage(r.e, { used_bytes: 9, quota_bytes: 3, counted_bytes: 9, over_quota: true });
      await pass(r.e);
      expect(r.ff.rows.find((x) => x.localId === a)!.blobId).toBe(blob);
      expect(r.ff.blobs.find((b) => b.id === blob)!.fenced).toBe(false);
      expect(records(r.db)[0]).toMatchObject({ last_error_code: null });
    });

    it("N2: a stored path whose file is gone and no saved blob: no row at all (it may be online), tried again later", async () => {
      const r = setup();
      const a = emailWithFile(r, 1, Buffer.from("%PD"));
      r.disk.files.delete(`/fake/attachments/${a}.bin`);
      await startAndPass(r.e);
      expect(sentRows(r.e)).toHaveLength(0);
      expect(records(r.db)[0]).toMatchObject({ last_error_code: "missing", cloud_id: null });
    });

    it("D2: after parent_missing a saved file keeps its blob sha: the retry sends it with no re-read and no register", async () => {
      const r = setup();
      const att = emailWithFile(r, 1, Buffer.from("%PDF d2"));
      await startAndPass(r.e);
      const sha = r.ff.blobs[0].sha256;
      setText(r.db, att, "late text");
      let rejectOnce = true;
      r.ff.intercept = (fn, args) => {
        if (fn !== "cloud_upsert_files" || !rejectOnce) return undefined;
        rejectOnce = false;
        const rows = args.p_rows as Array<Record<string, unknown>>;
        return { data: { ok: true, results: rows.map((x) => ({ local_id: x.local_id, status: "rejected", reason: "parent_missing" })) }, error: null, status: 200 };
      };
      await pass(r.e);
      expect(records(r.db)[0]).toMatchObject({ last_error_code: "parent_missing" });
      const reads = r.disk.reads.length;
      const regs = calls(r.e, "cloud_register_blob");
      advance(r.e, FILE_RETRY_BASE_MS);
      await pass(r.e);
      expect(r.disk.reads.length).toBe(reads);
      expect(calls(r.e, "cloud_register_blob")).toBe(regs);
      expect(r.ff.rows[0].row).toMatchObject({ blob_sha256: sha, text_content: "late text" });
    });
  });

  // ================================================================ B2: eligibility per file and per call
  describe("B2: eligibility is checked per file before its read and per row right before the upsert", () => {
    async function twoSaved() {
      const r = setup();
      addEmail(r.db, fz(1, 1));
      linkEmail(r.db, fz(2, 1), r.deal, fz(1, 1));
      addEmail(r.db, fz(1, 2));
      linkEmail(r.db, fz(2, 2), r.deal, fz(1, 2));
      await startAndPass(r.e);
      for (const n of [1, 2]) {
        const p = `/fake/attachments/${fz(5, n)}.bin`;
        addEmailAttachment(r.db, fz(5, n), fz(1, n), { size: 3, path: p });
        r.disk.files.set(p, Buffer.from(`f${n}x`));
      }
      r.db.exec("DELETE FROM cloud_sync_dirty");
      return r;
    }
    // The unlink marks the deal dirty, so until the deal's own pass answers that change, no row of that deal goes
    // (file 1 included); the next pass sends file 1 and never file 2.
    it("R1: the user unlinks email 2 while file 1 is being read: file 2 is not read, not uploaded, never sent", async () => {
      const r = await twoSaved();
      r.disk.onRead = () => {
        r.disk.onRead = null;
        unlink(r.db, fz(2, 2));
      };
      await pass(r.e);
      expect(r.disk.reads).toEqual([`/fake/attachments/${fz(5, 1)}.bin`]);
      expect(r.ff.uploads).toHaveLength(1);
      expect(sentRows(r.e)).toEqual([]);
      await pass(r.e);
      expect(sentRows(r.e).map((x) => x.local_id)).toEqual([fz(5, 1)]);
      expect(r.ff.rows.map((x) => x.localId)).toEqual([fz(5, 1)]);
      expect(r.disk.reads.filter((p) => p.includes(fz(5, 2)))).toEqual([]);
    });
    it("R1b: the user unlinks email 2 during file 2's own upload: its row is dropped from the upsert call", async () => {
      const r = await twoSaved();
      r.disk.onUpload = () => {
        if (r.ff.uploads.length === 1) {
          r.disk.onUpload = null;
          unlink(r.db, fz(2, 2));
        }
      };
      await pass(r.e);
      expect(r.disk.reads).toHaveLength(2);
      expect(sentRows(r.e)).toEqual([]);
      await pass(r.e);
      expect(sentRows(r.e).map((x) => x.local_id)).toEqual([fz(5, 1)]);
      expect(r.ff.rows.map((x) => x.localId)).toEqual([fz(5, 1)]);
    });
  });

  // ================================================================ S2, S3, 0 bytes
  it("S2: one file whose upload fails is recorded with a back-off; the next file still goes; the failed one is retried later", async () => {
    const r = setup();
    const a1 = emailWithFile(r, 1, Buffer.from("one"));
    const a2 = emailWithFile(r, 2, Buffer.from("two"));
    r.ff.uploadAnswers.push({ failed: "timeout" });
    const s = await startAndPass(r.e);
    expect(s?.files?.stopped).toBeNull();
    expect(r.ff.rows.map((x) => x.localId)).toEqual([a2]);
    expect(records(r.db).find((x) => x.local_id === a1)).toMatchObject({ last_error_code: "timeout", cloud_id: null });
    const reads = r.disk.reads.length;
    await pass(r.e);
    expect(r.disk.reads.length).toBe(reads); // not retried inside the back-off
    advance(r.e, FILE_RETRY_BASE_MS);
    await pass(r.e);
    expect(r.ff.rows.map((x) => x.localId).sort()).toEqual([a1, a2].sort());
  });

  it("S2: two upload failures in a row stop the step for the pass (the link is likely down)", async () => {
    const r = setup();
    for (let i = 1; i <= 4; i++) emailWithFile(r, i, Buffer.from(`f-${i}`));
    r.ff.uploadAnswers.push({ failed: "network" }, { failed: "network" });
    const s = await startAndPass(r.e);
    expect(s?.files?.stopped).toBe("network");
    expect(r.disk.reads).toHaveLength(2);
  });

  it("S2/N4: one upload slot per user: busy while held, released by sign-out (reset), by another user, and after the ceiling", async () => {
    let clock = 0;
    let release: () => void = () => undefined;
    const sends: string[] = [];
    const slot = boundedUpload(
      async (p) => {
        sends.push(p);
        if (sends.length === 1) await new Promise<void>((res) => (release = res));
        if (p.startsWith("hang")) await new Promise<void>(() => undefined);
        return { error: null };
      },
      20,
      1_000,
      () => clock,
    );
    expect(await slot.upload("u1/a", Buffer.from("1"), "application/pdf")).toEqual({ failed: "timeout" });
    expect(slot.isFree("u1")).toBe(false);
    expect(await slot.upload("u1/b", Buffer.from("2"), "application/pdf")).toEqual({ failed: "busy" });
    expect(sends).toEqual(["u1/a"]);
    release();
    await new Promise((res) => setTimeout(res, 0));
    expect(await slot.upload("u1/c", Buffer.from("3"), "application/pdf")).toBe("ok");
    // a hung upload: sign-out releases the slot
    expect(await slot.upload("hang/1", Buffer.from("4"), "x")).toEqual({ failed: "timeout" });
    expect(slot.isFree("hang")).toBe(false);
    slot.reset();
    expect(slot.isFree("hang")).toBe(true);
    // another user never waits on it
    expect(await slot.upload("hang/2", Buffer.from("5"), "x")).toEqual({ failed: "timeout" });
    expect(slot.isFree("u2")).toBe(true);
    // the ceiling releases a hung slot
    expect(await slot.upload("hang/3", Buffer.from("6"), "x")).toEqual({ failed: "timeout" });
    expect(slot.isFree("hang")).toBe(false);
    clock += 1_000;
    expect(slot.isFree("hang")).toBe(true);
    const exists = boundedUpload(async () => ({ error: { statusCode: "409", message: "The resource already exists at /secret/path" } }));
    expect(await exists.upload("e/1", Buffer.from("5"), "x")).toBe("exists");
    const failed = boundedUpload(async () => ({ error: { statusCode: "500", message: "/secret/path failed" } }));
    expect(await failed.upload("f/1", Buffer.from("6"), "x")).toEqual({ failed: "http_500" });
  });

  it("N4: a sign-out resets the upload slot; a busy slot means no register (no pending blob left)", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.from("one"));
    r.disk.slotFree = false;
    await startAndPass(r.e);
    expect(calls(r.e, "cloud_register_blob")).toBe(0);
    expect(r.ff.blobs).toHaveLength(0);
    expect(records(r.db)[0]).toMatchObject({ last_error_code: "busy" });
    const before = r.disk.resets;
    r.e.emit("cleared", null);
    expect(r.disk.resets).toBe(before + 1);
  });

  it("T1 (S3): an unexpected error in the step fails the step, not the pass: the pass finishes and reports it", async () => {
    const r = setup();
    const att = emailWithFile(r, 1, Buffer.from("aaa"));
    await startAndPass(r.e);
    r.ff.rows.length = 0;
    r.db.exec("DELETE FROM cloud_sync_state WHERE entity = 'file'");
    void att;
    r.disk.open = async () => {
      throw new Error("boom /secret/path");
    };
    const s = await pass(r.e);
    expect(s?.outcome).toBe("done");
    expect(s?.files).toMatchObject({ stopped: "step_error", errorClass: "Error" });
    expect(JSON.stringify(r.e.logs).includes("/secret/path")).toBe(false);
  });

  it("a 0-byte attachment goes as a row with its text, no blob and no reason; no register", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.alloc(0), { text: "cover note", size: 0 });
    await startAndPass(r.e);
    expect(calls(r.e, "cloud_register_blob")).toBe(0);
    expect(sentRows(r.e)[0]).toMatchObject({ size_bytes: 0, blob_sha256: null, not_saved_reason: null, text_content: "cover note" });
    expect(r.ff.rows).toHaveLength(1);
    const n = fileCalls(r.e).length;
    await pass(r.e);
    expect(fileCalls(r.e).length).toBe(n);
  });

  // ================================================================ eligibility is read at upload time
  describe("F-E: the files step uses the message's eligibility NOW, not the recorded upload state", () => {
    /** An email and a text on the deal, saved online; then one attachment each, not yet sent. */
    async function saved() {
      const r = setup();
      addEmail(r.db, fz(1, 1));
      linkEmail(r.db, fz(2, 1), r.deal, fz(1, 1));
      addText(r.db, fz(3, 1), { externalId: "guid-text-e" });
      linkText(r.db, fz(2, 2), r.deal, fz(3, 1));
      await startAndPass(r.e);
      expect(r.e.server.messages.filter((m) => !m.removed)).toHaveLength(2);
      addEmailAttachment(r.db, fz(5, 1), fz(1, 1), { path: null });
      addTextAttachment(r.db, fz(5, 2), fz(3, 1));
      r.disk.files.set(`/fake/message-attachments/${fz(5, 2)}.jpg`, Buffer.from([1, 2, 3]));
      r.db.exec("DELETE FROM cloud_sync_dirty");
      return r;
    }
    const ids = (r: Rig) => selectFileCandidates(r.db, PROJECT, USER_A, (a) => desiredKind(a, false), new Date("2026-11-14T12:00:00.000Z")).candidates.map((c) => c.attachment.id).sort();

    it("baseline: both attachments are candidates", async () => {
      expect(ids(await saved())).toEqual([fz(5, 1), fz(5, 2)]);
    });
    it("a hidden text's attachment goes, as the hidden text itself does (owner's ruling)", async () => {
      const r = await saved();
      expect(hideText(r.db, r.deal, fz(3, 1))).toBe(1);
      r.db.exec("DELETE FROM cloud_sync_dirty");
      expect(ids(r)).toEqual([fz(5, 1), fz(5, 2)]);
    });
    it("a message unlinked from the deal (its record still live): not a candidate", async () => {
      const r = await saved();
      unlink(r.db, fz(2, 1));
      r.db.exec("DELETE FROM cloud_sync_dirty");
      expect(ids(r)).toEqual([fz(5, 2)]);
    });
    it("a deal no longer eligible (rejected): no candidate", async () => {
      const r = await saved();
      r.db.prepare("UPDATE transactions SET status = 'rejected' WHERE id = ?").run(r.deal);
      r.db.exec("DELETE FROM cloud_sync_dirty");
      expect(ids(r)).toEqual([]);
    });
    it("a deal with a pending or a parked dirty mark: no candidate until the deal's pass answers", async () => {
      const r = await saved();
      r.db.prepare("INSERT INTO cloud_sync_dirty (transaction_id, generation, marked_at) VALUES (?, 1, '2026-11-14T12:00:00.000Z')").run(r.deal);
      expect(ids(r)).toEqual([]);
      r.db.prepare("UPDATE cloud_sync_dirty SET next_attempt_at = '9999-12-31T00:00:00.000Z#1' WHERE transaction_id = ?").run(r.deal);
      expect(ids(r)).toEqual([]);
    });
    it("end to end: an unlink in the same pass is answered first; the unlinked message's attachment never goes", async () => {
      const r = await saved();
      unlink(r.db, fz(2, 1));
      await pass(r.e);
      expect(sentRows(r.e).map((x) => x.local_id)).toEqual([fz(5, 2)]);
      expect(r.disk.reads.length).toBeLessThanOrEqual(1);
    });
  });

  // ================================================================ logs
  it("F-20: no log line carries a file name, a path, a hash or text", async () => {
    const r = setup();
    const bytes = Buffer.from("SECRET-BYTES");
    emailWithFile(r, 1, bytes, { name: "zz-name-token.pdf", text: "zz-text-token" });
    const att2 = emailWithFile(r, 2, Buffer.from("unread"), { name: "zz-name-token-2.pdf" });
    r.disk.failRead.add(`/fake/attachments/${att2}.bin`);
    await startAndPass(r.e);
    expect(r.e.logs.length).toBeGreaterThan(0);
    const all = JSON.stringify(r.e.logs);
    for (const token of ["zz-name-token", "zz-text-token", "/fake/", "attachments/", sha256(bytes), "ENOENT", r.ff.blobs[0].path]) {
      expect(all.includes(token)).toBe(false);
    }
    expect(all).toContain("read_failed");
  });

  // ================================================================ the state answer
  it("F-21: the state answer's storage keys are read; an answer without them leaves storage undefined", () => {
    const ok = (body: Record<string, unknown>) => parseState({ kind: "ok", body: { schema_version: 1, user_id: USER_A, entitled: true, reason: null, ...body } });
    const a = ok({ storage: { used_bytes: 5, quota_bytes: 10, counted_bytes: 7, over_quota: false } });
    expect(a.kind === "state" && a.state.storage).toEqual({ usedBytes: 5, quotaBytes: 10, countedBytes: 7, overQuota: false });
    const b = ok({ storage: { used_bytes: 0, quota_bytes: null } }); // the answer before migration 20261221110000
    expect(b.kind === "state" && b.state.storage).toBeUndefined();
    const m = ok({ storage: { used_bytes: 0, quota_bytes: "x", counted_bytes: -1, over_quota: "yes" } });
    expect(m.kind === "state" && m.state.storage).toEqual({ usedBytes: 0, quotaBytes: null, countedBytes: null, overQuota: false });
    const c = ok({});
    expect(c.kind === "state" && c.state.storage).toBeUndefined();
  });

  // ================================================================ parity with the migration
  describe("fake parity with the migrations", () => {
    const sql = (name: string) => fs.readFileSync(path.join(__dirname, "..", "..", "..", "..", "supabase", "migrations", name), "utf8");
    const M = sql("20261221110000_backlog_4275_file_writes.sql");
    const OFF = sql("20261221115000_backlog_4275_files_off.sql");
    const LIST = sql("20261209110000_backlog_4271_message_scope_storage.sql");
    const TRIM = sql("20270103100000_backlog_4275_quota_trim.sql");
    const helper = fs.readFileSync(path.join(__dirname, "helpers", "fakeFiles.ts"), "utf8");
    it.each([
      "CAP:blob",
      "CAP:rows:files",
      "CAP:bytes:files",
      "GATE:files:register",
      "GATE:files:write",
      "FILE:livelink",
      "FILE:uploaded",
      "FILE:unfenced",
      "FILE:key",
    ])("marker %s is in the migration and in the fake", (marker) => {
      expect(M).toContain(`/*${marker}*/`);
      expect(helper).toContain(marker);
    });
    it.each([
      ...["FGATE:entitled", "FGATE:support", "FGATE:install", "FGATE:active", "FGATE:messages_upload", "FGATE:files_upload"].map((m) => [m, "off"]),
      ...["FGATE:erase_live", "FGATE:files_enabled", "QUOTA:counted", "QUOTA:same_content", "QUOTA:pending_cap", "QUOTA:total"].map((m) => [m, "off"]),
      ...["GATE:files:confirm", "CONFIRM:exists"].map((m) => [m, "off"]),
      ...["LIST:file", "INSTALL:list_rows", "CAP:list_rows"].map((m) => [m, "list"]),
      ...["STORED:unfenced", "TRIM:edge", "TRIM:clear", "TRIM:restart", "TRIM:gap", "TRIM:start", "TRIM:seen", "TRIM:wait"].map((m) => [m, "trim"]),
      ...["TRIM:age", "TRIM:until_fits", "TRIM:hash", "TRIM:detach", "TRIM:fence", "TRIM:done"].map((m) => [m, "trim"]),
    ])("marker %s is in the migration that defines it last (%s) and in the fake", (marker, where) => {
      expect({ off: OFF, list: LIST, trim: TRIM }[where]).toContain(`/*${marker}*/`);
      expect(helper).toContain(marker);
    });
    it("the literals of the gate, the count, the list and the trim", () => {
      expect(OFF).toContain("RETURN 'impersonating';");
      // the count has no condition on purge_requested_at: a fenced blob counts until it is erased
      expect(OFF).toMatch(/INTO v_counted, v_pending\s+FROM public\.cloud_blobs b\s+WHERE b\.owner_user_id = p_user_id;/);
      expect(LIST).toContain("''content_hash'', x.content_hash, ''removed'', x.removed)");
      expect(LIST).toContain("WHERE l.cloud_message_id = t.cloud_message_id AND l.removed_at IS NULL ORDER BY l.id LIMIT 1)', 't.removed_at IS NOT NULL OR d.removed_at IS NOT NULL')  /*LIST:file*/");
      expect(TRIM).toContain("SET blob_id = NULL, not_saved_reason = 'quota_exceeded', trimmed_at = now(), updated_at = now(), version = f.version + 1,");
      expect(TRIM).toContain("encode(sha256(convert_to('trim:' || f.version::text || ':' || f.content_hash, 'UTF8')), 'hex')");
      expect(TRIM).toContain("interval '24 hours'");
      expect(TRIM).toContain("interval '3 hours'");
    });
    it("the trim's new hash is the SHA-256 of trim:<version before>:<old hash> (vectors from shasum -a 256)", () => {
      const ff = new FakeFiles(new FakeServer(USER_A));
      const blob = { id: "b1", owner: USER_A, sha256: "b".repeat(64), size: 1, path: "p", uploaded: true, fenced: false };
      const row = { id: "f1", owner: USER_A, messageKey: "email|m1", localId: "a1", hash: "a".repeat(64), blobId: "b1", removed: false, row: {} };
      const trimmed = (version: number) => {
        ff.blobs = [{ ...blob }];
        ff.rows = [{ ...row, version }];
        ff.trimFile("a1");
        return ff.rows[0];
      };
      expect(trimmed(1)).toMatchObject({ version: 2, blobId: null, removed: false, hash: "ce431ef9e3279103725086cf04814d0d7db58814c9b9e6c164f3935bb3b765a6" });
      expect(trimmed(2)).toMatchObject({ version: 3, hash: "c956574376aefdc753d9751f9c0c0a7143abe87a7f1371304b38e0d3c2514b92" });
      expect(ff.blobs[0].fenced).toBe(true);
    });
    it("the literals the desktop relies on", () => {
      expect(M).toContain("WHEN v_pending >= 40 THEN 'too_many_pending'");
      expect(M).toContain("IF p_size_bytes > 52428800 THEN RETURN jsonb_build_object('ok', false, 'error', 'too_large')");
      expect(M).toContain("char_length(r ->> 'text_content') > 200000");
      expect(M).toContain("NOT IN ('too_large', 'no_local_file', 'quota_exceeded')");
      expect(M).toContain("NOT IN ('none', 'extracted', 'empty', 'not_extracted')");
      expect(M).toContain("AND m.channel_kind = r ->> 'message_channel_kind' AND m.local_message_id = r ->> 'message_local_id'");
      expect(M).toContain("'storage', (SELECT jsonb_build_object('used_bytes', v_used, 'quota_bytes'");
      expect(M).toContain("'over_quota', (q ->> 'counted_bytes')::bigint > (q ->> 'quota_bytes')::bigint)");
      expect(MAX_FILE_BYTES).toBe(52428800);
      expect(TEXT_MAX_CODE_POINTS).toBe(200000);
    });
  });
});
