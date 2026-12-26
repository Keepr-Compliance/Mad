/** The sign-in page after a failed sign-in, for a person who still has a session. BACKLOG-4303. */
import { act, cleanup, render, screen } from '@testing-library/react';
import React, { type ReactElement } from 'react';

let search = new URLSearchParams();
let mockUser: object | null = null;
let mockAsked = 0;
const mockReplace = jest.fn();
const mockRouter = { replace: mockReplace, push: jest.fn() };
jest.mock('next/navigation', () => ({ useSearchParams: () => search, useRouter: () => mockRouter }));
jest.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: {
      getUser: async () => {
        mockAsked += 1;
        return { data: { user: mockUser }, error: null };
      },
    },
  }),
}));

import LoginPage from '@/app/login/page';
import SetupPage from '@/app/setup/page';

const STILL = 'Sign-in did not finish. You are still signed in.';
const FAILED = 'Authentication failed. Please try again.';
const button = () => screen.queryByRole('link', { name: 'Continue to dashboard' });
const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 20))));

async function open(Page: () => ReactElement, query: string, user: object | null) {
  search = new URLSearchParams(query);
  mockUser = user;
  mockAsked = 0;
  render(<Page />);
  await settle();
}

beforeEach(() => mockReplace.mockClear());
afterEach(() => {
  cleanup();
  window.location.hash = '';
});

const PAGES = [['login', LoginPage, 'error=auth_failed'], ['setup', SetupPage, 'error=auth_failed']] as const;

it.each(PAGES)('%s, signed in: says so and offers the dashboard', async (_n, Page, query) => {
  await open(Page, query, { id: 'user-a' });
  expect(screen.getByRole('alert').textContent).toBe(STILL);
  expect(button()?.getAttribute('href')).toBe('/dashboard');
  expect(button()?.className).toMatch(/\bborder\b/);
  expect(mockReplace).not.toHaveBeenCalled();
});

it.each(PAGES)('%s, signed out: the error, no button', async (_n, Page, query) => {
  await open(Page, query, null);
  expect(screen.getByRole('alert').textContent).toBe(FAILED);
  expect(button()).toBeNull();
});

it.each(PAGES)('%s, signed in, with a reason in the address: both are shown', async (_n, Page, query) => {
  window.location.hash = '#error=access_denied&error_description=The+request+was+cancelled';
  await open(Page, query, { id: 'user-a' });
  expect(screen.getByRole('alert').textContent).toBe(`The request was cancelled${STILL}`);
});

it.each(['', 'error=not_authorized', 'error=org_not_setup', 'error=no_code'])('login ?%s: never asks, no button', async (query) => {
  await open(LoginPage, query, { id: 'user-a' });
  expect(mockAsked).toBe(0);
  expect(button()).toBeNull();
});

it.each(['', 'error=no_tenant', 'error=not_authorized'])('setup ?%s, signed in: goes to the dashboard as before', async (query) => {
  await open(SetupPage, query, { id: 'user-a' });
  expect(mockReplace.mock.calls).toEqual([['/dashboard']]);
  expect(button()).toBeNull();
});
