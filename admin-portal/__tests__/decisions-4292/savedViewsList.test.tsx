// @vitest-environment jsdom

/**
 * BACKLOG-4292: saved views on the decisions list (browser storage, no database).
 * - Save the current filters under a name; load one; delete one (asks first); a same name
 *   asks before replacing; 30 at most.
 * - Loading validates the stored values before they reach pm_list_decisions, and returns to
 *   page 1.
 * - Views are per signed-in user; storage that throws never breaks the page.
 * - Escape and an outside click close the menu.
 */
import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ok, resetRpc, rpcState, stubClient, type RpcHandler } from './rpcStub';
import { id } from './fixtures';
import { listCaptured, pageOf, rows120 } from './listFixtures';
import type { PmDecision } from '@/lib/pm-types';

const auth = vi.hoisted(() => ({ user: null as null | { id: string } }));
vi.mock('@/components/providers/AuthProvider', () => ({ useAuth: () => ({ user: auth.user }) }));
vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/dashboard/pm/decisions',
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

import { DecisionsList } from '@/app/dashboard/pm/decisions/DecisionsList';
import { resetViewerOwnerCache } from '@/lib/pm-decisions/use-viewer-is-decision-owner';
import { resetDecisionSessionState } from '@/app/dashboard/pm/decisions/components/useDecisionActions';

const USER_A = id(901);
const USER_B = id(902);
const keyFor = (u: string) => `decisions-saved-views:${u}`;

function pagedHandler(all: PmDecision[]): RpcHandler {
  return (params) => {
    if (params?.p_limit === 500) return { data: listCaptured, error: null };
    return { data: pageOf(all, Number(params?.p_limit), Number(params?.p_offset)), error: null };
  };
}

const mainCalls = () => rpcState.calls.filter((c) => c.fn === 'pm_list_decisions' && c.params?.p_limit !== 500);

function store(user: string, views: unknown[]) {
  window.localStorage.setItem(keyFor(user), JSON.stringify(views));
}

async function openList(user: string | null = USER_A) {
  auth.user = user ? { id: user } : null;
  resetViewerOwnerCache();
  resetRpc({
    pm_list_assignable_users: ok([]),
    pm_decision_viewer_is_owner: ok(false),
    pm_list_decisions: pagedHandler(rows120),
  });
  render(<DecisionsList initialView="cards" />);
  await screen.findByText('D-100');
  await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
}

// Both toolbars mount (CSS hides one); these tests drive the desktop menu.
const trigger = () => within(screen.getByTestId('desktop-toolbar')).getByRole('button', { name: /Saved views/ });
const panel = () => screen.getByRole('region', { name: 'Saved views' });
const openMenu = () => {
  fireEvent.click(trigger());
  return panel();
};

/** Sets Last written by = Others and moves to page 2, so a load must change both. */
async function filterAndPage() {
  fireEvent.click(screen.getByRole('button', { name: /Last written by/ }));
  fireEvent.click(screen.getByText('Others'));
  await waitFor(() => expect(mainCalls().at(-1)?.params?.p_last_by).toEqual(['agent']));
  // Close the filter dropdown before paging.
  fireEvent.mouseDown(document.body);
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  await waitFor(() => expect(mainCalls().at(-1)?.params?.p_offset).toBe(50));
  await screen.findByText('Showing 51-100 of 120');
}

/** Clicks a saved view and returns the next main list call. */
async function loadView(name: string) {
  const before = mainCalls().length;
  fireEvent.click(within(panel()).getByRole('button', { name }));
  await waitFor(() => expect(mainCalls().length).toBeGreaterThan(before));
  await act(async () => {
    await new Promise((r) => setTimeout(r, 10));
  });
  return mainCalls().at(-1)?.params;
}

