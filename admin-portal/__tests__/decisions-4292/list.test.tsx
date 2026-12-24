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
  agentEditedOpen,
  agentReopenedOpen,
  INTERNAL_ID,
  itemOptionsCapped,
  listAgentOnly,
  listCaptured,
  listEmpty,
  listOf,
  listReversed,
  listWithD24,
  OWNER_ID,
  ownerCommentedLast,
  ownerCreatedOpen,
  pageOf,
  raceOwnerCommentAgentLast,
  rows120,
} from './listFixtures';
import { EXPECTED_REVISION_PARAM } from '@/lib/pm-decision-revision';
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
import { resolveDecisionsListView, itemIdsFromParam } from '@/app/dashboard/pm/decisions/decisionsListView';
import { resetViewerOwnerCache } from '@/lib/pm-decisions/use-viewer-is-decision-owner';
import { resetDecisionSessionState } from '@/app/dashboard/pm/decisions/components/useDecisionActions';

/** The item-options call (limit 500) answers with this; the captured list unless a test sets it. */
let itemOptionsAnswer: DecisionListResponse = listCaptured;

/** Main list calls answer from `pages` in turn (the last repeats); the item-options call (limit 500) gets `itemOptionsAnswer`. */
function listHandler(pages: DecisionListResponse[]): RpcHandler {
  let n = 0;
  return (params) => {
    if (params?.p_limit === 500) return { data: itemOptionsAnswer, error: null };
    const r = pages[Math.min(n, pages.length - 1)];
    n += 1;
    return { data: r, error: null };
  };
}

/** A real paged list: every call gets the limit/offset slice of `all`, as pm_list_decisions builds it (R:183-188). */
function pagedHandler(all: PmDecision[]): RpcHandler {
  return (params) => {
    if (params?.p_limit === 500) return { data: itemOptionsAnswer, error: null };
    return { data: pageOf(all, Number(params?.p_limit), Number(params?.p_offset)), error: null };
  };
}

const mainCalls = () => rpcState.calls.filter((c) => c.fn === 'pm_list_decisions' && c.params?.p_limit !== 500);
const card = (n: number) => {
  const el = screen.getAllByTestId('decision-card').find((c) => within(c).queryByText(`D-${n}`));
  if (!el) throw new Error(`no card D-${n}`);
  return el;
};
const chevron = (n: number) => within(card(n)).getByTestId('card-chevron');

async function openList(
  handlers: Record<string, RpcHandler>,
  initialView: 'cards' | 'table' = 'cards',
  ready: RegExp = /^D-2[4-7]$/
) {
  resetViewerOwnerCache();
  // The viewer read answers false unless a test says otherwise (PR-6): wording waits for it.
  resetRpc({ pm_list_assignable_users: ok([]), pm_decision_viewer_is_owner: ok(false), ...handlers });
  render(<DecisionsList initialView={initialView} />);
  await screen.findAllByText(ready);
  await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
}

