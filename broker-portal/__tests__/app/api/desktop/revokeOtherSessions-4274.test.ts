/**
 * @jest-environment node
 *
 * POST /api/desktop/revoke-other-sessions — BACKLOG-4274 (L3p).
 *
 * Real: the route, verifyBearerUserWithToken (lib/stripe.ts), decodeSessionId and
 * selectSessionsToRevoke (lib/auth/sessionMarker.ts), revokeOtherDesktopSessions.
 * Mocked: the anon Supabase client the verifier builds (getUser), the service client (rpc →
 * DesktopSessionsDb, transcribed from the 20260728 migration), the Stripe SDK constructor.
 * No network.
 */

import { DesktopSessionsDb, makeToken } from '../../../helpers/desktopSessionsDb';

const mockGetUser = jest.fn();
let mockDb: DesktopSessionsDb;

jest.mock('stripe', () => jest.fn());
jest.mock('@supabase/supabase-js', () => ({
  createClient: () => ({ auth: { getUser: (...a: unknown[]) => mockGetUser(...a) } }),
}));
jest.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({ rpc: (fn: string, args: Record<string, unknown>) => mockDb.rpc(fn, args) }),
}));

import * as routeModule from '@/app/api/desktop/revoke-other-sessions/route';
import { POST } from '@/app/api/desktop/revoke-other-sessions/route';

const USER_X = 'user-x';
const USER_Y = 'user-y';
const CALLER = 'sess-caller';
const OTHER_DESKTOP = 'sess-other-desktop';
const SECOND_OTHER = 'sess-second-other';
const COMPANION = 'sess-companion';
const WEB = 'sess-web';
const Y_DESKTOP = 'sess-y-desktop';

/** The token's own `sub` names user Y; the verifier answers user X. Identity must come from the verifier. */
const CALLER_TOKEN = makeToken({ session_id: CALLER, sub: USER_Y });

