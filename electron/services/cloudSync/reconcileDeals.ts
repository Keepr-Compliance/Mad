/**
 * Keepr Cloud daily comparison of deals and people (plan §8.5): what this install has online against this database's
 * records. Also the online listing it reads with, which "Delete them" and "Delete for good" use too.
 */
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as store from "../db/cloudSyncDbService";
import type { CloudSyncRunner } from "./runner";
import type { SessionUser } from "./session";

/**
 * Kinds the daily reconcile lists and compares. Checklists and items are not here (BACKLOG-4263 PR-4a):
 * they are sent as todo changes, and the reconcile never re-sends them (plan W3).
 */
export const ONLINE_KINDS = ["deal", "party"] as const;
export type OnlineKind = (typeof ONLINE_KINDS)[number];
export interface OnlineRow {
  cloudId: string;
  cloudDealId: string | null;
  contentHash: string | null;
  removed: boolean;
}
export interface ReconcileSummary {
  /** Online deals of this install with no local record of uploading them (shown, never auto-deleted). */
  orphanDeals: number;
  /**
   * BACKLOG-4263 PR-6: of those, the ones the owner restored online (Settings "Online only"): their latest deal
   * history row is `restored` by `cloud_user`. Not in orphanDeals; never deleted by "Delete them".
   */
  restoredOnlineOnly?: number;
  /** PR-6: their online ids (at most RESTORED_CHECK_CAP), so "Delete them" spends no check on them again. */
  restoredOnlineIds?: string[];
  deletesDeferred: number;
  marked: number;
}
export const RECONCILE_INTERVAL_MS = 24 * 60 * 60 * 1000;
/** BACKLOG-4263 PR-6: at most this many deal history reads per "restored online" check. */
export const RESTORED_CHECK_CAP = 20;
export const RECONCILE_RETRY_MS = 15 * 60 * 1000;
export const RECONCILE_PAGE_SIZE = 1000;
export const RECONCILE_MAX_PAGES = 1000;
export const RECONCILE_MIN_DELETE_CAP = 10;
export const RECONCILE_DELETE_SHARE = 0.1;

export function reconcileDue(this: CloudSyncRunner, db: SqlDb, userId: string): boolean {
  if (this.now().getTime() < this.reconcileRetryAfter) return false;
  const last = store.lastReconcile(db, this.deps.projectRef, userId).at;
  if (!last) return true;
  const t = Date.parse(last);
  return !Number.isFinite(t) || this.now().getTime() - t >= RECONCILE_INTERVAL_MS;
}

/** Every online row of one kind for this install, through cloud_list_install_rows; null on any failure. */
export async function listOnline(this: CloudSyncRunner, pinned: SessionUser, installId: string, kind: OnlineKind): Promise<Map<string, OnlineRow> | null> {
  const out = new Map<string, OnlineRow>();
  let after: string | null = null;
  for (let page = 0; page < RECONCILE_MAX_PAGES; page++) {
    this.guard(pinned);
    const res = await this.deps.client.listInstallRows(pinned.userId, installId, kind, after, RECONCILE_PAGE_SIZE);
    this.stopOn(res);
    if (res.kind !== "ok") {
      this.log.warn("[CloudSync] Reconcile read failed", { code: res.code, kind });
      return null;
    }
    // BACKLOG-4263 PR-4c: an ok answer without its rows is not "nothing online" (Delete for good would erase the
    // local copy on it; the reconcile would read every deal as gone online).
    if (!Array.isArray(res.body.rows)) {
      this.log.warn("[CloudSync] Reconcile read failed", { code: "no_rows", kind });
      return null;
    }
    for (const r of res.body.rows as Array<Record<string, unknown>>) {
      if (!r || typeof r !== "object" || typeof r.cloud_id !== "string" || typeof r.local_id !== "string") continue;
      // A moved child has a removed row on the old deal and a live one on the new: keep the live one.
      if (r.removed === true && out.get(r.local_id)?.removed === false) continue;
      out.set(r.local_id, {
        cloudId: r.cloud_id,
        cloudDealId: typeof r.cloud_deal_id === "string" ? r.cloud_deal_id : null,
        contentHash: typeof r.content_hash === "string" ? r.content_hash : null,
        removed: r.removed === true,
      });
    }
    after = typeof res.body.next_after === "string" ? res.body.next_after : null;
    if (!after) return out;
  }
  this.log.warn("[CloudSync] Reconcile read stopped at the page limit", { kind });
  return null;
}

