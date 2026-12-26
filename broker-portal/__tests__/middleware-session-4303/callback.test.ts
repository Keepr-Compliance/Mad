/**
 * Signed in as A, signing in as B: the browser ends with B's session and only
 * B's cookies, whichever of the two writers (middleware, callback route) has
 * its cookies applied last. BACKLOG-4303.
 *
 * The route's cookies come from the portal's own createClient() with the real
 * library; only next/headers' store and the network are replaced.
 *
 * @jest-environment node
 */
import { readFileSync, readdirSync } from 'fs';
import { join, relative } from 'path';
import { middleware } from '@/middleware';
import { createClient } from '@/lib/supabase/server';
import { GET } from '@/app/auth/callback/route';
import { GET as SETUP_GET } from '@/app/auth/setup/callback/route';
import {
  KEY,
  SUPABASE_URL,
  VERIFIER,
  browserAfterLines,
  refreshTokenIn,
  renderSees,
  request,
  serve,
  session,
  toCookies,
  type Jar,
} from './harness';

interface Written {
  name: string;
  value: string;
  maxAge?: number;
}
/** next/headers' cookie store in a route: reads the request, keeps the last write of each name. */
let mockSeen: Jar = {};
let mockWritten = new Map<string, Written>();
const mockStore = {
  get: (name: string) => (name in mockSeen ? { name, value: mockSeen[name] } : undefined),
  set: (c: Written) => {
    mockSeen[c.name] = c.value;
    mockWritten.delete(c.name);
    mockWritten.set(c.name, c);
  },
};
jest.mock('next/headers', () => ({ cookies: async () => mockStore }));

const A = 'user-a';
const realFetch = globalThis.fetch;
beforeEach(() => {
  process.env.NEXT_PUBLIC_SUPABASE_URL = SUPABASE_URL;
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon-fixture';
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  jest.restoreAllMocks();
  globalThis.fetch = realFetch;
});

const REFUSED = { status: 400, code: 'refresh_token_not_found' };
const STATES: [string, number | null, boolean][] = [
  ['signed out', null, false],
  ['valid', 3600, false],
  ['under 90 s left', 60, false],
  ['expired, refreshable', -60, false],
  ['expired, refused', -60, true],
];
const PADS = [0, 3000, 5000];
/** Which answer would come first, if the route's client also refreshed A. It must not. */
const DELAYS = [
  { token: 0, pkce: 15 },
  { token: 15, pkce: 0 },
];

for (const path of ['/auth/callback', '/auth/setup/callback']) {
  it.each(STATES)(`${path}, A %s: B in both cookie orders`, async (_state, left, refused) => {
    for (const padA of PADS)
      for (const padB of PADS)
        for (const delay of DELAYS) {
          const calls = serve(A, { token: refused ? REFUSED : { pad: padA }, signin: { pad: padB }, delay }, () => ({ body: null }));
          const jar = {
            ...(left === null ? {} : toCookies(session('old', A, left, padA))),
            ...toCookies('fixture-verifier', VERIFIER),
          };
          const res = await middleware(request('https://portal.test', `${path}?code=c`, jar));
          mockSeen = renderSees(res);
          mockWritten = new Map();
          const supabase = await createClient({ signInCallback: true });
          const { error } = await supabase.auth.exchangeCodeForSession('c');
          expect(error).toBeNull();
          await supabase.auth.getUser();
          const route = [...mockWritten.values()].map(
            (c) => `${c.name}=${encodeURIComponent(c.value)}; Max-Age=${c.maxAge}`
          );
          const mw = res.headers.getSetCookie();
          const onlyB = Object.keys(toCookies(session('signin', A, 3600, padB))).sort();
          for (const lines of [[...mw, ...route], [...route, ...mw]]) {
            const browser = browserAfterLines(jar, lines);
            expect(await refreshTokenIn(browser)).toBe('refresh-signin');
            expect(Object.keys(browser).filter((n) => n.startsWith(KEY)).sort()).toEqual(onlyB);
          }
          await new Promise((r) => setTimeout(r, 20));
          // One token call: the exchange. A is never refreshed.
          expect(calls.filter((c) => c === '/auth/v1/token')).toHaveLength(1);
        }
  });
}

const ROUTES = [
  ['/auth/callback', GET, '/login?error=auth_failed'],
  ['/auth/setup/callback', SETUP_GET, '/setup?error=auth_failed'],
] as const;
for (const [path, route, lands] of ROUTES) {
  it.each(STATES)(`${path}, A %s, B's exchange is refused: the error page, A untouched`, async (_state, left, refused) => {
    for (const padA of PADS)
      for (const delay of DELAYS) {
        const calls = serve(
          A,
          { token: refused ? REFUSED : { pad: padA }, signin: { status: 400, code: 'bad_code_verifier' }, delay },
          () => ({ body: null })
        );
        const jar = {
          ...(left === null ? {} : toCookies(session('old', A, left, padA))),
          ...toCookies('fixture-verifier', VERIFIER),
        };
        const url = `https://portal.test${path}?code=c`;
        const res = await middleware(request('https://portal.test', `${path}?code=c`, jar));
        mockSeen = renderSees(res);
        mockWritten = new Map();
        const answer = await route(new Request(url, { headers: { cookie: res.headers.get('x-middleware-request-cookie') ?? '' } }));
        expect(answer.headers.get('location')).toBe(`https://portal.test${lands}`);
        await new Promise((r) => setTimeout(r, 20));
        expect(calls).toEqual(['/auth/v1/token']);
        expect([...mockWritten.keys()]).toEqual([]);

        // The page it leads to: its middleware does the refresh, or the removal.
        const page = await middleware(request('https://portal.test', lands, jar));
        expect(page.headers.get('location')).toBeNull();
        const held = await refreshTokenIn(browserAfterLines(jar, page.headers.getSetCookie()));
        expect(held).toBe(left === null || refused ? null : left < 90 ? 'refresh-new' : 'refresh-old');
      }
  });
}

it('every other client reads the session as it is', async () => {
  serve(A, { token: { pad: 0 } }, () => ({ body: null }));
  mockSeen = toCookies(session('old', A, 3600, 3000));
  mockWritten = new Map();
  const { data } = await (await createClient()).auth.getSession();
  expect(data.session?.refresh_token).toBe('refresh-old');
  const callback = await (await createClient({ signInCallback: true })).auth.getSession();
  expect(callback.data.session).toBeNull();
});

it('only the callback routes ask for the callback client', () => {
  const root = join(__dirname, '../..');
  const files = ['app', 'lib', 'components'].flatMap((dir) =>
    readdirSync(join(root, dir), { recursive: true, encoding: 'utf8' }).map((f) => join(root, dir, f))
  );
  const users = files.filter(
    (f) => /\.tsx?$/.test(f) && !f.includes('__tests__') && /signInCallback:\s*true/.test(readFileSync(f, 'utf8'))
  );
  expect(users.map((f) => relative(root, f).replace(/\\/g, '/')).sort()).toEqual(['app/auth/callback/route.ts', 'app/auth/setup/callback/route.ts']);
});
