// @vitest-environment jsdom

/**
 * BACKLOG-4292 PR-3: the decisions list page.
 * - Cards by default; the layout choice is remembered (cookie + ?view, as Reports).
 * - Sort, filters and paging are pm_list_decisions parameters (server side).
 * - Expanded cards are keyed by decision id and survive a re-sort.
 * - The chevron is a real button at the top left with aria-expanded / aria-controls.
 * - An expanded card answers through DecisionOptions with the revision THAT CARD shows;
 *   a refetch with changed content clears the pending pick in that card only; a stale
 *   refusal refetches and is not resubmitted.
 * - Owner / Internal user / agent marks on cards and table rows come from the kind
 *   (and caller_id) through actorDisplay.
 * Rows transcribed from the capture (fixtures.ts); envelopes marked DERIVED in listFixtures.ts.
 */
import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { callNames, ok, resetRpc, rpcState, stubClient, type RpcHandler } from './rpcStub';
import { FX, id } from './fixtures';
import {
  d24Rev1,
  d24Rev2,
  listAgentOnly,
  listCaptured,
  listEmpty,
  listPage2,
  listReversed,
  listWithD24,
} from './listFixtures';
import { EXPECTED_REVISION_PARAM } from '@/lib/pm-decision-revision';
import type { DecisionListResponse } from '@/lib/pm-types';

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
import { resolveDecisionsListView, itemIdsFromParam } from '@/app/dashboard/pm/decisions/decisionsListView';
import { resetDecisionSessionState } from '@/app/dashboard/pm/decisions/components/useDecisionActions';

/** Main list calls answer from `pages` in turn (the last repeats); the item-options call (limit 500) gets the captured list. */
function listHandler(pages: DecisionListResponse[]): RpcHandler {
  let n = 0;
  return (params) => {
    if (params?.p_limit === 500) return { data: listCaptured, error: null };
    const r = pages[Math.min(n, pages.length - 1)];
    n += 1;
    return { data: r, error: null };
  };
}

const mainCalls = () => rpcState.calls.filter((c) => c.fn === 'pm_list_decisions' && c.params?.p_limit !== 500);
const card = (n: number) => {
  const el = screen.getAllByTestId('decision-card').find((c) => within(c).queryByText(`D-${n}`));
  if (!el) throw new Error(`no card D-${n}`);
  return el;
};
const chevron = (n: number) => within(card(n)).getByTestId('card-chevron');

async function openList(handlers: Record<string, RpcHandler>, initialView: 'cards' | 'table' = 'cards') {
  resetRpc({ pm_list_assignable_users: ok([]), ...handlers });
  render(<DecisionsList initialView={initialView} />);
  await screen.findAllByText(/^D-2[4-7]$/);
}

beforeEach(() => {
  resetDecisionSessionState();
  document.cookie = 'decisions-list-view=; path=/dashboard/pm/decisions; max-age=0';
  window.history.replaceState(null, '', '/dashboard/pm/decisions');
});
afterEach(() => cleanup());

describe('layout choice (BACKLOG-4292 PR-3)', () => {
  it('Cards is the default; ?view wins over the cookie; unknown values fall through', () => {
    expect(resolveDecisionsListView({ url: undefined, cookie: undefined })).toBe('cards');
    expect(resolveDecisionsListView({ url: undefined, cookie: 'table' })).toBe('table');
    expect(resolveDecisionsListView({ url: 'cards', cookie: 'table' })).toBe('cards');
    expect(resolveDecisionsListView({ url: 'grid', cookie: 'nope' })).toBe('cards');
  });

  it('choosing Table remembers it (cookie and ?view) and shows the table', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    expect(screen.getAllByTestId('decision-card')).toHaveLength(4);
    fireEvent.click(screen.getByRole('tab', { name: 'Table' }));
    expect(document.cookie).toContain('decisions-list-view=table');
    expect(new URL(window.location.href).searchParams.get('view')).toBe('table');
    expect(screen.getAllByTestId('decision-row')).toHaveLength(4);
    expect(screen.queryByTestId('decision-card')).toBeNull();
  });

  it('?item accepts ids only', () => {
    expect(itemIdsFromParam([id(2), 'x; drop'])).toEqual([id(2)]);
    expect(itemIdsFromParam(undefined)).toEqual([]);
  });
});

