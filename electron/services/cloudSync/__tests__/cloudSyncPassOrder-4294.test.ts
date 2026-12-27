/**
 * @jest-environment node
 *
 * BACKLOG-4294 — the order of the steps of one upload pass (runner.ts passOnce), recorded as one log of server calls
 * and local database calls. In the first test every step has work, so a step that is dropped, runs twice or changes
 * places with its neighbour changes the log.
 *
 * The server is the FakeServer plus helpers/fakeFiles.ts; local rows come from the producers' statements in
 * helpers/messageFixtures.ts and the shared fixtures. Ids are all-zero-style. No network, no Electron.
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertChecklist, insertContact, insertDeal, insertItem, insertParty, PROJECT, USER_A } from "./helpers/fixtures";
import { makeEngine, pass, startAndPass, type Engine } from "./helpers/engine";
import { FakeServer } from "./helpers/fakeServer";
import { FakeDisk, FakeFiles } from "./helpers/fakeFiles";
import { addEmail, fz, linkEmail, unlink } from "./helpers/messageFixtures";
import { deleteLikeTheHandler } from "./helpers/dealArchiveFixtures";
import { tracePass } from "./helpers/passTrace";
import { archiveDealBeforeDelete, markDealPurgeOwed } from "../../db/cloudSyncDealArchive";
import { recordInstallRemoved } from "../../db/cloudSyncTodoDbService";
import type { JsonValue } from "../jcs";

const DAY_MS = 24 * 60 * 60 * 1000;

function rig(deals: number) {
  const db = freshDb();
  enableUser(db);
  const ids = Array.from({ length: deals }, () => dealId());
  for (const d of ids) insertDeal(db, d);
  const server = new FakeServer(USER_A);
  const disk = new FakeDisk(new FakeFiles(server));
  const e = makeEngine(db, { server, files: disk });
  server.messagesUpload = true;
  return { db, e, server, disk, ids };
}

/** An email on the deal with one downloaded attachment (the statement of attachmentDbService.ts:74-89). */
function emailWithFile(db: TestDb, disk: FakeDisk, n: number, deal: string): void {
  addEmail(db, fz(1, n));
  linkEmail(db, fz(2, n), deal, fz(1, n));
  const bytes = Buffer.from(`%PDF-1.7 fake ${n}`);
  const p = `/fake/attachments/${fz(5, n)}.bin`;
  db.prepare(
    `INSERT INTO attachments (
      id, email_id, external_message_id, filename, mime_type, file_size_bytes, storage_path,
      provider_attachment_id, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)`,
  ).run(fz(5, n), fz(1, n), `ext-${fz(1, n)}`, "inspection-summary.pdf", "application/pdf", bytes.length, p, null);
  disk.files.set(p, bytes);
}

const respond = (e: Engine, fn: string, args: Record<string, JsonValue>) => e.server.respond(fn, { p_expected_user_id: USER_A, ...args });

afterEach(() => jest.restoreAllMocks());

