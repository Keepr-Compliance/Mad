/**
 * @jest-environment node
 *
 * BACKLOG-4273 — the renderer fixture for "an AI app added a todo to My items while the deal was open" comes from the
 * real producers: the pull page applier (applyTodoPage) writes the row, and getChecklistsForTransaction
 * (checklists:get, audience "agent") answers what the deal screen reads. The renderer suite
 * src/components/__tests__/TransactionDetails-4273-cloud-todos-refresh.test.tsx reads the JSON this writes.
 *
 * Why not the 3476 producer: it opens the bundled driver directly, which only loads under Electron's ABI. This suite
 * runs on the Keepr Cloud test handle (helpers/sqlite: the bundled driver when it loads, else node:sqlite), so it
 * runs under plain jest. Regenerate (never hand-edit):
 *
 *   CHECKLIST_FIXTURE_WRITE=1 npx jest electron/services/db/__tests__/checklistRendererFixtures-4273.test.ts
 *
 * THE PULLED ROW IS TRANSCRIBED, NOT INVENTED. Source: stage R6 on the NAS dry-run database, a rolled-back call
 * (main checkout: scratchpad/4271/handtest-fixes/pr2/R6.stage.sql, answer R6.answer.txt, the row alone in
 * R6.pull-row.json). R6 is PR 1's stage R6-pre (scratchpad/4271/handtest-fixes/nas/R6-pre.sql) with the text of
 * migration 20261207100000 run first in the same call. Stage R0 (pr2/R0.answer.txt) showed that database's bodies of
 * cloud_todo_pull, _cloud_todo_item_json and _cloud_todo_apply_op equal the hosted pins (postcheck-final-m2.sql,
 * backlog-4271-w model.py). The add went through _cloud_todo_apply with the op _mcp_todo_call builds (its NAS body is
 * older than hosted, so the tool itself was not called here). It is the row as pulled AFTER the BACKLOG-4273 server
 * change: `is_required: true`. Against R6-pre's row it differs only in is_required, ids, timestamps and change_seq.
 * Substituted, and nothing else: cloud_id/local_id -> AI_ITEM; cloud_deal_id and cloud_checklist_id -> the fake
 * server's ids for this deal and its My items list; every `ai_app:<connection id>` -> `ai_app:conn-1`; change_seq ->
 * the next sequence of this run. Values, part shapes, revs and timestamps are as answered.
 *
 * `ticked`: the person then ticks "Call lender" on the desktop (setChecklistItemChecked, the checklists:check writer).
 */
import * as fs from "fs";
import * as nodePath from "path";
import type { TestDb } from "../../cloudSync/__tests__/helpers/sqlite";

