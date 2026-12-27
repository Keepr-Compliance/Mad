/**
 * One marked deal of a pass: its header, then its children, then the mark (BACKLOG-4294: moved out of runner.ts).
 * Functions that take the runner as `this`, as in passSteps.ts.
 */
import { hasChildWork, hasMessageWork } from "./children";
import { SAVED_ROW_STATUSES, shortId } from "./passCommon";
import { HASH_VERSION, projectDeal, type DealRow } from "./projection";
import type { CloudSyncRunner, DealResult } from "./runner";
import type { SessionUser } from "./session";
import * as messagesDb from "../db/cloudSyncMessagesDb";
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as store from "../db/cloudSyncDbService";
import { resetDealIfOtherCloudDeal } from "../db/cloudSyncDealDbService";
import * as todoStore from "../db/cloudSyncTodoDbService";

export async function processDeal(this: CloudSyncRunner, db: SqlDb, pinned: SessionUser, installId: string, row: store.DirtyRow): Promise<DealResult> {
  const { projectRef } = this.deps;
  const deal = store.readDealRow(db, row.transaction_id);
  const state = store.getDealState(db, projectRef, pinned.userId, row.transaction_id);

  const eligible =
    deal !== null &&
    deal.user_id === pinned.userId &&
    (deal.status === null || deal.status !== "rejected") &&
    (deal.detection_status === null || (deal.detection_status !== "pending" && deal.detection_status !== "rejected"));

  if (deal !== null && deal.user_id !== pinned.userId) {
    // Another user's deal on this database: left for that user's pass.
    return "kept";
  }

  if (!eligible) {
    // Gone locally or no longer eligible: delete the online copy if this database uploaded it.
    if (state?.cloud_id) {
      this.guard(pinned);
      const res = await this.deps.client.deleteDeal(pinned.userId, state.cloud_id);
      this.stopOn(res);
      const gone = res.kind === "ok" || (res.kind === "refused" && res.code === "not_found");
      if (!gone) return this.recordFailure(db, row, res);
      this.forgetDeleted(db, projectRef, pinned.userId, row.transaction_id, row.generation, this.now());
      if (res.kind === "ok") this.sentThisPass++;
      return "done";
    }
    if (deal === null && store.anyDealStateForOtherOwner(db, projectRef, pinned.userId, row.transaction_id)) return "kept";
    this.clearMark(db, row);
    return "done";
  }

  const projected = projectDeal(deal as unknown as DealRow, installId);
  let cloudId = state?.cloud_id ?? null;
  let cloudVersion = state?.cloud_version ?? null;
  const unchanged =
    state !== null &&
    cloudId !== null &&
    state.removed === 0 &&
    state.content_hash === projected.hash &&
    state.hash_version === HASH_VERSION;
  const plan = this.planDealChildren(db, pinned.userId, row.transaction_id);
  let msgPlan = this.planDealMessages(db, pinned.userId, row.transaction_id);

  // The shortcut: nothing to send for the header or any child, and the server confirmed it all.
  if (state?.last_status === "synced" && unchanged && !hasChildWork(plan) && !hasMessageWork(msgPlan)) {
    this.clearMark(db, row);
    return "done";
  }

  if (!unchanged) {
    const saved = await this.upsertHeader(db, pinned, row, projected);
    if (saved.kind !== "saved") return saved.result;
    cloudId = saved.cloudId;
    cloudVersion = saved.version;
  }

  // R3: the mark call is last, after the header and every child call of this pass was accepted.
  let currentPlan = plan;
  for (let attempt = 0; attempt < 2; attempt++) {
    const children = await this.syncChildren(db, pinned, installId, row, cloudId as string, currentPlan, msgPlan);
    let notFound = children.kind === "not_found";
    if (children.kind === "failed") return children.result;
    // BACKLOG-4263 P5: emails or texts left unsent (budget used up, or feature_off): the mark stays, not parked.
    if (children.kind === "kept") return "kept";
    if (!notFound) {
      this.guard(pinned);
      const res = await this.deps.client.markDealSynced(pinned.userId, installId, cloudId as string);
      this.stopOn(res);
      if (res.kind === "ok") {
        this.sentThisPass++;
        this.recordSynced(
          db,
          projectRef,
          pinned.userId,
          row.transaction_id,
          row.generation,
          { cloudId: cloudId as string, hash: projected.hash, hashVersion: HASH_VERSION, cloudVersion },
          this.now(),
        );
        return "done";
      }
      notFound = res.kind === "refused" && res.code === "not_found";
      if (!notFound) return this.recordFailure(db, row, res);
    }
    if (attempt > 0) break;
    // R3b: deleted online by another computer: forget this deal's records, save the header and children again.
    this.forgetDeal(db, pinned.userId, row.transaction_id);
    const again = await this.upsertHeader(db, pinned, row, projected);
    if (again.kind !== "saved") return again.result;
    cloudId = again.cloudId;
    cloudVersion = again.version;
    currentPlan = this.planDealChildren(db, pinned.userId, row.transaction_id);
    msgPlan = this.planDealMessages(db, pinned.userId, row.transaction_id);
  }
  this.park(db, row, "not_found");
  return "failed";
}

