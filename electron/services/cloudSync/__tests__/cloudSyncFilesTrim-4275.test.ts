/**
 * @jest-environment node
 *
 * BACKLOG-4275 — files that leave the online storage when its limit is lowered: the desktop notices, lets the server
 * decide, brings the files back when there is room, and does not read refused files over and over.
 *
 * The server is the FakeServer plus helpers/fakeFiles.ts (transcribed from the migrations; parity test in
 * cloudSyncFiles-4275.test.ts). Local rows are written with the producers' own statements. After every test the
 * attachments table and the stored files are compared with what they were (T-12). Ids are all-zero-style; file names are
 * invented. No network, no Electron.
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertDeal, PROJECT, USER_A } from "./helpers/fixtures";
import { makeEngine, pass, startAndPass, type Engine } from "./helpers/engine";
import { FakeServer } from "./helpers/fakeServer";
import { FakeDisk, FakeFiles, sha256 } from "./helpers/fakeFiles";
import { addEmail, fz, linkEmail, unlink } from "./helpers/messageFixtures";
import { FILE_RECONCILE_ID, HELD_TRIES_PER_DAY, noteHeldTry } from "../../db/cloudSyncFilesDb";
import { SET_ATTACHMENT_TEXT_IF_NULL_SQL } from "../../db/attachmentTextExtractionSql";
import { FILES_PER_PASS, FILES_RETRY_MS } from "../files";

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;

interface Rig {
  db: TestDb;
  e: Engine;
  ff: FakeFiles;
  disk: FakeDisk;
  deal: string;
  local: string;
}
let rig: Rig;

const localState = (r: Rig) => JSON.stringify([r.db.prepare("SELECT * FROM attachments ORDER BY id").all(), [...r.disk.files].map(([p, b]) => [p, sha256(b)])]);

function setup(): Rig {
  const db = freshDb();
  enableUser(db);
  const deal = dealId();
  insertDeal(db, deal);
  const server = new FakeServer(USER_A);
  const ff = new FakeFiles(server);
  const disk = new FakeDisk(ff);
  const e = makeEngine(db, { server, files: disk });
  server.messagesUpload = true;
  rig = { db, e, ff, disk, deal, local: "" };
  return rig;
}

const pathOf = (n: number) => `/fake/attachments/${fz(5, n)}.bin`;
const bytesOf = (n: number, size = 10) => Buffer.from(`${n}`.padStart(size, "x"));

/**
 * Email number n (n is also its age: a higher number is newer) with one downloaded attachment, written with the
 * statement of attachmentDbService.ts:74-89. `size` null: the row names no size.
 */
function mail(r: Rig, n: number, o: { bytes?: Buffer; size?: number | null; deal?: string } = {}): string {
  const sentAt = new Date(Date.UTC(2026, 0, n)).toISOString();
  addEmail(r.db, fz(1, n), { sentAt, receivedAt: sentAt });
  linkEmail(r.db, fz(2, n), o.deal ?? r.deal, fz(1, n));
  const bytes = o.bytes ?? bytesOf(n);
  r.db
    .prepare(
      `INSERT INTO attachments (
      id, email_id, external_message_id, filename, mime_type, file_size_bytes, storage_path,
      provider_attachment_id, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)`,
    )
    .run(fz(5, n), fz(1, n), `ext-${fz(1, n)}`, `paper-${n}.pdf`, "application/pdf", o.size === undefined ? bytes.length : o.size, pathOf(n), null);
  r.disk.files.set(pathOf(n), bytes);
  r.local = localState(r);
  return fz(5, n);
}

const mails = (r: Rig, from: number, to: number) => {
  for (let n = from; n <= to; n++) mail(r, n);
};
/** One server answer in place of the fake's own (FakeFiles.intercept). */
const answer = (data: unknown) => ({ data, error: null, status: 200 });
const advance = (r: Rig, ms: number) => (r.e.clock.now = new Date(r.e.clock.now.getTime() + ms));
const calls = (r: Rig, fn: string) => r.e.server.callsTo(fn).length;
const fileLists = (r: Rig) => r.e.server.callsTo("cloud_list_install_rows").filter((c) => c.args.p_kind === "file").length;
const dealLists = (r: Rig) => r.e.server.callsTo("cloud_list_install_rows").filter((c) => c.args.p_kind === "deal").length;
const sentRows = (r: Rig) => r.e.server.callsTo("cloud_upsert_files").flatMap((c) => c.args.p_rows as Array<Record<string, unknown>>);
const record = (r: Rig, n: number) =>
  r.db.prepare("SELECT last_status, last_error_code, cloud_version FROM cloud_sync_state WHERE entity = 'file' AND local_id = ?").get(fz(5, n)) as {
    last_status: string;
    last_error_code: string | null;
    cloud_version: number;
  };