beforeEach(() => {
  resetDecisionSessionState();
  auth.user = null;
  itemOptionsAnswer = listCaptured;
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
    // cards exist only inside the narrow-screen wrapper (hidden from md up)
    for (const c of screen.getAllByTestId('decision-card')) expect(c.closest('[data-testid="narrow-cards"]')).toBeTruthy();
  });

  describe('narrow screens: cards only, no selector (CSS breakpoint md, where the table already stacks)', () => {
    const hiddenBelowMd = (el: Element | null) => {
      const cls = el?.className ?? '';
      return /(^|\s)hidden(\s|$)/.test(cls) && /(^|\s)md:block(\s|$)/.test(cls);
    };

    it('the view selector is hidden below md and shown from md up', async () => {
      await openList({ pm_list_decisions: listHandler([listCaptured]) });
      expect(hiddenBelowMd(screen.getByTestId('view-selector'))).toBe(true);
      expect(within(screen.getByTestId('view-selector')).getByRole('tab', { name: 'Table' })).toBeTruthy();
    });

    it('stored preference table: cards are shown below md, the table from md up', async () => {
      await openList({ pm_list_decisions: listHandler([listCaptured]) }, 'table');
      const narrow = screen.getByTestId('narrow-cards');
      expect(narrow.className).toContain('md:hidden');
      expect(within(narrow).getAllByTestId('decision-card')).toHaveLength(4);
      const wide = screen.getByTestId('wide-table');
      expect(hiddenBelowMd(wide)).toBe(true);
      expect(within(wide).getAllByTestId('decision-row')).toHaveLength(4);
      expect(narrow.contains(wide)).toBe(false);
    });

    it('table preference: the one phone expand control (md:hidden toolbar) acts on the narrow cards', async () => {
      await openList({ pm_list_decisions: listHandler([listCaptured]) }, 'table');
      const phone = screen.getByTestId('phone-toolbar');
      expect(phone.className).toContain('md:hidden');
      const narrow = screen.getByTestId('narrow-cards');
      const toggles = () => within(narrow).getAllByTestId('card-chevron').map((b) => b.getAttribute('aria-expanded'));
      expect(toggles()).toEqual(['false', 'false', 'false', 'false']);
      fireEvent.click(within(phone).getByRole('button', { name: 'Expand all cards' }));
      expect(toggles()).toEqual(['true', 'true', 'true', 'true']);
      fireEvent.click(within(phone).getByRole('button', { name: 'Collapse all cards' }));
      expect(toggles()).toEqual(['false', 'false', 'false', 'false']);
    });

    it('the old narrow expand wrapper is gone; desktop Expand all sits in the desktop toolbar', async () => {
      await openList({ pm_list_decisions: listHandler([listCaptured]) });
      expect(screen.queryByTestId('narrow-expand-buttons')).toBeNull();
      expect(within(screen.getByTestId('desktop-toolbar')).getByRole('button', { name: 'Expand all' })).toBeTruthy();
    });

    it('preference table is honoured on a wide screen (table view, Table tab selected)', async () => {
      await openList({ pm_list_decisions: listHandler([listCaptured]) }, 'table');
      expect(document.getElementById('decisions-list-panel')?.getAttribute('data-view')).toBe('table');
      expect(screen.getByRole('tab', { name: 'Table' }).getAttribute('aria-selected')).toBe('true');
    });

    it('rendering narrow with preference table does not rewrite the cookie or ?view', async () => {
      document.cookie = 'decisions-list-view=table; path=/dashboard/pm/decisions';
      window.history.replaceState(null, '', '/dashboard/pm/decisions?view=table');
      const writes: string[] = [];
      const desc = Object.getOwnPropertyDescriptor(Document.prototype, 'cookie');
      const spy = vi.spyOn(document, 'cookie', 'set').mockImplementation((v: string) => {
        writes.push(v);
      });
      try {
        await openList({ pm_list_decisions: listHandler([listCaptured]) }, 'table');
      } finally {
        spy.mockRestore();
      }
      expect(desc).toBeTruthy();
      expect(writes).toEqual([]);
      expect(new URL(window.location.href).searchParams.get('view')).toBe('table');
    });
  });

  it('?item accepts ids only', () => {
    expect(itemIdsFromParam([id(2), 'x; drop'])).toEqual([id(2)]);
    expect(itemIdsFromParam(undefined)).toEqual([]);
  });
});

