/**
 * Keepr Cloud upload of one deal's people (its emails and texts go in between: uploadMessages.ts).
 */
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as store from "../db/cloudSyncDbService";
import {
  batches,
  CHILD_KINDS,
  MAX_TOMBSTONES_PER_CALL,
  planChildren,
  projectChildren,
  type ChildPlan,
  type ChildTombstone,
  type MessagePlan,
} from "./children";
import { SAVED_ROW_STATUSES, shortId, TOMBSTONE_DONE_STATUSES } from "./passCommon";
import { HASH_VERSION, type ChildKind, type ProjectedChild } from "./projection";
import type { CloudSyncRunner, DealResult } from "./runner";
import type { SessionUser } from "./session";

export function planDealChildren(this: CloudSyncRunner, db: SqlDb, userId: string, transactionId: string): ChildPlan {
  const { projectRef } = this.deps;
  const projectedChildren = projectChildren(store.readDealChildren(db, transactionId));
  return planChildren(
    transactionId,
    projectedChildren,
    store.getChildStatesOfDeal(db, projectRef, userId, transactionId),
    (kind, localId) => store.getChildState(db, projectRef, userId, kind, localId),
  );
}

/**
 * Sends one deal's people: tombstones of rows that moved away, then people,
 * then tombstones of people gone locally. (Checklists and items are todo
 * changes since BACKLOG-4263 PR-4a: todos/sender.ts.) Each response's accepted rows are
 * recorded in one transaction. Any rejected, missing or unknown row leaves the
 * deal not saved (parked) and no mark call is made (R3).
 */
export async function syncChildren(
  this: CloudSyncRunner,
  db: SqlDb,
  pinned: SessionUser,
  installId: string,
  row: store.DirtyRow,
  cloudDealId: string,
  plan: ChildPlan,
  msgPlan: MessagePlan,
): Promise<{ kind: "ok" } | { kind: "not_found" } | { kind: "kept" } | { kind: "failed"; result: DealResult }> {
  const { projectRef } = this.deps;
  let allAccepted = true;

  const tombstone = async (list: ChildTombstone[]): Promise<"ok" | DealResult> => {
    for (const kind of [...new Set(list.map((t) => t.kind))]) {
      const ofKind = list.filter((t) => t.kind === kind);
      for (let i = 0; i < ofKind.length; i += MAX_TOMBSTONES_PER_CALL) {
        const chunk = ofKind.slice(i, i + MAX_TOMBSTONES_PER_CALL);
        this.guard(pinned);
        const res = await this.deps.client.tombstone(pinned.userId, installId, kind, chunk.map((t) => t.cloudId));
        this.stopOn(res);
        if (res.kind !== "ok") return this.recordFailure(db, row, res);
        const byCloud = new Map<string, Record<string, unknown>>();
        for (const r of Array.isArray(res.body.results) ? (res.body.results as Array<Record<string, unknown>>) : []) {
          if (r && typeof r === "object" && typeof r.cloud_id === "string") byCloud.set(r.cloud_id, r);
        }
        const gone: string[] = [];
        for (const t of chunk) {
          const st = byCloud.get(t.cloudId)?.status;
          if (typeof st === "string" && (TOMBSTONE_DONE_STATUSES as readonly string[]).includes(st)) gone.push(t.localId);
          else allAccepted = false;
        }
        if (gone.length > 0) {
          this.recordRemoved(db, projectRef, pinned.userId, kind, gone, this.now());
          this.sentThisPass++;
        }
      }
    }
    return "ok";
  };

  const upsert = async (kind: ChildKind, rows: ProjectedChild[]): Promise<"ok" | "not_found" | DealResult> => {
    for (const batch of batches(rows)) {
      this.guard(pinned);
      const res = await this.deps.client.upsertChildren(kind, pinned.userId, installId, cloudDealId, batch.map((b) => b.payload));
      this.stopOn(res);
      if (res.kind === "refused" && res.code === "not_found") return "not_found";
      if (res.kind !== "ok") return this.recordFailure(db, row, res);
      const byLocal = new Map<string, Record<string, unknown>>();
      for (const r of Array.isArray(res.body.results) ? (res.body.results as Array<Record<string, unknown>>) : []) {
        if (r && typeof r === "object" && typeof r.local_id === "string") byLocal.set(r.local_id, r);
      }
      const accepted: store.AcceptedChild[] = [];
      for (const sent of batch) {
        const r = byLocal.get(sent.localId);
        const status = typeof r?.status === "string" ? r.status : "";
        if (
          r &&
          (SAVED_ROW_STATUSES as readonly string[]).includes(status) &&
          r.content_hash === sent.hash &&
          typeof r.cloud_id === "string"
        ) {
          accepted.push({ localId: sent.localId, cloudId: r.cloud_id, hash: sent.hash, version: typeof r.version === "number" ? r.version : null });
        } else {
          allAccepted = false;
          this.log.warn("[CloudSync] Row not saved", { kind, code: status || "missing", deal: shortId(row.transaction_id) });
        }
      }
      if (accepted.length > 0) {
        this.recordSaved(db, projectRef, pinned.userId, kind, row.transaction_id, cloudDealId, accepted, HASH_VERSION, this.now());
        this.sentThisPass++;
      }
    }
    return "ok";
  };

  const moved = await tombstone(plan.moved);
  if (moved !== "ok") return { kind: "failed", result: moved };
  for (const kind of CHILD_KINDS) {
    const r = await upsert(kind, plan.send[kind]);
    if (r === "not_found") return { kind: "not_found" };
    if (r !== "ok") return { kind: "failed", result: r };
  }
  // The emails and texts (uploadMessages.ts), after the people's rows and before the tombstones of people gone.
  const messages = await this.syncMessages(db, pinned, installId, row, cloudDealId, msgPlan);
  if (messages.kind !== "ok") return messages;
  if (!messages.allAccepted) allAccepted = false;

  const order: ChildKind[] = ["party"];
  const removed = await tombstone(order.flatMap((k) => plan.tombstone.filter((t) => t.kind === k)));
  if (removed !== "ok") return { kind: "failed", result: removed };

  if (!allAccepted) {
    this.park(db, row, "row_not_saved");
    return { kind: "failed", result: "failed" };
  }
  if (messages.unsent) return { kind: "kept" };
  return { kind: "ok" };
}
