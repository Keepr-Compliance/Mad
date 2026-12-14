/**
 * Remembering that this browser tab was opened BY the desktop app (BACKLOG-3394)
 *
 * ============================================================================
 * THE BUG THIS EXISTS FOR
 * ============================================================================
 *
 * `/auth/desktop/callback` decided whether to show "Download Keepr" by querying
 * the `devices` table for the signed-in user. Device registration happens in
 * the desktop app, inside its deep-link handler, AFTER the callback page has
 * already rendered. So on a user's first-ever desktop sign-in — the one moment
 * they demonstrably DO have the app, because they launched it to get here —
 * the row does not exist yet and the page told them to download it.
 *
 * The `devices` check is a proxy for "has ever completed a desktop sign-in",
 * dressed up as "has the app installed". It is kept as the fallback for a
 * genuine browser-first visitor, who really might not have the app; what is
 * added here is a direct answer for the case where we KNOW.
 *
 * ============================================================================
 * WHY sessionStorage AND NOT A QUERY PARAM ALL THE WAY THROUGH
 * ============================================================================
 *
 * The desktop app appends `?from=desktop` when it opens the browser, but that
 * URL is the START of the flow. Between it and the callback page the browser
 * leaves this origin entirely for Google's or Microsoft's consent screen and is
 * redirected back by Supabase to a URL we do not control the query string of.
 * The parameter does not survive; `sessionStorage` does — it is per-origin and
 * per-tab, and the whole round trip happens in one tab on one origin.
 *
 * ============================================================================
 * WHY THE WRITE IS ADDITIVE AND THE READ NEVER CLEARS
 * ============================================================================
 *
 * Two paths re-enter `/auth/desktop` WITHOUT the parameter after the marker has
 * been set: the stale-session bounce (`/auth/desktop?error=session_expired`)
 * and the "Try Again" link on the error state. If the absence of the parameter
 * cleared the marker, a user whose first attempt hit either of those would land
 * on the download screen for their second — which is the very bug being fixed,
 * reached by a slightly longer road. So `markArrivedFromDesktop` only ever
 * writes, and `arrivedFromDesktop` only ever reads.
 *
 * ============================================================================
 * THE LIMIT
 * ============================================================================
 *
 * sessionStorage is per-TAB. A callback opened in a different tab from the one
 * the desktop app launched carries no marker, so it falls through to the
 * `devices` check and a first-ever desktop user arriving that way can still be
 * shown Download. (BACKLOG-3713 removed email sign-in, which was the usual way
 * that happened.) Narrowing that needs a different carrier than sessionStorage
 * and is not attempted here.
 */

/** Query parameter the desktop app appends when it opens the browser. */
export const FROM_DESKTOP_PARAM = 'from';

/** Value of that parameter which means "the desktop app opened this". */
export const FROM_DESKTOP_VALUE = 'desktop';

/** sessionStorage key the marker is carried in across the OAuth round trip. */
export const FROM_DESKTOP_STORAGE_KEY = 'keepr:auth:from-desktop';

/**
 * Record that this tab was opened by the desktop app.
 *
 * Write-only by design (see the header). Safe to call when the parameter is
 * absent — it does nothing — and safe in a browser that refuses storage
 * (private mode, blocked site data), where it degrades to the `devices` check.
 */
export function markArrivedFromDesktop(fromParam: string | null): void {
  if (fromParam !== FROM_DESKTOP_VALUE) return;
  try {
    window.sessionStorage.setItem(FROM_DESKTOP_STORAGE_KEY, '1');
  } catch {
    // Storage unavailable: the callback page falls back to the devices check,
    // which is exactly the behaviour that existed before this marker.
  }
}

/**
 * Did the desktop app open this tab?
 *
 * Read-only by design: it must not consume the marker, because the flow can
 * legitimately pass back through `/auth/desktop` and reach the callback twice.
 */
export function arrivedFromDesktop(): boolean {
  try {
    return window.sessionStorage.getItem(FROM_DESKTOP_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

/**
 * BACKLOG-4274 (L3p): the desktop app adds `purpose=unlock` when the sign-in
 * was started at its lock screen.
 *
 * Unlike the `from` marker above, this one is CLEARED by a fresh
 * `from=desktop` that does not carry the parameter, so a later ordinary
 * sign-in in the same tab is never treated as an unlock. A re-entry with no
 * `from` at all (the stale-session bounce, "Try Again") leaves it unchanged:
 * that is still the same sign-in.
 */
export const PURPOSE_PARAM = 'purpose';

/** Value of `purpose` that marks a sign-in started at the desktop lock screen. */
export const UNLOCK_PURPOSE_VALUE = 'unlock';

/** sessionStorage key the unlock marker is carried in across the OAuth round trip. */
export const UNLOCK_PURPOSE_STORAGE_KEY = 'keepr:auth:purpose-unlock';

/**
 * Record (or clear) the unlock marker for this tab.
 *
 * - `from=desktop` and `purpose=unlock`: set.
 * - `from=desktop` without `purpose=unlock`: removed.
 * - no `from=desktop`: unchanged.
 */
export function notePurpose(fromParam: string | null, purposeParam: string | null): void {
  if (fromParam !== FROM_DESKTOP_VALUE) return;
  try {
    if (purposeParam === UNLOCK_PURPOSE_VALUE) {
      window.sessionStorage.setItem(UNLOCK_PURPOSE_STORAGE_KEY, '1');
    } else {
      window.sessionStorage.removeItem(UNLOCK_PURPOSE_STORAGE_KEY);
    }
  } catch {
    // Storage unavailable: arrivedForUnlock() answers false, which is the
    // ordinary desktop sign-in.
  }
}

/**
 * Was this tab's sign-in started at the desktop lock screen? Read-only.
 * Storage unavailable → false (the ordinary desktop sign-in).
 */
export function arrivedForUnlock(): boolean {
  try {
    return window.sessionStorage.getItem(UNLOCK_PURPOSE_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}
