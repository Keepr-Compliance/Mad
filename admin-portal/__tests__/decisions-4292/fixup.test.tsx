// @vitest-environment jsdom

/**
 * BACKLOG-4292 PR-2 review fix-up (SR row 2f9029cd):
 * S1 a failed refetch after a saved answer, S2 one function decides who acted,
 * S3 in-flight and same-revision behaviours, S4 content-change handling lives in
 * DecisionOptions, S6 radio group + focus, U1/U2 mock wording, U5 plain refusals,
 * and the revision as an opaque string. Fixtures come from fixtures.ts / typed.ts
 * (captured; see their headers).
 */
import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { LOAD_FAILED_TEXT } from '@/lib/pm-decisions/load-failure';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { callNames, fail, ok, resetRpc, rpcState, stubClient, type RpcAnswer, type RpcHandler } from './rpcStub';
import { FX, id } from './fixtures';
import { detailAnswered, fx, revOf } from './typed';
import {
  CONTENT_CHANGED_NOTICE,
  DECISION_REVISION_FIELD,
  EXPECTED_REVISION_PARAM,
  STALE_REVISION_CODE,
  contentSignature,
  STALE_REVISION_MESSAGE,
  hasRevision,
  isStaleRevisionRefusal,
} from '@/lib/pm-decision-revision';
import { KNOWN_KINDS, type DecisionActorKind, type PmDecisionEvent } from '@/lib/pm-types';
import { actorDisplay, eventParts, failureText } from '@/lib/pm-decision-display';

const route = vi.hoisted(() => ({ id: '' }));

vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));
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
import { DecisionOptions } from '@/app/dashboard/pm/decisions/components/DecisionOptions';
import { DecisionThread } from '@/app/dashboard/pm/decisions/components/DecisionThread';
import { ActorBadge } from '@/app/dashboard/pm/decisions/components/ActorBadge';

const users = ok([]);
beforeEach(() => resetDecisionSessionState());
afterEach(() => cleanup());

const confirmButton = () => screen.getByRole('button', { name: /confirm answer/i }) as HTMLButtonElement;
const radio = (name: RegExp) => screen.getByRole('radio', { name }) as HTMLButtonElement;

async function openPage(handlers: Record<string, RpcHandler>, decisionNumber = 17) {
  route.id = decisionNumber === 17 ? fx.detailLoaded.decision.id : id(decisionNumber);
  resetRpc({ pm_list_assignable_users: users, ...handlers });
  render(<DecisionDetailPage />);
  await screen.findByText('fx4292r page first', { selector: 'h1' });
}

/** pm_answer_decision's return after the owner answered A (captured answer_ret). */
const saved = fx.answerRet;

