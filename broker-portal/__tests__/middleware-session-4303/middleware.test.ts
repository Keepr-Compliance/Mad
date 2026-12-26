/**
 * Broker middleware: session cookies on every way out. BACKLOG-4303.
 *
 * @jest-environment node
 */
import { IMPERSONATION_COOKIE_NAME } from '@/lib/constants';
import { NEXT_PATH_COOKIE_NAME } from '@/lib/auth/safeNextPath';
import { middleware } from '@/middleware';
import {
  KEY,
  SHAPES,
  SUPABASE_URL,
  VERIFIER,
  authCookieNames,
  browserAfter,
  count,
  exchange,
  refreshTokenIn,
  renderSees,
  request,
  serve,
  session,
  toCookies,
  type AuthServer,
  type Jar,
} from './harness';
import { FIXTURE_USER_ID, brokerageMembership, personalMembership, type Row } from '../helpers/postgrestEmulator';

const ORIGIN = 'https://broker.test';
const USER = FIXTURE_USER_ID;
const realFetch = globalThis.fetch;
const realBilling = process.env.BILLING_ENABLED;

interface Exit {
  path: string;
  /** organization_members rows. */
  memberships?: Row[];
  /** The person's own licence is suspended. */
  suspended?: boolean;
  /** org_billing_suspended. */
  orgSuspended?: boolean;
  user?: AuthServer['user'];
}

/** GoTrue unavailable on /user only, after a good refresh. */
const USER_DOWN = { status: 503, body: { message: 'unavailable' } };
/** A 200 whose body is `null` makes auth-js throw a TypeError: the middleware's catch. */
const USER_THROWS = { status: 200, body: null };

const REDIRECTS: [string, Exit][] = [
  ['no user -> /login', { path: '/dashboard/users?tab=a', user: USER_DOWN }],
  ['no membership -> /auth/logout', { path: '/dashboard', memberships: [] }],
  ['suspended person -> landing', { path: '/dashboard', suspended: true }],
  ['suspended brokerage -> landing', { path: '/dashboard', orgSuspended: true }],
  ['above their access -> /dashboard', { path: '/dashboard/users', memberships: [personalMembership()] }],
  ['signed in on /login -> redirectTo', { path: '/login?redirectTo=%2Fdashboard%2Fusers' }],
  ['signed in on /setup -> /dashboard', { path: '/setup' }],
];
const PASSES: [string, Exit][] = [
  ['dashboard', { path: '/dashboard' }],
  ['open route', { path: '/dashboard/users' }],
  ['suspended person, open route', { path: '/dashboard/account', suspended: true }],
  ['unprotected route', { path: '/' }],
  ['unprotected route, auth check throws', { path: '/login', user: USER_THROWS }],
];
const CLEARING: [string, Exit][] = [['auth check throws -> /login', { path: '/dashboard', user: USER_THROWS }]];

async function run(exit: Exit, jar: Jar, token: AuthServer['token']) {
  const calls = serve(USER, { token, user: exit.user }, (table) => {
    if (table === 'organization_members') return { body: exit.memberships ?? [brokerageMembership('admin')] };
    if (table === 'licenses') return { body: [{ status: exit.suspended ? 'suspended' : 'active' }] };
    if (table === 'rpc/org_billing_suspended') return { body: exit.orgSuspended ?? false };
    throw new Error(`unexpected read: ${table}`);
  });
  const res = await middleware(request(ORIGIN, exit.path, jar));
  return { res, calls };
}

/** Set-Cookie lines, without the next-path cookie the /login bounce has always set. */
const sessionLines = (res: Response) =>
  res.headers.getSetCookie().filter((l) => !l.startsWith(`${NEXT_PATH_COOKIE_NAME}=`));

const expired = (pad: number) => toCookies(session('old', USER, -60, pad));

beforeEach(() => {
  process.env.NEXT_PUBLIC_SUPABASE_URL = SUPABASE_URL;
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon-fixture';
  process.env.BILLING_ENABLED = 'true';
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  jest.restoreAllMocks();
  globalThis.fetch = realFetch;
  if (realBilling === undefined) delete process.env.BILLING_ENABLED;
  else process.env.BILLING_ENABLED = realBilling;
});

