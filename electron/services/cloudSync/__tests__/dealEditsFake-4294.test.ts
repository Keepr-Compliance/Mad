/**
 * @jest-environment node
 *
 * BACKLOG-4294: the cases of helpers/dealSyncCases-4294.json, run against helpers/fakeDesktop.ts. The lists the app itself
 * repeats are compared with the same file.
 */
import CASES from "./helpers/dealSyncCases-4294.json";
import PARTS from "../../../../supabase/contracts/cloud-deal-parts-v1.json";
import { FakeServer } from "./helpers/fakeServer";
import { dealId, USER_A } from "./helpers/fixtures";
import { OTHER, type Row } from "./helpers/dealEdits";
import { dealAnswerAction } from "../deals/answers";
import { DEAL_PART_COLUMNS, DEAL_PARTS } from "../deals/dealParts";

const A = dealId(801);
const NOW = Date.parse("2027-01-10T12:00:00.000Z");
const opId = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;

interface Case {
  name: string;
  caller: string;
  deal: { locked?: boolean; removed?: boolean; export_status?: string; collector_ready?: boolean };
  edited_elsewhere?: { part: string; value: Row; age_s: number; edit_seq: number };
  op: { kind: string; entity: string; part: string; value: Row; base: string; age_s: number | null; edit_seq: number; clock_stepped?: boolean; held_locked?: boolean; id?: string };
  answer: Row;
  kept_in_ledger: boolean;
  after: { part?: string; value?: Row };
}

function online(c: Case) {
  const s = new FakeServer(USER_A);
  s.oneComputer = true;
  s.serverNow = () => NOW;
  s.activeInstall = A;
  s.acceptedAt = "2027-01-01T00:00:00.000Z";
  s.desktop.serverStep = 1;
  s.desktop.listed = true;
  const call = (fn: string, args: Record<string, unknown>) => s.respond(fn, { p_expected_user_id: USER_A, p_source_install_id: A, p_protocol: 100, ...args } as never) as Row;
  s.desktop.secondComputer(USER_A, OTHER);
  call("cloud_install_announce", { p_app_version: "2.54.0", p_platform: "darwin" });
  const deal = {
    local_id: "t-1", source_install_id: A, content_hash: "a".repeat(64), protocol: 100, property_address: "9 Old Rd", property_street: null, property_city: null, property_state: null,
    property_zip: null, transaction_type: "purchase", status: "active", started_at: "2026-10-01T00:00:00.000Z", closed_at: null, lock_reason: c.deal.locked ? "submitted" : null,
    details: { v: 1, sale_price: 500000, export_status: c.deal.export_status ?? "not_exported" },
  };
  s.respond("cloud_upsert_deal", { p_expected_user_id: USER_A, p_deal: deal } as never);
  if (c.deal.collector_ready !== false) call("cloud_install_ready", { p_feed: "deals", p_ready: true, p_seq: 1 });
  const id = s.deals[0].id;
  const feed = (part: string) => ((call("cloud_deal_pull", { p_after_seq: 0, p_limit: 500, p_horizon: null }).rows as Row[]).find((r) => r.entity === "deal")!.parts as Record<string, Row>)[part];
  return { s, call, id, feed };
}

