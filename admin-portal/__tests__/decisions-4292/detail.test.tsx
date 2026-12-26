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
 * RPC answers transcribed from the fixture captures (fixtures.ts, typed.ts).
 */
import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { LOAD_FAILED_TEXT, NOT_FOUND_TEXT } from '@/lib/pm-decisions/load-failure';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { callNames, fail, ok, resetRpc, rpcState, stubClient } from './rpcStub';
import { FX, derivedFunctionMissing, id } from './fixtures';
import { detailAnswered, fx, revOf } from './typed';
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
      pm_get_decision_detail: ok(fx.detailLoaded),
      pm_answer_decision: ok(fx.answerRet),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /^A\s*First/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2));
    expect(rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params).toEqual({
      p_decision_id: id(17),
      p_choice: 'A',
      p_other_text: null,
      [EXPECTED_REVISION_PARAM]: revOf(fx.detailLoaded.decision),
    });
    expect(serverTouched.count).toBe(0);
  });

  it('not on the owner list: a plain sentence (database text kept as a detail), keeps the pick, refetches, disables the controls', async () => {
    route.id = id(17);
    resetRpc({
      pm_get_decision_detail: ok(fx.detailLoaded),
      pm_answer_decision: fail(FX.err_not_owner),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.click(confirmButton());
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe(
      'Only the owner can answer this decision.Access denied: not on the decision owner list'
    );
    expect(within(alert).getByText('Access denied: not on the decision owner list')).toBeTruthy();
    expect(screen.queryByText(/^Failed/)).toBeNull();
    expect(screen.getByRole('radio', { name: /^B\s*Second/ }).getAttribute('aria-checked')).toBe('true');
    expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2);
    expect(confirmButton().disabled).toBe(true);
  });

  it('portal-session refusal: a plain sentence (database text kept as a detail), controls stay usable', async () => {
    route.id = id(17);
    resetRpc({
      pm_get_decision_detail: ok(fx.detailLoaded),
      pm_answer_decision: fail(FX.err_owner_not_portal),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /^A\s*First/ }));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Answers can only be given from the admin portal while signed in.' +
        'Access denied: owner answers are accepted from the admin portal only'
    );
    expect(confirmButton().disabled).toBe(false);
  });

  it('after a comment shows what the database recorded: an internal user stays an internal user, not Owner or Agent', async () => {
    route.id = id(17);
    let posted = false;
    const internalComment = fx.detailInternalComment.comments[0];
    expect(internalComment.author_kind).toBe('agent');
    expect(internalComment.caller_id).toBeTruthy();
    resetRpc({
      pm_get_decision_detail: () => ({
        data: posted ? { ...fx.detailLoaded, comments: [internalComment] } : fx.detailLoaded,
        error: null,
      }),
      pm_add_decision_comment: () => {
        posted = true;
        return { data: fx.commentInternal, error: null };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: 'Internal user comment.' } });
    fireEvent.click(screen.getByRole('button', { name: /send/i }));
    await waitFor(() =>
      expect(screen.getAllByTestId('decision-comment').some((c) => c.textContent?.includes('Internal user comment.'))).toBe(true)
    );
    const card = screen.getAllByTestId('decision-comment').find((c) => c.textContent?.includes('Internal user comment.')) as HTMLElement;
    expect(within(card).queryByTestId('actor-owner')).toBeNull();
    expect(within(card).queryByTestId('actor-agent')).toBeNull();
    expect(within(card).getByTestId('actor-internal').textContent).toBe('Internal user');
    expect(within(card).getByTestId('internal-user-name').textContent).toBe('unknown user');
    expect(card.textContent).not.toContain('internal user'); // the stored label is not shown
    expect(rpcState.calls.find((c) => c.fn === 'pm_add_decision_comment')?.params).toEqual({
      p_decision_id: id(17),
      p_body: 'Internal user comment.',
    });
  });

  it('answered: names the owner from answer_source, and an unknown answering id as "unknown user"', async () => {
    route.id = id(1);
    resetRpc({ pm_get_decision_detail: ok(detailAnswered), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first, edited', { selector: 'h1' });
    expect(screen.getByTestId('answered-row').textContent).toBe('Owner · unknown user');
    expect(screen.getByText(/Answered by/).textContent).toContain('Owner');
  });

  it('a failed load shows the fixed sentence, not the returned message (DERIVED PGRST202 body)', async () => {
    route.id = id(17);
    resetRpc({ pm_get_decision_detail: fail(derivedFunctionMissing), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    expect(await screen.findByText(LOAD_FAILED_TEXT)).toBeTruthy();
    expect(document.body.textContent).not.toContain(derivedFunctionMissing.message);
  });

  it('not found (captured P0002) says so, without the returned text or a retry', async () => {
    route.id = id(10);
    resetRpc({ pm_get_decision_detail: fail(FX.err_not_found), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    expect(await screen.findByText(NOT_FOUND_TEXT)).toBeTruthy();
    expect(document.body.textContent).not.toContain(FX.err_not_found.message);
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  });
  it('sends the revision that was displayed, even when the database already has a newer one', async () => {
    route.id = id(17);
    let reads = 0;
    resetRpc({
      // first read = what the owner sees; any later read is newer
      pm_get_decision_detail: () => ({ data: reads++ === 0 ? fx.detailLoaded : fx.detailEdited, error: null }),
      pm_answer_decision: ok(fx.answerRet),
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames()).toContain('pm_answer_decision'));
    const sent = rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params ?? {};
    expect(sent[EXPECTED_REVISION_PARAM]).toBe(revOf(fx.detailLoaded.decision));
  });

  it('Change answer sends the revision of the answered decision as displayed', async () => {
    route.id = id(1);
    resetRpc({ pm_get_decision_detail: ok(detailAnswered), pm_answer_decision: ok(fx.answerRet), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first, edited', { selector: 'h1' });
    fireEvent.click(screen.getByRole('button', { name: /change answer/i }));
    fireEvent.click(screen.getByRole('radio', { name: /^B\s*Second/ }));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames()).toContain('pm_answer_decision'));
    expect(rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params).toEqual({
      p_decision_id: id(1),
      p_choice: 'B',
      p_other_text: null,
      [EXPECTED_REVISION_PARAM]: revOf(fx.answerRet),
    });
  });

  it('a refetch that brings changed content clears the pending pick and the Other text, with a notice', async () => {
    route.id = id(17);
    let edited = false;
    resetRpc({
      pm_get_decision_detail: () => ({ data: edited ? fx.detailEdited : fx.detailLoaded, error: null }),
      pm_add_decision_comment: () => {
        edited = true; // an agent edits the decision while the owner is typing
        return { data: FX.comment_ret_agent, error: null };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /^\+\s*Other/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Your answer' }), { target: { value: 'my pending answer' } });
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: 'a comment' } });
    fireEvent.click(screen.getByRole('button', { name: /send/i }));
    expect((await screen.findByRole('status')).textContent).toBe(CONTENT_CHANGED_NOTICE);
    expect(screen.getByText('fx4292r page first, edited')).toBeTruthy();
    expect(screen.getByRole('radio', { name: /^\+\s*Other/ }).getAttribute('aria-checked')).toBe('false');
    expect(screen.queryByRole('textbox', { name: 'Your answer' })).toBeNull();
    expect(confirmButton().disabled).toBe(true);
  });

  it('a stale-revision refusal refetches, clears the pick, shows the notice, and is not resubmitted', async () => {
    route.id = id(17);
    let answered = 0;
    resetRpc({
      pm_get_decision_detail: () => ({ data: answered > 0 ? fx.detailEdited : fx.detailLoaded, error: null }),
      pm_answer_decision: () => {
        answered += 1;
        return { data: null, error: FX.err_stale_revision };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.click(screen.getByRole('radio', { name: /^A\s*First/ }));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('status')).textContent).toBe(FX.err_stale_revision.message);
    await screen.findByText('fx4292r page first, edited');
    expect(screen.getByRole('radio', { name: /^A\s*First/ }).getAttribute('aria-checked')).toBe('false');
    expect(screen.queryByRole('alert')).toBeNull();
    await new Promise((r) => setTimeout(r, 50));
    expect(callNames().filter((n) => n === 'pm_answer_decision')).toHaveLength(1);
    expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2);
  });
});
