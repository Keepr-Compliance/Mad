/**
 * Sends the edits of deals that wait on this computer: cloud_deal_push (BACKLOG-4294, wire contract part 3 sections 3
 * to 5). Runs after the whole rows of the pass: the server ignores the editable parts of a row that carries the
 * protocol key, so an edit reaches it only this way.
 *
 * Nothing is written locally between the call and its answer. A lost answer leaves every row as it was: the next pass
 * sends the same bytes under the same op_id and the server repeats the answer it stored. Each answer is one local
 * transaction (applyDealAnswer).
 */
import type { CallResult, CloudClient } from "../cloudClient";
import { MISSING_FUNCTION } from "../desktopState";
import type { JsonValue } from "../jcs";
import { withEditTimeAtSend } from "../todos/sender";
import { clockStepped, normOpId, wireOpId, type WireOp } from "../todos/wire";
import {
  applyDealAnswer,
  readDealOutbox,
  setDealEditAside,
  type DealEditAudit,
  type DealOutboxRow,
} from "../../db/cloudSyncDealDbService";
import type { SqlDb } from "../../db/cloudSyncSqlDb";
import { databaseNow, seedTodoCounter, stepTodoEpoch } from "../../db/cloudSyncTodoDbService";
import { dealAnswerAction } from "./answers";

/** The server's limits are 200 operations and 1 MB; bytes are kept below. */
export const MAX_EDITS_PER_CALL = 200;
export const MAX_EDIT_BYTES_PER_CALL = 900 * 1024;

/**
 * "skipped": the server does not take this call now (switched off, missing for the moment, a word this build does not
 * know). Outbox and place in the feed stay, and the next pass asks again.
 */
export type DealStepOutcome = "idle" | "done" | "partial" | "skipped" | "failed";

export interface DealStepDeps {
  db: SqlDb;
  client: CloudClient;
  projectRef: string;
  userId: string;
  installId: string;
  now: () => Date;
  /** The runner's synchronous check before every call (throws to stop the pass). */
  guard: () => void;
  /** The runner's shared stop codes (throws). */
  stopOn: (res: CallResult) => void;
  audit: DealEditAudit;
  log: { warn(message: string, meta?: Record<string, unknown>): void };
}

export interface DealSendSummary {
  outcome: DealStepOutcome;
  calls: number;
  /** Edits the server answered, whatever the answer. */
  answered: number;
  /** Edits that left the outbox. */
  settled: number;
  /** Parts written to deals on this computer. */
  written: number;
  code?: string;
}

/** One refused or failed call, for a step that must not end the pass. */
export function stepOutcome(res: Exclude<CallResult, { kind: "ok" }>): DealStepOutcome {
  return res.kind === "refused" || res.code === MISSING_FUNCTION ? "skipped" : "failed";
}

function encode(row: DealOutboxRow, epoch: number): WireOp {
  return {
    op_id: wireOpId(row.op_id),
    kind: "set",
    entity: "deal",
    id: row.cloud_id,
    part: row.part,
    value: JSON.parse(row.value_json) as JsonValue,
    base_rev: row.base_rev,
    edit_seq: row.edit_seq,
    edited_at: row.edited_at,
    clock_stepped: clockStepped(row, epoch),
    ...(row.held_locked === 1 ? { held_locked: true } : {}),
  };
}

/** `fresh`: only edits the server has not answered yet (the second send of a pass, after the scan). */
export async function sendDealEdits(deps: DealStepDeps, fresh = false): Promise<DealSendSummary> {
  const { db, projectRef, userId } = deps;
  const summary: DealSendSummary = { outcome: "idle", calls: 0, answered: 0, settled: 0, written: 0 };
  let queue = db.transaction(() => {
    seedTodoCounter(db, projectRef);
    return readDealOutbox(db, projectRef, userId, fresh);
  })();
  // From here one local write per answer, each its own transaction: they are separated by the calls.
  if (queue.length === 0) return summary;
  let most = MAX_EDITS_PER_CALL;
  while (queue.length > 0) {
    deps.guard();
    const epoch = stepTodoEpoch(db, projectRef, deps.now()) ?? 0;
    const batch: Array<{ row: DealOutboxRow; op: WireOp }> = [];
    let bytes = 2;
    for (const row of queue) {
      const op = encode(row, epoch);
      const size = Buffer.byteLength(JSON.stringify(op), "utf8") + 1;
      if (batch.length > 0 && (batch.length >= most || bytes + size > MAX_EDIT_BYTES_PER_CALL)) break;
      batch.push({ row, op });
      bytes += size;
    }
    const sentAt = deps.now().toISOString();
    const databaseAt = databaseNow(db);
    const res = await deps.client.dealPush(userId, deps.installId, sentAt, batch.map((b) => withEditTimeAtSend(b.op, sentAt, databaseAt) as JsonValue));
    summary.calls++;
    deps.stopOn(res);
    if (res.kind === "refused" && res.code === "batch_too_large") {
      if (batch.length > 1) {
        most = Math.floor(batch.length / 2);
        continue;
      }
      setDealEditAside(db, batch[0].row, res.code, deps.audit, deps.now());
      queue = queue.slice(1);
      continue;
    }
    if (res.kind === "refused" && res.code === "invalid_input" && res.index !== undefined && res.index < batch.length) {
      deps.log.warn("[CloudSync] One edit of a deal cannot be sent", { code: res.code });
      const bad = batch[res.index].row;
      setDealEditAside(db, bad, res.code, deps.audit, deps.now());
      queue = queue.filter((r) => r !== bad);
      continue;
    }
    if (res.kind !== "ok") {
      deps.log.warn("[CloudSync] Edits of deals not sent (will retry)", { code: res.code });
      return { ...summary, outcome: stepOutcome(res), code: res.code };
    }
    const byOp = new Map<string, Record<string, unknown>>();
    for (const r of Array.isArray(res.body.results) ? (res.body.results as unknown[]) : []) {
      if (r && typeof r === "object" && !Array.isArray(r)) byOp.set(normOpId((r as Record<string, unknown>).op_id), r as Record<string, unknown>);
    }
    for (const { row } of batch) {
      const answer = byOp.get(normOpId(row.op_id));
      if (!answer) continue;
      const r = applyDealAnswer(db, row, answer, dealAnswerAction(answer), deps.audit, deps.now());
      summary.answered++;
      if (r.settled) summary.settled++;
      summary.written += r.written;
    }
    queue = queue.slice(batch.length);
  }
  summary.outcome = "done";
  return summary;
}
