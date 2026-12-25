/**
 * BACKLOG-4276: the exact answer keys of every function migration 20261220200000 replaced, read from the NEWEST migration
 * that defines each one. The portal's parsers accept exact key sets, so a later migration that adds, removes or renames a
 * key must come with a portal that accepts it: it fails here first. When it does, teach the parser the new set, then
 * change the list below in the same pull request.
 * (__tests__/mcp/account/answer-keys-4271.test.ts ties three of these answers to the parsers themselves.)
 */

import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

const DIR = join(__dirname, '../../../supabase/migrations');
const FIRST = '20261220200000';

/** the newest CREATE OR REPLACE of public.<fn>, comments removed */
function newest(fn: string): { version: string; text: string } {
  let found: { version: string; text: string } | null = null;
  for (const f of readdirSync(DIR).filter((x) => /^\d{14}_.*\.sql$/.test(x)).sort()) {
    const sql = readFileSync(join(DIR, f), 'utf8').replace(/\r\n?/g, '\n');
    const at = sql.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
    if (at < 0) continue;
    const tag = /\bAS (\$\w*\$)/.exec(sql.slice(at));
    if (!tag) throw new Error(`${f}: ${fn} has no dollar-quoted body`);
    const open = at + tag.index + tag[0].length;
    const end = sql.indexOf(tag[1], open);
    if (end < 0) throw new Error(`${f}: ${fn} never closes`);
    found = { version: f.slice(0, 14), text: sql.slice(at, end).replace(/\/\*[\s\S]*?\*\//g, '').replace(/--[^\n]*/g, '') };
  }
  if (!found) throw new Error(`no migration defines ${fn}`);
  return found;
}

/** the keys of each jsonb_build_object whose first key is `first` (sorted); a string or a nested call hides nothing */
function keySets(text: string, first: string): string[][] {
  const out: string[][] = [];
  for (const m of text.matchAll(/jsonb_build_object\(/g)) {
    const args: string[] = [''];
    let depth = 0;
    let quoted = false;
    for (let i = m.index! + m[0].length; ; i++) {
      const ch = text[i];
      if (ch === undefined) throw new Error('an argument list never closes');
      if (ch === "'") quoted = !quoted;
      if (!quoted && (ch === '(' || ch === '[')) depth++;
      if (!quoted && (ch === ')' || ch === ']') && depth-- === 0) break;
      if (!quoted && ch === ',' && depth === 0) args.push('');
      else args[args.length - 1] += ch;
    }
    const keys = args.filter((_, i) => i % 2 === 0).map((k) => k.trim());
    if (keys[0] !== `'${first}'`) continue;
    for (const k of keys) if (!/^'[a-z_]+'$/.test(k)) throw new Error(`not a key literal: ${k}`);
    out.push(keys.map((k) => k.slice(1, -1)).sort());
  }
  return out;
}

/** [function, first key of the object, its keys] */
const ANSWERS: Array<[string, string, string[]]> = [
  ['mcp_team_access', 'ok', ['ok', 'team', 'personal']],
  ['mcp_authorize_view', 'ok', ['ok', 'request_id', 'client_name', 'provider', 'redirect_host', 'scope', 'team', 'message_scope', 'message_text_days',
    'message_email_days', 'notice_version', 'nonce', 'age_seconds', 'replaces_existing']],
  ['mcp_authorize_approve', 'ok', ['ok', 'redirect_uri', 'state']],
  ['mcp_exchange_code', 'ok', ['ok', 'token_type', 'expires_in', 'scope']],
  ['ai_app_notice_claim', 'id', ['id', 'user_id', 'provider', 'replaced', 'connected_at', 'attempts', 'can_change_todos', 'message_scope_max', 'message_text_days',
    'message_email_days', 'team', 'personal']],
  ['mcp_list_my_connection_access', 'ok', ['ok', 'connections']],
  ['mcp_list_my_connection_access', 'id', ['id', 'messages', 'message_scope_max', 'text_days', 'email_days', 'team', 'templates_reconnect', 'team_reconnect']],
];

describe('answer keys of the functions 20261220200000 replaced, at their newest definition', () => {
  it.each(ANSWERS)('%s, the object that starts with %s', (fn, first, keys) => {
    const { version, text } = newest(fn);
    expect(version >= FIRST).toBe(true);
    expect(keySets(text, first)).toEqual([[...keys].sort()]);
  });

  it.each(ANSWERS)('%s (%s): one key more or one renamed is seen', (fn, first, keys) => {
    const { text } = newest(fn);
    const last = keys.filter((k) => k !== first).pop()!;
    const want = [[...keys].sort()];
    const at = text.lastIndexOf(`'${last}',`);
    expect(at).toBeGreaterThan(0);
    const swap = (s: string) => text.slice(0, at) + s + text.slice(at + last.length + 3);
    expect(keySets(swap(`'extra', 1, '${last}',`), first)).not.toEqual(want);
    expect(keySets(swap(`'${last}_x',`), first)).not.toEqual(want);
  });

  it('the two that answer no JSON keep their result types', () => {
    expect(newest('_mcp_enter').text).toMatch(/\nRETURNS public\.mcp_gate /);
    expect(newest('_mcp_conn_team').text).toMatch(/\nRETURNS boolean /);
  });
});