describe(`Keepr Cloud pass order [${DRIVER}]`, () => {
  it("a pass in which every step has work: the whole order, from the local checks to the attachments", async () => {
    const { db, e, server, disk, ids } = rig(4);
    const [changed, removedOnline, locked, deleted] = ids;
    insertContact(db, fz(7, 1));
    insertContact(db, fz(7, 2));
    insertParty(db, fz(8, 1), changed, fz(7, 1));
    insertParty(db, fz(8, 2), changed, fz(7, 2));
    addEmail(db, fz(1, 1));
    linkEmail(db, fz(2, 1), changed, fz(1, 1));
    insertChecklist(db, fz(3, 1), locked);
    insertItem(db, fz(4, 1), fz(3, 1));
    insertChecklist(db, fz(3, 2), changed, "tpl-2");
    await startAndPass(e);
    deleteLikeTheHandler(db, deleted, archiveDealBeforeDelete, e.clock.now);
    expect((await pass(e)).outcome).toBe("done");
    const install = server.deals[0].install;

    // Work for every step of the next pass:
    recordInstallRemoved(db, PROJECT, USER_A, e.clock.now); // stopped here, restored elsewhere: the status check
    server.activeInstall = null; // no active computer: the claim
    e.clock.now = new Date(e.clock.now.getTime() + DAY_MS + 1); // both comparisons due
    db.prepare("UPDATE transactions SET property_address = '14 Main St, Springfield' WHERE id = ?").run(changed);
    db.prepare("DELETE FROM transaction_contacts WHERE id = ?").run(fz(8, 2)); // a person gone
    db.prepare("UPDATE transaction_contacts SET notes = 'moved in' WHERE id = ?").run(fz(8, 1)); // a person changed
    unlink(db, fz(2, 1)); // an email gone
    emailWithFile(db, disk, 2, changed); // a new email with a file
    respond(e, "cloud_delete_deal", { p_cloud_deal_id: server.deals.find((d) => d.localId === removedOnline)!.id }); // un-removed by its upload: the second message comparison
    expect(markDealPurgeOwed(db, USER_A, deleted, e.clock.now)).toBe("ok"); // Delete for good owed
    insertItem(db, fz(4, 2), fz(3, 2)); // a todo change here
    db.prepare("UPDATE transactions SET submission_status = 'submitted' WHERE id = ?").run(locked);
    const todo = server.todos.find((t) => t.localId === fz(4, 1))!;
    server.aiSet(todo, "note", "set online"); // a change the pull holds back: the send after the pull

    const log = tracePass(server);
    const r = await pass(e);

    expect(r).toMatchObject({ outcome: "done", failed: 0, retryWaiting: 0, files: { recorded: 1, stopped: null } });
    expect(r.pull!.held).toBe(1);
    expect(install).toBe(server.activeInstall);
    expect(log).toEqual([
      // the local checks
      "db.otherProjectInUse",
      // a stopped computer: the status check
      "db.installRemovedAt",
      "cloud_install_status",
      "db.clearInstallRemoved",
      // the state answer, and a move that never finished
      // asked once an hour; this server has no such function
      "cloud_desktop_state",
      "get_my_cloud_autosave_state",
      "db.movePending",
      // the claim
      "cloud_claim_install",
      // the local preparation
      "db.preparePass",
      "db.applyMessagesUploadSwitch",
      // the deal and people comparison
      "db.lastReconcile",
      "cloud_list_install_rows(deal)",
      "cloud_list_install_rows(party)",
      "db.applyReconcile",
      // the email and text comparison
      "db.readReconcileMarker",
      "cloud_list_install_rows(message)",
      "db.applyMessageReconcile",
      // the deals: header, people, emails and texts (gone ones first), people gone, marked saved
      "db.selectDueDirty",
      "cloud_upsert_deal",
      "cloud_upsert_parties",
      "cloud_tombstone(message)",
      "cloud_upsert_messages",
      "cloud_tombstone(party)",
      "cloud_mark_deal_synced",
      "db.recordDealSynced",
      "cloud_upsert_deal",
      "cloud_mark_deal_synced",
      "db.recordDealSynced",
      "cloud_upsert_deal",
      "db.deleteReconcileMarker",
      "cloud_mark_deal_synced",
      "db.recordDealSynced",
      // the email and text comparison again: an upload brought a deal back
      "db.readReconcileMarker",
      "cloud_list_install_rows(message)",
      "db.applyMessageReconcile",
      // Delete for good still owed
      "db.listOwedDealPurges",
      "cloud_purge_deal_now",
      "db.settleDealPurge",
      // todo changes up
      "cloud_todo_push",
      // todo changes down, and what they left to send
      "cloud_todo_pull",
      "cloud_todo_push",
      // the attachments
      "cloud_register_blob",
      "cloud_confirm_blob",
      "cloud_confirm_blob",
      "cloud_upsert_files",
      // the summary
      "db.countDealsWaitingToRetry",
    ]);
  });

  it("an owed turn-off is settled after the state answer and before anything else", async () => {
    const { db, e, server } = rig(1);
    await startAndPass(e);
    db.prepare("UPDATE cloud_sync_settings SET enabled = 0, turn_off_owed_at = '2026-11-14T12:00:00.000Z'").run();
    const log = tracePass(server);
    expect((await pass(e)).outcome).toBe("not_enabled");
    expect(log).toEqual(["db.otherProjectInUse", "db.installRemovedAt", "get_my_cloud_autosave_state", "db.movePending", "set_my_cloud_autosave", "db.clearTurnOffOwed"]);
  });

  it("a pass stopped during the todo pull reports what it had saved: the deals and the todo send, no pull and no attachments", async () => {
    const { db, e, server, disk, ids } = rig(2);
    await startAndPass(e);
    const before = server.calls.length;
    db.prepare("UPDATE transactions SET property_city = 'Shelby'").run();
    insertChecklist(db, fz(3, 1), ids[0]);
    emailWithFile(db, disk, 1, ids[0]);
    const prev = server.override;
    server.override = (fn, args) => (fn === "cloud_todo_pull" ? { data: { ok: false, error: "computer_not_active" }, error: null, status: 200 } : prev?.(fn, args));
    const r = await pass(e);
    const sent = server.calls.slice(before).map((c) => c.fn);
    expect(r).toMatchObject({ outcome: "other_computer", done: 2, failed: 0, todos: { outcome: "done", confirmed: 1 } });
    expect(r.pull).toBeUndefined();
    expect(sent.filter((fn) => fn === "cloud_todo_pull")).toHaveLength(1);
    expect(sent).not.toContain("cloud_register_blob");
  });

  it("a todo send that failed ends the todo step without a pull; the attachments still go", async () => {
    const { db, e, server, disk, ids } = rig(1);
    await startAndPass(e);
    const before = server.calls.length;
    db.prepare("UPDATE transactions SET property_city = 'Shelby'").run();
    insertChecklist(db, fz(3, 1), ids[0]);
    emailWithFile(db, disk, 1, ids[0]);
    const prev = server.override;
    server.override = (fn, args) => (fn === "cloud_todo_push" ? new Error("network") : prev?.(fn, args));
    const r = await pass(e);
    const sent = server.calls.slice(before).map((c) => c.fn);
    expect(r).toMatchObject({ outcome: "done", done: 1, todos: { outcome: "failed" }, files: { recorded: 1 } });
    expect(r.pull).toBeUndefined();
    expect(sent).not.toContain("cloud_todo_pull");
  });

  it("the count of accepted writes starts again with every pass: a pass that sends nothing records no run", async () => {
    const { db, e } = rig(1);
    await startAndPass(e);
    const runs = () => (db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_runs").get() as { n: number }).n;
    const before = runs();
    expect(before).toBeGreaterThan(0);
    expect((await pass(e)).outcome).toBe("done");
    expect(runs()).toBe(before);
  });

  it("a pass that ends for any reason unpins its user", async () => {
    const { db, e, server } = rig(1);
    const pinned = () => (e.service.runner as unknown as { passUser: string | null }).passUser;
    let during: string | null = null;
    const prev = server.override;
    server.override = (fn, args) => {
      if (fn === "cloud_upsert_deal") during = pinned();
      return prev?.(fn, args);
    };
    await startAndPass(e);
    expect(during).toBe(USER_A);
    expect(pinned()).toBeNull();
    db.prepare("UPDATE transactions SET property_city = 'Shelby' WHERE user_id = ?").run(USER_A);
    server.override = (fn, args) => (fn === "cloud_upsert_deal" ? { data: { ok: false, error: "not_entitled" }, error: null, status: 200 } : prev?.(fn, args));
    expect((await pass(e)).outcome).toBe("paused");
    expect(pinned()).toBeNull();
  });

  it("another account signed in during the deals: the pass ends wrong_account and still counts the deal it saved", async () => {
    const { e, server } = rig(2);
    let headers = 0;
    const prev = server.override;
    server.override = (fn, args) =>
      fn === "cloud_upsert_deal" && ++headers === 2 ? { data: { ok: false, error: "wrong_account" }, error: null, status: 200 } : prev?.(fn, args);
    expect(await startAndPass(e)).toMatchObject({ outcome: "wrong_account", done: 1, failed: 0 });
  });

  it("the daily comparison sends a deal again whose online content is not what this database recorded", async () => {
    const { e, server, ids } = rig(2);
    await startAndPass(e);
    const online = server.deals.find((d) => d.localId === ids[1])!;
    const hash = online.hash;
    online.hash = "0".repeat(64);
    const before = server.calls.length;
    e.clock.now = new Date(e.clock.now.getTime() + DAY_MS + 1);
    expect((await pass(e)).outcome).toBe("done");
    const sent = server.calls.slice(before).filter((c) => c.fn === "cloud_upsert_deal");
    expect(sent.map((c) => (c.args.p_deal as Record<string, JsonValue>).local_id)).toEqual([ids[1]]);
    expect(server.deals.find((d) => d.localId === ids[1])!.hash).toBe(hash);
  });

  it("an email answered with another content hash is not recorded as saved, and the deal is not marked saved", async () => {
    const { db, e, server, ids } = rig(1);
    addEmail(db, fz(1, 1));
    linkEmail(db, fz(2, 1), ids[0], fz(1, 1));
    const prev = server.override;
    server.override = (fn, args) => {
      if (fn !== "cloud_upsert_messages") return prev?.(fn, args);
      const data = server.respond(fn, args) as { results: Array<Record<string, JsonValue>> };
      return { data: { ...data, results: data.results.map((x) => ({ ...x, content_hash: "0".repeat(64) })) }, error: null, status: 200 };
    };
    expect(await startAndPass(e)).toMatchObject({ outcome: "done", done: 0, failed: 1 });
    expect(db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_state WHERE entity = 'message' AND content_hash IS NOT NULL").get()).toEqual({ n: 0 });
    expect(server.callsTo("cloud_mark_deal_synced")).toHaveLength(0);
  });

  it("an email call that failed, or a deal the server no longer has, ends the deal's upload there: nothing after it is sent as if it were saved", async () => {
    const { db, e, server, ids } = rig(1);
    addEmail(db, fz(1, 1));
    linkEmail(db, fz(2, 1), ids[0], fz(1, 1));
    const prev = server.override;
    server.override = (fn, args) => (fn === "cloud_upsert_messages" ? new Error("network") : prev?.(fn, args));
    expect(await startAndPass(e)).toMatchObject({ outcome: "done", done: 0, failed: 1 });
    expect(server.callsTo("cloud_mark_deal_synced")).toHaveLength(0);
    // not_found once: the header goes again, then the email, then the mark
    let asked = 0;
    server.override = (fn, args) => (fn === "cloud_upsert_messages" && ++asked === 1 ? { data: { ok: false, error: "not_found" }, error: null, status: 200 } : prev?.(fn, args));
    db.prepare("UPDATE transactions SET property_city = 'Shelby'").run();
    e.clock.now = new Date(e.clock.now.getTime() + DAY_MS / 2);
    const before = server.calls.length;
    expect(await pass(e)).toMatchObject({ outcome: "done", done: 1, failed: 0 });
    const own = ["cloud_upsert_deal", "cloud_upsert_messages", "cloud_mark_deal_synced"];
    expect(server.calls.slice(before).map((c) => c.fn).filter((fn) => own.includes(fn))).toEqual([
      "cloud_upsert_deal",
      "cloud_upsert_messages",
      "cloud_upsert_deal",
      "cloud_upsert_messages",
      "cloud_mark_deal_synced",
    ]);
  });

  it("signed out while the state answer is awaited: an owed turn-off is not sent and stays owed", async () => {
    const { db, e, server } = rig(1);
    await startAndPass(e);
    db.prepare("UPDATE cloud_sync_settings SET enabled = 0, turn_off_owed_at = '2026-11-14T12:00:00.000Z'").run();
    const prev = server.override;
    let asked = 0;
    server.override = (fn, args) => {
      if (fn === "get_my_cloud_autosave_state") {
        asked++;
        e.session.userId = null;
        e.authUser.id = null;
        e.emit("cleared", null);
      }
      return prev?.(fn, args);
    };
    await pass(e).catch(() => undefined);
    expect(asked).toBe(1);
    // the call that deletes the online copy
    expect(server.callsTo("set_my_cloud_autosave")).toHaveLength(0);
    expect(db.prepare("SELECT turn_off_owed_at AS t FROM cloud_sync_settings WHERE user_id = ?").get(USER_A)).toEqual({ t: "2026-11-14T12:00:00.000Z" });
  });
});