/**
 * BACKLOG-4263 PR-6: which of these online deals the owner restored online. Read through `cloud_todo_history`
 * (`entity = 'deal'`, limit 1): restored when the latest row has `outcome = 'restored'` and `actor_kind =
 * 'cloud_user'` (`_cloud_todo_unremove_deal`, migration 20261118110000 :507, as cloud_todo_restore's actor). At most
 * RESTORED_CHECK_CAP calls; the rest, and any id whose read fails, are `unchecked` (callers never delete those).
 */
export async function restoredOnlineByOwner(this: CloudSyncRunner, pinned: SessionUser, cloudIds: string[]): Promise<{ restored: Set<string>; unchecked: Set<string> }> {
  const restored = new Set<string>();
  const unchecked = new Set<string>();
  for (const [i, id] of cloudIds.entries()) {
    if (i >= RESTORED_CHECK_CAP) {
      unchecked.add(id);
      continue;
    }
    this.guard(pinned);
    const res = await this.deps.client.todoHistory(pinned.userId, "deal", id, 1);
    if (res.kind !== "ok" || !Array.isArray(res.body.rows)) {
      unchecked.add(id);
      continue;
    }
    const top = (res.body.rows as Array<Record<string, unknown>>)[0];
    if (top && top.outcome === "restored" && top.actor_kind === "cloud_user") restored.add(id);
  }
  return { restored, unchecked };
}

/**
 * Compares this install's online rows with this database's records and the
 * local rows, then, in ONE local transaction: forgets recorded hashes that no
 * longer match what is online (marking alone would be cleared by the
 * unchanged-hash shortcut), marks the deals to revisit, un-parks parked marks
 * and records the run. It makes no server write itself: the pass that follows
 * sends, deletes and tombstones through its usual paths. An online deal with
 * no local record is never deleted here; it is counted for Settings.
 */
