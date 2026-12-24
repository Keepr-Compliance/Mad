/**
 * BACKLOG-4295 PR-2 fixtures: TRANSCRIBED, not invented. The web_* functions (migration 20261231100000) return the
 * readers' frames unchanged as {ok: true, result} (deal: {deal, checklists}), and refusals as {ok: false, error}
 * (_mcp_refuse, 20261112170000:198-201). The frames below are the readers' real answers captured for the AI path:
 *
 * - list deals, one deal, its checklists: ../mcp/fixtures/data-tools-4244.json (FX_list_a, FX_list_e_page1 with a
 *   real page.next_cursor, FX_get_d1, FX_cl_d1; the same capture, so deal <id:1> matches across the three).
 * - messages of a deal and one message: ../mcp/fixtures/message-tools-4271-20261203110000.json (list_dD: seven rows,
 *   one needs_review, one hidden_from_export; get_mOK, get_m2 on two deals, get_m22 with deals_more 1).
 * - a messages page with a real next_cursor: ../mcp/fixtures/message-tools-4263.json list_dcap_p1; messages_hidden
 *   true with no rows: the same file, list_db_hidden.
 *
 * Value flips on a captured frame (no field added): checklists.more true (no capture has it), and parts 3 / part 2
 * on get_mOK (the v3 capture has no long body). Each flip is named where it is made.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';

const fid = (n: number) => ['00000000', '0000', '4295', '8000', String(n).padStart(12, '0')].join('-');

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- transcribed JSON frames, read as captured
function load(file: string): Record<string, any> {
  const text = readFileSync(path.join(__dirname, '../mcp/fixtures', file), 'utf8').replace(/<id:(\d+)>/g, (_m, n) =>
    fid(Number(n))
  );
  return JSON.parse(text);
}

export const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

const DATA = load('data-tools-4244.json');
const MSG = load('message-tools-4271-20261203110000.json').answers;
const MSG_4263 = load('message-tools-4263.json').answers;

/** web_list_deals answers */
export const LIST_A = clone(DATA.FX_list_a);
export const LIST_PAGE1 = clone(DATA.FX_list_e_page1);

/** web_get_deal answer: {ok, result: {deal: <get_deal frame>, checklists: <get_deal_checklists frame>}} */
export const DEAL_ID = fid(1);
export const DEAL_ANSWER = { ok: true, result: { deal: clone(DATA.FX_get_d1.result), checklists: clone(DATA.FX_cl_d1.result) } };

/** web_list_deal_messages answers; the 4271 deal is <id:27> */
export const MSG_DEAL_ID = fid(27);
export const MESSAGES = clone(MSG.list_dD);
export const MESSAGES_PAGE1 = clone(MSG_4263.list_dcap_p1);
/** A deal saved from another computer than the Keepr Cloud one: messages_hidden true, no rows (captured). */
export const MESSAGES_HIDDEN = clone(MSG_4263.list_db_hidden);

/** web_get_message answers */
export const MESSAGE_OK = clone(MSG.get_mOK);
export const MESSAGE_TWO_DEALS = clone(MSG.get_m2);
export const MESSAGE_22_DEALS = clone(MSG.get_m22);
export const MESSAGE_NO_BODY = clone(MSG.get_mNoBody);

export const refusal = (code: string) => ({ ok: false, error: code });

export { fid };
