/**
 * BACKLOG-4274 (L2a): the two lock triggers (30 minutes idle, 24 hours after
 * sign-in) for a hold session, the start rule, and the wake check.
 *
 * Where they run (all main process, no window needed):
 * - `enforceHold`: from the once-a-minute idle check and the input heartbeat
 *   (`sessionIdleEnforcer.ts`), before today's sign-out logic. Not hold ->
 *   returns null and today's logic runs unchanged.
 * - `lockIfHoldDue`: from `auth:get-current-user` before it would delete an
 *   expired or idle session, so a hold session is locked there too.
 * - `applyStartWindowLock`: the start rule, run once the database is open
 *   (`installStartLockAtDbReady`, installed with the idle check). Not before
 *   the first window: reading session.json needs the keychain, which the
 *   renderer asks for after its explanation screen. Until the database is
 *   open no session data can be shown; the first session read
 *   (`auth:get-current-user`) runs `lockIfHoldDue`, which locks a stored
 *   lock marker or a passed deadline before it answers.
 * - `installHoldWakeCheck`: on wake from sleep and on the Mac's screen
 *   unlock, a hold check runs at once (a deadline passed while asleep locks
 *   before the window is seen).
 *
 * Activity = what today's idle rule counts (BACKLOG-3833): the window's input
 * heartbeat (`session:user-activity`), the two session checks, person-started
 * busy operations, the Reload click. While locked every one of those requests
 * is refused by the IPC gate, and this module does nothing while locked:
 * input at the lock screen neither unlocks nor postpones anything.
 */
import logService from "../logService";
import sessionService from "../sessionService";
import sessionSecurityService from "../sessionSecurityService";
import { parseDbTimestamp } from "../../utils/dbTimestamp";
import { isWindowLocked } from "./lockState";
import { lockWindow } from "./lockWindow";
import {
  HOLD_CLOCK_SKEW_MS,
  HOLD_DAY_MS,
  HOLD_IDLE_MS,
  LAST_INPUT_PERSIST_MS,
  authorizedAt,
  cloudOnHereFor,
  lastKnownCloudOnHereFor,
  holdStartDecided,
  dayLockDue,
  isHoldSession,
  startLockReason,
  type HoldLockReason,
  type HoldSessionFields,
} from "./holdRules";

export interface HoldRow {
  created_at: string;
  expires_at: string;
}

export interface HoldDeps {
  platform: string;
  now: () => number;
  lock: (reason: HoldLockReason) => Promise<unknown>;
  persist: (updates: Partial<HoldSessionFields>) => Promise<unknown>;
}

const defaultDeps = (): HoldDeps => ({
  platform: process.platform,
  now: () => Date.now(),
  lock: (reason) => lockWindow(reason),
  persist: (updates) => sessionService.updateSession(updates),
});

let lastCheckAt: number | null = null;
let lastInputPersistedAt = 0;

/** Test seam. */
export function resetHoldTriggersForTests(): void {
  lastCheckAt = null;
  lastInputPersistedAt = 0;
}

async function persistQuietly(deps: HoldDeps, updates: Partial<HoldSessionFields>): Promise<void> {
  try {
    await deps.persist(updates);
  } catch (error) {
    void logService.warn("[WindowLock] session flag write failed", "WindowLock", {
      error: error instanceof Error ? error.message : "Unknown error",
    });
  }
}

/**
 * The hold check. Returns "locked" when it locked the window (or it already
 * was), "active" for a hold session that stays open, or null when the session
 * is not a hold session (the caller then runs today's sign-out logic).
 */
