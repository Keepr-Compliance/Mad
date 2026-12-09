/**
 * BACKLOG-4274 (L3b): the lock decisions a browser sign-in makes, read ONCE.
 *
 * `handleDeepLinkCallback` (main.ts) calls `beginSignInCallback()` as its
 * first statement. The returned object holds the lock state as it was at that
 * moment, and every lock decision the callback makes is a method on it:
 *   - the legacy (token-in-URL) format is refused while locked;
 *   - check 1: the account named in the incoming access token, before
 *     `noteSignIn` / `setSession`;
 *   - the snapshot of the locked account's cloud session;
 *   - check 2: the verified account, before provisioning and the save;
 *   - the save keeps the stored session readable on failure while locked;
 *   - check 3: the verified account, before `setPendingDeepLinkUser`;
 *   - a sign-in made while locked ends at `finishLockedSignIn`.
 * The lock is never read again during the callback, so a lock set or cleared
 * while a callback runs does not change what that callback does.
 *
 * Check 4 (`system:initialize-secure-storage`, the deferred sign-in drain)
 * reads the lock once itself and calls `refuseLockedSignIn` with it.
 *
 * Same account = the user id. The incoming id is the access token's `sub`
 * (check 1) or the id `setSession` verified (checks 2 and 3; the pending
 * user's id for check 4). It must equal the stored user's `id` or `oauth_id`.
 * E-mail addresses are not compared.
 */
import type { User } from "../../types/models";
import { isWindowLocked } from "./lockState";
import {
  lockedAccount,
  snapshotLockedSdkSession,
  type IncomingAccount,
  type SdkSnapshot,
  type UnlockRefusal,
} from "./unlockSignIn";

export type { IncomingAccount, UnlockRefusal };

/** The parts of the stored account the decision reads. */
export type StoredAccount = Pick<User, "id" | "oauth_id">;

/** Whether `incomingId` is the stored account: equal to its `id` or its `oauth_id`. */
export function isLockedAccount(stored: StoredAccount, incomingId: unknown): boolean {
  if (typeof incomingId !== "string" || incomingId.length === 0) return false;
  return stored.id === incomingId || stored.oauth_id === incomingId;
}

/**
 * The decision. null = go on. Not locked: always null. Locked: null only for
 * the stored account with the database open.
 */
export function decideLockedSignIn(input: {
  locked: boolean;
  stored: StoredAccount | null;
  incoming: IncomingAccount | null;
  databaseOpen: boolean;
}): UnlockRefusal | null {
  if (input.locked !== false) {
    if (!input.stored) return "account_unknown";
    if (!input.incoming || !isLockedAccount(input.stored, input.incoming.id)) return "other_account";
    if (input.databaseOpen !== true) return "database_closed";
  }
  return null;
}

/**
 * The decision with the stored account read from session.json. Reads nothing
 * when `locked` is false. A stored account that cannot be read (`lockedAccount`
 * answers null on any failure) refuses.
 */
export async function refuseLockedSignIn(
  locked: boolean,
  incoming: IncomingAccount | null,
  opts: { databaseOpen?: boolean } = {},
): Promise<UnlockRefusal | null> {
  if (locked === false) return null;
  const stored = await lockedAccount();
  return decideLockedSignIn({ locked: true, stored, incoming, databaseOpen: opts.databaseOpen !== false });
}

export interface SignInCallbackLock {
  /** The lock state when the callback began. */
  readonly locked: boolean;
  /** Whether the legacy (token-in-URL) callback format is refused. */
  refusesLegacyFormat(): boolean;
  /** Checks 1-3. null = go on. */
  refuse(incoming: IncomingAccount | null, opts?: { databaseOpen?: boolean }): Promise<UnlockRefusal | null>;
  /** The locked account's cloud session, so a refused sign-in can put it back. null when not locked. */
  snapshotSdkSession(): Promise<SdkSnapshot | null>;
  /** `saveSignInSession`'s `keepPreviousFileOnFailure`. */
  keepPreviousFileOnFailure(): boolean;
  /** Marks the callback finished (idempotent). */
  end(): void;
}

/** Start time of each running sign-in callback (milliseconds, `Date.now()`). */
const running = new Set<{ startedAt: number }>();

/**
 * How many sign-in callbacks are running now. With `maxAgeMs`, only those that
 * began no more than `maxAgeMs` ago: a callback that has run longer than that
 * is not counted (a hung one does not hold anything up for ever).
 */
export function signInCallbacksInFlight(maxAgeMs?: number): number {
  if (maxAgeMs === undefined) return running.size;
  const now = Date.now();
  let young = 0;
  for (const entry of running) if (now - entry.startedAt <= maxAgeMs) young += 1;
  return young;
}

/** Read the lock once, for one sign-in callback. Call `end()` when the callback returns. */
export function beginSignInCallback(): SignInCallbackLock {
  const locked = isWindowLocked() === true;
  let ended = false;
  const entry = { startedAt: Date.now() };
  running.add(entry);
  return Object.freeze({
    locked,
    refusesLegacyFormat: () => locked,
    refuse: (incoming: IncomingAccount | null, opts: { databaseOpen?: boolean } = {}) =>
      refuseLockedSignIn(locked, incoming, opts),
    snapshotSdkSession: () => (locked ? snapshotLockedSdkSession() : Promise.resolve(null)),
    keepPreviousFileOnFailure: () => locked,
    end: () => {
      if (ended) return;
      ended = true;
      running.delete(entry);
    },
  });
}
