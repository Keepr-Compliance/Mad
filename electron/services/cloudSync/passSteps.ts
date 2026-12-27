/**
 * The steps of one upload pass, in their order (BACKLOG-4294). The runner's passOnce runs OPENING_STEPS, then
 * PASS_STEPS. The order is held by __tests__/cloudSyncPassOrder-4294.test.ts.
 *
 * A step is a function that takes the runner as `this` and the pass's PassRun.
 * - An opening step may end the pass by returning its summary; undefined goes on. Anything it throws leaves the pass.
 * - A pass step returns nothing, or no promise at all when it has nothing to do. A StopPass it throws (guard, stopOn) ends the pass with what the steps before it
 *   left in the PassRun.
 */
import type { CallResult } from "./cloudClient";
import { announceComputer, isMissing, pullDealEdits, pushDealEdits, withdrawReady } from "./deals/dealSteps";
import type { DealPullSummary } from "./deals/puller";
import type { DealSendSummary } from "./deals/sender";
import { parseDesktop, STEP_DEAL_EDITS, type DesktopState } from "./desktopState";
import type { FileStepSummary } from "./files";
import { StopPass } from "./passCommon";
import type { CloudSyncRunner, PassSummary } from "./runner";
import type { SessionUser } from "./session";
import { otherComputerActive, parseState, type ServerState } from "./stateReader";
import { pullTodos, type TodoPullDeps, type TodoPullSummary } from "./todos/puller";
import { sendTodos, type TodoSendDeps, type TodoSendSummary } from "./todos/sender";
import { freshMessagePass } from "./uploadMessages";
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as store from "../db/cloudSyncDbService";
import { clearRestoredMark, getDealAccount, markDesktopSeen, startDealTracking } from "../db/cloudSyncDealDbService";
import * as messagesDb from "../db/cloudSyncMessagesDb";
import * as todoStore from "../db/cloudSyncTodoDbService";
import type { PageCounts } from "../db/cloudSyncTodoPullDb";
import { applyCloudSyncTriggerRule } from "../db/cloudSyncTriggers";

export const DEALS_PER_PASS = 200;

/** What the steps of one pass hand on. A field with `!` is set by the opening step named beside it. */
export class PassRun {
  /** checkHere */
  session!: SessionUser;
  /** checkTurnedOn */
  installId!: string;
  /** checkTurnedOn: this user's settings, read after the install id */
  fresh!: store.SettingsRow;
  /** readState */
  state!: ServerState;
  /** readState: every call of the pass is pinned to this user */
  pinned!: SessionUser;
  /** readState */
  otherActive!: boolean;
  /** readState (BACKLOG-4294): what this server takes from desktop apps; null: a server without cloud_desktop_state */
  desktop: DesktopState | null = null;
  done = 0;
  failed = 0;
  todoSummary: TodoSendSummary | undefined;
  pullSummary: TodoPullSummary | undefined;
  afterPull: TodoSendSummary | undefined;
  filesSummary: FileStepSummary | undefined;
  dealEdits: DealSendSummary | undefined;
  dealPull: DealPullSummary | undefined;
  dealEditsAfterPull: DealSendSummary | undefined;

  constructor(readonly db: SqlDb) {}
}

type OpeningStep = (this: CloudSyncRunner, run: PassRun) => Promise<PassSummary | undefined> | PassSummary | undefined;
type PassStep = (this: CloudSyncRunner, run: PassRun) => Promise<void> | undefined;

// ================================================================ opening steps

/** May the engine run here, and who is signed in. */
async function checkHere(this: CloudSyncRunner, run: PassRun): Promise<PassSummary | undefined> {
  const { deps } = this;
  const { db } = run;
  const blocked = deps.blockedReason();
  if (blocked) return this.finish({ outcome: "blocked", done: 0, failed: 0 });
  if (store.otherProjectInUse(db, deps.projectRef)) return this.finish({ outcome: "other_project", done: 0, failed: 0 });

  const session = await deps.identity.current();
  if (!session) return this.finish({ outcome: "signed_out", done: 0, failed: 0 });
  if (deps.getAuthUserId() !== session.userId) return this.finish({ outcome: "identity_mismatch", done: 0, failed: 0 });
  run.session = session;
  return undefined;
}

