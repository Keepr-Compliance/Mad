/**
 * BACKLOG-4274: BackgroundSyncScheduler — the one owner of the background cadence (plan B1).
 *
 * Main process. Constructed in installCloudSync beside the CloudSyncService. The constructor schedules nothing.
 *
 * Gate (backgroundSyncGate.ts): every path below runs only while S-RUN is true, and the upload interval and the
 * back-off act only while S-ON is true (MF3). With Keepr Cloud off for the signed-in user nothing here starts a
 * timer, calls a port, or logs a [BackgroundSync] line; the upload interval is held at the default 60 s.
 *
 * One check tick (self-rescheduling setTimeout, never two at once), inside ImportLock.runBackground:
 *   1. texts check (fast path; or the full walk at the first check after the database opens, on wake, every
 *      60 min, when the last full walk was another user's, or when the check asks for one). A full walk that
 *      completes, returns skipped === null without completing (failed), or throws is recorded; cancelled or busy keeps
 *      it due. A fast tick's filled page or held row moves the next walk up, except within 60 min after this
 *      user's failed walk (S2);
 *   2. email check, when its own cadence is due (emailMinutes = max(checkMinutes, 5)) or its own full walk is due.
 *      Email keeps its own "full due" (first check, wake, every 60 min, when the last was another user's), cleared
 *      only when an email check run in full mode returns skipped === null or throws (a failed walk). A texts walk
 *      kept due by "busy" never drags email into full mode (2b);
 *   3. link, in the same held run and with its signal (MF4): the full link after a completed full walk
 *      (unconditionally, C-LINK-4) or when a full link is owed for the user; otherwise the scoped link for the
 *      stored rows;
 *   4. after the run, if anything was stored or linked: an upload kick.
 *
 * "Full link owed" (per user, in memory) is set whenever stored rows were not certainly linked, and cleared by a full
 * link that ran to its end (aborted === false). One that ran to its end with failures (pairsAborted > 0 or
 * failed === true), or that threw, logs one count-only warning and is retried by the next hourly full walk's full
 * link, not every tick. See handover ACID notes.
 */
import { PASS_INTERVAL_MS } from "../cloudSync/cloudSyncService";
import type { SettingsRow } from "../db/cloudSyncDbService";
import { backgroundSyncGate } from "./backgroundSyncGate";
import {
  emailMinutes,
  noteBackgroundSyncChange,
  backgroundSyncChangeCount,
  parseBackgroundSyncSettings,
  type BackgroundSyncSettings,
  type SettingsHandOff,
  type SettingsResolution,
} from "./backgroundSyncSettings";
import type { ImportLock } from "./importLock";
import type {
  CloudSyncLocalOffEvent,
  EmailCheck,
  EmailCheckResult,
  EmailWalkSummary,
  GateState,
  Linker,
  ObservedOutcome,
  PassOutcomeEvent,
  StoredRows,
  TextsCheck,
  TextsCheckResult,
  TextsWalkSummary,
  UploadControl,
} from "./ports";
import type { InteractiveWalkDetail, InteractiveWalkPort, WalkLane } from "./interactiveWalkPort";

const MINUTE = 60_000;
/** The full walk runs at least this often (plan B1). */
export const FULL_WALK_EVERY_MS = 60 * MINUTE;
/** The back-off's ceiling (plan B5: 1 → 2 → 4 → 8 → 15 min). */
export const BACKOFF_CAP_MS = 15 * MINUTE;

/**
 * BACKLOG-4274 P5a (menu-bar icon): what the menu reads. `settings` is the resolved settings of the session user, or
 * null. `lastCheckedAt` is when this user's last check tick finished, `lastOutcome` the last upload pass outcome seen
 * while this user was the session user; both are null for any other user. In memory only.
 */
export interface SchedulerStatus {
  gate: GateState;
  settings: BackgroundSyncSettings | null;
  lastCheckedAt: number | null;
  lastOutcome: ObservedOutcome | "thrown" | null;
}

/** The answer to checkNow(): a tick was started, or why not. */
export type CheckNowResult = { started: true } | { started: false; reason: "not_running" | "busy" | "stopped" };