export async function upsertHeader(
  this: CloudSyncRunner,
  db: SqlDb,
  pinned: SessionUser,
  row: store.DirtyRow,
  projected: ReturnType<typeof projectDeal>,
): Promise<{ kind: "saved"; cloudId: string; version: number | null } | { kind: "not_saved"; result: DealResult }> {
  this.guard(pinned);
  const res = await this.deps.client.upsertDeal(pinned.userId, projected.payload);
  this.stopOn(res);
  if (res.kind !== "ok") return { kind: "not_saved", result: this.recordFailure(db, row, res) };
  const results = Array.isArray(res.body.results) ? (res.body.results as unknown[]) : [];
  const r = (results[0] && typeof results[0] === "object" ? results[0] : {}) as Record<string, unknown>;
  const status = typeof r.status === "string" ? r.status : "";
  const saved =
    (SAVED_ROW_STATUSES as readonly string[]).includes(status) &&
    r.content_hash === projected.hash &&
    typeof r.cloud_id === "string" &&
    r.local_id === projected.localId;
  if (!saved) {
    // Rejected, conflict, an unknown status or a mismatched hash: not saved (R2, tolerance).
    store.recordNonRetryableFailure(db, row, status ? `status_${status}`.slice(0, 64) : "status_missing");
    this.log.warn("[CloudSync] Deal not saved", { code: status || "status_missing", deal: shortId(row.transaction_id) });
    return { kind: "not_saved", result: "failed" };
  }
  const cloudId = r.cloud_id as string;
  const version = typeof r.version === "number" ? r.version : null;
  db.transaction(() => {
    store.writeDealState(
      db,
      this.deps.projectRef,
      pinned.userId,
      row.transaction_id,
      { cloudId, hash: projected.hash, hashVersion: HASH_VERSION, cloudVersion: version, status: "saved" },
      this.now(),
    );
    // BACKLOG-4263 PR-4c: a todo record that names another online copy of this deal (a deal restored here from
    // its archive after its online copy was purged, or after a machine rebind) is forgotten, and the deal's
    // todos are queued again against the new copy.
    todoStore.resetTodoDealIfOtherCloudDeal(db, this.deps.projectRef, pinned.userId, row.transaction_id, cloudId, this.now());
    resetDealIfOtherCloudDeal(db, this.deps.projectRef, pinned.userId, row.transaction_id, cloudId);
    // BACKLOG-4263 P5 (plan DM-1): the server un-removed this deal online (migration 20261123100000 DEAL:unremove,
    // `restored`). Its email and text rows online come back with it: the email and text reconcile is due now.
    if (r.restored === true) messagesDb.deleteReconcileMarker(db, this.deps.projectRef, pinned.userId);
  })();
  return { kind: "saved", cloudId, version };
}
