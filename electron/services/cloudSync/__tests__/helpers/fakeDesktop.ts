/**
 * The calls for desktop apps on the fake server (BACKLOG-4294). A part of FakeServer (server.desktop), in its own file.
 *
 * Behaviour: wire contract part 5 (what the fake must do, requests, one answer per status) with parts 2 and 3; the
 * bodies are transcribed from the functions of migration 20270113100000 (the markers in brackets are the ones in its
 * text):
 *   cloud_desktop_state [STATE:...], cloud_install_announce [ANNOUNCE:...], cloud_install_ready [READY:...],
 *   cloud_deal_push [PUSH:, CLOCK:], _cloud_deal_apply_op [OP:...], _cloud_deal_norm [NORM:...],
 *   _cloud_deal_recorded [LEDGER:...], cloud_deal_pull [PULL:...], _cloud_deal_row_merge [MERGE:...] and the key in
 *   cloud_upsert_deal [KEY:, ROW:].
 * dealSyncCases-4294.json holds the cases that ran against those functions; dealEditsFake-4294.test.ts runs them here.
 *
 * serverStep 0 to 8 decides which functions and which arguments exist (part 2 section 3); anything else is PGRST202, an
 * unknown argument too. Steps above 1 change only that list and which rows without the key clear the number: their own
 * functions are not modelled, and calling one throws.
 *
 * Open and gated are computed, never set by a test (part 2 section 0). A test makes a second computer that may edit with
 * secondComputer().
 */
import type { RpcResponse } from "../../cloudClient";
import type { JsonValue } from "../../jcs";
import type { FakeDeal, FakeServer } from "./fakeServer";

type Row = Record<string, JsonValue>;
type Args = Record<string, JsonValue>;

/** Part 2 section 3: from which step a function exists, and from which step an existing one takes another argument. */
const FUNCTION_STEP: Record<string, number> = {
  cloud_desktop_state: 1,
  cloud_install_announce: 1,
  cloud_install_ready: 1,
  cloud_deal_push: 1,
  cloud_deal_pull: 1,
  cloud_register_install: 3,
  cloud_list_computers: 3,
  cloud_remove_computer: 3,
  cloud_deal_copy_page: 4,
  cloud_upsert_removal_marks: 6,
  cloud_deal_messages_page: 7,
  cloud_message_pull: 7,
  cloud_message_bodies: 7,
  cloud_takeover_complete: 7,
};
const PROTOCOL_ARGUMENT_STEP: Record<string, number> = {
  cloud_claim_install: 3,
  set_my_cloud_autosave: 3,
  cloud_todo_push: 4,
  cloud_todo_pull: 4,
  cloud_tombstone: 6,
  cloud_list_install_rows: 6,
  cloud_mark_deal_synced: 6,
};
/** Part 2 section 6, "rows without the key": the step whose migration makes the function a writer of the register. */
const KEY_STEP: Record<string, number> = { cloud_upsert_deal: 1, cloud_upsert_parties: 2, cloud_upsert_messages: 6, cloud_upsert_files: 6 };

const DETAILS = [
  "listing_price", "sale_price", "earnest_money_amount", "commission_offered_rate", "commission_actual_rate", "commission_gross_amount",
  "mutual_acceptance_date", "inspection_deadline", "financing_deadline", "closing_deadline", "representation_start_date",
];
const AMOUNTS = DETAILS.slice(0, 6);
const DATES = DETAILS.slice(6);
const ADDRESS = ["property_address", "property_street", "property_city", "property_state", "property_zip"];
const EDITABLE = ["address", "transaction_type", "status", "started_at", "closed_at", ...DETAILS];
const NOT_KEPT = ["locked", "computer_needs_update", "not_found", "refused_removed", "more"];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DAY = 86_400_000;

/** [_cloud_deal_parts] */
function partsOf(r: Row): Record<string, Row> {
  const d = (r.details ?? {}) as Row;
  const out: Record<string, Row> = { address: Object.fromEntries(ADDRESS.map((k) => [k, r[k] ?? null])) };
  for (const k of ["transaction_type", "status", "started_at", "closed_at"]) out[k] = { [k]: r[k] ?? null };
  for (const k of DETAILS) out[k] = { [k]: d[k] ?? null };
  out.stage = { stage: d.stage ?? null };
  out.detection = Object.fromEntries(["detection_status", "detection_source", "detection_confidence", "detection_method", "reviewed_at"].map((k) => [k, r[k] ?? null]));
  out.submission = { lock_reason: r.lock_reason ?? null, submission_status: d.submission_status ?? null };
  out.export = { export_status: d.export_status ?? null };
  return out;
}

