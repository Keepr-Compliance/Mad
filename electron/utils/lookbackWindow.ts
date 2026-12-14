/**
 * The ONE month-to-days rule for every "last N months" window (founder,
 * 2026-10-02): Mac Messages, iPhone, Google Messages, the Android companion
 * (a mirror in `android-companion/services/syncWindow.ts`) and email.
 *
 * A month is 30.4375 days (365.25 / 12), rounded to whole days:
 *   1 → 30, 1.5 → 46, 2 → 61, 3 → 91, 4 → 122, 5 → 152, 6 → 183, 12 → 365.
 *
 * Days, not calendar months: `Date#setMonth` truncates a fractional month
 * (1.5 would read as 1), and calendar months make the same setting a
 * different length depending on today's date.
 */

export const LOOKBACK_DAYS_PER_MONTH = 30.4375;

const DAY_MS = 24 * 60 * 60 * 1000;

/** The window's length in whole days. */
export function lookbackDays(months: number): number {
  return Math.round(months * LOOKBACK_DAYS_PER_MONTH);
}

/** The window's lower bound (epoch ms) for `months` back from `nowMs`. */
export function lookbackStartMs(months: number, nowMs: number): number {
  return nowMs - lookbackDays(months) * DAY_MS;
}

/** BACKLOG-4271: the server keeps at most this many days at the "all" level (scope_*_days BETWEEN 1 AND 366). */
export const ONLINE_WINDOW_MAX_DAYS = 365;

/**
 * BACKLOG-4271 S3-D-1: the "all" level's online window for an import look-back of `months` — the same month rule,
 * at most a year. No look-back (null: "all history") and anything over 12 months read as 365 days; a non-positive
 * or non-finite value reads as a year too (never NULL, which the server setter refuses at level "all").
 *   null → 365, 18 → 365, 12 → 365, 1.5 → 46, 1 → 30.
 */
export function onlineWindowDays(months: number | null): number {
  if (months === null || !Number.isFinite(months) || months <= 0) return ONLINE_WINDOW_MAX_DAYS;
  return Math.min(ONLINE_WINDOW_MAX_DAYS, Math.max(1, lookbackDays(months)));
}