export interface SchedulerLog {
  info(message: string, meta?: Record<string, unknown>): void;
  warn(message: string, meta?: Record<string, unknown>): void;
}

export interface BackgroundSyncSchedulerDeps {
  platform: string;
  dbReady: () => boolean;
  projectRef: string | null;
  /** The session the cloud sync identity validated (identity.current()). */
  currentSession: () => Promise<{ userId: string } | null>;
  getAuthUserId: () => string | null;
  /** The session user's own settings row (backgroundSyncGate.sessionUserRow). */
  readRow: (userId: string) => Pick<SettingsRow, "enabled" | "local_confirmed_at"> | null;
  /** The local copy of the preferences bag for this user (preferencesMirror.readPreferencesCopy), or null. */
  readSettingsCopy: (userId: string) => Promise<unknown | null>;
  texts: TextsCheck;
  email: EmailCheck;
  linker: Linker;
  upload: UploadControl;
  lock: ImportLock;
  isQuitting: () => boolean;
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (handle: unknown) => void;
  now: () => number;
  log?: SchedulerLog;
}

/** What a pass outcome does to the back-off (plan B5, R2-7). */
export type OutcomeEffect = "reset" | "neutral" | "reevaluate" | "backoff";

/** Exhaustive over PassOutcome (minus "queued", never raised) plus a thrown pass. */
export function outcomeEffect(e: PassOutcomeEvent): OutcomeEffect {
  if (e.kind === "thrown") return "backoff";
  const outcome = e.outcome;
  switch (outcome) {
    case "done":
    case "idle":
      return "reset";
    case "offline":
      // No network call was made; the texts check continues. The email check reports its own offline skip (P4).
      return "neutral";
    case "stopped":
      // A stop request or a session change; the session change re-evaluates the gate on its own.
      return "neutral";
    case "signed_out":
    case "not_enabled":
      return "reevaluate";
    case "other_computer":
    case "update_needed":
    case "paused":
    case "unknown_state":
    case "install_removed":
    case "identity_mismatch":
    case "blocked":
    case "wrong_account":
    case "needs_confirmation":
    case "other_project":
      return "backoff";
    default: {
      const _exhaustive: never = outcome;
      return _exhaustive;
    }
  }
}

/** The upload interval under S-ON: the setting, doubled per refusal, capped at 15 min. */
export function uploadIntervalMs(uploadMinutes: number, refusals: number): number {
  const base = uploadMinutes * MINUTE;
  if (refusals <= 0) return base;
  return Math.min(base * 2 ** refusals, BACKOFF_CAP_MS);
}

/** A signal that aborts when either input aborts. */
function anySignal(a: AbortSignal, b: AbortSignal): AbortSignal {
  const c = new AbortController();
  const abort = () => c.abort();
  if (a.aborted || b.aborted) c.abort();
  else {
    a.addEventListener("abort", abort, { once: true });
    b.addEventListener("abort", abort, { once: true });
  }
  return c.signal;
}

function mergeRows(a: StoredRows, b: StoredRows): StoredRows {
  return { messageIds: [...a.messageIds, ...b.messageIds], emailIds: [...a.emailIds, ...b.emailIds] };
}

const LOG = "[BackgroundSync]";

