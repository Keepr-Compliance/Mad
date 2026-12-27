/**
 * @jest-environment node
 *
 * BACKLOG-4294: edits of deals between this computer and the server: recorded, sent, answered, read (wire contract part
 * 3, the cases of part 5 sections 5 and 9). The app is the real service with the real database triggers; the server is
 * the fake one (dealEditsFake-4294.test.ts).
 */
import { DRIVER } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertChecklist, insertDeal, insertItem, PROJECT, triggerNames, USER_A, USER_B } from "./helpers/fixtures";
import { pass, startAndPass } from "./helpers/engine";
import { NEW_CALLS, OTHER, rig, settled, type Rig, type Row } from "./helpers/dealEdits";
import { PROTOCOL } from "../protocol";
import { DEAL_PARTS } from "../deals/dealParts";
import { passSucceeded } from "../runner";
import { prepareRestoredFile } from "../../db/cloudSyncTriggers";
import { resetDealsAfterRestore } from "../../db/cloudSyncDealDbService";

const price = (n: number | null) => ({ sale_price: n });
const TRIGGER = "trg_cloud_sync_deal_edit";
/** Another computer of an open account edits this deal. */
function elsewhere(r: Rig, part: string, value: Row, o: { ageS?: number | null; editSeq?: number } = {}) {
  r.desktop.secondComputer(USER_A, OTHER);
  r.desktop.listed = true;
  r.desktop.protocolRequired = PROTOCOL;
  const a = r.desktop.editElsewhere(USER_A, r.id, part, value, { install: OTHER, ...o });
  expect(a.status).toBe("applied");
}
/** When the waiting edit was made, in seconds before now. */
const madeAgo = (r: Rig, s: number) => void r.db.prepare("UPDATE cloud_sync_deal_outbox SET edited_at = ?").run(new Date(r.e.clock.now.getTime() + 60_000 - s * 1000).toISOString());