describe('a refreshed session reaches the browser whole', () => {
  describe.each(SHAPES)('cookies %s', (shape, { before, after, names }) => {
    it.each([...PASSES, ...REDIRECTS])('%s', async (_name, exit) => {
      const jar = expired(before);
      expect(authCookieNames(jar)).toHaveLength(count(shape)[0]);
      const { res, calls } = await run(exit, jar, { pad: after });
      expect(calls.filter((c) => c === '/auth/v1/token')).toHaveLength(1);

      const browser = browserAfter(jar, res);
      expect(await refreshTokenIn(browser)).toBe('refresh-new');
      expect(authCookieNames(browser)).toEqual(names);
    });
  });
});

describe('what goes with the cookies', () => {
  it.each([...PASSES, ...REDIRECTS])('%s: attributes and cache headers', async (_name, exit) => {
    const { res } = await run(exit, expired(5000), { pad: 3000 });
    const lines = sessionLines(res).map((l) => l.replace(/=[^;]*/, '').replace(/Expires=[^;]*; /, ''));
    expect(lines).toEqual([
      `${KEY}.2; Path=/; Max-Age=0; SameSite=lax`,
      `${KEY}.0; Path=/; Max-Age=34560000; SameSite=lax`,
      `${KEY}.1; Path=/; Max-Age=34560000; SameSite=lax`,
    ]);
    expect(res.headers.get('cache-control')).toBe('private, no-cache, no-store, must-revalidate, max-age=0');
    expect(res.headers.get('expires')).toBe('0');
    expect(res.headers.get('pragma')).toBe('no-cache');
  });

  it.each(PASSES)('%s: the page render gets the new session', async (_name, exit) => {
    const { res } = await run(exit, { ...expired(5000), other: 'kept' }, { pad: 3000 });
    const seen = renderSees(res);
    expect(await refreshTokenIn(seen)).toBe('refresh-new');
    expect(authCookieNames(seen)).toEqual([`${KEY}.0`, `${KEY}.1`]);
    expect(seen.other).toBe('kept');
  });

  it.each(REDIRECTS)('%s: a redirect carries no pass-through headers', async (_name, exit) => {
    const { res } = await run(exit, expired(3000), { pad: 3000 });
    expect(res.headers.get('x-middleware-next')).toBeNull();
    expect(res.headers.get('x-middleware-override-headers')).toBeNull();
    expect(res.headers.get('x-middleware-request-cookie')).toBeNull();
  });
});

describe('broker only', () => {
  it('the /login bounce keeps the next-path cookie beside the session', async () => {
    const { res } = await run({ path: '/dashboard/users?tab=a', user: USER_DOWN }, expired(3000), { pad: 3000 });
    const browser = browserAfter({}, res);
    expect(browser[NEXT_PATH_COOKIE_NAME]).toBe('/dashboard/users?tab=a');
    expect(await refreshTokenIn(browser)).toBe('refresh-new');
  });

  it.each([
    ['/auth/impersonate', {}],
    ['/dashboard', { [IMPERSONATION_COOKIE_NAME]: 'fixture' }],
  ])('%s in a support session: no auth call, no cookie', async (path, extra) => {
    const { res, calls } = await run({ path }, { ...expired(3000), ...extra }, { pad: 3000 });
    // The library can start a refresh in the background: give it time to show.
    await new Promise((r) => setTimeout(r, 5));
    expect(calls).toEqual([]);
    expect(res.headers.get('location')).toBeNull();
    expect(res.headers.getSetCookie()).toEqual([]);
  });
});