export class BackgroundSyncScheduler implements InteractiveWalkPort {
  private settings: SettingsResolution = { state: "waiting" };
  private copyReadFor: string | null = null;
  private sessionUserId: string | null = null;
  private gate: GateState = { sOn: false, sRun: false, reason: "db_not_ready" };
  private evalSeq = 0;
  private refusals = 0;
  private pausedByOutcome = false;
  private timer: unknown = null;
  private tickRunning = false;
  private tickAbort: AbortController | null = null;
  private stopped = false;
  private nextTickNow = true;
  private fullWalkDue = true;
  private lastFullWalkAt: number | null = null;
  /** Change 4: whose walk lastFullWalkAt is. A walk for another user does not count for this one. */
  private lastFullWalkUser: string | null = null;
  /** 2b: the email check's own full walk, independent of the texts walk. */
  private emailFullDue = true;
  private lastEmailFullAt: number | null = null;
  private lastEmailFullUser: string | null = null;
  private lastEmailAt: number | null = null;
  private appliedIntervalMs: number | null = null;
  private waitingLoggedFor: string | null = null;
  /**
   * BACKLOG-4274 S2 (PR #3681 review): when each user's last texts full walk FAILED (returned without completing,
   * neither cancelled nor busy, or threw). A completed walk removes the entry. In memory.
   */
  private readonly failedWalkAt = new Map<string, number>();
  /** Users whose stored rows may not all be linked: the next tick runs the full link for them. In memory. */
  private readonly fullLinkOwed = new Set<string>();
  /**
   * BACKLOG-4274 PR-C (M8): the last texts / email full walk of a tick, when it COMPLETED: the user, the time it
   * completed, and what it returned. Any full walk that does not complete clears it. Not `lastFullWalkAt`: that is
   * stamped at tick start, is also set by failed walks, and by an adopted interactive walk. In memory.
   */
  private completedTexts: { userId: string; at: number; summary: TextsWalkSummary } | null = null;
  private completedEmail: { userId: string; at: number; summary: EmailWalkSummary } | null = null;
  private readonly gateListeners = new Set<(g: GateState) => void>();
  /** P5a: the status the menu-bar icon reads (written at tick end and in onPassOutcome only). */
  private lastChecked: { userId: string; at: number } | null = null;
  private lastOutcomeSeen: { userId: string | null; outcome: ObservedOutcome | "thrown" } | null = null;
  private readonly statusListeners = new Set<() => void>();

  constructor(private readonly deps: BackgroundSyncSchedulerDeps) {}

  // ------------------------------------------------------------ inputs

  /**
   * Once the database is open: the first evaluation. The first tick (if S-RUN) runs at once, as a full walk.
   * Not a gate: if the database-ready wait gave up, a later session event evaluates the same way.
   */
  start(): Promise<GateState> {
    return this.evaluate();
  }

  /**
   * A session event. A session file save for the SAME user (a token refresh, the preferences copy write) only
   * re-evaluates. A sign-out or another user forgets the settings, the back-off and any read in flight.
   */
  onSessionChanged(change?: { kind: "saved" | "cleared"; userId: string | null }): Promise<GateState> {
    const sameUser = !!change && change.kind === "saved" && change.userId !== null && change.userId === this.sessionUserId;
    if (!sameUser) {
      noteBackgroundSyncChange();
      this.settings = { state: "waiting" };
      this.copyReadFor = null;
      this.resetBackOff();
    }
    return this.evaluate();
  }

  /** A preferences bag for a user (preference handlers; MF5). Another user's bag is dropped. */
  handOffSettings(h: SettingsHandOff): Promise<GateState> | null {
    if (this.sessionUserId !== null && h.userId !== this.sessionUserId) return null;
    const next = parseBackgroundSyncSettings(h.bag);
    const prev = this.settings.state === "resolved" && this.settings.userId === h.userId ? this.settings.settings : null;
    this.settings = { state: "resolved", userId: h.userId, settings: next, source: h.source };
    if (h.source === "write") this.resetBackOff();
    if (prev && prev.checkMinutes !== next.checkMinutes) this.clearTimer();
    return this.evaluate();
  }

  onPassOutcome(e: PassOutcomeEvent): void {
    this.lastOutcomeSeen = { userId: this.sessionUserId, outcome: e.kind === "thrown" ? "thrown" : e.outcome };
    const effect = outcomeEffect(e);
    // MF3: the back-off acts only while S-ON is true.
    if (this.gate.sOn) {
      if (effect === "reset") this.resetBackOff();
      if (effect === "backoff") {
        this.refusals++;
        if (!this.pausedByOutcome) this.deps.log?.info(`${LOG} paused after a refused upload`);
        this.pausedByOutcome = true;
      }
    }
    if (effect !== "neutral") void this.evaluate();
    this.emitStatus();
  }

  onCloudSyncLocalOff(_e: CloudSyncLocalOffEvent): void {
    void this.evaluate();
  }

