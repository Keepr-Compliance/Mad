/**
 * BACKLOG-4303: runs the REAL middleware with the REAL @supabase/ssr and
 * @supabase/supabase-js. Only the network (`fetch`) is replaced.
 *
 * The incoming cookies are cut by the library's own encoder and chunker, in the
 * way applyServerStorage does it (@supabase/ssr dist/module/cookies.js:337-341),
 * and what the middleware sends is read back through a cookie jar and the
 * library's own combineChunks. Names, chunk counts and sizes are never typed in.
 *
 * The same file is in both portals (they share no test package).
 */

import { combineChunks, createChunks, createServerClient, stringFromBase64URL, stringToBase64URL } from '@supabase/ssr';
import { NextRequest } from 'next/server';

export const SUPABASE_URL = 'https://fixtureref.supabase.co';
/** The storage key supabase-js derives from SUPABASE_URL. */
export const KEY = 'sb-fixtureref-auth-token';

/** Where the library keeps the PKCE code verifier between the sign-in click and the callback. */
export const VERIFIER = `${KEY}-code-verifier`;

export type Jar = Record<string, string>;
/** How many characters of padding the session carries: sets the cookie count. */
export type Size = number;

function user(id: string, pad: Size) {
  return {
    id,
    aud: 'authenticated',
    role: 'authenticated',
    email: 'person@example.test',
    app_metadata: { provider: 'azure', providers: ['azure'] },
    user_metadata: { full_name: 'x'.repeat(pad) },
    created_at: '2026-01-01T00:00:00.000Z',
  };
}

/** The body GoTrue answers to a refresh; `expiresIn` seconds from now. */
export function session(tag: 'old' | 'new' | 'signin', userId: string, expiresIn: number, pad: Size) {
  return {
    access_token: `access-${tag}`,
    token_type: 'bearer',
    expires_in: 3600,
    expires_at: Math.floor(Date.now() / 1000) + expiresIn,
    refresh_token: `refresh-${tag}`,
    user: user(userId, pad),
  };
}

export function toCookies(value: unknown, key = KEY): Jar {
  const encoded = `base64-${stringToBase64URL(JSON.stringify(value))}`;
  return Object.fromEntries(createChunks(key, encoded).map((c) => [c.name, c.value]));
}

/** The refresh token a browser holding `jar` would use, or null when its session cannot be read. */
export async function refreshTokenIn(jar: Jar): Promise<string | null> {
  const joined = await combineChunks(KEY, (name) => jar[name] ?? null);
  if (!joined) return null;
  try {
    return JSON.parse(stringFromBase64URL(joined.replace(/^base64-/, ''))).refresh_token;
  } catch {
    return null;
  }
}

export const authCookieNames = (jar: Jar) => Object.keys(jar).filter((n) => n.startsWith(KEY)).sort();

/** `jar` after a browser has stored what `res` sent. */
export const browserAfter = (jar: Jar, res: Response): Jar => browserAfterLines(jar, res.headers.getSetCookie());

export function browserAfterLines(jar: Jar, lines: string[]): Jar {
  const next = { ...jar };
  for (const line of lines) {
    const [pair, ...attrs] = line.split('; ');
    const eq = pair.indexOf('=');
    const name = pair.slice(0, eq);
    const gone = attrs.includes('Max-Age=0') || attrs.includes('Expires=Thu, 01 Jan 1970 00:00:00 GMT');
    if (gone) delete next[name];
    else next[name] = decodeURIComponent(pair.slice(eq + 1));
  }
  return next;
}

/** The auth cookies the page render receives: the middleware's request override. */
export function renderSees(res: Response): Jar {
  const header = res.headers.get('x-middleware-request-cookie') ?? '';
  const out: Jar = {};
  for (const part of header.split('; ')) {
    const eq = part.indexOf('=');
    if (eq > 0 && part.slice(eq + 1)) out[part.slice(0, eq)] = decodeURIComponent(part.slice(eq + 1));
  }
  return out;
}

export interface AuthServer {
  /** POST /token: a new session of this size, or a refusal with this status. */
  token: { pad: Size } | { status: number; code: string };
  /** The callback's exchange: the new account's session size, or a refusal. And answer delays in ms. */
  signin?: { pad: Size } | { status: number; code: string };
  delay?: { token: number; pkce: number };
  /** GET /user: the user, or this status and body. */
  user?: { status: number; body: unknown };
}

type Rest = (table: string) => { status?: number; body: unknown };

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    // auth-js reads an error's `code` only when the server states this version.
    headers: { 'content-type': 'application/json', 'x-supabase-api-version': '2024-01-01' },
  });

/** Replaces `fetch`; returns the calls made, in order. */
export function serve(userId: string, auth: AuthServer, rest: Rest): string[] {
  const calls: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url);
    calls.push(url.pathname);
    const pkce = url.search === '?grant_type=pkce';
    if (auth.delay && url.pathname === '/auth/v1/token') {
      const ms = pkce ? auth.delay.pkce : auth.delay.token;
      await new Promise((r) => setTimeout(r, ms));
    }
    if (pkce) {
      const answer = auth.signin ?? { pad: 0 };
      return 'pad' in answer
        ? json(200, session('signin', userId, 3600, answer.pad))
        : json(answer.status, { code: answer.code, message: 'refused' });
    }
    if (url.pathname === '/auth/v1/token') {
      return 'pad' in auth.token
        ? json(200, session('new', userId, 3600, auth.token.pad))
        : json(auth.token.status, { code: auth.token.code, message: 'refused' });
    }
    if (url.pathname === '/auth/v1/user') {
      return auth.user ? json(auth.user.status, auth.user.body) : json(200, user(userId, 0));
    }
    const answer = rest(url.pathname.replace('/rest/v1/', ''));
    return json(answer.status ?? 200, answer.body);
  }) as typeof fetch;
  return calls;
}

export function request(origin: string, path: string, jar: Jar): NextRequest {
  const cookie = Object.entries(jar)
    .map(([n, v]) => `${n}=${encodeURIComponent(v)}`)
    .join('; ');
  return new NextRequest(`${origin}${path}`, cookie ? { headers: { cookie } } : undefined);
}

/** Session cookie counts before -> after the refresh, with the padding that produces them. */
export const SHAPES: [string, { before: Size; after: Size; names: string[] }][] = [
  ['1 -> 1', { before: 0, after: 0, names: [KEY] }],
  ['2 -> 2', { before: 3000, after: 3000, names: [`${KEY}.0`, `${KEY}.1`] }],
  ['3 -> 2', { before: 5000, after: 3000, names: [`${KEY}.0`, `${KEY}.1`] }],
  ['1 -> 2', { before: 0, after: 3000, names: [`${KEY}.0`, `${KEY}.1`] }],
  ['2 -> 1', { before: 3000, after: 0, names: [KEY] }],
];
export const count = (shape: string) => shape.split(' -> ').map(Number) as [number, number];

/** The callback's exchange, with the cookies the middleware forwarded to it: the session, or the error name. */
export async function exchange(res: Response): Promise<string | undefined> {
  const seen = renderSees(res);
  const client = createServerClient(SUPABASE_URL, 'anon-fixture', {
    cookies: { getAll: () => Object.entries(seen).map(([name, value]) => ({ name, value })), setAll: () => {} },
  });
  const { data, error } = await client.auth.exchangeCodeForSession('code');
  return error ? error.name : data.session.refresh_token;
}
