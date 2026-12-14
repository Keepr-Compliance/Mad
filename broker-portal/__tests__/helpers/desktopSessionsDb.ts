/**
 * BACKLOG-4274 (L3p): an in-memory stand-in for the three desktop-session functions, transcribed
 * from supabase/migrations/20260728_backlog_2326_single_desktop_session_enforcement.sql.
 *
 *  - track_desktop_session (:110-118): insert (session_id, user_id), on conflict do nothing.
 *  - list_other_desktop_sessions (:128-142): the user's tracked rows JOINED to auth.sessions
 *    (a deleted session is absent), `d.user_id = p_user_id`, and
 *    `d.session_id IS DISTINCT FROM p_current_session_id` (NULL current = every row).
 *    Returns (session_id, user_agent).
 *  - revoke_desktop_sessions (:155-185): NULL or empty id list → 0. Deletes auth.sessions rows
 *    with `s.user_id = p_user_id`, id in the list, not in companion_sessions, and user_agent NOT
 *    matching the companion pattern; a NULL user_agent makes the test NULL, so that row is kept.
 *    The delete cascades to desktop_login_sessions (FK on delete cascade, :41). Returns the count.
 *
 * Every call is logged so a test can assert which functions ran, in which order, with which
 * arguments.
 */

export interface AuthSessionRow {
  id: string;
  user_id: string;
  user_agent: string | null;
}

export interface RpcCall {
  fn: string;
  args: Record<string, unknown>;
}

const COMPANION_UA_SQL = /(android|iphone|ipad|ipod|mobile|okhttp|keepr[-_ ]?companion)/i;

export class DesktopSessionsDb {
  authSessions: AuthSessionRow[] = [];
  tracked: { session_id: string; user_id: string }[] = [];
  companion: Set<string> = new Set();
  calls: RpcCall[] = [];
  /** Function names that answer with an error instead of running. */
  failing: Set<string> = new Set();

  addSession(id: string, userId: string, userAgent: string | null, opts: { tracked?: boolean } = {}) {
    this.authSessions.push({ id, user_id: userId, user_agent: userAgent });
    if (opts.tracked) this.tracked.push({ session_id: id, user_id: userId });
  }

  sessionIds(): string[] {
    return this.authSessions.map((s) => s.id);
  }

  rpc = async (fn: string, args: Record<string, unknown>) => {
    this.calls.push({ fn, args });
    if (this.failing.has(fn)) return { data: null, error: { message: `${fn} failed` } };
    if (fn === 'track_desktop_session') {
      const sid = args.p_session_id as string;
      if (!this.tracked.some((t) => t.session_id === sid)) {
        this.tracked.push({ session_id: sid, user_id: args.p_user_id as string });
      }
      return { data: null, error: null };
    }
    if (fn === 'list_other_desktop_sessions') {
      const current = (args.p_current_session_id ?? null) as string | null;
      const rows = this.tracked
        .filter((t) => t.user_id === args.p_user_id)
        .map((t) => ({ t, s: this.authSessions.find((s) => s.id === t.session_id) }))
        .filter(({ s }) => s !== undefined)
        .filter(({ t }) => current === null || t.session_id !== current)
        .map(({ t, s }) => ({ session_id: t.session_id, user_agent: s!.user_agent }));
      return { data: rows, error: null };
    }
    if (fn === 'revoke_desktop_sessions') {
      const ids = args.p_session_ids as string[] | null;
      if (!ids || ids.length === 0) return { data: 0, error: null };
      const doomed = this.authSessions.filter(
        (s) =>
          s.user_id === args.p_user_id &&
          ids.includes(s.id) &&
          !this.companion.has(s.id) &&
          s.user_agent !== null &&
          !COMPANION_UA_SQL.test(s.user_agent),
      );
      const gone = new Set(doomed.map((s) => s.id));
      this.authSessions = this.authSessions.filter((s) => !gone.has(s.id));
      this.tracked = this.tracked.filter((t) => !gone.has(t.session_id));
      return { data: doomed.length, error: null };
    }
    return { data: null, error: null };
  };
}

/** An unsigned JWT-shaped string with the given claims (signature is never checked by the decoder). */
export function makeToken(claims: Record<string, unknown>): string {
  const b64url = (o: Record<string, unknown>) =>
    Buffer.from(JSON.stringify(o)).toString('base64').replace(/=/g, '').replace(/\+/g, '-').replace(/\//g, '_');
  return `${b64url({ alg: 'HS256', typ: 'JWT' })}.${b64url(claims)}.sig`;
}
