/**
 * Keepr Cloud upload of one deal's emails and texts (BACKLOG-4263 P5), within the pass's budget.
 */
import type { SqlDb } from "../db/cloudSyncSqlDb";
import type * as store from "../db/cloudSyncDbService";
import * as messagesDb from "../db/cloudSyncMessagesDb";
import { batches, MAX_TOMBSTONES_PER_CALL, planMessages, type MessagePlan } from "./children";
import { MESSAGE_HASH_VERSION, projectMessage } from "./messageProjection";
import { SAVED_ROW_STATUSES, shortId, TOMBSTONE_DONE_STATUSES } from "./passCommon";
import type { CloudSyncRunner, DealResult } from "./runner";
import type { SessionUser } from "./session";

/** BACKLOG-4263 P5 (plan §11.7): at most this many cloud_upsert_messages calls, rows and row-JSON bytes per pass. */
export const MESSAGE_CALLS_PER_PASS = 4;
export const MESSAGE_ROWS_PER_PASS = 2_000;
export const MESSAGE_BYTES_PER_PASS = 32 * 1024 * 1024;

/** BACKLOG-4263 P5: what the emails and texts of this pass have spent so far, and why sending stopped. */
export interface MessagePassState {
  /** The last state answer's switches.messages_upload. */
  uploadOn: boolean;
  /** The server answered feature_off during this pass: no more sends this pass. */
  featureOff: boolean;
  calls: number;
  rows: number;
  bytes: number;
  budgetExhausted: boolean;
}

export const freshMessagePass = (uploadOn: boolean): MessagePassState => ({ uploadOn, featureOff: false, calls: 0, rows: 0, bytes: 0, budgetExhausted: false });

/** BACKLOG-4263 P5: the deal's selected emails and texts against this database's records of them. */
export function planDealMessages(this: CloudSyncRunner, db: SqlDb, userId: string, transactionId: string): MessagePlan {
  const selected = messagesDb.selectDealMessages(db, transactionId).map(projectMessage);
  const records = messagesDb.messageStatesOfDeal(db, this.deps.projectRef, userId, transactionId);
  return planMessages(selected, records, this.msgPass.uploadOn);
}

/**
 * Sends one deal's emails and texts: tombstones, then the selected rows. `allAccepted` false: an answer left a row not
 * saved or not gone. `unsent`: selected rows stay for a later pass (budget used up, or feature_off).
 */
export async function syncMessages(
  this: CloudSyncRunner,
  db: SqlDb,
  pinned: SessionUser,
  installId: string,
  row: store.DirtyRow,
  cloudDealId: string,
  msgPlan: MessagePlan,
): Promise<{ kind: "ok"; allAccepted: boolean; unsent: boolean } | { kind: "not_found" } | { kind: "failed"; result: DealResult }> {
  const { projectRef } = this.deps;
  let allAccepted = true;
  // BACKLOG-4263 P5: emails and texts. Tombstones first (never gated by the switch or the budget), then sends.
  for (let i = 0; i < msgPlan.tombstone.length; i += MAX_TOMBSTONES_PER_CALL) {
    const chunk = msgPlan.tombstone.slice(i, i + MAX_TOMBSTONES_PER_CALL);
    this.guard(pinned);
    const res = await this.deps.client.tombstone(pinned.userId, installId, "message", chunk.map((t) => t.cloudId));
    this.stopOn(res);
    if (res.kind !== "ok") return { kind: "failed", result: this.recordFailure(db, row, res) };
    const byCloud = new Map<string, Record<string, unknown>>();
    for (const r of Array.isArray(res.body.results) ? (res.body.results as Array<Record<string, unknown>>) : []) {
      if (r && typeof r === "object" && typeof r.cloud_id === "string") byCloud.set(r.cloud_id, r);
    }
    const gone: string[] = [];
    for (const t of chunk) {
      const st = byCloud.get(t.cloudId)?.status;
      if (typeof st === "string" && (TOMBSTONE_DONE_STATUSES as readonly string[]).includes(st)) gone.push(t.key);
      else allAccepted = false;
    }
    if (gone.length > 0) {
      this.recordRemoved(db, projectRef, pinned.userId, "message", gone, this.now());
      this.sentThisPass++;
    }
  }
  let unsent = false;
  const mp = this.msgPass;
  for (const batch of batches(msgPlan.send)) {
    if (mp.featureOff) {
      unsent = true;
      break;
    }
    const roomRows = MESSAGE_ROWS_PER_PASS - mp.rows;
    const take = batch.slice(0, Math.max(0, roomRows));
    const bytes = take.reduce((n, m) => n + Buffer.byteLength(JSON.stringify(m.payload), "utf8") + 1, 2);
    if (mp.calls >= MESSAGE_CALLS_PER_PASS || take.length === 0 || (mp.calls > 0 && mp.bytes + bytes > MESSAGE_BYTES_PER_PASS)) {
      mp.budgetExhausted = true;
      unsent = true;
      break;
    }
    mp.calls++;
    mp.rows += take.length;
    mp.bytes += bytes;
    this.guard(pinned);
    const res = await this.deps.client.upsertMessages(pinned.userId, installId, cloudDealId, take.map((m) => m.payload));
    this.stopOn(res);
    if (res.kind === "refused" && res.code === "feature_off") {
      mp.featureOff = true;
      unsent = true;
      break;
    }
    if (res.kind === "refused" && res.code === "not_found") return { kind: "not_found" };
    if (res.kind !== "ok") return { kind: "failed", result: this.recordFailure(db, row, res) };
    const byLocal = new Map<string, Record<string, unknown>>();
    for (const r of Array.isArray(res.body.results) ? (res.body.results as Array<Record<string, unknown>>) : []) {
      if (r && typeof r === "object" && typeof r.local_id === "string") byLocal.set(r.local_id, r);
    }
    const accepted: store.AcceptedChild[] = [];
    for (const sent of take) {
      const r = byLocal.get(sent.localId);
      const status = typeof r?.status === "string" ? r.status : "";
      if (r && (SAVED_ROW_STATUSES as readonly string[]).includes(status) && r.content_hash === sent.hash && typeof r.cloud_id === "string") {
        accepted.push({ localId: sent.key, cloudId: r.cloud_id, hash: sent.hash, version: typeof r.version === "number" ? r.version : null });
      } else {
        allAccepted = false;
        this.log.warn("[CloudSync] Row not saved", { kind: "message", code: status || "missing", deal: shortId(row.transaction_id) });
      }
    }
    if (accepted.length > 0) {
      this.recordSaved(db, projectRef, pinned.userId, "message", row.transaction_id, cloudDealId, accepted, MESSAGE_HASH_VERSION, this.now());
      this.sentThisPass++;
    }
    if (take.length < batch.length) {
      mp.budgetExhausted = true;
      unsent = true;
      break;
    }
  }
  return { kind: "ok", allAccepted, unsent };
}
