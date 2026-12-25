// @vitest-environment jsdom

/**
 * BACKLOG-4292 PR-3: the sidebar's Decisions entry and its "waiting on you" count:
 * pm_decisions_waiting_count().open on the browser client (captured: open 3), only with
 * PM view, hidden at 0 (DERIVED) and on an error, refreshed after a decision write
 * (the pm-decisions-changed event) without a reload. Pattern: sender-rules-4186/sidebar.test.tsx.
 */
import React from 'react';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { waitingCaptured, waitingNone } from './listFixtures';

const state = vi.hoisted(() => ({
  waiting: null as unknown,
  error: null as unknown,
  allow: null as null | Set<string>,
  calls: [] as string[],
  session: null as null | { access_token: string },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/dashboard/pm/backlog',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'user-test', email: 'someone@example.test', user_metadata: {} }, signOut: vi.fn() }),
}));
vi.mock('@/components/providers/PermissionsProvider', () => ({
  usePermissions: () => ({
    hasPermission: (p: string) => (state.allow ? state.allow.has(p) : true),
    roleName: 'Admin',
    loading: false,
  }),
}));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: { getSession: async () => ({ data: { session: state.session }, error: null }) },
    rpc: async (fn: string) => {
      state.calls.push(fn);
      if (fn === 'pm_decisions_waiting_count') return { data: state.waiting, error: state.error };
      return { data: [], error: null };
    },
  }),
}));

import { Sidebar } from '@/components/layout/Sidebar';
import { DECISIONS_CHANGED_EVENT } from '@/app/dashboard/pm/decisions/components/useDecisionActions';
import { PERMISSIONS } from '@/lib/permissions';

const aside = () => document.querySelector('[data-testid="desktop-sidebar"]') as HTMLElement;
const decisionsLink = () =>
  within(aside())
    .getAllByRole('link')
    .find((a) => a.getAttribute('href') === '/dashboard/pm/decisions') as HTMLElement;
const countCalls = () => state.calls.filter((c) => c === 'pm_decisions_waiting_count').length;

beforeEach(() => {
  state.waiting = waitingCaptured;
  state.error = null;
  state.allow = null;
  state.calls = [];
  state.session = { access_token: 'token-test' };
});
afterEach(cleanup);

describe('sidebar Decisions entry (BACKLOG-4292 PR-3)', () => {
  it('sits after Backlog and shows the open count', async () => {
    render(<Sidebar collapsed={false} onToggle={() => {}} />);
    const link = decisionsLink();
    expect(link.textContent).toContain('Decisions');
    const hrefs = within(aside()).getAllByRole('link').map((a) => a.getAttribute('href'));
    expect(hrefs.indexOf('/dashboard/pm/decisions')).toBe(hrefs.indexOf('/dashboard/pm/backlog') + 1);
    expect((await within(link).findByTestId('decisions-waiting-count')).textContent).toBe('3');
  });

  it('refreshes after a decision write, without a reload', async () => {
    render(<Sidebar collapsed={false} onToggle={() => {}} />);
    await within(decisionsLink()).findByTestId('decisions-waiting-count');
    state.waiting = { open: 2, agent_wrote_last: 1 };
    await act(async () => {
      window.dispatchEvent(new Event(DECISIONS_CHANGED_EVENT));
    });
    await waitFor(() => expect(within(decisionsLink()).getByTestId('decisions-waiting-count').textContent).toBe('2'));
  });

  it('no pill at 0 (DERIVED) or on an error', async () => {
    state.waiting = waitingNone;
    render(<Sidebar collapsed={false} onToggle={() => {}} />);
    await waitFor(() => expect(countCalls()).toBeGreaterThan(0));
    expect(within(decisionsLink()).queryByTestId('decisions-waiting-count')).toBeNull();
    cleanup();
    state.waiting = null;
    state.error = { code: '42501', message: 'Access denied: internal role required', details: null, hint: null };
    render(<Sidebar collapsed={false} onToggle={() => {}} />);
    await waitFor(() => expect(countCalls()).toBeGreaterThan(1));
    expect(within(decisionsLink()).queryByTestId('decisions-waiting-count')).toBeNull();
  });

  it('without PM view: no entry and no count call', async () => {
    state.allow = new Set([PERMISSIONS.DASHBOARD_VIEW]);
    render(<Sidebar collapsed={false} onToggle={() => {}} />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(document.querySelector('a[href="/dashboard/pm/decisions"]')).toBeNull();
    expect(countCalls()).toBe(0);
  });
});

describe('collapsed sidebar (SR U-c)', () => {
  it('the entry is a Projects sub-item and no sub-item is drawn when collapsed, so no pill either; no other count pill exists to match', async () => {
    render(<Sidebar collapsed onToggle={() => {}} />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(document.querySelector('a[href="/dashboard/pm/decisions"]')).toBeNull();
    expect(screen.queryByTestId('decisions-waiting-count')).toBeNull();
  });
});
