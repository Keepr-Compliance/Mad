/**
 * BACKLOG-4276 team connect: migration 20261220200000 (one connection, personal and team access). Text checks on the
 * generated files (supabase/tests/backlog-4276-tc/gen.py writes them; `check` and `selftest` run in CI). The runtime
 * controls are the rolled-back harness calls in that folder (written, not sent).
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
/** a Windows checkout has CRLF line ends; every rule below reads LF */
const read = (p: string) => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261220200000';
const KIT = 'supabase/tests/backlog-4276-tc';
const MIG = read(`supabase/migrations/${V}_backlog_4276_team_connect.sql`);
const RB = read(`${KIT}/rollback-${V}.sql`);
const M = {
  consent: read('supabase/migrations/20261220100000_backlog_4271_message_consent.sql'),
  t1: read('supabase/migrations/20261220150000_backlog_4276_team_settings.sql'),
  t2: read('supabase/migrations/20261220160000_backlog_4276_team_readers.sql'),
  t3: read('supabase/migrations/20261220170000_backlog_4276_team_wording.sql'),
};
/** each replaced function and the migration that last wrote it */
const REPLACED: Array<[string, string]> = [
  ['_mcp_enter', M.t2],
  ['_mcp_conn_team', M.t2],
  ['mcp_team_access', M.t2],
  ['mcp_authorize_view', M.t1],
  ['mcp_authorize_approve', M.t1],
  ['mcp_exchange_code', M.t3],
  ['ai_app_notice_claim', M.t3],
  ['mcp_list_my_connection_access', M.consent],
];

function stmt(text: string, fn: string): string {
  const i = text.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
  if (i < 0) throw new Error(`${fn} not found`);
  return text.slice(i, text.indexOf('\n$fn$;\n', i) + 7);
}
/** the keys the last jsonb_build_object of a claim or access answer names */
const code = (t: string) => t.replace(/--[^\n]*/g, '').replace(/\/\*.*?\*\//g, '');

describe('BACKLOG-4276 migration 20261220200000', () => {
  it('the kit is registered in CI, with its negative control', () => {
    const ci = read('.github/workflows/ci.yml');
    expect(ci).toContain('gate "$T/backlog-4276-tc/gen.py" check');
    expect(ci).toContain('gate "$T/backlog-4276-tc/gen.py" selftest');
    expect(ci).toContain('negative "$T/backlog-4276-tc/gen.py" selftest --control-green-ok');
  });

  it.each(REPLACED)('%s: same signature line and header as its last writer; the rollback restores it byte for byte', (fn, source) => {
    const before = stmt(source, fn);
    const after = stmt(MIG, fn);
    expect(after).not.toEqual(before);
    expect(after.slice(0, after.indexOf('$fn$'))).toEqual(before.slice(0, before.indexOf('$fn$')));
    expect(RB).toContain(before);
  });

  it('the exchange changes the notice INSERT only', () => {
    const before = stmt(M.t3, 'mcp_exchange_code').split('\n');
    const after = stmt(MIG, 'mcp_exchange_code').split('\n');
    const removed = before.filter((l) => !after.includes(l));
    const added = after.filter((l) => !before.includes(l));
    expect(removed).toHaveLength(2);
    expect(added).toHaveLength(3);
    expect(removed.concat(added).every((l) => /ai_app_connect_notices|NOTICE:/.test(l))).toBe(true);
  });

  it('_mcp_enter changes one condition and its comment', () => {
    const before = stmt(M.t2, '_mcp_enter').split('\n');
    const after = stmt(MIG, '_mcp_enter').split('\n');
    expect(after).toHaveLength(before.length);
    expect(after.filter((l, i) => l !== before[i]).map((l) => code(l).trim()).filter(Boolean)).toEqual(['THEN c.team_access']);
  });

  it('new answer keys: view team, access personal, claim personal, list team', () => {
    expect(code(stmt(MIG, 'mcp_authorize_view'))).toContain("'team', v_req.access_shown IN ('both', 'team')");
    expect(code(stmt(MIG, 'mcp_team_access'))).toMatch(/'ok', true, 'team', [^\n]+\n\s+'personal', /);
    expect(code(stmt(MIG, 'ai_app_notice_claim'))).toContain("'team', u.team, 'personal', u.personal");
    const list = code(stmt(MIG, 'mcp_list_my_connection_access'));
    expect(list).toContain("'team', public._mcp_conn_team(c.id) IS TRUE");
    expect(list).toContain("'templates_reconnect', c.id = ANY (v_templates), 'team_reconnect', c.id = ANY (v_team)");
  });

  it('the reconnect keys: the caller\'s own active connections, the approval helper reused, an error is false', () => {
    const list = code(stmt(MIG, 'mcp_list_my_connection_access'));
    expect(list.match(/WHERE c\.user_id = v_uid AND c\.status = 'active'/g)).toHaveLength(3);
    expect(list.match(/EXCEPTION WHEN OTHERS THEN\n\s+v_\w+ := '\{\}';/g)).toHaveLength(2);
    expect(list).toContain("public._mcp_connect_offer('mcp:read') ->> 'access') IN ('both', 'team')");
    expect(list).not.toMatch(/_mcp_team_org|_mcp_team_connect_ok/);
  });

  it('the approval page version is not changed and no ledger maximum is required', () => {
    expect(code(MIG)).not.toMatch(/SET notice_version/);
    expect(code(MIG)).not.toMatch(/m\.version\s*[<>]/);
  });

  it('the rollback refuses while a connection has team access, before it changes anything', () => {
    const pre = RB.slice(0, RB.indexOf('$pre4276tcrb$;'));
    expect(pre).toContain('FROM public.mcp_connections c WHERE c.team_access;');
    expect(code(pre)).not.toMatch(/\b(UPDATE|DELETE FROM|DROP|ALTER TABLE)\b/);
  });

  it('the README names the rollbacks that refuse while it is applied and the post-checks owed on later branches', () => {
    const doc = read(`${KIT}/README.md`);
    for (const s of ['rollback-20261220160000.sql', '-170000', '-180000', '-190000', 'postcheck-final-4275f1.sql', '-4297p1.sql', 'expected.json']) expect(doc).toContain(s);
  });
});
