// ============================================
// CACHED EMAIL WINDOW BOUNDS (BACKLOG-3056)
//
// The two ends of what a user already has cached locally, read in one pass:
//
//   newest -> the incremental high-water mark. `precacheEmails` starts an
//             ordinary run here so a re-cache does not re-download the window
//             it already holds.
//   oldest -> the floor of what is cached. When the user WIDENS the Email
//             History setting, `cacheSinceDate` drops below this value and the
//             span between them is mail the app has never fetched and — before
//             BACKLOG-3056 — never would have: the high-water clamp only ever
//             moves the fetch start forward, so widening the window changed
//             nothing and the run still reported success.
//
// Both ends come from ONE query because they are read at the same moment for
// the same decision, and two round trips could disagree if a write landed
// between them.
//
// WHY THIS LIVES IN `db/`
// The SQL-boundary rule (BACKLOG-2959) is that SQL TEXT is defined only under
// `electron/services/db/**`. The `MAX(sent_at)` half of this query was inlined
// in `emailSyncService.ts`; adding a second inline aggregate there would have
// deepened an existing exception. It moves here instead.
//
// NULL `sent_at` ROWS ARE INVISIBLE TO BOTH BOUNDS, by SQLite's aggregate rule
// (MIN/MAX skip NULLs). That is the behaviour we want: a row with no send time
// cannot tell us anything about where the cached window starts or ends, and
// letting one collapse `oldest` to NULL would silently disable the backfill.
// ============================================

import { dbGet } from "./core/dbConnection";
import { sql } from "./core/sqlText";

export interface CachedEmailBounds {
  /** ISO timestamp of the OLDEST cached email, or null when nothing is cached. */
  oldest: string | null;
  /** ISO timestamp of the NEWEST cached email, or null when nothing is cached. */
  newest: string | null;
}

/**
 * Both bounds in one statement.
 *
 * Exported so its pin asserts the TEXT THIS MODULE EXECUTES rather than a copy
 * of it: a test holding its own duplicate of this SQL keeps passing after the
 * production string drifts. The `dbGet`-backed function binds through the
 * module singleton and is not drivable from the db/ suites, so the string is
 * the only honest seam — the same one `LATEST_SENT_AT_SQL` was pinned through
 * before BACKLOG-3056 subsumed it into this MIN/MAX pair.
 */
export const CACHED_EMAIL_SENT_AT_BOUNDS_SQL =
  sql`SELECT MIN(sent_at) as oldest, MAX(sent_at) as newest FROM emails WHERE user_id = ?`;

/**
 * The oldest and newest `sent_at` across a user's cached emails.
 *
 * Returns `{ oldest: null, newest: null }` for an empty cache — and also when
 * the caller's `dbGet` yields no row at all, which is why the row is treated as
 * optional rather than asserted: an aggregate always returns one row against a
 * real database, but a caller may be running against a stub.
 */
export function getCachedEmailSentAtBounds(userId: string): CachedEmailBounds {
  const row = dbGet<{ oldest: string | null; newest: string | null }>(
    CACHED_EMAIL_SENT_AT_BOUNDS_SQL,
    [userId],
  );
  return { oldest: row?.oldest ?? null, newest: row?.newest ?? null };
}

// ============================================
// BACKLOG-4274 P4 — THE INCREMENTAL SEED, PER MAILBOX ACCOUNT, ON RECEIPT TIME
//
// `getCachedEmailSentAtBounds` above stays byte-identical: the backfill decision
// and `reviewStateService` still read it. The incremental START no longer does,
// for three traced reasons:
//
//   - it is per USER, so a mailbox that stalled while the other kept syncing
//     restarts at the other mailbox's newest and its own gap is never asked for;
//   - `sent_at` is the SENDER's clock, while both provider queries filter on
//     RECEIPT time — one message from a sender whose clock reads 2099 moved the
//     start into the future and stopped every incremental fetch;
//   - account, not provider: a reconnect gets a new `oauth_tokens.id`.
//
// `COALESCE(received_at, sent_at)`: rows written before BACKLOG-2512 carry no
// receipt time. Values AFTER NOW are ignored, not clamped — clamping would move
// the start to now and skip everything between the real newest row and now.
// `strftime`/`julianday` normalise mixed text formats; an unparseable value is
// NULL there and drops out of both the filter and the MAX.
// ============================================

export const CACHED_EMAIL_NEWEST_RECEIPT_FOR_ACCOUNT_SQL = sql`SELECT MAX(strftime('%Y-%m-%dT%H:%M:%fZ', COALESCE(received_at, sent_at))) AS newest_receipt
  FROM emails
  WHERE user_id = ? AND account_id = ?
    AND julianday(COALESCE(received_at, sent_at)) <= julianday(?)`;

/**
 * The newest receipt time (ISO, UTC) cached for one mailbox account, ignoring
 * values later than `nowIso`. Null when the account has no usable row.
 */
export function getNewestCachedReceiptForAccount(
  userId: string,
  accountId: string,
  nowIso: string,
): string | null {
  const row = dbGet<{ newest_receipt: string | null }>(
    CACHED_EMAIL_NEWEST_RECEIPT_FOR_ACCOUNT_SQL,
    [userId, accountId, nowIso],
  );
  return row?.newest_receipt ?? null;
}

/**
 * The same newest receipt over every row this user holds for one provider,
 * whatever its account id (an older token id, or none). It only BACKS a mark
 * an account already earned (the mark is never later than it); it never sets
 * a start on its own, so a different mailbox of the same provider is not
 * started from another mailbox's newest row.
 */
export const CACHED_EMAIL_NEWEST_RECEIPT_FOR_SOURCE_SQL = sql`SELECT MAX(strftime('%Y-%m-%dT%H:%M:%fZ', COALESCE(received_at, sent_at))) AS newest_receipt
  FROM emails
  WHERE user_id = ? AND source = ?
    AND julianday(COALESCE(received_at, sent_at)) <= julianday(?)`;

export function getNewestCachedReceiptForSource(
  userId: string,
  source: "outlook" | "gmail",
  nowIso: string,
): string | null {
  const row = dbGet<{ newest_receipt: string | null }>(
    CACHED_EMAIL_NEWEST_RECEIPT_FOR_SOURCE_SQL,
    [userId, source, nowIso],
  );
  return row?.newest_receipt ?? null;
}