  /** turnOn, confirm, use this computer, reclaim, retry, forget the other project (should-fix 6). */
  onBackOffReset(): void {
    this.resetBackOff();
    void this.evaluate();
  }

  /** BACKLOG-4273: the upload is backed off after a refused or thrown pass (read-only; resets nothing). */
  uploadBackedOff(): boolean {
    return this.refusals > 0 || this.pausedByOutcome;
  }

  /** powerMonitor resume. The upload kick comes first and never depends on the check's gate (C-WAKE-1). */
  wake(): Promise<GateState> {
    void this.deps.upload.kick();
    this.resetBackOff();
    this.fullWalkDue = true;
    this.emailFullDue = true;
    this.nextTickNow = true;
    this.clearTimer();
    return this.evaluate();
  }

  /** powerMonitor suspend: no check timer while asleep; a run in flight is left to the OS. */
  suspend(): void {
    this.clearTimer();
  }

  /** will-quit: timers cleared, a run in flight is told to stop. No wait. */
  stop(): void {
    this.stopped = true;
    this.clearTimer();
    this.tickAbort?.abort();
  }

  onGateChanged(listener: (g: GateState) => void): () => void {
    this.gateListeners.add(listener);
    return () => this.gateListeners.delete(listener);
  }

  getGate(): GateState {
    return this.gate;
  }

  /**
   * P5a (menu-bar "Check now"): when S-RUN and no tick is running, the pending timer is cleared and one tick runs now.
   * It does not reset the back-off, mark a full walk due, or kick the upload.
   */
  checkNow(): CheckNowResult {
    if (this.stopped || this.deps.isQuitting()) return { started: false, reason: "stopped" };
    if (!this.gate.sRun) return { started: false, reason: "not_running" };
    if (this.tickRunning) return { started: false, reason: "busy" };
    this.clearTimer();
    void this.tick();
    return { started: true };
  }

  /** P5a: the menu-bar icon's status. Values recorded for another user are not returned. */
  getStatus(): SchedulerStatus {
    const userId = this.sessionUserId;
    return {
      gate: this.gate,
      settings: this.resolvedFor(userId),
      lastCheckedAt: this.lastChecked && userId !== null && this.lastChecked.userId === userId ? this.lastChecked.at : null,
      lastOutcome: this.lastOutcomeSeen && userId !== null && this.lastOutcomeSeen.userId === userId ? this.lastOutcomeSeen.outcome : null,
    };
  }

  /** P5a: called at the end of every tick and after every pass outcome. A listener that throws does not stop the others. */
  onStatusChanged(listener: () => void): () => void {
    this.statusListeners.add(listener);
    return () => this.statusListeners.delete(listener);
  }

  private emitStatus(): void {
    for (const l of [...this.statusListeners]) {
      try {
        l();
      } catch {
        /* a listener fault never stops the scheduler */
      }
    }
  }

  /** Tests and diagnostics: users owed a full link. */
  owedUsers(): string[] {
    return [...this.fullLinkOwed];
  }

  // ------------------------------------------------------------ interactive walks (BACKLOG-4274 PR-C)

  /** The gate is S-RUN for this user (should-fix 4: the seed is read only then). */
  runsFor(userId: string): boolean {
    return this.gate.sRun && this.sessionUserId === userId;
  }