export async function enforceHold(
  input: { token: string; userId: string; row: HoldRow; session: HoldSessionFields; recordActivity: boolean },
  deps: HoldDeps = defaultDeps(),
): Promise<"locked" | "active" | null> {
  const hold = isHoldSession({ platform: deps.platform, userId: input.userId, storedFlag: input.session.backgroundHold });
  if (!hold) {
    // Keepr Cloud read as off here: the session is an ordinary one again.
    if (input.session.backgroundHold === true && !isWindowLocked() && cloudOnHereFor(input.userId) === false) {
      await persistQuietly(deps, { backgroundHold: false });
    }
    return null;
  }
  if (isWindowLocked()) return "locked";

  // The stored state, when the in-memory state was lost (a restart whose start read did not answer, a
  // crash): a stored lock marker locks; a stored last input past the idle limit locks in a process that
  // has no activity record for this session yet.
  if (typeof input.session.lockedAt === "number") {
    await deps.lock(input.session.lockReason === "day" ? "day" : "idle");
    return "locked";
  }
  const now = deps.now();
  const day = dayLockDue({
    now,
    rowExpiresAt: parseDbTimestamp(input.row.expires_at)?.getTime() ?? null,
    rowCreatedAt: parseDbTimestamp(input.row.created_at)?.getTime() ?? null,
    authorizedAt: authorizedAt(input.session),
  });
  if (day) {
    await deps.lock("day");
    return "locked";
  }

  // The first check of this session in this process: a stored hold session is held to the start rule
  // (lock marker, last sign-in, last input known and recent), whether or not the start rule ran.
  // BACKLOG-4274 (L2b): a token whose hold flag was first written in this process (sign-in or unlock save,
  // database-ready on an older file) is not a session stored by an earlier process.
  const freshInProcess = sessionSecurityService.getLastActivity(input.token) === null && !holdStartDecided(input.token);
  if (freshInProcess && input.session.backgroundHold === true) {
    const reason = startLockReason(input.session, now);
    if (reason) {
      await deps.lock(reason);
      return "locked";
    }
  }

  const storedInput = input.session.lastInputAt;
  if (
    freshInProcess &&
    typeof storedInput === "number" &&
    now - storedInput > HOLD_IDLE_MS
  ) {
    await deps.lock("idle");
    return "locked";
  }

  const clockWentBack = lastCheckAt !== null && now < lastCheckAt - HOLD_CLOCK_SKEW_MS;
  lastCheckAt = now;
  if (clockWentBack || sessionSecurityService.holdIdleExceeded(input.token)) {
    await deps.lock("idle");
    return "locked";
  }

  const updates: Partial<HoldSessionFields> = {};
  if (input.session.backgroundHold !== true) updates.backgroundHold = true;
  // A hold session with no stored last input (just signed in: a sign-in replaces the file) gets one now,
  // so a restart soon after the sign-in is not read as "input unknown".
  if (typeof input.session.lastInputAt !== "number" && !input.recordActivity) {
    updates.lastInputAt = now;
    lastInputPersistedAt = now;
  }
  if (input.recordActivity) {
    sessionSecurityService.recordActivity(input.token);
    if (now - lastInputPersistedAt >= LAST_INPUT_PERSIST_MS) {
      updates.lastInputAt = now;
      lastInputPersistedAt = now;
    }
  }
  if (Object.keys(updates).length > 0) await persistQuietly(deps, updates);
  return "active";
}

/**
 * For `auth:get-current-user`: a hold session whose 24-hour or idle deadline
 * has passed is locked here instead of being deleted. True when the window is
 * (now) locked; false for anything else (not hold, still open, no row).
 */
export async function lockIfHoldDue(
  session: HoldSessionFields & { sessionToken?: string; user?: { id?: string } },
  readRow: (token: string) => (HoldRow & { user_id: string }) | null,
  deps: HoldDeps = defaultDeps(),
): Promise<boolean> {
  try {
    if (isWindowLocked()) return true;
    const token = session.sessionToken;
    if (!token) return false;
    const row = readRow(token);
    if (!row) return false;
    const result = await enforceHold({ token, userId: row.user_id, row, session, recordActivity: false }, deps);
    return result === "locked";
  } catch {
    // A hold check that fails never opens a stored hold session: it locks (fail closed).
    if (deps.platform === "darwin" && session.backgroundHold === true) {
      try {
        await deps.lock("idle");
      } catch {
        // lockWindow sets the in-memory lock before any step that can fail.
      }
      return true;
    }
    return false;
  }
}

/**
 * For the answers `auth:get-current-user` gives WITHOUT the local session
 * check (database not open yet; an error on the way): a stored hold session
 * that the start rule would lock is locked here, and no user is given out.
 * True when the window is (now) locked. An unreadable or absent file, or a
 * session that is not a stored hold session: false (today's answer).
 */
export async function lockIfStoredHoldLocks(
  deps: HoldDeps & { peek: () => Promise<{ status: string; session?: HoldSessionFields }> } = {
    ...defaultDeps(),
    peek: () => sessionService.peekSession(),
  },
): Promise<boolean> {
  if (isWindowLocked()) return true;
  try {
    if (deps.platform !== "darwin") return false;
    const peek = await deps.peek();
    if (peek.status !== "ok" || !peek.session || peek.session.backgroundHold !== true) return false;
    const reason = startLockReason(peek.session, deps.now());
    if (!reason) return false;
    await deps.lock(reason);
    return true;
  } catch {
    return isWindowLocked();
  }
}

export const START_LOCK_READ_TIMEOUT_MS = 2_000;

