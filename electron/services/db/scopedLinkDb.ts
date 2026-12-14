/**
 * BACKLOG-4274 P1: what the scoped link reads about the rows a check just stored.
 *
 * The scoped link (`backgroundSync/scopedLink.ts`) keeps a contact/deal pair when
 * that contact's keys hit the stored rows by the full linker's own test, so it
 * needs exactly the two columns that test reads:
 *   - texts: `messages.participants_flat` (`participants_flat LIKE '%key%'`,
 *     `candidateMessageThreadsSql` in autoLinkSql.ts) of EVERY row in the threads
 *     of the stored rows. The full linker's unit is the thread (`GROUP BY
 *     m.thread_id`), so a thread is a candidate when any of its rows matches. A
 *     stored row with no thread stands for itself.
 *   - emails: `email_participants.email_address` of the stored emails, every role
 *     (from / to / cc / bcc), as `candidateEmailsSql` matches it.
 *
 * Reads only, main connection, scoped by user. Ids are bound as one JSON array.
 */
import { dbAll } from "./core/dbConnection";
import { sql } from "./core/sqlText";

/**
 * Bound: user id, JSON array of message ids, user id.
 * `UNION` (not `UNION ALL`): distinct values are all the caller needs.
 */
export const STORED_TEXT_THREAD_FLATS_SQL = sql`
  WITH stored AS (
    SELECT id, thread_id FROM messages
    WHERE user_id = ? AND id IN (SELECT value FROM json_each(?))
  )
  SELECT m.participants_flat AS flat
    FROM messages m
   WHERE m.user_id = ?
     AND m.thread_id IN (SELECT thread_id FROM stored WHERE thread_id IS NOT NULL)
  UNION
  SELECT m.participants_flat AS flat
    FROM messages m
    JOIN stored s ON s.id = m.id
   WHERE s.thread_id IS NULL
`;

/** Bound: user id, JSON array of email ids. Every participant role. */
export const STORED_EMAIL_ADDRESSES_SQL = sql`
  SELECT DISTINCT ep.email_address AS address
    FROM email_participants ep
    JOIN emails e ON e.id = ep.email_id
   WHERE e.user_id = ?
     AND ep.email_id IN (SELECT value FROM json_each(?))
`;

/** Distinct non-empty `participants_flat` values of the stored texts' threads. */
export function readStoredTextThreadFlats(userId: string, messageIds: readonly string[]): string[] {
  if (messageIds.length === 0) return [];
  return dbAll<{ flat: string | null }>(STORED_TEXT_THREAD_FLATS_SQL, [userId, JSON.stringify(messageIds), userId])
    .map((r) => r.flat)
    .filter((f): f is string => typeof f === "string" && f.length > 0);
}

/** Distinct participant addresses of the stored emails, every role. */
export function readStoredEmailAddresses(userId: string, emailIds: readonly string[]): string[] {
  if (emailIds.length === 0) return [];
  return dbAll<{ address: string }>(STORED_EMAIL_ADDRESSES_SQL, [userId, JSON.stringify(emailIds)]).map(
    (r) => r.address,
  );
}
