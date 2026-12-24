/**
 * BACKLOG-4276 PR-3 (T3): migration 20261220170000, approval page version 4 (the team wording) and the connect notice's
 * team flag. Text checks on the generated files (supabase/tests/backlog-4276/gen_t3.py writes them; `gen_t3.py check`
 * and `selftest` run in CI). The runtime controls are the rolled-back harness harness-4276t3-controls-1.sql (written,
 * not sent).
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
/** a Windows checkout has CRLF line ends; every rule below reads LF (SR 96220d83 M1) */
const normalise = (text: string): string => text.replace(/\r\n?/g, '\n');
const read = (p: string) => normalise(readFileSync(join(REPO, p), 'utf8'));
const V = '20261220170000';
const MIG = read(`supabase/migrations/${V}_backlog_4276_team_wording.sql`);
const RB = read(`supabase/tests/backlog-4276/rollback-${V}.sql`);
const OLD = read('supabase/migrations/20261220100000_backlog_4271_message_consent.sql');

/** the CREATE statement of public.<fn> in a migration text, through its closing $fn$; line */
function stmt(text: string, fn: string): string {
  const i = text.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
  if (i < 0) throw new Error(`${fn} not found`);
  const end = text.indexOf('\n$fn$;\n', i);
  return text.slice(i, end + 7);
}
/** lines of b not in a, and of a not in b */
function lineDiff(a: string, b: string): { added: string[]; removed: string[] } {
  const A = a.split('\n');
  const B = b.split('\n');
  return { added: B.filter((l) => !A.includes(l)), removed: A.filter((l) => !B.includes(l)) };
}