  /**
   * M9 A: a person's completed walk counts as this user's scheduler walk. The CALLER decides that the walk
   * qualifies (completed, not cancelled, a delta walk, filters from a successful read, a lease held — see the
   * handlers); this method refuses when the gate is not S-RUN for this user, and for texts when no seed was read.
   * Synchronous and all-or-nothing: the texts mark is set first (the only step that could throw), then every
   * disjunct of the tick's `full` / `emailFull` is satisfied together. Called while the caller holds its lease, so
   * no tick can read the state half-written.
   */
  noteInteractiveWalk(userId: string, lane: WalkLane, startedAt: number, detail: InteractiveWalkDetail): boolean {
    if (!this.runsFor(userId)) return false;
    if (lane === "texts") {
      const adoptWalk = this.deps.texts.adoptWalk;
      // No seed, no mark: clearing the walk with no mark would stop fast ticks until the hourly walk.
      if (detail.seed === undefined || !adoptWalk) return false;
      adoptWalk.call(this.deps.texts, userId, typeof detail.seed === "number" ? detail.seed : 0);
      this.fullWalkDue = false;
      this.lastFullWalkAt = startedAt;
      this.lastFullWalkUser = userId;
      // should-fix 3: a stale failure would otherwise hold off the moved-up walk (S2) for up to an hour.
      this.failedWalkAt.delete(userId);
      // should-fix 2 (C-LINK-4 kept): when the person's run stored rows, its own link ran; when it stored 0,
      // rows from before a crash may still be unlinked, so the next tick runs the full link.
      if (detail.stored === 0) this.fullLinkOwed.add(userId);
    } else {
      this.emailFullDue = false;
      this.lastEmailFullAt = startedAt;
      this.lastEmailFullUser = userId;
      this.lastEmailAt = startedAt;
    }
    this.deps.log?.info(`${LOG} interactive walk counted`, { lane });
    return true;
  }

  /**
   * M8 B: the scheduler's walk that COMPLETED for this user within max(checkMinutes, 5) minutes (inclusive),
   * timing not Off, gate S-RUN for this user. Never waits for a running tick. Consumed: reused at most once.
   */
  reusableWalk(userId: string, lane: "texts"): TextsWalkSummary | null;
  reusableWalk(userId: string, lane: "email"): EmailWalkSummary | null;
  reusableWalk(userId: string, lane: WalkLane): TextsWalkSummary | EmailWalkSummary | null {
    const settings = this.resolvedFor(userId);
    // The Off check is not redundant with the gate: handOffSettings sets `this.settings` at once, but
    // evaluate() awaits the session before it updates `this.gate`, so for that one await the gate still reads
    // S-RUN after timing is set Off. Pinned by launchWalk-4274 "SF3".
    if (!this.runsFor(userId) || !settings || settings.checkMinutes === 0) return null;
    const record = lane === "texts" ? this.completedTexts : this.completedEmail;
    if (!record || record.userId !== userId) return null;
    const age = this.deps.now() - record.at;
    // age < 0: the clock moved back since the walk finished. Not reusable; the caller fetches (the safe side).
    if (age < 0 || age > emailMinutes(settings) * MINUTE) return null;
    if (lane === "texts") this.completedTexts = null;
    else this.completedEmail = null;
    return record.summary;
  }

  // ------------------------------------------------------------ gate

  private resetBackOff(): void {
    this.refusals = 0;
    this.pausedByOutcome = false;
  }

  private clearTimer(): void {
    if (this.timer !== null) this.deps.clearTimeout(this.timer);
    this.timer = null;
  }

  private resolvedFor(userId: string | null): BackgroundSyncSettings | null {
    return this.settings.state === "resolved" && this.settings.userId === userId ? this.settings.settings : null;
  }

  private async evaluate(): Promise<GateState> {
    const seq = ++this.evalSeq;
    let session: { userId: string } | null = null;
    try {
      session = this.deps.dbReady() ? await this.deps.currentSession() : null;
    } catch {
      session = null;
    }
    if (seq !== this.evalSeq) return this.gate;
    const userId = session?.userId ?? null;
    if (userId !== this.sessionUserId) {
      this.sessionUserId = userId;
      this.copyReadFor = null;
    }
    let authUserId: string | null = null;
    let row: Pick<SettingsRow, "enabled" | "local_confirmed_at"> | null = null;
    if (userId !== null) {
      try {
        authUserId = this.deps.getAuthUserId();
      } catch {
        authUserId = null;
      }
      try {
        row = this.deps.projectRef ? this.deps.readRow(userId) : null;
      } catch {
        // The database closed under the read (shutdown): no row, so the gate is false. Never a rejection.
        row = null;
      }
    }
    const gate = backgroundSyncGate({
      platform: this.deps.platform,
      dbReady: this.deps.dbReady(),
      projectRef: this.deps.projectRef,
      sessionUserId: userId,
      authUserId,
      row,
      settings: this.settings,
      pausedByOutcome: this.pausedByOutcome,
    });
    if (!gate.sOn) this.resetBackOff();
    this.applyUploadInterval(gate);
    const changed = gate.sOn !== this.gate.sOn || gate.sRun !== this.gate.sRun || gate.reason !== this.gate.reason;
    this.gate = gate;
    if (changed) {
      for (const l of [...this.gateListeners]) {
        try {
          l(gate);
        } catch {
          /* a listener fault never stops the scheduler */
        }
      }
    }
    if (gate.reason === "waiting_for_settings" && userId !== null) this.readCopyOnce(userId);
    if (!gate.sRun) {
      this.clearTimer();
      // The gate went false mid-tick: the run is told to stop; the tick then links nothing and owes a full link.
      this.tickAbort?.abort();
      return gate;
    }
    this.scheduleNext();
    return gate;
  }

