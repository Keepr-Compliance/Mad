/**
 * A sign-in that did not finish: the `error` codes /auth/callback and /auth/setup/callback send to
 * /login or /setup without having touched a session that was already there. BACKLOG-4303.
 *
 * A signed-in person stays on that page and gets a button to the dashboard.
 * Every other code keeps the forward to the dashboard: dashboard pages use
 * `not_authorized` with a live session. No imports: middleware reads this too.
 */
const FAILED_SIGN_IN_CODES: readonly string[] = ['auth_failed'];

export function isFailedSignIn(code: string | null): boolean {
  return code !== null && FAILED_SIGN_IN_CODES.includes(code);
}

export const STILL_SIGNED_IN_TEXT = 'Sign-in did not finish. You are still signed in.';
export const CONTINUE_TEXT = 'Continue to dashboard';

const CANCELLED_TEXT = 'Sign-in was cancelled.';

/**
 * The sign-in server reports an error after the `#` of the address. Its text is
 * not shown: the error CODE picks one of our own sentences, by exact match. Null
 * when the address reports no error.
 */
export function signInErrorFromHash(hash: string, failedText: string): string | null {
  const params = new URLSearchParams(hash.replace(/^#/, ''));
  if (!['error', 'error_code', 'error_description'].some((key) => params.has(key))) return null;
  return params.get('error') === 'access_denied' ? CANCELLED_TEXT : failedText;
}

/** The page's own sentence for an `error` code in the address, or null when the page has none for it. */
export function messageForCode(messages: Readonly<Record<string, string>>, code: string | null): string | null {
  // Own keys only: `constructor` and the like are not codes.
  return code !== null && Object.prototype.hasOwnProperty.call(messages, code) ? messages[code] : null;
}
