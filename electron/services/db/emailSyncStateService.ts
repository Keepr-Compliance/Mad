// ============================================
// EMAIL SYNC STATE SERVICE (BACKLOG-1802, Lifecycle T2)
//
// Per-account state for the email lifecycle. Reads/writes the `email_sync_state`
// table created by the T1 foundation migration (BACKLOG-1801 / v46). This is
// deliberately NOT the T3 `emailCacheService` — that service is the sole writer
// to the `emails`/`email_participants` tables. `email_sync_state` is a different
// table (per-account cursor/phase/bounds), so owning it here does not cross the
// design §3 boundary.
//
// What it powers in T2:
//   - Durable per-account cache bounds (newest_cached_at / oldest_cached_at) so
//     the "is this transaction's window already satisfied?" question is answered
//     from a durable watermark, not a full-table MAX(sent_at) scan.
//   - The once-only backfill rule: once oldest_cached_at reaches back far enough,
//     any transaction whose window starts at/after it needs no further backfill.
//   - phase / failure_count / last_error for per-account health (design §3, item 6).
// ============================================

import { dbGet, dbRun } from "./core/dbConnection";
import { sql } from "./core/sqlText";
import logService from "../logService";

/** oauth_tokens.provider values that own a mailbox. */
export type MailboxProvider = "google" | "microsoft";

export interface EmailSyncStateRow {
  user_id: string;
  account_id: string;
  provider: MailboxProvider;
  phase: "active" | "cleared" | "invalid";
  cursor: string | null;
  newest_cached_at: string | null;
  oldest_cached_at: string | null;
  last_reconciled_at: string | null;
  last_error: string | null;
  failure_count: number;
  created_at: string;
  updated_at: string;
}

/** Later of two ISO timestamps; NULL means "no bound", so the other wins. */
function maxIso(a: string | null | undefined, b: string | null | undefined): string | null {
  if (!a) return b ?? null;
  if (!b) return a;
  return new Date(a).getTime() >= new Date(b).getTime() ? a : b;
}

/** Earlier of two ISO timestamps; NULL means "no bound", so the other wins. */
function minIso(a: string | null | undefined, b: string | null | undefined): string | null {
  if (!a) return b ?? null;
  if (!b) return a;
  return new Date(a).getTime() <= new Date(b).getTime() ? a : b;
}

/**
 * Resolve the per-account identity (oauth_tokens.id) for a user's connected
 * mailbox of the given provider. Returns null when no mailbox is connected for
 * that provider (matches the migration's account_id backfill fallback). The
 * oauth_tokens UNIQUE(user_id, provider, purpose) guarantees at most one row.
 */
export function resolveMailboxAccountId(
  userId: string,
  provider: MailboxProvider,
): string | null {
  const row = dbGet<{ id: string }>(
    sql`SELECT id FROM oauth_tokens WHERE user_id = ? AND provider = ? AND purpose = 'mailbox' LIMIT 1`,
    [userId, provider],
  );
  return row?.id ?? null;
}

/** Read the per-account sync state row, if it exists. */
export function getSyncState(userId: string, accountId: string): EmailSyncStateRow | undefined {
  return dbGet<EmailSyncStateRow>(
    sql`SELECT * FROM email_sync_state WHERE user_id = ? AND account_id = ?`,
    [userId, accountId],
  );
}

/**
 * Ensure a row exists for (user, account). Idempotent — never resurrects a row
 * that a Clear action set to phase='cleared'/'invalid' (INSERT OR IGNORE leaves
 * an existing phase untouched).
 */
export function ensureSyncStateRow(
  userId: string,
  accountId: string,
  provider: MailboxProvider,
): void {
  dbRun(
    sql`INSERT OR IGNORE INTO email_sync_state (user_id, account_id, provider)
     VALUES (?, ?, ?)`,
    [userId, accountId, provider],
  );
}

/**
 * Extend the per-account cached bounds. Bounds only ever GROW: newest advances
 * forward, oldest advances backward. Passing a value that would shrink a bound is
 * a no-op for that bound. This is what makes the once-only backfill rule hold —
 * once oldest_cached_at is pushed back to cover a window, it stays covered.
 */
export function updateCachedBounds(
  userId: string,
  accountId: string,
  provider: MailboxProvider,
  bounds: { newest?: string | null; oldest?: string | null },
): void {
  const existing = getSyncState(userId, accountId);
  const newest = maxIso(existing?.newest_cached_at, bounds.newest);
  const oldest = minIso(existing?.oldest_cached_at, bounds.oldest);

  if (existing) {
    dbRun(
      sql`UPDATE email_sync_state
         SET newest_cached_at = ?, oldest_cached_at = ?, updated_at = CURRENT_TIMESTAMP
       WHERE user_id = ? AND account_id = ?`,
      [newest, oldest, userId, accountId],
    );
  } else {
    dbRun(
      sql`INSERT INTO email_sync_state (user_id, account_id, provider, newest_cached_at, oldest_cached_at)
       VALUES (?, ?, ?, ?, ?)`,
      [userId, accountId, provider, newest, oldest],
    );
  }
}

/**
 * BACKLOG-1831: read the per-account delta cursor. The T1 foundation defined the
 * `email_sync_state.cursor` column (schema.sql:476) but nothing read or wrote it
 * until the shadow delta engine. The content is an opaque string the caller owns
 * — the shadow service stores a JSON map { [folderId]: deltaLink } here.
 */
export function getCursor(userId: string, accountId: string): string | null {
  return getSyncState(userId, accountId)?.cursor ?? null;
}