beforeEach(() => {
  resetDecisionSessionState();
  auth.user = null;
  window.localStorage.clear();
  document.cookie = 'decisions-list-view=; path=/dashboard/pm/decisions; max-age=0';
  window.history.replaceState(null, '', '/dashboard/pm/decisions');
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('saved views: save, load, delete', () => {
  it('jsdom localStorage round-trips (precondition for every test below)', () => {
    window.localStorage.setItem('probe', '1');
    expect(window.localStorage.getItem('probe')).toBe('1');
  });

  it('starts empty with a short empty state', async () => {
    await openList();
    const p = openMenu();
    expect(within(p).getByText('No saved views yet.')).toBeTruthy();
    expect(within(p).getByText('Kept in this browser only.')).toBeTruthy();
    expect(trigger().getAttribute('aria-expanded')).toBe('true');
  });

  it('saves the current filters under a name; it appears in the menu and in storage', async () => {
    await openList();
    fireEvent.click(screen.getByRole('button', { name: /Last written by/ }));
    fireEvent.click(screen.getByText('Others'));
    await waitFor(() => expect(mainCalls().at(-1)?.params?.p_last_by).toEqual(['agent']));
    fireEvent.mouseDown(document.body);
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: /Save current filters/ }));
    fireEvent.change(within(p).getByRole('textbox', { name: 'View name' }), { target: { value: '  Others wrote last ' } });
    fireEvent.click(within(p).getByRole('button', { name: 'Save' }));
    expect(within(panel()).getByRole('button', { name: 'Others wrote last' })).toBeTruthy();
    expect(JSON.parse(window.localStorage.getItem(keyFor(USER_A)) as string)).toEqual([
      { name: 'Others wrote last', statuses: [], itemIds: [], lastBy: ['agent'] },
    ]);
  });

  it('load: pm_list_decisions gets exactly the stored filters and the first page', async () => {
    store(USER_A, [{ name: 'Mine', statuses: ['open', 'answered'], itemIds: [id(2)], lastBy: ['owner'] }]);
    await openList();
    await filterAndPage();
    openMenu();
    const params = await loadView('Mine');
    expect(params).toEqual({
      p_status: ['open', 'answered'],
      p_item_ids: [id(2)],
      p_last_by: ['owner'],
      p_search: null,
      p_sort: 'default',
      p_limit: 50,
      p_offset: 0,
    });
    expect(screen.queryByRole('region', { name: 'Saved views' })).toBeNull();
    expect(document.activeElement).toBe(trigger());
  });

  it('a stored view with only invalid values loads as no filters, first page', async () => {
    store(USER_A, [{ name: 'Bad', statuses: ['bogus'], itemIds: ['x'], lastBy: ['nobody'] }]);
    await openList();
    await filterAndPage();
    openMenu();
    const params = await loadView('Bad');
    expect(params).toMatchObject({ p_status: null, p_item_ids: null, p_last_by: null, p_offset: 0 });
  });

  it('a mixed stored view keeps only the valid values', async () => {
    store(USER_A, [
      {
        name: 'Mixed',
        statuses: ['bogus', 'withdrawn'],
        itemIds: ['x', id(2), `${id(3)}'); drop`],
        lastBy: ['nobody', 'owner'],
      },
    ]);
    await openList();
    await filterAndPage();
    openMenu();
    const params = await loadView('Mixed');
    expect(params).toMatchObject({
      p_status: ['withdrawn'],
      p_item_ids: [id(2)],
      p_last_by: ['owner'],
      p_offset: 0,
    });
  });

  it('a view whose item is not in the dropdown still loads; the item filter shows the count', async () => {
    const gone = id(99999);
    store(USER_A, [{ name: 'Gone item', statuses: [], itemIds: [gone], lastBy: [] }]);
    await openList();
    openMenu();
    const params = await loadView('Gone item');
    expect(params?.p_item_ids).toEqual([gone]);
    expect(screen.getByRole('button', { name: /All Backlog Items \(1\)/ })).toBeTruthy();
  });

  it('delete asks first; Keep keeps it, Delete removes it from the menu and storage', async () => {
    store(USER_A, [
      { name: 'One', statuses: [], itemIds: [], lastBy: [] },
      { name: 'Two', statuses: ['open'], itemIds: [], lastBy: [] },
    ]);
    await openList();
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: 'Delete One' }));
    expect(within(p).getByText('Delete “One”?')).toBeTruthy();
    fireEvent.click(within(p).getByRole('button', { name: 'Keep' }));
    expect(within(p).getByRole('button', { name: 'One' })).toBeTruthy();
    fireEvent.click(within(p).getByRole('button', { name: 'Delete One' }));
    fireEvent.click(within(p).getByRole('button', { name: 'Delete' }));
    expect(within(p).queryByRole('button', { name: 'One' })).toBeNull();
    expect(within(p).getByRole('button', { name: 'Two' })).toBeTruthy();
    expect(JSON.parse(window.localStorage.getItem(keyFor(USER_A)) as string)).toEqual([
      { name: 'Two', statuses: ['open'], itemIds: [], lastBy: [] },
    ]);
  });

  it('a same name asks before replacing', async () => {
    store(USER_A, [{ name: 'Mine', statuses: ['open'], itemIds: [], lastBy: [] }]);
    await openList();
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: /Save current filters/ }));
    fireEvent.change(within(p).getByRole('textbox', { name: 'View name' }), { target: { value: 'mine' } });
    fireEvent.click(within(p).getByRole('button', { name: 'Save' }));
    expect(within(p).getByText('“Mine” exists. Replace it?')).toBeTruthy();
    // Not written until confirmed.
    expect(JSON.parse(window.localStorage.getItem(keyFor(USER_A)) as string)[0].statuses).toEqual(['open']);
    fireEvent.click(within(p).getByRole('button', { name: 'Replace' }));
    expect(JSON.parse(window.localStorage.getItem(keyFor(USER_A)) as string)).toEqual([
      { name: 'mine', statuses: [], itemIds: [], lastBy: [] },
    ]);
  });

  it('at 30 views a new name is refused with a sentence', async () => {
    store(
      USER_A,
      Array.from({ length: 30 }, (_, i) => ({ name: `v${i}`, statuses: [], itemIds: [], lastBy: [] }))
    );
    await openList();
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: /Save current filters/ }));
    fireEvent.change(within(p).getByRole('textbox', { name: 'View name' }), { target: { value: 'one more' } });
    fireEvent.click(within(p).getByRole('button', { name: 'Save' }));
    expect(within(p).getByRole('alert').textContent).toBe('You have 30 saved views. Delete one to save another.');
    expect(JSON.parse(window.localStorage.getItem(keyFor(USER_A)) as string)).toHaveLength(30);
  });
});

