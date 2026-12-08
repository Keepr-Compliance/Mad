/**
 * BACKLOG-4274 (L3p): enforceSingleDesktopSession's trackOnly option.
 *
 * With trackOnly the token is still verified and the current session is still TRACKED, but the
 * user's other desktop sessions are neither listed nor revoked. Without it: LIST → REVOKE → TRACK.
 * The service client's rpc is DesktopSessionsDb (transcribed from the 20260728 migration).
 */

import { DesktopSessionsDb, makeToken } from '../../helpers/desktopSessionsDb';

const mockGetUser = jest.fn();
let mockDb: DesktopSessionsDb;

jest.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({
    auth: { getUser: (...a: unknown[]) => mockGetUser(...a) },
    rpc: (fn: string, args: Record<string, unknown>) => mockDb.rpc(fn, args),
  }),
}));

import { enforceSingleDesktopSession } from '@/lib/actions/enforceSingleDesktopSession';

const USER = 'verified-user';
const PREVIOUS = 'sess-previous-on-this-mac';
const MINTED = 'sess-minted';
const TOKEN = makeToken({ session_id: MINTED, sub: 'not-the-verified-user' });

beforeEach(() => {
  jest.clearAllMocks();
  mockDb = new DesktopSessionsDb();
  mockDb.addSession(PREVIOUS, USER, 'node', { tracked: true });
  mockDb.addSession(MINTED, USER, 'node');
  mockGetUser.mockResolvedValue({ data: { user: { id: USER } }, error: null });
});

describe('enforceSingleDesktopSession trackOnly', () => {
  it('trackOnly: verifies, tracks the new session, lists and revokes nothing', async () => {
    const result = await enforceSingleDesktopSession(TOKEN, { trackOnly: true });
    expect(result).toEqual({ ok: true, revoked: 0 });
    expect(mockGetUser).toHaveBeenCalledWith(TOKEN);
    expect(mockDb.calls).toEqual([
      { fn: 'track_desktop_session', args: { p_user_id: USER, p_session_id: MINTED } },
    ]);
    expect(mockDb.sessionIds()).toEqual([PREVIOUS, MINTED]);
    expect(mockDb.tracked.map((t) => t.session_id)).toEqual([PREVIOUS, MINTED]);
  });

  it('trackOnly with an unverified token: nothing at all', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error: { message: 'bad' } });
    const result = await enforceSingleDesktopSession(TOKEN, { trackOnly: true });
    expect(result).toEqual({ ok: false, revoked: 0, reason: 'unverified' });
    expect(mockDb.calls).toEqual([]);
  });

  it('no option: LIST → REVOKE → TRACK, the previous desktop session is revoked', async () => {
    const result = await enforceSingleDesktopSession(TOKEN);
    expect(result).toEqual({ ok: true, revoked: 1 });
    expect(mockDb.calls.map((c) => c.fn)).toEqual([
      'list_other_desktop_sessions',
      'revoke_desktop_sessions',
      'track_desktop_session',
    ]);
    expect(mockDb.sessionIds()).toEqual([MINTED]);
  });

  it('trackOnly false behaves as no option', async () => {
    const result = await enforceSingleDesktopSession(TOKEN, { trackOnly: false });
    expect(result).toEqual({ ok: true, revoked: 1 });
    expect(mockDb.sessionIds()).toEqual([MINTED]);
  });
});
