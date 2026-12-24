/**
 * @jest-environment node
 *
 * BACKLOG-4271: migration 20261220100000 adds three keys to three answers the portal reads with exact key sets:
 *   mcp_authorize_view            (CONSENT:view)      message_scope, message_text_days, message_email_days
 *   ai_app_notice_claim           (KEYS:claim)        message_scope_max, message_text_days, message_email_days
 *   mcp_list_my_connection_access (ACCESSLIST:ceiling) message_scope_max, text_days, email_days (per row)
 * Each parser accepts the answer before that migration and the answer after it, and nothing else.
 *
 * Keys: parsed from the newest migration that defines each function. Values: inside that migration's column checks
 * (message_scope_shown 'deal'|'all'; message_scope_max 'deal'|'people'|'all' (20261203110000 for mcp_connections);
 * every *_days column 1..366; 'all' carries both windows, any other level neither). No answer from a database that
 * has the migration has been captured yet; the older shapes are the ones the existing fixtures transcribe
 * (__tests__/ai-app-notices-4263/fixtures.ts, __tests__/mcp/account/rpc-parity.test.ts).
 */

import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';

const mockRpc = jest.fn();
jest.mock('@/lib/supabase/server', () => ({
  createClient: async () => ({ rpc: (...a: unknown[]) => mockRpc(...a) }),
}));

import { checkConnectionAccess, viewRequest } from '@/lib/mcp/account/rpc';
import { parseClaimAnswer } from '@/lib/aiApps/connectNotices';
import { claimRow, claimRow7 } from '../../ai-app-notices-4263/fixtures';
import { CONNECTION_ID } from './fixtures';

const MIGRATIONS_DIR = path.resolve(__dirname, '../../../../supabase/migrations');

function newestDefinition(fn: string): { file: string; body: string } {
  const files = readdirSync(MIGRATIONS_DIR).filter((f) => f.endsWith('.sql')).sort();
  let found: { file: string; body: string } | null = null;
  for (const file of files) {
    const text = readFileSync(path.join(MIGRATIONS_DIR, file), 'utf8');
    const at = text.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
    if (at < 0) continue;
    const end = text.indexOf('$fn$;', at);
    if (end < 0) throw new Error(`${file}: ${fn} has no closing $fn$;`);
    found = { file, body: text.slice(at, end) };
  }
  if (!found) throw new Error(`no migration defines ${fn}`);
  return found;
}

