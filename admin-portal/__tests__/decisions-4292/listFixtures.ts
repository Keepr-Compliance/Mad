/**
 * List-page views of the captured answers in fixtures.ts (BACKLOG-4292 PR-3). No data
 * of its own except where marked DERIVED.
 *
 * Captured (fixture-pages-4292r-post.sql run, after migration 20261222120000):
 *  - list_default: pm_list_decisions(), 4 decisions (open 3, total 4), every row a
 *    pm_decision_json with content_rev.
 *  - item_a, waiting, create_ret_agent, detail_d1_loaded, detail_d1_after_edit_and_comment,
 *    answer_ret, err_stale_revision.
 * Not used: the older capture's list_filtered. It predates migration 20261222120000, so
 * its rows have no content_rev, caller_id or answered_content_rev and the list validator
 * refuses them. A filtered, a paged and an empty list are DERIVED below; one more
 * rolled-back capture would replace them (see the PR-3 report).
 */
import type { DecisionListResponse, DecisionWaitingCount, PmDecision } from '@/lib/pm-types';
import { FX } from './fixtures';

const listDefault = FX.list_default as unknown as DecisionListResponse;

/** list_default as captured: D-27 (internal user), D-25, D-24 (revision 2), D-26 (withdrawn). */
export const listCaptured: DecisionListResponse = listDefault;

/** The captured waiting count: open 3, agent_wrote_last 2. */
export const waitingCaptured = FX.waiting as unknown as DecisionWaitingCount;

/** D-24 as first loaded (revision 1) and after an agent edit (revision 2), both captured. */
export const d24Rev1 = (FX.detail_d1_loaded as unknown as { decision: PmDecision }).decision;
export const d24Rev2 = (FX.detail_d1_after_edit_and_comment as unknown as { decision: PmDecision }).decision;

/** DERIVED: list_default with D-24 replaced by its captured revision-1 row (same envelope). */
export function listWithD24(row: PmDecision): DecisionListResponse {
  return { ...listDefault, decisions: listDefault.decisions.map((d) => (d.id === row.id ? row : d)) };
}

/** DERIVED: list_default's rows in reverse order (what another sort returns). */
export const listReversed: DecisionListResponse = { ...listDefault, decisions: [...listDefault.decisions].reverse() };

/** DERIVED: one captured row (create_ret_agent: created by agent "fx lane") in a list envelope. */
export const listAgentOnly: DecisionListResponse = {
  total: 1,
  open: 1,
  decisions: [FX.create_ret_agent as unknown as PmDecision],
};

/** DERIVED: list_default's answered counterpart of D-24 (answer_ret) in place of its open row. */
export const listAnswered: DecisionListResponse = listWithD24(FX.answer_ret as unknown as PmDecision);

/** DERIVED: an empty result (envelope of R:187-188, no rows). */
export const listEmpty: DecisionListResponse = { total: 0, open: 3, decisions: [] };

/** DERIVED: page 2 of 120 (R:183 pages by limit/offset; total is the filtered count). */
export const listPage2: DecisionListResponse = { ...listDefault, total: 120 };

/** DERIVED: no open decisions. */
export const waitingNone: DecisionWaitingCount = { open: 0, agent_wrote_last: 0 };
