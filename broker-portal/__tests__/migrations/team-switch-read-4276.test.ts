/**
 * BACKLOG-4276 PR-4 (T4): migration 20261220180000, get_org_ai_team_tools (the brokerage switch, read side). Text checks
 * on the generated files (supabase/tests/backlog-4276/gen_t4.py writes them; `gen_t4.py check` and `selftest` run in CI).
 * The runtime controls are the rolled-back harness harness-4276t4-controls-1.sql (written, not sent).
 *
 * 247 terms (pm_comments ec8af5dc): EXECUTE revoked from PUBLIC and anon, granted to authenticated only; SECURITY
 * DEFINER with an empty search_path; a NULL auth.uid() refused; the caller must be an active admin of the organization
 * asked for, by the setter's own check.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const normalise = (text: string): string => text.replace(/\r\n?/g, '\n');
const read = (p: string) => normalise(readFileSync(join(REPO, p), 'utf8'));
const V = '20261220180000';
const MIG = read(`supabase/migrations/${V}_backlog_4276_team_switch_read.sql`);
const RB = read(`supabase/tests/backlog-4276/rollback-${V}.sql`);
const T1 = read('supabase/migrations/20261220150000_backlog_4276_team_settings.sql');

/** the CREATE statement of public.<fn>, through its closing $fn$; line, plus the REVOKE / GRANT lines right after it */
function stmt(text: string, fn: string): string {
  const i = text.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
  if (i < 0) throw new Error(`${fn} not found`);
  const end = text.indexOf('\n$fn$;\n', i) + 7;
  let out = text.slice(i, end);
  for (const line of text.slice(end).split('\n')) {
    if (line.startsWith('REVOKE ') || line.startsWith('GRANT ')) out += `${line}\n`;
    else break;
  }
  return out;
}
/** the setter's member check: from "  IF NOT EXISTS (SELECT 1" through the not_allowed refusal's END IF */
function memberCheck(s: string): string {
  const a = s.indexOf('  IF NOT EXISTS (SELECT 1\n');
  const endMark = "    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n  END IF;\n";
  const b = s.indexOf(endMark, a);
  if (a < 0 || b < 0) return '';
  return s.slice(a, b + endMark.length);
}
const grantsOf = (s: string) => s.split('\n').filter((l) => l.startsWith('REVOKE ') || l.startsWith('GRANT '));

/** every rule below, as one list of problems (empty = all hold): the mutation controls run it on edited copies */
function getterProblems(getter: string, setter: string): string[] {
  const out: string[] = [];
  const head = getter.split('\n').slice(0, 2).join('\n');
  if (!/LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS \$fn\$/.test(head)) out.push('not SECURITY DEFINER with an empty search_path');
  const grants = grantsOf(getter);
  if (
    grants.join('\n') !==
    [
      'REVOKE ALL ON FUNCTION public.get_org_ai_team_tools(uuid) FROM PUBLIC, anon, authenticated, service_role;',
      'GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;',
    ].join('\n')
  ) {
    out.push(`grants: ${grants.join(' | ')}`);
  }
  const check = memberCheck(setter);
  if (!check || !getter.includes(check)) out.push('the member check is not the setter\'s, byte for byte');
  for (const term of ["m.role = 'admin'", 'm.organization_id = p_org', 'm.user_id = v_uid', "m.license_status = 'active'", 'o.personal_owner_user_id IS NULL']) {
    if (!memberCheck(getter).includes(term)) out.push(`member check lacks ${term}`);
  }
  const at = (needle: string) => getter.indexOf(needle);
  const order = [
    at("  IF v_uid IS NULL THEN\n    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');"),
    at('  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN'),
    at('  IF NOT EXISTS (SELECT 1\n'),
    at('FROM public.org_ai_settings s WHERE s.organization_id = p_org;'),
    at("public._org_feature_allowed(p_org, 'ai_team_tools')"),
  ];
  if (order.some((n) => n < 0) || order.join() !== [...order].sort((x, y) => x - y).join()) out.push(`refusals not before the reads: ${order.join(',')}`);
  for (const line of getter.split('\n')) {
    if (line.includes("'ok', false") && !/^\s*RETURN jsonb_build_object\('ok', false, 'error', '[a-z_]+'\);\s*(\/\*[A-Za-z:_]+\*\/)?$/.test(line)) {
      out.push(`a refusal answers more than ok and error: ${line.trim()}`);
    }
  }
  return out;
}