describe('S1: a saved answer survives a failed refetch', () => {
  it('keeps the decision, shows the returned answer, and the reload error inline', async () => {
    let reads = 0;
    await openPage({
      pm_get_decision_detail: () =>
        reads++ === 0 ? { data: fx.detailLoaded, error: null } : { data: null, error: { message: 'network down' } },
      pm_answer_decision: ok(saved),
    });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    expect((await screen.findByText(LOAD_FAILED_TEXT)).closest('[role="alert"]')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
    expect(document.body.textContent).not.toContain('network down');
    expect(screen.getByText('fx4292r page first, edited', { selector: 'h1' })).toBeTruthy(); // the returned decision
    expect(screen.getByText(/Answered by/).textContent).toContain('Owner');
    // the page stayed (not the error page); PR-3: its back link leads to the list
    expect(screen.getByText(/Back to Decisions/).closest('a')?.getAttribute('href')).toBe('/dashboard/pm/decisions');
  });

  it('a first load that fails is still the error page', async () => {
    route.id = id(17);
    resetRpc({ pm_get_decision_detail: fail({ message: 'network down' }), pm_list_assignable_users: users });
    render(<DecisionDetailPage />);
    expect(await screen.findByText(LOAD_FAILED_TEXT)).toBeTruthy();
    expect(document.body.textContent).not.toContain('network down');
    expect(screen.getByText(/Back to Decisions/).closest('a')?.getAttribute('href')).toBe('/dashboard/pm/decisions');
  });
});

describe('S3: in flight, and the same revision with changed text', () => {
  it('Confirm is disabled and reads "Saving..." while the answer is in flight; a double click makes one call', async () => {
    let release!: (a: RpcAnswer) => void;
    const pending = new Promise<RpcAnswer>((r) => {
      release = r;
    });
    await openPage({
      pm_get_decision_detail: ok(fx.detailLoaded),
      pm_answer_decision: (() => pending) as unknown as RpcHandler,
    });
    fireEvent.click(radio(/^A\s*First/));
    const button = confirmButton();
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.click(button);
    const saving = await screen.findByRole('button', { name: /saving/i });
    expect((saving as HTMLButtonElement).disabled).toBe(true);
    expect(radio(/^B\s*Second/).disabled).toBe(true);
    expect(callNames().filter((n) => n === 'pm_answer_decision')).toHaveLength(1);
    release({ data: saved, error: null });
    await waitFor(() => expect(screen.queryByText('Saving...')).toBeNull());
    expect(callNames().filter((n) => n === 'pm_answer_decision')).toHaveLength(1);
  });

  it('the same revision with changed option text clears the pending pick', () => {
    const d = fx.detailLoaded.decision;
    const props = { onConfirm: vi.fn(async () => true), busy: false, error: null, disabledReason: null };
    const { rerender } = render(<DecisionOptions decision={d} {...props} />);
    fireEvent.click(radio(/^A\s*First/));
    expect(radio(/^A\s*First/).getAttribute('aria-checked')).toBe('true');
    // synthetic: the captured decision with one option's text changed and the revision left as it was
    const reworded = { ...d, options: d.options.map((o) => (o.key === 'A' ? { ...o, label: 'First, reworded' } : o)) };
    expect(reworded[DECISION_REVISION_FIELD]).toBe(d[DECISION_REVISION_FIELD]);
    rerender(<DecisionOptions decision={reworded} {...props} />);
    expect(radio(/^A\s*First, reworded/).getAttribute('aria-checked')).toBe('false');
    expect(screen.getByRole('status').textContent).toBe(CONTENT_CHANGED_NOTICE);
  });
});

describe('S4: DecisionOptions handles content changes itself (no page needed)', () => {
  const props = { onConfirm: vi.fn(async () => true), busy: false, error: null, disabledReason: null };

  it('a new revision clears the pick and the Other text and shows the notice', () => {
    const d = fx.detailLoaded.decision;
    const { rerender } = render(<DecisionOptions decision={d} {...props} />);
    fireEvent.click(radio(/^\+\s*Other/));
    fireEvent.change(screen.getByRole('textbox', { name: 'Your answer' }), { target: { value: 'pending words' } });
    rerender(<DecisionOptions decision={fx.detailEdited.decision} {...props} />);
    expect(screen.getByRole('status').textContent).toBe(CONTENT_CHANGED_NOTICE);
    expect(screen.queryByRole('textbox', { name: 'Your answer' })).toBeNull();
    fireEvent.click(radio(/^\+\s*Other/));
    expect((screen.getByRole('textbox', { name: 'Your answer' }) as HTMLTextAreaElement).value).toBe('');
    expect(confirmButton().disabled).toBe(true);
  });

  it('answering does not announce a content change: the captured edited decision, then the same decision answered', () => {
    const d = fx.detailEdited.decision;
    const { rerender } = render(<DecisionOptions decision={d} {...props} />);
    fireEvent.click(radio(/^A\s*First/));
    expect(saved[DECISION_REVISION_FIELD]).toBe(d[DECISION_REVISION_FIELD]); // answering leaves content_rev as it was
    rerender(<DecisionOptions decision={saved} {...props} />);
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByText(/Answered by/)).toBeTruthy();
  });

  it('a content change hides an earlier refusal until the next attempt', () => {
    const d = fx.detailLoaded.decision;
    const withError = { ...props, error: 'some refusal' };
    const { rerender } = render(<DecisionOptions decision={d} {...withError} />);
    expect(screen.getByRole('alert').textContent).toBe('some refusal');
    rerender(<DecisionOptions decision={fx.detailEdited.decision} {...withError} />);
    expect(screen.getByRole('status').textContent).toBe(CONTENT_CHANGED_NOTICE);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('unchanged content keeps the pick', () => {
    const d = fx.detailLoaded.decision;
    const { rerender } = render(<DecisionOptions decision={d} {...props} />);
    fireEvent.click(radio(/^A\s*First/));
    rerender(<DecisionOptions decision={{ ...d, comment_count: d.comment_count + 1 }} {...props} />);
    expect(radio(/^A\s*First/).getAttribute('aria-checked')).toBe('true');
    expect(screen.queryByRole('status')).toBeNull();
  });
});

describe('S6: radio group, keyboard and focus', () => {
  const props = { onConfirm: vi.fn(async () => true), busy: false, error: null, disabledReason: null };

  it('is a radiogroup of radios with one tab stop that follows the pick', () => {
    render(<DecisionOptions decision={fx.detailLoaded.decision} {...props} />);
    expect(screen.getByRole('radiogroup', { name: 'Options' })).toBeTruthy();
    const radios = screen.getAllByRole('radio');
    expect(radios).toHaveLength(4); // A, B, C, Other
    expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1']);
    expect(radios.map((r) => r.getAttribute('aria-checked'))).toEqual(['false', 'false', 'false', 'false']);
    fireEvent.click(radios[1]);
    expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['-1', '0', '-1', '-1']);
  });

  it('arrow keys move the pick and the focus, wrap at both ends, and Other reveals its text box', () => {
    render(<DecisionOptions decision={fx.detailLoaded.decision} {...props} />);
    const [a, b, c, other] = screen.getAllByRole('radio');
    a.focus();
    fireEvent.keyDown(a, { key: 'ArrowDown' });
    expect(b.getAttribute('aria-checked')).toBe('true');
    expect(document.activeElement).toBe(b);
    fireEvent.keyDown(b, { key: 'ArrowRight' });
    expect(c.getAttribute('aria-checked')).toBe('true');
    fireEvent.keyDown(c, { key: 'ArrowDown' });
    expect(other.getAttribute('aria-checked')).toBe('true');
    expect(document.activeElement).toBe(other);
    expect(screen.getByRole('textbox', { name: 'Your answer' })).toBeTruthy();
    fireEvent.keyDown(other, { key: 'ArrowDown' });
    expect(a.getAttribute('aria-checked')).toBe('true');
    expect(document.activeElement).toBe(a);
    expect(screen.queryByRole('textbox', { name: 'Your answer' })).toBeNull();
    fireEvent.keyDown(a, { key: 'ArrowUp' });
    expect(other.getAttribute('aria-checked')).toBe('true');
    fireEvent.keyDown(other, { key: 'ArrowLeft' });
    expect(c.getAttribute('aria-checked')).toBe('true');
  });

  it('arrow keys do nothing while the controls are disabled', () => {
    render(<DecisionOptions decision={fx.detailLoaded.decision} {...props} busy />);
    const [x1, x2] = screen.getAllByRole('radio');
    fireEvent.keyDown(x1, { key: 'ArrowDown' });
    expect(x2.getAttribute('aria-checked')).toBe('false');
  });

  it('after a stale refusal the notice has the focus', async () => {
    let answered = 0;
    await openPage({
      pm_get_decision_detail: () => ({ data: answered > 0 ? fx.detailEdited : fx.detailLoaded, error: null }),
      pm_answer_decision: () => {
        answered += 1;
        return { data: null, error: FX.err_stale_revision };
      },
    });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    await screen.findByText('fx4292r page first, edited');
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('status')));
    expect(screen.getByRole('status').textContent).toBe(STALE_REVISION_MESSAGE);
  });

  it('after a refusal the alert has the focus', async () => {
    await openPage({ pm_get_decision_detail: ok(fx.detailLoaded), pm_answer_decision: fail(FX.err_owner_not_portal) });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    const alert = await screen.findByRole('alert');
    await waitFor(() => expect(document.activeElement).toBe(alert));
  });
});

