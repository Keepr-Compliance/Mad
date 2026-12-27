/**
 * @jest-environment node
 *
 * BACKLOG-4294: what is kept about edits of a deal (waiting edits, shadow, notices) holds values of the deal, so it goes
 * wherever a copy of the deal is erased. One case per place; a removed deal that can still come back keeps its notices.
 */
import { DRIVER } from "./helpers/sqlite";
import { dealId, insertDeal, PROJECT, USER_A } from "./helpers/fixtures";
import { DEVICE_2 } from "./helpers/engine";
import { deleteLikeTheHandler } from "./helpers/dealArchiveFixtures";
import { settled, type Rig, type Row } from "./helpers/dealEdits";
import { archiveDealBeforeDelete, listArchivedDeals, purgeExpiredDealArchive } from "../../db/cloudSyncDealArchive";
import { prepareCloudSyncAfterOpen } from "../../db/cloudSyncTriggers";
import { clearDealsForUser } from "../../db/cloudSyncDealDbService";
import { forgetOtherProjects } from "../../db/cloudSyncDbService";

const DAY = 86_400_000;
const TABLES = ["cloud_sync_deal_outbox", "cloud_sync_deal_state", "cloud_sync_deal_notices"];

/** Rows of all three tables for `id`, beside whatever is there. */
function seed(r: Rig, id: string): void {
  const at = r.e.clock.now.toISOString();
  r.db.prepare("INSERT OR REPLACE INTO cloud_sync_deal_outbox (project_ref, owner_user_id, entity, local_id, part, transaction_id, value_json, edited_at, op_id) VALUES (?, ?, 'deal', ?, 'sale_price', ?, '{\"sale_price\":1}', ?, lower(hex(randomblob(16))))").run(PROJECT, USER_A, id, id, at);
  r.db.prepare("INSERT OR REPLACE INTO cloud_sync_deal_state (project_ref, owner_user_id, entity, local_id, part, transaction_id, cloud_id, rev, value_json, updated_at) VALUES (?, ?, 'deal', ?, 'closing_deadline', ?, 'c', 1, '{\"closing_deadline\":null}', ?)").run(PROJECT, USER_A, id, id, at);
  r.db.prepare("INSERT INTO cloud_sync_deal_notices (project_ref, owner_user_id, entity, local_id, part, kind, transaction_id, detail_json, created_at) VALUES (?, ?, 'deal', ?, 'address', 'lost', ?, '{\"sent\":{\"property_street\":\"1 Main St\"}}', ?)").run(PROJECT, USER_A, id, id, at);
}
const left = (r: Rig, id: string) => TABLES.map((t) => (r.db.prepare(`SELECT count(*) AS n FROM ${t} WHERE transaction_id = ?`).get(id) as { n: number }).n > 0);
const NOTHING = [false, false, false];

/** A second deal, whose rows no case may touch. */
async function two(): Promise<{ r: Rig; other: string }> {
  const r = await settled();
  const other = dealId();
  insertDeal(r.db, other);
  await r.next();
  seed(r, r.id);
  seed(r, other);
  expect([left(r, r.id), left(r, other)]).toEqual([[true, true, true], [true, true, true]]);
  return { r, other };
}

