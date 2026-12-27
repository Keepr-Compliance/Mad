/**
 * Keepr Cloud daily comparison of emails and texts (BACKLOG-4263 P5): this install's online rows against this
 * database's records, with its own due marker.
 */
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as store from "../db/cloudSyncDbService";
import * as messagesDb from "../db/cloudSyncMessagesDb";
import { RECONCILE_MAX_PAGES, RECONCILE_PAGE_SIZE } from "./reconcileDeals";
import type { CloudSyncRunner } from "./runner";
import type { SessionUser } from "./session";

/**
 * BACKLOG-4263 P5 (plan §2 "Message reconcile", delta MF-1/MF-2, DM-1): compares this install's online email and
 * text rows with this database's records, when its own marker says it is due. One local transaction, after a
 * compare-and-set on the marker and the enabled flag:
 * - an online row with no record, of an eligible local deal: adopted (a record with no hash; never overwrites) and
 *   its deal marked, so the planner re-sends it if selected and tombstones it if not;
 * - a live record whose online row is missing, removed or different: its hash forgotten and its deal marked, or,
 *   for a deal that is not eligible here, recorded removed;
 * - the marker written ok. A failed read records a failure instead (back-off), and nothing else.
 * It makes no server write itself. Rows of other installs are never listed (cloud_list_install_rows filters by
 * install).
 */
export async function reconcileMessages(this: CloudSyncRunner, db: SqlDb, pinned: SessionUser, installId: string): Promise<boolean> {
  const { projectRef } = this.deps;
  const before = messagesDb.readReconcileMarker(db, projectRef, pinned.userId);
  if (!messagesDb.messageReconcileDue(before, this.now())) return false;
  // Deals still to be uploaded (never failed yet) have no online id: their rows could not be mapped. Wait (still due),
  // at most RECONCILE_HOLD_MAX_MS from the first wait; the call after the deal loop, or a later pass, runs it.
  if (messagesDb.dealsAwaitingRecord(db, projectRef, pinned.userId) > 0) {
    const since = messagesDb.reconcileWaitingSince(db, projectRef, pinned.userId);
    if (since === null) {
      messagesDb.recordReconcileWaiting(db, projectRef, pinned.userId, this.now());
      return false;
    }
    if (this.now().getTime() - since < messagesDb.RECONCILE_HOLD_MAX_MS) return false;
  }
  type Online = { cloudId: string; cloudDealId: string; hash: string | null; removed: boolean };
  const online = new Map<string, Online>();
  const dealByCloud = new Map<string, string>();
  for (const st of store.readUserState(db, projectRef, pinned.userId)) {
    if (st.entity === "deal" && st.cloud_id) dealByCloud.set(st.cloud_id, st.local_id);
  }
  let after: string | null = null;
  let complete = false;
  for (let page = 0; page < RECONCILE_MAX_PAGES; page++) {
    this.guard(pinned);
    const res = await this.deps.client.listInstallRows(pinned.userId, installId, "message", after, RECONCILE_PAGE_SIZE);
    this.stopOn(res);
    if (res.kind !== "ok" || !Array.isArray(res.body.rows)) break;
    for (const r of res.body.rows as Array<Record<string, unknown>>) {
      if (!r || typeof r !== "object" || typeof r.cloud_id !== "string" || typeof r.local_id !== "string") continue;
      if (typeof r.cloud_deal_id !== "string" || (r.channel_kind !== "email" && r.channel_kind !== "text")) continue;
      const tx = dealByCloud.get(r.cloud_deal_id);
      if (!tx) continue;
      const key = messagesDb.recordKey(tx, r.channel_kind, r.local_id);
      const removed = r.removed === true;
      if (removed && online.get(key)?.removed === false) continue;
      online.set(key, { cloudId: r.cloud_id, cloudDealId: r.cloud_deal_id, hash: typeof r.content_hash === "string" ? r.content_hash : null, removed });
    }
    after = typeof res.body.next_after === "string" ? res.body.next_after : null;
    if (!after) {
      complete = true;
      break;
    }
  }
  if (!complete) {
    this.log.warn("[CloudSync] Message reconcile read failed", {});
    messagesDb.recordMessageReconcileFailure(db, projectRef, pinned.userId, before, this.now());
    return false;
  }
  const eligible = store.readEligibleDealIds(db, pinned.userId);
  const records = new Map(messagesDb.messageStatesOfUser(db, projectRef, pinned.userId).map((r) => [r.local_id, r]));
  const w: messagesDb.MessageReconcileWrites = { adopt: [], nullHashes: [], gone: [], markDeals: [] };
  const mark = new Set<string>();
  for (const [key, on] of online) {
    const tx = messagesDb.parseRecordKey(key)?.transactionId;
    if (!tx || !eligible.has(tx)) continue;
    const rec = records.get(key);
    if (!rec) {
      // Adopted whether removed or not: a removed deal's rows come back live when the deal is uploaded again.
      w.adopt.push({ key, transactionId: tx, cloudId: on.cloudId, cloudDealId: on.cloudDealId });
      mark.add(tx);
    } else if (
      (rec.removed === 0 && (rec.cloud_id !== on.cloudId || on.removed || rec.content_hash !== on.hash)) ||
      (rec.removed !== 0 && !on.removed)
    ) {
      // Revisited: re-sent if selected, tombstoned if not (a record recorded removed but live online included).
      w.nullHashes.push(key);
      mark.add(tx);
    }
  }
  for (const [key, rec] of records) {
    if (rec.removed !== 0 || !rec.cloud_id || online.has(key)) continue;
    if (eligible.has(rec.transaction_id)) {
      w.nullHashes.push(key);
      mark.add(rec.transaction_id);
    } else {
      w.gone.push(key);
    }
  }
  w.markDeals = [...mark];
  return messagesDb.applyMessageReconcile(db, projectRef, pinned.userId, before, w, this.now());
}