describe('U1: the Created-by row is the mock row', () => {
  it('label inside the purple pill, grey "Agent" text after it', async () => {
    await openPage({ pm_get_decision_detail: ok(fx.detailLoaded) });
    const row = screen.getByText('Created by', { selector: 'div' }).parentElement as HTMLElement;
    const pill = within(row).getByText('fx lane');
    expect(pill.className).toContain('bg-purple-100');
    const mark = within(row).getByText('Agent');
    expect(mark.className).toContain('text-gray-400');
    expect(mark.className).not.toContain('bg-purple');
    expect(within(row).queryByTestId('actor-owner')).toBeNull();
  });

  it('an agent label that looks like markup is text', () => {
    const { container } = render(<ActorBadge kind="agent" label="<img src=x>" variant="created" />);
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByText('<img src=x>')).toBeTruthy();
  });
});

const ev = (e: Partial<PmDecisionEvent> & Pick<PmDecisionEvent, 'event_type'>): PmDecisionEvent => ({
  ...fx.detailHistory.events[0],
  ...e,
});
const eventsOf = (name: string) => fx.detailHistory.events.filter((e) => e.event_type === name);
const text = () => screen.getByTestId('event-text').textContent;

describe('S2 + U2: who acted, and the event wording of the mock', () => {
  it('an agent event labelled "Owner." has the Agent mark and is not Owner', () => {
    const created = ev({ event_type: 'created', actor_kind: 'agent', actor_label: 'Owner.' });
    const answered = ev({ ...eventsOf('answered')[0], actor_kind: 'agent', actor_label: 'Owner.', caller_id: null });
    render(<DecisionThread comments={[]} events={[created, { ...answered, id: id(900), seq: 999 }]} />);
    expect(screen.queryByTestId('actor-owner')).toBeNull();
    expect(screen.getAllByTestId('actor-agent')).toHaveLength(2);
    const texts = screen.getAllByTestId('event-text').map((n) => n.textContent);
    expect(texts).toEqual(['Owner. answered: A, First', 'Created by Owner.']);
  });

  it('an unknown kind renders as "unknown" with a neutral pill: not Owner, not Agent', () => {
    const odd = ev({ ...eventsOf('answered')[0], actor_kind: 'robot' as unknown as DecisionActorKind, actor_label: 'Owner.' });
    const comment = { ...fx.detailHistory.comments[0], author_kind: 'robot' as unknown as DecisionActorKind, author_label: 'Owner.' };
    render(<DecisionThread comments={[comment]} events={[odd]} />);
    expect(screen.queryByTestId('actor-owner')).toBeNull();
    expect(screen.queryByTestId('actor-agent')).toBeNull();
    expect(screen.getAllByTestId('actor-unknown')).toHaveLength(2);
    expect(text()).toBe('unknown answered: A, First');
    expect(screen.getByTestId('decision-comment').className).not.toContain('bg-blue-50');
    expect(actorDisplay('robot' as unknown as DecisionActorKind, 'Owner.')).toEqual({ mark: 'unknown', isOwner: false, label: null, callerId: null });
  });

  it('every known kind is Owner or Agent, never unknown', () => {
    expect(KNOWN_KINDS).toEqual(['owner', 'agent']);
    for (const k of KNOWN_KINDS) expect(actorDisplay(k, 'x').mark).not.toBe('unknown');
  });

  it('owner events start with Owner and carry no agent mark', () => {
    render(<DecisionThread comments={[]} events={[eventsOf('answered')[0]]} />);
    expect(text()).toBe('Owner answered: A, First');
    expect(within(screen.getByTestId('event-text')).getByTestId('actor-owner').textContent).toBe('Owner');
    expect(screen.queryByTestId('actor-agent')).toBeNull();
  });

  it('wording per event type, copied from the mock where it has one', () => {
    const parts = (e: PmDecisionEvent) => {
      const p = eventParts(e);
      return `${p.before}${p.actor.mark === 'owner' ? 'Owner' : p.actor.label ?? 'unknown'}${p.after}`;
    };
    const agent = (t: PmDecisionEvent['event_type'], extra: Partial<PmDecisionEvent> = {}) =>
      ev({ event_type: t, actor_kind: 'agent', actor_label: 'MCP lane', ...extra });
    const owner = (t: PmDecisionEvent['event_type'], extra: Partial<PmDecisionEvent> = {}) =>
      ev({ event_type: t, actor_kind: 'owner', actor_label: null, ...extra });
    const value = (choice: string, label: string | null) => ({ status: 'answered' as const, answer: { choice, label, text: null } });
    // mock: "Created by MCP lane", "MCP lane withdrew the decision", "Owner answered: A, 30 days",
    // "Owner answered: Other", "Owner reopened the decision"
    expect(parts(agent('created'))).toBe('Created by MCP lane');
    expect(parts(agent('withdrawn'))).toBe('MCP lane withdrew the decision');
    expect(parts(owner('answered', { new_value: value('A', 'First') }))).toBe('Owner answered: A, First');
    expect(parts(owner('answered', { new_value: value('other', 'Other') }))).toBe('Owner answered: Other');
    expect(parts(owner('reopened'))).toBe('Owner reopened the decision');
    // no mock wording: edited, answer_changed, and an event type the page does not know
    expect(parts(agent('edited'))).toBe('MCP lane edited the decision');
    expect(parts(owner('answer_changed', { new_value: value('B', 'Second') }))).toBe('Owner changed the answer to: B, Second');
    expect(parts(agent('mystery' as unknown as PmDecisionEvent['event_type']))).toBe('MCP lane recorded mystery');
  });

  it('an agent label is text in an event too', () => {
    const e = ev({ event_type: 'created', actor_kind: 'agent', actor_label: '<b>x</b>' });
    const { container } = render(<DecisionThread comments={[]} events={[e]} />);
    expect(container.querySelector('b')).toBeNull();
    expect(text()).toBe('Created by <b>x</b>');
  });
});

