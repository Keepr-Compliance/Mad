/**
 * Typed views of the captured answers in fixtures.ts (no data of its own). The names say
 * which capture key each one is. Composites are marked DERIVED where they are built.
 */
import type {
  DecisionAnswerResult,
  DecisionCommentResult,
  DecisionDetailResponse,
  ItemDecisionsResponse,
  PmDecision,
} from '@/lib/pm-types';
import { FX } from './fixtures';

export const fx = {
  /** detail_d1_loaded: open, revision 1, options A, B, C, one agent comment. */
  detailLoaded: FX.detail_d1_loaded as unknown as DecisionDetailResponse,
  /** detail_d1_after_edit_and_comment: the same decision after an agent edit (revision 2). */
  detailEdited: FX.detail_d1_after_edit_and_comment as unknown as DecisionDetailResponse,
  /** detail_d1: the same decision at the end of the run (owner comment, answered, changed, reopened). */
  detailHistory: FX.detail_d1 as unknown as DecisionDetailResponse,
  /** detail_d2: a decision with a comment by a signed-in non-owner (caller_id set). */
  detailInternalComment: FX.detail_d2 as unknown as DecisionDetailResponse,
  /** detail_d3: a decision created by a signed-in non-owner (caller_id set). */
  detailInternalCreated: FX.detail_d3 as unknown as DecisionDetailResponse,
  createAgent: FX.create_ret_agent as unknown as PmDecision,
  createInternal: FX.create_ret_internal as unknown as PmDecision,
  answerRet: FX.answer_ret as unknown as DecisionAnswerResult,
  answerChangeRet: FX.answer_change_ret as unknown as DecisionAnswerResult,
  reopenRet: FX.reopen_ret as unknown as PmDecision,
  withdrawRet: FX.withdraw_ret_owner as unknown as PmDecision,
  commentAgent: FX.comment_ret_agent as unknown as DecisionCommentResult,
  commentOwner: FX.comment_ret_owner as unknown as DecisionCommentResult,
  commentInternal: FX.comment_ret_internal as unknown as DecisionCommentResult,
  itemA: FX.item_a as unknown as ItemDecisionsResponse,
  itemEmpty: FX.item_empty as unknown as ItemDecisionsResponse,
};

/** The revision as the page holds it: an opaque string. */
export const revOf = (d: { content_rev: number | string }): string => String(d.content_rev);

/**
 * DERIVED: an answered decision's detail, composed from captured pieces: the decision of
 * answer_ret, and detail_d1's comments and events up to and including its 'answered'
 * event (seq 151), so the thread ends in the answer. No capture holds an answered detail.
 */
const history = FX.detail_d1 as unknown as DecisionDetailResponse;
const answeredAt = history.events.find((e) => e.event_type === 'answered')?.seq ?? 0;
export const detailAnswered: DecisionDetailResponse = {
  ...history,
  decision: FX.answer_ret as unknown as DecisionAnswerResult,
  comments: history.comments.filter((c) => c.seq <= answeredAt),
  events: history.events.filter((e) => e.seq <= answeredAt),
};
