/**
 * @jest-environment node
 *
 * BACKLOG-4284 PR-4 — the shipped desktop (2.51.0 code, unchanged) against the server's answers when an AI app
 * attaches a checklist template to a deal (the `attach_template` tool) and the desktop attached the same template
 * while offline. Every server answer here is TRANSCRIBED from the hosted-test capture (helpers/attachTemplateCapture-4284.ts,
 * which cites the answer part each fixture came from); the fake server only fills in the op ids the desktop sends
 * and the online deal id.
 *
 *   D1   offline local checklist L + AI attach A -> push: create_checklist answered `mapped` onto A, with an empty
 *        pull in that pass (L bound to A, nothing left to send, L at order 0 before any pulled row) -> pull ->
 *        one local checklist, 2N items, nothing parked, N "Added by Claude" markers; N3: L takes A's order, which
 *        the server holds as NULL and the desktop writes as 0
 *   D1b  the same with the pull first (the AI's page arrives before the desktop's push)
 *   D2   the attach page alone -> one local checklist with the N items; description, is_required and
 *        expected_document_type kept; each item marked as added by the AI app
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, freshDb, insertDeal, PROJECT, USER_A } from "./helpers/fixtures";
import { makeEngine, pass, startAndPass, type Engine } from "./helpers/engine";
import { enableForUser } from "../../db/cloudSyncDbService";
import { pullTodos } from "../todos/puller";
import { CloudClient } from "../cloudClient";
import { CloudTodoScreens } from "../todoScreens";
import { INSERT_CHECKLIST_ITEM_SQL, INSERT_CHECKLIST_SQL } from "../../db/checklistSql";
import type { JsonValue } from "../jcs";
import * as fx from "./helpers/attachTemplateCapture-4284";

type Row = Record<string, unknown>;
type Answer = Record<string, JsonValue>;
const fid = (kind: number, n: number) => `00000000-0000-0000-${String(kind).padStart(4, "0")}-${String(n).padStart(12, "0")}`;
const INSTALL = fx.FX_INSTALL; // the capture's desktop install: its own rows in the pages carry `desktop:<this id>`
const CL = fid(3, 1);
const I0 = fid(4, 1);
const N = 3;

const outbox = (db: TestDb) => db.prepare("SELECT * FROM cloud_sync_todo_outbox WHERE owner_user_id = ?").all(USER_A) as Row[];
const shadow = (db: TestDb, localId: string) => db.prepare("SELECT * FROM cloud_sync_todo_state WHERE local_id = ?").get(localId) as Row | undefined;
const listsOf = (db: TestDb, deal: string) =>
  db.prepare("SELECT * FROM transaction_checklists WHERE transaction_id = ? AND template_id = ?").all(deal, fx.FX_TEMPLATE) as Row[];
const itemsOf = (db: TestDb, checklist: string) =>
  db.prepare("SELECT * FROM transaction_checklist_items WHERE checklist_id = ? ORDER BY sort_order, created_at, id").all(checklist) as Row[];
const parked = (db: TestDb) => (db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_todo_parked").get() as { n: number }).n;
/** The ops of every push after the first `from` push calls (the turn-on pass sends the first checklist). */
const pushOps = (e: Engine, from = 0) => e.server.callsTo("cloud_todo_push").slice(from).flatMap((c) => c.args.p_ops as Array<Record<string, JsonValue>>);

/** Every string equal to a key of `ids` becomes its value (the capture's deal id -> the fake server's deal id). */
function fill<T extends JsonValue>(v: T, ids: Record<string, string>): T {
  if (typeof v === "string") return (ids[v] ?? v) as T;
  if (Array.isArray(v)) return v.map((x) => fill(x, ids)) as T;
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, fill(x as JsonValue, ids)])) as T;
  return v;
}

/** The server's answer to one create_checklist op, as given. The D1 control replaces this with today's server. */
const serverAnswer = (r: Answer, _op: Record<string, JsonValue>): Answer => r;

/** A cloud_todo_push answer built from the transcribed one: each op the desktop sent gets its transcribed result. */
function pushAnswer(transcribed: JsonValue, ops: Array<Record<string, JsonValue>>): JsonValue {
  const results = (transcribed as { results: Answer[] }).results;
  return {
    ok: true,
    results: ops.map((op) => {
      const r =
        op.kind === "create_checklist"
          ? results.find((x) => x.entity === "checklist")
          : results.find((x) => x.entity === "item" && x.local_id === op.local_id);
      if (!r) throw new Error(`no transcribed answer for ${String(op.kind)} ${String(op.local_id)}`);
      const a = { ...r, op_id: op.op_id };
      return op.kind === "create_checklist" ? serverAnswer(a, op) : a;
    }),
  };
}