const same = (a: Row | undefined, b: Row | undefined) => !!a && !!b && Object.keys(a).length === Object.keys(b).length && Object.keys(a).every((k) => a[k] === b[k]);
const realDay = (v: string) => {
  const d = new Date(`${v}T00:00:00.000Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().startsWith(v);
};

/** [_cloud_deal_norm] the value in its stored form, or null when it is not a value of that part. */
function norm(part: string, v: JsonValue | undefined): Row | null {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const o = v as Row;
  const keys = Object.keys(o).sort();
  if (part === "address") {
    if (JSON.stringify(keys) !== JSON.stringify([...ADDRESS].sort())) return null;
    return ADDRESS.every((k) => o[k] === null || typeof o[k] === "string") ? o : null;
  }
  if (keys.length !== 1 || keys[0] !== part) return null;
  const x = o[part];
  if (x === null) return part === "status" ? null : o;
  if (AMOUNTS.includes(part)) return typeof x === "number" ? o : null;
  if (typeof x !== "string") return null;
  if (part === "status") return ["pending", "active", "closed"].includes(x) ? o : null;
  if (part === "transaction_type") return ["purchase", "sale", "other"].includes(x) ? o : null;
  if (part === "started_at" || part === "closed_at") return /^\d{4}-\d{2}-\d{2}T00:00:00(\.0{1,6})?Z$/.test(x) && realDay(x.slice(0, 10)) ? { [part]: `${x.slice(0, 10)}T00:00:00.000Z` } : null;
  if (DATES.includes(part)) return /^\d{4}-\d{2}-\d{2}$/.test(x) && realDay(x) ? o : null;
  return null;
}

interface Meta {
  rev: number;
  by: string | null;
  eff: number;
  es: number | null;
}
interface StoredDeal {
  /** The stored row, in the names of p_deal. */
  row: Row;
  meta: Map<string, Meta>;
  seq: number;
  removed: boolean;
  /** [_cloud_todo_deal_locked] submitted, as the brokerage's side of the server knows it. */
  submitted?: boolean;
  /** desk_sent: per part somebody else changed, what this computer sent last. */
  desk: Map<string, Row>;
}
interface Install {
  protocol: number | null;
  readyAt: number | null;
  registeredAt: number | null;
  releasedAt: number | null;
  removedAt: number | null;
  removedOnceAt: number | null;
  lastSeenAt: number;
}

const missing = (): RpcResponse => ({ data: null, error: { code: "PGRST202", status: 404 }, status: 404 });

export class FakeDesktop {
  /** 0: a server without cloud_desktop_state. */
  serverStep = 0;
  /** What the answer says about it, when a test wants something else than serverStep: 9, "x", null for "no key". */
  stepInAnswer: { value: JsonValue | undefined } | null = null;
  /** The state answers {ok, state} without `desktop`: a server that was rolled back. */
  rolledBack = false;
  /** Functions the step promises and that are missing at the moment. */
  readonly missingNow = new Set<string>();
  // the settings of the contract (part 5 section 2 b)
  listed = false;
  listedAt: number | null = null;
  protocolRequired = 100;
  dealHistory = true;
  dealEdits = true;
  messageIdentity = false;
  messagePeopleFields = false;
  /** Rows a page holds at most (part 5 section 2 h). */
  pageSize = 500;
  /** Unknown keys in every answer, an entity nobody knows in every page. */
  extraKeys = false;
  unknownEntity = false;
  /** The next operation gets this status instead of being applied. */
  nextStatus: string | null = null;
  /** Answers "exported" to the computer the deal comes from as well, like the first migration; not from the second on (Amendment 6). */
  refusesOwnExported = false;

  readonly installs = new Map<string, Install>();
  readonly stored = new Map<string, StoredDeal>();
  readonly ledger = new Map<string, Row>();
  readonly events: Array<{ owner: string; by: string; seq: number; row: Row }> = [];
  private readonly heads = new Map<string, { last: number; horizon: number }>();
  private readonly faults: Array<{ fn: string; kind: "refuse" | "lost" | "before" | "hold"; code?: string; wait?: Promise<void> }> = [];

  constructor(private readonly server: FakeServer) {}

  // ---------------------------------------------------------------- faults (part 5 section 2 h)

  refuseNext(fn: string, code: string): void {
    this.faults.push({ fn, kind: "refuse", code });
  }
  /** The server does it; the answer never arrives. */
  lostAnswer(fn: string): void {
    this.faults.push({ fn, kind: "lost" });
  }
  failBefore(fn: string): void {
    this.faults.push({ fn, kind: "before" });
  }
  /** The next call of fn has been applied and its answer waits until release() is called. */
  hold(fn: string): () => void {
    let release: () => void = () => undefined;
    this.faults.push({ fn, kind: "hold", wait: new Promise<void>((r) => (release = r)) });
    return release;
  }

  /** Null: no fault is set for this call, and the transport goes its usual way in one step. */
  faulty(fn: string, answer: () => RpcResponse): Promise<RpcResponse> | null {
    const i = this.faults.findIndex((f) => f.fn === fn);
    if (i < 0) return null;
    const [f] = this.faults.splice(i, 1);
    const lost: RpcResponse = { data: null, error: { code: "" } };
    if (f.kind === "refuse") return Promise.resolve({ data: { ok: false, error: f.code }, error: null, status: 200 });
    if (f.kind === "before") return Promise.resolve(lost);
    const res = answer();
    return f.kind === "lost" ? Promise.resolve(lost) : (f.wait as Promise<void>).then(() => res);
  }

  // ---------------------------------------------------------------- which calls exist

  /** PGRST202 for a function or an argument this step does not have; undefined: the call exists. */
  absent(fn: string, args: Args): RpcResponse | undefined {
    if (this.missingNow.has(fn) || this.serverStep < (FUNCTION_STEP[fn] ?? 0)) return missing();
    if (this.rolledBack && fn in FUNCTION_STEP && fn !== "cloud_desktop_state") return missing();
    if (fn in PROTOCOL_ARGUMENT_STEP && "p_protocol" in args && this.serverStep < PROTOCOL_ARGUMENT_STEP[fn]) return missing();
    return undefined;
  }

  handles(fn: string): boolean {
    return fn in FUNCTION_STEP;
  }

  // ---------------------------------------------------------------- accounts and computers

  private key = (uid: string, install: unknown) => `${uid}|${String(install)}`;
  private newInstall(): Install {
    return { protocol: null, readyAt: null, registeredAt: null, releasedAt: null, removedAt: null, removedOnceAt: null, lastSeenAt: this.server.serverNow() };
  }
  install(uid: string, install: unknown): Install | undefined {
    return this.installs.get(this.key(uid, install));
  }
  /** Another computer that is registered and released. */
  secondComputer(uid: string, install: string, protocol: number | null = 100): Install {
    const at = this.server.serverNow();
    const i = { ...this.newInstall(), protocol, registeredAt: at, releasedAt: at };
    this.installs.set(this.key(uid, install), i);
    return i;
  }

  private edits(): boolean {
    return this.dealEdits && this.dealHistory;
  }
  open(uid: string): boolean {
    const active = this.server.activeInstall;
    return this.listed && active !== null && (this.install(uid, active)?.protocol ?? 0) >= this.protocolRequired;
  }
  gated(uid: string): boolean {
    const active = this.server.activeInstall;
    if (active === null) return false;
    return [...this.installs].some(([k, i]) => k.startsWith(`${uid}|`) && k !== this.key(uid, active) && i.registeredAt !== null && i.removedAt === null);
  }
  private gone(uid: string, install: unknown): boolean {
    return this.server.removedInstalls.has(this.key(uid, install)) || (this.install(uid, install)?.removedAt ?? null) !== null;
  }
  /** [READY:accepted] said after Keepr Cloud was last turned on. */
  ready(uid: string, install: unknown): boolean {
    const i = this.install(uid, install);
    return !!i && i.readyAt !== null && i.removedAt === null && i.readyAt > Date.parse(this.server.acceptedAt ?? "");
  }
  private installJson(uid: string, install: unknown): Row {
    const i = this.install(uid, install);
    const live = !!i && i.removedAt === null;
    return {
      registered: live && i.registeredAt !== null,
      released: live && i.releasedAt !== null,
      notice: "none",
      removed: this.gone(uid, install),
      protocol: i?.protocol ?? null,
      ready_deals: this.ready(uid, install),
      takeover_open: false,
    };
  }

  // ---------------------------------------------------------------- the feed

  /** [FEED:head] a number of the sequence shared with the todos; only a change of a deal moves the deal head. */
  private takeSeq(uid: string): number {
    const last = this.server.nextSeq(uid);
    const h = this.heads.get(uid);
    this.heads.set(uid, { last, horizon: h?.horizon ?? (this.turnedOff.has(uid) ? last : 0) });
    return last;
  }
  private readonly turnedOff = new Set<string>();
  head(uid: string): number {
    return this.heads.get(uid)?.last ?? 0;
  }

  /** Turn-off: deals, history and ledger go; the next deal gets a horizon above every number given before. */
  turnOff(uid: string): void {
    for (const id of [...this.stored.keys()]) if (!this.server.deals.some((d) => d.id === id)) this.stored.delete(id);
    for (const k of [...this.ledger.keys()]) if (k.startsWith(`${uid}|`)) this.ledger.delete(k);
    for (let i = this.events.length - 1; i >= 0; i--) if (this.events[i].owner === uid) this.events.splice(i, 1);
    this.heads.delete(uid);
    this.turnedOff.add(uid);
  }

  /** The ledger's daily job: answers older than 90 days (a test calls it after moving the clock that far). */
  purgeLedger(): void {
    this.ledger.clear();
  }

  private bump(uid: string, s: StoredDeal, part: string, by: string, eff: number, es: number | null): number {
    const rev = (s.meta.get(part)?.rev ?? 1) + 1;
    s.meta.set(part, { rev, by, eff, es });
    return rev;
  }

  /** [FEED:remove, FEED:restore] a removal or a restore made by any call takes a number. */
  noticeRemovals(uid: string): void {
    for (const d of [...this.server.deals, ...this.server.softRemovedDeals]) {
      const s = this.stored.get(d.id);
      if (!s || d.owner !== uid) continue;
      const removed = this.server.softRemovedDeals.includes(d);
      if (removed === s.removed) continue;
      s.removed = removed;
      this.bump(uid, s, "removed", "cloud_user:owner", this.server.serverNow(), null);
      s.seq = this.takeSeq(uid);
    }
  }

  // ---------------------------------------------------------------- whole rows

  /** [KEY:number] before the row is looked at. */
  refusesRow(uid: string, p: Row): boolean {
    return this.serverStep >= 1 && this.gated(uid) && typeof p.protocol === "number" && p.protocol < this.protocolRequired;
  }

  /** The stored values after cloud_upsert_deal answered `applied` or `unchanged` for `d`. */
  saved(uid: string, d: FakeDeal, p: Row, status: string): void {
    const by = `desktop:${d.install}`;
    let s = this.stored.get(d.id);
    if (!s) {
      s = { row: { ...p }, meta: new Map(), seq: this.takeSeq(uid), removed: false, desk: new Map() };
      this.stored.set(d.id, s);
      return;
    }
    if (status !== "applied") return;
    const cur = partsOf(s.row);
    const sent = partsOf(p);
    const row: Row = { ...p, details: { ...((p.details ?? {}) as Row) } };
    let numbered = false;
    for (const part of Object.keys(sent)) {
      if (same(sent[part], cur[part])) {
        s.desk.delete(part); // [MERGE:same]
        continue;
      }
      if (EDITABLE.includes(part) && this.edits() && (typeof p.protocol === "number" || s.desk.has(part))) {
        // [MERGE:keep] the stored value stays; without the key, a value other than the one sent last has lost
        if (typeof p.protocol !== "number" && !same(s.desk.get(part), sent[part])) {
          this.lost(uid, d.id, part, sent[part], cur[part], by, s.meta.get(part)?.by ?? by, null);
          s.desk.set(part, sent[part]);
        }
        this.put(row, part, cur[part]);
        continue;
      }
      if (this.dealHistory) this.bump(uid, s, part, by, -Infinity, null);
      numbered = true;
    }
    s.row = row;
    if (numbered) s.seq = this.takeSeq(uid); // [ROW:number]
  }

  /** Part 2 section 6: a row without the key takes back a number that was high enough, and the ready mark with it. */
  sawRows(uid: string, fn: string, install: unknown, rows: Row[]): void {
    if (this.serverStep < (KEY_STEP[fn] ?? 99)) return;
    const i = this.install(uid, install);
    if (!i) return;
    i.lastSeenAt = this.server.serverNow();
    if (rows.some((r) => r.protocol === undefined) && (i.protocol ?? 0) >= this.protocolRequired) {
      i.protocol = null;
      i.readyAt = null;
    }
  }

  private put(row: Row, part: string, value: Row): void {
    if (DETAILS.includes(part)) row.details = { ...((row.details ?? {}) as Row), ...value };
    else Object.assign(row, value);
  }

  private lost(uid: string, id: string, part: string, loser: Row, winner: Row, by: string, otherBy: string, eff: number | null): void {
    const seq = this.takeSeq(uid);
    const at = new Date(eff !== null && Number.isFinite(eff) ? eff : this.server.serverNow()).toISOString();
    this.events.push({ owner: uid, by, seq, row: { entity: "event", seq, about: "deal", cloud_id: id, part, outcome: "lost", loser_value: loser, winner_value: winner, by, other_by: otherBy, at } });
  }

  // ---------------------------------------------------------------- the calls

  answer(fn: string, a: Args): Row {
    const uid = this.server.tokenUser;
    if (!uid) return { ok: false, error: "not_authorized" };
    if (a.p_expected_user_id !== uid) return { ok: false, error: "wrong_account" };
    const out = this.call(fn, uid, a);
    return this.extraKeys ? { ...out, a_key_from_the_future: true } : out;
  }

  private call(fn: string, uid: string, a: Args): Row {
    if (!a.p_source_install_id || typeof a.p_protocol !== "number") return { ok: false, error: "invalid_input" };
    switch (fn) {
      case "cloud_desktop_state":
        return this.state(uid, a);
      case "cloud_install_announce":
        return this.announce(uid, a);
      case "cloud_install_ready":
        return this.setReady(uid, a);
      case "cloud_deal_push":
        return this.push(uid, a);
      case "cloud_deal_pull":
        return this.pull(uid, a);
      default:
        throw new Error(`${fn} is not modelled here`);
    }
  }

  private state(uid: string, a: Args): Row {
    const state = this.server.respond("get_my_cloud_autosave_state", {}) as Row;
    if (this.rolledBack) return { ok: true, state };
    const me = a.p_source_install_id;
    const active = this.server.activeInstall;
    const open = this.open(uid);
    const desktop: Record<string, JsonValue | undefined> = {
      server_step: this.stepInAnswer ? this.stepInAnswer.value : this.serverStep,
      protocol_required: this.protocolRequired,
      update_needed: this.gated(uid) && (a.p_protocol as number) < this.protocolRequired,
      deal_edits: this.edits(),
      edit_anywhere: open,
      message_identity: this.messageIdentity,
      message_people_fields: this.messagePeopleFields,
      waiting_for: !this.listed ? "not_listed" : active === null ? "no_collector" : !open ? "collector_needs_update" : !this.ready(uid, active) ? "collector_not_ready" : null,
      deals_elsewhere: this.server.deals.filter((d) => d.owner === uid && d.install !== me).length,
      deal_seq: this.head(uid),
      message_seq: 0,
      messages_without_identity: 0,
      messages_held: 0,
      removal_marks_at: null,
      install: this.installJson(uid, me),
      collector: active === null ? null : { install_id: active, this_one: active === me, since: this.server.activeSince, ready_deals: this.ready(uid, active), takeover_open: false },
    };
    if (desktop.server_step === undefined) delete desktop.server_step;
    return { ok: true, state, desktop: desktop as Row };
  }

  private announce(uid: string, a: Args): Row {
    if (!/^[!-~]([ -~]{0,38}[!-~])?$/.test(String(a.p_app_version)) || !["darwin", "win32", "linux"].includes(String(a.p_platform))) return { ok: false, error: "invalid_input" };
    if (!this.server.isEntitled()) return { ok: false, error: "not_entitled" };
    if (this.gone(uid, a.p_source_install_id)) return { ok: false, error: "install_removed" };
    const k = this.key(uid, a.p_source_install_id);
    const known = this.installs.get(k);
    const now = this.server.serverNow();
    const seen = [...this.installs].filter(([x, i]) => x.startsWith(`${uid}|`) && i.removedAt === null && i.lastSeenAt > now - 90 * DAY).length;
    if (!known && seen >= 20) return { ok: false, error: "too_many_computers" };
    const i = known ?? this.newInstall();
    if ((i.protocol ?? 0) > (a.p_protocol as number)) i.readyAt = null; // [ANNOUNCE:falls]
    i.protocol = a.p_protocol as number;
    i.lastSeenAt = now;
    this.installs.set(k, i);
    return { ok: true, protocol_required: this.protocolRequired, update_needed: this.gated(uid) && i.protocol < this.protocolRequired, install: this.installJson(uid, a.p_source_install_id) };
  }

  /** The refusals every call about edits shares, in the order of part 3 section 1. */
  private refusal(uid: string, a: Args): string | null {
    if (!this.server.isEntitled()) return "not_entitled";
    if (this.gone(uid, a.p_source_install_id)) return "install_removed";
    if (this.gated(uid) && (a.p_protocol as number) < this.protocolRequired) return "update_required";
    if (!this.edits()) return "feature_off";
    return null;
  }
  private otherComputer(uid: string, a: Args): string | null {
    if (!this.server.installInactive(a.p_source_install_id)) return null;
    if (!this.open(uid)) return "feature_off";
    const i = this.install(uid, a.p_source_install_id);
    if (!i || i.registeredAt === null) return "not_registered";
    return i.releasedAt === null ? "notice_pending" : null;
  }

  private setReady(uid: string, a: Args): Row {
    if (!["deals", "messages"].includes(String(a.p_feed)) || typeof a.p_ready !== "boolean" || (a.p_feed === "messages" && a.p_ready) || (a.p_ready && !(typeof a.p_seq === "number" && a.p_seq >= 0))) {
      return { ok: false, error: "invalid_input" };
    }
    const no = this.refusal(uid, a);
    if (no) return { ok: false, error: no };
    if (this.server.installInactive(a.p_source_install_id) && !this.install(uid, a.p_source_install_id)?.registeredAt) return { ok: false, error: "not_registered" };
    if (a.p_feed === "messages") return { ok: true, feed: "messages", ready: false, taken: false };
    const i = this.install(uid, a.p_source_install_id);
    if (i) {
      i.readyAt = a.p_ready ? this.server.serverNow() : null;
      i.lastSeenAt = this.server.serverNow();
    }
    return { ok: true, feed: "deals", ready: a.p_ready && !!i, taken: !!i };
  }

  private push(uid: string, a: Args): Row {
    if (!Array.isArray(a.p_ops)) return { ok: false, error: "invalid_input" };
    const ops = a.p_ops as Row[];
    const no = this.refusal(uid, a) ?? this.otherComputer(uid, a);
    if (no) return { ok: false, error: no };
    if (ops.length > 200 || Buffer.byteLength(JSON.stringify(ops), "utf8") > 1_048_576) return { ok: false, error: "batch_too_large" };
    for (const [index, op] of ops.entries()) {
      if (!op || typeof op !== "object" || typeof op.op_id !== "string" || !UUID.test(op.op_id) || typeof op.kind !== "string") return { ok: false, error: "invalid_input", detail: { index } };
    }
    const sent = typeof a.p_sent_at === "string" ? Date.parse(a.p_sent_at) : NaN;
    const results: Row[] = [];
    for (const op of ops) {
      const k = `${uid}|${String(op.op_id).toLowerCase()}`;
      const kept = this.ledger.get(k); // [PUSH:replay]
      if (kept) {
        results.push(kept);
        continue;
      }
      const age = sent - (typeof op.edited_at === "string" ? Date.parse(op.edited_at) : NaN);
      const eff = !Number.isFinite(age) || age < 0 || age > 365 * DAY || op.clock_stepped === true ? -Infinity : this.server.serverNow() - age;
      let r: Row;
      if (this.nextStatus !== null) {
        r = { op_id: op.op_id, status: this.nextStatus, entity: op.entity, id: op.id };
        this.nextStatus = null;
      } else r = this.applyOp(uid, a.p_source_install_id as string, op, eff);
      if (!NOT_KEPT.includes(String(r.status)) && r.reason !== "unknown_kind") this.ledger.set(k, r); // [PUSH:ledger]
      results.push(r);
    }
    return { ok: true, results };
  }

  private applyOp(uid: string, install: string, op: Row, eff: number): Row {
    const by = `desktop:${install}`;
    if (op.kind !== "set" || op.entity !== "deal") return { op_id: op.op_id, status: "rejected", reason: "unknown_kind", entity: op.entity ?? null, id: op.id ?? null };
    const bad = (["id", "part", "base_rev", "edit_seq", "clock_stepped", "held_locked"] as const).filter((f) => {
      const v = op[f];
      if (f === "id") return typeof v !== "string" || !UUID.test(v);
      if (f === "part") return typeof v !== "string";
      if (v === undefined || v === null) return false;
      return f === "base_rev" || f === "edit_seq" ? !Number.isInteger(v) : typeof v !== "boolean";
    });
    if (bad.length > 0) return { op_id: op.op_id, status: "rejected", reason: "invalid_value", field: [...bad].sort().join(","), entity: "deal", id: op.id ?? null };
    const d = [...this.server.deals, ...this.server.softRemovedDeals].find((x) => x.id === op.id && x.owner === uid);
    const s = d && this.stored.get(d.id);
    if (!d || !s) return { op_id: op.op_id, status: "not_found", entity: "deal", id: op.id };
    const part = op.part as string;
    const out: Row = { op_id: op.op_id, entity: "deal", id: d.id, local_id: d.localId, deal_id: d.id, rows_changed: 0, rows_withheld: 0 };
    if (!EDITABLE.includes(part)) return { ...out, status: "not_editable", field: part.slice(0, 40) };
    const value = norm(part, op.value);
    if (!value) return { ...out, status: "rejected", reason: "invalid_value", field: part };
    const mine = d.install === install;
    if (s.removed && !mine) return { ...out, status: "refused_removed" };
    const m = s.meta.get(part) ?? { rev: 1, by: null, eff: -Infinity, es: null };
    const cur = partsOf(s.row)[part];
    if (same(cur, value)) return { ...out, status: "unchanged", parts: { [part]: { rev: m.rev } } };
    if (!mine && d.install === this.server.activeInstall && !this.ready(uid, d.install)) return { ...out, status: "computer_needs_update" };
    const held = mine && op.held_locked === true;
    if (!held && this.locked(s)) return { ...out, status: "locked" };
    const exported = ((s.row.details ?? {}) as Row).export_status;
    if ((!mine || this.refusesOwnExported) && ["address", "transaction_type", "started_at"].includes(part) && (exported === "exported" || exported === "re_export_needed")) return { ...out, status: "exported", field: part };
    const curBy = m.by ?? `desktop:${d.install}`;
    const es = typeof op.edit_seq === "number" ? op.edit_seq : null;
    const causal = op.base_rev === m.rev || (curBy === by && es !== null && es > (m.es ?? -1));
    if (!causal && !(eff > m.eff || (eff === m.eff && by.split(":")[0] > curBy.split(":")[0]))) {
      this.lost(uid, d.id, part, value, cur, by, curBy, eff);
      return { ...out, status: "lost", parts: { [part]: { rev: m.rev } } };
    }
    this.put(s.row, part, value);
    if (mine) s.desk.delete(part);
    else if (!s.desk.has(part)) s.desk.set(part, cur);
    const rev = this.bump(uid, s, part, by, eff, es);
    d.version += 1;
    s.seq = this.takeSeq(uid);
    if (!causal && curBy !== by) this.lost(uid, d.id, part, cur, value, curBy, by, m.eff); // [OP:tell_other]
    return { ...out, status: s.removed ? "applied_to_removed" : "applied", rows_changed: 1, parts: { [part]: { rev } } };
  }

  private locked(s: StoredDeal): boolean {
    return s.submitted === true || (s.row.lock_reason !== null && s.row.lock_reason !== undefined);
  }

  private pull(uid: string, a: Args): Row {
    const no = this.refusal(uid, a) ?? this.otherComputer(uid, a);
    if (no) return { ok: false, error: no };
    const after = Math.max(typeof a.p_after_seq === "number" ? a.p_after_seq : 0, 0);
    if (after > 0 && a.p_horizon === null) return { ok: false, error: "horizon_required" };
    const limit = Math.min(Math.max(typeof a.p_limit === "number" ? a.p_limit : 500, 1), this.pageSize);
    const me = `desktop:${String(a.p_source_install_id)}`;
    const h = this.heads.get(uid) ?? { last: 0, horizon: 0 };
    const all: Array<{ seq: number; row: Row }> = this.events.filter((e) => e.owner === uid && e.by === me).map((e) => ({ seq: e.seq, row: e.row }));
    let max: number | null = null;
    for (const d of [...this.server.deals, ...this.server.softRemovedDeals]) {
      const s = this.stored.get(d.id);
      if (!s || d.owner !== uid) continue;
      for (const m of s.meta.values()) if (m.by === me && m.es !== null) max = Math.max(max ?? m.es, m.es);
      if (d.install === a.p_source_install_id) all.push({ seq: s.seq, row: this.feedRow(d, s) });
    }
    const page = all.filter((x) => x.seq > after && x.seq <= h.last).sort((x, y) => x.seq - y.seq).slice(0, limit);
    const more = page.length === limit;
    const rows = page.map((x) => x.row);
    if (this.unknownEntity) rows.push({ entity: "something_new", seq: page.length > 0 ? page[page.length - 1].seq : h.last, cloud_id: "x" });
    return {
      ok: true,
      head: h.last,
      rows,
      horizon: h.horizon,
      next_after: more ? page[page.length - 1].seq : Math.max(h.last, after),
      install_max_edit_seq: max,
      resync_required: after > h.last || (after > 0 && h.horizon > (a.p_horizon as number) && h.horizon > after),
    };
  }

  /** [_cloud_deal_row_json] */
  feedRow(d: FakeDeal, s: StoredDeal): Row {
    const parts: Row = {};
    for (const [k, value] of Object.entries({ ...partsOf(s.row), removed: { removed: s.removed } as Row })) {
      const m = s.meta.get(k);
      parts[k] = { rev: m?.rev ?? 1, value, by: m?.by ?? null, at: m && Number.isFinite(m.eff) ? new Date(m.eff).toISOString() : null, edit_seq: m?.es ?? null };
    }
    const at = new Date(this.server.serverNow());
    return {
      entity: "deal", seq: s.seq, cloud_id: d.id, local_id: d.localId, version: d.version,
      removed_at: s.removed ? at.toISOString() : null, removed_by: null, restorable_until: s.removed ? new Date(at.getTime() + 30 * DAY).toISOString() : null,
      locked: this.locked(s), parts,
    };
  }

  // ---------------------------------------------------------------- what tests ask and do

  /** The online deal of a local id. */
  deal(localId: string): { d: FakeDeal; s: StoredDeal } {
    const d = [...this.server.deals, ...this.server.softRemovedDeals].find((x) => x.localId === localId);
    const s = d && this.stored.get(d.id);
    if (!d || !s) throw new Error(`no online deal for ${localId}`);
    return { d, s };
  }
  online(localId: string, part: string): { value: Row; rev: number } {
    const { s } = this.deal(localId);
    return { value: partsOf(s.row)[part], rev: s.meta.get(part)?.rev ?? 1 };
  }
  /** An edit another computer makes, through the same core as a push. */
  editElsewhere(uid: string, localId: string, part: string, value: Row, o: { install: string; ageS?: number | null; editSeq?: number | null; base?: number | null }): Row {
    const { d } = this.deal(localId);
    const eff = o.ageS === null ? -Infinity : this.server.serverNow() - (o.ageS ?? 0) * 1000;
    const base = o.base === undefined ? this.online(localId, part).rev : o.base;
    return this.applyOp(uid, o.install, { op_id: "ff".padStart(32, "0"), kind: "set", entity: "deal", id: d.id, part, value, base_rev: base, edit_seq: o.editSeq ?? null }, eff);
  }
}