/** Is Keepr Cloud on (or a turn-off owed) for this user here, are we online, and this computer's install id. */
function checkTurnedOn(this: CloudSyncRunner, run: PassRun): PassSummary | undefined {
  const { deps } = this;
  const { db, session } = run;
  const settings = store.getSettings(db, deps.projectRef, session.userId);
  const owed = !!settings?.turn_off_owed_at;
  if (!owed && (!settings || settings.enabled !== 1)) {
    return this.finish({ outcome: "idle", done: 0, failed: 0 });
  }
  if (!deps.isOnline()) return this.finish({ outcome: "offline", done: 0, failed: 0 });

  const installId = deps.installId();
  // The install step may have reset this computer (N1): re-read.
  const fresh = store.getSettings(db, deps.projectRef, session.userId);
  if (!fresh || (fresh.enabled !== 1 && !fresh.turn_off_owed_at)) {
    return this.finish({ outcome: "needs_confirmation", done: 0, failed: 0 });
  }
  run.installId = installId;
  run.fresh = fresh;
  return undefined;
}

async function checkInstallRemoved(this: CloudSyncRunner, run: PassRun): Promise<PassSummary | undefined> {
  const { deps } = this;
  const { db, session, installId } = run;
  // BACKLOG-4263 PR-4b (R8, D2): a user stopped by install_removed makes no server call, except one
  // read-only status check per launch (the copy may have been restored elsewhere).
  if (todoStore.installRemovedAt(db, deps.projectRef, session.userId)) {
    if (this.installStatusChecked.has(session.userId)) return this.finish({ outcome: "install_removed", done: 0, failed: 0 });
    const st = await deps.client.installStatus(session.userId, installId);
    // Spent only on an answer: a failed call (offline, timeout) is tried again on the next pass.
    if (st.kind === "ok") this.installStatusChecked.add(session.userId);
    if (!(st.kind === "ok" && st.body.removed === false)) return this.finish({ outcome: "install_removed", done: 0, failed: 0 });
    todoStore.clearInstallRemoved(db, deps.projectRef, session.userId);
  }
  return undefined;
}

/** How long a server without cloud_desktop_state is not asked for it again. */
export const DESKTOP_ASK_EVERY_MS = 60 * 60 * 1000;

/**
 * BACKLOG-4294 (wire contract part 2 section 3): cloud_desktop_state, before the state call of 2.53.0.
 *  - undefined: this server has nothing for desktop apps (the function is missing, or answers without a usable
 *    `desktop`): the pass goes on exactly as 2.53.0;
 *  - once this account has seen `desktop`, a missing function is a fault of the moment: the pass ends, nothing is
 *    parked, the next pass asks again. An answer without `desktop` is a server that was rolled back.
 */
async function askDesktopState(this: CloudSyncRunner, run: PassRun): Promise<{ state: CallResult; desktop: DesktopState } | { end: PassSummary } | undefined> {
  const { deps } = this;
  const { db, session, installId } = run;
  const res = await deps.client.desktopState(session.userId, installId);
  const seen = getDealAccount(db, deps.projectRef, session.userId).desktop_seen_at !== null;
  const wait = () => void this.desktopAskAfter.set(session.userId, this.now().getTime() + DESKTOP_ASK_EVERY_MS);
  // the signed-in user of the call is not the session's: what the old state answer shows as another user_id
  if (res.kind === "refused" && res.code === "wrong_account") return { end: this.finish({ outcome: "identity_mismatch", done: 0, failed: 0 }) };
  if (res.kind === "refused" && res.code === "not_authorized") return { end: this.finish({ outcome: "paused", done: 0, failed: 0 }) };
  if (isMissing(res) && !seen) return void wait();
  if (res.kind !== "ok") return { end: this.finish({ outcome: "unknown_state", done: 0, failed: 0 }) };
  const desktop = parseDesktop(res.body.desktop);
  if (!desktop) return seen ? undefined : void wait();
  const { state } = res.body;
  if (!state || typeof state !== "object" || Array.isArray(state)) return { end: this.finish({ outcome: "unknown_state", done: 0, failed: 0 }) };
  if (!seen) markDesktopSeen(db, deps.projectRef, session.userId, this.now());
  return { state: { kind: "ok", body: state as Record<string, unknown> }, desktop };
}

