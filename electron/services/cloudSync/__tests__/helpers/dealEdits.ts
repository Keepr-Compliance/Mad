/**
 * One computer that collects, its deals and the fake server, for the suites on edits of deals (BACKLOG-4294).
 * The clocks are the real one: the edit time is written by the database trigger, the send time by the app.
 */
import { DEVICE_1, makeEngine, pass, startAndPass, type Engine } from "./engine";
import { FakeServer } from "./fakeServer";
import type { FakeDesktop } from "./fakeDesktop";
import { dealId, enableUser, freshDb, insertDeal, PROJECT, USER_A } from "./fixtures";
import type { TestDb } from "./sqlite";
import type { JsonValue } from "../../jcs";

/** Another computer of the account. */
export const OTHER = dealId(802);
export type Row = Record<string, JsonValue>;

export interface Rig {
  db: TestDb;
  server: FakeServer;
  desktop: FakeDesktop;
  e: Engine;
  id: string;
  /** This computer's install id. */
  me: () => string;
  /** One more pass, a minute later. */
  next: () => ReturnType<typeof pass>;
  /** The harness closes the app between any two calls and opens it on the same file. */
  restart: () => void;
  outbox: () => Array<Record<string, unknown>>;
  shadow: (part?: string) => { rev: number | null; value: unknown; flag: string | null; await_rev: number | null } | undefined;
  local: (column?: string) => unknown;
  cursor: () => Record<string, unknown> | undefined;
  notices: () => Array<{ part: string; kind: string; seq: number | null; dismissed_at: string | null }>;
  edit: (column: string, value: unknown) => void;
  /** The names of the calls since the last look, the state reads left out. */
  calls: () => string[];
  ops: () => Row[];
}

export const NEW_CALLS = ["cloud_desktop_state", "cloud_install_announce", "cloud_install_ready", "cloud_deal_push", "cloud_deal_pull"];

/** step 0: a server of 2.53.0. A deal at 450000, not saved yet. */
export function rig(step = 1, o: { db?: TestDb; deal?: Record<string, unknown> } = {}): Rig {
  const db = o.db ?? freshDb();
  const id = dealId();
  const server = new FakeServer(USER_A);
  server.oneComputer = true;
  server.desktop.serverStep = step;
  let now = Date.now();
  server.serverNow = () => now + 700;
  if (!o.db) enableUser(db, USER_A, PROJECT, { reconciledAt: new Date(now).toISOString() });
  insertDeal(db, id, USER_A, { property_street: "12 Main St", property_state: "WA", property_zip: "98000", transaction_type: "purchase", started_at: "2026-10-01", sale_price: 450000, ...o.deal });
  const open = () => {
    const e = makeEngine(db, { server });
    e.device.id = DEVICE_1;
    e.clock.now = new Date(now);
    return e;
  };
  let seen = 0;
  const all = (sql: string) => db.prepare(sql).all() as Array<Record<string, unknown>>;
  const r: Rig = {
    db,
    server,
    desktop: server.desktop,
    e: open(),
    id,
    me: () => (db.prepare("SELECT install_id FROM cloud_sync_install WHERE project_ref = ?").get(PROJECT) as { install_id: string }).install_id,
    next: () => {
      now = Math.max(now + 60_000, Date.now());
      r.e.clock.now = new Date(now);
      return pass(r.e);
    },
    restart: () => {
      r.e.service.stop();
      r.e = open();
    },
    outbox: () => all("SELECT * FROM cloud_sync_deal_outbox ORDER BY local_id, part"),
    shadow: (part = "sale_price") => {
      const s = db.prepare("SELECT rev, value_json, flag, await_rev FROM cloud_sync_deal_state WHERE local_id = ? AND part = ?").get(id, part) as { rev: number | null; value_json: string | null; flag: string | null; await_rev: number | null } | undefined;
      return s && { rev: s.rev, value: s.value_json === null ? null : (JSON.parse(s.value_json) as unknown), flag: s.flag, await_rev: s.await_rev };
    },
    local: (column = "sale_price") => (db.prepare(`SELECT ${column} AS v FROM transactions WHERE id = ?`).get(id) as { v: unknown }).v,
    cursor: () => db.prepare("SELECT last_seq, horizon, full_pull_owed, full_pull_kind FROM cloud_sync_deal_cursor WHERE owner_user_id = ?").get(USER_A) as Record<string, unknown> | undefined,
    notices: () => all("SELECT part, kind, seq, dismissed_at FROM cloud_sync_deal_notices ORDER BY id") as never,
    edit: (column, value) => void db.prepare(`UPDATE transactions SET ${column} = ? WHERE id = ?`).run(value, id),
    calls: () => {
      const names = server.calls.slice(seen).map((c) => c.fn);
      seen = server.calls.length;
      return names.filter((n) => n !== "cloud_desktop_state" && n !== "get_my_cloud_autosave_state");
    },
    ops: () => server.callsTo("cloud_deal_push").flatMap((c) => c.args.p_ops as Row[]),
  };
  return r;
}

/** The state most cases start from: saved, ready, 450000 online at revision 2 and in the shadow. */
export async function settled(step = 1, o: Parameters<typeof rig>[1] = {}): Promise<Rig> {
  const r = rig(step, o);
  await startAndPass(r.e);
  r.edit("sale_price", 440000);
  await r.next();
  r.edit("sale_price", 450000);
  await r.next();
  r.calls();
  return r;
}