describe(`Keepr Cloud, edits of deals [${DRIVER}]`, () => {
  describe("the first pass on a server that takes edits", () => {
    it("tracks before it uploads, reads the feed to its end, says ready; the next pass only asks", async () => {
      const r = rig();
      expect(await startAndPass(r.e)).toMatchObject({ outcome: "done", dealPull: { outcome: "done", fullPullDone: true, queued: 0, written: 0 } });
      expect(r.calls()).toEqual(["cloud_install_announce", "cloud_claim_install", "cloud_upsert_deal", "cloud_mark_deal_synced", "cloud_list_install_rows", "cloud_deal_pull", "cloud_install_ready", "cloud_todo_pull"]);
      expect(r.server.callsTo("cloud_deal_pull")[0].args).toEqual({ p_expected_user_id: USER_A, p_source_install_id: r.me(), p_protocol: PROTOCOL, p_after_seq: 0, p_limit: 500, p_horizon: null });
      expect(r.server.callsTo("cloud_install_ready")[0].args).toEqual({ p_expected_user_id: USER_A, p_source_install_id: r.me(), p_protocol: PROTOCOL, p_feed: "deals", p_ready: true, p_seq: r.desktop.head(USER_A) });
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
      expect(r.shadow()).toEqual({ rev: 1, value: price(450000), flag: null, await_rev: null });
      expect(triggerNames(r.db)).toContain(TRIGGER);
      await r.next();
      expect(r.calls()).toEqual(["cloud_deal_pull", "cloud_todo_pull"]);
      const again = r.server.callsTo("cloud_deal_pull").at(-1)!.args;
      expect(again).toMatchObject({ p_after_seq: r.desktop.head(USER_A), p_horizon: 0 });
    });

    it("the order of a pass with work for each: whole rows, edits, feed, ready, then the todos", async () => {
      const r = await settled();
      insertChecklist(r.db, "cl-1", r.id);
      insertItem(r.db, "it-1", "cl-1");
      r.edit("sale_price", 500000);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      await r.next();
      expect(r.calls()).toEqual(["cloud_upsert_deal", "cloud_mark_deal_synced", "cloud_deal_push", "cloud_deal_pull", "cloud_install_ready", "cloud_todo_push", "cloud_todo_pull"]);
    });

    it("an edit 2.53.0 did not send is not overwritten: it is queued on the revision that was read, with an unknown time, and arrives", async () => {
      // saved by 2.53.0, then edited while the server brought the switch on
      const r = rig(0);
      await startAndPass(r.e);
      r.desktop.serverStep = 1;
      r.server.desktop.saved(USER_A, r.server.deals[0], r.server.callsTo("cloud_upsert_deal")[0].args.p_deal as Row, "applied");
      r.e.service.runner!.desktopAskAfter.clear();
      r.edit("sale_price", 500000);
      expect(await r.next()).toMatchObject({ outcome: "done", dealPull: { queued: 1, written: 0 } });
      // the whole row went first, with the key: it does not carry the edit
      expect(r.local()).toBe(500000);
      expect(r.ops()).toEqual([expect.objectContaining({ part: "sale_price", value: price(500000), base_rev: 1, clock_stepped: true })]);
      expect(r.desktop.online(r.id, "sale_price")).toEqual({ value: price(500000), rev: 2 });
      expect(r.outbox()).toEqual([]);
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
    });

    it("deal_edits off: nothing is tracked; switched on, the same pass starts; switched off again, place and edits stay", async () => {
      const r = rig();
      r.desktop.dealEdits = false;
      await startAndPass(r.e);
      r.edit("sale_price", 500000);
      await r.next();
      expect(r.desktop.online(r.id, "sale_price").value).toEqual(price(500000)); // the whole row, as today
      expect([r.cursor(), triggerNames(r.db).includes(TRIGGER)]).toEqual([undefined, false]);
      r.desktop.dealEdits = true;
      await r.next();
      expect(r.cursor()).toMatchObject({ full_pull_owed: 0 });
      r.desktop.dealEdits = false;
      r.edit("sale_price", 510000);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      r.calls();
      await r.next();
      expect(r.outbox()).toHaveLength(1);
      expect(r.calls().filter((n) => ["cloud_deal_push", "cloud_deal_pull", "cloud_install_ready"].includes(n))).toEqual([]);
      r.desktop.dealEdits = true;
      await r.next();
      expect([r.outbox(), r.desktop.online(r.id, "sale_price").value]).toEqual([[], price(510000)]);
    });
  });

  describe("recording", () => {
    it("each part once, inside the person's own transaction; a value set to itself, and a rolled back change, record nothing", async () => {
      const r = await settled();
      const counter = () => r.db.prepare("SELECT edit_seq FROM cloud_sync_todo_counter").get();
      const was = counter();
      r.db.exec("UPDATE transactions SET sale_price = sale_price, stage = 'closing'");
      expect([r.outbox(), counter()]).toEqual([[], was]);
      expect(() =>
        r.db.transaction(() => {
          r.edit("sale_price", 1);
          throw new Error("undone");
        })(),
      ).toThrow("undone");
      expect(r.outbox()).toEqual([]);
      const all: Record<string, unknown> = {
        property_zip: "98001", transaction_type: "sale", status: "closed", started_at: "2026-10-02", closed_at: "2026-12-01", listing_price: 1, sale_price: 2, earnest_money_amount: 3,
        commission_offered_rate: 2.5, commission_actual_rate: 2.75, commission_gross_amount: 11000, mutual_acceptance_date: "2026-10-03", inspection_deadline: "2026-10-04",
        financing_deadline: "2026-10-05", closing_deadline: "2026-10-06", representation_start_date: "2026-10-07",
      };
      r.db.prepare(`UPDATE transactions SET ${Object.keys(all).map((c) => `${c} = ?`).join(", ")} WHERE id = ?`).run(...Object.values(all), r.id);
      expect(r.outbox().map((o) => o.part)).toEqual([...DEAL_PARTS].sort());
      await r.next();
      expect(r.outbox()).toEqual([]);
      expect(r.desktop.online(r.id, "address").value).toEqual({ property_address: "12 Main St, Springfield", property_street: "12 Main St", property_city: "Springfield", property_state: "WA", property_zip: "98001" });
      expect(r.desktop.online(r.id, "closed_at").value).toEqual({ closed_at: "2026-12-01T00:00:00.000Z" });
      expect(r.desktop.online(r.id, "commission_actual_rate").value).toEqual({ commission_actual_rate: 2.75 });
    });

    it("the operation as it is sent; the edit counter is the one the todos use", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      const [o] = r.outbox();
      expect(o).toMatchObject({ value_json: null, base_rev: 3, generation: 1, last_answer: null });
      expect(r.db.prepare("SELECT edit_seq FROM cloud_sync_todo_counter").get()).toEqual({ edit_seq: o.edit_seq });
      await r.next();
      const call = r.server.callsTo("cloud_deal_push").at(-1)!.args;
      expect(Object.keys(call)).toEqual(["p_expected_user_id", "p_source_install_id", "p_protocol", "p_sent_at", "p_ops"]);
      const h = o.op_id as string;
      expect(call.p_ops).toEqual([
        {
          op_id: `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`, kind: "set", entity: "deal", id: r.server.deals[0].id, part: "sale_price",
          value: price(500000), base_rev: 3, edit_seq: o.edit_seq, edited_at: o.edited_at, clock_stepped: false,
        },
      ]);
      expect(Date.parse(call.p_sent_at as string)).toBeGreaterThanOrEqual(Date.parse(o.edited_at as string));
    });

    it("an edit again before it was sent: the last value under a new op_id, on the first base", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      const [a] = r.outbox();
      r.edit("sale_price", 510000);
      const [b] = r.outbox();
      expect(b).toMatchObject({ generation: 2, base_rev: a.base_rev });
      expect(b.op_id).not.toBe(a.op_id);
      expect(b.edit_seq).toBeGreaterThan(a.edit_seq as number);
      await r.next();
      expect(r.ops().at(-1)).toMatchObject({ value: price(510000) });
    });

    it("a full pull and its scan leave a waiting edit as it is: its time, its number and its op_id", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      const [was] = r.outbox();
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL");
      r.server.override = (fn) => (fn === "cloud_deal_push" ? { data: null, error: { code: "" } } : undefined);
      await r.next();
      expect(r.cursor()).toMatchObject({ full_pull_owed: 0 });
      expect(r.outbox()).toEqual([{ ...was, value_json: JSON.stringify(price(500000)) }]);
    });

    it("another person's deals on this computer are neither sent nor recorded for this one", async () => {
      const r = await settled();
      const theirs = dealId();
      insertDeal(r.db, theirs, USER_B, { sale_price: 1 });
      r.db.prepare("UPDATE transactions SET sale_price = 2 WHERE id = ?").run(theirs);
      expect(r.outbox()).toEqual([]);
    });

    it("a deal that never got online: its edits go with its first save, not one by one", async () => {
      const r = await settled();
      const id = dealId();
      insertDeal(r.db, id, USER_A, { sale_price: 1 });
      r.db.prepare("UPDATE transactions SET sale_price = 2 WHERE id = ?").run(id);
      expect(r.outbox()).toHaveLength(1);
      r.server.override = (fn, a) => (fn === "cloud_upsert_deal" && (a.p_deal as Row).local_id === id ? { data: { ok: false, error: "invalid_input" }, error: null, status: 200 } : undefined);
      await r.next();
      expect(r.outbox()).toEqual([]);
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
      r.server.override = null;
      r.db.prepare("UPDATE transactions SET sale_price = 3 WHERE id = ?").run(id);
      await r.next();
      expect(r.desktop.online(id, "sale_price").value).toEqual(price(3));
      expect(r.outbox()).toEqual([]);
    });
  });

  // Part 5 section 5: local value 500000, shadow 450000 at revision 3, one outbox row; the answer; what is stored after it.
  describe("one answer per status", () => {
    const KEPT = { rev: 3, value: price(450000), flag: null, await_rev: null };
    it.each([
      ["applied", { status: "applied", parts: { sale_price: { rev: 4 } } }, null, 500000, { ...KEPT, rev: 4, value: price(500000) }, []],
      ["unchanged, at a revision not seen yet", { status: "unchanged", parts: { sale_price: { rev: 4 } } }, null, 500000, { ...KEPT, rev: 4, value: price(500000) }, []],
      ["unchanged, at the shadow's revision", { status: "unchanged", parts: { sale_price: { rev: 3 } } }, null, 500000, KEPT, []],
      ["lost, not read yet", { status: "lost", parts: { sale_price: { rev: 4 } } }, null, 500000, { ...KEPT, await_rev: 4 }, ["lost"]],
      ["locked", { status: "locked" }, "locked", 450000, KEPT, []],
      ["computer_needs_update", { status: "computer_needs_update" }, "computer_needs_update", 500000, KEPT, []],
      ["not_found", { status: "not_found" }, "not_found", 500000, KEPT, []],
      ["refused_removed", { status: "refused_removed" }, "refused_removed", 500000, KEPT, []],
      ["applied_to_removed", { status: "applied_to_removed", parts: { sale_price: { rev: 4 } } }, null, 500000, { ...KEPT, rev: 4, value: price(500000) }, []],
      ["exported", { status: "exported", field: "sale_price" }, null, 450000, KEPT, ["exported"]],
      ["not_editable", { status: "not_editable", field: "sale_price" }, null, 450000, KEPT, ["not_editable"]],
      ["rejected, invalid_value", { status: "rejected", reason: "invalid_value", field: "sale_price" }, null, 500000, { ...KEPT, flag: "not_saved" }, []],
      ["rejected, unknown_kind", { status: "rejected", reason: "unknown_kind" }, "rejected", 500000, KEPT, []],
      ["a status nobody knows", { status: "blessed", parts: { sale_price: { rev: 4 } } }, "blessed", 500000, KEPT, []],
    ] as const)("%s", async (_name, answer, kept, local, shadow, notices) => {
      const r = await settled();
      r.edit("sale_price", 500000);
      const op = r.outbox()[0].op_id;
      r.server.override = (fn, a) => {
        if (fn === "cloud_deal_push") return { data: { ok: true, results: (a.p_ops as Row[]).map((o) => ({ op_id: o.op_id, entity: "deal", id: o.id, ...answer }) as Row) }, error: null, status: 200 };
        return fn === "cloud_deal_pull" ? { data: null, error: { code: "" } } : undefined;
      };
      await r.next();
      expect(r.outbox().map((o) => [o.last_answer, o.op_id, o.value_json])).toEqual(kept === null ? [] : [[kept, op, JSON.stringify(price(500000))]]);
      expect(r.local()).toBe(local);
      expect(r.shadow()).toEqual(shadow);
      expect(r.notices().map((n) => n.kind)).toEqual(notices);
      // what this computer writes from online has its audit entry; nothing else has one
      expect(r.e.dealAudits).toEqual(local === 450000 ? [{ userId: USER_A, transactionId: r.id, parts: ["sale_price"] }] : []);
      // and no echo: the write is not recorded as an edit
      expect(r.outbox().length).toBe(kept === null ? 0 : 1);
    });

    it("a refused value stays on the screen and is not queued again; the next edit of the part goes and takes the flag away", async () => {
      const r = await settled();
      r.edit("transaction_type", null);
      r.server.override = (fn, a) => (fn === "cloud_deal_push" ? { data: { ok: true, results: [{ op_id: (a.p_ops as Row[])[0].op_id, status: "rejected", reason: "invalid_value", field: "transaction_type" }] }, error: null, status: 200 } : undefined);
      await r.next();
      r.server.override = null;
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL"); // a full pull and its scan
      await r.next();
      expect([r.outbox(), r.local("transaction_type"), r.shadow("transaction_type")?.flag]).toEqual([[], null, "not_saved"]);
      r.edit("transaction_type", "sale");
      await r.next();
      expect([r.desktop.online(r.id, "transaction_type").value, r.shadow("transaction_type")?.flag]).toEqual([{ transaction_type: "sale" }, null]);
    });
  });

  describe("an edit that lost", () => {
    it("the page comes after the answer: the online value is shown by the pull of the same pass, one notice", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      elsewhere(r, "sale_price", price(470000), { ageS: 60 });
      madeAgo(r, 600);
      await r.next();
      expect([r.outbox(), r.local(), r.shadow()]).toEqual([[], 470000, { rev: 4, value: price(470000), flag: null, await_rev: null }]);
      expect(r.notices()).toEqual([{ part: "sale_price", kind: "lost", seq: expect.any(Number), dismissed_at: null }]);
      await r.next();
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL"); // and not told again
      await r.next();
      expect([r.local(), r.desktop.online(r.id, "sale_price").value, r.notices().length]).toEqual([470000, price(470000), 1]);
    });

    it("the page came before it: the part was skipped but noted, and the answer shows it without another page", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      elsewhere(r, "sale_price", price(470000), { ageS: 60 });
      madeAgo(r, 600);
      r.desktop.failBefore("cloud_deal_push");
      await r.next();
      expect([r.local(), r.shadow()?.value, r.outbox().length]).toEqual([500000, price(470000), 1]); // rule S
      madeAgo(r, 600);
      r.desktop.failBefore("cloud_deal_pull");
      await r.next();
      expect([r.local(), r.outbox(), r.shadow()?.await_rev]).toEqual([470000, [], null]); // rule W
    });

    it("a feed that ends without the winning value: it is read again from 0, and until then the part is not queued", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.server.override = (fn, a) => (fn === "cloud_deal_push" ? { data: { ok: true, results: [{ op_id: (a.p_ops as Row[])[0].op_id, status: "lost", parts: { sale_price: { rev: 9 } } }] }, error: null, status: 200 } : undefined);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      await r.next();
      r.server.override = null;
      expect(r.cursor()).toMatchObject({ full_pull_owed: 1, last_seq: 0 });
      expect(r.desktop.ready(USER_A, r.me())).toBe(false);
      await r.next();
      expect([r.local(), r.outbox(), r.shadow()?.await_rev]).toEqual([450000, [], null]);
    });

    it("a later edit wins although it was sent last; an edit this computer made on top of what it sent wins by its number", async () => {
      const r = await settled();
      elsewhere(r, "sale_price", price(470000), { ageS: 600 });
      r.edit("sale_price", 500000);
      await r.next();
      expect([r.local(), r.desktop.online(r.id, "sale_price").value]).toEqual([500000, price(500000)]);
    });
  });

  describe("the wire between two answers", () => {
    it("a lost answer: the same bytes under the same op_id, one change on the server", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.desktop.lostAnswer("cloud_deal_push");
      const s = await r.next();
      expect([s?.dealEdits?.outcome, passSucceeded(s!)]).toEqual(["failed", false]);
      const head = r.desktop.head(USER_A);
      expect(r.outbox()).toHaveLength(1);
      await r.next();
      const [a, b] = r.ops().slice(-2);
      expect(b).toEqual({ ...a });
      expect([r.desktop.head(USER_A), r.outbox(), r.local(), r.notices()]).toEqual([head, [], 500000, []]);
    });

    it("the answer is older than what the feed brought: the newer online value is shown, not sent over", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.desktop.lostAnswer("cloud_deal_push");
      r.desktop.failBefore("cloud_deal_pull");
      await r.next();
      elsewhere(r, "sale_price", price(470000));
      r.desktop.failBefore("cloud_deal_push");
      await r.next(); // the page: skipped, noted
      await r.next(); // "applied", from before
      expect([r.local(), r.shadow()?.value, r.outbox()]).toEqual([470000, price(470000), []]);
      expect(r.desktop.online(r.id, "sale_price").value).toEqual(price(470000));
    });

    it("the value changes while it is sent: the new one stays, on the revision the server gave, and goes in the next pass", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      const release = r.desktop.hold("cloud_deal_push");
      const p = r.next();
      for (let i = 0; i < 200 && r.server.callsTo("cloud_deal_push").length < 3; i++) await new Promise((x) => setImmediate(x));
      const first = r.ops().at(-1)!;
      r.edit("sale_price", 510000);
      release();
      await p;
      expect(r.outbox()).toEqual([expect.objectContaining({ base_rev: 4, generation: 2 })]);
      expect(r.local()).toBe(510000);
      await r.next();
      expect(r.ops().at(-1)).toMatchObject({ value: price(510000), base_rev: 4 });
      expect(r.ops().at(-1)!.op_id).not.toBe(first.op_id);
      expect([r.outbox(), r.desktop.online(r.id, "sale_price").value]).toEqual([[], price(510000)]);
    });

    it.each(["cloud_deal_push", "cloud_deal_pull", "cloud_install_ready", "cloud_upsert_deal"])("the app is closed after %s was done and before its answer: the same end", async (fn) => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      r.desktop.lostAnswer(fn);
      await r.next();
      r.restart();
      await r.next();
      r.e.clock.now = new Date(r.e.clock.now.getTime() + 3_600_000);
      await pass(r.e);
      expect([r.outbox(), r.local(), r.desktop.online(r.id, "sale_price"), r.desktop.ready(USER_A, r.me()), r.notices()]).toEqual([[], 500000, { value: price(500000), rev: 4 }, true, []]);
    });

    it("more edits than a call takes, a call the server finds too large, and one it cannot read", async () => {
      const r = await settled();
      const ids = Array.from({ length: 210 }, () => dealId());
      for (const id of ids) insertDeal(r.db, id, USER_A, { sale_price: 1 });
      await r.next();
      await r.next();
      r.db.prepare("UPDATE transactions SET sale_price = 2 WHERE sale_price = 1").run();
      expect(r.outbox()).toHaveLength(210);
      await r.next();
      expect(r.server.callsTo("cloud_deal_push").slice(-2).map((c) => (c.args.p_ops as Row[]).length)).toEqual([200, 10]);
      expect(r.outbox()).toEqual([]);
      const before = r.server.callsTo("cloud_deal_push").length;
      r.db.prepare(`UPDATE transactions SET sale_price = 3 WHERE id IN (${ids.slice(0, 5).map(() => "?").join(", ")})`).run(...ids.slice(0, 5));
      let first = true;
      r.server.override = (fn, a) => {
        if (fn !== "cloud_deal_push") return undefined;
        const n = (a.p_ops as Row[]).length;
        if (n > 2) return { data: { ok: false, error: "batch_too_large" }, error: null, status: 200 };
        if (first && n === 2) {
          first = false;
          return { data: { ok: false, error: "invalid_input", detail: { index: 1 } }, error: null, status: 200 };
        }
        return undefined;
      };
      await r.next();
      expect(r.server.callsTo("cloud_deal_push").slice(before).map((c) => (c.args.p_ops as Row[]).length)).toEqual([5, 2, 2, 2]);
      expect(r.outbox()).toEqual([]);
      expect(r.notices().map((n) => n.kind)).toEqual(["set_aside"]);
      expect(ids.slice(0, 5).filter((id) => r.desktop.online(id, "sale_price").value.sale_price === 3)).toHaveLength(4);
    });
  });

  describe("a deal that is submitted", () => {
    /** Submitted as the server knows it, not (yet) on this computer. */
    const lockOnline = (r: Rig, on: boolean) => void (r.desktop.deal(r.id).s.submitted = on);

    it("locked online: the edit waits with its value, the online value is shown, ready stays; unlocked, the value comes back", async () => {
      const r = await settled();
      lockOnline(r, true);
      r.edit("sale_price", 500000);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      await r.next();
      expect(r.outbox()).toEqual([expect.objectContaining({ last_answer: "locked", value_json: JSON.stringify(price(500000)) })]);
      expect(r.local()).toBe(450000);
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
      // once a pass, also when the pull queued something else
      const sent = r.ops().length;
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL; INSERT INTO cloud_sync_applying (id, started_at) VALUES (1, 'x')");
      r.edit("closing_deadline", "2027-03-01");
      r.db.exec("DELETE FROM cloud_sync_applying");
      await r.next();
      const again = r.ops().slice(sent);
      expect(again.map((o) => o.part)).toEqual(["sale_price", "closing_deadline"]);
      expect(again[0]).toEqual(r.ops()[sent - 1]);
      lockOnline(r, false);
      await r.next();
      expect([r.outbox(), r.local(), r.desktop.online(r.id, "sale_price").value]).toEqual([[], 500000, price(500000)]);
    });

    it("an edit of a waiting part is a new one: not answered yet, so ready is not said before it is", async () => {
      const r = await settled();
      lockOnline(r, true);
      r.edit("sale_price", 500000);
      await r.next();
      r.edit("sale_price", 510000);
      expect(r.outbox()).toEqual([expect.objectContaining({ last_answer: null, value_json: null, generation: 2 })]);
    });

    it("submitted here before the edit was sent: the submitted value stays here and goes as held", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.edit("submission_status", "submitted");
      await r.next();
      expect(r.ops().at(-1)).toMatchObject({ value: price(500000), held_locked: true });
      expect([r.outbox(), r.local(), r.desktop.online(r.id, "sale_price").value]).toEqual([[], 500000, price(500000)]);
    });

    // Submitted on this computer while the edit is on its way: what is on the deal is what was submitted.
    it.each([
      ["applied", { status: "applied", parts: { sale_price: { rev: 4 } } }, [], null, 0],
      ["unchanged", { status: "unchanged", parts: { sale_price: { rev: 4 } } }, [], null, 0],
      ["applied_to_removed", { status: "applied_to_removed", parts: { sale_price: { rev: 4 } } }, [], null, 0],
      ["lost", { status: "lost", parts: { sale_price: { rev: 3 } } }, [{ held_locked: 1, base_rev: 3, value_json: null }], null, 1],
      ["locked", { status: "locked" }, [{ held_locked: 1, value_json: null, generation: 2, last_answer: null }], null, 0],
      ["exported", { status: "exported", field: "sale_price" }, [], "not_saved", 1],
      ["not_editable", { status: "not_editable", field: "sale_price" }, [], "not_saved", 1],
      ["rejected", { status: "rejected", reason: "invalid_value", field: "sale_price" }, [], "not_saved", 0],
      ["computer_needs_update", { status: "computer_needs_update" }, [{ last_answer: "computer_needs_update" }], null, 0],
    ] as const)("submitted here while the edit is on its way, answer %s: the submitted value stays on the deal", async (_n, answer, waits, flag, notices) => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.server.override = (fn, a) => {
        if (fn === "cloud_deal_pull") return { data: null, error: { code: "" } };
        if (fn !== "cloud_deal_push") return undefined;
        r.edit("submission_status", "submitted");
        return { data: { ok: true, results: (a.p_ops as Row[]).map((o) => ({ op_id: o.op_id, ...answer }) as Row) }, error: null, status: 200 };
      };
      await r.next();
      expect([r.local(), r.e.dealAudits]).toEqual([500000, []]);
      expect(r.outbox()).toEqual(waits.map((w) => expect.objectContaining(w)));
      expect(r.shadow()?.flag).toBe(flag);
      expect(r.notices()).toHaveLength(notices);
      // and the next passes come to rest: the value is online, or it is marked; nothing is told twice
      r.server.override = null;
      await r.next();
      await r.next();
      expect([r.local(), r.outbox(), r.notices().length]).toEqual([500000, [], notices]);
    });

    it("an edit that waits for the end of a submission is not sent while the deal is submitted here with another value; afterwards it goes", async () => {
      const r = await settled();
      lockOnline(r, true);
      r.edit("sale_price", 500000);
      await r.next(); // waits; 450000 is shown
      r.edit("submission_status", "submitted"); // with 450000
      lockOnline(r, false);
      const sent = r.ops().length;
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      await r.next();
      expect([r.ops().length, r.local(), r.desktop.online(r.id, "sale_price").value]).toEqual([sent, 450000, price(450000)]);
      expect(r.outbox()).toEqual([expect.objectContaining({ last_answer: "locked", value_json: JSON.stringify(price(500000)) })]);
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
      r.edit("submission_status", "needs_changes");
      await r.next();
      expect([r.local(), r.outbox(), r.desktop.online(r.id, "sale_price").value]).toEqual([500000, [], price(500000)]);
    });

    it.each(["applied", "unchanged"])("a waiting edit is taken (%s) just as the deal is submitted here with the online value: that value stays and goes back as held", async (status) => {
      const r = await settled();
      lockOnline(r, true);
      r.edit("sale_price", 500000);
      await r.next();
      lockOnline(r, false);
      r.server.override = (fn, a) => {
        if (fn !== "cloud_deal_push" || r.local("submission_status") === "submitted") return undefined;
        r.edit("submission_status", "submitted");
        const res = r.server.respond("cloud_deal_push", a) as Row;
        return { data: { ok: true, results: (res.results as Row[]).map((x) => ({ ...x, status })) }, error: null, status: 200 };
      };
      await r.next();
      expect([r.local(), r.e.dealAudits.length]).toEqual([450000, 1]); // the one entry is from when it began to wait
      await r.next();
      expect([r.local(), r.outbox(), r.desktop.online(r.id, "sale_price").value]).toEqual([450000, [], price(450000)]);
      expect(r.ops().at(-1)).toMatchObject({ held_locked: true, value: price(450000) });
    });

    it("a waiting edit is refused as locked again just as the deal is submitted here with the online value: it goes on waiting, not as held", async () => {
      const r = await settled();
      lockOnline(r, true);
      r.edit("sale_price", 500000);
      await r.next();
      const was = r.outbox();
      r.server.override = (fn) => {
        if (fn === "cloud_deal_push" && r.local("submission_status") !== "submitted") r.edit("submission_status", "submitted");
        return undefined;
      };
      await r.next();
      await r.next();
      expect([r.local(), r.outbox()]).toEqual([450000, was]);
      expect(r.desktop.online(r.id, "sale_price").value).toEqual(price(450000));
    });

    it("another computer's value for a deal submitted here is not written; this computer's goes back as held", async () => {
      const r = await settled();
      elsewhere(r, "sale_price", price(470000));
      r.edit("submission_status", "submitted");
      await r.next();
      expect(r.local()).toBe(450000);
      expect(r.ops().at(-1)).toMatchObject({ value: price(450000), base_rev: 4, held_locked: true });
      expect([r.outbox(), r.desktop.online(r.id, "sale_price").value]).toEqual([[], price(450000)]);
    });
  });

  // Amendment 6: after the first export address, type and start date are fixed on this computer (transactionFreezePolicy.ts).
  describe("a deal that was exported here", () => {
    const FROZEN = [
      ["address", "property_street", "12 Main St", "1 New St"],
      ["transaction_type", "transaction_type", "purchase", "sale"],
      ["started_at", "started_at", "2026-10-01", "2026-11-01"],
    ] as const;
    const EXPORTED = "2026-12-20T10:00:00.000Z";
    const exportHere = (r: Rig) => void r.db.prepare("UPDATE transactions SET first_exported_at = ?, export_status = 'exported' WHERE id = ?").run(EXPORTED, r.id);
    const online = (r: Rig, part: string, column: string) => {
      const v = r.desktop.online(r.id, part).value[column];
      return part === "started_at" ? String(v).slice(0, 10) : v;
    };
    const wire = (r: Rig, part: string, column: string, v: string): Row => ({ ...r.desktop.online(r.id, part).value, [column]: part === "started_at" ? `${v}T00:00:00.000Z` : v });
    /** Two more passes and a full pull change nothing and tell nothing twice. */
    async function rests(r: Rig, column: string) {
      const was = [r.local(column), r.ops().length, r.notices(), r.desktop.head(USER_A)];
      await r.next();
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL");
      await r.next();
      expect([r.local(column), r.ops().length, r.notices(), r.desktop.head(USER_A)]).toEqual(was);
      expect([r.outbox(), r.desktop.ready(USER_A, r.me())]).toEqual([[], true]);
    }

    describe.each([
      ["a server that refuses these parts to the deal's own computer", true],
      ["a server that takes them from it", false],
    ])("%s", (_name, refuses) => {
      /** What was exported stays here. Refused, it is not online, marked and told once; else it is online. */
      async function stays(r: Rig, part: string, column: string, here: string, there: string) {
        expect([r.local(column), online(r, part, column)]).toEqual([here, refuses ? there : here]);
        expect(r.shadow(part)?.flag).toBe(refuses ? "not_saved" : null);
        expect(r.notices()).toEqual(refuses ? [{ part, kind: "exported", seq: null, dismissed_at: null }] : []);
        expect(r.e.dealAudits).toEqual([]);
        await rests(r, column);
      }

      it.each(FROZEN)("P1 %s: typed, exported, then a pass", async (part, column, old, typed) => {
        const r = await settled();
        r.desktop.refusesOwnExported = refuses;
        r.edit(column, typed);
        exportHere(r);
        await r.next();
        expect(r.ops().at(-1)).toMatchObject({ part, base_rev: 1, held_locked: true });
        await stays(r, part, column, typed, old);
      });

      it.each(FROZEN)("P2 %s: typed and exported while nothing was recorded, so only the scan finds it", async (part, column, old, typed) => {
        const r = rig(0);
        await startAndPass(r.e);
        r.desktop.serverStep = 1;
        r.desktop.refusesOwnExported = refuses;
        r.server.desktop.saved(USER_A, r.server.deals[0], r.server.callsTo("cloud_upsert_deal")[0].args.p_deal as Row, "applied");
        r.e.service.runner!.desktopAskAfter.clear();
        r.edit(column, typed);
        exportHere(r);
        await r.next();
        expect(r.ops()).toEqual([expect.objectContaining({ part, clock_stepped: true, held_locked: true })]);
        await stays(r, part, column, typed, old);
      });

      it.each(FROZEN)("P3 %s: another computer changed it, exported here before the page: what was exported stays", async (part, column, old, typed) => {
        const r = await settled();
        r.desktop.refusesOwnExported = refuses;
        elsewhere(r, part, wire(r, part, column, typed));
        elsewhere(r, "sale_price", price(470000));
        exportHere(r);
        await r.next();
        // the other parts of an exported deal are written as before
        expect([r.local(), r.e.dealAudits]).toEqual([470000, [{ userId: USER_A, transactionId: r.id, parts: ["sale_price"] }]]);
        r.e.dealAudits.length = 0;
        expect(r.ops().at(-1)).toMatchObject({ part, base_rev: 2, held_locked: true });
        await stays(r, part, column, old, typed);
      });

      it("P4: unfrozen by support, address corrected", async () => {
        const r = await settled();
        r.desktop.refusesOwnExported = refuses;
        exportHere(r);
        await r.next();
        r.db.prepare("UPDATE transactions SET first_exported_at = NULL WHERE id = ?").run(r.id);
        r.edit("property_street", "1 New St");
        await r.next();
        expect(r.ops().at(-1)).toMatchObject({ part: "address" });
        expect(r.ops().at(-1)!.held_locked).toBeUndefined();
        const end = refuses ? "12 Main St" : "1 New St"; // refused, a deal that is not frozen shows the online value
        expect([r.local("property_street"), online(r, "address", "property_street")]).toEqual([end, end]);
        expect(r.notices().map((n) => n.kind)).toEqual(refuses ? ["exported"] : []);
        await rests(r, "property_street");
      });
    });

    // Exported while the edit is on its way: what is on the deal is what was exported.
    it.each([
      ["applied", { status: "applied", parts: { address: { rev: 2 } } }, [], null, 0],
      ["lost", { status: "lost", parts: { address: { rev: 1 } } }, [{ held_locked: 1, base_rev: 1, value_json: null }], null, 1],
      ["locked", { status: "locked" }, [{ held_locked: 1, value_json: null, generation: 2, last_answer: null }], null, 0],
      ["exported", { status: "exported", field: "address" }, [], "not_saved", 1],
      ["not_editable", { status: "not_editable", field: "address" }, [], "not_saved", 1],
      ["rejected", { status: "rejected", reason: "invalid_value", field: "address" }, [], "not_saved", 0],
      ["not_found", { status: "not_found" }, [{ last_answer: "not_found" }], null, 0],
    ] as const)("exported here while the edit is on its way, answer %s: the exported value stays", async (_n, answer, waits, flag, notices) => {
      const r = await settled();
      r.edit("property_street", "1 New St");
      r.server.override = (fn, a) => {
        if (fn === "cloud_deal_pull") return { data: null, error: { code: "" } };
        if (fn !== "cloud_deal_push") return undefined;
        exportHere(r);
        return { data: { ok: true, results: (a.p_ops as Row[]).map((o) => ({ op_id: o.op_id, ...answer }) as Row) }, error: null, status: 200 };
      };
      await r.next();
      expect([r.local("property_street"), r.e.dealAudits]).toEqual(["1 New St", []]);
      expect(r.outbox()).toEqual(waits.map((w) => expect.objectContaining(w)));
      expect([r.shadow("address")?.flag, r.notices().length]).toEqual([flag, notices]);
    });

    it("changed elsewhere, exported here, and an ordinary full pull is owed: the exported value stays and goes online", async () => {
      const r = await settled();
      elsewhere(r, "address", wire(r, "address", "property_street", "1 New St"));
      exportHere(r);
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL");
      await r.next();
      await r.next();
      expect([r.local("property_street"), online(r, "address", "property_street"), r.outbox(), r.notices()]).toEqual(["12 Main St", "12 Main St", [], []]);
    });

    it("held and answered locked in every pass: one operation, its value stays, nothing is told", async () => {
      const r = await settled();
      r.edit("property_street", "1 New St");
      exportHere(r);
      r.server.override = (fn, a) => (fn === "cloud_deal_push" ? { data: { ok: true, results: (a.p_ops as Row[]).map((o) => ({ op_id: o.op_id, status: "locked" })) }, error: null, status: 200 } : undefined);
      const before = r.ops().length;
      for (let i = 0; i < 5; i++) await r.next();
      const ids = r.ops().slice(before).map((o) => o.op_id);
      expect([ids.length, new Set(ids).size]).toEqual([5, 1]);
      expect([r.outbox().map((o) => o.last_answer), r.local("property_street"), r.notices()]).toEqual([["locked"], "1 New St", []]);
    });

    it.each([[false, null], [true, "not_saved"]])("waits while locked online, then exported here with the online value, then unlocked (refused to its own computer: %s): the exported value on both sides", async (refuses, flag) => {
      const r = await settled();
      r.desktop.refusesOwnExported = refuses;
      const { s } = r.desktop.deal(r.id);
      s.submitted = true;
      r.edit("property_street", "1 New St");
      await r.next();
      exportHere(r);
      await r.next();
      s.submitted = false;
      for (let i = 0; i < 3; i++) await r.next();
      expect([r.local("property_street"), online(r, "address", "property_street"), r.outbox().length, r.shadow("address")?.flag]).toEqual(["12 Main St", "12 Main St", 0, flag]);
    });

    it("an older copy of the database came back: the online address is written over the exported one, as over a submitted deal", async () => {
      const r = await settled();
      exportHere(r);
      await r.next();
      elsewhereOnExported(r, "1 New St");
      resetDealsAfterRestore(r.db as never, r.e.clock.now);
      await r.next();
      expect([r.local("property_street"), r.outbox()]).toEqual(["1 New St", []]);
    });
    /** Another computer changed it before the export reached the server. */
    function elsewhereOnExported(r: Rig, street: string) {
      const row = r.desktop.deal(r.id).s.row as { details: Row };
      row.details = { ...row.details, export_status: "not_exported" };
      elsewhere(r, "address", { ...r.desktop.online(r.id, "address").value, property_street: street });
      row.details = { ...row.details, export_status: "exported" };
    }
  });

  describe("reading", () => {
    it("another computer's edit is written with its audit entry, not recorded as an edit here, and echoed once at most", async () => {
      const r = await settled();
      elsewhere(r, "closing_deadline", { closing_deadline: "2027-03-01" });
      elsewhere(r, "address", { property_address: null, property_street: "1 Main St", property_city: "Town", property_state: "WA", property_zip: "98000" });
      expect(await r.next()).toMatchObject({ dealPull: { written: 2, queued: 0 } });
      expect([r.local("closing_deadline"), r.local("property_street"), r.local("property_address")]).toEqual(["2027-03-01", "1 Main St", ""]);
      expect(r.e.dealAudits).toEqual([{ userId: USER_A, transactionId: r.id, parts: ["address", "closing_deadline"] }]);
      expect(r.outbox()).toEqual([]);
      const head = r.desktop.head(USER_A);
      // an address that is empty online is an empty text here (NOT NULL): the same value, no edit
      const sent = r.ops().length;
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL");
      r.calls();
      await r.next();
      expect(r.calls().filter((n) => n === "cloud_upsert_deal")).toHaveLength(1);
      await r.next();
      expect(r.calls()).toEqual(["cloud_deal_pull", "cloud_todo_pull"]);
      expect([r.desktop.head(USER_A), r.ops().length]).toEqual([head, sent]);
    });

    it("an audit entry that fails undoes the whole page with its place; the next pass writes both", async () => {
      const r = await settled();
      elsewhere(r, "sale_price", price(470000));
      const at = r.cursor();
      r.e.dealAudits.fail = true;
      await r.next().catch(() => undefined);
      expect([r.local(), r.shadow()?.rev, r.cursor()]).toEqual([450000, 3, at]);
      expect(r.db.prepare("SELECT count(*) AS n FROM cloud_sync_applying").get()).toEqual({ n: 0 });
      r.e.dealAudits.fail = false;
      await r.next();
      expect([r.local(), r.shadow()?.rev]).toEqual([470000, 4]);
    });

    it.each([1, 2, 3])("pages of %p rows end where one page ends, and a pull cut in the middle goes on", async (size) => {
      const r = rig();
      for (let i = 0; i < 5; i++) insertDeal(r.db, dealId(), USER_A, { sale_price: i + 1 });
      r.desktop.pageSize = size;
      let pulls = 0;
      r.server.override = (fn) => (fn === "cloud_deal_pull" && ++pulls === 2 ? { data: null, error: { code: "" } } : undefined);
      await startAndPass(r.e);
      expect(r.desktop.ready(USER_A, r.me())).toBe(false);
      await r.next();
      expect(r.cursor()).toMatchObject({ last_seq: r.desktop.head(USER_A), full_pull_owed: 0 });
      expect(r.db.prepare("SELECT count(DISTINCT local_id) AS n FROM cloud_sync_deal_state").get()).toEqual({ n: 6 });
      expect([r.desktop.ready(USER_A, r.me()), r.ops()]).toEqual([true, []]);
    });

    it("unknown keys, an unknown kind of row, a page nobody can use", async () => {
      const r = await settled();
      r.desktop.extraKeys = true;
      r.desktop.unknownEntity = true;
      elsewhere(r, "sale_price", price(470000));
      expect(await r.next()).toMatchObject({ outcome: "done", dealPull: { outcome: "done" } });
      expect([r.local(), r.cursor()?.last_seq]).toEqual([470000, r.desktop.head(USER_A)]);
      const at = r.cursor();
      r.server.override = (fn) => (fn === "cloud_deal_pull" ? { data: { ok: true, rows: [], head: 999, next_after: at!.last_seq as number, horizon: 0 }, error: null, status: 200 } : undefined);
      expect(await r.next()).toMatchObject({ dealPull: { outcome: "failed", code: "bad_page" } });
      expect(r.cursor()).toEqual(at);
    });

    it.each([["resync_required", (r: Rig) => ({ ok: true, head: 5, rows: [{ entity: "deal", local_id: r.id }], next_after: 5, horizon: 9, install_max_edit_seq: null, resync_required: true })], ["horizon_required", () => ({ ok: false, error: "horizon_required" })]])(
      "%s: nothing of the answer is applied, the feed is read from 0 in the same pass, at most twice",
      async (_n, answer) => {
        const r = await settled();
        let times = 1;
        r.server.override = (fn) => (fn === "cloud_deal_pull" && times-- > 0 ? { data: answer(r) as Row, error: null, status: 200 } : undefined);
        expect(await r.next()).toMatchObject({ dealPull: { outcome: "done", restarts: 1, fullPullDone: true, queued: 0, written: 0 } });
        times = 99;
        expect(await r.next()).toMatchObject({ outcome: "done", dealPull: { outcome: "failed", code: "resync_loop", restarts: 3, pages: 0 } });
        expect(r.local()).toBe(450000);
      },
    );
  });

  describe("ready", () => {
    it("the server lost the mark: it is said again in the next pass, however often", async () => {
      const r = await settled();
      for (let i = 0; i < 3; i++) {
        r.desktop.install(USER_A, r.me())!.readyAt = null;
        await r.next();
        expect(r.desktop.ready(USER_A, r.me())).toBe(true);
      }
      expect(r.server.callsTo("cloud_install_ready")).toHaveLength(4);
    });

    it("an older version saved one row without the key and took the number back; one pass after the update: number and mark are there", async () => {
      const r = await settled();
      r.desktop.protocolRequired = PROTOCOL;
      r.server.respond("cloud_upsert_deal", { p_expected_user_id: USER_A, p_deal: { ...(r.server.callsTo("cloud_upsert_deal").at(-1)!.args.p_deal as Row), protocol: undefined } } as never);
      expect(r.desktop.install(USER_A, r.me())).toMatchObject({ protocol: null, readyAt: null });
      await r.next();
      expect(r.desktop.install(USER_A, r.me())!.protocol).toBe(PROTOCOL);
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
    });

    it("an older version deleted a deal that had an edit waiting: its rows go with the removal in the feed, and ready is said", async () => {
      const r = await settled();
      const gone = dealId();
      insertDeal(r.db, gone, USER_A, { sale_price: 1 });
      await r.next();
      r.db.prepare("UPDATE transactions SET sale_price = 2 WHERE id = ?").run(gone);
      r.desktop.failBefore("cloud_deal_push");
      r.desktop.failBefore("cloud_deal_pull");
      await r.next();
      const rows = (t: string) => (r.db.prepare(`SELECT count(*) AS n FROM ${t} WHERE local_id = ?`).get(gone) as { n: number }).n;
      expect([rows("cloud_sync_deal_outbox"), rows("cloud_sync_deal_state") > 0]).toEqual([1, true]);
      // that version knows none of these tables: it takes the trigger away, deletes the deal and removes it online
      r.db.exec(`DROP TRIGGER ${TRIGGER}`);
      const { id: cloudId } = r.server.deals.find((d) => d.localId === gone)!;
      r.db.prepare("DELETE FROM transactions WHERE id = ?").run(gone);
      r.server.respond("cloud_delete_deal", { p_expected_user_id: USER_A, p_cloud_deal_id: cloudId } as never);
      r.db.prepare("DELETE FROM cloud_sync_state WHERE local_id = ?").run(gone);
      r.db.prepare("DELETE FROM cloud_sync_dirty WHERE transaction_id = ?").run(gone);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      r.restart();
      await r.next();
      expect([rows("cloud_sync_deal_outbox"), rows("cloud_sync_deal_state")]).toEqual([0, 0]);
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
    });

    it("a deal that is not here and not removed online keeps its waiting edit", async () => {
      const r = await settled();
      const id = dealId();
      insertDeal(r.db, id, USER_A, { sale_price: 1 });
      await r.next();
      r.db.prepare("UPDATE transactions SET sale_price = 2 WHERE id = ?").run(id);
      r.desktop.failBefore("cloud_deal_push");
      r.desktop.failBefore("cloud_deal_pull");
      await r.next();
      r.db.exec(`DROP TRIGGER ${TRIGGER}`);
      r.db.prepare("DELETE FROM transactions WHERE id = ?").run(id);
      r.db.prepare("DELETE FROM cloud_sync_dirty WHERE transaction_id = ?").run(id);
      const waiting = () => r.outbox().filter((o) => o.local_id === id).length;
      expect(waiting()).toBe(1);
      r.server.override = (fn) => (fn === "cloud_delete_deal" ? { data: null, error: { code: "" } } : undefined);
      r.db.exec("UPDATE cloud_sync_deal_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL");
      await r.next();
      expect([waiting(), r.cursor()?.full_pull_owed]).toEqual([1, 0]);
    });

    it("not while an edit was never answered, nor while the feed is not read to its end; this computer's own edits are taken meanwhile", async () => {
      const r = await settled();
      const gone = () => (r.desktop.install(USER_A, r.me())!.readyAt = null);
      gone();
      r.edit("sale_price", 500000);
      r.desktop.failBefore("cloud_deal_push");
      await r.next();
      expect(r.desktop.ready(USER_A, r.me())).toBe(false);
      r.desktop.failBefore("cloud_deal_pull");
      await r.next();
      expect([r.desktop.ready(USER_A, r.me()), r.desktop.online(r.id, "sale_price").value]).toEqual([false, price(500000)]);
      await r.next();
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
    });
  });

  describe("a call that is missing or refused ends its own step only", () => {
    it.each([
      ["cloud_deal_push", "PGRST202"], ["cloud_deal_pull", "PGRST202"], ["cloud_install_ready", "PGRST202"], ["cloud_install_announce", "PGRST202"],
      ["cloud_deal_push", "feature_off"], ["cloud_deal_pull", "feature_off"], ["cloud_deal_push", "not_registered"], ["cloud_deal_pull", "notice_pending"], ["cloud_deal_pull", "a_word_from_the_future"],
    ])("%s, %s: the todos of the pass go, outbox and place stay, it is asked again in the next pass", async (fn, code) => {
      const r = await settled();
      insertChecklist(r.db, "cl-1", r.id);
      insertItem(r.db, "it-1", "cl-1");
      r.edit("sale_price", 500000);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      r.desktop.install(USER_A, r.me())!.protocol = null;
      if (code === "PGRST202") r.desktop.missingNow.add(fn);
      else r.desktop.refuseNext(fn, code);
      const at = r.cursor();
      const before = r.server.calls.length;
      const s = await r.next();
      // the server does not take it now: that is no failed pass
      expect([s?.outcome, passSucceeded(s!)]).toEqual(["done", true]);
      expect(r.server.todos.map((t) => t.localId).sort()).toEqual(["cl-1", "it-1"]);
      expect(r.server.callsTo("cloud_todo_pull").length).toBeGreaterThan(3);
      if (fn === "cloud_deal_push") expect(r.outbox()).toHaveLength(1);
      if (fn === "cloud_deal_pull") expect(r.cursor()).toEqual(at);
      // never repeated in the same pass
      expect(r.server.calls.slice(before).filter((c) => c.fn === fn)).toHaveLength(1);
      r.desktop.missingNow.clear();
      await r.next();
      expect([r.outbox(), r.desktop.online(r.id, "sale_price").value, r.desktop.ready(USER_A, r.me())]).toEqual([[], price(500000), true]);
    });
  });

  describe("another copy of the database", () => {
    it("a restored backup: said before the first upload; waiting edits of online deals go; the online values win; then ready again", async () => {
      const r = await settled();
      r.edit("sale_price", 430000); // in the backup, never sent
      elsewhere(r, "closing_deadline", { closing_deadline: "2027-03-01" });
      prepareRestoredFile(r.db, undefined, r.e.clock.now);
      expect([r.outbox(), r.cursor()]).toEqual([[], { last_seq: 0, horizon: null, full_pull_owed: 1, full_pull_kind: "restore" }]);
      r.calls();
      await r.next();
      const names = r.calls();
      expect(names[0]).toBe("cloud_install_ready");
      expect(r.server.callsTo("cloud_install_ready").at(-2)!.args).toMatchObject({ p_ready: false });
      expect([r.local(), r.local("closing_deadline"), r.outbox()]).toEqual([450000, "2027-03-01", []]);
      expect(r.desktop.ready(USER_A, r.me())).toBe(true);
      expect(r.desktop.online(r.id, "sale_price").value).toEqual(price(450000));
    });

    it("a restored backup in which the deal is submitted: the online value wins there too", async () => {
      const r = await settled();
      elsewhere(r, "sale_price", price(470000));
      r.edit("submission_status", "submitted");
      prepareRestoredFile(r.db, undefined, r.e.clock.now);
      await r.next();
      expect([r.local(), r.outbox(), r.desktop.online(r.id, "sale_price").value]).toEqual([470000, [], price(470000)]);
    });

    it("an edit made after the restore and before the next pass is kept and sent", async () => {
      const r = await settled();
      prepareRestoredFile(r.db, undefined, r.e.clock.now);
      r.edit("sale_price", 500000);
      await r.next();
      expect([r.local(), r.desktop.online(r.id, "sale_price").value, r.outbox()]).toEqual([500000, price(500000), []]);
    });

    it("a backup from before deals were tracked: the online values win in the first full pull", async () => {
      const r = await settled();
      for (const t of ["cloud_sync_deal_cursor", "cloud_sync_deal_state", "cloud_sync_deal_account"]) r.db.exec(`DELETE FROM ${t}`);
      r.db.exec("UPDATE transactions SET sale_price = 1");
      prepareRestoredFile(r.db, undefined, r.e.clock.now);
      expect(triggerNames(r.db)).not.toContain(TRIGGER);
      await r.next();
      expect([r.local(), r.desktop.online(r.id, "sale_price").value, r.ops().length]).toEqual([450000, price(450000), 2]);
    });

    it("a backup restored while the server took whole rows: they overwrote what was online, so nothing wins over them later", async () => {
      const r = rig(0);
      await startAndPass(r.e);
      prepareRestoredFile(r.db, undefined, r.e.clock.now);
      await r.next();
      r.desktop.serverStep = 1;
      r.desktop.saved(USER_A, r.server.deals[0], r.server.callsTo("cloud_upsert_deal").at(-1)!.args.p_deal as Row, "applied");
      r.e.service.runner!.desktopAskAfter.clear();
      r.edit("sale_price", 500000);
      await r.next();
      expect([r.local(), r.desktop.online(r.id, "sale_price").value]).toEqual([500000, price(500000)]);
    });

    it("an older copy put in place of the file, without a restore: found by the edit numbers, and read as a restore", async () => {
      const r = await settled();
      const old = { state: r.db.prepare("SELECT * FROM cloud_sync_deal_state").all() as Row[], counter: r.db.prepare("SELECT edit_seq FROM cloud_sync_todo_counter").get() as { edit_seq: number }, cursor: r.cursor()! };
      r.edit("sale_price", 500000);
      await r.next();
      // the copy: the values, the place, the shadow and the counter of before
      r.db.exec("INSERT INTO cloud_sync_applying (id, started_at) VALUES (1, 'x')");
      r.edit("sale_price", 450000);
      r.db.exec("DELETE FROM cloud_sync_applying");
      r.db.prepare("UPDATE cloud_sync_todo_counter SET edit_seq = ?").run(old.counter.edit_seq);
      r.db.prepare("UPDATE cloud_sync_deal_cursor SET last_seq = ?").run(old.cursor.last_seq);
      r.db.prepare("UPDATE cloud_sync_deal_state SET rev = 3, value_json = ? WHERE part = 'sale_price'").run(JSON.stringify(price(450000)));
      r.calls();
      expect(await r.next()).toMatchObject({ dealPull: { outcome: "done", restarts: 1, fullPullDone: true } });
      expect(r.calls()).toEqual(expect.arrayContaining(["cloud_install_ready"]));
      expect([r.local(), r.desktop.online(r.id, "sale_price").value, r.outbox()]).toEqual([500000, price(500000), []]);
      expect(r.db.prepare("SELECT edit_seq FROM cloud_sync_todo_counter").get()).toEqual({ edit_seq: old.counter.edit_seq + 1 });
    });
  });

  describe("the online copy comes and goes", () => {
    it("rejected here: deleted online as today, no edit of the status is sent; active again: saved again with what was edited meanwhile", async () => {
      const r = await settled();
      const pushes = r.ops().length;
      r.edit("status", "rejected");
      await r.next();
      expect([r.server.softRemovedDeals.length, r.ops().length, r.outbox(), r.shadow()]).toEqual([1, pushes, [], undefined]);
      r.edit("sale_price", 500000);
      r.desktop.install(USER_A, r.me())!.readyAt = null;
      await r.next();
      expect(r.desktop.ready(USER_A, r.me())).toBe(true); // an edit of a rejected deal holds nothing up
      r.edit("status", "active");
      await r.next();
      await r.next();
      expect([r.server.deals.length, r.desktop.online(r.id, "sale_price").value, r.outbox(), r.local()]).toEqual([1, price(500000), [], 500000]);
    });

    it("rejected here while the server cannot be reached: no edit goes; removed online while the feed cannot be read: the shadow is gone all the same", async () => {
      const r = await settled();
      const sent = r.ops().length;
      r.edit("status", "rejected");
      r.desktop.failBefore("cloud_delete_deal");
      await r.next();
      expect([r.ops().length, r.outbox().length]).toEqual([sent, 1]);
      r.e.clock.now = new Date(r.e.clock.now.getTime() + 3_600_000);
      r.desktop.failBefore("cloud_deal_pull");
      await pass(r.e);
      expect([r.server.softRemovedDeals.length, r.ops().length, r.outbox(), r.shadow()]).toEqual([1, sent, [], undefined]);
    });

    it("turned off and on elsewhere: shadow and place start again, and nothing on this computer is overwritten", async () => {
      const r = await settled();
      r.server.respond("set_my_cloud_autosave", { p_expected_user_id: USER_A, p_enabled: false, p_notice_version: null, p_source_install_id: r.me() } as never);
      r.server.enabled = true;
      r.server.acceptedAt = "2026-11-20T10:00:00.000Z";
      r.edit("sale_price", 500000);
      const sent = r.ops().length;
      await r.next();
      expect([r.local(), r.desktop.online(r.id, "sale_price").value, r.outbox()]).toEqual([500000, price(500000), []]);
      expect(r.ops()).toHaveLength(sent); // the first save of the whole row carried it
      expect(r.cursor()).toMatchObject({ full_pull_owed: 0, last_seq: r.desktop.head(USER_A) });
    });

    it("turned off and on elsewhere, and the deal cannot be saved again yet: no edit goes to the online deal that is gone", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      r.server.respond("set_my_cloud_autosave", { p_expected_user_id: USER_A, p_enabled: false, p_notice_version: null, p_source_install_id: r.me() } as never);
      r.server.enabled = true;
      r.server.acceptedAt = "2026-11-20T10:00:00.000Z";
      r.desktop.failBefore("cloud_upsert_deal");
      const sent = r.ops().length;
      await r.next();
      expect([r.ops().length, r.outbox()]).toEqual([sent, []]);
      r.e.clock.now = new Date(r.e.clock.now.getTime() + 3_600_000);
      await pass(r.e);
      expect([r.local(), r.desktop.online(r.id, "sale_price").value]).toEqual([500000, price(500000)]);
    });

    it("turned off here: everything tracked goes with the trigger; that desktop was seen stays", async () => {
      const r = await settled();
      r.edit("sale_price", 500000);
      expect(await r.e.service.turnOff()).toMatchObject({ success: true });
      const count = (t: string) => (r.db.prepare(`SELECT count(*) AS n FROM ${t}`).get() as { n: number }).n;
      expect(["cloud_sync_deal_outbox", "cloud_sync_deal_state", "cloud_sync_deal_cursor", "cloud_sync_deal_notices"].map(count)).toEqual([0, 0, 0, 0]);
      expect(triggerNames(r.db)).toEqual([]);
      expect(count("cloud_sync_deal_account")).toBe(1);
      r.edit("sale_price", 510000); // and an edit without the trigger fails nothing
    });
  });

  it("two people on one computer, one after the other: each has its own place, outbox and shadow", async () => {
    const db = freshDb();
    const a = rig(1, { db: (enableUser(db, USER_A, PROJECT, { reconciledAt: new Date().toISOString() }), db) });
    await startAndPass(a.e);
    expect(a.cursor()).toBeDefined();
    enableUser(db, USER_B, PROJECT, { reconciledAt: new Date().toISOString() });
    const theirs = dealId();
    insertDeal(db, theirs, USER_B, { sale_price: 7 });
    db.prepare("UPDATE transactions SET sale_price = 8 WHERE id = ?").run(theirs);
    expect(a.outbox()).toEqual([]); // B's deals are not tracked yet
    a.edit("sale_price", 500000);
    await a.next();
    expect(a.ops().map((o) => o.value)).toEqual([price(500000)]);
    expect(db.prepare("SELECT DISTINCT owner_user_id AS u FROM cloud_sync_deal_state").all()).toEqual([{ u: USER_A }]);
    // both tracked: an edit belongs to the deal's owner alone
    db.prepare("INSERT INTO cloud_sync_deal_cursor (project_ref, owner_user_id) VALUES (?, ?)").run(PROJECT, USER_B);
    db.prepare("UPDATE transactions SET sale_price = 9 WHERE id = ?").run(theirs);
    a.edit("sale_price", 510000);
    expect(a.outbox().map((o) => [o.owner_user_id, o.local_id])).toEqual(expect.arrayContaining([[USER_A, a.id], [USER_B, theirs]]));
    expect(a.outbox()).toHaveLength(2);
  });

  it("a step without the audit entry's writer sends and reads nothing", async () => {
    const r = rig();
    (r.e.service.runner!.deps as { auditDealEdit?: unknown }).auditDealEdit = undefined;
    await startAndPass(r.e);
    expect(r.calls().filter((n) => NEW_CALLS.includes(n))).toEqual(["cloud_install_announce"]);
  });
});
