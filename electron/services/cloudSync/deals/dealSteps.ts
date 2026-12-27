/**
 * The steps of a pass that carry edits of deals (BACKLOG-4294, wire contract parts 2 and 3). They take the runner as
 * `this`, like the steps of passSteps.ts.
 *
 * Each of them does nothing unless this pass's state answer promised the call (desktop.serverStep, desktop.dealEdits).
 * A call that is refused or missing ends its own step only: outbox and place in the feed stay, and emails, files and
 * todos of the pass go on. Only the runner's stop codes end the pass.
 */
import type { CallResult } from "../cloudClient";
import { MISSING_FUNCTION, STEP_DEAL_EDITS } from "../desktopState";
import type { PassRun } from "../passSteps";
import { PROTOCOL } from "../protocol";
import type { CloudSyncRunner, PassSummary } from "../runner";
import { dealsCaughtUp, getDealAccount, getDealCursor, markAnnounced } from "../../db/cloudSyncDealDbService";
import { pullDeals } from "./puller";
import { sendDealEdits, type DealStepDeps } from "./sender";

export const ANNOUNCE_EVERY_MS = 24 * 60 * 60 * 1000;

/**
 * Says which number, version and platform this computer has. The state answer does not say when it was last heard of,
 * so this computer keeps the time of its last announcement itself.
 */
export function announceComputer(this: CloudSyncRunner, run: PassRun): Promise<PassSummary | undefined> | undefined {
  const { deps } = this;
  const { db, state, pinned, installId, desktop } = run;
  if (!desktop || desktop.serverStep < STEP_DEAL_EDITS || state.reasonClass !== "entitled" || !deps.appInfo) return undefined;
  const last = getDealAccount(db, deps.projectRef, pinned.userId).announced_at;
  const age = last === null ? null : this.now().getTime() - Date.parse(last);
  const recent = age !== null && age >= 0 && age < ANNOUNCE_EVERY_MS;
  if (desktop.install.protocol === PROTOCOL && recent) return undefined;
  const app = deps.appInfo();
  return this.endOnStop(run, async () => {
    this.guard(pinned);
    const res = await deps.client.announceInstall(pinned.userId, installId, app.version, app.platform);
    this.stopOn(res);
    if (res.kind !== "ok") {
      // too many computers, a missing function, no network: the pass goes on without it
      this.log.warn("[CloudSync] This computer was not announced", { code: res.code });
      return undefined;
    }
    markAnnounced(db, deps.projectRef, pinned.userId, this.now());
    return res.body.update_needed === true ? "update_needed" : undefined;
  });
}

function edits(run: PassRun): boolean {
  return run.desktop !== null && run.desktop.serverStep >= STEP_DEAL_EDITS && run.desktop.dealEdits;
}

/** Null when this pass sends and reads no edits of deals. */
function stepDeps(this: CloudSyncRunner, run: PassRun): DealStepDeps | null {
  const { deps } = this;
  const { db, pinned, installId } = run;
  // without the audit no value from online may be written to a deal
  if (!edits(run) || !deps.auditDealEdit || !getDealCursor(db, deps.projectRef, pinned.userId)) return null;
  return {
    db,
    client: deps.client,
    projectRef: deps.projectRef,
    userId: pinned.userId,
    installId,
    now: () => this.now(),
    guard: () => this.guard(pinned),
    stopOn: (res: CallResult) => this.stopOn(res),
    audit: deps.auditDealEdit,
    log: this.log,
  };
}

async function sayReady(this: CloudSyncRunner, run: PassRun, ready: boolean, seq: number): Promise<void> {
  const { pinned, installId } = run;
  this.guard(pinned);
  const res = await this.deps.client.installReady(pinned.userId, installId, ready, seq);
  this.stopOn(res);
  if (res.kind !== "ok") this.log.warn("[CloudSync] Ready mark not sent (will retry)", { code: res.code });
  else if (run.desktop) run.desktop.install.readyDeals = res.body.ready === true;
}

/** An older copy of this database came back: said before anything is uploaded from it. */
export function withdrawReady(this: CloudSyncRunner, run: PassRun): Promise<void> | undefined {
  if (!edits(run) || !run.desktop?.install.readyDeals) return undefined;
  const at = getDealCursor(run.db, this.deps.projectRef, run.pinned.userId);
  return at?.full_pull_owed === 1 && at.full_pull_kind === "restore" ? sayReady.call(this, run, false, 0) : undefined;
}

export function pushDealEdits(this: CloudSyncRunner, run: PassRun): Promise<void> | undefined {
  const deps = stepDeps.call(this, run);
  return deps ? push.call(this, run, deps) : undefined;
}

async function push(this: CloudSyncRunner, run: PassRun, deps: DealStepDeps): Promise<void> {
  run.dealEdits = await sendDealEdits(deps);
  if (run.dealEdits.settled > 0) this.sentThisPass++;
}

/**
 * The feed, what it queued, and the ready mark. The mark is sent in EVERY pass in which its conditions hold and the
 * server says it has none: the server clears it in several cases, so nothing here remembers having sent it.
 */
export function pullDealEdits(this: CloudSyncRunner, run: PassRun): Promise<void> | undefined {
  const deps = stepDeps.call(this, run);
  return deps ? pull.call(this, run, deps) : undefined;
}

async function pull(this: CloudSyncRunner, run: PassRun, deps: DealStepDeps): Promise<void> {
  run.dealPull = await pullDeals({ ...deps, sayNotReady: () => sayReady.call(this, run, false, 0) });
  if (run.dealPull.outcome !== "done") return;
  if (run.dealPull.queued > 0) {
    run.dealEditsAfterPull = await sendDealEdits(deps, true);
    if (run.dealEditsAfterPull.settled > 0) this.sentThisPass++;
  }
  const { ready, seq } = dealsCaughtUp(deps.db, deps.projectRef, deps.userId);
  if (ready && !run.desktop?.install.readyDeals) await sayReady.call(this, run, true, seq);
}

/** For the state read: the one answer that says "this server has no such function". */
export const isMissing = (res: CallResult): boolean => res.kind === "transport" && res.code === MISSING_FUNCTION;
