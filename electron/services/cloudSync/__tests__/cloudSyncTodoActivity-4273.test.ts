/**
 * @jest-environment node
 *
 * BACKLOG-4273 F1 — main names the deals a Keepr Cloud pass changed, so an open deal re-reads them on any tab.
 * Driven through the real runner pass, the real page applier and the real capture triggers against the fake server
 * (helpers/fakeServer.ts), as cloudSyncTodoPull-4263.test.ts does.
 *
 *   P   the page applier records a deal at every local checklist/item write AND delete (cloudSyncTodoPullDb.ts), and
 *       hands the set out only with a committed page; a delete is a local write
 *   S   the sender names the deal when the server's answer was written onto a local row (todos/sender.ts)
 *   K   the runner collects across every iteration of one runPass and emits once, from loop()'s finally
 *       (runner.ts): a queued re-run, a locked action's re-run, a thrown iteration and a page committed before a
 *       later page failed all keep their deals; a pass that ends signed out / on another account or computer /
 *       turned off, or under a new session, sends nothing
 *
 * Wrong implementations these catch (controls run, pm_comments on BACKLOG-4273): a removal or purge not recorded
 * (P2, P6, P7); a deal recorded for an own echo or a deal not here (P3, P4); a deal leaving a rolled-back page (P5);
 * the sender change missing (S1); only the last iteration's values (K4); emit only on normal return (K5); emit from
 * kick() (K6, K8); deals only in the final summary (K7); a dropped pass leaking (K9).
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, freshDb, insertDeal, PROJECT, USER_A } from "./helpers/fixtures";
import { makeEngine, pass, startAndPass, type Engine } from "./helpers/engine";
import { type FakeTodo } from "./helpers/fakeServer";
import { enableForUser } from "../../db/cloudSyncDbService";
import * as todos from "../../db/cloudSyncTodoDbService";
import { MY_ITEMS_TEMPLATE_ID } from "../../db/checklistPrivacy";
import { INSERT_CHECKLIST_ITEM_SQL, INSERT_CHECKLIST_SQL, INSERT_PRIVATE_CHECKLIST_SQL, SET_CHECKLIST_ITEM_NOTE_SQL, noteItemArgs } from "../../db/checklistSql";
import type { PassSummary } from "../runner";

type Row = Record<string, unknown>;
const fid = (kind: number, n: number) => `00000000-0000-0000-${String(kind).padStart(4, "0")}-${String(n).padStart(12, "0")}`;
const INSTALL = fid(98, 4273);
// deal A: a template list CLA (item IA1) and My items MYA (item IA2); deal B: My items MYB (item IB1)
const CLA = fid(3, 1);
const MYA = fid(3, 2);
const MYB = fid(3, 3);
const IA1 = fid(4, 1);
const IA2 = fid(4, 2);
const IB1 = fid(4, 3);

const item = (db: TestDb, id: string) => db.prepare("SELECT * FROM transaction_checklist_items WHERE id = ?").get(id) as Row | undefined;
const onlineItem = (e: Engine, local: string) => e.server.todos.find((t) => t.entity === "item" && t.localId === local) as FakeTodo;
const onlineList = (e: Engine, local: string) => e.server.todos.find((t) => t.entity === "checklist" && t.localId === local) as FakeTodo;

function profile(): { db: TestDb; A: string; B: string } {
  const db = freshDb();
  db.prepare("INSERT INTO cloud_sync_install (project_ref, install_id, machine_hash, created_at) VALUES (?, ?, NULL, '2026-11-01T00:00:00.000Z')").run(PROJECT, INSTALL);
  const A = dealId();
  const B = dealId();
  insertDeal(db, A, USER_A);
  insertDeal(db, B, USER_A, { property_address: "9 Other Court, Springfield" });
  db.prepare(INSERT_CHECKLIST_SQL).run(CLA, A, "tpl-1", "Purchase", 0);
  db.prepare(INSERT_PRIVATE_CHECKLIST_SQL).run(MYA, A, MY_ITEMS_TEMPLATE_ID, "My items", 1);
  db.prepare(INSERT_PRIVATE_CHECKLIST_SQL).run(MYB, B, MY_ITEMS_TEMPLATE_ID, "My items", 0);
  db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(IA1, CLA, "Inspection", null, 1, "inspection", 0);
  db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(IA2, MYA, "Call lender", null, 1, null, 0);
  db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(IB1, MYB, "Book movers", null, 1, null, 0);
  enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
  return { db, A, B };
}

async function synced(): Promise<{ db: TestDb; A: string; B: string; e: Engine }> {
  const { db, A, B } = profile();
  const e = makeEngine(db);
  Object.defineProperty(e.clock, "now", { get: () => new Date(), set: () => undefined, configurable: true });
  e.server.serverNow = () => Date.now();
  await startAndPass(e);
  expect(todos.getTodoCursor(db, PROJECT, USER_A)).toMatchObject({ full_pull_owed: 0 });
  // one more pass: the cursor passes this computer's own creates
  await pass(e);
  e.todoDeals.length = 0;
  e.todosChanged.count = 0;
  return { db, A, B, e };
}

type RunnerPrivate = { passOnce: () => Promise<PassSummary> };
const runnerOf = (e: Engine) => e.service.runner! as unknown as RunnerPrivate;

/** Makes one runPass run two iterations: the real one, then `second` (as a kick queued during the first would). */
function twoIterations(e: Engine, second: (real: () => Promise<PassSummary>) => Promise<PassSummary>): { calls: () => number } {
  const r = runnerOf(e);
  const real = r.passOnce.bind(r);
  let calls = 0;
  jest.spyOn(r, "passOnce").mockImplementation(async () => {
    calls++;
    if (calls === 1) {
      const s = await real();
      void e.service.runner!.runPass(); // queued: the loop runs again
      return s;
    }
    return second(real);
  });
  return { calls: () => calls };
}