/** The keys of the first jsonb_build_object in body whose call matches re (its opening parenthesis included). */
function objectKeys(body: string, re: RegExp): string[] {
  const start = body.search(re);
  if (start < 0) throw new Error(`no jsonb_build_object matching ${re}`);
  const open = body.indexOf('(', start);
  let depth = 0;
  let close = -1;
  for (let i = open; i < body.length; i++) {
    if (body[i] === '(') depth++;
    else if (body[i] === ')' && --depth === 0) {
      close = i;
      break;
    }
  }
  if (close < 0) throw new Error('unbalanced jsonb_build_object');
  const inner = body
    .slice(open + 1, close)
    .replace(/\/\*.*?\*\//g, '')
    .replace(/--[^\n]*/g, '');
  const args: string[] = [];
  let cur = '';
  depth = 0;
  for (const ch of inner) {
    if (ch === '(') depth++;
    if (ch === ')') depth--;
    if (ch === ',' && depth === 0) {
      args.push(cur.trim());
      cur = '';
    } else cur += ch;
  }
  args.push(cur.trim());
  const keys = args.filter((_, i) => i % 2 === 0);
  for (const k of keys) if (!/^'[a-z_]+'$/.test(k)) throw new Error(`not a key literal: ${k}`);
  return keys.map((k) => k.slice(1, -1));
}

/**
 * BACKLOG-4276: migration 20261220200000 adds keys to the three answers (view: team; claim: personal; access
 * list: team, templates_reconnect, team_reconnect). Each "positive" test below expects the key set of the newest definition present, before or from that
 * version on, so it holds with and without that migration in the tree.
 */
const COMBINED = '20261220200000';
const sortObj = (o: Record<string, unknown>) => Object.keys(o).sort();

// ---------------------------------------------------------------------------
// mcp_authorize_view
// ---------------------------------------------------------------------------

const REQ = 'A'.repeat(22);
const VIEW_OLD9 = {
  ok: true,
  request_id: REQ,
  client_name: 'Claude',
  provider: 'anthropic',
  redirect_host: 'claude.ai',
  scope: 'mcp:read',
  notice_version: 1,
  nonce: 'N'.repeat(43),
  replaces_existing: false,
};
const VIEW_OLD10 = { ...VIEW_OLD9, age_seconds: 40 };
const CONSENT_ALL = { message_scope: 'all', message_text_days: 90, message_email_days: 30 };
const CONSENT_DEAL = { message_scope: 'deal', message_text_days: null, message_email_days: null };
const VIEW_NEW13 = { ...VIEW_OLD10, ...CONSENT_ALL };

async function view(answer: unknown): Promise<string> {
  mockRpc.mockReset();
  mockRpc.mockResolvedValue({ data: answer, error: null });
  return (await viewRequest(REQ, '\\x00')).kind;
}

describe('mcp_authorize_view answer keys (BACKLOG-4271)', () => {
  const { file, body } = newestDefinition('mcp_authorize_view');
  const keys = objectKeys(body, /jsonb_build_object\(\s*'ok',\s*true/);

  it('positive: the newest definition is 20261220100000 or later and its keys are the new 13, plus team from 20261220200000 on', () => {
    expect(file >= '20261220100000').toBe(true);
    expect([...keys].sort()).toEqual(sortObj(file >= COMBINED ? { ...VIEW_NEW13, team: false } : VIEW_NEW13));
  });

  it.each([
    ['old: 9 keys', VIEW_OLD9],
    ['old: 9 keys plus age', VIEW_OLD10],
    ['new: plus age plus the three keys (all)', VIEW_NEW13],
    ['new: plus age plus the three keys (deal, no windows)', { ...VIEW_OLD10, ...CONSENT_DEAL }],
    ['new: level not stamped (null)', { ...VIEW_OLD10, message_scope: null, message_text_days: null, message_email_days: null }],
    ['new: without age plus the three keys', { ...VIEW_OLD9, ...CONSENT_ALL }],
  ])('accepted: %s', async (_n, answer) => {
    expect(await view(answer)).toBe('ok');
  });

  it.each([
    ['old plus an unknown key', { ...VIEW_OLD10, extra: 1 }],
    ['new plus an unknown key', { ...VIEW_NEW13, extra: 1 }],
    ['only two of the three new keys', { ...VIEW_OLD10, message_scope: 'all', message_text_days: 90 }],
    ['level people (not a stamped level)', { ...VIEW_NEW13, message_scope: 'people' }],
    ['level not a string', { ...VIEW_NEW13, message_scope: 1 }],
    ['text window 0', { ...VIEW_NEW13, message_text_days: 0 }],
    ['email window 367', { ...VIEW_NEW13, message_email_days: 367 }],
    ['text window a string', { ...VIEW_NEW13, message_text_days: '90' }],
    ['email window a fraction', { ...VIEW_NEW13, message_email_days: 1.5 }],
  ])('refused (transport): %s', async (_n, answer) => {
    expect(await view(answer)).toBe('transport');
  });
});

// ---------------------------------------------------------------------------
// ai_app_notice_claim
// ---------------------------------------------------------------------------

const CLAIM_NEW = { ...claimRow7(), message_scope_max: 'all', message_text_days: 90, message_email_days: 30 };
/** BACKLOG-4276 PR-3 (migration 20261220170000, KEYS:claim): one more key, team (the connection was granted 'mcp:team'). */
const CLAIM_TEAM = { ...CLAIM_NEW, team: true };

describe('ai_app_notice_claim answer keys (BACKLOG-4271)', () => {
  const { file, body } = newestDefinition('ai_app_notice_claim');
  const keys = objectKeys(body, /jsonb_build_object\(\s*'id'/);

  it('positive: the newest definition is 20261220170000 (BACKLOG-4276 PR-3) and its element keys are the 10 plus team, plus personal from 20261220200000 on', () => {
    expect(file >= '20261220170000').toBe(true);
    expect([...keys].sort()).toEqual(sortObj(file >= COMBINED ? { ...CLAIM_TEAM, personal: false } : CLAIM_TEAM));
  });

  it.each([
    ['old: 6 keys', [claimRow()]],
    ['old: 7 keys', [claimRow7()]],
    ['new: 10 keys (all)', [CLAIM_NEW]],
    ['new: 10 keys (people, no windows)', [{ ...CLAIM_NEW, message_scope_max: 'people', message_text_days: null, message_email_days: null }]],
    ['new: 10 keys (deal, no windows)', [{ ...CLAIM_NEW, message_scope_max: 'deal', message_text_days: null, message_email_days: null }]],
    ['old and new in one answer', [claimRow7(), CLAIM_NEW]],
    ['with team (true)', [CLAIM_TEAM]],
    ['with team (false)', [{ ...CLAIM_TEAM, team: false }]],
    ['empty', []],
  ])('accepted: %s', (_n, answer) => {
    expect(parseClaimAnswer(answer)).toEqual(answer);
  });

  it.each([
    ['old plus an unknown key', [{ ...claimRow7(), extra: 1 }]],
    ['new plus an unknown key', [{ ...CLAIM_NEW, extra: 1 }]],
    ['the three new keys without can_change_todos', [(({ can_change_todos: _c, ...r }) => r)(CLAIM_NEW)]],
    ['only two of the three new keys', [(({ message_email_days: _e, ...r }) => r)(CLAIM_NEW)]],
    ['level null', [{ ...CLAIM_NEW, message_scope_max: null }]],
    ['level unknown', [{ ...CLAIM_NEW, message_scope_max: 'everything' }]],
    ['text window 0', [{ ...CLAIM_NEW, message_text_days: 0 }]],
    ['email window 367', [{ ...CLAIM_NEW, message_email_days: 367 }]],
    ['text window a string', [{ ...CLAIM_NEW, message_text_days: '90' }]],
    ['team not a boolean', [{ ...CLAIM_TEAM, team: 'true' }]],
    ['team null', [{ ...CLAIM_TEAM, team: null }]],
    ['team plus an unknown key', [{ ...CLAIM_TEAM, extra: 1 }]],
    ['team without the three consent keys', [{ ...claimRow7(), team: true }]],
  ])('refused (null): %s', (_n, answer) => {
    expect(parseClaimAnswer(answer)).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// mcp_list_my_connection_access
// ---------------------------------------------------------------------------

const ROW_OLD = { id: CONNECTION_ID, messages: true };
const ROW_NEW = { ...ROW_OLD, message_scope_max: 'all', text_days: 90, email_days: 30 };
const access = (rows: unknown[]) => checkConnectionAccess({ ok: true, connections: rows });

describe('mcp_list_my_connection_access row keys (BACKLOG-4271)', () => {
  const { file, body } = newestDefinition('mcp_list_my_connection_access');
  const keys = objectKeys(body, /jsonb_build_object\(\s*'id'/);

  it('positive: the newest definition is 20261220100000 or later and its row keys are the new 5, plus team and the two reconnect keys from 20261220200000 on', () => {
    expect(file >= '20261220100000').toBe(true);
    expect([...keys].sort()).toEqual(sortObj(file >= COMBINED ? { ...ROW_NEW, team: false, templates_reconnect: false, team_reconnect: false } : ROW_NEW));
  });

  it.each([
    ['old: id and messages', [ROW_OLD]],
    ['new: plus the three keys (all)', [ROW_NEW]],
    ['new: people, no windows', [{ ...ROW_NEW, message_scope_max: 'people', text_days: null, email_days: null }]],
    ['new: deal, no windows', [{ ...ROW_NEW, message_scope_max: 'deal', text_days: null, email_days: null }]],
  ])('accepted: %s', (_n, rows) => {
    const res = access(rows);
    expect(res.kind).toBe('ok');
    if (res.kind === 'ok') expect(res.messages.get(CONNECTION_ID)).toBe(true);
  });

  it.each([
    ['old plus an unknown key', [{ ...ROW_OLD, extra: 1 }]],
    ['new plus an unknown key', [{ ...ROW_NEW, extra: 1 }]],
    ['only two of the three new keys', [(({ email_days: _e, ...r }) => r)(ROW_NEW)]],
    ['level null', [{ ...ROW_NEW, message_scope_max: null }]],
    ['level unknown', [{ ...ROW_NEW, message_scope_max: 'everything' }]],
    ['text window 0', [{ ...ROW_NEW, text_days: 0 }]],
    ['email window 367', [{ ...ROW_NEW, email_days: 367 }]],
    ['text window a string', [{ ...ROW_NEW, text_days: '90' }]],
  ])('refused (transport): %s', (_n, rows) => {
    expect(access(rows)).toEqual({ kind: 'unknown', reason: 'transport' });
  });
});
