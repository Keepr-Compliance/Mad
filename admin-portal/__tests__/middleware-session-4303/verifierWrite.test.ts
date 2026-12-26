/**
 * The middleware leaves out REMOVALS of the code verifier, never a new one. BACKLOG-4303.
 *
 * The middleware itself never starts a sign-in, so this makes its own client do
 * it: the verifier is written by the real library, through the real adapter.
 */
import { expect, it, vi } from 'vitest';
import { middleware } from '@/middleware';
import { SUPABASE_URL, VERIFIER, browserAfter, renderSees, request } from './harness';

vi.mock('@supabase/ssr', async (importActual) => {
  const actual = await importActual<typeof import('@supabase/ssr')>();
  return {
    ...actual,
    createServerClient: (...args: Parameters<typeof actual.createServerClient>) => {
      const client = actual.createServerClient(...args);
      client.auth.getUser = (async () => {
        await client.auth.signInWithOAuth({ provider: 'azure', options: { skipBrowserRedirect: true } });
        return { data: { user: null }, error: null };
      }) as unknown as typeof client.auth.getUser;
      return client;
    },
  };
});

it('a new verifier is written to the browser and to the page render', async () => {
  process.env.NEXT_PUBLIC_SUPABASE_URL = SUPABASE_URL;
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon-fixture';
  const res = await middleware(request('https://portal.test', '/login', {}));
  const written = browserAfter({}, res)[VERIFIER];
  expect(written).toMatch(/^base64-/);
  expect(renderSees(res)[VERIFIER]).toBe(written);
});
