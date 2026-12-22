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
import { FX, id } from './fixtures';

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

/** DERIVED: an empty result (envelope of R:187-188, no rows). */
export const listEmpty: DecisionListResponse = { total: 0, open: 3, decisions: [] };

/**
 * DERIVED: `n` rows, each a copy of one of list_default's four captured rows (in turn) with a
 * distinct generated id and decision_number (D-100 upward). Only those two fields differ
 * from a captured row.
 */
export function manyRows(n: number): PmDecision[] {
  return Array.from({ length: n }, (_, i) => {
    const src = listDefault.decisions[i % listDefault.decisions.length];
    return { ...src, id: id(1000 + i), decision_number: 100 + i };
  });
}

/**
 * DERIVED: the envelope pm_list_decisions builds for `all` (R:183-188): `total` is the filtered
 * count, `decisions` the slice offset+1..offset+limit, `open` the open count.
 */
export function pageOf(all: PmDecision[], limit: number, offset: number): DecisionListResponse {
  return {
    total: all.length,
    open: all.filter((d) => d.status === 'open').length,
    decisions: all.slice(offset, offset + limit),
  };
}

/** DERIVED: 120 decisions; page 1 holds 50 rows, page 2 the next 50, page 3 the last 20. */
export const rows120 = manyRows(120);

/** DERIVED: the unfiltered item-options call (limit 500) when 600 decisions exist: 500 rows, total 600. */
export const itemOptionsCapped: DecisionListResponse = pageOf(manyRows(600), 500, 0);

/** DERIVED: the same call when everything fits (4 rows, total 4): list_default as captured. */
export const itemOptionsFits: DecisionListResponse = listDefault;

const capturedRow = (n: number): PmDecision => {
  const r = listDefault.decisions.find((d) => d.decision_number === n);
  if (!r) throw new Error(`D-${n} is not in list_default`);
  return r;
};

/**
 * DERIVED (no captured list row has this last activity): an OPEN decision whose last activity
 * is an agent EDIT. Base: detail_d1_after_edit_and_comment (D-24, created by agent "fx lane",
 * last_activity_by agent, two agent comments). Derived field: last_activity_kind 'edited'
 * (it was 'comment'). Everything else, including the agent comments that a wrong
 * implementation would name, is as captured.
 */
export const agentEditedOpen: PmDecision = { ...d24Rev2, last_activity_kind: 'edited' };

/** DERIVED: the same row with last_activity_kind 'reopened' (an agent reopened it). */
export const agentReopenedOpen: PmDecision = { ...d24Rev2, last_activity_kind: 'reopened' };

/**
 * DERIVED: the commit-order race the SR described. D-24 from list_default (newest comment by the
 * owner, caller_id id(5)) with last_activity_kind 'comment' and last_activity_by 'agent': the
 * column says an agent wrote last while the newest comment shown is the owner's.
 * Derived fields: last_activity_kind ('reopened' -> 'comment'), last_activity_by ('owner' -> 'agent').
 */
export const raceOwnerCommentAgentLast: PmDecision = {
  ...capturedRow(24),
  last_activity_kind: 'comment',
  last_activity_by: 'agent',
};

/**
 * DERIVED: the owner wrote the last comment. D-24 from list_default with last_activity_kind
 * 'comment' (it was 'reopened'); last_activity_by is already 'owner' and the newest comment is the
 * owner's, caller_id id(5), as captured.
 */
export const ownerCommentedLast: PmDecision = { ...capturedRow(24), last_activity_kind: 'comment' };

/**
 * DERIVED: a decision the owner created himself, still open and untouched. D-26 from list_default
 * (created_by_kind owner, created_by_id and caller_id id(5)) with status 'open' and last_activity_kind
 * 'created' (it was 'withdrawn'); last_activity_by is 'owner' as captured.
 */
export const ownerCreatedOpen: PmDecision = {
  ...capturedRow(26),
  status: 'open',
  last_activity_kind: 'created',
};

/** Ids as captured: the owner (comment caller_id, D-26 creator) and the internal user (D-25 comment, D-27 creator). */
export const OWNER_ID = id(5);
export const INTERNAL_ID = id(7);

/** DERIVED: a list holding exactly the given rows. */
export const listOf = (...rows: PmDecision[]): DecisionListResponse => ({
  total: rows.length,
  open: rows.filter((d) => d.status === 'open').length,
  decisions: rows,
});

/** DERIVED: no open decisions. */
export const waitingNone: DecisionWaitingCount = { open: 0, agent_wrote_last: 0 };