const GETTER = stmt(MIG, 'get_org_ai_team_tools');
const SETTER = stmt(T1, 'set_org_ai_team_tools');

describe('BACKLOG-4276 T4 migration 20261220180000 (get_org_ai_team_tools)', () => {
  it('the generator is registered in CI and its apply file in the apply-wrapper cases', () => {
    const ci = read('.github/workflows/ci.yml');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t4.py" check');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t4.py" selftest');
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(`supabase/tests/backlog-4276/apply-${V}.sql`);
  });

  it('positive control: the setter in 20261220150000 has the member check this test reads', () => {
    expect(memberCheck(SETTER)).toContain("AND m.role = 'admin'");
    expect(memberCheck(SETTER).trimEnd().split('\n')).toHaveLength(10);
  });

  it('the getter: definer, empty search_path, authenticated only, the setter\'s member check, refusals first, ok/error only', () => {
    expect(getterProblems(GETTER, SETTER)).toEqual([]);
  });

  it('the migration grants nothing else and writes nothing', () => {
    expect(MIG.split('\n').filter((l) => l.startsWith('GRANT '))).toEqual(['GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;']);
    for (const w of ['INSERT ', 'UPDATE ', 'DELETE ', 'ALTER TABLE', 'DROP ', 'TRUNCATE']) expect([w, GETTER.includes(w)]).toEqual([w, false]);
    expect(MIG).toMatch(/\('getter execute anon', has_function_privilege\('anon', .*\) = false\)/);
    expect(MIG).toMatch(/\('getter execute authenticated', has_function_privilege\('authenticated', .*\) = true\)/);
  });

  it('the pre-check needs 20261220170000 and pins the setter body; the rollback drops the getter after its pre-check', () => {
    expect(MIG).toContain("WHERE m.version = '20261220170000') THEN\n    bad := bad || 'ledger 20261220170000 missing'::text;");
    expect(MIG).toContain("('public.set_org_ai_team_tools(uuid,boolean)', '");
    expect(RB.indexOf('$pre4276t4rb$;')).toBeGreaterThan(0);
    expect(RB.indexOf('DROP FUNCTION public.get_org_ai_team_tools(uuid);')).toBeGreaterThan(RB.indexOf('$pre4276t4rb$;'));
  });

  // Each mutation is an exact-string edit that throws when it matches nothing or more than once; each must turn the
  // rules above red.
  const mutate = (text: string, old: string, neu: string): string => {
    const n = text.split(old).length - 1;
    if (n !== 1) throw new Error(`mutation anchor matched ${n} times: ${old}`);
    return text.replace(old, neu);
  };
  it.each([
    ['the admin check reverted (247 term 2)', "AND m.role = 'admin'   ", 'AND true   '],
    ['the org binding dropped', 'WHERE m.organization_id = p_org ', 'WHERE true '],
    ['the NULL uid refusal dropped', '  IF v_uid IS NULL THEN\n', '  IF false THEN\n'],
    ['the support refusal dropped', '  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN', '  IF false THEN'],
    ['EXECUTE granted to anon', 'TO authenticated;\n', 'TO authenticated, anon;\n'],
    ['REVOKE from anon missing', 'FROM PUBLIC, anon, authenticated, service_role;', 'FROM PUBLIC, authenticated, service_role;'],
    ['SECURITY INVOKER', 'STABLE SECURITY DEFINER', 'STABLE SECURITY INVOKER'],
    ['a refusal leaks the switch', "'error', 'impersonating');", "'error', 'impersonating', 'team_tools_enabled', v_on);"],
  ])('mutation: %s -> red', (_what, old, neu) => {
    const mutated = mutate(GETTER, old, neu);
    expect(mutated).not.toEqual(GETTER);
    expect(getterProblems(mutated, SETTER).length).toBeGreaterThan(0);
  });
});