describe('U5: plain sentences for the two access refusals only', () => {
  it('maps on code AND message; everything else is the database text', () => {
    const t = failureText({ code: '42501', message: 'Access denied: not on the decision owner list' });
    expect(t).toEqual({ text: 'Only the owner can answer this decision.', raw: 'Access denied: not on the decision owner list' });
    const p = failureText({ code: '42501', message: 'Access denied: owner answers are accepted from the admin portal only' });
    expect(p.text).toBe('Answers can only be given from the admin portal while signed in.');
    // right text, wrong code; right code, other text
    expect(failureText({ code: 'P0001', message: 'Access denied: not on the decision owner list' }).raw).toBeNull();
    expect(failureText({ code: null, message: 'Access denied: not on the decision owner list' }).raw).toBeNull();
    expect(failureText({ code: '42501', message: 'Access denied: internal role required' })).toEqual({
      text: 'Access denied: internal role required',
      raw: null,
    });
  });

  it('the page shows another 42501 text as the database wrote it, with no detail line', async () => {
    await openPage({ pm_get_decision_detail: ok(fx.detailLoaded), pm_answer_decision: fail(FX.err_stranger_list) });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe('Access denied: internal role required');
    expect(confirmButton().disabled).toBe(false);
  });
});

describe('revision: an opaque string, matched on code and text', () => {
  const BIG = '9007199254740993'; // 2^53 + 1: Number(BIG) === 9007199254740992

  it('a value beyond 2^53 is sent back unchanged', async () => {
    expect(String(Number(BIG))).not.toBe(BIG);
    const big = { ...fx.detailLoaded, decision: { ...fx.detailLoaded.decision, [DECISION_REVISION_FIELD]: BIG } };
    await openPage({ pm_get_decision_detail: ok(big), pm_answer_decision: ok(saved) });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames()).toContain('pm_answer_decision'));
    const sent = rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params?.[EXPECTED_REVISION_PARAM];
    expect(sent).toBe(BIG);
    expect(typeof sent).toBe('string');
  });

  it('a non-empty string or a safe-integer JSON number counts as a revision; an unsafe number does not', () => {
    expect(hasRevision({ [DECISION_REVISION_FIELD]: BIG })).toBe(true);
    expect(hasRevision({ [DECISION_REVISION_FIELD]: 7 })).toBe(true);
    expect(hasRevision({ [DECISION_REVISION_FIELD]: Number.MAX_SAFE_INTEGER + 2 })).toBe(false);
    expect(hasRevision({ [DECISION_REVISION_FIELD]: 1.5 })).toBe(false);
    expect(hasRevision({ [DECISION_REVISION_FIELD]: '' })).toBe(false);
    expect(hasRevision({})).toBe(false);
  });

  it('a revision that arrives as a JSON number (bigint column) is sent as its string', async () => {
    const numeric = { ...fx.detailLoaded, decision: { ...fx.detailLoaded.decision, [DECISION_REVISION_FIELD]: 3 } };
    await openPage({ pm_get_decision_detail: ok(numeric), pm_answer_decision: ok(saved) });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    await waitFor(() => expect(callNames()).toContain('pm_answer_decision'));
    expect(rpcState.calls.find((c) => c.fn === 'pm_answer_decision')?.params?.[EXPECTED_REVISION_PARAM]).toBe('3');
  });

  it('the stale refusal needs its code and its text', () => {
    expect(isStaleRevisionRefusal({ code: STALE_REVISION_CODE, message: STALE_REVISION_MESSAGE })).toBe(true);
    expect(isStaleRevisionRefusal({ code: '42501', message: STALE_REVISION_MESSAGE })).toBe(false);
    expect(isStaleRevisionRefusal({ code: STALE_REVISION_CODE, message: 'something else' })).toBe(false);
    expect(isStaleRevisionRefusal(null)).toBe(false);
  });

  it('the stale text with another code is an ordinary error: alert, no reset notice', async () => {
    await openPage({
      pm_get_decision_detail: ok(fx.detailLoaded),
      pm_answer_decision: fail({ ...FX.err_stale_revision, code: '42501' }),
    });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe(STALE_REVISION_MESSAGE);
    expect(screen.queryByRole('status')).toBeNull();
    expect(radio(/^A\s*First/).getAttribute('aria-checked')).toBe('true');
  });
});