/**
 * The start rule, awaited before the first window is created. Reads
 * session.json (no delete, no rewrite) at most START_LOCK_READ_TIMEOUT_MS. A
 * hold session (`backgroundHold` stored, on a Mac) comes up locked by
 * `startLockReason`. No file, an unreadable file, no answer in time, or a
 * session that is not a hold session: starts unlocked, as today. Never throws.
 */
export async function applyStartWindowLock(
  deps: HoldDeps & {
    peek: () => Promise<{ status: string; session?: HoldSessionFields }>;
    timeoutMs?: number;
  } = { ...defaultDeps(), peek: () => sessionService.peekSession() },
): Promise<HoldLockReason | null> {
  try {
    if (deps.platform !== "darwin") return null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const timedOut = new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), deps.timeoutMs ?? START_LOCK_READ_TIMEOUT_MS);
    });
    const read = deps.peek();
    const peek = await Promise.race([read, timedOut]);
    if (timer !== undefined) clearTimeout(timer);
    if (peek === null) {
      // No answer in time: the window is not held up, and the answer is applied when it comes.
      void logService.warn("[WindowLock] start read of the session not answered in time; applied when it answers", "WindowLock");
      void read.then((late) => decideStart(late, deps)).catch(() => undefined);
      return null;
    }
    return await decideStart(peek, deps);
  } catch {
    return null;
  }
}

async function decideStart(
  peek: { status: string; session?: HoldSessionFields },
  deps: HoldDeps,
): Promise<HoldLockReason | null> {
  if (peek.status !== "ok" || !peek.session) return null;
  if (peek.session.backgroundHold !== true) return null;
  const reason = startLockReason(peek.session, deps.now());
  if (reason) {
    void logService.info("[WindowLock] start comes up locked", "WindowLock", { reason });
    await deps.lock(reason);
  }
  return reason;
}

/**
 * Run the start rule once, when the database is open (that is when the
 * session file is first read at start; the open is renderer-driven, so it is
 * polled, as `atRestStartup.scheduleAfterDbReady` does). Installed once; the
 * poll timer never keeps the app alive.
 */
let startInstalled = false;
export const START_LOCK_POLL_MS = 1_000;
export function installStartLockAtDbReady(
  isReady: () => boolean = () =>
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    require("../databaseService").default.isInitialized() === true,
  apply: () => Promise<unknown> = () => applyStartWindowLock(),
  pollMs: number = START_LOCK_POLL_MS,
): void {
  if (startInstalled) return;
  startInstalled = true;
  const check = (): void => {
    let ready = false;
    try {
      ready = isReady();
    } catch {
      ready = false;
    }
    if (ready) {
      void apply().catch(() => undefined);
      return;
    }
    const t = setTimeout(check, pollMs);
    if (typeof t === "object" && t && "unref" in t) t.unref();
  };
  check();
}

/** Test seam. */
export function resetStartLockForTests(): void {
  startInstalled = false;
}

export type StoredLockDecision = "locked" | "not-locked" | "unknown";

/**
 * The production read is `peekPreviousSessionForLockDecision` (never throws: it answers "unreadable").
 * BACKLOG-4274 (L2b): a session service without it throws, which the decision reads as "unknown";
 * production code always has the method.
 */
function readPreviousSession(): Promise<{ status: string; session?: HoldSessionFields }> {
  const svc = sessionService as Partial<typeof sessionService>;
  if (typeof svc.peekPreviousSessionForLockDecision !== "function") {
    return Promise.reject(new Error("stored session read for the lock decision is not available"));
  }
  return svc.peekPreviousSessionForLockDecision();
}

/** BACKLOG-4274 (L2b): the stored-lock decision at database open waits at most this long; then "unknown". */
export const STORED_LOCK_DECISION_TIMEOUT_MS = 2_000;

/**
 * The start rule against the session STORED on disk, read past a pending
 * sign-in's wait (`peekPreviousSessionForLockDecision`). Awaited by the
 * database-open handler (`system:initialize-secure-storage`) before it opens
 * the database and before it drains a pending sign-in. "unknown" when the file
 * cannot be read or the decision failed: the caller drops a pending sign-in
 * and locks (`lockForUndecidedStoredSession`). No file: "not-locked".
 */