describe('saved views: names, focus, a bad stored entry', () => {
  const HOSTILE = '<img src=x onerror=alert(1)>';

  it('a hostile name is literal text in the menu and both confirm sentences; no img exists', async () => {
    store(USER_A, [{ name: HOSTILE, statuses: [], itemIds: [], lastBy: [] }]);
    await openList();
    const p = openMenu();
    expect(within(p).getByRole('button', { name: HOSTILE }).textContent).toBe(HOSTILE);
    fireEvent.click(within(p).getByRole('button', { name: `Delete ${HOSTILE}` }));
    expect(within(p).getByText(`Delete “${HOSTILE}”?`)).toBeTruthy();
    fireEvent.click(within(p).getByRole('button', { name: 'Keep' }));
    fireEvent.click(within(p).getByRole('button', { name: /Save current filters/ }));
    fireEvent.change(within(p).getByRole('textbox', { name: 'View name' }), { target: { value: HOSTILE } });
    fireEvent.click(within(p).getByRole('button', { name: 'Save' }));
    expect(within(p).getByText(`“${HOSTILE}” exists. Replace it?`)).toBeTruthy();
    expect(document.querySelector('img')).toBeNull();
  });

  it('entering the delete confirm focuses Keep, the safe button', async () => {
    store(USER_A, [{ name: 'One', statuses: [], itemIds: [], lastBy: [] }]);
    await openList();
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: 'Delete One' }));
    expect(document.activeElement).toBe(within(p).getByRole('button', { name: 'Keep' }));
  });

  it('Enter right after the delete confirm appears keeps the view', async () => {
    store(USER_A, [{ name: 'One', statuses: [], itemIds: [], lastBy: [] }]);
    await openList();
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: 'Delete One' }));
    await userEvent.keyboard('{Enter}');
    expect(within(p).getByRole('button', { name: 'One' })).toBeTruthy();
    expect(JSON.parse(window.localStorage.getItem(keyFor(USER_A)) as string)).toHaveLength(1);
  });

  it('entering the replace confirm focuses Cancel', async () => {
    store(USER_A, [{ name: 'Mine', statuses: [], itemIds: [], lastBy: [] }]);
    await openList();
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: /Save current filters/ }));
    fireEvent.change(within(p).getByRole('textbox', { name: 'View name' }), { target: { value: 'mine' } });
    fireEvent.click(within(p).getByRole('button', { name: 'Save' }));
    expect(document.activeElement).toBe(within(p).getByRole('button', { name: 'Cancel' }));
  });

  it('a bad stored entry is skipped: the good views show, and a delete keeps the other good one', async () => {
    store(USER_A, [
      { name: 'Good1', statuses: [], itemIds: [], lastBy: [] },
      { name: 5 },
      { name: 'Good2', statuses: [], itemIds: [], lastBy: [] },
    ]);
    await openList();
    const p = openMenu();
    expect(within(p).getAllByTestId('saved-view')).toHaveLength(2);
    fireEvent.click(within(p).getByRole('button', { name: 'Delete Good1' }));
    fireEvent.click(within(p).getByRole('button', { name: 'Delete' }));
    expect(JSON.parse(window.localStorage.getItem(keyFor(USER_A)) as string).map((v: { name: string }) => v.name)).toEqual([
      'Good2',
    ]);
  });
});

