// @vitest-environment jsdom

/**
 * BACKLOG-4292: the Decisions panel on the backlog item page. Reads
 * pm_list_item_decisions(p_item_id) on the signed-in client; header count and
 * "waiting on you" from the response; rows link to the decision's uuid route.
 * Captured: item_a (two decisions, none open), item_empty. DERIVED: one open decision.
 */
import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fail, ok, resetRpc, rpcState, stubClient } from './rpcStub';
import { FX, id } from './fixtures';
import { derivedItemWithOpen } from './revisionFixtures';

vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));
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
    resetRpc({ pm_list_item_decisions: ok(FX.item_a) });
    render(<DecisionsPanel itemId={id(2)} />);
    const rows = await screen.findAllByTestId('item-decision-row');
    expect(rpcState.calls).toEqual([{ fn: 'pm_list_item_decisions', params: { p_item_id: id(2) } }]);
    expect(screen.getByText(/Decisions \(2\)/)).toBeTruthy();
    expect(screen.queryByText(/waiting on you/)).toBeNull();
    expect(rows).toHaveLength(2);
    expect(screen.getByText('D-1').closest('a')?.getAttribute('href')).toBe(`/dashboard/pm/decisions/${id(1)}`);
  });

  it('shows how many are waiting (DERIVED: one open decision)', async () => {
    resetRpc({ pm_list_item_decisions: ok(derivedItemWithOpen) });
    render(<DecisionsPanel itemId={id(2)} />);
    expect(await screen.findByText(/1 waiting on you/)).toBeTruthy();
    expect(screen.getAllByText('Waiting on you')).toHaveLength(1);
  });

  it('empty and error states', async () => {
    resetRpc({ pm_list_item_decisions: ok(FX.item_empty) });
    render(<DecisionsPanel itemId={id(2)} />);
    expect(await screen.findByText('No decisions')).toBeTruthy();
    cleanup();
    resetRpc({ pm_list_item_decisions: fail(FX.err_stranger_list) });
    render(<DecisionsPanel itemId={id(2)} />);
    expect(await screen.findByText('Access denied: internal role required')).toBeTruthy();
  });
});
