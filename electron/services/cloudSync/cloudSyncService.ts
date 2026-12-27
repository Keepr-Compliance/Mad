/**
 * Keepr Cloud service (main process) — BACKLOG-4243 PR-1 + PR-2.
 *
 * The Settings section's state and actions, and the pass scheduler.
 *
 * Off by default and quiet: for a user who never turned Keepr Cloud on, the
 * engine reads one local table at start and makes no network call, starts no
 * timer and marks nothing (the triggers' WHEN gate). The Settings section reads
 * the server state only when Keepr Cloud is on here (or a turn-off is owed) or
 * the plan feature map already in memory carries a Keepr Cloud key.
 */
import type { CloudClient } from "./cloudClient";
import { CloudSyncRunner, passSucceeded, type PassSummary, type RunnerDeps, type RunnerLog, type TodoActivity } from "./runner";
import { isNoticeSupported } from "./notice";
import { TodoOutboxWatcher } from "./todoOutboxWatcher";
import { otherComputerActive, parseState, type ReasonClass, type ServerState } from "./stateReader";
import { restoreEpoch } from "../db/cloudSyncTriggers";
import type { SessionIdentity } from "./session";
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as store from "../db/cloudSyncDbService";
import * as todoStore from "../db/cloudSyncTodoDbService";
import * as archive from "../db/cloudSyncDealArchive";
import * as screens from "../db/cloudSyncTodoScreensDb";
import type { CloudSyncLocalOffEvent, PassOutcomeEvent } from "../backgroundSync/ports";
import { aiAppsStatus, disconnectAiApp, openAiApp, probeService, type AiAppsFetch, type ServiceProbe } from "./aiApps";
import type {
  AiAppId,
  AiAppsStatus,
  CloudSyncCannotSyncReason,
  CloudSyncDeleteForGoodResult,
  CloudSyncNowResult,
  CloudSyncPausedReason,
  CloudSyncRemovedDeal,
  CloudSyncRestoreResult,
  CloudSyncResult,
  CloudSyncSyncStatus,
  CloudSyncView,
} from "../../types/ipc/window-api-cloud-sync";

/** Another install counts as old after this long without saving (plan §8.9). */
export const OTHER_INSTALL_IDLE_MS = 30 * 24 * 60 * 60 * 1000;

/** How often a pass runs while Keepr Cloud is on here. */
export const PASS_INTERVAL_MS = 60_000;

/** BACKLOG-4274 (L2b): a finished pass and the server's reason class (null when the pass read no state). */
export interface PassFinishedEvent {
  outcome: Exclude<PassSummary["outcome"], "queued">;
  reasonClass: ReasonClass | null;
}

export interface CloudSyncServiceDeps {
  db: () => SqlDb;
  dbReady: () => boolean;
  client: CloudClient;
  identity: SessionIdentity;
  getAuthUserId: () => string | null;
  projectRef: string | null;
  deviceId: () => string;
  blockedReason: () => string | null;
  isOnline: () => boolean;
  /** The plan feature map already in memory carries a Keepr Cloud key for this user. */
  cloudFeatureAllowed: () => Promise<boolean>;
  /** Opens the portal AI apps page; false when no allowed address. */
  openAiApps: () => Promise<boolean>;
  aiAppsAvailable: () => boolean;
  /** BACKLOG-4285: GET of the portal's public metadata route (Electron net.fetch). */
  aiAppsFetch: AiAppsFetch;
  /** BACKLOG-4285: the allowed portal origin (portalOrigin()), or null. */
  portalOrigin: () => string | null;
  /** BACKLOG-4285: opens one of the constant AI app URLs in the browser. */
  openExternal: (url: string) => Promise<void>;
  setInterval: (fn: () => void, ms: number) => unknown;
  clearInterval: (handle: unknown) => void;
  now?: () => Date;
  log?: RunnerLog;
  reportFailure?: (code: string) => void;
  /** BACKLOG-4263 PR-4c: the restore's audit entry (RunnerDeps.auditRestore). */
  auditRestore?: RunnerDeps["auditRestore"];
  /** BACKLOG-4294: RunnerDeps.auditDealEdit and appInfo. */
  auditDealEdit?: RunnerDeps["auditDealEdit"];
  appInfo?: RunnerDeps["appInfo"];
  /**
   * BACKLOG-4263 PR-6: a pass changed todos on this computer, or the server answered this computer's todo changes
   * (main -> renderer `cloud-todos:changed`).
   */
  onTodosChanged?: () => void;
  /**
   * BACKLOG-4273: a pass wrote or deleted checklist rows of these local transactions (main -> renderer
   * `transaction-checklists-changed`, one per deal). Sent with onTodosChanged, from the runner, once per pass.
   */
  onTodoDealsChanged?: (transactionIds: string[]) => void;
  /** BACKLOG-4263 PR-6: how long turn-off waits for its best-effort pull (default 10 s). */
  turnOffPullMs?: number;
  /** BACKLOG-4275 PR-5: the attachments step's file reads and storage upload (RunnerDeps.files). */
  files?: RunnerDeps["files"];
}

/** BACKLOG-4263 PR-6 (plan §7): turn-off waits at most this long for a last pull; it never blocks the turn-off. */
export const TURN_OFF_PULL_MS = 10_000;

/** BACKLOG-4273: a requested pull is skipped when any pass started less than this long ago (app-wide). */
export const PULL_REQUEST_MIN_GAP_MS = 15_000;

/** BACKLOG-4274: after a pass that "Sync now" ran or joined has ended, the next click runs nothing for this long. */
export const SYNC_NOW_GAP_MS = 10_000;

/** BACKLOG-4273: the answer to a requested pull (for logging only; the renderer acts on nothing in it). */
export type PullRequestResult =
  | { accepted: true }
  | { accepted: false; reason: "off" | "running" | "backoff" | "recent" };

const cannotRun = (reason: CloudSyncCannotSyncReason): CloudSyncNowResult => ({ state: "cannot_run", reason });

