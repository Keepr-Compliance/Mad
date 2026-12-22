'use client';

/**
 * Who wrote or did something on a decision (BACKLOG-4292).
 *
 * "Owner" is shown only when the kind column says owner. An agent's label is free
 * text: it is rendered as plain text (React escapes it) next to an "Agent" pill,
 * even when it reads like "Owner.".
 */

import type { DecisionActorKind } from '@/lib/pm-types';
import { actorDisplay } from '@/lib/pm-decision-display';

const PILL = 'inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium';

interface ActorBadgeProps {
  kind: DecisionActorKind;
  label: string | null | undefined;
}

export function ActorBadge({ kind, label }: ActorBadgeProps) {
  const actor = actorDisplay(kind, label);
  if (actor.isOwner) {
    return (
      <span data-testid="actor-owner" className={`${PILL} bg-primary-100 text-primary-800`}>
        Owner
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