describe(`BACKLOG-4273: the deals a pass changed [${DRIVER}]`, () => {
  // ================================================================ P
  describe("P: the page applier", () => {
    it("P1: an AI app's add on deal A -> pull.deals = [A]; one per-deal signal naming A", async () => {
      const { db, A, e } = await synced();
      const added = e.server.aiAdd(onlineList(e, MYA), "Order the appraisal");
      const r = await e.service.kick();
      expect(item(db, added.id)).toMatchObject({ title: "Order the appraisal" });
      expect(r!.pull).toMatchObject({ localWrites: 1, deals: [A] });
      expect(e.todoDeals).toEqual([[A]]);
      expect(e.todosChanged.count).toBe(1);
    });

    it("P2: a part change on A and an AI removal on B in one page -> [A, B]", async () => {
      const { db, A, B, e } = await synced();
      e.server.aiSet(onlineItem(e, IA1), "note", "from the phone");
      e.server.removeOnline(onlineItem(e, IB1));
      const r = await e.service.kick();
      expect(item(db, IA1)!.note).toBe("from the phone");
      expect(item(db, IB1)).toBeUndefined();
      expect(r!.pull!.pages).toBe(1);
      expect([...r!.pull!.deals].sort()).toEqual([A, B].sort());
      expect(e.todoDeals.map((d) => [...d].sort())).toEqual([[A, B].sort()]);
    });

    it("P3: this computer's own edit coming back (echo) names no deal", async () => {
      const { db, e } = await synced();
      db.prepare(SET_CHECKLIST_ITEM_NOTE_SQL).run(...noteItemArgs("mine", IA1));
      const r = await e.service.kick();
      expect(r!.todos).toMatchObject({ confirmed: 1, deals: [] });
      expect(r!.pull!.rows).toBeGreaterThan(0);
      expect(r!.pull).toMatchObject({ localWrites: 0, deals: [] });
      expect(e.todoDeals).toEqual([]);
    });

    it("P4: a todo of a deal no longer on this computer names no deal", async () => {
      const { db, A, e } = await synced();
      db.prepare("DELETE FROM transactions WHERE id = ?").run(A);
      await pass(e);
      e.todoDeals.length = 0;
      db.prepare("UPDATE cloud_sync_todo_cursor SET full_pull_owed = 1, last_seq = 0, horizon = NULL").run();
      const r = await e.service.kick();
      expect(r!.pull).toMatchObject({ outcome: "done", fullPullDone: true, localWrites: 0, deals: [] });
      expect(e.todoDeals).toEqual([]);
    });

    it("P5: a page rolled back at its cursor write (W4) sends no deal; the next pass, which applies it, does", async () => {
      const { db, A, e } = await synced();
      e.server.aiSet(onlineItem(e, IA1), "note", "from the phone");
      const real = db.prepare.bind(db);
      (db as { prepare: unknown }).prepare = (sql: string) => {
        if (sql.startsWith("UPDATE cloud_sync_todo_cursor SET last_seq = ?, horizon = ?")) throw Object.assign(new Error("disk"), { code: "SQLITE_FULL" });
        return real(sql);
      };
      expect(await e.service.kick()).toBeNull();
      (db as { prepare: unknown }).prepare = real;
      expect(item(db, IA1)!.note).toBeNull();
      expect(e.todoDeals).toEqual([]);
      expect(e.todosChanged.count).toBe(0);
      await e.service.kick();
      expect(item(db, IA1)!.note).toBe("from the phone");
      expect(e.todoDeals).toEqual([[A]]);
    });

    it("P6: a page holding only an AI removal: localWrites === 1, deals = [A], both signals once", async () => {
      const { db, A, e } = await synced();
      e.server.removeOnline(onlineItem(e, IA2));
      const r = await e.service.kick();
      expect(item(db, IA2)).toBeUndefined();
      expect(r!.pull).toMatchObject({ rows: 1, localWrites: 1, deals: [A] });
      expect(e.todoDeals).toEqual([[A]]);
      expect(e.todosChanged.count).toBe(1);
    });

    it("P7: an AI purge of a local row: localWrites === 1, deals = [A]", async () => {
      const { db, A, e } = await synced();
      e.server.purgeOnline(onlineItem(e, IA2));
      const r = await e.service.kick();
      expect(item(db, IA2)).toBeUndefined();
      expect(r!.pull).toMatchObject({ rows: 1, localWrites: 1, deals: [A] });
      expect(e.todoDeals).toEqual([[A]]);
    });
  });

  // ================================================================ P (every writer site)
  describe("P: every local writer names its deal", () => {
    it("P8: a list new online with no items (createChecklist alone) -> deals = [A]", async () => {
      const { db, A, e } = await synced();
      const my = onlineList(e, MYA);
      const list: FakeTodo = {
        ...my,
        id: fid(97, 1),
        localId: fid(97, 1),
        templateId: "tpl-new",
        fields: { template_name: "Closing", is_private: false },
        changeSeq: e.server.nextSeq(USER_A),
        parts: { ...my.parts, order: { rev: 1, value: null, at: Date.now(), by: "ai_app:conn-1", edit_seq: null } },
      };
      e.server.todos.push(list);
      const r = await e.service.kick();
      expect(db.prepare("SELECT transaction_id FROM transaction_checklists WHERE id = ?").get(list.id)).toEqual({ transaction_id: A });
      expect(r!.pull).toMatchObject({ localWrites: 1, deals: [A] });
      expect(e.todoDeals).toEqual([[A]]);
    });

    it("P9: a failed local write-back re-applied after the last page (reapplyFailedWrites alone) -> deals = [A]", async () => {
      const { db, A, e } = await synced();
      e.server.aiSet(onlineItem(e, IA1), "note", "the winner");
      await pass(e);
      e.todoDeals.length = 0;
      // as a confirm whose write-back failed leaves it: shadow on the winner, local row on the old value, a notice
      db.prepare("INSERT INTO cloud_sync_applying (id, started_at) VALUES (1, 'x')").run();
      db.prepare(SET_CHECKLIST_ITEM_NOTE_SQL).run(...noteItemArgs("the loser", IA1));
      db.exec("DELETE FROM cloud_sync_applying");
      db.prepare(
        "INSERT INTO cloud_sync_todo_notices (project_ref, owner_user_id, entity, local_id, part, kind, created_at) VALUES (?, ?, 'item', ?, 'note', 'local_write_failed', 'x')",
      ).run(PROJECT, USER_A, IA1);
      const r = await e.service.kick();
      expect(item(db, IA1)!.note).toBe("the winner");
      expect(r!.pull).toMatchObject({ rows: 0, localWrites: 1, deals: [A] });
      expect(e.todoDeals).toEqual([[A]]);
    });
  });

  // ================================================================ S
  describe("S: the sender", () => {
    it("S1: an own edit answered 'lost' writes the winner here -> todos.deals = [A], one per-deal signal", async () => {
      const { db, A, e } = await synced();
      const t = onlineItem(e, IA1);
      t.parts.note = { rev: t.parts.note.rev + 1, value: "from the phone", at: Date.now() + 60_000, by: "ai_app:conn-1", edit_seq: null };
      db.prepare(SET_CHECKLIST_ITEM_NOTE_SQL).run(...noteItemArgs("desk", IA1));
      const r = await e.service.kick();
      expect(r!.todos).toMatchObject({ confirmed: 1, deals: [A] });
      expect(item(db, IA1)!.note).toBe("from the phone");
      expect(r!.pull).toMatchObject({ localWrites: 0, deals: [] });
      expect(e.todoDeals).toEqual([[A]]);
    });

    it("S3: batch 1 confirms a winner on A, then a stop ends the pass before batch 2 -> A is still sent", async () => {
      const { db, A, e } = await synced();
      // more than one call's worth of synced items on deal B (MAX_OPS_PER_CALL = 200), so their notes need two calls
      const ids: string[] = [];
      for (let i = 0; i < 205; i++) {
        const id = `ffffffff-0000-4000-8000-${String(i).padStart(12, "0")}`;
        ids.push(id);
        db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(id, MYB, `Extra ${i}`, null, 1, null, 0);
      }
      await pass(e);
      e.todoDeals.length = 0;
      e.todosChanged.count = 0;
      const t = onlineItem(e, IA1);
      t.parts.note = { rev: t.parts.note.rev + 1, value: "from the phone", at: Date.now() + 60_000, by: "ai_app:conn-1", edit_seq: null };
      db.prepare(SET_CHECKLIST_ITEM_NOTE_SQL).run(...noteItemArgs("desk", IA1)); // edited first: it is in call 1
      for (const id of ids) db.prepare(SET_CHECKLIST_ITEM_NOTE_SQL).run(...noteItemArgs("n", id));
      const real = e.client.todoPush.bind(e.client);
      let calls = 0;
      jest.spyOn(e.client, "todoPush").mockImplementation(async (...args: Parameters<typeof real>) => {
        calls++;
        const res = await real(...args);
        if (calls === 1) e.service.runner!.requestStop(); // call 2's guard() ends the pass "stopped"
        return res;
      });
      await e.service.kick();
      expect(calls).toBe(1);
      expect(item(db, IA1)!.note).toBe("from the phone"); // call 1 held A's op and wrote the winner here
      expect(e.todoDeals).toEqual([[A]]);
    });

    it("S2: a plain confirm (the server kept this computer's value) names no deal, though the event is sent", async () => {
      const { db, e } = await synced();
      db.prepare(SET_CHECKLIST_ITEM_NOTE_SQL).run(...noteItemArgs("desk", IA1));
      const r = await e.service.kick();
      expect(r!.todos).toMatchObject({ confirmed: 1, deals: [] });
      expect(e.todoDeals).toEqual([]);
      expect(e.todosChanged.count).toBe(1);
    });
  });

  // ================================================================ K
  describe("K: the runner, once per runPass", () => {
    it("K4: two iterations, the first writes A, the second nothing -> one emit naming A", async () => {
      const { A, e } = await synced();
      e.server.aiAdd(onlineList(e, MYA), "Order the appraisal");
      const it2 = twoIterations(e, (real) => real());
      const summary = await e.service.kick();
      expect(it2.calls()).toBe(2);
      expect(summary!.pull).toMatchObject({ localWrites: 0, deals: [] });
      expect(e.todoDeals).toEqual([[A]]);
      expect(e.todosChanged.count).toBe(1);
    });

    it("K5: the first iteration writes A, the second throws -> still one emit naming A", async () => {
      const { A, e } = await synced();
      e.server.aiAdd(onlineList(e, MYA), "Order the appraisal");
      twoIterations(e, async () => {
        throw new Error("second iteration failed");
      });
      expect(await e.service.kick()).toBeNull();
      expect(e.todoDeals).toEqual([[A]]);
      expect(e.todosChanged.count).toBe(1);
    });

    it("K6: a pass queued while a locked action runs: its re-run (not through kick) emits its deals", async () => {
      const { A, e } = await synced();
      e.server.aiAdd(onlineList(e, MYA), "Order the appraisal");
      const runner = e.service.runner!;
      let release: () => void = () => undefined;
      const held = new Promise<void>((r) => (release = r));
      const exclusive = (runner as unknown as { exclusive: <T>(fn: () => Promise<T>) => Promise<T> }).exclusive.bind(runner);
      const action = exclusive(async () => {
        await held;
        return true;
      });
      await new Promise((r) => setTimeout(r, 0));
      expect(await runner.runPass()).toMatchObject({ outcome: "queued" });
      release();
      await action;
      await new Promise((r) => setTimeout(r, 0));
      await runner.whenIdle();
      expect(e.todoDeals).toEqual([[A]]);
      expect(e.todosChanged.count).toBe(1);
    });

    it("K7: page 1 commits deal A, page 2 fails at its cursor write -> the runner still emits [A]", async () => {
      const { db, A, e } = await synced();
      const list = onlineList(e, MYA);
      for (let i = 0; i < 500; i++) e.server.aiAdd(list, `Bulk ${i}`);
      e.server.aiSet(onlineItem(e, IB1), "note", "page two");
      const real = db.prepare.bind(db);
      let cursorWrites = 0;
      (db as { prepare: unknown }).prepare = (sql: string) => {
        if (sql.startsWith("UPDATE cloud_sync_todo_cursor SET last_seq = ?, horizon = ?") && ++cursorWrites === 2)
          throw Object.assign(new Error("disk"), { code: "SQLITE_FULL" });
        return real(sql);
      };
      expect(await e.service.kick()).toBeNull();
      (db as { prepare: unknown }).prepare = real;
      expect(cursorWrites).toBe(2);
      expect((db.prepare("SELECT COUNT(*) AS n FROM transaction_checklist_items WHERE title LIKE 'Bulk %'").get() as { n: number }).n).toBe(500);
      expect(item(db, IB1)!.note).toBeNull();
      expect(e.todoDeals).toEqual([[A]]);
      expect(e.todosChanged.count).toBe(1);
    });

    it("K8: one pass that writes -> cloud-todos:changed exactly once (kick() no longer sends it)", async () => {
      const { e } = await synced();
      e.server.aiSet(onlineItem(e, IA1), "note", "from the phone");
      await e.service.kick();
      expect(e.todosChanged.count).toBe(1);
      expect(e.todoDeals).toHaveLength(1);
    });

    it.each(["wrong_account", "signed_out", "identity_mismatch", "not_enabled", "other_computer"] as const)(
      "K9: the first iteration writes A, the second ends %s -> nothing is sent",
      async (outcome) => {
        const { e } = await synced();
        e.server.aiAdd(onlineList(e, MYA), "Order the appraisal");
        twoIterations(e, async () => ({ outcome, done: 0, failed: 0 }));
        await e.service.kick();
        expect(e.todoDeals).toEqual([]);
        expect(e.todosChanged.count).toBe(0);
      },
    );

    it("K9: a session event during the pass (new epoch) -> nothing is sent", async () => {
      const { e } = await synced();
      e.server.aiAdd(onlineList(e, MYA), "Order the appraisal");
      twoIterations(e, async () => {
        e.emit("saved", USER_A);
        return { outcome: "stopped", done: 0, failed: 0 };
      });
      await e.service.kick();
      expect(e.todoDeals).toEqual([]);
      expect(e.todosChanged.count).toBe(0);
    });

    it("a stopped iteration under the same session keeps what the pass already wrote", async () => {
      const { A, e } = await synced();
      e.server.aiAdd(onlineList(e, MYA), "Order the appraisal");
      twoIterations(e, async () => ({ outcome: "stopped", done: 0, failed: 0 }));
      await e.service.kick();
      expect(e.todoDeals).toEqual([[A]]);
    });

    it("nothing changed -> nothing is sent", async () => {
      const { e } = await synced();
      await e.service.kick();
      expect(e.todoDeals).toEqual([]);
      expect(e.todosChanged.count).toBe(0);
    });
  });
});