/** BACKLOG-4274: what "Sync now" answers for a pass that ended (its own, or the running one it joined). */
export function syncNowAnswer(summary: PassSummary): CloudSyncNowResult {
  const outcome = summary.outcome;
  switch (outcome) {
    case "done":
      return { state: passSucceeded(summary) ? "synced" : "failed" };
    case "stopped":
      return { state: "stopped" };
    case "unknown_state":
    case "queued":
      return { state: "failed" };
    case "idle":
    case "not_enabled":
      return cannotRun("off");
    case "signed_out":
      return cannotRun("signed_out");
    case "identity_mismatch":
    case "wrong_account":
      return cannotRun("other_account");
    case "paused":
    case "blocked":
      return cannotRun("paused");
    case "needs_confirmation":
    case "offline":
    case "other_project":
    case "install_removed":
    case "other_computer":
    case "update_needed":
      return cannotRun(outcome);
    default: {
      const never: never = outcome;
      return never;
    }
  }
}

export class CloudSyncService {
  readonly runner: CloudSyncRunner | null;
  private timer: unknown = null;
  private installId: string | null = null;
  private failedPasses = 0;
  engineInstalled = true;
  /** BACKLOG-4263 P0: a pass shortly after the user's own todo change (reads the outbox, calls kick()). */
  readonly todoWatcher: TodoOutboxWatcher | null;
  /** The session epoch at the last sign-out: the watcher stays stopped until the next session event. */
  private signedOutAtEpoch: number | null = null;
  /** BACKLOG-4274: the upload interval; set by the background sync scheduler only while S-ON (MF3). */
  private passIntervalMs = PASS_INTERVAL_MS;
  private readonly outcomeListeners = new Set<(e: PassOutcomeEvent) => void>();
  private readonly localOffListeners = new Set<(e: CloudSyncLocalOffEvent) => void>();
  private readonly backOffResetListeners = new Set<() => void>();
  /** BACKLOG-4274 P5a PR B: the person turned Keepr Cloud on here (turn on, confirm, use this computer when it was off). */
  private readonly turnedOnHereListeners = new Set<(e: { userId: string }) => void>();
  /** BACKLOG-4274 (L2b): each finished pass with the server's reason class (the background hold reads it). */
  private readonly passFinishedListeners = new Set<(e: PassFinishedEvent) => void>();
  /** BACKLOG-4274: when the last pass of a "Sync now" ended (ms), and how many clicks are waiting for their pass. */
  private syncNowEndedMs: number | null = null;
  private syncNowWaiting = 0;
  /** BACKLOG-4273: the background scheduler's back-off, read-only (no scheduler installed: no back-off). */
  private backOffActive: () => boolean = () => false;

  constructor(private readonly deps: CloudSyncServiceDeps) {
    const projectRef = deps.projectRef;
    this.runner = projectRef
      ? new CloudSyncRunner({
          db: deps.db,
          client: deps.client,
          identity: deps.identity,
          getAuthUserId: deps.getAuthUserId,
          projectRef,
          installId: () => this.ensureInstallId(),
          blockedReason: deps.blockedReason,
          isOnline: deps.isOnline,
          now: deps.now,
          log: deps.log,
          reportFailure: deps.reportFailure,
          auditRestore: deps.auditRestore,
          auditDealEdit: deps.auditDealEdit,
          appInfo: deps.appInfo,
          onTodoActivity: (a) => this.todoActivity(a),
          files: deps.files,
          launchFacts: () => ({
            installCreatedThisLaunch: this.installCreatedThisLaunch,
            restoredThisLaunch: restoreEpoch() > 0,
          }),
        })
      : null;
    this.todoWatcher = projectRef
      ? new TodoOutboxWatcher({
          db: deps.db,
          dbReady: deps.dbReady,
          projectRef,
          isOnline: deps.isOnline,
          getAuthUserId: deps.getAuthUserId,
          passRunning: () => this.runner?.isRunning() ?? false,
          kick: () => void this.kick(),
          setInterval: deps.setInterval,
          clearInterval: deps.clearInterval,
          now: () => this.now(),
        })
      : null;
    deps.identity.onCleared(() => {
      this.signedOutAtEpoch = deps.identity.epoch;
      this.todoWatcher?.stop();
      this.todoWatcher?.forgetLastPass();
    });
  }

  private now(): Date {
    return this.deps.now ? this.deps.now() : new Date();
  }

  private installCreatedThisLaunch = false;
  private installEpoch = -1;

  /** The install id; re-read after a restore replaced the database (D2). */
  private ensureInstallId(): string {
    if (!this.installId || this.installEpoch !== restoreEpoch()) {
      const r = store.ensureInstall(this.deps.db(), this.deps.projectRef as string, this.deps.deviceId(), this.now());
      this.installId = r.installId;
      this.installEpoch = restoreEpoch();
      if (r.created) this.installCreatedThisLaunch = true;
      // BACKLOG-4274: a rebind turned every user off here (cloudSyncDbService ensureInstall).
      if (r.rebound) this.emitDeferred(this.localOffListeners, { scope: "all", cause: "install_rebound" });
    }
    return this.installId;
  }

  // ------------------------------------------------------------ background sync hooks (BACKLOG-4274)

  /** Every pass outcome that kick() saw (a summary other than "queued", or a thrown pass). */
  onPassOutcome(listener: (e: PassOutcomeEvent) => void): () => void {
    this.outcomeListeners.add(listener);
    return () => this.outcomeListeners.delete(listener);
  }

  /** Keepr Cloud was turned off here: for one user (turn-off) or for every user (install rebound). */
  onCloudSyncLocalOff(listener: (e: CloudSyncLocalOffEvent) => void): () => void {
    this.localOffListeners.add(listener);
    return () => this.localOffListeners.delete(listener);
  }

  /**
   * BACKLOG-4274 (L2b): every pass summary other than "queued", with the reason class of the server state the
   * pass read (null when it read none). A thrown pass is not reported here.
   */
  onPassFinished(listener: (e: PassFinishedEvent) => void): () => void {
    this.passFinishedListeners.add(listener);
    return () => this.passFinishedListeners.delete(listener);
  }

