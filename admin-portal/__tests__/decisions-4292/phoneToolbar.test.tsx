// @vitest-environment jsdom

/**
 * BACKLOG-4292: the decisions list toolbar below md (phone kit from @keepr/ui).
 * - The phone block sits in an md:hidden wrapper, the desktop controls in a hidden md:block one
 *   (CSS only: jsdom mounts both, so every phone query is scoped to the phone toolbar).
 * - Status, Filters (Backlog items + Last written by) and Sort open bottom sheets and drive the
 *   SAME state as the desktop controls: the next pm_list_decisions call carries the change.
 * - The Filters button counts how many of its two filters are active.
 * - One expand / collapse control acts on every listed card.
 */
import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ok, resetRpc, rpcState, stubClient, type RpcHandler } from './rpcStub';
import { listCaptured, pageOf, rows120 } from './listFixtures';
import type { DecisionListResponse, PmDecision } from '@/lib/pm-types';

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

const itemOptionsAnswer: DecisionListResponse = listCaptured;

function pagedHandler(all: PmDecision[]): RpcHandler {
  return (params) => {
    if (params?.p_limit === 500) return { data: itemOptionsAnswer, error: null };
    return { data: pageOf(all, Number(params?.p_limit), Number(params?.p_offset)), error: null };
  };
}

const mainCalls = () => rpcState.calls.filter((c) => c.fn === 'pm_list_decisions' && c.params?.p_limit !== 500);
const lastParams = () => mainCalls().at(-1)?.params;
const phone = () => screen.getByTestId('phone-toolbar');
const desktop = () => screen.getByTestId('desktop-toolbar');
const sheet = () => screen.getByRole('dialog');

async function openList(all: PmDecision[] = rows120, user: string | null = 'user-1') {
  auth.user = user ? { id: user } : null;
  resetViewerOwnerCache();
  resetRpc({ pm_list_assignable_users: ok([]), pm_decision_viewer_is_owner: ok(false), pm_list_decisions: pagedHandler(all) });
  render(<DecisionsList initialView="cards" />);
  await screen.findAllByText('D-100');
  await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
}

