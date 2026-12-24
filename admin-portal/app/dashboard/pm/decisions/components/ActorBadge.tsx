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
import { actorDisplay, userName, UNKNOWN_ACTOR, type ActorDisplay } from '@/lib/pm-decision-display';
import { useDecisionUsers } from './DecisionUsers';

const PILL = 'inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium';

interface ActorBadgeProps {
  kind: DecisionActorKind;
  label: string | null | undefined;
  /** The database's caller_id: a signed-in non-owner is an internal user, whatever the label says. */
  callerId?: string | null;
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

/** A signed-in portal user who is not the owner: a neutral pill, distinct from Owner and from the purple Agent mark. */
export function InternalUserPill() {
  return (
    <span data-testid="actor-internal" className={`${PILL} bg-gray-100 text-gray-700`}>
      Internal user
    </span>
  );
}

/** The resolved name of an internal user, or "unknown user". */
export function InternalUserName({ callerId }: { callerId: string | null }) {
  const users = useDecisionUsers();
  return <>{userName(callerId, users)}</>;
}

/** The "Agent" mark on its own (event pills). */
export function AgentMark() {
  return (
    <span data-testid="actor-agent" className={`${PILL} bg-purple-100 text-purple-800`}>
      Agent
    </span>
  );
}

/** Every mark has a branch; a new ActorMark fails type-check here until it has one. */
export function ActorBadgeFor({ actor, variant = 'byline' }: { actor: ActorDisplay; variant?: 'byline' | 'created' }) {
  switch (actor.mark) {
    case 'owner':
      return <OwnerPill />;
    case 'unknown':
      return <UnknownPill />;
    case 'internal':
      return (
        <span className="flex items-center gap-2 min-w-0">
          <InternalUserPill />
          <span data-testid="internal-user-name" className="text-sm text-gray-700 truncate">
            <InternalUserName callerId={actor.callerId} />
          </span>
        </span>
      );
    case 'agent':
      if (variant === 'created') {
        // The mock's Created-by row: the label inside the purple pill, grey "Agent" after it.
        return (
          <>
            <span data-testid="actor-agent" className={`${PILL} bg-purple-100 text-purple-800`}>
              {actor.label}
            </span>
            <span className="text-xs text-gray-400">Agent</span>
          </>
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
    default: {
      const unhandled: never = actor.mark;
      void unhandled;
      return <UnknownPill />;
    }
  }
}

export function ActorBadge({ kind, label, callerId = null, variant = 'byline' }: ActorBadgeProps) {
  return <ActorBadgeFor actor={actorDisplay(kind, label, callerId)} variant={variant} />;
}
