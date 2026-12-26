// @vitest-environment jsdom

/**
 * Nothing written in the address is shown on the sign-in pages: the error CODE
 * picks one of our own sentences. BACKLOG-4303.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import React, { type ReactElement } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

let search = new URLSearchParams();
let mockUser: object | null = null;
const mockRouter = { replace: vi.fn(), push: vi.fn() };
vi.mock('next/navigation', () => ({ useSearchParams: () => search, useRouter: () => mockRouter }));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: {
      getUser: async () => ({ data: { user: mockUser }, error: null }),
      getSession: async () => ({ data: { session: null }, error: null }),
    },
  }),
}));

import LoginPage from '@/app/login/page';

const FAILED = 'Authentication failed. Please try again.';
const CANCELLED = 'Sign-in was cancelled.';
const STILL = 'Sign-in did not finish. You are still signed in.';

/** The page, and whether it says so to a person who is still signed in. */
const PAGES: [string, () => ReactElement, boolean][] = [['/login', LoginPage, true]];

/** [address after the #, the sentence shown to a signed-out person] */
const CRAFTED: [string, string][] = [
  ['error=access_denied&error_description=Some+crafted+words', CANCELLED],
  ['error=server_error&error_description=Some+crafted+words', FAILED],
  ['error=ACCESS_DENIED&error_description=crafted', FAILED],
  ['error=access_denied_crafted', FAILED],
  ['error=crafted', FAILED],
  ['error=constructor&error_description=crafted', FAILED],
  ['error_code=crafted', FAILED],
  ['error_description=crafted', FAILED],
  ['error_description=%3Cimg+src%3Dx+onerror%3D%22crafted%22%3E', FAILED],
  ['error=access_denied&error_description=crafted%E0%A4%A', CANCELLED],
];

afterEach(() => {
  cleanup();
  window.location.hash = '';
});

async function open(Page: () => ReactElement, query: string, hash: string, user: object | null) {
  search = new URLSearchParams(query);
  window.location.hash = hash;
  mockUser = user;
  render(<Page />);
  await act(async () => void (await new Promise((r) => setTimeout(r, 20))));
}
const alertText = () =>
  screen.queryByRole('alert')?.textContent ?? screen.getByText('Sign in failed').nextElementSibling?.textContent;

for (const [path, Page, saysStill] of PAGES) {
  it.each(CRAFTED)(`${path}#%s`, async (hash, text) => {
    for (const query of ['', 'error=auth_failed']) {
      await open(Page, query, hash, null);
      expect(alertText()).toBe(text);
      expect(document.body.innerHTML.toLowerCase()).not.toContain('crafted');
      cleanup();
    }
    if (!saysStill) return;
    await open(Page, 'error=auth_failed', hash, { id: 'user-a' });
    expect(alertText()).toBe(STILL);
    expect(document.body.innerHTML.toLowerCase()).not.toContain('crafted');
  });
}

const BUILT_IN = ['constructor', 'toString', 'hasOwnProperty', '__proto__', 'valueOf'];
for (const [path, Page] of PAGES) {
  // An unknown code shows no error box. The built-in names are unknown codes.
  it.each(['not_a_code', ...BUILT_IN])(`${path}?error=%s: the page, without an error box`, async (code) => {
    for (const user of [null, { id: 'user-a' }]) {
      await open(Page, `error=${code}`, '', user);
      expect(screen.queryByRole('alert')).toBeNull();
      expect(screen.getByRole('button', { name: /with Microsoft/ })).toBeTruthy();
      cleanup();
    }
  });
}
