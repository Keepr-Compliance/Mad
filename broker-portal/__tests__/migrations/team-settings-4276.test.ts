/**
 * BACKLOG-4276 PR-1 (T1) — migration 20261220150000 (settings for broker AI team tools). CI has no database: file text
 * only. The rolled-back database controls are supabase/tests/backlog-4276/harness-4276t1-controls-*.sql.
 *
 * 1. The generator is registered (ci.yml gates; apply-wrappers CASES).
 * 2. New functions: REVOKE from PUBLIC, anon, authenticated, service_role; the setter is granted to authenticated only
 *    and checks its caller inside (signed in, no support session, active admin of that brokerage).
 * 3. New tables: RLS on, no policy, every privilege revoked from PUBLIC, anon, authenticated and service_role.
 * 4. Approve: the Keepr Cloud bypass is keyed on the request's recorded scope, never on who the caller is; the approving
 *    UPDATE requires the scope to be on the same side as when it was read.
 * 5. View refuses a team request for a caller who does not qualify; _mcp_granted_scope never turns 'mcp:team' into
 *    'mcp:read'; _mcp_enter answers a team connection not_connected for every personal tool but get_status.
 * 6. T1 does not change mcp_settings or notice_version.
 */
import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261220150000';
const MIG = read(`supabase/migrations/${V}_backlog_4276_team_settings.sql`);
const stmt = (name: string): string => {
  const start = MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`);
  expect(start).toBeGreaterThan(0);
  const end = MIG.indexOf('\n$fn$;\n', start);
  expect(end).toBeGreaterThan(start);
  return MIG.slice(start, end);
};
const grants = (sig: string): string[] =>
  MIG.split('\n').filter((l) => l.startsWith(`GRANT EXECUTE ON FUNCTION public.${sig} `) || l.startsWith(`REVOKE ALL ON FUNCTION public.${sig} `));

describe('BACKLOG-4276 T1 migration 20261220150000', () => {
  it('the generator is registered in CI and its apply file in the apply-wrapper cases', () => {
    const ci = read('.github/workflows/ci.yml');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t1.py" check');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t1.py" selftest');
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(`supabase/tests/backlog-4276/apply-${V}.sql`);
  });

  it('new functions revoke by default; the setter is for authenticated only', () => {
    expect(grants('_mcp_team_connect_ok()')).toEqual([
      'REVOKE ALL ON FUNCTION public._mcp_team_connect_ok() FROM PUBLIC, anon, authenticated, service_role;',
    ]);
    expect(grants('set_org_ai_team_tools(uuid, boolean)')).toEqual([
      'REVOKE ALL ON FUNCTION public.set_org_ai_team_tools(uuid, boolean) FROM PUBLIC, anon, authenticated, service_role;',
      'GRANT EXECUTE ON FUNCTION public.set_org_ai_team_tools(uuid, boolean) TO authenticated;',
    ]);
  });

  it('the setter checks its caller inside: signed in, no support session, an active admin of that brokerage', () => {
    const s = stmt('set_org_ai_team_tools');
    expect(s).toContain('SECURITY DEFINER SET search_path = \'\'');
    expect(s).toContain('v_uid uuid := auth.uid();');
    expect(s).toMatch(/IF v_uid IS NULL THEN\n\s+RETURN jsonb_build_object\('ok', false, 'error', 'not_signed_in'\)/);
    expect(s).toMatch(/IF public\._mcp_impersonating\(v_uid\) IS NOT FALSE THEN\s+\/\*SET:support\*\/\n\s+RETURN jsonb_build_object\('ok', false, 'error', 'impersonating'\)/);
    expect(s).toMatch(/WHERE m\.organization_id = p_org\s+\/\*SET:org\*\/\n\s+AND m\.user_id = v_uid\n\s+AND m\.role = 'admin'\s+\/\*SET:admin\*\/\n\s+AND m\.license_status = 'active'\s+\/\*SET:active\*\/\n\s+AND o\.personal_owner_user_id IS NULL\) THEN/);
    // the audit row is written after every check, never before
    expect(s.indexOf('INSERT INTO public.org_ai_settings_audit')).toBeGreaterThan(s.indexOf("'not_allowed'"));
    expect(s.match(/INSERT INTO public\.org_ai_settings_audit/g)).toHaveLength(1);
  });

  it.each(['org_ai_settings', 'org_ai_settings_audit'])('table %s: RLS on, no policy, nothing granted to an API role', (t) => {
    expect(MIG).toContain(`CREATE TABLE public.${t} (`);
    expect(MIG).toContain(`ALTER TABLE public.${t} ENABLE ROW LEVEL SECURITY;`);
    expect(MIG).toContain(`REVOKE ALL ON TABLE public.${t} FROM PUBLIC, anon, authenticated, service_role;`);
    expect(MIG).not.toMatch(new RegExp(`CREATE POLICY[^;]*ON public\\.${t}\\b`));
    expect(MIG).not.toMatch(new RegExp(`GRANT [^;]* ON (TABLE )?public\\.${t}\\b`));
  });

  it('approve: the Keepr Cloud bypass is keyed on the request scope, and the UPDATE keeps it on the same side', () => {
    const s = stmt('mcp_authorize_approve');
    expect(s).toContain(
      "v_team := (SELECT r.scope FROM public.mcp_authorization_requests r WHERE r.id = p_request_id) IS NOT DISTINCT FROM 'mcp:team';",
    );
    expect(s).not.toMatch(/v_team\s*:=\s*public\._mcp_team_connect_ok\(\)/);
    expect(s).toMatch(/IF v_team THEN\n\s+IF public\._mcp_team_connect_ok\(\) IS NOT TRUE THEN\s+\/\*TEAM:check\*\/\n\s+RETURN public\._mcp_refuse\('not_entitled'\);/);
    expect(s).toMatch(/ELSIF \(SELECT s\.connect_requires_cloud FROM public\.mcp_settings s WHERE s\.id\) IS NOT FALSE\s+\/\*TEAM:cloud\*\/\n\s+AND \(public\._mcp_entitlement_now\(\) -> 'entitled'\) IS DISTINCT FROM to_jsonb\(true\) THEN/);
    expect(s).toContain("AND (r.scope IS NOT DISTINCT FROM 'mcp:team') = v_team");
    // the support-session refusal still comes first
    expect(s.indexOf("_mcp_refuse('impersonating')")).toBeLessThan(s.indexOf('v_team :='));
  });

  it('view refuses a team request for a caller who does not qualify; the grant never falls back to mcp:read', () => {
    expect(stmt('mcp_authorize_view')).toMatch(
      /= 'mcp:team'\s+\/\*TEAM:view_read\*\/\n\s+AND public\._mcp_team_connect_ok\(\) IS NOT TRUE THEN\s+\/\*TEAM:view_check\*\/\n\s+RETURN public\._mcp_refuse\('not_entitled'\);/,
    );
    expect(stmt('_mcp_granted_scope')).toContain("WHEN p_requested = 'mcp:team' THEN 'mcp:team'");
    expect(stmt('mcp_authorize_begin')).toContain("p_scope NOT IN ('mcp:read', 'mcp:todos', 'mcp:team')");
  });

  it('_mcp_enter: a team connection reaches no personal tool, only get_status', () => {
    expect(stmt('_mcp_enter')).toContain("AND (c.scope IN ('mcp:read', 'mcp:todos') OR p_tool = 'get_status');");
  });

  it('the plan key is data only and off by default; T1 leaves mcp_settings and notice_version alone', () => {
    expect(MIG).toMatch(/VALUES \('ai_team_tools', 'AI team tools', '[^\n]*', 'access', 'boolean', 'false', 'team', 137, false\)\nON CONFLICT \(key\) DO NOTHING;/);
    expect(MIG).not.toMatch(/INSERT INTO public\.plan_features/);
    expect(MIG).not.toMatch(/UPDATE\s+public\.mcp_settings/);
    expect(MIG).not.toMatch(/notice_version\s*=/);
  });
});
