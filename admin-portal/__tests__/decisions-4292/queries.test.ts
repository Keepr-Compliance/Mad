/**
 * BACKLOG-4292: the decisions wrappers in lib/pm-queries.ts call the right RPC with
 * the right parameter names (rpcs :195, :228, :295, :348; the revision parameter per
 * migration 20261222120000) on the signed-in client,
 * validate the reads, and pass a refusal through as the plain object it is.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fail, ok, resetRpc, rpcState, stubClient } from './rpcStub';
import { FX, id } from './fixtures';
import { fx, rev, withRevisions } from './revisionFixtures';

vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));

import {
  addDecisionComment,
  answerDecision,
  getDecisionDetail,
  listItemDecisions,
} from '@/lib/pm-queries';
import { EXPECTED_REVISION_PARAM } from '@/lib/pm-decision-revision';

beforeEach(() => resetRpc());

describe('decisions wrappers (BACKLOG-4292)', () => {
  it('getDecisionDetail -> pm_get_decision_detail(p_decision_id)', async () => {
    resetRpc({ pm_get_decision_detail: ok(withRevisions(FX.detail_d1)) });
    const d = await getDecisionDetail(id(1));
    expect(rpcState.calls).toEqual([{ fn: 'pm_get_decision_detail', params: { p_decision_id: id(1) } }]);
    expect(d.decision.decision_number).toBe(1);
  });

  it('listItemDecisions -> pm_list_item_decisions(p_item_id)', async () => {
    resetRpc({ pm_list_item_decisions: ok(FX.item_a) });
    const r = await listItemDecisions(id(2));
    expect(rpcState.calls).toEqual([{ fn: 'pm_list_item_decisions', params: { p_item_id: id(2) } }]);
    expect(r.decisions).toHaveLength(2);
  });

  it('answerDecision with an option key sends p_other_text null, even if text is passed, and the revision', async () => {
    resetRpc({ pm_answer_decision: ok(fx.answerRet) });
    await answerDecision(id(1), 'B', 'stale text', rev(1));
    expect(rpcState.calls).toEqual([
      {
        fn: 'pm_answer_decision',
        params: { p_decision_id: id(1), p_choice: 'B', p_other_text: null, [EXPECTED_REVISION_PARAM]: rev(1) },
      },
    ]);
  });

  it('getDecisionDetail refuses a decision without a content revision', async () => {
    resetRpc({ pm_get_decision_detail: ok(FX.detail_d1) });
    await expect(getDecisionDetail(id(1))).rejects.toThrow(/missing content_revision/);
  });

  it('answerDecision with other sends the text', async () => {
    resetRpc({ pm_answer_decision: ok(fx.answerChangeRet) });
    const r = await answerDecision(id(1), 'other', 'Free text answer.', rev(1));
    expect(rpcState.calls[0].params).toEqual({
      p_decision_id: id(1),
      p_choice: 'other',
      p_other_text: 'Free text answer.',
      [EXPECTED_REVISION_PARAM]: rev(1),
    });
    expect(r.changed).toBe(true);
  });

  it('addDecisionComment -> pm_add_decision_comment(p_decision_id, p_body), no label', async () => {
    resetRpc({ pm_add_decision_comment: ok(FX.comment_ret_owner) });
    const c = await addDecisionComment(id(1), 'Owner comment.');
    expect(rpcState.calls).toEqual([
      { fn: 'pm_add_decision_comment', params: { p_decision_id: id(1), p_body: 'Owner comment.' } },
    ]);
    expect(c.author_kind).toBe('owner');
  });

  it('a refusal is thrown as the plain object supabase-js returned', async () => {
    resetRpc({ pm_answer_decision: fail(FX.err_not_owner) });
    await expect(answerDecision(id(1), 'A', null, rev(1))).rejects.toEqual(FX.err_not_owner);
  });

  it('validators reject a detail without comments or a decision without options', async () => {
    resetRpc({ pm_get_decision_detail: ok({ ...withRevisions(FX.detail_d1), comments: undefined }) });
    await expect(getDecisionDetail(id(1))).rejects.toThrow(/comments, events or related/);
    resetRpc({ pm_answer_decision: ok({ ...fx.answerRet, options: undefined }) });
    await expect(answerDecision(id(1), 'A', null, rev(1))).rejects.toThrow(/missing required fields/);
    resetRpc({ pm_list_item_decisions: ok({ decisions: [] }) });
    await expect(listItemDecisions(id(2))).rejects.toThrow(/open is not a number/);
  });
});