const statuses = (r: Rig) => r.db.prepare("SELECT local_id, last_status FROM cloud_sync_state WHERE entity = 'file' ORDER BY local_id").all();
const marker = (r: Rig) =>
  r.db.prepare("SELECT last_status, cloud_version FROM cloud_sync_state WHERE entity = 'switch' AND local_id = ?").get(FILE_RECONCILE_ID) as
    | { last_status: string; cloud_version: number }
    | undefined;
const onlineRow = (r: Rig, n: number) => r.ff.rows.find((x) => x.localId === fz(5, n) && !x.removed);
/** The numbers of the emails whose attachment is online with its bytes. */
const online = (r: Rig) =>
  r.ff.rows
    .filter((x) => !x.removed && r.ff.blobs.some((b) => b.id === x.blobId && b.uploaded && !b.fenced))
    .map((x) => Number(x.localId.slice(-12)))
    .sort((a, b) => a - b);
const readNumbers = (r: Rig, since = 0) => r.disk.reads.slice(since).map((p) => Number(p.slice(-16, -4)));

/** Files 1..n saved online, and the daily comparison just done. */
async function savedOnline(n: number): Promise<Rig> {
  const r = setup();
  mails(r, 1, n);
  await startAndPass(r.e);
  for (let i = FILES_PER_PASS; i < n; i += FILES_PER_PASS) await pass(r.e);
  await pass(r.e);
  expect(online(r)).toHaveLength(n);
  expect(marker(r)).toEqual({ last_status: "ok", cloud_version: 0 });
  return r;
}

afterEach(() => {
  // T-12: whatever happened online, nothing on this computer was deleted or changed; every opened file was closed.
  expect(localState(rig)).toBe(rig.local);
  expect(rig.disk.openHandles).toBe(0);
});