describe('saved views: per user, storage failures, closing', () => {
  it('a second user sees none of the first user’s views', async () => {
    store(USER_A, [{ name: 'A only', statuses: [], itemIds: [], lastBy: [] }]);
    await openList(USER_B);
    const p = openMenu();
    expect(within(p).queryByRole('button', { name: 'A only' })).toBeNull();
    expect(within(p).getByText('No saved views yet.')).toBeTruthy();
  });

  it('no signed-in user: no menu', async () => {
    await openList(null);
    expect(screen.queryByRole('button', { name: /Saved views/ })).toBeNull();
  });

  it('storage throwing on read: the menu opens empty and the list still works', async () => {
    store(USER_A, [{ name: 'Hidden', statuses: [], itemIds: [], lastBy: [] }]);
    await openList();
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    const p = openMenu();
    expect(within(p).getByText('No saved views yet.')).toBeTruthy();
    expect(screen.getByText('Showing 1-50 of 120')).toBeTruthy();
  });

  it('storage throwing on write: save reports it in the menu', async () => {
    await openList();
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota');
    });
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: /Save current filters/ }));
    fireEvent.change(within(p).getByRole('textbox', { name: 'View name' }), { target: { value: 'Nope' } });
    fireEvent.click(within(p).getByRole('button', { name: 'Save' }));
    expect(within(p).getByRole('alert').textContent).toBe('Could not save: this browser is blocking storage.');
    expect(within(p).queryByRole('button', { name: 'Nope' })).toBeNull();
  });

  it('storage throwing on write: delete reports it and keeps the view', async () => {
    store(USER_A, [{ name: 'Stays', statuses: [], itemIds: [], lastBy: [] }]);
    await openList();
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota');
    });
    const p = openMenu();
    fireEvent.click(within(p).getByRole('button', { name: 'Delete Stays' }));
    fireEvent.click(within(p).getByRole('button', { name: 'Delete' }));
    expect(within(p).getByRole('alert').textContent).toBe('Could not delete: this browser is blocking storage.');
    expect(within(p).getByRole('button', { name: 'Stays' })).toBeTruthy();
  });

  it('Escape closes the menu and returns focus to the button', async () => {
    await openList();
    openMenu();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('region', { name: 'Saved views' })).toBeNull();
    expect(trigger().getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(trigger());
  });

  it('an outside click closes the menu; a click inside does not', async () => {
    await openList();
    const p = openMenu();
    fireEvent.mouseDown(within(p).getByText('No saved views yet.'));
    expect(screen.getByRole('region', { name: 'Saved views' })).toBeTruthy();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole('region', { name: 'Saved views' })).toBeNull();
  });
});
