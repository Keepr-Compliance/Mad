/**
 * Reads the deal feed: cloud_deal_pull (BACKLOG-4294, wire contract part 3 section 7). One page is one local
 * transaction with its place in the feed (takeDealPage), so a crash repeats at most one page, and a repeated page
 * writes nothing twice.
 *
 * The last page is the one whose next_after has reached the head: a page can be short because of its size.
 */
import { getDealCursor, takeDealPage, type DealPage } from "../../db/cloudSyncDealDbService";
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
  /** Edits the pages queued. */
  queued: number;
  /** Parts written to deals on this computer. */
  written: number;
  code?: string;
}

const int = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) ? v : null);

function readPage(body: Record<string, unknown>): DealPage | null {
  const head = int(body.head);
  const nextAfter = int(body.next_after);
  const horizon = int(body.horizon);
  if (head === null || nextAfter === null || horizon === null || !Array.isArray(body.rows)) return null;
  const rows = (body.rows as unknown[]).filter((x): x is Record<string, unknown> => !!x && typeof x === "object" && !Array.isArray(x));
  return { rows, head, next_after: nextAfter, horizon, install_max_edit_seq: int(body.install_max_edit_seq) };
}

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
    const resync = res.kind === "ok" ? res.body.resync_required === true : res.kind === "refused" && res.code === "horizon_required";
    let answer: DealPage | null = null;
    if (!resync) {
      if (res.kind !== "ok") {
        deps.log.warn("[CloudSync] Changes of deals not fetched (will retry)", { code: res.code });
        return end(stepOutcome(res), res.code);
      }
      answer = readPage(res.body);
      // a page that neither ends the feed nor moves on would be asked for for ever
      if (!answer || (answer.next_after < answer.head && answer.next_after <= at.last_seq)) return end("failed", "bad_page");
    }
    const r = takeDealPage(db, { projectRef, userId, audit: deps.audit, now: deps.now() }, answer);
    if (r.again) {
      if (r.again === "older") {
        deps.log.warn("[CloudSync] This database is older than what it saved online; the online values are read again", {});
        await deps.sayNotReady();
      }
      if (++summary.restarts > DEAL_MAX_RESTARTS) return end("failed", "resync_loop");
      continue;
    }
    summary.pages++;
    summary.queued += r.queued;
    summary.written += r.written;
    if (r.fullPullDone) summary.fullPullDone = true;
    if (r.complete) return end("done");
  }
  return end("partial");
}