let db: TestDb;
jest.mock("../core/dbConnection", () => ({
  dbGet: (sql: string, params: unknown[] = []) => db.prepare(sql).get(...(params as never[])),
  dbAll: (sql: string, params: unknown[] = []) => db.prepare(sql).all(...(params as never[])),
  dbRun: (sql: string, params: unknown[] = []) => db.prepare(sql).run(...(params as never[])),
  dbTransaction: (fn: () => unknown) => db.transaction(fn)(),
  ensureDb: () => db,
  getRawDatabase: () => db,
}));
jest.mock("../../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

import { DRIVER } from "../../cloudSync/__tests__/helpers/sqlite";
import { dealId, freshDb, insertDeal, PROJECT, USER_A } from "../../cloudSync/__tests__/helpers/fixtures";
import { makeEngine, startAndPass } from "../../cloudSync/__tests__/helpers/engine";
import { enableForUser } from "../cloudSyncDbService";
import { getTodoCursor } from "../cloudSyncTodoDbService";
import { applyTodoPage } from "../cloudSyncTodoPullDb";
import { getChecklistsForTransaction, setChecklistItemChecked } from "../checklistDbService";
import { MY_ITEMS_TEMPLATE_ID } from "../checklistPrivacy";
import { INSERT_CHECKLIST_ITEM_SQL, INSERT_CHECKLIST_SQL, INSERT_PRIVATE_CHECKLIST_SQL } from "../checklistSql";

const fid = (kind: number, n: number) => `00000000-0000-0000-${String(kind).padStart(4, "0")}-${String(n).padStart(12, "0")}`;
const INSTALL = fid(98, 4273);
const CL = fid(3, 1);
const MY = fid(3, 2);
const I1 = fid(4, 1);
const I2 = fid(4, 2);
export const AI_ITEM = fid(4, 99);
const DEAL = dealId(4273);

const FIXTURE = nodePath.join(
  __dirname, "..", "..", "..", "..",
  "src", "components", "transactionDetailsModule", "components", "checklist",
  "__tests__", "fixtures", "checklistFixtures-4273.json",
);

/** R6's pulled row (see the header), with the substitutions listed there. */
function pulledAiAdd(cloudDealId: string, cloudChecklistId: string, changeSeq: number): Record<string, unknown> {
  const by = "ai_app:conn-1";
  const at = "2026-12-07T11:34:47.938349+00:00";
  return {
    cloud_checklist_id: cloudChecklistId,
    cloud_deal_id: cloudDealId,
    cloud_id: AI_ITEM,
    change_seq: changeSeq,
    created_at: "2026-12-07T11:34:47.713029+00:00",
    created_by: by,
    description: null,
    entity: "item",
    expected_document_type: null,
    is_required: true,
    local_created_at: null,
    local_id: AI_ITEM,
    parts: {
      done: { app: null, at, by, edit_seq: null, rev: 1, value: { checked_at: null, is_checked: false } },
      due: { at, by, edit_seq: null, rev: 1, value: null },
      note: { app: null, at, by, edit_seq: null, rev: 1, value: null },
      order: { at, by, edit_seq: null, rev: 1, value: 0 },
      removed: { at, by, edit_seq: null, rev: 1, value: { kind: null, removed_at: null } },
      title: { at, by, edit_seq: null, rev: 1, value: "Order the appraisal" },
    },
    purged: false,
  };
}

const CLOCK_KEYS = new Set(["checkedAt", "selectedAt", "created_at", "createdAt", "linked_at"]);
const FIXED_INSTANT = "2026-03-10T12:00:00.000Z";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** Ids -> `id-N` in first-seen order (keys too), as the 3476 producer does; clock-stamped columns -> one instant. */
function normalize(value: unknown): unknown {
  const seen = new Map<string, string>();
  const id = (v: string) => (seen.get(v) ?? (seen.set(v, `id-${seen.size + 1}`), seen.get(v)!));
  const walk = (v: unknown, key?: string): unknown => {
    if (Array.isArray(v)) return v.map((x) => walk(x));
    if (v && typeof v === "object")
      return Object.fromEntries(Object.entries(v as Record<string, unknown>).map(([k, x]) => [UUID.test(k) ? id(k) : k, walk(x, k)]));
    if (typeof v === "string" && key && CLOCK_KEYS.has(key)) return FIXED_INSTANT;
    if (typeof v === "string" && UUID.test(v)) return id(v);
    return v;
  };
  return walk(value);
}

async function produce(): Promise<Record<string, unknown>> {
  db = freshDb();
  db.prepare("INSERT INTO cloud_sync_install (project_ref, install_id, machine_hash, created_at) VALUES (?, ?, NULL, '2026-11-01T00:00:00.000Z')").run(PROJECT, INSTALL);
  insertDeal(db, DEAL, USER_A);
  db.prepare(INSERT_CHECKLIST_SQL).run(CL, DEAL, "tpl-1", "Purchase", 0);
  db.prepare(INSERT_PRIVATE_CHECKLIST_SQL).run(MY, DEAL, MY_ITEMS_TEMPLATE_ID, "My items", 1);
  db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(I1, CL, "Inspection", null, 1, "inspection", 0);
  db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(I2, MY, "Call lender", null, 1, null, 0);
  enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
  const e = makeEngine(db);
  Object.defineProperty(e.clock, "now", { get: () => new Date(), set: () => undefined, configurable: true });
  e.server.serverNow = () => Date.now();
  await startAndPass(e);
  const before = await getChecklistsForTransaction(DEAL, "agent");
  const list = e.server.todos.find((t) => t.entity === "checklist" && t.localId === MY)!;
  const cur = getTodoCursor(db, PROJECT, USER_A)!;
  const seq = cur.last_seq + 1;
  const counts = applyTodoPage(
    db,
    { projectRef: PROJECT, userId: USER_A, installId: INSTALL, now: new Date() },
    { rows: [pulledAiAdd(list.dealId, list.id, seq)], next_after: seq, horizon: cur.last_seq, install_max_edit_seq: null },
    500,
  );
  expect(counts).toMatchObject({ applied: 1, localWrites: 1 });
  const after = await getChecklistsForTransaction(DEAL, "agent");
  expect(await setChecklistItemChecked(I2, true)).toBe(true);
  const ticked = await getChecklistsForTransaction(DEAL, "agent");
  return normalize({ transactionId: DEAL, aiItemId: AI_ITEM, before, after, ticked }) as Record<string, unknown>;
}

afterEach(() => db?.close());

describe(`BACKLOG-4273 — renderer fixture: an AI app's add pulled into My items [${DRIVER}]`, () => {
  it("the committed fixture is what the pull and checklists:get emit today", async () => {
    const produced = await produce();
    if (process.env.CHECKLIST_FIXTURE_WRITE === "1") fs.writeFileSync(FIXTURE, JSON.stringify(produced, null, 2) + "\n");
    const committed = JSON.parse(fs.readFileSync(FIXTURE, "utf8")) as unknown;
    expect(produced).toEqual(committed);
  });
});