/**
 * BACKLOG-1831: persist the per-account delta cursor. Plain UPDATE (no provider
 * needed) — the shadow orchestrator calls ensureSyncStateRow() once at run start
 * so the row is guaranteed to exist by the time a folder's cursor is written.
 * (recordSyncSuccess/recordSyncFailure do not rely on that: each creates the
 * row itself in one UPSERT, BACKLOG-2554.) If the row
 * does not exist this is a no-op, which is the audit-safe outcome (we never
 * resurrect a Clear'd row just to store a cursor).
 */
export function setCursor(userId: string, accountId: string, cursor: string): void {
  dbRun(
    sql`UPDATE email_sync_state
        SET cursor = ?, updated_at = CURRENT_TIMESTAMP
      WHERE user_id = ? AND account_id = ?`,
    [cursor, userId, accountId],
  );
}

/**
 * Record a successful sync: clear the error and reset the failure counter.
 *
 * BACKLOG-2554: one UPSERT, so creating the row and clearing it is a single
 * statement. The DO UPDATE arm sets only the error/counter columns — phase,
 * cursor and bounds are left as they are, so a Clear'd row stays Clear'd
 * (same as the INSERT OR IGNORE + UPDATE pair it replaces). Never use
 * INSERT OR REPLACE here: it would reset phase to 'active' and drop the cursor.
 */
export function recordSyncSuccess(
  userId: string,
  accountId: string,
  provider: MailboxProvider,
): void {
  dbRun(
    sql`INSERT INTO email_sync_state (user_id, account_id, provider, last_error, failure_count)
     VALUES (?, ?, ?, NULL, 0)
     ON CONFLICT(user_id, account_id) DO UPDATE SET
       last_error = NULL,
       failure_count = 0,
       updated_at = CURRENT_TIMESTAMP`,
    [userId, accountId, provider],
  );
}

/**
 * Record a sync failure: store the message and increment the failure counter.
 *
 * BACKLOG-2554: one UPSERT (see recordSyncSuccess). A new row starts at
 * failure_count 1; an existing row adds 1 to its own count and keeps its
 * phase, cursor and bounds.
 */
export function recordSyncFailure(
  userId: string,
  accountId: string,
  provider: MailboxProvider,
  error: unknown,
): void {
  const message = error instanceof Error ? error.message : String(error);
  dbRun(
    sql`INSERT INTO email_sync_state (user_id, account_id, provider, last_error, failure_count)
     VALUES (?, ?, ?, ?, 1)
     ON CONFLICT(user_id, account_id) DO UPDATE SET
       last_error = excluded.last_error,
       failure_count = email_sync_state.failure_count + 1,
       updated_at = CURRENT_TIMESTAMP`,
    [userId, accountId, provider, message.slice(0, 500)],
  );
  void logService.warn("[BACKLOG-1802] email_sync_state failure recorded", "EmailSyncState", {
    accountId,
    provider,
    error: message.slice(0, 200),
  });
}

// ============================================
// BACKLOG-4274 P4 — THE PERSISTED COVERAGE MARK (`last_reconciled_at`)
//
// The receipt time up to which a mailbox's incremental round last COMPLETED:
// not cancelled, not truncated at the provider's cap, every row committed. The
// next incremental run starts from it (minus the overlap) instead of from the
// newest stored row, which any writer — a provider search, a deal sync — can
// move without having fetched the mail in between.
//
// INSERT OR UPDATE. An account with no row gets one holding only the mark,
// so the mark survives a restart for every connected account. Such a row has
// no bounds, no failure, no error and no cursor; `EMAIL_SYNC_FLOOR_SQL`
// (auditCoverageSql.ts) leaves exactly that shape out, so audit coverage
// (`auditCoverageService.ts` getEmailFloor) is what it would be with no row,
// and the deal path's planner already reads a row without bounds as no row
// (`transactionSyncTrigger.ts` planFetchWindows).
//
// ONLY FORWARD. The comparison is on `julianday`, so a value in another text
// format cannot read as newer or older than it is. Written in its own statement
// AFTER the round's store transaction committed: a crash between the two
// leaves an older mark, which re-reads already-stored rows (deduplicated).
// ============================================

export const ADVANCE_RECONCILED_MARK_SQL = sql`INSERT INTO email_sync_state (user_id, account_id, provider, last_reconciled_at)
VALUES (?, ?, ?, ?)
ON CONFLICT(user_id, account_id) DO UPDATE
   SET last_reconciled_at = excluded.last_reconciled_at, updated_at = CURRENT_TIMESTAMP
 WHERE email_sync_state.last_reconciled_at IS NULL
    OR julianday(email_sync_state.last_reconciled_at) < julianday(excluded.last_reconciled_at)`;

export const SELECT_RECONCILED_MARK_SQL = sql`SELECT last_reconciled_at FROM email_sync_state WHERE user_id = ? AND account_id = ?`;

/** The persisted coverage mark for one mailbox account, or null. */
export function getReconciledMark(userId: string, accountId: string): string | null {
  const row = dbGet<{ last_reconciled_at: string | null }>(SELECT_RECONCILED_MARK_SQL, [
    userId,
    accountId,
  ]);
  return row?.last_reconciled_at ?? null;
}

/**
 * Move the persisted mark forward to `markIso`, creating a mark-only row when
 * the account has none. Returns true when a row was written; false when the
 * stored mark is already at or past `markIso`.
 */
export function advanceReconciledMark(
  userId: string,
  accountId: string,
  provider: MailboxProvider,
  markIso: string,
): boolean {
  const result = dbRun(ADVANCE_RECONCILED_MARK_SQL, [userId, accountId, provider, markIso]);
  return (result?.changes ?? 0) > 0;
}