  /** MF3: the setting and the back-off only under S-ON; otherwise the default 60 s, recorded even with no timer. */
  private applyUploadInterval(gate: GateState): void {
    let desired = PASS_INTERVAL_MS;
    if (gate.sOn) {
      const s = this.resolvedFor(this.sessionUserId);
      desired = uploadIntervalMs(s ? s.uploadMinutes : 1, this.refusals);
    }
    if (desired === this.appliedIntervalMs) return;
    this.appliedIntervalMs = desired;
    try {
      this.deps.upload.setPassIntervalMs(desired);
    } catch {
      this.appliedIntervalMs = null;
    }
  }

  /** The start-up hand-off: the local copy, read once per user, applied only while still waiting (MF5). */
  private readCopyOnce(userId: string): void {
    if (this.waitingLoggedFor !== userId) {
      this.waitingLoggedFor = userId;
      this.deps.log?.info(`${LOG} waiting for settings`);
    }
    if (this.copyReadFor === userId) return;
    this.copyReadFor = userId;
    const changesAtRead = backgroundSyncChangeCount();
    void this.deps
      .readSettingsCopy(userId)
      .catch(() => null)
      .then((bag) => {
        if (bag === null || bag === undefined) return;
        if (this.settings.state !== "waiting" || this.sessionUserId !== userId) return;
        if (backgroundSyncChangeCount() !== changesAtRead) return;
        this.settings = { state: "resolved", userId, settings: parseBackgroundSyncSettings(bag), source: "copy" };
        void this.evaluate();
      });
  }

  private scheduleNext(): void {
    if (this.stopped || this.timer !== null || this.tickRunning) return;
    const s = this.resolvedFor(this.sessionUserId);
    if (!s || s.checkMinutes === 0) return;
    const delay = this.nextTickNow ? 0 : s.checkMinutes * MINUTE;
    this.timer = this.deps.setTimeout(() => {
      this.timer = null;
      void this.tick();
    }, delay);
  }

  // ------------------------------------------------------------ tick

  /** S2: this user's last full walk failed less than 60 min before `now`. */
  private walkFailedWithinHour(userId: string, now: number): boolean {
    const at = this.failedWalkAt.get(userId);
    return at !== undefined && now - at < FULL_WALK_EVERY_MS;
  }

  /** Still the same user, still S-RUN, not told to stop. */
  private stillRunning(userId: string, signal: AbortSignal): boolean {
    return !signal.aborted && !this.stopped && this.gate.sRun && this.sessionUserId === userId;
  }