describe(`Keepr Cloud files and the storage limit [${DRIVER}]`, () => {
  // ================================================================ noticing
  it("T-1: a file taken away online is noticed within a day, by one list and one row with its old blob; no file is read; it comes back when there is room", async () => {
    const r = await savedOnline(3);
    r.ff.trimFile(fz(5, 1));
    r.ff.eraseFenced();
    r.ff.quotaBytes = 25;
    const [lists, sent, reads] = [fileLists(r), sentRows(r).length, r.disk.reads.length];
    await pass(r.e); // not due yet
    expect(fileLists(r)).toBe(lists);
    advance(r, DAY);
    await pass(r.e);
    expect(fileLists(r)).toBe(lists + 1);
    expect(sentRows(r).slice(sent)).toEqual([expect.objectContaining({ local_id: fz(5, 1), blob_sha256: sha256(bytesOf(1)), not_saved_reason: null })]);
    expect(record(r, 1)).toMatchObject({ last_error_code: "blob_unavailable", cloud_version: 0 });
    expect(record(r, 1).last_status).toMatch(/^failed:[0-9a-f]{32}\|-$/);
    await pass(r.e);
    expect(r.disk.reads.length).toBe(reads);
    expect(onlineRow(r, 1)!.row).toMatchObject({ filename: "paper-1.pdf", not_saved_reason: "quota_exceeded" });
    r.ff.quotaBytes = 30;
    await pass(r.e);
    expect(online(r)).toEqual([1, 2, 3]);
  });

  it("T-1b: the same room when the state comes with cloud_desktop_state: a held file is not read while it does not fit, and is back in the first pass with room", async () => {
    const r = setup();
    r.ff.server.desktop.serverStep = 1;
    r.ff.quotaBytes = 25;
    mails(r, 1, 3);
    await startAndPass(r.e);
    await pass(r.e);
    const [held] = [1, 2, 3].filter((n) => !online(r).includes(n));
    expect(online(r)).toHaveLength(2);
    const reads = r.disk.reads.length;
    for (let i = 0; i < 3; i++) await pass(r.e);
    expect([r.disk.reads.length, onlineRow(r, held)!.row.not_saved_reason]).toEqual([reads, "quota_exceeded"]);
    r.ff.quotaBytes = 30;
    await pass(r.e);
    expect(online(r)).toEqual([1, 2, 3]);
    expect([calls(r, "get_my_cloud_autosave_state"), calls(r, "cloud_desktop_state")]).toEqual([0, 6]);
  });

  it("T-2: the online row only carries another hash: the bytes stay online, nothing is read, registered or fenced", async () => {
    const r = await savedOnline(2);
    onlineRow(r, 1)!.hash = "e".repeat(64);
    const [reads, regs] = [r.disk.reads.length, calls(r, "cloud_register_blob")];
    advance(r, DAY);
    await pass(r.e);
    await pass(r.e);
    expect(r.disk.reads.length).toBe(reads);
    expect(calls(r, "cloud_register_blob")).toBe(regs);
    expect(r.ff.blobs.map((b) => b.fenced)).toEqual([false, false]);
    expect(online(r)).toEqual([1, 2]);
    expect(record(r, 1).last_status).toMatch(new RegExp(`^saved:[0-9a-f]{32}\\|${sha256(bytesOf(1))}$`));
  });

  it("T-3: the same with a full account and the stored file gone from this computer: no row without the bytes is ever sent", async () => {
    const r = await savedOnline(2);
    onlineRow(r, 1)!.hash = "e".repeat(64);
    r.ff.quotaBytes = 1;
    r.disk.files.delete(pathOf(1));
    r.local = localState(r);
    const sent = sentRows(r).length;
    advance(r, DAY);
    await pass(r.e);
    await pass(r.e);
    expect(sentRows(r).slice(sent).map((x) => x.blob_sha256)).toEqual([sha256(bytesOf(1))]);
    expect(online(r)).toEqual([1, 2]);
    expect(r.ff.blobs.some((b) => b.fenced)).toBe(false);
  });

  it("T-7: a list that fails (no connection, a refusal, no rows, the second page): nothing is marked, the deals are compared and new files go up in the same pass, and only the file list waits", async () => {
    const page1 = answer({ ok: true, rows: [], next_after: fz(9, 1) });
    const failures: Array<(n: number) => unknown> = [
      () => new Error("socket hang up"),
      () => answer({ ok: false, error: "busy" }),
      () => answer({ ok: true, next_after: null }),
      (n) => (n % 2 === 1 ? page1 : new Error("socket hang up")),
    ];
    for (const [i, failure] of failures.entries()) {
      const r = await savedOnline(2);
      const before = statuses(r);
      let n = 0;
      r.ff.intercept = (fn) => (fn === "cloud_list_install_rows" ? failure(++n) : undefined);
      mail(r, 3);
      advance(r, DAY);
      const [files, deals] = [fileLists(r), dealLists(r)];
      expect((await pass(r.e)).outcome).toBe("done");
      const perTry = i === 3 ? 2 : 1;
      expect(fileLists(r)).toBe(files + perTry);
      expect(dealLists(r)).toBe(deals + 1);
      expect(statuses(r).slice(0, 2)).toEqual(before);
      expect(online(r)).toEqual([1, 2, 3]);
      expect(marker(r)).toEqual({ last_status: "failed", cloud_version: 1 });
      advance(r, 14 * MIN);
      await pass(r.e);
      expect(fileLists(r)).toBe(files + perTry);
      advance(r, MIN);
      await pass(r.e);
      expect(fileLists(r)).toBe(files + 2 * perTry);
      advance(r, 15 * MIN);
      await pass(r.e); // the wait doubled
      expect(fileLists(r)).toBe(files + 2 * perTry);
      expect(dealLists(r)).toBe(deals + 1);
      expect(statuses(r).slice(0, 2)).toEqual(before);
    }
  });

  it("T-7b: an ok list with no rows at all: every file is checked with its own blob; none is read, uploaded or forgotten", async () => {
    const r = await savedOnline(3);
    const before = statuses(r);
    const [reads, uploads] = [r.disk.reads.length, r.ff.uploads.length];
    r.ff.intercept = (fn) => (fn === "cloud_list_install_rows" ? answer({ ok: true, rows: [], next_after: null }) : undefined);
    advance(r, DAY);
    await pass(r.e);
    expect([r.disk.reads.length, r.ff.uploads.length]).toEqual([reads, uploads]);
    expect(statuses(r)).toEqual(before);
    expect(online(r)).toEqual([1, 2, 3]);
  });

  it("T-24: one list a day over three days of hourly passes; a clock set back a year does not stop it", async () => {
    const r = await savedOnline(1);
    const n = fileLists(r);
    for (let h = 0; h < 72; h++) {
      advance(r, HOUR);
      await pass(r.e);
    }
    expect(fileLists(r)).toBe(n + 3);
    advance(r, -365 * DAY);
    await pass(r.e);
    await pass(r.e);
    expect(fileLists(r)).toBe(n + 4);
    advance(r, DAY);
    await pass(r.e);
    expect(fileLists(r)).toBe(n + 5);
  });

  it("T-13: turned off, signed out or marked by another run while the list is under way: nothing is marked", async () => {
    const during: Array<(r: Rig) => void> = [
      (r) => void r.db.prepare("UPDATE cloud_sync_settings SET enabled = 0").run(),
      (r) => void (r.e.authUser.id = null),
      (r) => void r.db.prepare("UPDATE cloud_sync_state SET updated_at = ? WHERE local_id = ?").run("2026-01-01T00:00:00.000Z", FILE_RECONCILE_ID),
    ];
    for (const act of during) {
      const r = await savedOnline(2);
      r.ff.trimFile(fz(5, 1));
      const before = statuses(r);
      let after: unknown = null;
      r.ff.intercept = (fn) => {
        if (fn === "cloud_list_install_rows") act(r);
        if (fn === "cloud_upsert_files") after = statuses(r); // only a marked file is sent
        return undefined;
      };
      advance(r, DAY);
      await pass(r.e);
      expect(after).toBeNull();
      expect(statuses(r)).toEqual(before);
    }
  });

  it("T-14: no record says that bytes are online: no list in three days, and no marker", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    mails(r, 1, 2);
    await startAndPass(r.e);
    for (let d = 0; d < 3; d++) {
      advance(r, DAY);
      await pass(r.e);
    }
    expect(statuses(r)).toHaveLength(2);
    expect(fileLists(r)).toBe(0);
    expect(marker(r)).toBeUndefined();
  });

  it("T-10: the app closes after the marks, or before the server's answer to the row is recorded: the same end", async () => {
    for (const commits of [false, true]) {
      const r = await savedOnline(2);
      r.ff.trimFile(fz(5, 1));
      onlineRow(r, 2)!.hash = "e".repeat(64);
      let lose = true;
      r.ff.intercept = (fn, args) => {
        if (fn !== "cloud_upsert_files" || !lose) return undefined;
        lose = false;
        if (commits) (r.ff as unknown as { handle(f: string, a: unknown): unknown }).handle(fn, args);
        return new Error("socket hang up");
      };
      advance(r, DAY);
      await pass(r.e);
      expect(record(r, 1).last_status).toMatch(new RegExp(`^failed:[0-9a-f]{32}\\|${sha256(bytesOf(1))}$`));
      const lists = fileLists(r);
      await pass(r.e);
      await pass(r.e);
      expect(fileLists(r)).toBe(lists);
      expect(online(r)).toEqual([1, 2]);
      expect(record(r, 1)).toMatchObject({ last_error_code: null });
    }
  });

  it("T-10b: the marks and the marker are one transaction: when the marker cannot be written, nothing is marked", async () => {
    const r = await savedOnline(2);
    r.ff.trimFile(fz(5, 1));
    const before = statuses(r);
    r.db.exec(`CREATE TRIGGER t_no_marker BEFORE UPDATE ON cloud_sync_state WHEN NEW.local_id = '${FILE_RECONCILE_ID}' BEGIN SELECT RAISE(ABORT, 'disk full'); END`);
    mail(r, 3);
    advance(r, DAY);
    expect((await pass(r.e)).outcome).toBe("done");
    expect(statuses(r).slice(0, 2)).toEqual(before);
    expect(online(r)).toEqual([2, 3]); // the step went on
    r.db.exec("DROP TRIGGER t_no_marker");
    await pass(r.e);
    await pass(r.e);
    expect(online(r)).toEqual([1, 2, 3]);
  });

  // ================================================================ bringing back
  it("T-5: room for exactly two of five: the two newest come back, the others are not read", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    mails(r, 1, 5);
    await startAndPass(r.e);
    expect(online(r)).toEqual([]);
    r.ff.quotaBytes = 20;
    const reads = r.disk.reads.length;
    await pass(r.e);
    await pass(r.e);
    expect(online(r)).toEqual([4, 5]);
    expect(readNumbers(r, reads)).toEqual([5, 4]);
  });

  it("T-19: 60 held files and room for all of them: all are online after three passes", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    mails(r, 1, 60);
    await startAndPass(r.e);
    await pass(r.e);
    await pass(r.e);
    expect(statuses(r)).toHaveLength(60);
    expect(online(r)).toEqual([]);
    for (let i = 0; i < HELD_TRIES_PER_DAY; i++) noteHeldTry(r.db, PROJECT, USER_A, fz(5, 1), r.e.clock.now); // the day's tries are used up
    r.ff.quotaBytes = 10_000;
    await pass(r.e);
    expect(online(r)).toHaveLength(25);
    const s = await pass(r.e);
    expect(s.files).toMatchObject({ considered: 25, held: 10, budgetExhausted: true });
    await pass(r.e);
    expect(online(r)).toHaveLength(60);
  });

  it("T-20: held files whose size is not in the row: opened, not read, to learn it; the one that fits comes back at once, the others are not opened again", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    for (let n = 1; n <= 3; n++) mail(r, n, { size: null, bytes: bytesOf(n, n === 1 ? 5 : 50) });
    await startAndPass(r.e);
    // records of an app that kept no size
    r.db.prepare("UPDATE cloud_sync_state SET last_status = substr(last_status, 1, instr(last_status, '|')) || '-' WHERE entity = 'file'").run();
    r.ff.quotaBytes = 10;
    const [reads, opens] = [r.disk.reads.length, r.disk.opens.length];
    await pass(r.e);
    expect(online(r)).toEqual([1]);
    expect(readNumbers(r, reads)).toEqual([1]);
    expect(r.disk.opens.length).toBe(opens + 3);
    expect(record(r, 2).last_status).toMatch(/\|n50$/);
    await pass(r.e);
    advance(r, 23 * HOUR);
    await pass(r.e);
    expect(r.disk.opens.length).toBe(opens + 3);
    r.ff.quotaBytes = 60;
    await pass(r.e);
    expect(online(r)).toEqual([1, 3]);
  });

  it("T-21: a row that names too small a size, and a server that refuses what seemed to fit: 30 passes read each file at most once", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    mail(r, 1, { size: 1 });
    await startAndPass(r.e);
    r.db.prepare("UPDATE cloud_sync_state SET last_status = substr(last_status, 1, instr(last_status, '|')) || '-' WHERE entity = 'file'").run();
    r.ff.quotaBytes = 5;
    let reads = r.disk.reads.length;
    for (let i = 0; i < 30; i++) await pass(r.e);
    expect(r.disk.reads.length).toBe(reads);
    // the state answer promises room that register does not grant
    r.ff.quotaBytes = 100;
    r.ff.intercept = (fn) => (fn === "cloud_register_blob" ? answer({ ok: false, error: "quota_exceeded" }) : undefined);
    reads = r.disk.reads.length;
    for (let i = 0; i < 30; i++) await pass(r.e);
    expect(r.disk.reads.length).toBe(reads + 1);
    r.ff.intercept = null;
    r.ff.quotaBytes = 200;
    await pass(r.e);
    expect(online(r)).toEqual([1]);
  });

  it("T-8: a new file goes before every returning one", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    mails(r, 1, 30);
    await startAndPass(r.e);
    await pass(r.e);
    r.ff.quotaBytes = 10_000;
    mail(r, 0);
    const reads = r.disk.reads.length;
    await pass(r.e);
    expect(readNumbers(r, reads).slice(0, 3)).toEqual([0, 30, 29]);
  });

  // ================================================================ no reading over and over
  it("T-4: 30 held files that do not fit: no read for a day, then at most 25 a day in all, and every file has its turn", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    const other = dealId();
    insertDeal(r.db, other);
    for (let n = 1; n <= 30; n++) mail(r, n, { deal: n > 24 ? other : r.deal });
    await startAndPass(r.e);
    await pass(r.e);
    expect(r.disk.reads).toHaveLength(30);
    const day = async () => {
      const from = r.disk.reads.length;
      for (let h = 0; h < 24; h++) {
        await pass(r.e);
        advance(r, HOUR);
      }
      return readNumbers(r, from);
    };
    expect(await day()).toEqual([]);
    const second = await day();
    expect(second).toHaveLength(HELD_TRIES_PER_DAY);
    const third = await day();
    expect(third).toHaveLength(HELD_TRIES_PER_DAY);
    expect(new Set([...second, ...third]).size).toBe(30);
    expect(calls(r, "cloud_register_blob")).toBe(30 + 2 * HELD_TRIES_PER_DAY);
    expect(r.ff.uploads).toHaveLength(0);
  });

  it("T-9: the same content came online with another message: a daily try finds it, with nothing uploaded", async () => {
    const r = setup();
    r.ff.quotaBytes = 4;
    mail(r, 1);
    await startAndPass(r.e);
    r.ff.blobs.push({ id: fz(9, 1), owner: USER_A, sha256: sha256(bytesOf(1)), size: 10, path: "p", uploaded: true, fenced: false });
    await pass(r.e);
    expect(online(r)).toEqual([]);
    expect(r.ff.storage(USER_A)).toMatchObject({ over_quota: true }); // even then
    advance(r, DAY);
    await pass(r.e);
    expect(online(r)).toEqual([1]);
    expect(r.ff.uploads).toHaveLength(0);
  });

  it("T-6: a lowered limit, the trim, the erase and 60 hourly passes: the oldest go, uploads and trims stop, a raise brings the newest back", async () => {
    const r = await savedOnline(5);
    r.ff.quotaBytes = 25;
    const uploads = r.ff.uploads.length;
    const trimmed: number[] = [];
    const round = async () => {
      advance(r, HOUR);
      trimmed.push(r.ff.eraseRun(USER_A, r.e.clock.now.getTime()).trimmed);
      await pass(r.e);
    };
    for (let i = 0; i < 60; i++) await round();
    expect(trimmed.filter((n) => n > 0)).toEqual([3]);
    expect(r.ff.uploads.length).toBe(uploads);
    expect(online(r)).toEqual([4, 5]);
    r.ff.quotaBytes = 40;
    for (let i = 0; i < 30; i++) await round();
    expect(online(r)).toEqual([2, 3, 4, 5]);
    expect(trimmed.filter((n) => n > 0)).toEqual([3]);
    expect(r.ff.uploads.length).toBe(uploads + 2);
  });

  // ================================================================ races and refusals
  it("T-11: the blob is taken away between register's answer and the row: nothing is recorded as saved; the next passes repair it", async () => {
    const r = await savedOnline(1);
    mail(r, 2, { bytes: bytesOf(1) }); // the same content in another message
    r.ff.intercept = (fn) => {
      if (fn === "cloud_upsert_files" && !r.ff.blobs[0].fenced) r.ff.trimFile(fz(5, 1));
      return undefined;
    };
    await pass(r.e);
    expect(record(r, 2)).toMatchObject({ last_error_code: "blob_unavailable" });
    expect(record(r, 2).last_status).toBe("failed:-|-");
    r.ff.intercept = null;
    await pass(r.e);
    expect(online(r)).toEqual([2]);
    advance(r, DAY);
    await pass(r.e);
    await pass(r.e);
    expect(online(r)).toEqual([1, 2]);
  });

  it("T-11b: the limit is lowered between register and the row: the row keeps its bytes", async () => {
    const r = setup();
    mail(r, 1);
    r.ff.intercept = (fn) => {
      if (fn === "cloud_upsert_files") r.ff.quotaBytes = 1;
      return undefined;
    };
    await startAndPass(r.e);
    await pass(r.e);
    expect(online(r)).toEqual([1]);
    expect(sentRows(r)).toHaveLength(1);
  });

  it("T-15: a support session on the account: the step stops at the first refusal and waits 15 minutes; the pass is not a failure", async () => {
    const r = setup();
    r.ff.impersonating = true;
    mails(r, 1, 3);
    const s = await startAndPass(r.e);
    expect(s?.files).toMatchObject({ stopped: "impersonating" });
    expect(r.disk.reads).toHaveLength(1);
    advance(r, FILES_RETRY_MS - 1);
    await pass(r.e);
    expect(r.disk.reads).toHaveLength(1);
    r.ff.impersonating = false;
    advance(r, 1);
    await pass(r.e);
    expect(online(r)).toEqual([1, 2, 3]);
  });

  it("T-18, T-22: a message taken off its deal and put back while the storage is full: the file's name and text are online after one try, then it is held; its bytes follow when there is room", async () => {
    const r = await savedOnline(1);
    r.db.prepare(SET_ATTACHMENT_TEXT_IF_NULL_SQL).run("late text", fz(5, 1));
    r.local = localState(r);
    await pass(r.e); // the text is online before the message goes: only the message's return can send the file again
    expect(onlineRow(r, 1)!.row).toMatchObject({ text_content: "late text" });
    unlink(r.db, fz(2, 1));
    await pass(r.e);
    expect(onlineRow(r, 1)).toBeUndefined();
    r.ff.eraseFenced();
    r.ff.quotaBytes = 4;
    linkEmail(r.db, fz(2, 9), r.deal, fz(1, 1));
    const reads = r.disk.reads.length;
    for (let i = 0; i < 10; i++) await pass(r.e);
    expect(onlineRow(r, 1)?.row).toMatchObject({ filename: "paper-1.pdf", text_content: "late text", not_saved_reason: "quota_exceeded" });
    expect(r.disk.reads.length).toBe(reads + 1);
    r.ff.quotaBytes = 100;
    await pass(r.e);
    expect(online(r)).toEqual([1]);
  });

  it("T-22b: the comparison finds the row itself gone: after one try the name is online again, though the bytes do not fit", async () => {
    const r = await savedOnline(1);
    r.ff.trimFile(fz(5, 1));
    r.ff.eraseFenced();
    onlineRow(r, 1)!.removed = true;
    r.ff.quotaBytes = 4;
    advance(r, DAY);
    await pass(r.e);
    await pass(r.e);
    expect(onlineRow(r, 1)?.row).toMatchObject({ filename: "paper-1.pdf", not_saved_reason: "quota_exceeded" });
  });

  it("T-23: a file to check whose deal the server does not find: it waits with its blob remembered, instead of asking in every pass", async () => {
    const r = await savedOnline(1);
    onlineRow(r, 1)!.hash = "e".repeat(64);
    r.ff.intercept = (fn) => (fn === "cloud_upsert_files" ? answer({ ok: false, error: "not_found" }) : undefined);
    const n = calls(r, "cloud_upsert_files");
    advance(r, DAY);
    for (let i = 0; i < 30; i++) {
      await pass(r.e);
      advance(r, MIN);
    }
    expect(calls(r, "cloud_upsert_files")).toBe(n + 1);
    expect(record(r, 1).last_status).toContain(sha256(bytesOf(1)));
    r.ff.intercept = null;
    await pass(r.e);
    expect(online(r)).toEqual([1]);
    expect(record(r, 1)).toMatchObject({ last_error_code: null });
  });

  it("OFF-3: attachments switched off after files went up, and nothing differs online: one list a day, no other file call, no read", async () => {
    const r = await savedOnline(2);
    r.ff.filesUpload = false;
    const [lists, reads, ups, regs] = [fileLists(r), r.disk.reads.length, calls(r, "cloud_upsert_files"), calls(r, "cloud_register_blob")];
    for (let h = 0; h < 48; h++) {
      advance(r, HOUR);
      await pass(r.e);
    }
    expect(fileLists(r)).toBe(lists + 2);
    expect([r.disk.reads.length, calls(r, "cloud_upsert_files"), calls(r, "cloud_register_blob")]).toEqual([reads, ups, regs]);
  });
});