  /**
   * BACKLOG-4274 (L2b): stop a running pass before its next call and wait for it, at most `boundMs`. The in-flight
   * call finishes (one token refresh and one store batch at most); nothing after it is sent. Never throws.
   */
  async stopPassNow(boundMs: number): Promise<void> {
    if (!this.runner) return;
    this.runner.requestStop();
    let timer: ReturnType<typeof setTimeout> | null = null;
    const limit = new Promise<void>((resolve) => {
      timer = setTimeout(resolve, boundMs);
      (timer as { unref?: () => void }).unref?.();
    });
    try {
      await Promise.race([this.runner.whenIdle(), limit]);
    } catch {
      /* never throws */
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  /** The person acted (turn on, confirm, use this computer, reclaim, retry, forget the other project): reset back-off. */
  onBackOffReset(listener: () => void): () => void {
    this.backOffResetListeners.add(listener);
    return () => this.backOffResetListeners.delete(listener);
  }

  /**
   * BACKLOG-4274 P5a PR B: the person enabled Keepr Cloud on this computer (turn on, confirm this computer, or use
   * this computer when it was off here). Raised after the local row is enabled; deferred like the other hooks.
   */
  onTurnedOnHere(listener: (e: { userId: string }) => void): () => void {
    this.turnedOnHereListeners.add(listener);
    return () => this.turnedOnHereListeners.delete(listener);
  }

  /**
   * The upload interval (MF3). Never creates a timer: with no timer it only records the value for the next
   * refreshSchedule; with a timer it arms the new interval first and then clears the old one, so `timer` is never
   * null while Keepr Cloud is on here (kick() returns null on a null timer).
   */
  setPassIntervalMs(ms: number): void {
    if (!Number.isFinite(ms) || ms <= 0 || ms === this.passIntervalMs) return;
    this.passIntervalMs = ms;
    if (this.timer === null) return;
    const previous = this.timer;
    this.timer = this.deps.setInterval(() => void this.kick(), ms);
    this.deps.clearInterval(previous);
  }

  /** The interval the next (or current) upload timer uses. */
  getPassIntervalMs(): number {
    return this.passIntervalMs;
  }

  private emitOutcome(e: PassOutcomeEvent): void {
    for (const l of [...this.outcomeListeners]) {
      try {
        l(e);
      } catch {
        /* a listener fault is never a pass failure */
      }
    }
  }

  /** Deferred and guarded: raised inside ensureInstallId (during a pass), so listeners never re-enter synchronously. */
  private emitDeferred<T>(listeners: Set<(e: T) => void>, e: T): void {
    if (listeners.size === 0) return;
    queueMicrotask(() => {
      for (const l of [...listeners]) {
        try {
          l(e);
        } catch {
          /* a listener fault never affects the service */
        }
      }
    });
  }

  private emitPassFinished(e: PassFinishedEvent): void {
    for (const l of [...this.passFinishedListeners]) {
      try {
        l(e);
      } catch {
        /* a listener fault is never a pass failure */
      }
    }
  }

  private emitBackOffReset(): void {
    this.emitDeferred(this.backOffResetListeners as Set<(e: void) => void>, undefined);
  }

  // ------------------------------------------------------------ scheduler

  /** Local check only: starts the timer when Keepr Cloud is on here, stops it otherwise. */
  refreshSchedule(): void {
    const ref = this.deps.projectRef;
    const isActive = () => {
      try {
        return !!ref && this.deps.dbReady() && store.anyActiveSettings(this.deps.db(), ref);
      } catch {
        return false;
      }
    };
    let active = isActive();
    if (active) {
      // Bind the machine first (N1): a cloned database resets before any upload.
      try {
        this.ensureInstallId();
      } catch {
        return;
      }
      active = isActive();
    }
    if (active && this.timer === null) {
      this.timer = this.deps.setInterval(() => void this.kick(), this.passIntervalMs);
      void this.kick();
    } else if (!active && this.timer !== null) {
      this.deps.clearInterval(this.timer);
      this.timer = null;
    }
    if (this.timer !== null && this.signedOutAtEpoch !== this.deps.identity.epoch) this.todoWatcher?.start();
    else this.todoWatcher?.stop();
  }

  /** BACKLOG-4273: the background scheduler's back-off reader (read-only; the request never changes it). */
  setBackOffReader(reader: () => boolean): void {
    this.backOffActive = reader;
  }

  /**
   * BACKLOG-4273: a deal was opened; ask for ONE pass now through the same single-flight entry as the timer
   * (kick() -> runner.runPass()). Skipped, never queued: when Keepr Cloud is not on here (no timer), when a pass
   * (or a pass-locked action) is running, while the upload is backed off, or when any pass started less than
   * PULL_REQUEST_MIN_GAP_MS ago. It never resets the back-off, never touches the timer, and every gate inside the
   * pass (signed out, held by the window lock, offline, blocked, switches, another computer) applies as it does
   * to the timer's pass.
   */
  requestPull(): PullRequestResult {
    if (!this.runner || this.timer === null) return { accepted: false, reason: "off" };
    if (this.runner.isRunning()) return { accepted: false, reason: "running" };
    let backedOff: boolean;
    try {
      backedOff = this.backOffActive();
    } catch {
      backedOff = true;
    }
    if (backedOff) return { accepted: false, reason: "backoff" };
    const last = this.runner.lastPassStartedAtMs();
    if (last !== null && this.now().getTime() - last < PULL_REQUEST_MIN_GAP_MS) return { accepted: false, reason: "recent" };
    void this.kick();
    return { accepted: true };
  }

  /**
   * BACKLOG-4274: the person pressed "Sync now": one pass now, and its result. A pass already running is joined: its
   * result is this answer, and no other pass is queued. An action that holds the pass lock is waited for first. Where
   * no pass can run, the answer names why and nothing starts. The start is kick(), the timer's own entry; between the
   * last running check and it there is no await, so the timer cannot start one in between. The click itself changes
   * neither the timer nor the back-off; the pass's outcome reaches the background scheduler like any other pass's.
   * Within SYNC_NOW_GAP_MS after such a pass ended, a click starts nothing and asks the server nothing ("recent").
   */
  async syncNow(): Promise<CloudSyncNowResult> {
    const runner = this.runner;
    if (!runner) return { state: "failed" };
    let checked = false;
    for (;;) {
      const running = runner.currentPass();
      if (running) return this.syncNowPass(running);
      if (runner.isRunning()) {
        await runner.whenIdle();
        continue;
      }
      // In every round: a click's pass can end while this one was still checking.
      if (this.syncNowWaiting > 0 || this.syncNowWaitMs() > 0) return { state: "recent" };
      if (checked) break;
      const refused = await this.cannotSync();
      if (refused) return refused;
      checked = true;
    }
    if (this.timer === null) return cannotRun("off");
    return this.syncNowPass(this.kick());
  }

  /** The answer of the pass a click ran or joined (null: it threw); the gap to the next click starts at its end. */
  private async syncNowPass(pass: Promise<PassSummary | null>): Promise<CloudSyncNowResult> {
    this.syncNowWaiting++;
    try {
      const summary = await pass;
      return summary ? syncNowAnswer(summary) : { state: "failed" };
    } catch {
      return { state: "failed" };
    } finally {
      this.syncNowWaiting--;
      this.syncNowEndedMs = this.now().getTime();
    }
  }

  /** How long until "Sync now" can run a pass again; 0 now. A clock set back since then ends the wait. */
  private syncNowWaitMs(): number {
    if (this.syncNowEndedMs === null) return 0;
    const since = this.now().getTime() - this.syncNowEndedMs;
    return since >= 0 && since < SYNC_NOW_GAP_MS ? SYNC_NOW_GAP_MS - since : 0;
  }

  /** BACKLOG-4274: why no pass can run now, from the same view the screen shows; null when one can. */
  private async cannotSync(): Promise<CloudSyncNowResult | null> {
    let view: CloudSyncView;
    try {
      view = await this.getView();
    } catch {
      return { state: "failed" };
    }
    switch (view.status) {
      case "on":
      case "error":
        return view.installRemoved ? cannotRun("install_removed") : null;
      case "off":
      case "needs_confirmation":
      case "other_computer":
      case "turning_off":
      case "update_needed":
        return cannotRun(view.status);
      case "not_active":
        return cannotRun("paused");
      case "hidden":
        return cannotRun((await this.deps.identity.current()) ? "off" : "signed_out");
      case "paused":
        switch (view.pausedReason) {
          case "offline":
          case "other_project":
            return cannotRun(view.pausedReason);
          case "identity":
            return cannotRun("other_account");
          case "signed_out":
            return cannotRun("signed_out");
          case "unknown":
            // The server's state could not be read (or this build does not know it).
            return { state: "failed" };
          default:
            return cannotRun("paused");
        }
    }
  }

  /**
   * BACKLOG-4274: when this user's last successful pass finished. Local reads only, no server call. After a restart,
   * until a pass succeeds: the last clean pass that saved something, unless another user has Keepr Cloud settings on
   * this profile (it could be theirs). Never a time from before Keepr Cloud was turned on here, never one later than
   * now (the clock was set back), and null while it is off here.
   */
  async syncStatus(): Promise<CloudSyncSyncStatus> {
    const waitMs = this.syncNowWaitMs();
    const none: CloudSyncSyncStatus = { lastSyncedAt: null, waitMs };
    const ref = this.deps.projectRef;
    if (!ref || !this.runner || !this.deps.dbReady()) return none;
    const session = await this.deps.identity.current();
    if (!session) return none;
    try {
      const settings = store.getSettings(this.deps.db(), ref, session.userId);
      const since = settings?.enabled === 1 ? settings.local_confirmed_at : null;
      if (!since) return none;
      const now = this.now().toISOString();
      const at = this.runner.lastSucceededAt(session.userId) ?? store.lastCleanRunAt(this.deps.db(), ref, session.userId, since);
      return { lastSyncedAt: at !== null && at <= now ? at : null, waitMs };
    } catch {
      return none;
    }
  }

  /** Runs a pass when Keepr Cloud is on here; otherwise nothing. */
  async kick(): Promise<PassSummary | null> {
    if (!this.runner || this.timer === null) return null;
    // BACKLOG-4263 PR-4c (plan §14 F6): the 30-day purge of deleted deals kept for a restore, on every tick,
    // before the pass and never behind its early returns (offline, signed out, paused).
    try {
      archive.purgeExpiredDealArchive(this.deps.db(), this.now());
    } catch {
      /* the next tick or the next open retries */
    }
    // BACKLOG-4263 P0: only a kick that starts a pass marks the outbox (a kick during a pass only queues one).
    const starting = !this.runner.isRunning();
    if (starting) this.todoWatcher?.passStarting();
    let summary: PassSummary;
    try {
      summary = await this.runner.runPass();
    } catch (error) {
      const code = (error as { code?: unknown } | null)?.code;
      this.deps.log?.warn("[CloudSync] Pass failed", { code: typeof code === "string" ? code : error instanceof Error ? error.name : "unknown" });
      if (starting) this.todoWatcher?.passEnded(null);
      this.emitOutcome({ kind: "thrown" });
      return null;
    }
    if (summary.outcome !== "queued") {
      this.failedPasses = summary.failed > 0 ? this.failedPasses + 1 : summary.outcome === "done" ? 0 : this.failedPasses;
      this.todoWatcher?.passEnded(summary);
    }
    // BACKLOG-4263 P2: a dropped turn-off also leaves this computer off (other_computer after the owed marker went).
    if (summary.outcome === "not_enabled" || summary.outcome === "other_computer") this.refreshSchedule();
    if (summary.outcome !== "queued") this.emitOutcome({ kind: "summary", outcome: summary.outcome });
    if (summary.outcome !== "queued") this.emitPassFinished({ outcome: summary.outcome, reasonClass: summary.state?.reasonClass ?? null });
    return summary;
  }

  /**
   * BACKLOG-4263 PR-6 / BACKLOG-4273: after a pass (the runner calls this once per runPass, so a re-run after a
   * queued kick or a locked action is not lost) the open screens read again: `cloud-todos:changed` when the pull
   * wrote here or the server answered this computer's todo changes (History, Recently removed, markers), and one
   * per-deal signal per deal whose checklist rows changed (the open deal's checklists and counts). Reads only:
   * handling the events queues nothing.
   */
  private todoActivity(a: TodoActivity): void {
    if (a.localWrites > 0 || a.confirmed > 0) {
      try {
        this.deps.onTodosChanged?.();
      } catch {
        /* a closed window is not a pass failure */
      }
    }
    if (a.deals.length > 0) {
      try {
        this.deps.onTodoDealsChanged?.(a.deals);
      } catch {
        /* a closed window is not a pass failure */
      }
    }
  }

  stop(): void {
    if (this.timer !== null) this.deps.clearInterval(this.timer);
    this.timer = null;
    this.todoWatcher?.stop();
  }

  // ------------------------------------------------------------ view

  async getView(): Promise<CloudSyncView> {
    const base: CloudSyncView = {
      engineInstalled: this.engineInstalled && this.runner !== null,
      status: "hidden",
      pausedReason: null,
      noticeVersion: null,
      pendingDeals: 0,
      notSavedDeals: 0,
      lastSavedAt: null,
      onlineNotHereDeals: 0,
      otherInstalls: null,
      aiAppsAvailable: this.deps.aiAppsAvailable(),
    };
    const ref = this.deps.projectRef;
    if (!ref || !this.deps.dbReady()) return base;
    const db = this.deps.db();
    const paused = (reason: CloudSyncPausedReason): CloudSyncView => ({ ...base, status: "paused", pausedReason: reason });

    const session = await this.deps.identity.current();
    if (!session) return base;
    const settings = store.getSettings(db, ref, session.userId);
    const locallyOn = settings?.enabled === 1;
    const owed = !!settings?.turn_off_owed_at;
    base.pendingDeals = this.pendingDeals(db, session.userId);
    base.notSavedDeals = this.notSavedDeals(db, session.userId);
    base.lastSavedAt = this.lastSavedAt(db, ref, session.userId);
    if (todoStore.installRemovedAt(db, ref, session.userId)) base.installRemoved = true;
    if (locallyOn) {
      const parked = screens.parkedCounts(db, ref, session.userId);
      if (parked.locked > 0 || parked.other > 0) base.parked = parked;
    }

    if (store.otherProjectInUse(db, ref)) return paused("other_project");
    if (owed) return { ...base, status: "turning_off" };
    if (this.deps.blockedReason()) return locallyOn ? paused("dev_blocked") : base;
    if (this.deps.getAuthUserId() !== session.userId) return locallyOn ? paused("identity") : base;
    if (!locallyOn && !(await this.deps.cloudFeatureAllowed())) return base;
    if (!this.deps.isOnline()) return locallyOn ? paused("offline") : base;

    const read = parseState(await this.deps.client.getState());
    if (read.kind !== "state" || read.state.userId !== session.userId) return locallyOn ? paused("unknown") : base;
    const state = read.state;
    // BACKLOG-4263 P2: read only (no install is created or rebound by opening Settings).
    const mine = todoStore.currentInstallId(db, ref);
    const view = this.viewFor(base, state, locallyOn, !!settings?.local_confirmed_at, mine);
    if (view.status === "other_computer" && this.runner?.turnOffDropped.has(session.userId)) view.turnOffDropped = true;
    if (view.status === "on" || view.status === "error") {
      // BACKLOG-4294: the last pass was refused because this build is too old. The switch stays, so turning off does too.
      const last = this.runner?.lastSummary;
      if (last?.outcome === "update_needed" && last.state?.userId === session.userId) view.tooOld = true;
      view.onlineNotHereDeals = this.onlineNotHere(db, ref, session.userId);
      const restored = this.restoredOnlineOnly(db, ref, session.userId);
      if (restored > 0) view.restoredOnlineOnly = restored;
      view.otherInstalls = await this.oldInstalls(session.userId, state);
    }
    return view;
  }

  /** From the last reconcile: online deals of this install with no local record (N2). */
  private onlineNotHere(db: SqlDb, ref: string, userId: string): number {
    try {
      const j = store.lastReconcile(db, ref, userId).summaryJson;
      const n = j ? (JSON.parse(j) as { orphanDeals?: unknown }).orphanDeals : 0;
      return typeof n === "number" && n > 0 ? n : 0;
    } catch {
      return 0;
    }
  }

  /** BACKLOG-4263 PR-6: from the last reconcile: online deals of this install the owner restored online. */
  private restoredOnlineOnly(db: SqlDb, ref: string, userId: string): number {
    try {
      const j = store.lastReconcile(db, ref, userId).summaryJson;
      const n = j ? (JSON.parse(j) as { restoredOnlineOnly?: unknown }).restoredOnlineOnly : 0;
      return typeof n === "number" && n > 0 ? n : 0;
    } catch {
      return 0;
    }
  }

  /** Other installs of this account idle for 30+ days (plan §8.9); null when unknown or none. */
  private async oldInstalls(userId: string, state: ServerState): Promise<{ deals: number; lastSavedAt: string } | null> {
    const list = await this.listOldInstalls(userId, state);
    if (!list || list.length === 0) return null;
    return {
      deals: list.reduce((n, i) => n + i.deals, 0),
      lastSavedAt: list.map((i) => i.lastSyncedAt).sort().at(-1) as string,
    };
  }

  /**
   * BACKLOG-4263 P2 (plan §2.6, §2.7): while the one-computer rule is on and this computer is the active one, every
   * other install counts (their deals stopped updating), not only those idle for 30 days. From a computer that is not
   * the active one nothing is listed or deleted (P1 review N5: "Delete them" there would register the active computer
   * as removed): getView lists only for status on / error, and deleteOldInstalls refuses first.
   */
  private async listOldInstalls(userId: string, state: ServerState): Promise<Array<{ installId: string; deals: number; lastSyncedAt: string }> | null> {
    const res = await this.deps.client.listInstalls();
    if (res.kind !== "ok") return null;
    const mine = this.ensureInstallId();
    const allOthers = state.switches?.oneComputer === true && state.activeInstallId === mine;
    const cutoff = this.now().getTime() - OTHER_INSTALL_IDLE_MS;
    const out: Array<{ installId: string; deals: number; lastSyncedAt: string }> = [];
    for (const i of Array.isArray(res.body.installs) ? (res.body.installs as Array<Record<string, unknown>>) : []) {
      if (!i || typeof i.source_install_id !== "string" || i.source_install_id === mine) continue;
      const at = typeof i.last_synced_at === "string" ? Date.parse(i.last_synced_at) : NaN;
      const deals = typeof i.deals === "number" ? i.deals : 0;
      if (Number.isFinite(at) && (allOthers || at < cutoff)) out.push({ installId: i.source_install_id, deals, lastSyncedAt: new Date(at).toISOString() });
    }
    void userId;
    return out;
  }

  private viewFor(base: CloudSyncView, state: ServerState, locallyOn: boolean, confirmed: boolean, mine: string | null): CloudSyncView {
    const visible = state.licensed || locallyOn;
    if (!visible) return base;
    if (!isNoticeSupported(state.currentNoticeVersion)) return { ...base, status: "update_needed" };
    const withNotice = { ...base, noticeVersion: state.currentNoticeVersion };
    // BACKLOG-4263 P2 (plan §2.5): another computer is the account's active one.
    const other = otherComputerActive(state, mine);
    switch (state.reasonClass) {
      case "entitled":
        if (other) return { ...withNotice, status: "other_computer" };
        if (!locallyOn || !confirmed) return { ...withNotice, status: "needs_confirmation" };
        if (this.failedPasses >= 3) return { ...withNotice, status: "error" };
        return { ...withNotice, status: "on" };
      case "not_enabled":
        return { ...withNotice, status: "off" };
      case "notice_outdated":
        // P2 acceptance condition 3: re-accepting the notice (Turn on) stays offered on a refused computer, so the
        // lost-computer path needs only signed in, online and licensed. After it, the claim refuses and the view
        // shows "Use this computer instead".
        return other ? { ...withNotice, status: "off", otherComputerActive: true } : { ...withNotice, status: "off" };
      case "licence":
        return locallyOn ? { ...withNotice, status: "not_active", pausedReason: "not_active" } : base;
      default:
        return { ...withNotice, status: "paused", pausedReason: "unknown" };
    }
  }

  private pendingDeals(db: SqlDb, userId: string): number {
    try {
      return store.countPendingDeals(db, userId);
    } catch {
      return 0;
    }
  }

  private notSavedDeals(db: SqlDb, userId: string): number {
    try {
      return store.countParkedDeals(db, userId);
    } catch {
      return 0;
    }
  }

  private lastSavedAt(db: SqlDb, ref: string, userId: string): string | null {
    try {
      return store.lastSavedAt(db, ref, userId);
    } catch {
      return null;
    }
  }

  // ------------------------------------------------------------ actions

  /** BACKLOG-4263 PR-6: the local session's user only (no SDK check), for the todo screens' read-only answers. */
  async localSessionUser(): Promise<string | null> {
    if (!this.deps.projectRef || !this.deps.dbReady()) return null;
    return (await this.deps.identity.current())?.userId ?? null;
  }

  /** BACKLOG-4263 PR-6: the same check, for the todo screens (todoScreens.ts). */
  sessionUser(): Promise<string | null> {
    return this.actingUser();
  }

  /**
   * BACKLOG-4263 PR-6: this install's online deals (removed ones included) as cloud id -> local id, from
   * cloud_list_install_rows; null when it cannot be read. A deal removed online keeps its local id there even after
   * this computer forgot its own record of it (a rejected deal's record goes when the deal is removed online).
   */
  async onlineDealLocalIds(): Promise<Map<string, string> | null> {
    const userId = await this.actingUser();
    const session = await this.deps.identity.current();
    if (!userId || !session || session.userId !== userId || !this.runner) return null;
    const rows = await this.runner.listOnline({ userId, epoch: session.epoch }, this.ensureInstallId(), "deal").catch(() => null);
    if (!rows) return null;
    return new Map([...rows].map(([localId, on]) => [on.cloudId, localId] as const));
  }

  /** BACKLOG-4263 PR-6: this computer's install id for the todo screens, or null before one exists. */
  installIdForScreens(): string | null {
    if (!this.deps.projectRef || !this.deps.dbReady()) return null;
    return todoStore.currentInstallId(this.deps.db(), this.deps.projectRef);
  }

  /** A validated session user that the SDK agrees with, or null (C1.4). */
  private async actingUser(): Promise<string | null> {
    if (!this.deps.projectRef || !this.deps.dbReady()) return null;
    const session = await this.deps.identity.current();
    if (!session) return null;
    if (this.deps.getAuthUserId() !== session.userId) return null;
    return session.userId;
  }

  async turnOn(noticeVersion: number): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    if (this.turnOffOwed(userId)) return { success: false, error: "turn_off_pending" };
    if (this.deps.blockedReason()) return { success: false, error: "blocked" };
    if (!isNoticeSupported(noticeVersion)) return { success: false, error: "update_needed" };
    const read = parseState(await this.deps.client.getState());
    if (read.kind !== "state" || read.state.userId !== userId) return { success: false, error: "unknown" };
    if (!read.state.licensed) return { success: false, error: "not_licensed" };
    if (read.state.currentNoticeVersion !== noticeVersion) return { success: false, error: "update_needed" };
    const res = await this.deps.client.setAutosave(userId, true, noticeVersion);
    if (res.kind !== "ok") return { success: false, error: res.code };
    const after = parseState(await this.deps.client.getState());
    const acceptedAt = after.kind === "state" && after.state.userId === userId ? after.state.acceptedAt : null;
    const installId = this.ensureInstallId();
    // BACKLOG-4263 P2 (plan §2.5, P2 acceptance condition 2): claim this computer before enabling anything here.
    const claimed = await this.claimBeforeEnable(userId, installId, read.state);
    if (claimed) {
      // SR MF-2: the notice was accepted here; a computer that stays on here records it (see RECORD_ACCEPTED_AT_SQL).
      if (claimed.error === "computer_not_active" && acceptedAt !== null) {
        store.recordAcceptedAt(this.deps.db(), this.deps.projectRef as string, userId, acceptedAt);
      }
      return claimed;
    }
    this.runner?.forgetLastSucceeded(userId);
    store.enableForUser(this.deps.db(), this.deps.projectRef as string, userId, { noticeVersion, acceptedAt }, this.now());
    this.runner?.turnOffDropped.delete(userId);
    this.refreshSchedule();
    this.emitBackOffReset();
    this.emitDeferred(this.turnedOnHereListeners, { userId });
    void this.kick();
    return { success: true };
  }

  /** Keepr Cloud is on for the account: save this computer's deals too. */
  async confirmComputer(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    if (this.turnOffOwed(userId)) return { success: false, error: "turn_off_pending" };
    if (this.deps.blockedReason()) return { success: false, error: "blocked" };
    const read = parseState(await this.deps.client.getState());
    if (read.kind !== "state" || read.state.userId !== userId) return { success: false, error: "unknown" };
    if (read.state.reasonClass !== "entitled") return { success: false, error: "not_entitled" };
    const installId = this.ensureInstallId();
    const claimed = await this.claimBeforeEnable(userId, installId, read.state);
    if (claimed) return claimed;
    this.runner?.forgetLastSucceeded(userId);
    store.enableForUser(
      this.deps.db(),
      this.deps.projectRef as string,
      userId,
      { noticeVersion: read.state.currentNoticeVersion, acceptedAt: read.state.acceptedAt },
      this.now(),
    );
    this.runner?.turnOffDropped.delete(userId);
    this.refreshSchedule();
    this.emitBackOffReset();
    this.emitDeferred(this.turnedOnHereListeners, { userId });
    void this.kick();
    return { success: true };
  }

  /**
   * BACKLOG-4263 P2: on a server with the one-computer rule, cloud_claim_install(p_replace = false) before enabling
   * this computer. Null when enabling may go ahead; otherwise the answer to return, with nothing enabled here:
   * computer_not_active (another computer is active; the screen shows "Use this computer instead"), a refusal, or a
   * transport failure or missing function (P2 acceptance condition 2). A server without the rule: no claim.
   */
  private async claimBeforeEnable(userId: string, installId: string, state: ServerState): Promise<CloudSyncResult | null> {
    if (state.switches === null) return null;
    const claim = await this.deps.client.claimInstall(userId, installId, false);
    if (claim.kind === "ok") return null;
    return { success: false, error: claim.code };
  }

  /**
   * BACKLOG-4263 P2 (plan §2.5, §13.1, §14 D1): "Use this computer instead". Only while the rule is on and another
   * computer is active, for the signed-in owner, online and entitled. The runner claims with p_replace = true and
   * runs the move's local transaction; a computer that was off here is then enabled (a fresh enable).
   */
  async useThisComputer(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId || !this.runner) return { success: false, error: "signed_out" };
    if (this.turnOffOwed(userId)) return { success: false, error: "turn_off_pending" };
    if (this.deps.blockedReason()) return { success: false, error: "blocked" };
    if (!this.deps.isOnline()) return { success: false, error: "offline" };
    const read = parseState(await this.deps.client.getState());
    if (read.kind !== "state" || read.state.userId !== userId) return { success: false, error: "unknown" };
    if (read.state.reasonClass !== "entitled") return { success: false, error: "not_entitled" };
    const installId = this.ensureInstallId();
    if (!otherComputerActive(read.state, installId)) return { success: false, error: "not_other_computer" };
    const r = await this.runner.moveHere(userId, installId);
    if (!r.ok) return { success: false, error: r.code };
    let enabledHere = false;
    if (store.getSettings(this.deps.db(), this.deps.projectRef as string, userId)?.enabled !== 1) {
      enabledHere = true;
      this.runner?.forgetLastSucceeded(userId);
      store.enableForUser(
        this.deps.db(),
        this.deps.projectRef as string,
        userId,
        { noticeVersion: read.state.currentNoticeVersion, acceptedAt: read.state.acceptedAt },
        this.now(),
      );
    }
    this.runner.turnOffDropped.delete(userId);
    this.failedPasses = 0;
    this.refreshSchedule();
    this.emitBackOffReset();
    if (enabledHere) this.emitDeferred(this.turnedOnHereListeners, { userId });
    void this.kick();
    return { success: true };
  }

