// @vitest-environment jsdom

/**
 * BACKLOG-4292: the Decisions panel on the backlog item page. Reads
 * pm_list_item_decisions(p_item_id) on the signed-in client; header count and
 * "waiting on you" from the response; rows link to the decision's uuid route.
 * Captured: item_a (two decisions, both open), item_empty. DERIVED: an item whose only decision is withdrawn.
 */
import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { NO_ACCESS_TEXT } from '@/lib/pm-decisions/load-failure';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fail, ok, resetRpc, rpcState, stubClient } from './rpcStub';
import { FX, id } from './fixtures';
import { fx } from './typed';

vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));
vi.mock('@/components/providers/AuthProvider', () => ({ useAuth: () => ({ user: { id: 'user-test' } }) }));
vi.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import { DecisionsPanel } from '@/app/dashboard/pm/components/DecisionsPanel';

afterEach(() => cleanup());

describe('DecisionsPanel (BACKLOG-4292)', () => {
  it('lists the item decisions with links to their pages', async () => {
    // The viewer read answers true (a bare boolean), so the count reads "waiting on you".
    resetRpc({ pm_list_item_decisions: ok(FX.item_a), pm_decision_viewer_is_owner: ok(true) });
    const first = fx.itemA.decisions[0];
    render(<DecisionsPanel itemId={id(2)} />);
    const rows = await screen.findAllByTestId('item-decision-row');
    await screen.findByText(/2 waiting on you/);
    expect(rpcState.calls).toHaveLength(2);
    expect(rpcState.calls).toContainEqual({ fn: 'pm_list_item_decisions', params: { p_item_id: id(2) } });
    expect(rpcState.calls).toContainEqual({ fn: 'pm_decision_viewer_is_owner', params: undefined });
    expect(screen.getByText(/Decisions \(2\)/)).toBeTruthy();
    expect(rows).toHaveLength(2);
    expect(screen.getByText(`D-${first.decision_number}`).closest('a')?.getAttribute('href')).toBe(`/dashboard/pm/decisions/${first.id}`);
  });

  it('no open decision: no "waiting on you" (DERIVED: open = 0 with the captured withdrawn decision)', async () => {
    const withdrawn = { decisions: [fx.withdrawRet], open: 0 };
    resetRpc({ pm_list_item_decisions: ok(withdrawn) });
    render(<DecisionsPanel itemId={id(2)} />);
    expect(await screen.findAllByTestId('item-decision-row')).toHaveLength(1);
    expect(screen.queryByText(/waiting on you/i)).toBeNull();
  });

  it('"View in Decisions" opens the list filtered to this item (PR-3)', async () => {
    resetRpc({ pm_list_item_decisions: ok(FX.item_a) });
    render(<DecisionsPanel itemId={id(2)} />);
    const link = await screen.findByText('View in Decisions');
    expect(link.closest('a')?.getAttribute('href')).toBe(`/dashboard/pm/decisions?item=${id(2)}`);
  });

  it('empty and error states', async () => {
    resetRpc({ pm_list_item_decisions: ok(FX.item_empty) });
    render(<DecisionsPanel itemId={id(2)} />);
    expect(await screen.findByText('No decisions')).toBeTruthy();
    cleanup();
    resetRpc({ pm_list_item_decisions: fail(FX.err_stranger_list) });
    render(<DecisionsPanel itemId={id(2)} />);
    expect(await screen.findByText(NO_ACCESS_TEXT)).toBeTruthy();
  });
});