describe('server-side sort, filters and paging', () => {
  it('maps every control to a pm_list_decisions parameter, and pages as the RPC does (50, 50, 20 of 120)', async () => {
    await openList({ pm_list_decisions: pagedHandler(rows120) }, 'cards', /^D-100$/);
    expect(mainCalls()[0].params).toEqual({
      p_status: null,
      p_item_ids: null,
      p_last_by: null,
      p_search: null,
      p_sort: 'default',
      p_limit: 50,
      p_offset: 0,
    });
    expect(screen.getAllByTestId('decision-card')).toHaveLength(50);
    expect(screen.getByText('Showing 1-50 of 120')).toBeTruthy();
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort' }), { target: { value: 'item' } });
    await waitFor(() => expect(mainCalls().at(-1)?.params?.p_sort).toBe('item'));
    fireEvent.click(screen.getByRole('button', { name: /Last written by/ }));
    expect(screen.getByText('Others')).toBeTruthy();
    expect(screen.queryByText('Agent', { selector: 'label *' })).toBeNull();
    fireEvent.click(screen.getByText('Others'));
    await waitFor(() => expect(mainCalls().at(-1)?.params?.p_last_by).toEqual(['agent']));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(mainCalls().at(-1)?.params?.p_offset).toBe(50));
    expect(await screen.findByText('Showing 51-100 of 120')).toBeTruthy();
    expect(screen.getAllByTestId('decision-card')).toHaveLength(50);
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Showing 101-120 of 120')).toBeTruthy();
    expect(screen.getAllByTestId('decision-card')).toHaveLength(20);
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

  it('the linked item line is on the expanded card only', async () => {
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    const c = card(24);
    const itemLine = (el: HTMLElement) => el.querySelector('a[href^="/dashboard/pm/tasks/"]');
    expect(within(c).queryByTestId('card-item-line')).toBeNull();
    expect(itemLine(c)).toBeNull();
    expect(within(c).queryByText('fx4292r page item a')).toBeNull();
    fireEvent.click(chevron(24));
    const line = within(card(24)).getByTestId('card-item-line');
    expect(line.querySelector('a[href^="/dashboard/pm/tasks/"]')).toBeTruthy();
    expect(within(line).getByText('fx4292r page item a')).toBeTruthy();
    expect(line.textContent).toMatch(/#\d+/);
    fireEvent.click(chevron(24));
    expect(within(card(24)).queryByTestId('card-item-line')).toBeNull();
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

const statusLine = (n: number) => within(card(n)).getByTestId('status-line');

describe('no name for an activity the row cannot attribute (SR S-a, S-b)', () => {
  it('an agent EDIT and a REOPEN (DERIVED rows) read "Updated <time>" with no name; the table shows the Agent mark alone', async () => {
    for (const row of [agentEditedOpen, agentReopenedOpen]) {
      cleanup();
      await openList({ pm_list_decisions: ok(listOf(row)) });
      const line = statusLine(24).textContent ?? '';
      expect(line).toMatch(/Waiting on the owner.*Updated /);
      // the creator ("fx lane") and the agent comments' authors must not be named as the actor
      expect(line).not.toMatch(/fx lane/);
      expect(line).not.toMatch(/Owner (replied|updated)/);
      expect(line).not.toMatch(/Internal user/);
      cleanup();
      await openList({ pm_list_decisions: ok(listOf(row)) }, 'table');
      const mark = within(screen.getByTestId('row-last-by')).getByTestId('actor-agent');
      expect(mark.textContent).toBe('Agent');
      expect(within(screen.getByTestId('row-last-by')).queryByTestId('actor-owner')).toBeNull();
    }
  });

  it('the newest comment is the owner\'s but last_activity_by says agent (DERIVED race): no Owner on the card or in the table', async () => {
    await openList({ pm_list_decisions: ok(listOf(raceOwnerCommentAgentLast)) });
    const line = statusLine(24).textContent ?? '';
    expect(line).toMatch(/Waiting on the owner.*Updated /);
    expect(line).not.toMatch(/Owner replied/);
    cleanup();
    await openList({ pm_list_decisions: ok(listOf(raceOwnerCommentAgentLast)) }, 'table');
    const cell = screen.getByTestId('row-last-by');
    expect(within(cell).queryByTestId('actor-owner')).toBeNull();
    expect(within(cell).getByTestId('actor-agent').textContent).toBe('Agent');
  });
});

describe('a pending pick stays with its card (SR S-c)', () => {
  it('re-sorting moves card D-24 to another position; Confirm sends D-24\'s id and the revision it displays', async () => {
    await openList({
      pm_list_decisions: listHandler([listCaptured, listReversed]),
      pm_answer_decision: ok(FX.answer_ret),
    });
    const before = screen.getAllByTestId('decision-card').map((c) => c.getAttribute('data-decision-id'));
    fireEvent.click(chevron(24));
    fireEvent.click(within(card(24)).getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort' }), { target: { value: 'number' } });
    await waitFor(() => expect(mainCalls()).toHaveLength(2));
    await waitFor(() => expect(screen.getAllByTestId('decision-card')[0].textContent).toContain('D-26'));
    const after = screen.getAllByTestId('decision-card').map((c) => c.getAttribute('data-decision-id'));
    expect(after.indexOf(d24Rev2.id)).not.toBe(before.indexOf(d24Rev2.id));
    expect(within(card(24)).getByRole('radio', { name: /^B\s*Second/ }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(within(card(24)).getByRole('button', { name: /confirm answer/i }));
    await waitFor(() => expect(callNames()).toContain('pm_answer_decision'));
    const sent = rpcState.calls.find((x) => x.fn === 'pm_answer_decision')?.params ?? {};
    expect(sent.p_decision_id).toBe(d24Rev2.id);
    expect(sent[EXPECTED_REVISION_PARAM]).toBe(String(d24Rev2.content_rev));
    expect(d24Rev2.content_rev).toBe(2);
  });
});

describe('expanded cards across paging (SR S-d)', () => {
  it('cards expanded on page 1 and on page 2 are still expanded after Next and Prev', async () => {
    await openList({ pm_list_decisions: pagedHandler(rows120) }, 'cards', /^D-100$/);
    fireEvent.click(chevron(103));
    expect(chevron(103).getAttribute('aria-expanded')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByText('Showing 51-100 of 120');
    await screen.findByText('D-150');
    expect(chevron(150).getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(chevron(155));
    fireEvent.click(screen.getByRole('button', { name: 'Prev' }));
    await screen.findByText('Showing 1-50 of 120');
    await screen.findByText('D-100');
    expect(chevron(103).getAttribute('aria-expanded')).toBe('true');
    expect(chevron(104).getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByText('D-155');
    expect(chevron(155).getAttribute('aria-expanded')).toBe('true');
  });
});

describe('the item filter says when its options are cut off (SR S-e)', () => {
  it('500 rows of 600: a note under the filter; all rows returned: no note', async () => {
    itemOptionsAnswer = itemOptionsCapped;
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    expect((await screen.findByTestId('item-filter-cap-note')).textContent).toBe(
      'Showing items from the first 500 decisions'
    );
    cleanup();
    itemOptionsAnswer = listCaptured;
    await openList({ pm_list_decisions: listHandler([listCaptured]) });
    await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_list_decisions' && c.params?.p_limit === 500)).toBe(true));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(screen.queryByTestId('item-filter-cap-note')).toBeNull();
  });
});

describe('who "you" is: only the signed-in user\'s own id (viewer wording)', () => {
  const lineFor = async (row: PmDecision, viewer: string | null) => {
    cleanup();
    auth.user = viewer ? { id: viewer } : null;
    await openList({ pm_list_decisions: ok(listOf(row)), pm_decision_viewer_is_owner: ok(viewer === OWNER_ID) });
    return statusLine(row.decision_number).textContent ?? '';
  };

  it('the owner commented last: "You replied" only for the owner himself; anyone else, or nobody known, reads "Owner replied"', async () => {
    expect(await lineFor(ownerCommentedLast, OWNER_ID)).toMatch(/Waiting on fx lane.*You replied/);
    for (const viewer of [INTERNAL_ID, id(99), null]) {
      const line = await lineFor(ownerCommentedLast, viewer);
      expect(line).toMatch(/Waiting on fx lane.*Owner replied/);
      expect(line).not.toMatch(/You/);
    }
  });

  it('an owner action the row cannot attribute to an id (a reopen) reads "Owner updated" even for the owner', async () => {
    const reopened = listCaptured.decisions.find((d) => d.decision_number === 24) as PmDecision;
    expect(reopened.last_activity_kind).toBe('reopened');
    expect(await lineFor(reopened, OWNER_ID)).toMatch(/Owner updated/);
    expect(await lineFor(reopened, OWNER_ID)).not.toMatch(/You/);
  });

  it('agent last: "Waiting on you" only when the row shows the viewer is an owner; else "Waiting on the owner"', async () => {
    // the row names the owner's id on a comment (DERIVED race row), so id(5) is a known owner
    expect(await lineFor(raceOwnerCommentAgentLast, OWNER_ID)).toMatch(/^Waiting on you/);
    for (const viewer of [INTERNAL_ID, id(99), null]) {
      expect(await lineFor(raceOwnerCommentAgentLast, viewer)).toMatch(/^Waiting on the owner/);
    }
    // a decision no owner has touched: the row proves nobody, the read (true for OWNER_ID here) says "you"
    const d27 = listCaptured.decisions.find((d) => d.decision_number === 27) as PmDecision;
    expect(await lineFor(d27, OWNER_ID)).toMatch(/^Waiting on you/);
    expect(await lineFor(d27, id(99))).toMatch(/^Waiting on the owner/);
  });

  it('an internal user who acted last sees "You" for his own comment or creation, "Internal user" for another\'s', async () => {
    const d25 = listCaptured.decisions.find((d) => d.decision_number === 25) as PmDecision;
    const d27 = listCaptured.decisions.find((d) => d.decision_number === 27) as PmDecision;
    expect(await lineFor(d25, INTERNAL_ID)).toMatch(/Waiting on the owner.*You replied/);
    expect(await lineFor(d25, id(99))).toMatch(/Waiting on the owner.*Internal user replied/);
    expect(await lineFor(d27, INTERNAL_ID)).toMatch(/Waiting on the owner.*You updated/);
    expect(await lineFor(d27, id(99))).toMatch(/Waiting on the owner.*Internal user updated/);
  });

  it('a decision the owner created: never "Waiting on Owner"; "Waiting on you" for the owner, "the owner" for anyone else', async () => {
    const mine = await lineFor(ownerCreatedOpen, OWNER_ID);
    expect(mine).toMatch(/^Waiting on you.*You updated/);
    for (const viewer of [INTERNAL_ID, null]) {
      const line = await lineFor(ownerCreatedOpen, viewer);
      expect(line).toMatch(/^Waiting on the owner.*Owner updated/);
      expect(line).not.toMatch(/Waiting on Owner/);
    }
  });

  it('the creator is an internal user and the owner wrote last: that user, as viewer, is told it waits on "your reply" (grey, not the owner prompt)', async () => {
    const d27Owner: PmDecision = { ...(listCaptured.decisions.find((d) => d.decision_number === 27) as PmDecision), last_activity_by: 'owner' };
    expect(await lineFor(d27Owner, INTERNAL_ID)).toMatch(/^Waiting on your reply/);
    expect(await lineFor(d27Owner, id(99))).toMatch(/^Waiting on Internal user/);
  });
});

describe('table Answer column (SR U-a)', () => {
  it('the option key is small grey mono as in the mock; "(imported)" only when answer_source says imported', async () => {
    const answered = FX.answer_ret as unknown as PmDecision;
    expect(answered.answer_source).toBe('owner_portal');
    await openList({ pm_list_decisions: ok(listOf(answered)) }, 'table', /^D-\d+$/);
    const key = screen.getByText(String(answered.answer_choice), { selector: 'td span' });
    expect(key.className).toContain('font-mono');
    expect(key.className).toContain('text-xs');
    expect(key.className).toContain('text-gray-400');
    expect(screen.queryAllByText('(imported)')).toHaveLength(0);
    cleanup();
    const imported: PmDecision = { ...answered, answer_source: 'imported', answered_by: null };
    await openList({ pm_list_decisions: ok(listOf(imported)) }, 'table', /^D-\d+$/);
    expect(screen.getAllByText('(imported)').length).toBeGreaterThan(0);
  });
});