  private async tick(): Promise<void> {
    if (this.stopped || this.tickRunning) return;
    // should-fix 3: once the quit has been let through, no new check starts.
    if (this.deps.isQuitting()) return;
    this.tickRunning = true;
    const tickAbort = new AbortController();
    this.tickAbort = tickAbort;
    try {
      const gate = await this.evaluate();
      if (!gate.sRun || tickAbort.signal.aborted) return;
      const userId = this.sessionUserId;
      const settings = this.resolvedFor(userId);
      // A superseded evaluation returns the previous gate: re-check what this tick needs.
      if (userId === null || settings === null || settings.checkMinutes === 0) return;
      const started = this.deps.now();
      // Change 4: compared here, in the tick, not in evaluate(): a null session lookup for the same user (database not
      // ready, an epoch change) must not cause a walk, and the walk comes at the next regular tick (D7).
      const full =
        this.fullWalkDue ||
        this.lastFullWalkAt === null ||
        started - this.lastFullWalkAt >= FULL_WALK_EVERY_MS ||
        this.lastFullWalkUser !== userId;
      const emailFull =
        this.emailFullDue ||
        this.lastEmailFullAt === null ||
        started - this.lastEmailFullAt >= FULL_WALK_EVERY_MS ||
        this.lastEmailFullUser !== userId;
      const emailDue = emailFull || this.lastEmailAt === null || started - this.lastEmailAt >= emailMinutes(settings) * MINUTE;
      this.nextTickNow = false;
      let stored = 0;
      let linked = 0;
      let ranFull = false;
      // "full" whenever a full walk or a full link may run, so a click aborts it at the next pair (MF4). "email" when
      // only a non-full email step is due: network-bound, so a click aborts it too (Q4). Otherwise "fast" (waited for).
      const kind = full || emailFull || this.fullLinkOwed.has(userId) ? "full" : emailDue ? "email" : "fast";
      const run = await this.deps.lock.runBackground(kind, async (lockSignal) => {
        const signal = anySignal(lockSignal, tickAbort.signal);
        const texts = await this.runCheck(() => this.deps.texts.run(userId, { full, signal }));
        const emailRan = emailDue && !signal.aborted;
        // PR-C (M8): a full walk that completed is recorded with the time it completed; any other full tick
        // (cancelled, busy, failed, thrown) clears the record, so a reuse never stands for an older walk.
        if (full) {
          this.completedTexts =
            texts && texts.ranFullWalk && !texts.cancelled && texts.walkSummary
              ? { userId, at: this.deps.now(), summary: texts.walkSummary }
              : null;
        }
        const email = emailRan ? await this.runCheck(() => this.deps.email.run(userId, { full: emailFull, signal })) : null;
        if (emailRan && emailFull) {
          this.completedEmail =
            email && email.skipped === null && email.walkSummary?.reusable === true
              ? { userId, at: this.deps.now(), summary: email.walkSummary }
              : null;
        }
        if (texts === null) {
          // 2a: a texts check that threw on a full tick is a failed walk, as a failed walk that returns is: the
          // next full walk is the hourly one, not the next tick. On a fast tick nothing changes.
          if (full) {
            this.fullWalkDue = false;
            this.lastFullWalkAt = started;
            this.lastFullWalkUser = userId;
            this.failedWalkAt.set(userId, started);
          }
        } else if (!texts.cancelled && texts.skipped === null) {
          if (full) {
            this.fullWalkDue = false;
            this.lastFullWalkAt = started;
            this.lastFullWalkUser = userId;
            // A full tick that returned without walking (not cancelled, not busy) is a failed walk.
            if (texts.ranFullWalk) this.failedWalkAt.delete(userId);
            else this.failedWalkAt.set(userId, started);
          }
          // Only from a fast tick: a full walk that reported either flag would otherwise run again every tick.
          // S2: and not within 60 min after this user's failed walk — while walks fail, a page that stays full or a
          // new held row would run a walk every second tick; the hourly walk retries.
          if (!full && (texts.batchFilled || texts.heldEscalation) && !this.walkFailedWithinHour(userId, started)) {
            this.fullWalkDue = true;
          }
        }
        if (email && email.skipped === null) this.lastEmailAt = started;
        // 2b: email's full walk is done when a full-mode run completed, or threw (a failed walk: the next one is
        // the hourly one). busy / offline / cancelled keep it due.
        if (emailRan && emailFull && (email === null || email.skipped === null)) {
          this.emailFullDue = false;
          this.lastEmailFullAt = started;
          this.lastEmailFullUser = userId;
        }
        stored = (texts?.stored ?? 0) + (email?.stored ?? 0);
        const rows = mergeRows(texts?.storedRows ?? { messageIds: [], emailIds: [] }, email?.storedRows ?? { messageIds: [], emailIds: [] });
        const walked = !!texts && texts.ranFullWalk && !texts.cancelled;
        ranFull = walked;
        const cancelled = !!texts?.cancelled || email?.skipped === "cancelled";
        if (cancelled || !this.stillRunning(userId, signal)) {
          // (b) the gate went false / (d) a cancelled check: the link is skipped so a click is not held.
          if (stored > 0 || walked) this.fullLinkOwed.add(userId);
          return;
        }
        // C-LINK-4: after a completed full walk the full link is unconditional (rows stored before a crash or quit
        // are found "already present" by the restart's walk, which then stores 0).
        if (walked || this.fullLinkOwed.has(userId)) {
          linked += await this.runFullLink(userId, signal);
        } else if (stored > 0) {
          linked += await this.runScopedLink(userId, rows, signal);
        }
      });
      if (!run.ran) return;
      this.lastChecked = { userId, at: this.deps.now() };
      if ((stored > 0 || linked > 0) && this.stillRunning(userId, tickAbort.signal) && !this.deps.isQuitting()) {
        void this.deps.upload.kick();
      }
      if (stored > 0 || linked > 0 || ranFull) {
        this.deps.log?.info(`${LOG} check`, { full, stored, linked, ms: this.deps.now() - started });
      }
    } catch (error) {
      this.deps.log?.warn(`${LOG} check failed`, { code: error instanceof Error ? error.name : "unknown" });
    } finally {
      if (this.tickAbort === tickAbort) this.tickAbort = null;
      this.tickRunning = false;
      if (!this.stopped && !this.deps.isQuitting()) void this.evaluate();
      this.emitStatus();
    }
  }