describe(`Keepr Cloud, edits of a deal that is erased [${DRIVER}]`, () => {
  it("deleted here, restorable for 30 days: the notices stay with the copy; the day the copy goes, they go", async () => {
    const { r, other } = await two();
    deleteLikeTheHandler(r.db, r.id, archiveDealBeforeDelete, r.e.clock.now);
    await r.next(); // the removal reached the server: outbox and shadow name nothing any more
    expect(left(r, r.id)).toEqual([false, false, true]);
    purgeExpiredDealArchive(r.db, new Date(r.e.clock.now.getTime() + 28 * DAY));
    expect(left(r, r.id)).toEqual([false, false, true]);
    seed(r, r.id);
    seed(r, other); // the pass sent its edit
    // the purge of every open, and the one of the pass timer, are this function
    prepareCloudSyncAfterOpen(r.db, false, undefined, new Date(r.e.clock.now.getTime() + 31 * DAY));
    expect([left(r, r.id), left(r, other), listArchivedDeals(r.db, USER_A)]).toEqual([NOTHING, [true, true, true], []]);
  });

  it("Delete for good: with the copy, once the server has erased its own; while that is still owed, they stay", async () => {
    const { r, other } = await two();
    deleteLikeTheHandler(r.db, r.id, archiveDealBeforeDelete, r.e.clock.now);
    await r.next();
    seed(r, r.id);
    r.desktop.failBefore("cloud_purge_deal_now");
    expect(await r.e.service.runner!.deleteDealForGood(USER_A, r.id)).toMatchObject({ status: "pending" });
    expect(left(r, r.id)[2]).toBe(true);
    expect(await r.e.service.runner!.deleteDealForGood(USER_A, r.id)).toMatchObject({ status: "done" });
    expect([left(r, r.id), left(r, other)[2]]).toEqual([NOTHING, true]);
  });

  it("deleted without a copy to restore (every delete but the person's own): at once", async () => {
    const { r, other } = await two();
    deleteLikeTheHandler(r.db, r.id, archiveDealBeforeDelete, r.e.clock.now, false);
    expect([left(r, r.id), left(r, other)]).toEqual([NOTHING, [true, true, true]]);
  });

  it("erased online, as the feed says it: with that page", async () => {
    const { r, other } = await two();
    r.server.override = (fn) =>
      fn === "cloud_deal_pull"
        ? { data: { ok: true, head: 90, next_after: 90, horizon: 0, install_max_edit_seq: null, resync_required: false, rows: [{ entity: "deal", seq: 90, cloud_id: r.server.deals[0].id, local_id: r.id, purged: true, removed_by: null, purged_at: "2027-01-01T00:00:00.000Z" }] as Row[] }, error: null, status: 200 }
        : undefined;
    await r.next();
    expect([left(r, r.id), left(r, other)[1], left(r, other)[2]]).toEqual([NOTHING, true, true]);
  });

  it("Keepr Cloud turned off here: every deal's", async () => {
    const { r, other } = await two();
    expect(await r.e.service.turnOff()).toMatchObject({ success: true });
    expect([left(r, r.id), left(r, other)]).toEqual([NOTHING, NOTHING]);
  });

  it("turned off for the account elsewhere, the database on another computer, another project: every deal's", async () => {
    const elsewhere = await two();
    elsewhere.r.server.enabled = false;
    expect((await elsewhere.r.next())?.outcome).toBe("not_enabled");
    expect(left(elsewhere.r, elsewhere.r.id)).toEqual(NOTHING);

    const moved = await two();
    moved.r.db.exec("UPDATE cloud_sync_install SET machine_hash = 'another'");
    moved.r.e.device.id = DEVICE_2;
    moved.r.restart();
    await moved.r.next();
    expect(left(moved.r, moved.r.id)).toEqual(NOTHING);

    const project = await two();
    forgetOtherProjects(project.r.db, "another-project.supabase.co");
    expect(left(project.r, project.r.id)).toEqual(NOTHING);
  });

  it("a notice ends by age too: 30 days after it was dismissed at the latest, any after 90", async () => {
    const r = await settled();
    const at = (days: number) => new Date(r.e.clock.now.getTime() - days * DAY).toISOString();
    const add = (days: number, dismissed: boolean) =>
      r.db.prepare("INSERT INTO cloud_sync_deal_notices (project_ref, owner_user_id, entity, local_id, part, kind, transaction_id, created_at, dismissed_at) VALUES (?, ?, 'deal', ?, 'address', 'lost', ?, ?, ?)").run(PROJECT, USER_A, r.id, r.id, at(days), dismissed ? at(days) : null);
    add(29, true);
    add(31, true);
    add(89, false);
    add(91, false);
    await r.next();
    expect(r.notices().map((n) => n.dismissed_at === null)).toEqual([false, true]);
  });

  it("clearing one account leaves the other's", async () => {
    const { r } = await two();
    clearDealsForUser(r.db, PROJECT, "someone-else");
    expect(left(r, r.id)).toEqual([true, true, true]);
  });
});