/** The server's state answer, checked against the session user; settles a move left unfinished. */
async function readState(this: CloudSyncRunner, run: PassRun): Promise<PassSummary | undefined> {
  const { deps } = this;
  const { db, session, installId } = run;
  let answer: CallResult | null = null;
  if (this.desktopStateDue(session.userId)) {
    const asked = await askDesktopState.call(this, run);
    if (asked && "end" in asked) return asked.end;
    if (asked) {
      answer = asked.state;
      run.desktop = asked.desktop;
      deps.client.rowsCarryProtocol = true;
    }
  }
  const read = parseState(answer ?? (await deps.client.getState()));
  if (read.kind !== "state") return this.finish({ outcome: "unknown_state", done: 0, failed: 0 });
  const state = read.state;
  if (state.userId !== session.userId) return this.finish({ outcome: "identity_mismatch", done: 0, failed: 0, state });

  const pinned: SessionUser = { userId: session.userId, epoch: session.epoch };
  this.serverHasOneComputer = state.switches !== null;

  // BACKLOG-4263 P2 (plan §13.1): a move whose local transaction did not run (a crash after the claim, or the
  // claim's answer was lost). This computer is active now: run it. Anything else: the claim did not land.
  this.healMovePending(db, pinned.userId, state.activeInstallId === installId);

  // BACKLOG-4263 P2 (plan §2.5): another computer is active. Checked BEFORE the owed turn-off, which would
  // otherwise delete the active computer's online copy, and before any write or local preparation.
  // Only while licensed, mirroring the server's turn-off check (migration 20261123100000 marker SET:active:licence):
  // without a licence every writer refuses not_entitled anyway, and the turn-off must go through from any computer
  // (plan §12.3) — the pass falls to the licence branch (paused, no write) or settles the owed turn-off.
  const otherActive = otherComputerActive(state, installId) && state.licensed;
  run.state = state;
  run.pinned = pinned;
  run.otherActive = otherActive;
  return undefined;
}

async function settleTurnOff(this: CloudSyncRunner, run: PassRun): Promise<PassSummary | undefined> {
  const { fresh, state, pinned, otherActive } = run;
  // A turn-off made offline is still owed (plan §8.8).
  if (fresh.turn_off_owed_at) {
    if (otherActive) return this.finishTurnOffDropped(pinned.userId, state);
    this.guard(pinned);
    const res = await this.settleOwedTurnOff(pinned.userId);
    if (res.kind === "refused" && res.code === "wrong_account") return this.wrongAccount(state);
    // The server's own check (a move committed after the state read): the newer choice wins here too.
    if (res.kind === "refused" && res.code === "computer_not_active") return this.finishTurnOffDropped(pinned.userId, state);
    return this.finish({ outcome: "not_enabled", done: 0, failed: 0, state });
  }
  return undefined;
}

/** BACKLOG-4294: this build is too old for an account with more than one computer. Turning off stays possible. */
function checkUpdateNeeded(this: CloudSyncRunner, run: PassRun): PassSummary | undefined {
  return run.desktop?.updateNeeded ? this.finish({ outcome: "update_needed", done: 0, failed: 0, state: run.state }) : undefined;
}

/** Another computer is active, the account is turned off or paused, or this computer was never confirmed. */
function checkAccount(this: CloudSyncRunner, run: PassRun): PassSummary | undefined {
  const { db, fresh, state, pinned, otherActive } = run;
  if (otherActive) return this.finish({ outcome: "other_computer", done: 0, failed: 0, state });

  switch (state.reasonClass) {
    case "entitled":
      break;
    case "not_enabled":
      // Turned off for the account elsewhere: local off, this user's state and marks cleared.
      this.applyTurnedOffElsewhere(db, pinned.userId);
      return this.finish({ outcome: "not_enabled", done: 0, failed: 0, state });
    default:
      // notice_outdated, a licence reason, or an unknown reason: paused. Nothing cleared.
      return this.finish({ outcome: "paused", done: 0, failed: 0, state });
  }
  if (!fresh.local_confirmed_at) return this.finish({ outcome: "needs_confirmation", done: 0, failed: 0, state });
  return undefined;
}

