/**
 * Reads the deal feed: cloud_deal_pull (BACKLOG-4294, wire contract part 3 section 7). One page is one local
 * transaction with its place in the feed (applyDealPage), so a crash repeats at most one page, and a repeated page
 * writes nothing twice.
 *
 * The last page is the one whose next_after has reached the head: a page can be short because of its size.
 */
import {
  applyDealPage,
  dealsBehind,
  getDealCursor,
  oweFullPull,
  restartDealsAfterReplacement,
} from "../../db/cloudSyncDealDbService";
import { stepOutcome, type DealStepDeps, type DealStepOutcome } from "./sender";

export const DEAL_PAGE_SIZE = 500;
/** Pages per pass; a longer pull goes on in the next pass. */
export const DEAL_MAX_PAGES = 100;
/** Starts from 0 within one pass. */
export const DEAL_MAX_RESTARTS = 2;

export interface DealPullSummary {
  outcome: DealStepOutcome;
  pages: number;
  restarts: number;
  fullPullDone: boolean;
  /** Edits the pages queued (applyDealPage). */
  queued: number;
  /** Parts written to deals on this computer. */
  written: number;
  code?: string;
}

const int = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) ? v : null);

/** `sayNotReady`: tells the server that this computer starts again, before anything else is sent. */
export async function pullDeals(deps: DealStepDeps & { sayNotReady: () => Promise<void>; pageSize?: number }): Promise<DealPullSummary> {
  const { db, projectRef, userId } = deps;
  const summary: DealPullSummary = { outcome: "idle", pages: 0, restarts: 0, fullPullDone: false, queued: 0, written: 0 };
  const end = (outcome: DealStepOutcome, code?: string): DealPullSummary => ({ ...summary, outcome, ...(code ? { code } : {}) });
  for (let page = 0; page < DEAL_MAX_PAGES; page++) {
    const at = getDealCursor(db, projectRef, userId);
    if (!at) return end(summary.pages > 0 ? "partial" : "idle");
    deps.guard();
    const res = await deps.client.dealPull(userId, deps.installId, at.last_seq, deps.pageSize ?? DEAL_PAGE_SIZE, at.last_seq > 0 ? at.horizon : null);
    deps.stopOn(res);
    // the answer can arrive after a turn-off or a sign-out: nothing of it is applied then
    deps.guard();
    const again = res.kind === "ok" ? res.body.resync_required === true : res.kind === "refused" && res.code === "horizon_required";
    if (again) {
      if (++summary.restarts > DEAL_MAX_RESTARTS) return end("failed", "resync_loop");
      oweFullPull(db, projectRef, userId, deps.now());
      continue;
    }
    if (res.kind !== "ok") {
      deps.log.warn("[CloudSync] Changes of deals not fetched (will retry)", { code: res.code });
      return end(stepOutcome(res), res.code);
    }
    const head = int(res.body.head);
    const nextAfter = int(res.body.next_after);
    const horizon = int(res.body.horizon);
    if (head === null || nextAfter === null || horizon === null || !Array.isArray(res.body.rows)) return end("failed", "bad_page");
    const installMax = int(res.body.install_max_edit_seq);
    if (at.full_pull_kind !== "restore" && dealsBehind(db, projectRef, installMax)) {
      if (++summary.restarts > DEAL_MAX_RESTARTS) return end("failed", "resync_loop");
      deps.log.warn("[CloudSync] This database is older than what it saved online; the online values are read again", {});
      restartDealsAfterReplacement(db, projectRef, userId, deps.now());
      await deps.sayNotReady();
      continue;
    }
    // a page that neither ends the feed nor moves on would be asked for for ever
    if (nextAfter < head && nextAfter <= at.last_seq) return end("failed", "bad_page");
    const r = applyDealPage(
      db,
      { projectRef, userId, audit: deps.audit, now: deps.now() },
      { rows: (res.body.rows as unknown[]).filter((x): x is Record<string, unknown> => !!x && typeof x === "object" && !Array.isArray(x)), head, next_after: nextAfter, horizon, install_max_edit_seq: installMax },
    );
    summary.pages++;
    summary.queued += r.queued;
    summary.written += r.written;
    if (r.fullPullDone) summary.fullPullDone = true;
    if (r.complete) return end("done");
  }
  return end("partial");
}
