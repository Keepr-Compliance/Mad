/**
 * BACKLOG-4075: the same-account rule, in a leaf module so both the session
 * restore (sessionHandlers.ts) and the token write-back (supabaseService.ts)
 * use ONE rule. sessionHandlers imports supabaseService, so the rule cannot
 * live there and be imported back.
 */
import type { User } from "../types/models";

export interface AccountIdentity {
  id: string;
  email?: string | null;
  oauthId?: string | null;
}

const normEmail = (e?: string | null): string => (e || "").trim().toLowerCase();

/**
 * BACKLOG-4277: the auth user's own `email` field, or null when it is missing
 * or blank. `user_metadata` and `identities[].identity_data` are never read.
 * The value is returned as given (not trimmed or lower-cased).
 */
export function serverSetEmail(user: { email?: string | null } | null | undefined): string | null {
  const e = user?.email;
  return typeof e === "string" && e.trim().length > 0 ? e : null;
}

/**
 * BACKLOG-4277: the two e-mails a browser sign-in carries.
 *   - identityEmail: `serverSetEmail(user)`, or "" when there is none. The only
 *     e-mail used to find or create the local user.
 *   - displayEmail: the identity e-mail, else `user_metadata.email`, else "".
 *     Shown to the renderer only.
 */
export function signInEmails(user: {
  email?: string | null;
  user_metadata?: Record<string, unknown> | null;
}): { identityEmail: string; displayEmail: string } {
  const identityEmail = serverSetEmail(user) ?? "";
  const metaEmail = user.user_metadata?.email;
  const displayEmail = identityEmail || (typeof metaEmail === "string" ? metaEmail : "");
  return { identityEmail, displayEmail };
}

/**
 * BACKLOG-4277: the `users_local.email` stored for a sign-in with no identity
 * e-mail. The same form the cloud `users` row takes in that case.
 */
export function placeholderLocalEmail(supabaseId: string): string {
  return `${supabaseId}@unknown.local`;
}

/**
 * Same person = same email (case-insensitive), or — for the session-file
 * target only — the same OAuth id (getUserByOAuthId found it).
 */
export function isSameAccount(local: User, target: AccountIdentity): boolean {
  const le = normEmail(local.email);
  if (le && le === normEmail(target.email)) return true;
  if (local.oauth_id && target.oauthId && local.oauth_id === target.oauthId) return true;
  return false;
}