  /** Turn off: local at once (even offline), then the server deletes the online copy. */
  async turnOff(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    // BACKLOG-4263 PR-6 (plan §7): a best-effort last pull, so changes from AI apps or other devices reach this
    // computer before the online copy goes. At most TURN_OFF_PULL_MS; it never blocks or fails the turn-off.
    const pulled = await this.lastPullBeforeTurnOff();
    // BACKLOG-4263 P2 (plan §2.5, §11.2): that pass found another computer active. This computer cannot turn the
    // account off; nothing here is changed (its records, marks and queued todo changes stay).
    if (pulled?.outcome === "other_computer") return { success: false, error: "computer_not_active" };
    const db = this.deps.db();
    const ref = this.deps.projectRef as string;
    store.disableForUser(db, ref, userId, true, this.now());
    this.emitDeferred(this.localOffListeners, { scope: "user", userId, cause: "turn_off" });
    await this.stopPassAndForget(userId);
    const res = await (this.runner as CloudSyncRunner).settleOwedTurnOff(userId);
    if (res.kind === "ok") {
      this.refreshSchedule();
      return { success: true };
    }
    // BACKLOG-4263 P2 (plan §2.5): another computer became active first. Nothing online was deleted; the owed
    // turn-off is dropped and this computer stays off.
    if (res.kind === "refused" && res.code === "computer_not_active") {
      store.dropOwedTurnOff(db, ref, userId);
      this.runner?.turnOffDropped.add(userId);
      this.refreshSchedule();
      return { success: false, error: "computer_not_active" };
    }
    this.refreshSchedule();
    if (res.kind === "transport") return { success: true, pendingOnline: true };
    return { success: false, error: res.code, pendingOnline: true };
  }