describe('BACKLOG-4276 T3 migration 20261220170000', () => {
  it('the generator is registered in CI and its apply file in the apply-wrapper cases', () => {
    const ci = read('.github/workflows/ci.yml');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t3.py" check');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t3.py" selftest');
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(`supabase/tests/backlog-4276/apply-${V}.sql`);
  });

  it('reads a CRLF copy of the migrations the same as the LF one (a Windows checkout)', () => {
    const crlf = (t: string) => t.replace(/\n/g, '\r\n');
    expect(crlf(OLD)).not.toEqual(OLD);
    for (const fn of ['mcp_exchange_code', 'ai_app_notice_claim']) {
      expect(stmt(normalise(crlf(OLD)), fn)).toEqual(stmt(OLD, fn));
      expect(stmt(normalise(crlf(MIG)), fn)).toEqual(stmt(MIG, fn));
    }
  });

  it('the apply file states the pre-apply check (apply condition A1): the PR-3 portal is live in production first', () => {
    const APPLY = read(`supabase/tests/backlog-4276/apply-${V}.sql`);
    const head = APPLY.slice(0, APPLY.indexOf(MIG));
    expect(head).toContain('-- PRE-APPLY CHECK (A1): APPLY ONLY AFTER the PR-3 portal (approval page v4, claim parser with team) is live in production.\n');
    expect(head).toContain("-- PRE-APPLY CHECK (A1) verified by reading that the production portal deployment's commit contains the PR-3 merge commit.\n");
    expect(read('supabase/tests/backlog-4276/README.md')).toContain('APPLY ONLY AFTER the PR-3 portal (approval page v4, claim parser with team) is live in production');
  });

  it('the bump: read FOR UPDATE, refuse unless 3, then the one write to 4; the pre-check also refuses unless 3', () => {
    const bump = MIG.slice(MIG.indexOf('DO $bump4276t3$'), MIG.indexOf('$bump4276t3$;'));
    const read4 = bump.indexOf('SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;');
    const guard = bump.indexOf('IF v IS DISTINCT FROM 3 THEN');
    const write = bump.indexOf('UPDATE public.mcp_settings s SET notice_version = 4, updated_at = now() WHERE s.id;');
    expect(read4).toBeGreaterThan(-1);
    expect(guard).toBeGreaterThan(read4);
    expect(write).toBeGreaterThan(guard);
    expect(bump.slice(guard, write)).toContain("RAISE EXCEPTION 'MIGRATION 20261220170000 REFUSED");
    expect(MIG.split('SET notice_version')).toHaveLength(2);
    expect(MIG).toMatch(/IF \(SELECT s\.notice_version FROM public\.mcp_settings s WHERE s\.id\) IS DISTINCT FROM 3 THEN +\/\*PRE:version\*\//);
    expect(MIG).toContain("('version is 4', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 4)");
    expect(MIG).toContain("('team min notice is 4', public._mcp_team_min_notice() = 4)");
    expect(MIG).toContain("t.tgname = 'mcp_settings_notice_change_expires_requests' AND NOT t.tgisinternal AND t.tgenabled = 'O'");
  });

  it('mcp_exchange_code: only the notice INSERT changes (it writes team); the same-redirect replace (owner card q24) is unchanged', () => {
    const d = lineDiff(stmt(OLD, 'mcp_exchange_code'), stmt(MIG, 'mcp_exchange_code'));
    expect(d.removed).toEqual([
      '  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, can_change_todos, message_scope_max, message_text_days, message_email_days)',
      '         c.message_scope_max, c.message_text_days_max, c.message_email_days_max                  /*NOTICE:ceiling*/',
    ]);
    expect(d.added).toEqual([
      '  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced, can_change_todos, message_scope_max, message_text_days, message_email_days, team)',
      '         c.message_scope_max, c.message_text_days_max, c.message_email_days_max,                 /*NOTICE:ceiling*/',
      "         c.scope = 'mcp:team'                                                                     /*NOTICE:team*/",
    ]);
    expect(stmt(MIG, 'mcp_exchange_code')).toContain(
      "  DELETE FROM public.mcp_connections c\n   WHERE c.user_id = v_user AND c.redirect_uri = v_redir AND c.id <> v_code.connection_id AND c.status = 'active';\n",
    );
  });

  it('ai_app_notice_claim: only team is added (returned and in each element)', () => {
    const d = lineDiff(stmt(OLD, 'ai_app_notice_claim'), stmt(MIG, 'ai_app_notice_claim'));
    expect(d.added).toEqual([
      '              n.message_scope_max, n.message_text_days, n.message_email_days, n.team)',
      "                                               'message_email_days', u.message_email_days,",
      "                                               'team', u.team) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/",
    ]);
    expect(d.removed).toHaveLength(2);
  });

  it('grants as before: exchange anon only (with its marker), claim service_role only; the column NOT NULL DEFAULT false', () => {
    expect(MIG).toContain('-- Intentionally callable by anon: OAuth token exchange for a registered client (portal secret checked inside)\nCREATE OR REPLACE FUNCTION public.mcp_exchange_code(');
    expect(MIG).toContain('GRANT EXECUTE ON FUNCTION public.mcp_exchange_code(text, bytea, text, text, text, text, bytea, bytea) TO anon;');
    expect(MIG).toContain('GRANT EXECUTE ON FUNCTION public.ai_app_notice_claim(integer) TO service_role;');
    expect(MIG.split('GRANT EXECUTE')).toHaveLength(3);
    expect(MIG).toContain('ALTER TABLE public.ai_app_connect_notices ADD COLUMN team boolean NOT NULL DEFAULT false;');
  });

  it('the rollback: refuses while a version-4 connection or a due team notice exists; both bodies back byte for byte; runs before T2s', () => {
    expect(RB).toContain('SELECT count(*) INTO n FROM public.mcp_connections c WHERE c.notice_version >= 4;');
    expect(RB).toContain("SELECT count(*) INTO n FROM public.ai_app_connect_notices x WHERE x.status = 'due' AND x.team;");
    expect(RB).toContain(stmt(OLD, 'mcp_exchange_code'));
    expect(RB).toContain(stmt(OLD, 'ai_app_notice_claim'));
    expect(RB).toContain('ALTER TABLE public.ai_app_connect_notices DROP COLUMN team;');
    expect(RB).toContain('UPDATE public.mcp_settings s SET notice_version = 3, updated_at = now() WHERE s.id AND s.notice_version = 4;');
    expect(RB).toContain('ORDER: run this BEFORE rollback-20261220160000.sql');
    // T2's rollback refuses while a later version is in the ledger, so the order is enforced, not only written
    expect(read('supabase/tests/backlog-4276/rollback-20261220160000.sql')).toContain("WHERE m.version > '20261220160000'");
    expect(RB.indexOf('$pre4276t3rb$;')).toBeLessThan(RB.indexOf('DROP COLUMN team'));
  });
});
