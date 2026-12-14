/**
 * BACKLOG-1802 / BACKLOG-4274 — which windows of a mailbox's cache are durably
 * covered, per connected account.
 *
 * One rule for every path that decides whether to ask a provider: the deal
 * auto-sync (`transactionSyncTrigger`) and the contact assignment
 * (`emailSyncService.fetchAndAutoLinkForContact`). A leaf module, so both can
 * import it without an import cycle (`transactionSyncTrigger` imports
 * `emailSyncService`).
 */
import {
  getSyncState,
  resolveMailboxAccountId,
  type EmailSyncStateRow,
  type MailboxProvider,
} from "./db/emailSyncStateService";

/**
 * Overlap added to each delta fetch window to absorb sent/received date skew
 * (design R2). This is NOT the deal's window: until BACKLOG-3910 it borrowed the
 * 30-day post-closing buffer's constant, which that item removed. The overlap
 * keeps its 30 days; the app-layer dedup collapses it.
 */
const DELTA_SKEW_PAD_DAYS = 30;
const BUFFER_MS = DELTA_SKEW_PAD_DAYS * 24 * 60 * 60 * 1000;

export interface AccountPlan {
  provider: MailboxProvider;
  accountId: string;
  state: EmailSyncStateRow | undefined;
}

/** Every connected mailbox account of the user, with its durable coverage row. */
export function connectedAccountPlans(userId: string): AccountPlan[] {
  return (["microsoft", "google"] as MailboxProvider[])
    .map((provider) => {
      const accountId = resolveMailboxAccountId(userId, provider);
      return accountId ? { provider, accountId, state: getSyncState(userId, accountId) } : null;
    })
    .filter((a): a is AccountPlan => a !== null);
}

/**
 * Plan the minimal set of fetch windows across all connected accounts.
 *
 * - If ANY account has never synced (no durable bounds) → one full-window sweep
 *   [reqStart, reqEnd]. This is the fresh-install 69/69 path.
 * - Otherwise plan up to two deltas across the LEAST-covered account:
 *     forward-fill (minNewest .. reqEnd]  when new mail may exist past the cache;
 *     backfill     [reqStart .. maxOldest) when the window predates the cache.
 *   Delta bounds are padded by DELTA_SKEW_PAD_DAYS to absorb sent/received date
 *   skew (design R2); the app-layer dedup collapses the overlap.
 * - Empty result ⇒ the whole-mailbox cache already covers this window.
 */
export function planFetchWindows(
  accounts: AccountPlan[],
  reqStart: Date,
  reqEnd: Date,
): Array<{ after: Date; before: Date }> {
  const boundedTimes = accounts
    .map((a) => {
      const newest = a.state?.newest_cached_at;
      const oldest = a.state?.oldest_cached_at;
      return newest && oldest
        ? { newest: new Date(newest).getTime(), oldest: new Date(oldest).getTime() }
        : null;
    })
    .filter((x): x is { newest: number; oldest: number } => x !== null);

  // At least one account has no durable coverage yet → sweep the full window once.
  if (boundedTimes.length < accounts.length) {
    return [{ after: reqStart, before: reqEnd }];
  }

  const minNewest = Math.min(...boundedTimes.map((b) => b.newest));
  const maxOldest = Math.max(...boundedTimes.map((b) => b.oldest));

  const windows: Array<{ after: Date; before: Date }> = [];

  // Forward-fill: audit window extends past what's cached (new mail / moved end).
  if (reqEnd.getTime() > minNewest) {
    windows.push({ after: new Date(minNewest - BUFFER_MS), before: reqEnd });
  }
  // Backfill-older: audit window predates the oldest cached email (once-only —
  // extend-only bounds make the next call skip this).
  if (reqStart.getTime() < maxOldest) {
    windows.push({ after: reqStart, before: new Date(maxOldest + BUFFER_MS) });
  }

  return windows;
}