export async function applyStoredWindowLockAtDatabaseOpen(
  deps: HoldDeps & {
    peekPrevious: () => Promise<{ status: string; session?: HoldSessionFields }>;
    timeoutMs?: number;
  } = {
    ...defaultDeps(),
    peekPrevious: () => readPreviousSession(),
  },
): Promise<StoredLockDecision> {
  if (isWindowLocked()) return "locked";
  if (deps.platform !== "darwin") return "not-locked";
  const decide = async (): Promise<StoredLockDecision> => {
    const previous = await deps.peekPrevious();
    // A stored file that cannot be read cannot say it is not locked.
    if (previous.status === "unreadable") return isWindowLocked() ? "locked" : "unknown";
    const reason = await decideStart(previous, deps);
    return (reason !== null || isWindowLocked()) ? "locked" : "not-locked";
  };
  // BACKLOG-4274 (L2b): bounded; no answer in time is "unknown" (a lock already set stays "locked").
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timedOut = new Promise<"timeout">((resolve) => {
    timer = setTimeout(() => resolve("timeout"), deps.timeoutMs ?? STORED_LOCK_DECISION_TIMEOUT_MS);
    if (typeof timer === "object" && timer && "unref" in timer) timer.unref();
  });
  try {
    const answer = await Promise.race([decide(), timedOut]);
    if (answer === "timeout") {
      void logService.warn("[WindowLock] stored lock state not decided in time at database open", "WindowLock");
      return isWindowLocked() ? "locked" : "unknown";
    }
    return answer;
  } catch {
    return isWindowLocked() ? "locked" : "unknown";
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

/**
 * A pending sign-in dropped because the stored lock state is unknown: the
 * window locks. With the sign-in's wait still set, the lock screen offers
 * sign-out only; its sign-out removes the unreadable file, and a normal
 * sign-in follows from the sign-in screen.
 */
export async function lockForUndecidedStoredSession(lock: (reason: HoldLockReason) => Promise<unknown> = (r) => lockWindow(r)): Promise<void> {
  try {
    await lock("idle");
  } catch {
    // lockWindow sets the in-memory lock before any step that can fail.
  }
}

/**
 * The hold check while the last sign-in's session is not saved (the
 * awaiting-write flag: every normal read of session.json answers
 * "unreadable"). Decided without the file: the signed-in user is the one the
 * cloud session holds; Keepr Cloud on here is read live (an unknown read is
 * not hold); the idle clock is kept in memory for that user; "last sign-in" is
 * when the wait began (unknown -> locked). The lock shows sign-out only
 * (`lockedSignOutOnly`). Returns null when not hold (the caller answers as
 * today).
 */
export async function enforceHoldWhileSignInUnsaved(
  input: { recordActivity: boolean },
  deps: HoldDeps & { signedInUserId: () => string | null; waitingSince: () => number | null } = {
    ...defaultDeps(),
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    signedInUserId: () => require("../supabaseService").default.getAuthUserId() as string | null,
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    waitingSince: () => require("../sessionFileState").sessionFileAwaitingWriteSince() as number | null,
  },
): Promise<"locked" | "active" | null> {
  if (deps.platform !== "darwin") return null;
  const userId = deps.signedInUserId();
  if (!userId) return null;
  // BACKLOG-4274 (L2b): an unknown read uses the last definite answer for this user in this process;
  // with none known, not hold (non-Cloud users are never locked by a failed read).
  const live = cloudOnHereFor(userId);
  if ((live ?? lastKnownCloudOnHereFor(userId)) !== true) return null;
  if (isWindowLocked()) return "locked";
  const now = deps.now();
  const since = deps.waitingSince();
  if (since === null || since - now > HOLD_CLOCK_SKEW_MS || now - since > HOLD_DAY_MS) {
    await deps.lock("day");
    return "locked";
  }
  const key = `unsaved-sign-in:${userId}`;
  const clockWentBack = lastCheckAt !== null && now < lastCheckAt - HOLD_CLOCK_SKEW_MS;
  lastCheckAt = now;
  if (clockWentBack || sessionSecurityService.holdIdleExceeded(key)) {
    await deps.lock("idle");
    return "locked";
  }
  if (input.recordActivity) sessionSecurityService.recordActivity(key);
  return "active";
}

export interface PowerEvents {
  on(event: "resume" | "unlock-screen", listener: () => void): unknown;
}

let wakeInstalled = false;

/** On wake and on the Mac's screen unlock, run `check` at once. Installed once; never throws. */
export function installHoldWakeCheck(check: () => void, power?: PowerEvents | null): void {
  if (wakeInstalled) return;
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const events = power ?? (require("electron").powerMonitor as PowerEvents | undefined);
    if (!events || typeof events.on !== "function") return;
    events.on("resume", () => check());
    events.on("unlock-screen", () => check());
    wakeInstalled = true;
  } catch {
    // No power events (tests, or not ready): the minute check still runs.
  }
}

/** Test seam. */
export function resetHoldWakeCheckForTests(): void {
  wakeInstalled = false;
}
