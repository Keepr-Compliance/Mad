/**
 * @jest-environment node
 *
 * BACKLOG-4276: the connect e-mail of a connection with personal access, team access, or both, from the claim answer to
 * the text sent.
 *
 * Claim elements TRANSCRIBED from the database contract (pm_comments 4c3f733b, sections 1 and 5) for migration
 * 20261220200000: the 11 keys of 20261220170000 plus `personal`. personal: personal true, team false; both: both true;
 * team only: personal false, team true, can_change_todos false. Not captured from a database.
 */

import { CONNECT_NOTICE_CONFIG, parseClaimAnswer } from '@/lib/aiApps/connectNotices';
import { formatConnectedAt } from '@/lib/email/templates/ai-app-connected';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import { claimRow, claimRow7 } from './fixtures';

const ORIGIN = 'https://portal.example.test';
const ROW11 = (over: Record<string, unknown> = {}) => ({
  ...claimRow7(),
  message_scope_max: 'deal',
  message_text_days: null,
  message_email_days: null,
  can_change_todos: false,
  team: false,
  ...over,
});
const ROW12 = (personal: unknown, team: unknown, over: Record<string, unknown> = {}) => ROW11({ team, personal, ...over });

function lines(row: Record<string, unknown>) {
  const parsed = parseClaimAnswer([row]);
  if (parsed === null) throw new Error('claim refused');
  const { text, html } = CONNECT_NOTICE_CONFIG.build(parsed[0], { origin: ORIGIN, late: false } as never) as { text: string; html: string };
  const when = formatConnectedAt(parsed[0].connected_at);
  return {
    text,
    html,
    personal: text.includes(`On ${when}, you allowed Claude (Anthropic) to read your Keepr data.`),
    todos: text.includes(PENDING_WORDING.connect_email_can_change_todos.text),
    teamAlone: text.includes("to read your brokerage's submitted deals in Keepr with team tools."),
    teamToo: text.includes('It can also read the deals submitted to your brokerage.'),
  };
}
const flags = (row: Record<string, unknown>) => {
  const { personal, todos, teamAlone, teamToo } = lines(row);
  return { personal, todos, teamAlone, teamToo };
};

describe('the connect e-mail by grant', () => {
  it.each([
    ['personal', ROW12(true, false), { personal: true, todos: false, teamAlone: false, teamToo: false }],
    ['personal, with todo changes', ROW12(true, false, { can_change_todos: true }), { personal: true, todos: true, teamAlone: false, teamToo: false }],
    ['both', ROW12(true, true), { personal: true, todos: false, teamAlone: false, teamToo: true }],
    ['both, with todo changes', ROW12(true, true, { can_change_todos: true }), { personal: true, todos: true, teamAlone: false, teamToo: true }],
    ['team only', ROW12(false, true), { personal: false, todos: false, teamAlone: true, teamToo: false }],
  ])('%s', (_l, row, want) => {
    expect(flags(row)).toEqual(want);
  });

  it('personal only and team only read exactly as the answer without the personal key does', () => {
    expect(lines(ROW12(true, false, { can_change_todos: true })).html).toBe(lines(ROW11({ can_change_todos: true })).html);
    expect(lines(ROW12(false, true)).html).toBe(lines(ROW11({ team: true })).html);
    expect(lines(ROW12(true, false)).text).toBe(lines({ ...claimRow() }).text);
  });
});

describe('the claim answer: every shape so far, nothing else', () => {
  it('accepts the 12-key element beside the older ones', () => {
    const all = [claimRow(), claimRow7(), ROW11(), ROW12(true, true), ROW12(true, false), ROW12(false, true)];
    expect(parseClaimAnswer(all)).toEqual(all);
  });

  it.each([
    ['personal not a boolean', ROW12('true', true)],
    ['personal null', ROW12(null, true)],
    ['neither personal nor team', ROW12(false, false)],
    ['personal without team', (({ team: _t, ...r }) => r)(ROW12(true, true))],
    ['an unknown key beside personal', ROW12(true, true, { x: 1 })],
  ])('refuses the whole answer: %s', (_l, row) => {
    expect(parseClaimAnswer([ROW11(), row])).toBeNull();
  });
});
