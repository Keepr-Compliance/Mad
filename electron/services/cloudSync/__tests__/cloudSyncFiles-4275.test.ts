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
import { selectFileCandidates } from "../../db/cloudSyncFilesDb";
import { SET_ATTACHMENT_TEXT_IF_NULL_SQL } from "../../db/attachmentTextExtractionSql";
import {
  FILES_PER_PASS,
  FILES_RETRY_MS,
  FILE_BYTES_PER_PASS,
  buildRow,
  desiredKind,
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
  it("F-4: SKIPPED_FILE_TYPES boundary sweep", () => {
    for (const p of SKIPPED_FILE_TYPES.mimePrefixes) {
      expect(isSkippedType(`${p}x-anything`, "a.pdf")).toBe(true);
      expect(isSkippedType(`${p.toUpperCase()}MP4`, null)).toBe(true);
      expect(isSkippedType(p.slice(0, -1), null)).toBe(false); // "audio" without the slash
      expect(isSkippedType(`${p.slice(0, -1)}x/y`, null)).toBe(false);
    }
    for (const ext of SKIPPED_FILE_TYPES.extensions) {
      expect(isSkippedType(null, `voice${ext}`)).toBe(true);
      expect(isSkippedType("", `VOICE${ext.toUpperCase()}`)).toBe(true);
      expect(isSkippedType("application/octet-stream", `clip${ext}`)).toBe(true);
      expect(isSkippedType("application/pdf", `clip${ext}`)).toBe(false); // a specific non-media type wins
      expect(isSkippedType(null, `clip${ext}.pdf`)).toBe(false);
      expect(isSkippedType(null, `clip${ext}x`)).toBe(false);
    }
    for (const t of ["application/pdf", "image/jpeg", "image/heic", "text/plain", "application/ogg", "application/vnd.ms-excel"]) {
      expect(isSkippedType(t, "file.bin")).toBe(false);
    }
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
      attachment: { id: fz(5, 1), filename: "a\u0000b.pdf", mime_type: "application/pdf", file_size_bytes: 1, has_path: 1, text_bytes: 3, message_row_id: null, external_id: null, channel: null, email_row_id: fz(1, 1) },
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
  it("F-12: quota_exceeded: one register per pass, the rest go as quota_exceeded rows with their text; over_quota in the state: no register", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    for (let i = 1; i <= 3; i++) emailWithFile(r, i, Buffer.from(`too-big-${i}`), { text: `text ${i}` });
    await startAndPass(r.e);
    expect(calls(r.e, "cloud_register_blob")).toBe(1);
    expect(sentRows(r.e)).toHaveLength(3);
    expect(sentRows(r.e).every((x) => x.not_saved_reason === "quota_exceeded" && typeof x.text_content === "string")).toBe(true);
    expect(r.ff.uploads).toHaveLength(0);
    // the next pass tries once more (there may be room now), and again stops at the first refusal
    await pass(r.e);
    expect(calls(r.e, "cloud_register_blob")).toBe(2);
    // the server says the account is over its limit: no register at all, nothing re-sent
    stateStorage(r.e, { used_bytes: 10, quota_bytes: 4, counted_bytes: 10, over_quota: true });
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

  it("F-19: a row rejected parent_missing is recorded and not re-sent until something changes", async () => {
    const r = setup();
    emailWithFile(r, 1, Buffer.from("%PDF orphan"));
    r.ff.intercept = (fn, args) => {
      if (fn !== "cloud_upsert_files") return undefined;
      const rows = args.p_rows as Array<Record<string, unknown>>;
      return { data: { ok: true, results: rows.map((x) => ({ local_id: x.local_id, status: "rejected", reason: "parent_missing" })) }, error: null, status: 200 };
    };
    await startAndPass(r.e);
    expect(records(r.db)).toEqual([expect.objectContaining({ cloud_id: null, last_error_code: "parent_missing" })]);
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
      r.db.exec("DELETE FROM cloud_sync_dirty");
      return r;
    }
    const ids = (r: Rig) => selectFileCandidates(r.db, PROJECT, USER_A, (a) => desiredKind(a, false)).map((c) => c.attachment.id).sort();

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
  describe("fake parity with migration 20261221110000", () => {
    const M = fs.readFileSync(path.join(__dirname, "..", "..", "..", "..", "supabase", "migrations", "20261221110000_backlog_4275_file_writes.sql"), "utf8");
    const helper = fs.readFileSync(path.join(__dirname, "helpers", "fakeFiles.ts"), "utf8");
    it.each([
      "FGATE:entitled",
      "FGATE:install",
      "FGATE:active",
      "FGATE:messages_upload",
      "FGATE:files_upload",
      "FGATE:erase_live",
      "FGATE:files_enabled",
      "QUOTA:counted",
      "QUOTA:same_content",
      "QUOTA:pending_cap",
      "QUOTA:total",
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