/**
 * A pull page with nothing past the desktop's cursor. The envelope is the transcribed one (capture.d1.pull, the
 * same seven keys: ok, head, rows, horizon, next_after, resync_required, install_max_edit_seq) with its rows taken
 * out. head and next_after are the cursor the desktop sent: cloud_todo_pull returns rows in (after, head] and
 * next_after = greatest(head, after) on a short page (helpers/fakeServer.ts header, cloud_todo_pull :1018-1075,
 * checked against the real function by supabase/tests/backlog-4263-pr4b). An observed empty page of the real
 * function: supabase/tests/backlog-4263-pr4c/harness-4c.results.json Q2k_pull_after_purge (rows [], head = next_after).
 */
function emptyPage(args: Record<string, JsonValue>): JsonValue {
  const page = fx.D1_PULL as Record<string, JsonValue>;
  const after = typeof args.p_after_seq === "number" ? args.p_after_seq : 0;
  return { ...page, rows: [], head: after, next_after: after, horizon: typeof args.p_horizon === "number" ? args.p_horizon : page.horizon };
}

function profile(): { db: TestDb; deal: string } {
  const db = freshDb();
  db.prepare("INSERT INTO cloud_sync_install (project_ref, install_id, machine_hash, created_at) VALUES (?, ?, NULL, '2026-11-01T00:00:00.000Z')").run(PROJECT, INSTALL);
  const deal = dealId();
  insertDeal(db, deal, USER_A);
  db.prepare(INSERT_CHECKLIST_SQL).run(CL, deal, "tpl-1", "Purchase", 0);
  db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(I0, CL, "Inspection", null, 1, "inspection", 0);
  enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
  return { db, deal };
}

function engine(db: TestDb): Engine {
  const e = makeEngine(db, {});
  Object.defineProperty(e.clock, "now", { get: () => new Date(), set: () => undefined, configurable: true });
  e.server.serverNow = () => Date.now();
  return e;
}

function screensOf(e: Engine, db: TestDb): CloudTodoScreens {
  return new CloudTodoScreens({
    db: () => db,
    dbReady: () => true,
    client: e.client,
    projectRef: PROJECT,
    sessionUser: () => e.service.sessionUser(),
    localSessionUser: () => e.service.localSessionUser(),
    isOnline: () => e.online.value,
    installId: () => e.service.installIdForScreens(),
    archivedDealIds: async () => new Set((await e.service.listRemovedDeals()).map((d) => d.transactionId)),
    onlineDealLocalIds: () => e.service.onlineDealLocalIds(),
    kick: () => e.service.kick(),
  });
}

/** Turned on, one pass: the deal and its first checklist online. Returns the id map capture -> this run. */
async function synced(): Promise<{ db: TestDb; deal: string; e: Engine; ids: Record<string, string>; pushed: number }> {
  const { db, deal } = profile();
  const e = engine(db);
  await startAndPass(e);
  expect(outbox(db)).toEqual([]);
  const online = e.server.deals.find((d) => d.localId === deal);
  expect(online).toBeDefined();
  // the AI app's connection, so the marker names it (mcp_list_my_connections)
  e.server.connections = [{ id: fx.FX_CONNECTION, client_name: "Claude", provider: "anthropic", redirect_host: "claude.ai", consented_at: "2026-11-01T00:00:00Z", last_used_at: null }];
  return { db, deal, e, ids: { [fx.FX_DEAL]: online!.id }, pushed: e.server.callsTo("cloud_todo_push").length };
}

/**
 * The desktop attaches the template while offline: the local checklist L and its items, written with the app's own
 * statements, from the values the harness pushed (capture.d1.push_ops). L sits second on the deal (order 1), so the
 * move N3 describes is visible.
 */
function attachOffline(db: TestDb, deal: string): void {
  const ops = fx.D1_PUSH_OPS as Array<Record<string, JsonValue>>;
  const cl = ops[0];
  db.prepare(INSERT_CHECKLIST_SQL).run(fx.L, deal, cl.template_id, cl.template_name, 1);
  for (const op of ops.slice(1)) {
    db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(op.local_id, fx.L, op.title, op.description, op.is_required ? 1 : 0, op.expected_document_type, op.sort_order);
  }
}

