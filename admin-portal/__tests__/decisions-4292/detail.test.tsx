// @vitest-environment jsdom

/**
 * BACKLOG-4292: the decision detail page.
 * - Every call goes through the signed-in browser client; the server module (and its
 *   service-role client) is never touched.
 * - A refusal is shown inline with the database's own text, the pick is kept, the
 *   decision is refetched; "not on the owner list" disables the controls.
 * - After a comment the page shows what the database returned (no optimistic Owner).
 * RPC answers transcribed from the fixture capture (fixtures.ts); one DERIVED shape.
 */
import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { callNames, fail, ok, resetRpc, rpcState, stubClient } from './rpcStub';
import { FX, derivedFunctionMissing, id } from './fixtures';

const route = vi.hoisted(() => ({ id: '' }));
const serverTouched = vi.hoisted(() => ({ count: 0 }));

vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));
vi.mock('@/lib/supabase/server', () => {
  const touch = () => {
    serverTouched.count += 1;
    throw new Error('server client used');
  };
  return { createClient: touch, createServiceClient: touch, getAuthenticatedUser: touch };
});
vi.mock('next/navigation', () => ({
  useParams: () => ({ id: route.id }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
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

import DecisionDetailPage from '@/app/dashboard/pm/decisions/[id]/page';
import { resetDecisionSessionState } from '@/app/dashboard/pm/decisions/components/useDecisionActions';

const users = ok([]);

beforeEach(() => {
  serverTouched.count = 0;
  resetDecisionSessionState();
});
afterEach(() => cleanup());

const confirmButton = () => screen.getByRole('button', { name: /confirm answer/i }) as HTMLButtonElement;

describe('decision detail page (BACKLOG-4292)', () => {
  it('answers through the browser client only, then refetches', async () => {
    route.id = id(17);
    resetRpc({
      pm_get_decision_detail: ok(FX.detail_d3),
      pm_answer_decision: ok(FX.answer_ret),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('button', { name: /X1\s*One/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2));
    expect(rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params).toEqual({
      p_decision_id: id(17),
      p_choice: 'X1',
      p_other_text: null,
    });
    expect(serverTouched.count).toBe(0);
  });

  it('shows a refusal with the text the database returned, keeps the pick, refetches, and disables the controls for a non-owner', async () => {
    route.id = id(17);
    resetRpc({
      pm_get_decision_detail: ok(FX.detail_d3),
      pm_answer_decision: fail(FX.err_not_owner),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('button', { name: /X2\s*Two/ }));
    fireEvent.click(confirmButton());
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe('Access denied: not on the decision owner list');
    expect(screen.queryByText(/^Failed/)).toBeNull();
    expect(screen.getByRole('button', { name: /X2\s*Two/ }).getAttribute('aria-pressed')).toBe('true');
    expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2);
    expect(confirmButton().disabled).toBe(true);
  });

  it('shows the portal-session refusal as returned, and leaves the controls usable', async () => {
    route.id = id(17);
    resetRpc({
      pm_get_decision_detail: ok(FX.detail_d3),
      pm_answer_decision: fail(FX.err_owner_not_portal),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('button', { name: /X1\s*One/ }));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Access denied: owner answers are accepted from the admin portal only'
    );
    expect(confirmButton().disabled).toBe(false);
  });

  it('after a comment shows what the database recorded: an agent comment stays Agent', async () => {
    route.id = id(17);
    let posted = false;
    const nonOwner = FX.comment_ret_non_owner;
    resetRpc({
      pm_get_decision_detail: () => ({
        data: posted
          ? {
              ...FX.detail_d3,
              comments: [
                {
                  id: nonOwner.id,
                  seq: nonOwner.seq,
                  body: nonOwner.body,
                  author_id: null,
                  created_at: nonOwner.created_at,
                  author_kind: nonOwner.author_kind,
                  author_label: nonOwner.author_label,
                },
              ],
            }
          : FX.detail_d3,
        error: null,
      }),
      pm_add_decision_comment: () => {
        posted = true;
        return { data: nonOwner, error: null };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: 'Non-owner internal comment.' } });
    fireEvent.click(screen.getByRole('button', { name: /send/i }));
    const card = await screen.findByTestId('decision-comment');
    expect(card.textContent).toContain('Non-owner internal comment.');
    expect(within(card).queryByTestId('actor-owner')).toBeNull();
    expect(within(card).getByTestId('actor-agent').textContent).toBe('agentAgent');
    expect(rpcState.calls.find((c) => c.fn === 'pm_add_decision_comment')?.params).toEqual({
      p_decision_id: id(17),
      p_body: 'Non-owner internal comment.',
    });
  });

  it('answered: names the owner from answer_source, and an unknown answering id as "unknown user"', async () => {
    route.id = id(1);
    resetRpc({ pm_get_decision_detail: ok(FX.detail_d1), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page first', { selector: 'h1' });
    expect(screen.getByTestId('answered-row').textContent).toBe('Owner · unknown user');
    expect(screen.getByText(/Answered by/).textContent).toContain('Owner');
  });

  it('a failed load shows the returned message (DERIVED PGRST202 body)', async () => {
    route.id = id(17);
    resetRpc({ pm_get_decision_detail: fail(derivedFunctionMissing), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    expect(await screen.findByText(derivedFunctionMissing.message)).toBeTruthy();
  });

  it('not found shows the captured P0002 text', async () => {
    route.id = id(10);
    resetRpc({ pm_get_decision_detail: fail(FX.err_not_found), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    expect(await screen.findByText(`Decision not found: ${id(10)}`)).toBeTruthy();
  });
});
