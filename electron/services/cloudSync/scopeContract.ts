/**
 * Keepr Cloud "all" upload level — the server contract the desktop builds on (BACKLOG-4271 step 3, S3-D-1).
 *
 * contract of PR #3714 at c25f7a8a1
 *   supabase/migrations/20261209110000_backlog_4271_message_scope_storage.sql (read at that commit; the PR is open and
 *   has not yet run on a database). Every rule below that depends on it lives HERE and nowhere else; S3-D-2
 *   re-verifies this file after the migration's database run (and gate G-8S may lower the caps).
 *
 * Line references are to that file at c25f7a8a1.
 */

export const SCOPE_CONTRACT = { pr: 3714, commit: "c25f7a8a1" } as const;

export const DAY_MS = 24 * 60 * 60 * 1000;

// ---------------------------------------------------------------- per-row reasons (cloud_upsert_scope_messages :130-146, :195)

/**
 * What a refused row means for the desktop.
 * - `final`: refused for this content and this window; the mark goes, no record is written. A later widen, a
 *   generation gap or a content change marks the row again.
 * - `until_change`: refused until the content changes; the mark goes, the record (if any) is untouched.
 * - `held`: temporary; the mark stays and the row waits for its time (MF-5).
 * - `next_pass`: temporary; the mark stays and the row is sent again on the next pass.
 */
export type ScopeReasonKind = "final" | "until_change" | "held" | "next_pass";

export const SCOPE_ROW_REASONS: Readonly<Record<string, ScopeReasonKind>> = {
  outside_window: "final", // :145-146
  no_date: "final", // :141-142
  invalid_value: "until_change", // :133-136 (+ field)
  thread_key_required: "until_change", // :137-138
  future_date: "held", // :143-144
  retry: "next_pass", // :195
};

/** An unknown reason is treated as temporary for the next pass (never a record change, never a mark lost). */
export function scopeReasonKind(reason: unknown): ScopeReasonKind {
  return typeof reason === "string" && Object.prototype.hasOwnProperty.call(SCOPE_ROW_REASONS, reason)
    ? (SCOPE_ROW_REASONS[reason] as ScopeReasonKind)
    : "next_pass";
}

/** Whole-call refusals of the writer (:96-117); each stops the scope step for the pass. */
export const SCOPE_CALL_REFUSALS = [
  "not_entitled",
  "wrong_account",
  "install_removed",
  "computer_not_active",
  "feature_off",
  "level_not_allowed",
  "invalid_input",
  "batch_too_large",
] as const;

// ---------------------------------------------------------------- time rules (_cloud_scope_future_skew :66-72, _cloud_scope_arm :75-87)

/** How far past the server's now a message time may lie (`interval '1 day'`). */
export const SCOPE_FUTURE_SKEW_MS = DAY_MS;

/** The window start for a channel: now − days. */
export function scopeWindowStartMs(nowMs: number, days: number): number {
  return nowMs - days * DAY_MS;
}

/**
 * Inside the window: NOT (`when < now − days`). The server's comparison is strict `<` (:83, :145); a message exactly at
 * the start is kept. Selection and the ageing sweep both use this one function.
 */
export function scopeInWindow(msgAtMs: number, nowMs: number, days: number): boolean {
  return !(msgAtMs < scopeWindowStartMs(nowMs, days));
}

/** Later than now + skew (`when > now() + skew`, :82, :143): the server refuses `future_date`. */
export function scopeIsFuture(msgAtMs: number, nowMs: number): boolean {
  return msgAtMs > nowMs + SCOPE_FUTURE_SKEW_MS;
}

/** The window of a channel kind: texts use the text days, every other kind the e-mail days (:83, :145). */
export function scopeDaysFor(kind: "text" | "email", textDays: number, emailDays: number): number {
  return kind === "text" ? textDays : emailDays;
}

// ---------------------------------------------------------------- the server list (cloud_list_install_rows 'scope_message' :347-369)

/**
 * A listed row's `removed` is true for a removed copy OR a copy written before the latest raise (stale, :357-360).
 * Both mean "not readable online now"; a stale copy still holds its body until a tombstone or the age arm clears it.
 * A row a tombstone, the erase arm or a lower cleared is ABSENT from the list (`scope_reason = 'all'` only).
 */
export function listedCopyReadable(removed: unknown): boolean {
  return removed === false;
}

// ---------------------------------------------------------------- tombstones (cloud_tombstone 'scope_message' :246, :257-280)

/** Per-id answers that mean the copy is gone online (or was never this computer's): the record is removed. */
export const SCOPE_TOMBSTONE_DONE_STATUSES = ["removed", "unchanged", "not_found"] as const;
export const SCOPE_TOMBSTONE_IDS_PER_CALL = 1_000; // :246

// ---------------------------------------------------------------- the row the writer accepts (:118-138)

/** `channel` is one of these or null (:134). */
export const SCOPE_CHANNELS = ["email", "sms", "imessage"] as const;
/** `local_id` length 1..200 (:120, `length()` = characters = code points). */
export const SCOPE_LOCAL_ID_MIN = 1;
export const SCOPE_LOCAL_ID_MAX = 200;
/** A text needs a `thread_key` (:137). */
export const SCOPE_TEXT_NEEDS_THREAD_KEY = true;
/** `_cloud_bad_field` checks these as timestamps (:133); the projection sends only years 0001-9999 (boundedInstant). */
export const SCOPE_TIME_FIELDS = ["sent_at", "received_at"] as const;

function codePoints(s: string): number {
  let n = 0;
  for (const _ of s) n++;
  return n;
}

/**
 * The reason the writer would give a projected row, or null when it would accept it on content (the window and the
 * future check are separate: they depend on the clock). The projection should never produce a refused row; this is
 * the contract's statement of what "valid" means, used by the controls and as a pre-send guard.
 */
export function scopeRowRefusal(row: {
  local_id: unknown;
  channel_kind: unknown;
  channel: unknown;
  thread_key: unknown;
  sent_at: unknown;
  received_at: unknown;
}): string | null {
  if (typeof row.local_id !== "string") return "invalid_input";
  const n = codePoints(row.local_id);
  if (n < SCOPE_LOCAL_ID_MIN || n > SCOPE_LOCAL_ID_MAX) return "invalid_input";
  if (row.channel_kind !== "email" && row.channel_kind !== "text") return "invalid_input";
  for (const f of [row.sent_at, row.received_at]) {
    if (f !== null && (typeof f !== "string" || !Number.isFinite(Date.parse(f)))) return "invalid_value";
  }
  if (row.channel !== null && !(SCOPE_CHANNELS as readonly unknown[]).includes(row.channel)) return "invalid_value";
  if (SCOPE_TEXT_NEEDS_THREAD_KEY && row.channel_kind === "text" && (row.thread_key === null || row.thread_key === undefined)) {
    return "thread_key_required";
  }
  if (row.sent_at === null && row.received_at === null) return "no_date";
  return null;
}

// ---------------------------------------------------------------- caps (:116-117)

export const SCOPE_SERVER_MAX_ROWS_PER_CALL = 500;
export const SCOPE_SERVER_MAX_BYTES_PER_CALL = 16_777_216;