/** The ops the shipped desktop sent carry every field the harness sent as the desktop, with the same value. */
function expectSameOps(e: Engine, ids: Record<string, string>, pushed: number): void {
  const sent = pushOps(e, pushed).filter((o) => o.kind === "create_checklist" || o.kind === "create_item");
  const want = fill(fx.D1_PUSH_OPS, ids) as Array<Record<string, JsonValue>>;
  expect(sent.map((o) => o.local_id)).toEqual(want.map((o) => o.local_id));
  for (const [i, w] of want.entries()) {
    const { op_id: _op, ...rest } = w;
    // L's order here is 1 (above); the harness pushed it at 0
    expect(sent[i]).toMatchObject(w.kind === "create_checklist" ? { ...rest, sort_order: 1 } : rest);
  }
}

/** The local end state D1 and D1b require for the AI checklist `a` (cloud) and its items `aiItems`. */
async function expectOneListTwoN(db: TestDb, e: Engine, deal: string, a: string, aiItems: string[]): Promise<void> {
  const lists = listsOf(db, deal);
  expect(lists.map((l) => l.id)).toEqual([fx.L]);
  expect(shadow(db, fx.L)).toMatchObject({ cloud_id: a });
  // N3 (PR-2 review row 18c5676e): the AI checklist's order is NULL online; 2.51 writes it locally as 0, so the
  // person's list moves from second to first
  expect(lists[0].sort_order).toBe(0);
  const items = itemsOf(db, fx.L);
  expect(items).toHaveLength(2 * N);
  expect(items.map((i) => i.id).sort()).toEqual([fx.L_I1, fx.L_I2, fx.L_I3, ...aiItems].sort());
  expect(parked(db)).toBe(0);
  expect(outbox(db)).toEqual([]);
  // the AI app's items carry the template's fields as the attach wrote them
  expect(aiItems.map((id) => items.find((i) => i.id === id)).map((i) => [i!.title, i!.description, i!.is_required, i!.expected_document_type])).toEqual([
    ["Signed offer", "Both parties", 1, "offer"],
    ["Inspec​tion report", "Note\u0007here", 0, "inspection"],
    ["Anything else", null, 0, null],
  ]);
  const markers = (await screensOf(e, db).forDeal(deal)).markers;
  const added = Object.entries(markers).filter(([, m]) => m.kind === "added");
  expect(added.map(([id]) => id).sort()).toEqual([...aiItems].sort());
  for (const [, m] of added) expect(m.who).toBe("Claude");
}

