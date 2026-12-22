/**
 * Decision content revision (BACKLOG-4292).
 *
 * An answer is bound to the content the owner read: the read RPCs return the
 * decision's content revision, and pm_answer_decision takes the revision that was
 * on screen when the owner picked, refusing a stale one.
 *
 * Names follow migration 20261222120000. Every name the page depends on is in this
 * file: the JSON field, the RPC parameter and the refusal text.
 */

import type { PmDecision } from './pm-types';

/** JSON field on every decision returned by the read RPCs. */
export const DECISION_REVISION_FIELD = 'content_revision' as const;

/** pm_answer_decision parameter carrying the revision the owner saw. */
export const EXPECTED_REVISION_PARAM = 'p_expected_revision' as const;

/** pm_answer_decision's refusal when the decision changed after it was displayed. */
export const STALE_REVISION_MESSAGE = 'The decision changed, review it again';

/** Shown when a refetch brings different content while the page is open. */
export const CONTENT_CHANGED_NOTICE = 'The decision changed, review it again';

export type DecisionRevision = string | number;

export function decisionRevision(d: Pick<PmDecision, typeof DECISION_REVISION_FIELD>): DecisionRevision {
  return d[DECISION_REVISION_FIELD];
}

export function hasRevision(d: unknown): boolean {
  if (!d || typeof d !== 'object') return false;
  const v = (d as Record<string, unknown>)[DECISION_REVISION_FIELD];
  return typeof v === 'string' || typeof v === 'number';
}

export function isStaleRevisionRefusal(message: string | null): boolean {
  return message === STALE_REVISION_MESSAGE;
}

/**
 * What the owner reads: revision, title, context, options and the recommended key.
 * A change here clears a pending pick.
 */
export function contentSignature(
  d: Pick<PmDecision, typeof DECISION_REVISION_FIELD | 'title' | 'context' | 'options' | 'recommended_key'>
): string {
  return JSON.stringify([decisionRevision(d), d.title, d.context, d.options, d.recommended_key]);
}
