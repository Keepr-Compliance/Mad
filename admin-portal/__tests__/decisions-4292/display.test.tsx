// @vitest-environment jsdom

/**
 * BACKLOG-4292: "Owner" only from the kind columns. An agent label is free text:
 * shown escaped beside an Agent pill, even when it reads "Owner." (a unit input: the
 * label is free text an agent may write). Unknown user ids render as "unknown user".
 */
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { ActorBadge } from '@/app/dashboard/pm/decisions/components/ActorBadge';
import { DecisionThread, buildDecisionThread } from '@/app/dashboard/pm/decisions/components/DecisionThread';
import { actorDisplay, errorMessage, userName, UNKNOWN_USER } from '@/lib/pm-decision-display';
import type { PmDecisionComment } from '@/lib/pm-types';
import { FX, id } from './fixtures';
import { fx } from './typed';

afterEach(() => cleanup());

describe('attribution (BACKLOG-4292)', () => {
  it('an agent labelled "Owner." is shown as that label with an Agent pill, never as Owner', () => {
    const d = fx.detailLoaded.decision;
    expect(d.created_by_kind).toBe('agent');
    expect(d.caller_id).toBeNull(); // no signed-in user behind it: an agent
    render(<ActorBadge kind={d.created_by_kind} label="Owner." />);
    expect(screen.queryByTestId('actor-owner')).toBeNull();
    const agent = screen.getByTestId('actor-agent');
    expect(agent.textContent).toBe('Owner.Agent');
  });

  it('owner kind shows Owner and ignores the label', () => {
    render(<ActorBadge kind="owner" label="fx lane" />);
    expect(screen.getByTestId('actor-owner').textContent).toBe('Owner');
    expect(screen.queryByText('fx lane')).toBeNull();
  });

  it('labels that look like markup render as text', () => {
    const { container } = render(<ActorBadge kind="agent" label="<b>x</b>" />);
    expect(container.querySelector('b')).toBeNull();
    expect(screen.getByText('<b>x</b>')).toBeTruthy();
  });

  it('every label variant with kind agent stays agent', () => {
    for (const label of ['Owner', 'owner ', 'OWNER', 'Owner.', '0wner']) {
      expect(actorDisplay('agent', label).isOwner).toBe(false);
    }
  });

  it('an unknown or missing user id renders as "unknown user", never the id', () => {
    const users = new Map([[id(99), { display_name: 'Someone', email: 'someone@example.test' }]]);
    expect(userName(id(3), users)).toBe(UNKNOWN_USER);
    expect(userName(null, users)).toBe(UNKNOWN_USER);
    expect(userName(id(99), users)).toBe('Someone');
  });

  it('errorMessage reads .message from the plain error object', () => {
    expect(errorMessage(FX.err_not_owner)).toBe('Access denied: not on the decision owner list');
    expect(errorMessage({})).toBe('Something went wrong');
  });
});

describe('thread (BACKLOG-4292)', () => {
  it('orders comments and events by seq, newest first, although created_at is tied', () => {
    const { comments, events } = fx.detailHistory;
    expect(new Set([...comments, ...events].map((r) => r.created_at)).size).toBe(1);
    // ids in reverse seq order, so any id tiebreak gives a different order
    const reid = <T extends { id: string; seq: number }>(rows: T[]) => rows.map((r) => ({ ...r, id: id(1000 - r.seq) }));
    const order = buildDecisionThread(reid(comments), reid(events)).map((e) => e.seq);
    const seqs = [...comments, ...events].map((r) => r.seq).sort((a, b) => b - a);
    expect(order).toEqual(seqs);
    expect(order).toEqual([155, 153, 151, 149, 147, 145, 143, 139]);
  });

  it('renders the owner comment as Owner and agent comments with their labels', () => {
    render(<DecisionThread comments={fx.detailHistory.comments} events={fx.detailHistory.events} />);
    const cards = screen.getAllByTestId('decision-comment');
    expect(cards.map((c) => c.textContent?.includes('Owner comment.'))).toEqual([true, false, false]);
    expect(within(cards[0]).queryByTestId('actor-owner')).toBeTruthy();
    expect(within(cards[2]).getByTestId('actor-agent').textContent).toBe('fx laneAgent');
  });

  it('an empty thread says so', () => {
    const none: PmDecisionComment[] = [];
    render(<DecisionThread comments={none} events={[]} />);
    expect(screen.getByText('No comments yet')).toBeTruthy();
  });
});
