/**
 * POST /api/desktop/revoke-other-sessions — BACKLOG-4274 (L3p).
 *
 * Called by the desktop app right after it has saved a new sign-in session. Revokes the caller's
 * OTHER tracked desktop sessions (lib/auth/revokeOtherDesktopSessions.ts).
 *
 * - Auth: the caller's Bearer access token (verifyBearerUserWithToken), 401 otherwise.
 * - The user id comes from the verified token; the session id is the `session_id` claim of that
 *   same verified token. 400 `missing_session_id` when it has none. Nothing is read from the body
 *   or the query.
 * - 409 `not_tracked_desktop` when the caller's session is not one of the user's live tracked
 *   desktop sessions; nothing is revoked.
 * - 200 `{ revoked }` otherwise. 503 when the database call fails.
 * - POST only. Next.js answers GET, PUT, PATCH and DELETE with 405, and OPTIONS with 204 plus an
 *   Allow header and no CORS headers, so a browser on another origin cannot complete a preflight.
 *   The desktop app calls this route from its main process.
 */

import { NextResponse } from 'next/server';
import { verifyBearerUserWithToken } from '@/lib/stripe';
import { decodeSessionId } from '@/lib/auth/sessionMarker';
import { revokeOtherDesktopSessions } from '@/lib/auth/revokeOtherDesktopSessions';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const NO_STORE = { 'Cache-Control': 'no-store' };

export async function POST(req: Request): Promise<Response> {
  let verified: Awaited<ReturnType<typeof verifyBearerUserWithToken>>;
  try {
    verified = await verifyBearerUserWithToken(req);
  } catch (err) {
    console.error('[desktop/revoke-other-sessions] verify failed:', (err as Error).name);
    return NextResponse.json({ error: 'unavailable' }, { status: 503, headers: NO_STORE });
  }
  if (!verified) {
    return NextResponse.json({ error: 'unauthorized' }, { status: 401, headers: NO_STORE });
  }

  const sessionId = decodeSessionId(verified.token);
  if (!sessionId) {
    return NextResponse.json(
      { error: 'bad_request', reason: 'missing_session_id' },
      { status: 400, headers: NO_STORE },
    );
  }

  try {
    const result = await revokeOtherDesktopSessions(verified.userId, sessionId);
    if (result.status === 'refused') {
      return NextResponse.json(
        { error: 'conflict', reason: result.reason, revoked: 0 },
        { status: 409, headers: NO_STORE },
      );
    }
    return NextResponse.json({ revoked: result.revoked }, { headers: NO_STORE });
  } catch (err) {
    console.error('[desktop/revoke-other-sessions] revoke failed:', (err as Error).name);
    return NextResponse.json({ error: 'unavailable' }, { status: 503, headers: NO_STORE });
  }
}