async function closeSheet() {
  fireEvent.click(within(sheet()).getByRole('button', { name: 'Done' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
}

beforeEach(() => {
  resetDecisionSessionState();
  window.localStorage.clear();
  window.history.replaceState(null, '', '/dashboard/pm/decisions');
});
afterEach(() => cleanup());

describe('phone toolbar (below md)', () => {
  it('phone block is md:hidden, desktop block is hidden below md, and each holds its own controls', async () => {
    await openList();
    const p = phone();
    const d = desktop();
    expect(p.className.split(/\s+/)).toContain('md:hidden');
    const dc = d.className.split(/\s+/);
    expect(dc).toContain('hidden');
    expect(dc).toContain('md:block');
    expect(p.contains(d) || d.contains(p)).toBe(false);
    // phone: search, Status, Filters, sort, Saved views, one expand control
    expect(within(p).getByRole('searchbox', { name: 'Search decisions' })).toBeTruthy();
    expect(within(p).getByRole('button', { name: 'Status: All' })).toBeTruthy();
    expect(within(p).getByRole('button', { name: 'Filters: None' })).toBeTruthy();
    expect(within(p).getByRole('button', { name: /^Sort: / })).toBeTruthy();
    expect(within(p).getByRole('button', { name: /Saved views/ })).toBeTruthy();
    expect(within(p).getAllByTestId('phone-expand-toggle')).toHaveLength(1);
    expect(within(p).queryByRole('button', { name: 'Expand all' })).toBeNull();
    // desktop controls are not in the phone block
    expect(within(p).queryByRole('combobox', { name: 'Sort' })).toBeNull();
    expect(within(d).getByRole('combobox', { name: 'Sort' })).toBeTruthy();
    expect(within(d).getByRole('button', { name: 'Expand all' })).toBeTruthy();
  });

  it('Status sheet: picking Open and Answered sets p_status, resets the page, and the button says so', async () => {
    await openList();
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(lastParams()?.p_offset).toBe(50));
    fireEvent.click(within(phone()).getByRole('button', { name: 'Status: All' }));
    fireEvent.click(within(sheet()).getByRole('option', { name: 'Open' }));
    await waitFor(() => expect(lastParams()?.p_status).toEqual(['open']));
    expect(lastParams()?.p_offset).toBe(0);
    fireEvent.click(within(sheet()).getByRole('option', { name: 'Answered' }));
    await waitFor(() => expect(lastParams()?.p_status).toEqual(['open', 'answered']));
    await closeSheet();
    expect(within(phone()).getByRole('button', { name: 'Status: 2 selected' })).toBeTruthy();
  });

  it('Filters count: 0, then 1 (two Last written by values), then 2 (a backlog item); a desktop change counts too', async () => {
    await openList();
    fireEvent.click(within(phone()).getByRole('button', { name: 'Filters: None' }));
    const lastBy = within(sheet()).getByRole('listbox', { name: 'Last written by' });
    fireEvent.click(within(lastBy).getByRole('option', { name: 'Others' }));
    await waitFor(() => expect(lastParams()?.p_last_by).toEqual(['agent']));
    fireEvent.click(within(lastBy).getByRole('option', { name: 'Owner' }));
    await waitFor(() => expect(lastParams()?.p_last_by).toEqual(['agent', 'owner']));
    await closeSheet();
    // two values in ONE filter still count as one active filter
    expect(within(phone()).getByRole('button', { name: 'Filters: 1 active' })).toBeTruthy();
    fireEvent.click(within(phone()).getByRole('button', { name: 'Filters: 1 active' }));
    const items = within(sheet()).getByRole('listbox', { name: 'Backlog items' });
    fireEvent.click(within(items).getAllByRole('option')[0]);
    await waitFor(() => expect((lastParams()?.p_item_ids as string[] | null)?.length).toBe(1));
    await closeSheet();
    expect(within(phone()).getByRole('button', { name: 'Filters: 2 active' })).toBeTruthy();
    // Clear from the sheet header clears both
    fireEvent.click(within(phone()).getByRole('button', { name: 'Filters: 2 active' }));
    fireEvent.click(within(sheet()).getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(lastParams()?.p_last_by ?? null).toBeNull());
    await closeSheet();
    expect(within(phone()).getByRole('button', { name: 'Filters: None' })).toBeTruthy();
    // the desktop dropdown writes the same state the phone button reads
    fireEvent.click(within(desktop()).getByRole('button', { name: /Last written by/ }));
    fireEvent.click(within(desktop()).getByText('Owner'));
    await waitFor(() => expect(lastParams()?.p_last_by).toEqual(['owner']));
    expect(within(phone()).getByRole('button', { name: 'Filters: 1 active' })).toBeTruthy();
  });

  it('sort from the phone sheet changes p_sort and the desktop select', async () => {
    await openList();
    fireEvent.click(within(phone()).getByRole('button', { name: 'Sort: Open first, then last activity' }));
    fireEvent.click(within(sheet()).getByRole('radio', { name: 'Number (newest first)' }));
    await waitFor(() => expect(lastParams()?.p_sort).toBe('number'));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect((within(desktop()).getByRole('combobox', { name: 'Sort' }) as HTMLSelectElement).value).toBe('number');
    expect(within(phone()).getByRole('button', { name: 'Sort: Number (newest first)' })).toBeTruthy();
  });

  it('search: the phone field and the desktop bar share one text and one debounced p_search', async () => {
    await openList();
    fireEvent.change(within(phone()).getByRole('searchbox', { name: 'Search decisions' }), { target: { value: 'roof' } });
    expect((within(desktop()).getByPlaceholderText('Search decisions...') as HTMLInputElement).value).toBe('roof');
    await waitFor(() => expect(lastParams()?.p_search).toBe('roof'));
    expect(mainCalls().filter((c) => c.params?.p_search === 'roof')).toHaveLength(1);
  });

  it('the single expand control expands every listed card, then collapses them', async () => {
    await openList();
    const chevrons = () => screen.getAllByTestId('card-chevron').map((b) => b.getAttribute('aria-expanded'));
    expect(new Set(chevrons())).toEqual(new Set(['false']));
    fireEvent.click(within(phone()).getByRole('button', { name: 'Expand all cards' }));
    expect(new Set(chevrons())).toEqual(new Set(['true']));
    fireEvent.click(within(phone()).getByRole('button', { name: 'Collapse all cards' }));
    expect(new Set(chevrons())).toEqual(new Set(['false']));
  });
});

describe('card width (wide screens)', () => {
  it('the card list has no width cap; the prose inside a card is capped at 75ch', async () => {
    await openList();
    for (const list of screen.getAllByTestId('card-list')) {
      expect(list.className).not.toMatch(/max-w-/);
    }
    expect(screen.getAllByTestId('card-context')[0].className.split(/\s+/)).toContain('max-w-[75ch]');
  });
});