  /**
   * A check that throws is logged and treated as storing nothing known. A texts check that throws on a full tick
   * is recorded as a failed walk (2a); rows it stored before the throw are linked by the next full walk's full link.
   */
  private async runCheck<T extends TextsCheckResult | EmailCheckResult>(fn: () => Promise<T>): Promise<T | null> {
    try {
      return await fn();
    } catch (error) {
      this.deps.log?.warn(`${LOG} check step failed`, { code: error instanceof Error ? error.name : "unknown" });
      return null;
    }
  }

  private async runFullLink(userId: string, signal: AbortSignal): Promise<number> {
    try {
      const r = await this.deps.linker.full(userId, signal);
      if (r.aborted === false) {
        // Ran to its end: not owed again. A pair that threw (run A: "0 errors" does not show it) or a failed
        // selection is retried by the next hourly full walk, whose full link always runs; retrying every
        // tick would repeat the same failure. Counts only in the log.
        this.fullLinkOwed.delete(userId);
        const pairsAborted = r.pairsAborted ?? 0;
        if (pairsAborted > 0 || r.failed === true) {
          this.deps.log?.warn(`${LOG} full link incomplete`, { pairsAborted, failed: r.failed === true });
        }
      } else {
        // Stopped (click, gate, quit): rows may be unlinked, so the next tick runs it again.
        this.fullLinkOwed.add(userId);
      }
      return (r.totalEmailsLinked ?? 0) + (r.totalMessagesLinked ?? 0);
    } catch {
      // Change 3: the full linker catches internally, so a throw is unexpected. Handled as `failed: true`: not owed
      // again (a persistent throw would otherwise retry every tick), one count-only warning, and the next hourly
      // full walk's full link retries it.
      this.fullLinkOwed.delete(userId);
      this.deps.log?.warn(`${LOG} full link incomplete`, { pairsAborted: 0, failed: true });
      return 0;
    }
  }

  private async runScopedLink(userId: string, rows: StoredRows, signal: AbortSignal): Promise<number> {
    try {
      const r = await this.deps.linker.scoped(userId, rows, signal);
      // (c) stopped between pairs, (e) a pair whose run threw.
      if (r.aborted || r.pairsNotReached > 0 || r.pairsAborted > 0) this.fullLinkOwed.add(userId);
      return r.emailsLinked + r.messagesLinked;
    } catch {
      // (a) the pair selection failed: nothing was linked.
      this.fullLinkOwed.add(userId);
      return 0;
    }
  }
}
