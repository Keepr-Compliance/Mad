'use client';

/**
 * DecisionThread - comments and events of one decision, newest first (BACKLOG-4292).
 *
 * Ordered by `seq`, the write-order key the database assigns to both tables. Rows
 * written in one transaction share created_at, so created_at cannot order them.
 * Markup follows TaskActivityTimeline (comment cards, centred event pills); owner
 * comments use the support ConversationThread requester tint.
 */

import type { PmDecisionComment, PmDecisionEvent } from '@/lib/pm-types';
import {
  actorDisplay,
  eventParts,
  eventSymbol,
  UNKNOWN_ACTOR,
  formatDecisionEventTime,
  formatDecisionTimestamp,
} from '@/lib/pm-decision-display';
import { ActorBadge, AgentMark, UnknownPill } from './ActorBadge';

export type DecisionThreadEntry =
  | { type: 'comment'; seq: number; data: PmDecisionComment }
  | { type: 'event'; seq: number; data: PmDecisionEvent };

/** Comments and events merged and sorted by seq, newest first. */
export function buildDecisionThread(
  comments: PmDecisionComment[],
  events: PmDecisionEvent[]
): DecisionThreadEntry[] {
  const entries: DecisionThreadEntry[] = [
    ...comments.map((c) => ({ type: 'comment' as const, seq: c.seq, data: c })),
    ...events.map((e) => ({ type: 'event' as const, seq: e.seq, data: e })),
  ];
  return entries.sort((a, b) => b.seq - a.seq);
}

function CommentCard({ comment }: { comment: PmDecisionComment }) {
  const own = actorDisplay(comment.author_kind, comment.author_label).mark === 'owner';
  return (
    <div
      data-testid="decision-comment"
      className={`rounded-lg p-4 border ${own ? 'bg-blue-50 border-blue-200' : 'bg-white border-gray-200'}`}
    >
      <div className="flex items-center justify-between mb-2 gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <ActorBadge kind={comment.author_kind} label={comment.author_label} />
        </div>
        <span className="text-xs text-gray-400 shrink-0">{formatDecisionTimestamp(comment.created_at)}</span>
      </div>
      <div className="text-sm text-gray-700 whitespace-pre-wrap">{comment.body}</div>
    </div>
  );
}

function EventPill({ event }: { event: PmDecisionEvent }) {
  const { actor, before, after } = eventParts(event);
  return (
    <div data-testid="decision-event" className="flex items-center justify-center py-1">
      <div className="flex items-center flex-wrap justify-center gap-2 px-3 py-1.5 bg-gray-50 rounded-full text-xs text-gray-500">
        <span className="inline-flex items-center justify-center h-4 w-4 rounded-full text-[10px] font-bold bg-gray-200 text-gray-600">
          {eventSymbol(event)}
        </span>
        <span data-testid="event-text">
          {before}
          {actor.mark === 'owner' ? (
            <span data-testid="actor-owner">Owner</span>
          ) : actor.mark === 'agent' ? (
            actor.label
          ) : (
            UNKNOWN_ACTOR
          )}
          {after}
        </span>
        {actor.mark === 'agent' && <AgentMark />}
        {actor.mark === 'unknown' && <UnknownPill />}
        <span className="text-gray-400">&middot;</span>
        <span className="text-gray-400">{formatDecisionEventTime(event.created_at)}</span>
      </div>
    </div>
  );
}

interface DecisionThreadProps {
  comments: PmDecisionComment[];
  events: PmDecisionEvent[];
}

export function DecisionThread({ comments, events }: DecisionThreadProps) {
  const entries = buildDecisionThread(comments, events);
  if (entries.length === 0) {
    return <div className="text-center py-8 text-gray-400 text-sm">No comments yet</div>;
  }
  return (
    <div className="space-y-3">
      {entries.map((entry) =>
        entry.type === 'comment' ? (
          <CommentCard key={`c-${entry.data.id}`} comment={entry.data} />
        ) : (
          <EventPill key={`e-${entry.data.id}`} event={entry.data} />
        )
      )}
    </div>
  );
}