async function claimComputer(this: CloudSyncRunner, run: PassRun): Promise<PassSummary | undefined> {
  const { deps } = this;
  const { installId, state, pinned } = run;
  // BACKLOG-4263 P2 (plan §2.5): no computer is active yet on a server with the rule: claim before any write
  // (the server refuses every write until one is active). Any answer but ok ends the pass with no write.
  if (state.switches !== null && state.activeInstallId === null) {
    try {
      this.guard(pinned);
    } catch (error) {
      if (error instanceof StopPass) return this.finish({ outcome: error.outcome, done: 0, failed: 0, state });
      throw error;
    }
    const claim = await deps.client.claimInstall(pinned.userId, installId, false);
    if (claim.kind === "refused" && claim.code === "wrong_account") return this.wrongAccount(state);
    if (claim.kind === "refused" && claim.code === "computer_not_active") return this.finish({ outcome: "other_computer", done: 0, failed: 0, state });
    if (claim.kind === "refused" && (claim.code === "not_entitled" || claim.code === "not_authorized")) {
      return this.finish({ outcome: "paused", done: 0, failed: 0, state });
    }
    if (claim.kind === "refused" && claim.code === "update_required") return this.finish({ outcome: "update_needed", done: 0, failed: 0, state });
    if (claim.kind !== "ok") return this.finish({ outcome: "unknown_state", done: 0, failed: 0, state });
  }
  return undefined;
}

/** The local preparation of a pass that will send. */
function prepareLocal(this: CloudSyncRunner, run: PassRun): undefined {
  const { deps } = this;
  const { db, state, pinned } = run;
  store.preparePass(db, deps.projectRef, pinned.userId, state.acceptedAt, this.log, this.now());
  // BACKLOG-4294: deals are tracked from the first pass whose server takes edits of them, before anything is uploaded
  // with the protocol key (the server ignores the editable parts of such a row). One transaction with the trigger.
  if (run.desktop && run.desktop.serverStep >= STEP_DEAL_EDITS && run.desktop.dealEdits) {
    db.transaction(() => {
      if (startDealTracking(db, deps.projectRef, pinned.userId, this.now())) applyCloudSyncTriggerRule(db, this.log);
    })();
  } else clearRestoredMark(db, deps.projectRef, pinned.userId);
  // BACKLOG-4263 P5 (plan §11.6, §12.2): the last-seen messages_upload value; off → on marks every eligible deal once.
  const uploadOn = state.switches?.messagesUpload === true;
  if (state.switches) messagesDb.applyMessagesUploadSwitch(db, deps.projectRef, pinned.userId, uploadOn, this.now());
  this.msgPass = freshMessagePass(uploadOn);
  return undefined;
}

/** From the local checks to "this pass may write". */
export const OPENING_STEPS: readonly OpeningStep[] = [
  checkHere,
  checkTurnedOn,
  checkInstallRemoved,
  readState,
  settleTurnOff,
  checkUpdateNeeded,
  announceComputer,
  checkAccount,
  claimComputer,
  prepareLocal,
];

// ================================================================ pass steps

async function compareDeals(this: CloudSyncRunner, run: PassRun): Promise<void> {
  const { db, pinned, installId } = run;
  if (this.reconcileDue(db, pinned.userId)) await this.reconcile(db, pinned, installId);
}

async function compareMessages(this: CloudSyncRunner, run: PassRun): Promise<void> {
  const { db, pinned, installId } = run;
  await this.reconcileMessages(db, pinned, installId);
}