/** The user ids of the captures (generated stand-ins), with a name for the page's user list. */
const internalCaller = fx.detailInternalCreated.decision.caller_id as string;
const ownerId = fx.answerRet.answered_by as string;
const userList = ok([
  { id: internalCaller, display_name: 'internal tester', email: 'pat@example.test' },
  { id: ownerId, display_name: 'owner tester', email: 'olive@example.test' },
]);

async function openInternalCreated(list: RpcHandler) {
  route.id = fx.detailInternalCreated.decision.id;
  resetRpc({ pm_get_decision_detail: ok(fx.detailInternalCreated), pm_list_assignable_users: list });
  render(<DecisionDetailPage />);
  await screen.findByText('fx4292r page by an internal user', { selector: 'h1' });
}

describe('Internal user: a signed-in non-owner (kind agent with caller_id) is not Agent and not Owner', () => {
  it('captured shapes: caller_id is set, the stored label is the fixed "internal user"', () => {
    expect(fx.createInternal.caller_id).toBeTruthy();
    expect(fx.createInternal.created_by_kind).toBe('agent');
    expect(fx.createInternal.created_by_label).toBe('internal user');
    expect(fx.detailInternalComment.comments[0].caller_id).toBeTruthy();
    expect(fx.detailInternalCreated.events[0].caller_id).toBeTruthy();
    expect(fx.detailLoaded.decision.caller_id).toBeNull(); // an agent without a session
  });

  it('Created-by row: neutral "Internal user" pill and the resolved name; no Agent mark, no Owner, no stored label', async () => {
    await openInternalCreated(userList);
    const row = screen.getByText('Created by', { selector: 'div' }).parentElement as HTMLElement;
    const pill = within(row).getByTestId('actor-internal');
    expect(pill.textContent).toBe('Internal user');
    expect(pill.className).not.toContain('purple');
    expect(pill.className).not.toContain('primary');
    await waitFor(() => expect(within(row).getByTestId('internal-user-name').textContent).toBe('internal tester'));
    expect(within(row).queryByTestId('actor-agent')).toBeNull();
    expect(within(row).queryByTestId('actor-owner')).toBeNull();
    expect(row.textContent).not.toContain('internal user');
    expect(row.textContent).not.toContain('Agent');
  });

  it('a user the list does not contain is "unknown user"', async () => {
    await openInternalCreated(ok([]));
    const row = screen.getByText('Created by', { selector: 'div' }).parentElement as HTMLElement;
    expect(within(row).getByTestId('internal-user-name').textContent).toBe('unknown user');
  });

  it('comment card from the captured detail: Internal user, not tinted as Owner', () => {
    render(<DecisionThread comments={fx.detailInternalComment.comments} events={[]} />);
    const card = screen.getByTestId('decision-comment');
    expect(within(card).getByTestId('actor-internal').textContent).toBe('Internal user');
    expect(within(card).queryByTestId('actor-agent')).toBeNull();
    expect(within(card).queryByTestId('actor-owner')).toBeNull();
    expect(card.className).not.toContain('bg-blue-50');
  });

  it('event from the captured detail: "Created by Internal user (<name>)" with no Agent mark', () => {
    render(<DecisionThread comments={[]} events={fx.detailInternalCreated.events} />);
    expect(text()).toBe('Created by Internal user (unknown user)');
    expect(screen.queryByTestId('actor-agent')).toBeNull();
    expect(screen.queryByTestId('actor-owner')).toBeNull();
  });

  it('a stored label is never shown for an internal user, whatever it says', () => {
    const comment = { ...fx.detailInternalComment.comments[0], author_label: 'Owner.' };
    render(<DecisionThread comments={[comment]} events={[]} />);
    expect(screen.getByTestId('actor-internal')).toBeTruthy();
    expect(screen.queryByText('Owner.')).toBeNull();
    expect(screen.queryByTestId('actor-owner')).toBeNull();
  });

  it('an owner row that carries caller_id (the capture has it) stays Owner', () => {
    const { comments, events } = fx.detailHistory;
    expect(comments.find((c) => c.author_kind === 'owner')?.caller_id).toBeTruthy();
    render(<DecisionThread comments={comments} events={events} />);
    expect(screen.queryByTestId('actor-internal')).toBeNull();
    expect(screen.getAllByTestId('actor-owner').length).toBeGreaterThan(0);
  });

  it('an agent without a session keeps its label inside the pill (Created-by row)', async () => {
    await openPage({ pm_get_decision_detail: ok(fx.detailLoaded), pm_list_assignable_users: userList });
    const row = screen.getByText('Created by', { selector: 'div' }).parentElement as HTMLElement;
    expect(within(row).getByText('fx lane').className).toContain('bg-purple-100');
    expect(within(row).queryByTestId('actor-internal')).toBeNull();
  });
});

