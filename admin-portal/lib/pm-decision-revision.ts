/**
 * Decision content revision (BACKLOG-4292).
 *
 * An answer is bound to the content the owner read: the read RPCs return the
 * decision's content revision, and pm_answer_decision takes the revision that was
 * on screen when the owner picked, refusing a stale one.
 *
 * Names verified against supabase/migrations/20261222120000_backlog_4292_answer_revision.sql
 * (line numbers there). Every name the page depends on is in this file: the JSON
 * field, the RPC parameter, and the refusal's SQLSTATE and text.
 */

import type { PmDecision } from './pm-types';

/** JSON field on every decision returned by the read RPCs (migration :270, pm_decision_json 'content_rev'). A bigint: it arrives as a JSON number. */
export const DECISION_REVISION_FIELD = 'content_rev' as const;

/** pm_answer_decision parameter carrying the revision the owner saw (migration :354, p_content_rev bigint). */
export const EXPECTED_REVISION_PARAM = 'p_content_rev' as const;

/** pm_answer_decision's refusal when the decision changed after it was displayed (migration :99). */
export const STALE_REVISION_MESSAGE = 'The decision changed, review it again';

/** SQLSTATE of that refusal (migration :99, ERRCODE 'PT409'; PostgREST answers HTTP 409). */
export const STALE_REVISION_CODE = 'PT409';

/** Shown when a refetch brings different content while the page is open. */
export const CONTENT_CHANGED_NOTICE = 'The decision changed, review it again';

/**
 * Opaque. Held and sent as a string, never parsed, compared numerically or passed
 * through Number(): a value beyond 2^53 comes back unchanged.
 */
export type DecisionRevision = string;

/**
 * What the read RPCs carry. A bigint column reaches the browser as a JSON number
 * (PostgREST), already rounded by JSON.parse beyond 2^53, so a number is accepted
 * only when it is a safe integer and is carried on as its string.
 */
export type RawDecisionRevision = DecisionRevision | number;

export function decisionRevision(d: Pick<PmDecision, typeof DECISION_REVISION_FIELD>): DecisionRevision {
  return String(d[DECISION_REVISION_FIELD]);
}

export function hasRevision(d: unknown): boolean {
  if (!d || typeof d !== 'object') return false;
  const v = (d as Record<string, unknown>)[DECISION_REVISION_FIELD];
  return (typeof v === 'string' && v.length > 0) || (typeof v === 'number' && Number.isSafeInteger(v));
}

/** The stale-revision refusal: matched on the SQLSTATE AND the text, defined only here. */
export function isStaleRevisionRefusal(failure: { code: string | null; message: string } | null): boolean {
  return !!failure && failure.code === STALE_REVISION_CODE && failure.message === STALE_REVISION_MESSAGE;
}

type ContentFields = Pick<PmDecision, 'title' | 'context' | 'options' | 'recommended_key'>;

/** What the owner reads, without the revision: title, context, options, recommended key. */
export function contentTextSignature(d: ContentFields): string {
  return JSON.stringify([d.title, d.context, d.options, d.recommended_key]);
}

/**
 * What the owner reads, with the revision. A change here clears a pending pick.
 */
export function contentSignature(d: ContentFields & Pick<PmDecision, typeof DECISION_REVISION_FIELD>): string {
  return JSON.stringify([decisionRevision(d), contentTextSignature(d)]);
}
