/**
 * DERIVED from migration 20261222120000, replace after capture.
 *
 * The captured answers (fixtures.ts) predate the content revision. Until the page
 * fixtures are captured again with that migration applied, this file adds a
 * revision to every captured decision and holds the stale-revision refusal. Every
 * revision value and the refusal's code here are DERIVED; the field name, the
 * parameter name and the refusal text come from lib/pm-decision-revision.ts.
 * Keep all of it in this one file so the re-capture replaces exactly this file.
 */

import {
  DECISION_REVISION_FIELD,
  STALE_REVISION_MESSAGE,
  type DecisionRevision,
} from '@/lib/pm-decision-revision';
import type {
  DecisionAnswerResult,
  DecisionCommentResult,
  DecisionDetailResponse,
  ItemDecisionsResponse,
  PmDecision,
} from '@/lib/pm-types';
import { FX, type RpcError } from './fixtures';

/** DERIVED: the revision a decision carries in these fixtures. */
export const rev = (decisionNumber: number, version = 1): DecisionRevision => `rev-${decisionNumber}-${version}`;

function isDecision(v: Record<string, unknown>): boolean {
  return 'decision_number' in v && 'options' in v && 'item' in v;
}

/** Copies a captured answer, adding the DERIVED revision to every decision object in it. */
export function withRevisions<T>(value: T, version = 1): T {
  if (Array.isArray(value)) return value.map((v) => withRevisions(v, version)) as unknown as T;
  if (value && typeof value === 'object') {
    const src = value as Record<string, unknown>;
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(src)) out[k] = withRevisions(v, version);
    if (isDecision(src)) out[DECISION_REVISION_FIELD] = rev(src.decision_number as number, version);
    return out as T;
  }
  return value;
}

/** DERIVED: the stale-revision refusal; code assumed P0001 like the other answer refusals. */
export const staleRevisionError: RpcError = {
  code: 'P0001',
  message: STALE_REVISION_MESSAGE,
  details: null,
  hint: null,
};

export const fx = {
  createRet: withRevisions(FX.create_ret) as unknown as PmDecision,
  answerRet: withRevisions(FX.answer_ret) as unknown as DecisionAnswerResult,
  answerChangeRet: withRevisions(FX.answer_change_ret) as unknown as DecisionAnswerResult,
  commentOwner: FX.comment_ret_owner as unknown as DecisionCommentResult,
  commentNonOwner: FX.comment_ret_non_owner as unknown as DecisionCommentResult,
  detailAnswered: withRevisions(FX.detail_d1) as unknown as DecisionDetailResponse,
  detailWithdrawn: withRevisions(FX.detail_d2) as unknown as DecisionDetailResponse,
  detailOpen: withRevisions(FX.detail_d3) as unknown as DecisionDetailResponse,
  itemA: withRevisions(FX.item_a) as unknown as ItemDecisionsResponse,
  itemEmpty: FX.item_empty as unknown as ItemDecisionsResponse,
};

/** DERIVED: decision 3 after an agent edited its context (new revision, new text). */
export function detailOpenEdited(): DecisionDetailResponse {
  const d = withRevisions(FX.detail_d3, 2) as unknown as DecisionDetailResponse;
  return { ...d, decision: { ...d.decision, context: 'ctx, edited by an agent after the page loaded' } };
}

/**
 * DERIVED: an item with one OPEN decision, as pm_list_item_decisions returns it.
 * The captured item_empty envelope (R:237-240) with the captured open decision
 * detail_d3.decision in it and open = 1 (R:240 counts status 'open').
 */
export const derivedItemWithOpen: ItemDecisionsResponse = {
  open: 1,
  decisions: [fx.detailOpen.decision, ...fx.itemA.decisions],
};