describe('no refresh, no cookie', () => {
  // The library refreshes when LESS than 90 s are left. The clock is held on a
  // whole second, because expires_at has no milliseconds.
  it.each([
    [90, 0],
    [91, 0],
    [3600, 0],
    [89, 1],
  ])('session with %i s left -> %i refresh', async (left, refreshes) => {
    jest.spyOn(Date, 'now').mockReturnValue(1_800_000_000_000);
    for (const pad of [0, 3000]) {
      for (const [, exit] of [...PASSES, ...REDIRECTS]) {
        const { res, calls } = await run(exit, toCookies(session('old', USER, left, pad)), { pad });
        expect(calls.filter((c) => c === '/auth/v1/token')).toHaveLength(refreshes);
        expect(sessionLines(res).length > 0).toBe(refreshes > 0);
        expect(res.headers.has('cache-control')).toBe(refreshes > 0);
      }
    }
  });

  it('a bare JSON auth cookie is still hidden from the library', async () => {
    const jar = { [KEY]: JSON.stringify(session('old', USER, -60, 0)) };
    const { res, calls } = await run({ path: '/dashboard' }, jar, { pad: 0 });
    expect(calls).toEqual([]);
    expect(res.headers.get('location')).toBe(`${ORIGIN}/login?redirectTo=%2Fdashboard`);
    expect(sessionLines(res)).toEqual([]);
  });
});

describe('the session has ended', () => {
  const REFUSED = { status: 400, code: 'refresh_token_not_found' };
  const GONE = { status: 403, body: { code: 'session_not_found', message: 'gone' } };

  it.each([0, 3000, 5000])('refresh refused, padding %i: the /login redirect sends no cookie', async (pad) => {
    const { res } = await run({ path: '/dashboard' }, expired(pad), REFUSED);
    expect(res.headers.get('location')).toBe(`${ORIGIN}/login?redirectTo=%2Fdashboard`);
    expect(sessionLines(res)).toEqual([]);
    expect(res.headers.has('cache-control')).toBe(false);
  });

  it.each([0, 3000, 5000])('refresh refused, padding %i: /login itself removes the old cookies', async (pad) => {
    const jar = expired(pad);
    const { res } = await run({ path: '/login' }, jar, REFUSED);
    expect(res.headers.get('location')).toBeNull();
    expect(authCookieNames(browserAfter(jar, res))).toEqual([]);
    expect(authCookieNames(renderSees(res))).toEqual([]);
  });

  // Two writes in one request: TOKEN_REFRESHED, then SIGNED_OUT.
  it.each(SHAPES)('cookies %s, then the user read says the session is gone: every cookie is removed', async (_shape, { before, after }) => {
    const jar = expired(before);
    const { res } = await run({ path: '/login', user: GONE }, jar, { pad: after });
    expect(authCookieNames(browserAfter(jar, res))).toEqual([]);
    const redirect = await run({ path: '/dashboard', user: GONE }, jar, { pad: after });
    expect(sessionLines(redirect.res)).toEqual([]);
  });
});

describe('a sign-in callback is left to its route', () => {
  describe.each(['/auth/callback', '/auth/setup/callback'])('%s', (path) => {
    it.each([
      ['signed out', null, false],
      ['valid', 3600, false],
      ['under 90 s left', 60, false],
      ['expired, refreshable', -60, false],
      ['expired, refused', -60, true],
    ] as const)('%s: no auth call, no cookie, the request passes unchanged', async (_state, left, refused) => {
      for (const pad of [0, 3000, 5000]) {
        const jar = {
          ...(left === null ? {} : toCookies(session('old', USER, left, pad))),
          ...toCookies('fixture-verifier', VERIFIER),
        };
        const token = refused ? { status: 400, code: 'refresh_token_not_found' } : { pad };
        for (const query of ['?code=c', '?error=access_denied', '']) {
          const { res, calls } = await run({ path: path + query }, jar, token);
          // The library can start a refresh in the background: give it time to show.
          await new Promise((r) => setTimeout(r, 2));
          expect(calls).toEqual([]);
          expect(res.status).toBe(200);
          expect(res.headers.get('location')).toBeNull();
          expect(res.headers.getSetCookie()).toEqual([]);
          expect(renderSees(res)).toEqual(jar);
        }
      }
    });
  });
});

