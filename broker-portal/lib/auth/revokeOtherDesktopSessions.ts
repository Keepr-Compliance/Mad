/**
 * BACKLOG-4274 (L3p): revoke the caller's OTHER tracked desktop sessions, after the desktop has
 * saved its new session. Used by app/api/desktop/revoke-other-sessions/route.ts.
 *
 * Server-only library (no 'use server' directive), so it is not a directly callable action.
 *
 * Rules:
 *  - `userId` and `sessionId` come from the route's VERIFIED access token, never from the request.
 *  - `sessionId` is required. Without it, "other" would mean "all", including the caller.
 *  - The caller's session must be one of the user's live tracked desktop sessions
 *    (list_other_desktop_sessions with a NULL current id = every tracked session of the user that
 *    still exists in auth.sessions). Otherwise nothing is revoked and the answer is
 *    `not_tracked_desktop`.
 *  - The revoke set is the list minus the caller's session minus companion user agents
 *    (selectSessionsToRevoke), passed to revoke_desktop_sessions.
 *  - Nothing is tracked here: tracking happens only at the desktop callback.
 *
 * Throws on an RPC error; the route answers 503.
 */

import { createServiceClient } from '@/lib/supabase/service';
import { selectSessionsToRevoke, type TrackedDesktopSession } from '@/lib/auth/sessionMarker';

export type RevokeOtherDesktopSessionsResult =
  | { status: 'ok'; revoked: number }
  | { status: 'refused'; reason: 'not_tracked_desktop' };

export class RevokeOtherDesktopSessionsError extends Error {
  constructor(public readonly step: 'list' | 'revoke') {
    super(`revoke other desktop sessions: ${step} failed`);
    this.name = 'RevokeOtherDesktopSessionsError';
  }
}

export async function revokeOtherDesktopSessions(
  userId: string,
  sessionId: string,
): Promise<RevokeOtherDesktopSessionsResult> {
  if (!userId || !sessionId) {
    throw new Error('revokeOtherDesktopSessions: user id and session id are required');
  }

  const supabase = createServiceClient();

  const { data: rows, error: listError } = await supabase.rpc('list_other_desktop_sessions', {
    p_user_id: userId,
    p_current_session_id: null,
  });
  if (listError) throw new RevokeOtherDesktopSessionsError('list');

  const tracked = (rows ?? []) as TrackedDesktopSession[];
  if (!tracked.some((row) => row.session_id === sessionId)) {
    return { status: 'refused', reason: 'not_tracked_desktop' };
  }

  const ids = selectSessionsToRevoke(tracked, sessionId);
  if (ids.length === 0) return { status: 'ok', revoked: 0 };

  const { data: count, error: revokeError } = await supabase.rpc('revoke_desktop_sessions', {
    p_user_id: userId,
    p_session_ids: ids,
  });
  if (revokeError) throw new RevokeOtherDesktopSessionsError('revoke');

  return { status: 'ok', revoked: typeof count === 'number' ? count : 0 };
}