describe(`Keepr Cloud: a template attached by an AI app, on 2.51 desktop code [${DRIVER}]`, () => {
  it("D1: offline L + AI attach A; push answers `mapped` onto A, then the pull: one local checklist, 2N items, nothing parked, N markers; L takes order 0 (N3)", async () => {
    const { db, deal, e, ids, pushed } = await synced();
    attachOffline(db, deal);
    expect(outbox(db).length).toBeGreaterThan(0);
    // Pass 1: the push gets the transcribed `mapped` answer; the pull gets an EMPTY page, so whatever binds L to A
    // here is the push answer alone (PR-4 review row 2076d0f9, S1: the pull's W27 path would bind it anyway).
    let emptyPages = 0;
    e.server.override = (fn, args) => {
      if (fn === "cloud_todo_push") return { data: pushAnswer(fill(fx.D1_PUSH, ids), args.p_ops as Array<Record<string, JsonValue>>), error: null, status: 200 };
      if (fn === "cloud_todo_pull") {
        emptyPages++;
        return { data: emptyPage(args), error: null, status: 200 };
      }
      return undefined;
    };
    await pass(e);
    expectSameOps(e, ids, pushed);
    expect(emptyPages).toBeGreaterThan(0);
    // before any pulled row: the `mapped` answer alone made L the local copy of A, sent nothing more, and gave L
    // A's order (NULL online, 0 locally — N3)
    expect(shadow(db, fx.L)).toMatchObject({ cloud_id: fx.D1_A });
    expect(outbox(db)).toEqual([]);
    expect(listsOf(db, deal).map((l) => [l.id, l.sort_order])).toEqual([[fx.L, 0]]);
    expect(itemsOf(db, fx.L)).toHaveLength(N);

    // Pass 2: the transcribed pull
    e.server.override = (fn, args) => {
      if (fn === "cloud_todo_push") return { data: pushAnswer(fill(fx.D1_PUSH, ids), args.p_ops as Array<Record<string, JsonValue>>), error: null, status: 200 };
      if (fn === "cloud_todo_pull") return { data: fill(fx.D1_PULL, ids), error: null, status: 200 };
      return undefined;
    };
    const beforePull = pushOps(e).length;
    await pass(e);
    expect(pushOps(e)).toHaveLength(beforePull);
    await expectOneListTwoN(db, e, deal, fx.D1_A, [fx.D1_A_I1, fx.D1_A_I2, fx.D1_A_I3]);

    // a second pass with the server answering normally sends nothing back and changes nothing
    e.server.override = null;
    const sent = pushOps(e).length;
    await pass(e);
    expect(pushOps(e)).toHaveLength(sent);
    expect(itemsOf(db, fx.L)).toHaveLength(2 * N);
    expect(parked(db)).toBe(0);
  });

  it("D1b: the AI's page arrives first (before the desktop's push), then push and pull: the same end state", async () => {
    const { db, deal, e, ids, pushed } = await synced();
    attachOffline(db, deal);
    e.server.override = (fn) => (fn === "cloud_todo_pull" ? { data: fill(fx.D1B_PULL_FIRST, ids), error: null, status: 200 } : undefined);
    const client = new CloudClient(e.server.transport, 5_000);
    const r = await pullTodos({ db, client, projectRef: PROJECT, userId: USER_A, installId: INSTALL, now: () => new Date(), guard: () => undefined, stopOn: () => undefined });
    expect(r.outcome).toBe("done");
    // W27: L had no online record yet, so the pulled A binds to it and A's items land under L
    expect(shadow(db, fx.L)).toMatchObject({ cloud_id: fx.D1B_A });
    expect(itemsOf(db, fx.L)).toHaveLength(2 * N);
    expect(e.server.callsTo("cloud_todo_push")).toHaveLength(pushed);

    e.server.override = (fn, args) => {
      if (fn === "cloud_todo_push") return { data: pushAnswer(fill(fx.D1B_PUSH, ids), args.p_ops as Array<Record<string, JsonValue>>), error: null, status: 200 };
      if (fn === "cloud_todo_pull") return { data: fill(fx.D1B_PULL, ids), error: null, status: 200 };
      return undefined;
    };
    await pass(e);
    expectSameOps(e, ids, pushed);
    await expectOneListTwoN(db, e, deal, fx.D1B_A, [fx.D1B_A_I1, fx.D1B_A_I2, fx.D1B_A_I3]);
  });

  it("D2: the attach page alone -> one local checklist with the N items; description, is_required, expected_document_type kept; each marked as added by the AI app", async () => {
    const { db, deal, e, ids, pushed } = await synced();
    e.server.override = (fn) => (fn === "cloud_todo_pull" ? { data: fill(fx.D1B_PULL_FIRST, ids), error: null, status: 200 } : undefined);
    await pass(e);
    const lists = listsOf(db, deal);
    // the pulled checklist's local id is its cloud id (the page's local_id); its name as stored online
    expect(lists.map((l) => [l.id, l.template_name, l.sort_order])).toEqual([[fx.D1B_A, "KT4284 bro​kerage\u0007", 0]]);
    const items = itemsOf(db, fx.D1B_A);
    expect(items.map((i) => [i.id, i.title, i.description, i.is_required, i.expected_document_type, i.sort_order, i.is_checked])).toEqual([
      [fx.D1B_A_I1, "Signed offer", "Both parties", 1, "offer", 0, 0],
      [fx.D1B_A_I2, "Inspec​tion report", "Note\u0007here", 0, "inspection", 1, 0],
      [fx.D1B_A_I3, "Anything else", null, 0, null, 2, 0],
    ]);
    // created_by ai_app: the marker the puller writes from the row's create (its title part's `by`)
    for (const i of items) {
      expect(JSON.parse(String(shadow(db, i.id as string)!.changed_json))).toMatchObject({ part: "create", by: `ai_app:${fx.FX_CONNECTION}` });
    }
    const markers = (await screensOf(e, db).forDeal(deal)).markers;
    expect(items.map((i) => markers[i.id as string])).toEqual(items.map(() => expect.objectContaining({ kind: "added", who: "Claude" })));
    expect(parked(db)).toBe(0);
    expect(outbox(db)).toEqual([]);
    expect(e.server.callsTo("cloud_todo_push")).toHaveLength(pushed);
  });
});
