'use client';

/**
 * Who wrote or did something on a decision (BACKLOG-4292).
 *
 * Which of Owner / Agent / unknown it is comes from actorDisplay (the kind column)
 * and nowhere else. An agent's label is free text: it is rendered as plain text
 * (React escapes it), even when it reads like "Owner.". An unknown kind gets a
 * neutral pill reading "unknown", never Owner and never Agent.
 *
 * byline (default, comment cards): bold label, then a purple "Agent" pill.
 * created (the Created-by row): the label INSIDE the purple pill, grey "Agent" after.
 */

import type { DecisionActorKind } from '@/lib/pm-types';
import { actorDisplay, UNKNOWN_ACTOR, type ActorDisplay } from '@/lib/pm-decision-display';

const PILL = 'inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium';

interface ActorBadgeProps {
  kind: DecisionActorKind;
  label: string | null | undefined;
  variant?: 'byline' | 'created';
}

export function OwnerPill() {
  return (
    <span data-testid="actor-owner" className={`${PILL} bg-primary-100 text-primary-800`}>
      Owner
    </span>
  );
}

export function UnknownPill() {
  return (
    <span data-testid="actor-unknown" className={`${PILL} bg-gray-100 text-gray-600`}>
      {UNKNOWN_ACTOR}
    </span>
  );
}

/** The "Agent" mark on its own (event pills). */
export function AgentMark() {
  return (
    <span data-testid="actor-agent" className={`${PILL} bg-purple-100 text-purple-800`}>
      Agent
    </span>
  );
}

export function ActorBadgeFor({ actor, variant = 'byline' }: { actor: ActorDisplay; variant?: 'byline' | 'created' }) {
  if (actor.mark === 'owner') return <OwnerPill />;
  if (actor.mark === 'unknown') return <UnknownPill />;
  if (variant === 'created') {
    return (
      <span className="flex items-center gap-2 min-w-0" data-testid="actor-agent">
        <span className={`${PILL} bg-purple-100 text-purple-800 truncate`} title={actor.label ?? undefined}>
          {actor.label}
        </span>
        <span className="text-xs text-gray-400">Agent</span>
      </span>
    );
  }
  return (
    <span className="flex items-center gap-2 min-w-0" data-testid="actor-agent">
      <span className="text-sm font-medium text-gray-900 truncate" title={actor.label ?? undefined}>
        {actor.label}
      </span>
      <span className={`${PILL} bg-purple-100 text-purple-800`}>Agent</span>
    </span>
  );
}

export function ActorBadge({ kind, label, variant = 'byline' }: ActorBadgeProps) {
  return <ActorBadgeFor actor={actorDisplay(kind, label)} variant={variant} />;
}
