/**
 * @jest-environment node
 *
 * BACKLOG-4275 — while attachments are off, the attachments step makes the calls it always made. Each case runs the same
 * passes over more than two days and pins, literally, every server call, every opened and read file, and the records the
 * step leaves. The literals were recorded before the daily file comparison existed; `desktop_state`, the question a
 * server without that function is asked once an hour (BACKLOG-4294), was added to them.
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertDeal, USER_A } from "./helpers/fixtures";
import { makeEngine, pass, startAndPass } from "./helpers/engine";
import { FakeServer } from "./helpers/fakeServer";
import { FakeDisk, FakeFiles } from "./helpers/fakeFiles";
import { addEmail, fz, linkEmail } from "./helpers/messageFixtures";

const MIN = 60_000;
const HOUR = 60 * MIN;
/** When each pass after the first runs, counted from the first. */
const AT = [1 * MIN, 14 * MIN, 16 * MIN, 2 * HOUR, 23 * HOUR, 24 * HOUR + 5 * MIN, 24 * HOUR + 6 * MIN, 49 * HOUR];

/** The statement of attachmentDbService.ts:74-89 (a downloaded email attachment); size as given, NULL for one of them. */
function emailWithFile(db: TestDb, disk: FakeDisk, n: number, deal: string, size: number | null): void {
  addEmail(db, fz(1, n));
  linkEmail(db, fz(2, n), deal, fz(1, n));
  const bytes = Buffer.from(`%PDF-1.7 fake ${n}`);
  const p = `/fake/attachments/${fz(5, n)}.bin`;
  db.prepare(
    `INSERT INTO attachments (
      id, email_id, external_message_id, filename, mime_type, file_size_bytes, storage_path,
      provider_attachment_id, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)`,
  ).run(fz(5, n), fz(1, n), `ext-${fz(1, n)}`, "inspection-summary.pdf", "application/pdf", size, p, null);
  disk.files.set(p, bytes);
}

/** One string per pass: the calls (name, kind, number of rows) and the opened and read files, in order. */
async function run(off: (s: { server: FakeServer; ff: FakeFiles }) => void): Promise<{ log: string[]; rows: unknown[] }> {
  const db = freshDb();
  enableUser(db);
  const deal = dealId();
  insertDeal(db, deal);
  const server = new FakeServer(USER_A);
  const ff = new FakeFiles(server);
  const disk = new FakeDisk(ff);
  const e = makeEngine(db, { server, files: disk });
  server.messagesUpload = true;
  off({ server, ff });
  // the state answer's storage keys of a person with nothing online (20261221110000:517-520)
  const prev = server.override;
  server.override = (fn, args) =>
    fn === "get_my_cloud_autosave_state"
      ? { data: { ...(server.respond(fn, args) as object), storage: { used_bytes: 0, quota_bytes: 5368709120, counted_bytes: 0, over_quota: false } }, error: null, status: 200 }
      : prev?.(fn, args);
  for (let n = 1; n <= 3; n++) emailWithFile(db, disk, n, deal, n === 2 ? null : 15);
  const log: string[] = [];
  let cur: string[] = [];
  const push = server.calls.push.bind(server.calls);
  server.calls.push = (...calls) => {
    for (const c of calls) {
      const kind = typeof c.args.p_kind === "string" ? `(${c.args.p_kind})` : "";
      const rows = Array.isArray(c.args.p_rows) ? `[${c.args.p_rows.length}]` : "";
      cur.push(c.fn.replace(/^cloud_/, "") + kind + rows);
    }
    return push(...calls);
  };
  const open = disk.open.bind(disk);
  disk.open = async (p) => {
    cur.push(`open:${p.slice(-5, -4)}`);
    const f = await open(p);
    return f && { ...f, read: () => (cur.push(`read:${p.slice(-5, -4)}`), f.read()) };
  };
  const start = e.clock.now.getTime();
  await startAndPass(e);
  log.push(cur.join(" "));
  for (const at of AT) {
    cur = [];
    e.clock.now = new Date(start + at);
    expect((await pass(e)).outcome).toBe("done");
    log.push(cur.join(" "));
  }
  const rows = db.prepare("SELECT entity, local_id, last_status, cloud_version FROM cloud_sync_state WHERE entity IN ('file', 'switch') ORDER BY entity, local_id").all();
  return { log, rows };
}

const ASK = "desktop_state ";
const FIRST = ASK + "get_my_cloud_autosave_state claim_install upsert_deal upsert_messages[3] mark_deal_synced list_install_rows(message) todo_pull";
const QUIET = "get_my_cloud_autosave_state todo_pull";
const DAILY = "get_my_cloud_autosave_state list_install_rows(deal) list_install_rows(party) list_install_rows(message) todo_pull";
/** The one file the step opens before the first refusal; the next try waits 15 minutes. */
const TRY = " open:1 read:1 register_blob";
const REFUSED = [FIRST + TRY, QUIET, QUIET, QUIET + TRY, ASK + QUIET + TRY, ASK + QUIET + TRY, ASK + DAILY + TRY, QUIET, ASK + DAILY + TRY];
const SWITCHES = [
  { entity: "switch", local_id: "message_reconcile", last_status: "ok", cloud_version: 0 },
  { entity: "switch", local_id: "messages_upload", last_status: null, cloud_version: 1 },
];

describe(`Keepr Cloud attachments off [${DRIVER}]`, () => {
  it.each<[string, (s: { server: FakeServer; ff: FakeFiles }) => void]>([
    ["the attachments release switch is off", ({ ff }) => void (ff.filesUpload = false)],
    ["the erase job is not live", ({ ff }) => void (ff.eraseLive = false)],
    ["the person's attachments setting is off", ({ ff }) => void (ff.filesEnabled = false)],
  ])("OFF-1: %s: no file list, no file record, no marker; the same calls as before", async (_name, off) => {
    const { log, rows } = await run(off);
    expect(log).toEqual(REFUSED);
    expect(rows).toEqual(SWITCHES);
  });

  it("OFF-2: the messages release switch is off: the step does nothing at all", async () => {
    const { log, rows } = await run(({ server }) => void (server.messagesUpload = false));
    expect(log).toEqual([FIRST.replace(" upsert_messages[3]", ""), ...REFUSED.slice(1).map((x) => x.replace(TRY, ""))]);
    expect(rows).toEqual(SWITCHES.slice(0, 1));
  });
});