describe("the fake server answers like the functions of the migration", () => {
  it.each((CASES.cases as unknown as Case[]).map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const { s, call, id, feed } = online(c);
    s.desktop.refusesOwnExported = true;
    const old = c.op.part in PARTS.deal.parts ? feed(c.op.part).rev : null;
    if (c.edited_elsewhere) {
      const x = c.edited_elsewhere;
      expect(s.desktop.editElsewhere(USER_A, "t-1", x.part, x.value, { install: OTHER, ageS: x.age_s, editSeq: x.edit_seq })).toMatchObject({ status: "applied" });
    }
    if (c.deal.removed) s.respond("cloud_delete_deal", { p_expected_user_id: USER_A, p_cloud_deal_id: id } as never);
    const at = NOW;
    const op: Row = {
      op_id: opId(1), kind: c.op.kind, entity: c.op.entity, id: c.op.id === "unknown" ? opId(999) : id, part: c.op.part, value: c.op.value,
      base_rev: c.op.base === "old" ? old : c.op.part in PARTS.deal.parts ? feed(c.op.part).rev : 1,
      edit_seq: c.op.edit_seq, clock_stepped: c.op.clock_stepped ?? false,
      ...(c.op.held_locked === undefined ? {} : { held_locked: c.op.held_locked }),
      ...(c.op.age_s === null ? {} : { edited_at: new Date(at - c.op.age_s * 1000).toISOString() }),
    };
    const push = () => (call("cloud_deal_push", { p_source_install_id: c.caller === "A" ? A : OTHER, p_sent_at: new Date(at).toISOString(), p_ops: [op] }).results as Row[])[0];
    const r = push();
    const { rev, ...rest } = c.answer;
    expect(r).toMatchObject(rest);
    if (rev !== undefined) expect((r.parts as Record<string, Row>)[c.op.part].rev).toBe(rev);
    expect(JSON.stringify(r)).not.toContain("470000");
    if (c.after.part) expect(feed(c.after.part).value).toEqual(c.after.value);
    // a repeat: the stored answer and nothing written, or judged again
    const head = s.desktop.head(USER_A);
    expect(push()).toEqual(r);
    expect(s.desktop.head(USER_A)).toBe(head);
    expect(s.desktop.ledger.size).toBe(c.kept_in_ledger ? 1 : 0);
  });

  // Amendment 6: the other answer the app is tested with; these four of the list end differently
  const own = (CASES.cases as unknown as Case[]).filter((c) => c.caller === "A" && c.answer.status === "exported");
  it("four cases of the list say exported to the computer the deal comes from", () => {
    expect(own.map((c) => [c.op.part, c.deal.export_status])).toEqual([["address", "exported"], ["address", "re_export_needed"], ["transaction_type", "exported"], ["started_at", "exported"]]);
  });
  it.each(own.flatMap((c) => [[c.name, "A", "applied", c], [c.name, "B", "exported", c]] as const))("%s, sent by %s: %s", (_name, caller, status, c) => {
    const { call, id, feed } = online(c);
    const was = feed(c.op.part).value;
    const op = { op_id: opId(1), kind: "set", entity: "deal", id, part: c.op.part, value: c.op.value, base_rev: feed(c.op.part).rev, edit_seq: 10, edited_at: new Date(NOW - 60_000).toISOString(), clock_stepped: false };
    const [r] = call("cloud_deal_push", { p_source_install_id: caller === "A" ? A : OTHER, p_sent_at: new Date(NOW).toISOString(), p_ops: [op] }).results as Row[];
    expect(r).toMatchObject(status === "applied" ? { status } : { status, field: c.op.part });
    expect(feed(c.op.part).value).toEqual(status === "applied" ? c.op.value : was);
  });

  it("a todo does not move the head of the deal feed; a removal and a restore do", () => {
    const { s, id } = online({ deal: {} } as Case);
    const head = s.desktop.head(USER_A);
    s.nextSeq(USER_A);
    expect(s.desktop.head(USER_A)).toBe(head);
    s.respond("cloud_delete_deal", { p_expected_user_id: USER_A, p_cloud_deal_id: id } as never);
    const removed = s.desktop.head(USER_A);
    expect(removed).toBeGreaterThan(head);
    s.respond("cloud_todo_restore", { p_expected_user_id: USER_A, p_entity: "deal", p_id: id, p_op_id: opId(2) } as never);
    expect(s.desktop.head(USER_A)).toBeGreaterThan(removed);
  });
});

describe("the lists the app repeats", () => {
  it("the parts that can be edited, and their fields", () => {
    expect([...DEAL_PARTS].sort()).toEqual([...CASES.editable_deal_parts].sort());
    const fields = Object.fromEntries(DEAL_PARTS.map((p) => [p, (PARTS.deal.parts as Record<string, string[]>)[p].map((f) => f.split(".").at(-1))]));
    expect(DEAL_PART_COLUMNS).toEqual(fields);
  });

  it("every answer the server does not store is one the app keeps and sends again", () => {
    for (const status of CASES.answers_not_kept.status) expect([status, ["keep", "locked"].includes(dealAnswerAction({ status }))]).toEqual([status, true]);
    for (const reason of CASES.answers_not_kept.reason) expect(dealAnswerAction({ status: "rejected", reason })).toBe("keep");
    expect(dealAnswerAction({ status: "a_word_from_the_future" })).toBe("keep");
    expect(dealAnswerAction({})).toBe("keep");
  });
});