  /** The last pull's summary, or null (not run, failed, or past the time limit). */
  private async lastPullBeforeTurnOff(): Promise<PassSummary | null> {
    if (!this.runner || this.timer === null || !this.deps.isOnline()) return null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const limit = new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), this.deps.turnOffPullMs ?? TURN_OFF_PULL_MS);
      (timer as { unref?: () => void }).unref?.();
    });
    try {
      return await Promise.race([this.kick().then((s) => s, () => null), limit]);
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  /**
   * Stops the running pass, waits for its in-flight call, then forgets any sync
   * record that call wrote after the local turn-off cleared them.
   */
  private async stopPassAndForget(userId: string): Promise<void> {
    await this.waitForPass();
    store.clearUserSyncState(this.deps.db(), this.deps.projectRef as string, userId);
  }

  private async waitForPass(): Promise<void> {
    // Stop a running pass before its next call, and wait for it.
    if (this.runner) {
      this.runner.requestStop();
      await this.runner.whenIdle();
    }
  }

  /** D1: no turn-on while the online copy of a turn-off is still to be deleted. */
  private turnOffOwed(userId: string): boolean {
    return !!store.getSettings(this.deps.db(), this.deps.projectRef as string, userId)?.turn_off_owed_at;
  }

  /**
   * "Saved online but not on this computer": deletes this install's online deals
   * that this database has no record of uploading. Main lists them again here;
   * the renderer sends no ids. Runs inside the pass lock.
   */
  async deleteOnlineNotHere(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId || !this.runner) return { success: false, error: "signed_out" };
    const r = await this.runner.deleteOrphans(userId, this.ensureInstallId());
    return r.ok ? { success: true } : { success: false, error: r.code };
  }

  /**
   * BACKLOG-4263 PR-4b (D2): "Save this computer's deals again" after this computer's online copy was removed
   * from another computer. Only this user is affected; nothing is sent without this call.
   */
  async reclaimInstall(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId || !this.runner) return { success: false, error: "signed_out" };
    // SR2: only a user whose stop is recorded reclaims (otherwise this user's records would be forgotten for nothing).
    if (!todoStore.installRemovedAt(this.deps.db(), this.deps.projectRef as string, userId)) return { success: false, error: "not_stopped" };
    const r = await this.runner.reclaimInstall(userId, this.ensureInstallId());
    if (!r.ok) return { success: false, error: r.code };
    this.refreshSchedule();
    this.emitBackOffReset();
    await this.kick();
    return { success: true };
  }

  /** BACKLOG-4263 PR-4c: this user's deals deleted on this computer and still restorable here. Local only. */
  async listRemovedDeals(): Promise<CloudSyncRemovedDeal[]> {
    const userId = await this.actingUser();
    if (!userId) return [];
    const now = this.now().getTime();
    return archive
      .listArchivedDeals(this.deps.db(), userId)
      .filter((d) => Date.parse(d.restorableUntil) > now)
      .map((d) => ({
        transactionId: d.transactionId,
        propertyAddress: d.propertyAddress,
        removedAt: d.archivedAt,
        restorableUntil: d.restorableUntil,
        deleting: d.deleting,
      }));
  }

  /** BACKLOG-4263 PR-4c (plan §14 F5): restore one of them here; the next pass un-removes it online. */
  async restoreDeal(transactionId: string): Promise<CloudSyncRestoreResult> {
    const userId = await this.actingUser();
    if (!userId || !this.runner) return { success: false, error: "signed_out" };
    const r = await this.runner.restoreDeal(userId, transactionId);
    if (!r.ok) return { success: false, error: r.code };
    void this.kick();
    return { success: true, skippedLinks: r.skippedTotal, otherDealAtAddress: r.otherDealAtAddress };
  }

  /** BACKLOG-4263 PR-4c (Q8): erase one of them now: online first, then here. */
  async deleteDealForGood(transactionId: string): Promise<CloudSyncDeleteForGoodResult> {
    const userId = await this.actingUser();
    if (!userId || !this.runner) return { success: false, error: "signed_out" };
    const r = await this.runner.deleteDealForGood(userId, transactionId);
    if (!r.ok) return { success: false, error: r.code };
    // Still owed (offline, or this computer's removal of the deal not sent yet): the next pass finishes it.
    if (r.status === "pending") void this.kick();
    return { success: true, status: r.status };
  }

  /** Deletes the online copies of other installs idle for 30+ days. Main lists them again here. */
  async deleteOldInstalls(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    const read = parseState(await this.deps.client.getState());
    if (read.kind !== "state" || read.state.userId !== userId) return { success: false, error: "unknown" };
    // BACKLOG-4263 P2 (P1 review N5): never from a computer that is not the active one.
    if (otherComputerActive(read.state, this.ensureInstallId())) return { success: false, error: "computer_not_active" };
    const list = await this.listOldInstalls(userId, read.state);
    if (!list) return { success: false, error: "unknown" };
    for (const i of list) {
      const res = await this.deps.client.deleteInstall(userId, i.installId);
      if (res.kind !== "ok") return { success: false, error: res.code };
    }
    return { success: true };
  }

  /** Forgets the other Keepr Cloud's local rows. No call to either cloud. */
  async forgetOtherProject(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    store.forgetOtherProjects(this.deps.db(), this.deps.projectRef as string);
    this.refreshSchedule();
    // BACKLOG-4274 should-fix 6: no pass outcome follows this, so the back-off is told directly.
    this.emitBackOffReset();
    return { success: true };
  }

  async retry(): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    this.failedPasses = 0;
    this.refreshSchedule();
    this.emitBackOffReset();
    await this.kick();
    return { success: true };
  }

  async openAiApps(): Promise<CloudSyncResult> {
    const ok = await this.deps.openAiApps();
    return ok ? { success: true } : { success: false, error: "portal_unavailable" };
  }

  // ------------------------------------------------------------ AI apps (BACKLOG-4285)

  /** The last metadata read, per user; polls reuse it (one read per Settings open and per "Open <app>"). */
  private aiProbe: { userId: string; probe: ServiceProbe } | null = null;

  private aiAppsDeps() {
    return {
      client: this.deps.client,
      fetch: this.deps.aiAppsFetch,
      portalOrigin: this.deps.portalOrigin,
      openExternal: this.deps.openExternal,
      log: this.deps.log,
    };
  }

  async aiAppsStatus(refreshAddress: boolean): Promise<AiAppsStatus> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out", service: "unreachable", address: null, connected: null };
    const deps = this.aiAppsDeps();
    const held = this.aiProbe && this.aiProbe.userId === userId && this.aiProbe.probe.service !== "unreachable" ? this.aiProbe.probe : null;
    const probe = !refreshAddress && held ? held : await probeService(deps);
    this.aiProbe = { userId, probe };
    return aiAppsStatus(deps, probe);
  }

  async aiAppsDisconnect(app: AiAppId): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    return disconnectAiApp(this.aiAppsDeps(), app);
  }

  async aiAppsOpen(app: AiAppId): Promise<CloudSyncResult> {
    const userId = await this.actingUser();
    if (!userId) return { success: false, error: "signed_out" };
    return openAiApp(this.aiAppsDeps(), app);
  }
}