describe('Answered row: the answerer is answered_by, resolved by name', () => {
  it('"Owner · <name>" from answered_by (the decision caller_id is the creator, not the answerer)', async () => {
    expect(fx.answerRet.answered_by).toBe(ownerId);
    expect(fx.answerRet.caller_id).toBeNull();
    route.id = detailAnswered.decision.id;
    resetRpc({ pm_get_decision_detail: ok(detailAnswered), pm_list_assignable_users: userList });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first, edited', { selector: 'h1' });
    await waitFor(() => expect(screen.getByTestId('answered-row').textContent).toBe('Owner · owner tester'));
  });
});

describe('content change notice: revision, not activity', () => {
  it('captured pair: an owner comment leaves content_rev as it was, so the pending pick stays and no notice shows', async () => {
    const afterComment = fx.detailHistory; // rev_after_owner_comment: same decision, owner comment added
    expect(FX.rev_after_owner_comment).toBe(FX.detail_d1_after_edit_and_comment.decision.content_rev);
    expect(contentSignature(afterComment.decision)).toBe(contentSignature(fx.detailEdited.decision));
    let commented = false;
    route.id = fx.detailEdited.decision.id;
    resetRpc({
      pm_get_decision_detail: () => ({ data: commented ? afterComment : fx.detailEdited, error: null }),
      pm_add_decision_comment: () => {
        commented = true;
        return { data: fx.commentOwner, error: null };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first, edited', { selector: 'h1' });
    fireEvent.click(radio(/^B\s*Second/));
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: 'Owner comment.' } });
    fireEvent.click(screen.getByRole('button', { name: /send/i }));
    await waitFor(() => expect(callNames().filter((n) => n === 'pm_get_decision_detail')).toHaveLength(2));
    await screen.findAllByTestId('decision-comment');
    await waitFor(() => expect(screen.getAllByTestId('decision-comment').length).toBeGreaterThan(0));
    expect(screen.queryByRole('status')).toBeNull();
    expect(radio(/^B\s*Second/).getAttribute('aria-checked')).toBe('true');
  });

  it('captured pair: an agent edit moves content_rev (1 to 2), so the pick is cleared and the notice shows', async () => {
    expect(FX.rev_loaded).toBe(fx.detailLoaded.decision.content_rev);
    expect(FX.rev_after_owner_comment).not.toBe(FX.rev_loaded);
    let edited = false;
    route.id = fx.detailLoaded.decision.id;
    resetRpc({
      pm_get_decision_detail: () => ({ data: edited ? fx.detailEdited : fx.detailLoaded, error: null }),
      pm_add_decision_comment: () => {
        edited = true;
        return { data: fx.commentOwner, error: null };
      },
      pm_list_assignable_users: users,
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    fireEvent.click(radio(/^B\s*Second/));
    fireEvent.change(screen.getByPlaceholderText('Add a comment...'), { target: { value: 'Owner comment.' } });
    fireEvent.click(screen.getByRole('button', { name: /send/i }));
    expect((await screen.findByRole('status')).textContent).toBe(CONTENT_CHANGED_NOTICE);
    expect(radio(/^B\s*Second/).getAttribute('aria-checked')).toBe('false');
  });
});

describe('real refusals', () => {
  it('stale: the captured PT409 refusal (with details) shows the plain notice, details stay out of the text', async () => {
    expect(FX.err_stale_revision.code).toBe('PT409');
    expect(FX.err_stale_revision.details).toMatch(/shown revision/);
    let answered = 0;
    await openPage({
      pm_get_decision_detail: () => ({ data: answered > 0 ? fx.detailEdited : fx.detailLoaded, error: null }),
      pm_answer_decision: () => {
        answered += 1;
        return { data: null, error: FX.err_stale_revision };
      },
    });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('status')).textContent).toBe('The decision changed, review it again');
    expect(document.body.textContent).not.toContain('shown revision');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('a missing revision (22004) is an ordinary refusal, shown as returned', async () => {
    await openPage({ pm_get_decision_detail: ok(fx.detailLoaded), pm_answer_decision: fail(FX.err_null_revision) });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe('The content revision shown is required');
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('an internal user answering: the not-owner refusal (captured) is the plain sentence and disables the controls', async () => {
    await openPage({ pm_get_decision_detail: ok(fx.detailLoaded), pm_answer_decision: fail(FX.err_answer_internal) });
    fireEvent.click(radio(/^A\s*First/));
    fireEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toContain('Only the owner can answer this decision.');
    expect(confirmButton().disabled).toBe(true);
  });

  it('names match migration 20261222120000: content_rev, p_content_rev, PT409 / the refusal text', () => {
    expect(DECISION_REVISION_FIELD).toBe('content_rev');
    expect(EXPECTED_REVISION_PARAM).toBe('p_content_rev');
    expect(STALE_REVISION_CODE).toBe(FX.err_stale_revision.code);
    expect(STALE_REVISION_MESSAGE).toBe(FX.err_stale_revision.message);
  });
});