describe('server-side sort, filters and paging', () => {
  it('maps every control to a pm_list_decisions parameter', async () => {
    await openList({ pm_list_decisions: listHandler([listPage2]) });
    expect(mainCalls()[0].params).toEqual({
      p_status: null,
      p_item_ids: null,
      p_last_by: null,
      p_search: null,
      p_sort: 'default',
      p_limit: 50,
      p_offset: 0,
    });
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort' }), { target: { value: 'item' } });
    await waitFor(() => expect(mainCalls().at(-1)?.params?.p_sort).toBe('item'));
    fireEvent.click(screen.getByRole('button', { name: /Last written by/ }));
    expect(screen.getByText('Others')).toBeTruthy();
    expect(screen.queryByText('Agent', { selector: 'label *' })).toBeNull();
    fireEvent.click(screen.getByText('Others'));
    await waitFor(() => expect(mainCalls().at(-1)?.params?.p_last_by).toEqual(['agent']));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(mainCalls().at(-1)?.params?.p_offset).toBe(50));
    expect(screen.getByText('Showing 51-100 of 120')).toBeTruthy();
  });

  it('empty result (DERIVED envelope)', async () => {
    resetRpc({ pm_list_assignable_users: ok([]), pm_list_decisions: listHandler([listEmpty]) });
    render(<DecisionsList initialView="cards" />);
    expect(await screen.findByText('No decisions found.')).toBeTruthy();
  });
});

describe('cards: chevron and expanded state', () => {
  it('the chevron is a button at the top left, before the id, with aria-expanded / aria-controls', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    const c = card(25);
    const btn = chevron(25);
    expect(btn.tagName).toBe('BUTTON');
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(btn.hasAttribute('aria-controls')).toBe(false);
    const focusables = Array.from(c.querySelectorAll('button, a'));
    expect(focusables[0]).toBe(btn);
    expect(btn.compareDocumentPosition(within(c).getByText('D-25')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(btn);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    const region = document.getElementById(btn.getAttribute('aria-controls') ?? '');
    expect(region).toBeTruthy();
    expect(c.contains(region)).toBe(true);
    // the title row toggles too
    fireEvent.click(within(c).getByText('fx4292r page second'));
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });

  it('expanded state survives a re-sort (keyed by decision id)', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured, listReversed]) });
    fireEvent.click(chevron(25));
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort' }), { target: { value: 'number' } });
    await waitFor(() => expect(mainCalls()).toHaveLength(2));
    await waitFor(() => expect(screen.getAllByTestId('decision-card')[0].textContent).toContain('D-26'));
    expect(chevron(25).getAttribute('aria-expanded')).toBe('true');
    for (const n of [24, 26, 27]) expect(chevron(n).getAttribute('aria-expanded')).toBe('false');
  });

  it('Expand all / Collapse all act on the listed cards', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }));
    for (const n of [24, 25, 26, 27]) expect(chevron(n).getAttribute('aria-expanded')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Collapse all' }));
    for (const n of [24, 25, 26, 27]) expect(chevron(n).getAttribute('aria-expanded')).toBe('false');
  });

  it('collapsed card: two-line context and one row of option chips', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    const c = card(24);
    expect(within(c).getByTestId('card-context').className).toContain('line-clamp-2');
    const chips = within(c).getAllByTestId('option-chip');
    expect(chips.map((x) => x.textContent)).toEqual(['AFirstRec', 'BSecond', 'CThird']);
  });
});

