// @vitest-environment jsdom

/**
 * BACKLOG-4292: the decision detail page.
 * - Every call goes through the signed-in browser client; the server module (and its
 *   service-role client) is never touched.
 * - A refusal is shown inline with the database's own text, the pick is kept, the
 *   decision is refetched; "not on the owner list" disables the controls.
 * - After a comment the page shows what the database returned (no optimistic Owner).
 * - The answer carries the revision that was displayed; changed content clears the
 *   pending pick with a notice; a stale-revision refusal is never resubmitted.
 * RPC answers transcribed from the fixture capture (fixtures.ts); the revision and the
 * stale refusal are DERIVED from migration 20261222120000 (revisionFixtures.ts).
 */
import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { callNames, fail, ok, resetRpc, rpcState, stubClient } from './rpcStub';
import { FX, derivedFunctionMissing, id } from './fixtures';
import { detailOpenEdited, fx, rev, staleRevisionError } from './revisionFixtures';
import { CONTENT_CHANGED_NOTICE, EXPECTED_REVISION_PARAM } from '@/lib/pm-decision-revision';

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
      pm_get_decision_detail: ok(fx.detailOpen),
      pm_answer_decision: ok(fx.answerRet),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /X1\s*One/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2));
    expect(rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params).toEqual({
      p_decision_id: id(17),
      p_choice: 'X1',
      p_other_text: null,
      [EXPECTED_REVISION_PARAM]: rev(3),
    });
    expect(serverTouched.count).toBe(0);
  });

  it('not on the owner list: a plain sentence (database text kept as a detail), keeps the pick, refetches, disables the controls', async () => {
    route.id = id(17);
    resetRpc({
      pm_get_decision_detail: ok(fx.detailOpen),
      pm_answer_decision: fail(FX.err_not_owner),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /X2\s*Two/ }));
    fireEvent.click(confirmButton());
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe(
      'Only the owner can answer this decision.Access denied: not on the decision owner list'
    );
    expect(within(alert).getByText('Access denied: not on the decision owner list')).toBeTruthy();
    expect(screen.queryByText(/^Failed/)).toBeNull();
    expect(screen.getByRole('radio', { name: /X2\s*Two/ }).getAttribute('aria-checked')).toBe('true');
    expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2);
    expect(confirmButton().disabled).toBe(true);
  });

  it('portal-session refusal: a plain sentence (database text kept as a detail), controls stay usable', async () => {
    route.id = id(17);
    resetRpc({
      pm_get_decision_detail: ok(fx.detailOpen),
      pm_answer_decision: fail(FX.err_owner_not_portal),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /X1\s*One/ }));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Answers can only be given from the admin portal while signed in.' +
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
              ...fx.detailOpen,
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
          : fx.detailOpen,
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
    resetRpc({ pm_get_decision_detail: ok(fx.detailAnswered), pm_list_assignable_users: users });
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
  it('sends the revision that was displayed, even when the database already has a newer one', async () => {
    route.id = id(17);
    let reads = 0;
    resetRpc({
      // first read = what the owner sees; any later read is newer
      pm_get_decision_detail: () => ({ data: reads++ === 0 ? fx.detailOpen : detailOpenEdited(), error: null }),
      pm_answer_decision: ok(fx.answerRet),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /X2\s*Two/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames()).toContain('pm_answer_decision'));
    const sent = rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params ?? {};
    expect(sent[EXPECTED_REVISION_PARAM]).toBe(rev(3, 1));
  });

  it('Change answer sends the revision of the answered decision as displayed', async () => {
    route.id = id(1);
    resetRpc({ pm_get_decision_detail: ok(fx.detailAnswered), pm_answer_decision: ok(fx.answerRet), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page first', { selector: 'h1' });
    fireEvent.click(screen.getByRole('button', { name: /change answer/i }));
    fireEvent.click(screen.getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames()).toContain('pm_answer_decision'));
    expect(rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params).toEqual({
      p_decision_id: id(1),
      p_choice: 'B',
      p_other_text: null,
      [EXPECTED_REVISION_PARAM]: rev(1),
    });
  });

  it('a refetch that brings changed content clears the pending pick and the Other text, with a notice', async () => {
    route.id = id(17);
    let edited = false;
    resetRpc({
      pm_get_decision_detail: () => ({ data: edited ? detailOpenEdited() : fx.detailOpen, error: null }),
      pm_add_decision_comment: () => {
        edited = true; // an agent edits the decision while the owner is typing
        return { data: FX.comment_ret_non_owner, error: null };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /^\+\s*Other/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Your answer' }), { target: { value: 'my pending answer' } });
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: 'a comment' } });
    fireEvent.click(screen.getByRole('button', { name: /send/i }));
    expect((await screen.findByRole('status')).textContent).toBe(CONTENT_CHANGED_NOTICE);
    expect(screen.getByText('ctx, edited by an agent after the page loaded')).toBeTruthy();
    expect(screen.getByRole('radio', { name: /^\+\s*Other/ }).getAttribute('aria-checked')).toBe('false');
    expect(screen.queryByRole('textbox', { name: 'Your answer' })).toBeNull();
    expect(confirmButton().disabled).toBe(true);
  });

  it('a stale-revision refusal refetches, clears the pick, shows the notice, and is not resubmitted', async () => {
    route.id = id(17);
    let answered = 0;
    resetRpc({
      pm_get_decision_detail: () => ({ data: answered > 0 ? detailOpenEdited() : fx.detailOpen, error: null }),
      pm_answer_decision: () => {
        answered += 1;
        return { data: null, error: staleRevisionError };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292 page third edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /X1\s*One/ }));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('status')).textContent).toBe(staleRevisionError.message);
    await screen.findByText('ctx, edited by an agent after the page loaded');
    expect(screen.getByRole('radio', { name: /X1\s*One/ }).getAttribute('aria-checked')).toBe('false');
    expect(screen.queryByRole('alert')).toBeNull();
    await new Promise((r) => setTimeout(r, 50));
    expect(callNames().filter((n) => n === 'pm_answer_decision')).toHaveLength(1);
    expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2);
  });
});
