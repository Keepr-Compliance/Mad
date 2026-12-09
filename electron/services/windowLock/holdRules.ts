/**
 * BACKLOG-4274 (L2a): who gets the window lock instead of a sign-out, and when.
 *
 * "Hold" = a Mac, and Keepr Cloud on here for the signed-in user. A hold
 * session is LOCKED after 30 minutes without input and 24 hours after the last
 * sign-in; every other session keeps today's sign-out, unchanged.
 *
 * Whether Keepr Cloud is on here is read from the same place the background
 * scheduler's gate reads it: the session user's own `cloud_sync_settings` row
 * (`sessionUserRow` + `cloudOnHereRow`, backgroundSyncGate.ts). The reader is
 * installed by the cloud sync engine (`installCloudSync`), which owns the
 * project reference. No reader installed (not yet, or the engine failed to
 * install this launch) and a read that cannot answer (quitting, database
 * closed, a failed read) both answer null; then the flag stored in
 * session.json decides (an unknown read leaves the flag as it is).
 *
 * The rules here are pure (no I/O); `holdTriggers.ts` applies them.
 */

export const HOLD_IDLE_MS = 30 * 60 * 1000;
export const HOLD_DAY_MS = 24 * 60 * 60 * 1000;
/** A clock set back by more than this, or a sign-in time this far in the future, locks. */
export const HOLD_CLOCK_SKEW_MS = 5 * 60 * 1000;
/** The last-input time is written to session.json at most this often. */
export const LAST_INPUT_PERSIST_MS = 5 * 60 * 1000;

export type HoldLockReason = "idle" | "day";

/** Answers true (on), false (off), or null (cannot tell now). */
export type CloudOnHereReader = (userId: string) => boolean | null;

let reader: CloudOnHereReader | null = null;
/** BACKLOG-4274 (L2b): the last definite answer per user in this process (memory only). */
const lastDefinite = new Map<string, boolean>();

/** Installed once by the cloud sync engine. */
export function installCloudOnHereReader(next: CloudOnHereReader): void {
  reader = next;
}

/** Test seam. */
export function resetCloudOnHereReaderForTests(): void {
  reader = null;
  lastDefinite.clear();
}

/**
 * BACKLOG-4274 (L2b): session tokens whose start in THIS process was already
 * decided without the stored hold flag: the flag was first written in this
 * process (a sign-in or unlock save, or the database-ready set site on a file
 * saved before the flag existed). The first hold check does not apply the
 * start rule to them again (that rule is for a session stored by an EARLIER
 * process). Memory only; a restart starts empty.
 */
const startDecidedTokens = new Set<string>();

export function noteHoldStartDecided(token: string | null | undefined): void {
  if (typeof token === "string" && token) startDecidedTokens.add(token);
}

export function holdStartDecided(token: string): boolean {
  return startDecidedTokens.has(token);
}

/** Test seam. */
export function resetHoldStartDecidedForTests(): void {
  startDecidedTokens.clear();
}

/**
 * BACKLOG-4274 (L2b): the last definite answer `cloudOnHereFor` gave for this
 * user in this process, or null when it never gave one. Used only where no
 * stored flag can be read (a sign-in whose session is not saved yet).
 */
export function lastKnownCloudOnHereFor(userId: string): boolean | null {
  const known = lastDefinite.get(userId);
  return known === undefined ? null : known;
}

/** Keepr Cloud on here for this user: true, false, or null when the read cannot answer. Never throws. */
export function cloudOnHereFor(userId: string): boolean | null {
  if (!reader) return null;
  try {
    const answer = reader(userId);
    const definite = answer === true ? true : answer === false ? false : null;
    if (definite !== null) lastDefinite.set(userId, definite);
    return definite;
  } catch {
    return null;
  }
}

/** Whether this session is a hold session. */
export function isHoldSession(input: { platform: string; userId: string; storedFlag: boolean | undefined }): boolean {
  if (input.platform !== "darwin") return false;
  const live = cloudOnHereFor(input.userId);
  if (live === null) return input.storedFlag === true;
  return live;
}

/** The fields of session.json the rules read. */
export interface HoldSessionFields {
  createdAt?: number;
  windowAuthorizedAt?: number;
  lockedAt?: number;
  lockReason?: HoldLockReason;
  lastInputAt?: number;
  backgroundHold?: boolean;
}

/** When the window was last authorized by a sign-in: `windowAuthorizedAt`, else the file's `createdAt`. */
export function authorizedAt(session: HoldSessionFields): number | null {
  const at = typeof session.windowAuthorizedAt === "number" ? session.windowAuthorizedAt : session.createdAt;
  return typeof at === "number" && Number.isFinite(at) ? at : null;
}

/**
 * The 24-hour lock is due when ANY of these is past (each is checked on its
 * own): the row's `expires_at`, the row's `created_at` + 24 h, the last
 * sign-in + 24 h. A missing or unreadable time is due (fail closed), and so is
 * a sign-in time in the future.
 */
export function dayLockDue(input: {
  now: number;
  rowExpiresAt: number | null;
  rowCreatedAt: number | null;
  authorizedAt: number | null;
}): boolean {
  const { now } = input;
  if (input.rowExpiresAt === null || !Number.isFinite(input.rowExpiresAt) || input.rowExpiresAt < now) return true;
  if (input.rowCreatedAt === null || now - input.rowCreatedAt > HOLD_DAY_MS) return true;
  if (input.authorizedAt === null) return true;
  if (input.authorizedAt - now > HOLD_CLOCK_SKEW_MS) return true;
  return now - input.authorizedAt > HOLD_DAY_MS;
}

/**
 * At start (before the window is created), a hold session comes up locked
 * when: it was locked (`lockedAt`), or the last sign-in is more than 24 h ago,
 * unknown or in the future, or the last recorded input is more than 30 min
 * ago or unknown. Returns the reason, or null to start unlocked.
 */
export function startLockReason(session: HoldSessionFields, now: number): HoldLockReason | null {
  if (typeof session.lockedAt === "number") return session.lockReason === "day" ? "day" : "idle";
  const auth = authorizedAt(session);
  if (auth === null || auth - now > HOLD_CLOCK_SKEW_MS || now - auth > HOLD_DAY_MS) return "day";
  const input = session.lastInputAt;
  if (typeof input !== "number" || !Number.isFinite(input) || input - now > HOLD_CLOCK_SKEW_MS || now - input > HOLD_IDLE_MS) {
    return "idle";
  }
  return null;
}