async function uploadDeals(this: CloudSyncRunner, run: PassRun): Promise<void> {
  const { db, pinned, installId } = run;
  const due = store.selectDueDirty(db, pinned.userId, this.now(), DEALS_PER_PASS);
  for (const row of due) {
    this.guard(pinned);
    const r = await this.processDeal(db, pinned, installId, row);
    if (r === "done") run.done++;
    else if (r === "failed") run.failed++;
  }
}

async function finishPurges(this: CloudSyncRunner, run: PassRun): Promise<void> {
  const { db, pinned, installId } = run;
  await this.finishOwedPurges(db, pinned, installId);
}

function todoStepDeps(this: CloudSyncRunner, run: PassRun): TodoSendDeps & TodoPullDeps {
  const { deps } = this;
  const { db, pinned, installId } = run;
  return {
    db,
    client: deps.client,
    projectRef: deps.projectRef,
    userId: pinned.userId,
    installId,
    now: () => this.now(),
    guard: () => this.guard(pinned),
    stopOn: (res: CallResult) => this.stopOn(res),
    log: this.log,
    auditRestore: deps.auditRestore,
    // BACKLOG-4273 (C1): each pull page's deals as soon as its transaction committed.
    onPage: (c: PageCounts) => this.collectTodoActivity(c.deals, c.localWrites, 0),
    // BACKLOG-4273: each confirmed answer's deal, as it is applied (a later call may stop the pass).
    onDeal: (tx: string) => this.collectTodoActivity([tx], 0, 0),
  };
}

async function pushTodos(this: CloudSyncRunner, run: PassRun): Promise<void> {
  const todoSummary = (run.todoSummary = await sendTodos(todoStepDeps.call(this, run)));
  this.collectTodoActivity(todoSummary.deals, 0, todoSummary.confirmed);
  if (todoSummary.confirmed > 0) this.sentThisPass++;
}

async function pullTodoChanges(this: CloudSyncRunner, run: PassRun): Promise<void> {
  const { todoSummary } = run;
  if (!todoSummary) return;
  const todoDeps = todoStepDeps.call(this, run);
  if (todoSummary.outcome === "done" || todoSummary.outcome === "idle") {
    const pullSummary = (run.pullSummary = await pullTodos(todoDeps));
    if (pullSummary.scanned > 0 || pullSummary.held > 0) {
      const afterPull = (run.afterPull = await sendTodos(todoDeps));
      this.collectTodoActivity(afterPull.deals, 0, afterPull.confirmed);
      if (afterPull.confirmed > 0) this.sentThisPass++;
    }
  }
}

async function uploadAttachments(this: CloudSyncRunner, run: PassRun): Promise<void> {
  const { db, pinned, installId, state } = run;
  run.filesSummary = await this.syncAttachments(db, pinned, installId, state);
}

/** The work of a pass, in order. */
export const PASS_STEPS: readonly PassStep[] = [
  // BACKLOG-4294: an older copy of this database says so before it uploads anything.
  withdrawReady,
  compareDeals,
  // BACKLOG-4263 P5: the email and text reconcile, its own step with its own due marker (C-5h, delta MF-1).
  compareMessages,
  uploadDeals,
  // BACKLOG-4263 P5 (plan DM-1): a deal upload in this pass that un-removed a deal online made the email and text
  // reconcile due; it runs now (a no-op when not due), so its marks are in place for the next pass.
  compareMessages,
  // BACKLOG-4294: edits of deals after the whole rows, which carry everything else.
  pushDealEdits,
  // BACKLOG-4263 PR-4c (Q8): Delete for good still owed, after the deals (their removals went first).
  finishPurges,
  // BACKLOG-4294: the deal feed, the scan after a full pull, what it queued, and the ready mark.
  pullDealEdits,
  // BACKLOG-4263 PR-4a: todo changes, after the deals (an op names its deal by cloud id).
  pushTodos,
  // BACKLOG-4263 PR-4b: push, then pull (plan W26). After a full pull its last page scanned (cloudSyncTodoPullDb):
  // what the scan queued goes in this same pass.
  pullTodoChanges,
  // BACKLOG-4275 PR-5: the attachments of the emails and texts the server holds, last in the pass.
  uploadAttachments,
];
