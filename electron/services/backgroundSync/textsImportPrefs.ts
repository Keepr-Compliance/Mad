/**
 * BACKLOG-4274 P2 (MF2): the texts check's per-user copy of the two preferences
 * it acts on — the import filters (`messageImport.filters`) and the chosen text
 * source (`messages.source`).
 *
 * Why a cache. Resolving the import plan the usual way reads the preferences
 * over the network every time (`importPlanInputs.ts` `loadStoredImportFilters`).
 * A check every minute must not, so the fast path reads this cache, and the
 * hourly full walk refreshes it from the cloud.
 *
 * Why it follows writes. A stale entry is not harmless: "skip attachments" on
 * would still copy attachments, and a switch to iPhone Sync would still import
 * this Mac's Messages. So every preferences read and write for the session user
 * hands its bag here (preferenceHandlers.ts, beside the background sync
 * settings hand-off), and a change counter makes a read that started before a
 * write lose to it.
 *
 * Three states, kept distinct:
 *   no entry                 → nothing is known: the texts check imports nothing (hold).
 *   entry, source undefined  → the person chose no source: the Mac default (on).
 *   entry, filters null      → no stored filters: the resolver's documented defaults.
 *
 * Cleared for every user but the new one when the session is cleared or another
 * user signs in. A same-user "saved" event (sign-in refresh, or the local copy
 * written by a successful preferences read) keeps it.
 *
 * Memory only: nothing here is written to disk, and nothing here imports.
 */
import type { StoredImportFilters } from "../importPlan";
import { onSessionChanged, type SessionChange } from "../authEvents";

export type TextsImportPrefsOrigin = "cloud" | "copy" | "write";

export interface TextsImportPrefs {
  /** `bag.messageImport.filters`, raw (the resolver is the only interpreter), or null. */
  filters: StoredImportFilters | null;
  /** `bag.messages.source` as stored, unvalidated (macMessagesSourcePolicy.ts decides). */
  source: unknown;
  origin: TextsImportPrefsOrigin;
}

export interface TextsImportPrefsHandOff {
  userId: string;
  bag: unknown;
  origin: TextsImportPrefsOrigin;
}

const MESSAGE_IMPORT_KEY = "messageImport";
const MESSAGES_KEY = "messages";

const entries = new Map<string, TextsImportPrefs>();
let changeCount = 0;
const clearedListeners = new Set<(keepUserId: string | null) => void>();

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

/**
 * The two values from a preferences bag. `filters` is read from the same path as
 * `loadStoredImportFilters` (`preferences?.messageImport?.filters ?? null`).
 */
export function textsImportPrefsFromBag(bag: unknown): { filters: StoredImportFilters | null; source: unknown } {
  const b = isPlainObject(bag) ? bag : {};
  const mi = isPlainObject(b[MESSAGE_IMPORT_KEY]) ? (b[MESSAGE_IMPORT_KEY] as Record<string, unknown>) : {};
  const msgs = isPlainObject(b[MESSAGES_KEY]) ? (b[MESSAGES_KEY] as Record<string, unknown>) : {};
  const filters = (mi.filters ?? null) as StoredImportFilters | null;
  return { filters, source: msgs.source };
}

/** Did this partial update name either key the texts check reads. */
export function namesTextsImport(partial: unknown): boolean {
  return (
    isPlainObject(partial) &&
    (Object.prototype.hasOwnProperty.call(partial, MESSAGE_IMPORT_KEY) ||
      Object.prototype.hasOwnProperty.call(partial, MESSAGES_KEY))
  );
}

/**
 * Records the bag for `userId`. The caller has checked that `userId` is the
 * session user and, for a read, that no write happened during it. Never throws.
 */
export function handOffTextsImportPrefs(h: TextsImportPrefsHandOff): void {
  try {
    const { filters, source } = textsImportPrefsFromBag(h.bag);
    entries.set(h.userId, { filters, source, origin: h.origin });
  } catch {
    /* a cache fault never fails a preferences call */
  }
}

/** The cached entry for `userId`, or null when nothing is known. */
export function getTextsImportPrefs(userId: string): TextsImportPrefs | null {
  return entries.get(userId) ?? null;
}

/** A write naming either key, or a session change, happened: a read that started before it is stale. */
export function noteTextsImportChange(): void {
  changeCount++;
}