describe('answering from a card', () => {
  it('uses DecisionOptions: a radio group, and Other needs a text', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    fireEvent.click(chevron(24));
    const c = card(24);
    const group = within(c).getByRole('radiogroup', { name: 'Options' });
    fireEvent.click(within(group).getByRole('radio', { name: /^\+\s*Other/ }));
    expect((within(c).getByRole('button', { name: /confirm answer/i }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(c).getByText('Required when Other is selected')).toBeTruthy();
  });

  it('sends the revision this card displayed, not a newer one', async () => {
    let answered = 0;
    await openList({
      // first load shows D-24 at revision 1; any later load would carry revision 2
      pm_list_decisions: listHandler([listWithD24(d24Rev1), listCaptured]),
      pm_answer_decision: () => {
        answered += 1;
        return { data: FX.answer_ret, error: null };
      },
    });
    fireEvent.click(chevron(24));
    const c = card(24);
    fireEvent.click(within(c).getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.click(within(c).getByRole('button', { name: /confirm answer/i }));
    await waitFor(() => expect(answered).toBe(1));
    const sent = rpcState.calls.find((x) => x.fn === 'pm_answer_decision')?.params ?? {};
    expect(sent[EXPECTED_REVISION_PARAM]).toBe(String(d24Rev1.content_rev));
    expect(sent.p_decision_id).toBe(d24Rev1.id);
  });

  it('a refetch with changed content clears the pending pick in that card only, with a notice', async () => {
    await openList({
      pm_list_decisions: listHandler([listWithD24(d24Rev1), listWithD24(d24Rev2)]),
      pm_add_decision_comment: ok(FX.comment_ret_agent),
    });
    fireEvent.click(chevron(24));
    fireEvent.click(chevron(27));
    fireEvent.click(within(card(24)).getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.click(within(card(27)).getByRole('radio', { name: /^A\s*First/ }));
    // a comment on D-27 reloads the list; D-24 comes back edited (revision 2)
    fireEvent.change(within(card(27)).getByPlaceholderText('Add a comment...'), { target: { value: 'hello' } });
    fireEvent.click(within(card(27)).getByRole('button', { name: 'Send' }));
    expect(await within(card(24)).findByRole('status')).toBeTruthy();
    expect(within(card(24)).getByRole('radio', { name: /^B\s*Second/ }).getAttribute('aria-checked')).toBe('false');
    expect(within(card(27)).getByRole('radio', { name: /^A\s*First/ }).getAttribute('aria-checked')).toBe('true');
    expect(within(card(27)).queryByRole('status')).toBeNull();
  });

  it('a stale refusal refetches the list, shows the notice in that card, and is not resubmitted', async () => {
    let answered = 0;
    await openList({
      pm_list_decisions: listHandler([listWithD24(d24Rev1), listWithD24(d24Rev2)]),
      pm_answer_decision: () => {
        answered += 1;
        return { data: null, error: FX.err_stale_revision };
      },
    });
    fireEvent.click(chevron(24));
    fireEvent.click(within(card(24)).getByRole('radio', { name: /^A\s*First/ }));
    fireEvent.click(within(card(24)).getByRole('button', { name: /confirm answer/i }));
    expect((await within(card(24)).findByRole('status')).textContent).toBe(FX.err_stale_revision.message);
    await waitFor(() => expect(mainCalls()).toHaveLength(2));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(answered).toBe(1);
    expect(callNames().filter((n) => n === 'pm_answer_decision')).toHaveLength(1);
  });
});

describe('who acted, on cards and table rows', () => {
  it('cards: Internal user from caller_id, the agent label as written, Owner from the kind', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    // D-27: created by a signed-in non-owner; D-25: last comment by one
    expect(within(card(27)).getByText(/Internal user updated/)).toBeTruthy();
    expect(within(card(25)).getByText(/Internal user replied/)).toBeTruthy();
    // D-24: the owner wrote last; it waits on its creator, agent "fx lane"
    expect(within(card(24)).getByText('Waiting on fx lane')).toBeTruthy();
    fireEvent.click(chevron(24));
    const comments = within(card(24)).getAllByTestId('decision-comment');
    expect(within(comments[0]).getByTestId('actor-agent').textContent).toBe('fx laneAgent');
    expect(within(comments[1]).getByTestId('actor-owner').textContent).toBe('Owner');
  });

  it('table: Owner pill, Internal user pill, and an agent label inside the purple pill', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) }, 'table');
    const rows = screen.getAllByTestId('decision-row');
    const lastBy = (n: number) =>
      within(rows.find((r) => within(r).queryByText(`D-${n}`)) as HTMLElement).getByTestId('row-last-by');
    expect(within(lastBy(24)).getByTestId('actor-owner')).toBeTruthy();
    expect(within(lastBy(26)).getByTestId('actor-owner')).toBeTruthy();
    expect(within(lastBy(27)).getByTestId('actor-internal').textContent).toBe('Internal user');
    expect(within(lastBy(25)).getByTestId('actor-internal')).toBeTruthy();
    cleanup();
    await (async () => {
      resetRpc({ pm_list_assignable_users: ok([]), pm_list_decisions: listHandler([listAgentOnly]) });
      render(<DecisionsList initialView="table" />);
      await screen.findAllByTestId('decision-row');
    })();
    const agent = within(screen.getAllByTestId('row-last-by')[0]).getByTestId('actor-agent');
    expect(agent.textContent).toBe('fx lane');
    expect(agent.className).toContain('bg-purple-100');
    expect(within(screen.getAllByTestId('row-last-by')[0]).queryByTestId('actor-owner')).toBeNull();
  });
});