export async function reconcile(this: CloudSyncRunner, db: SqlDb, pinned: SessionUser, installId: string): Promise<ReconcileSummary | null> {
  const online: Partial<Record<OnlineKind, Map<string, OnlineRow>>> = {};
  for (const kind of ONLINE_KINDS) {
    const rows = await this.listOnline(pinned, installId, kind);
    if (!rows) {
      this.reconcileRetryAfter = this.now().getTime() + RECONCILE_RETRY_MS;
      return null;
    }
    online[kind] = rows;
  }
  const { projectRef } = this.deps;
  const eligible = store.readEligibleDealIds(db, pinned.userId);
  const states = store.readUserState(db, projectRef, pinned.userId);
  const onlineDeals = online.deal as Map<string, OnlineRow>;
  const nullHashes: Array<{ entity: string; localId: string }> = [];
  const mark = new Set<string>();
  const deleteCandidates: string[] = [];
  const recordedDealCloudIds = new Set<string>();
  const dealsWithState = new Set<string>();
  const todoResetDeals: string[] = [];

  for (const st of states) {
    if (st.entity !== "deal") continue;
    dealsWithState.add(st.local_id);
    if (st.cloud_id) recordedDealCloudIds.add(st.cloud_id);
    const on = onlineDeals.get(st.local_id);
    if (eligible.has(st.local_id)) {
      if (on && on.cloudId === st.cloud_id && on.removed) {
        // BACKLOG-4263 PR-4b: removed online but eligible here: uploaded again, which un-removes it under the
        // same id with its todos (restore by becoming eligible again, plan §2.6).
        nullHashes.push({ entity: "deal", localId: st.local_id });
        mark.add(st.local_id);
      } else if (!on || on.cloudId !== st.cloud_id) {
        // Gone online: forget the deal and every child record of it, then send it all again.
        todoResetDeals.push(st.local_id);
        nullHashes.push({ entity: "deal", localId: st.local_id });
        for (const c of states) if (c.entity !== "deal" && c.transaction_id === st.local_id) nullHashes.push({ entity: c.entity, localId: c.local_id });
        mark.add(st.local_id);
      } else if (on.contentHash !== st.content_hash) {
        nullHashes.push({ entity: "deal", localId: st.local_id });
        mark.add(st.local_id);
      }
    } else if (on && on.cloudId === st.cloud_id) {
      deleteCandidates.push(st.local_id);
    } else {
      // Gone locally and online: the pass forgets the record (delete answers not_found).
      mark.add(st.local_id);
    }
  }
  for (const id of eligible) if (!dealsWithState.has(id)) mark.add(id);

  for (const st of states) {
    if (st.entity === "deal" || st.removed !== 0 || !st.cloud_id) continue;
    if (!(ONLINE_KINDS as readonly string[]).includes(st.entity)) continue;
    const on = (online[st.entity as OnlineKind] as Map<string, OnlineRow> | undefined)?.get(st.local_id);
    if (!on || on.cloudId !== st.cloud_id || on.removed || on.contentHash !== st.content_hash) {
      nullHashes.push({ entity: st.entity, localId: st.local_id });
      if (eligible.has(st.transaction_id)) mark.add(st.transaction_id);
    }
  }
  for (const id of store.readDealsWithUnsentChildren(db, projectRef, pinned.userId)) mark.add(id);

  // Deletes only for rows this database recorded uploading, with the plan's guards and cap.
  const facts = this.deps.launchFacts?.() ?? { installCreatedThisLaunch: false, restoredThisLaunch: false };
  const deleteAllowed =
    !facts.installCreatedThisLaunch && !facts.restoredThisLaunch && (eligible.size > 0 || onlineDeals.size === 0);
  const cap = Math.max(RECONCILE_MIN_DELETE_CAP, Math.ceil(onlineDeals.size * RECONCILE_DELETE_SHARE));
  const toDelete = deleteAllowed ? deleteCandidates.slice(0, cap) : [];
  for (const id of toDelete) mark.add(id);
  if (deleteCandidates.length > toDelete.length) {
    this.log.warn("[CloudSync] Reconcile deletes deferred", { deferred: deleteCandidates.length - toDelete.length });
  }

  let orphanDeals = 0;
  const orphanCloudIds: string[] = [];
  // An online deal of this install with no local record:
  // - its deal is on this computer and eligible (a first upload that crashed before the local
  //   record): ADOPT it. The server keys a deal by (owner, install, local id), so the next
  //   upsert returns this same cloud id.
  // - otherwise: counted for Settings, never deleted here.
  const adopt: Array<{ localId: string; cloudId: string }> = [];
  for (const [localId, on] of onlineDeals) {
    // BACKLOG-4263 PR-4b: a deal removed online (kept 30 days, restorable) is neither adopted nor counted as
    // "saved online but not on this computer".
    if (on.removed) continue;
    if (recordedDealCloudIds.has(on.cloudId)) continue;
    if (eligible.has(localId)) {
      if (!dealsWithState.has(localId)) {
        adopt.push({ localId, cloudId: on.cloudId });
        mark.add(localId);
      }
      continue;
    }
    orphanCloudIds.push(on.cloudId);
  }
  // BACKLOG-4263 PR-6: deals the owner restored online are counted on their own line, not as orphans.
  const { restored } = await this.restoredOnlineByOwner(pinned, orphanCloudIds);
  orphanDeals = orphanCloudIds.length - restored.size;

  const summary: ReconcileSummary = {
    orphanDeals,
    restoredOnlineOnly: restored.size,
    restoredOnlineIds: [...restored],
    deletesDeferred: deleteCandidates.length - toDelete.length,
    marked: mark.size,
  };
  store.applyReconcile(
    db,
    projectRef,
    pinned.userId,
    { nullHashes, markDeals: [...mark], adoptDeals: adopt, summaryJson: JSON.stringify(summary), todoResetDeals },
    this.now(),
  );
  return summary;
}