export function textsImportChangeCount(): number {
  return changeCount;
}

/**
 * Listen for entries being dropped. `keepUserId` is the only user whose state
 * survives (null: none). The texts check drops its per-user mark and held rows
 * for every other user. Returns an unsubscribe.
 */
export function onTextsImportPrefsCleared(listener: (keepUserId: string | null) => void): () => void {
  clearedListeners.add(listener);
  return () => {
    clearedListeners.delete(listener);
  };
}

function dropAllExcept(keepUserId: string | null): void {
  for (const userId of Array.from(entries.keys())) {
    if (userId !== keepUserId) entries.delete(userId);
  }
  for (const l of Array.from(clearedListeners)) {
    try {
      l(keepUserId);
    } catch {
      /* a listener fault never breaks the session change */
    }
  }
}

/** The user the last session event named (null: none yet, or signed out). */
let lastSessionUserId: string | null = null;

/**
 * Session change rule — the scheduler's (`backgroundSyncScheduler.ts`
 * `onSessionChanged`): only a "saved" event for the SAME user as the previous
 * event keeps state (a token refresh, or the preferences-copy write a successful
 * read makes, `sessionService.ts` `saved`). Anything else — "cleared", a "saved"
 * for another user (with or without a "cleared" first), or a "saved" with no
 * user — drops every entry but the new user's and makes a read in flight stale.
 */
export function handleTextsImportSessionChange(change: SessionChange): void {
  const sameUser =
    change.kind === "saved" && change.userId !== null && change.userId === lastSessionUserId;
  lastSessionUserId = change.kind === "saved" ? change.userId : null;
  if (sameUser) return;
  noteTextsImportChange();
  dropAllExcept(change.kind === "saved" ? change.userId : null);
}

let unsubscribeSession: (() => void) | null = null;

/** Subscribes the cache to session changes, once. Called from registerPreferenceHandlers. */
export function installTextsImportPrefsSessionListener(): void {
  if (unsubscribeSession) return;
  unsubscribeSession = onSessionChanged(handleTextsImportSessionChange);
}

export interface WalkReadDeps {
  /** `supabaseService.getPreferences`: throws on a failed read. */
  getPreferences(userId: string): Promise<unknown>;
  /** `readPreferencesCopy`: null when there is no copy for this user. Never throws. */
  readCopy(userId: string): Promise<{ preferences: unknown } | null>;
}

export type WalkReadOutcome = "cloud" | "copy" | "cached" | "none";

/**
 * The full walk's read. Order: the cloud; on failure the local copy; then the
 * cached entry; else nothing — never the defaults.
 *
 * A bag read here is recorded only if no write or session change happened while
 * it was being read (the counter is unchanged). Otherwise the newer value already
 * in the cache wins, and that is what is returned.
 *
 * Returns the entry to use (null: hold, import nothing) and where it came from.
 * Never throws.
 */
export async function readTextsImportPrefsForWalk(
  userId: string,
  deps: WalkReadDeps,
): Promise<{ prefs: TextsImportPrefs | null; outcome: WalkReadOutcome }> {
  const atRead = textsImportChangeCount();
  try {
    const bag = await deps.getPreferences(userId);
    if (textsImportChangeCount() === atRead) {
      handOffTextsImportPrefs({ userId, bag, origin: "cloud" });
      return { prefs: getTextsImportPrefs(userId), outcome: "cloud" };
    }
  } catch {
    let copy: { preferences: unknown } | null = null;
    try {
      copy = await deps.readCopy(userId);
    } catch {
      copy = null;
    }
    if (copy && textsImportChangeCount() === atRead) {
      handOffTextsImportPrefs({ userId, bag: copy.preferences, origin: "copy" });
      return { prefs: getTextsImportPrefs(userId), outcome: "copy" };
    }
  }
  const cached = getTextsImportPrefs(userId);
  return cached ? { prefs: cached, outcome: "cached" } : { prefs: null, outcome: "none" };
}

/** Tests only. Keeps the session subscription (installed once, by registerPreferenceHandlers). */
export function resetTextsImportPrefsForTests(): void {
  entries.clear();
  lastSessionUserId = null;
  clearedListeners.clear();
  changeCount = 0;
}
