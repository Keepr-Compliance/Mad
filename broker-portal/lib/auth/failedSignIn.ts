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

/**
 * For a callback whose code exchange failed. The client may be refreshing the
 * session that was already there, which uses up its old token: this waits, so
 * the new cookies are on the callback's response. Never throws.
 */
export async function keepExistingSession(supabase: { auth: { getSession(): Promise<unknown> } }): Promise<void> {
  try {
    await supabase.auth.getSession();
  } catch {
    // The page the callback redirects to reads the session again.
  }
}