function request(opts: { token?: string | null; url?: string; body?: unknown } = {}): Request {
  const headers: Record<string, string> = { 'content-type': 'application/json' };
  const token = opts.token === undefined ? CALLER_TOKEN : opts.token;
  if (token !== null) headers.authorization = `Bearer ${token}`;
  return new Request(opts.url ?? 'https://portal.test/api/desktop/revoke-other-sessions', {
    method: 'POST',
    headers,
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
}

function verifiesAs(userId: string) {
  mockGetUser.mockResolvedValue({ data: { user: { id: userId, email: null } }, error: null });
}

beforeEach(() => {
  jest.clearAllMocks();
  process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://fixture.supabase.invalid';
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'fixture-anon';
  mockDb = new DesktopSessionsDb();
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
});

afterEach(() => {
  (console.error as jest.Mock).mockRestore?.();
});

describe('POST /api/desktop/revoke-other-sessions', () => {
  it('N15 caller tracked plus one other desktop: 200, revoked 1, exactly the other is revoked', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });

    const res = await POST(request());
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ revoked: 1 });

    const revoke = mockDb.calls.filter((c) => c.fn === 'revoke_desktop_sessions');
    expect(revoke).toHaveLength(1);
    expect(revoke[0].args).toEqual({ p_user_id: USER_X, p_session_ids: [OTHER_DESKTOP] });
    expect(mockDb.sessionIds()).toEqual([CALLER]);
    expect(mockDb.calls.some((c) => c.fn === 'track_desktop_session')).toBe(false);
  });

  it('lists with a NULL current session id (every live tracked desktop of the user)', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    await POST(request());
    const list = mockDb.calls.filter((c) => c.fn === 'list_other_desktop_sessions');
    expect(list).toEqual([{ fn: 'list_other_desktop_sessions', args: { p_user_id: USER_X, p_current_session_id: null } }]);
  });

  it('spares companion user agents and web sessions; revokes every other tracked desktop', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });
    mockDb.addSession(SECOND_OTHER, USER_X, 'Keepr/2.49 Electron', { tracked: true });
    mockDb.addSession(COMPANION, USER_X, 'okhttp/4.12.0', { tracked: true });
    mockDb.addSession(WEB, USER_X, 'Mozilla/5.0 (Macintosh)');

    const res = await POST(request());
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ revoked: 2 });
    expect(mockDb.sessionIds().sort()).toEqual([CALLER, COMPANION, WEB].sort());
  });

  it('caller is the only tracked desktop: 200, revoked 0, no revoke call', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    const res = await POST(request());
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ revoked: 0 });
    expect(mockDb.calls.some((c) => c.fn === 'revoke_desktop_sessions')).toBe(false);
  });

  it('N5 a verified token without session_id: 400 missing_session_id and no database call', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });

    const res = await POST(request({ token: makeToken({ sub: USER_X }) }));
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: 'bad_request', reason: 'missing_session_id' });
    expect(mockDb.calls).toEqual([]);
    expect(mockDb.sessionIds()).toEqual([CALLER, OTHER_DESKTOP]);
  });

  it('N6 the caller session is never in the revoke set, even though the list contains it', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });

    await POST(request());
    // The LIST answer (NULL current id) contains the caller's own row.
    const listCall = mockDb.calls.findIndex((c) => c.fn === 'list_other_desktop_sessions');
    expect(listCall).toBeGreaterThanOrEqual(0);
    const revoke = mockDb.calls.find((c) => c.fn === 'revoke_desktop_sessions')!;
    expect(revoke.args.p_session_ids).not.toContain(CALLER);
    expect(mockDb.sessionIds()).toContain(CALLER);
  });

  it('N7 identity comes from the verifier: user Y named in the token sub, body and query is untouched', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });
    mockDb.addSession(Y_DESKTOP, USER_Y, 'node', { tracked: true });

    const res = await POST(
      request({
        url: `https://portal.test/api/desktop/revoke-other-sessions?user_id=${USER_Y}&session_id=${Y_DESKTOP}`,
        body: { user_id: USER_Y, session_id: Y_DESKTOP },
      }),
    );
    expect(res.status).toBe(200);
    expect(mockDb.calls.length).toBeGreaterThan(0);
    for (const call of mockDb.calls) expect(call.args.p_user_id).toBe(USER_X);
    expect(mockDb.sessionIds()).toContain(Y_DESKTOP);
    expect(mockDb.sessionIds()).not.toContain(OTHER_DESKTOP);
  });

  it.each([
    ['a revoked (deleted) desktop session', () => mockDb.tracked.push({ session_id: CALLER, user_id: USER_X })],
    ['a web session (never tracked)', () => mockDb.addSession(CALLER, USER_X, 'Mozilla/5.0')],
    ['a companion session (never tracked)', () => mockDb.addSession(CALLER, USER_X, 'okhttp/4.12.0')],
    ['a session tracked for another user', () => mockDb.addSession(CALLER, USER_Y, 'node', { tracked: true })],
  ])('N8 caller is %s: 409 not_tracked_desktop, nothing revoked', async (_label, arrange) => {
    verifiesAs(USER_X);
    arrange();
    mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });
    const before = mockDb.sessionIds();

    const res = await POST(request());
    expect(res.status).toBe(409);
    expect(await res.json()).toEqual({ error: 'conflict', reason: 'not_tracked_desktop', revoked: 0 });
    expect(mockDb.calls.some((c) => c.fn === 'revoke_desktop_sessions')).toBe(false);
    expect(mockDb.sessionIds()).toEqual(before);
  });

  it.each([
    ['no Authorization header', null],
    ['an empty Bearer', ''],
  ])('N9 %s: 401 and no database call', async (_label, token) => {
    verifiesAs(USER_X);
    const res = await POST(request({ token }));
    expect(res.status).toBe(401);
    expect(await res.json()).toEqual({ error: 'unauthorized' });
    expect(mockDb.calls).toEqual([]);
  });

  it('N9 a token the verifier rejects: 401 and no database call', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error: { message: 'invalid JWT' } });
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });
    const res = await POST(request());
    expect(res.status).toBe(401);
    expect(mockGetUser).toHaveBeenCalledWith(CALLER_TOKEN);
    expect(mockDb.calls).toEqual([]);
  });

  it.each(['list_other_desktop_sessions', 'revoke_desktop_sessions'])(
    'a %s error: 503 unavailable, never 409',
    async (fn) => {
      verifiesAs(USER_X);
      mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
      mockDb.addSession(OTHER_DESKTOP, USER_X, 'node', { tracked: true });
      mockDb.failing.add(fn);
      const res = await POST(request());
      expect(res.status).toBe(503);
      expect(await res.json()).toEqual({ error: 'unavailable' });
    },
  );

  it('exports POST only (any other method is 405 from Next.js)', () => {
    const handlers = Object.keys(routeModule).filter((k) =>
      ['GET', 'HEAD', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'POST'].includes(k),
    );
    expect(handlers).toEqual(['POST']);
  });

  it('logs never carry the token', async () => {
    verifiesAs(USER_X);
    mockDb.addSession(CALLER, USER_X, 'node', { tracked: true });
    mockDb.failing.add('list_other_desktop_sessions');
    await POST(request());
    const logged = JSON.stringify((console.error as jest.Mock).mock.calls);
    expect(logged).not.toContain(CALLER_TOKEN);
    expect(logged).not.toContain('Bearer');
  });
});