describe('a failed sign-in is shown, not forwarded', () => {
  it.each(['/login?error=auth_failed', '/setup?error=auth_failed'])('%s, signed in: stays, session kept', async (path) => {
    for (const pad of [0, 3000]) {
      const valid = await run({ path }, toCookies(session('old', USER, 3600, pad)), { pad });
      expect([valid.res.status, valid.res.headers.get('location')]).toEqual([200, null]);
      expect(valid.res.headers.getSetCookie()).toEqual([]);
      const old = expired(pad);
      const refreshed = await run({ path }, old, { pad });
      expect([refreshed.res.status, refreshed.res.headers.get('location')]).toEqual([200, null]);
      expect(await refreshTokenIn(browserAfter(old, refreshed.res))).toBe('refresh-new');
    }
  });
});

describe('a sign-in callback keeps its code verifier', () => {
  const REFUSED = { status: 400, code: 'refresh_token_not_found' };
  const STATES: [string, number | null, AuthServer['token'] | null][] = [
    ['signed out', null, null],
    ['valid', 3600, null],
    ['under 90 s left', 60, null],
    ['expired, refreshable', -60, null],
    ['expired, refused', -60, REFUSED],
  ];
  // '/' stands for another tab: the middleware refreshes there, not on the callback.
  describe.each(['/', '/auth/callback', '/auth/setup/callback'])('%s', (path) => {
    it.each(STATES)('%s', async (_state, left, refusal) => {
      for (const pad of [0, 3000]) {
        const jar = {
          ...(left === null ? {} : toCookies(session('old', USER, left, pad))),
          ...toCookies('fixture-verifier', VERIFIER),
        };
        const { res } = await run({ path: `${path}?code=c` }, jar, refusal ?? { pad });
        expect(renderSees(res)[VERIFIER]).toBe(jar[VERIFIER]);
        expect(browserAfter(jar, res)[VERIFIER]).toBe(jar[VERIFIER]);
        expect(await exchange(res)).toBe('refresh-signin');
      }
    });
  });
});

describe('the clearing exit', () => {
  it.each(CLEARING)('%s: still clears, after a refresh and without one', async (_name, exit) => {
    for (const left of [-60, 3600]) {
      const jar = toCookies(session('old', USER, left, 3000));
      const { res } = await run(exit, jar, { pad: 3000 });
      expect(res.headers.get('location')).toBe(`${ORIGIN}/login`);
      expect(authCookieNames(browserAfter(jar, res))).toEqual([]);
      expect(sessionLines(res).some((l) => l.includes('Max-Age=34560000'))).toBe(false);
    }
  });
});

/** Error codes that do NOT keep a signed-in person on the page. */
const FORWARDED_ERRORS: [string, Exit][] = [
  ['/login, not_authorized', { path: '/login?error=not_authorized' }],
  ['/login, unknown error', { path: '/login?error=x' }],
  ['/login, near-miss error', { path: '/login?error=auth_failed_x' }],
  ['/login, no_code', { path: '/login?error=no_code' }],
  ['/setup, no_tenant', { path: '/setup?error=no_tenant' }],
  ['/setup, not_authorized', { path: '/setup?error=not_authorized' }],
];

/** The snapshot was written by the middleware as it was before each change of BACKLOG-4303. */
describe('who goes where', () => {
  it('status and Location of every exit, for every session state', async () => {
    const table: Record<string, string> = {};
    for (const [name, exit] of [...PASSES, ...REDIRECTS, ...CLEARING, ...FORWARDED_ERRORS]) {
      for (const pad of [0, 3000]) {
        const states: [string, Jar, AuthServer['token']][] = [
          ['signed out', {}, { pad }],
          ['valid', toCookies(session('old', USER, 3600, pad)), { pad }],
          ['refreshed', expired(pad), { pad }],
          ['refresh refused', expired(pad), { status: 400, code: 'refresh_token_not_found' }],
        ];
        for (const [state, jar, token] of states) {
          const { res } = await run(exit, jar, token);
          table[`${name} | ${state} | padding ${pad}`] = `${res.status} ${res.headers.get('location') ?? '-'}`;
        }
      }
    }
    expect(table).toMatchSnapshot();
  });
});
