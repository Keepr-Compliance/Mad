/**
 * BACKLOG-4276 PR-2 (T2) — migration 20261220160000 (broker AI team tools, database side). CI has no database: file
 * text only. The rolled-back database controls are supabase/tests/backlog-4276/harness-4276t2-controls-*.sql.
 *
 * TEXT checks: they read the generated SQL and execute nothing.
 * 1. The generator is registered (ci.yml gates; apply-wrappers CASES).
 * 2. Grants: the five tools and mcp_team_access EXECUTE anon only; the readers postgres only; the rule and the shown set
 *    mcp_reader only; nothing else to any API role.
 * 3. Readers: owner mcp_reader, STABLE SECURITY DEFINER, the brokerage rule re-checked first; no cloud_ object (and no
 *    portal team tool file names one); never is_checked (the agent's own tick); the brokerage's ticks only.
 * 4. The shown set: never 'uploading', the latest version only; every reader that reads transaction_submissions uses it;
 *    the list reuses the Reports row function.
 * 5. The brokerage rule: one rule, every predicate ANDed and bound to the same membership, the explicit organization
 *    checked; read on every call (the gate), before the call is logged against the brokerage or counted.
 * 6. Every tool: secret, its own name at _mcp_enter, the approval-page version, arguments, the gate, the reader.
 * 7. _mcp_enter: a team tool needs 'mcp:team'; the call-log tool list is the earlier list plus the five.
 */
import { readdirSync, readFileSync, existsSync, statSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261220160000';
const MIG = read(`supabase/migrations/${V}_backlog_4276_team_readers.sql`);
const stmt = (name: string): string => {
  const start = MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`);
  expect(start).toBeGreaterThan(0);
  expect(MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`, start + 1)).toBe(-1);
  const end = MIG.indexOf('\n$fn$;\n', start);
  expect(end).toBeGreaterThan(start);
  return MIG.slice(start, end);
};
const flat = (s: string): string =>
  s
    .slice(s.indexOf('$fn$') + 4)
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/--[^\n]*/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
const grantsTo = (fn: string): string[] =>
  [...MIG.matchAll(new RegExp(`GRANT EXECUTE ON FUNCTION public\\.${fn}\\([^)]*\\) TO ([\\w, ]+);`, 'g'))].map((m) => m[1]);

const READERS = ['_mcp_r_team_brokerages', '_mcp_r_team_submissions', '_mcp_r_team_submission', '_mcp_r_team_missing', '_mcp_r_team_report'];
const TOOLS: Array<[string, string]> = [
  ['list_team_brokerages', 'mcp_team_list_brokerages'],
  ['list_team_submissions', 'mcp_team_list_submissions'],
  ['get_team_submission', 'mcp_team_get_submission'],
  ['list_missing_items', 'mcp_team_list_missing_items'],
  ['team_report', 'mcp_team_report'],
];
const RECHECK =
  "  IF p_org IS NULL OR (public._mcp_team_org(auth.uid(), p_org) ->> 'organization_id') IS DISTINCT FROM p_org::text THEN   /*READER:recheck*/";

describe('BACKLOG-4276 T2 migration 20261220160000', () => {
  it('the generator is registered in CI and its apply file in the apply-wrapper cases', () => {
    const ci = read('.github/workflows/ci.yml');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t2.py" check');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t2.py" selftest');
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(`supabase/tests/backlog-4276/apply-${V}.sql`);
  });

  it('grants: tools and mcp_team_access anon only, readers postgres only, the rule and the shown set mcp_reader only', () => {
    for (const [tool, fn] of TOOLS) {
      expect(grantsTo(fn)).toEqual(['anon']);
      expect(MIG).toContain(`-- Intentionally callable by anon: MCP tool call ${tool} from the broker portal server`);
      expect(stmt(fn).split('\n')[1]).toBe("RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$");
    }
    expect(grantsTo('mcp_team_access')).toEqual(['anon']);
    for (const r of READERS) expect(grantsTo(r)).toEqual(['postgres']);
    expect(grantsTo('_mcp_team_org')).toEqual(['mcp_reader']);
    expect(grantsTo('_mcp_team_visible')).toEqual(['mcp_reader']);
    for (const fn of ['_mcp_team_min_notice', '_mcp_conn_team', '_mcp_team_gate', '_mcp_team_run']) expect(grantsTo(fn)).toEqual([]);
    // every new function revokes from every API role
    const created = [...MIG.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(/g)].map((m) => m[1]).filter((n) => n !== '_mcp_enter');
    expect(created).toHaveLength(17);
    for (const n of created) expect(MIG).toMatch(new RegExp(`REVOKE ALL ON FUNCTION public\\.${n}\\([^)]*\\) FROM PUBLIC, anon, authenticated, service_role;`));
  });

  it('readers: owner mcp_reader, STABLE SECURITY DEFINER, the brokerage rule first', () => {
    const a = MIG.indexOf('SET ROLE mcp_reader;');
    const b = MIG.indexOf('RESET ROLE;');
    for (const r of READERS) {
      const s = stmt(r);
      expect(MIG.indexOf(s)).toBeGreaterThan(a);
      expect(MIG.indexOf(s)).toBeLessThan(b);
      expect(s.split('\n')[1]).toBe("RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$");
      if (r === '_mcp_r_team_brokerages') expect(s).toContain('v jsonb := public._mcp_team_org(auth.uid(), NULL);');
      else expect(s.split('BEGIN\n')[1].split('\n')[0]).toBe(RECHECK);
    }
  });

  // the cloud_ tripwire: a team reader that names a cloud_ object (the agent's own Keepr Cloud copy, e.g. cloud_deals
  // joined by organization_id) is the likely wrong build; so is a portal team tool that does
  it('no team reader names a cloud_ object, and no portal team tool file does', () => {
    for (const r of READERS) expect(stmt(r)).not.toMatch(/cloud_/i);
    const dir = join(REPO, 'broker-portal/lib/mcp/tools');
    const files = existsSync(dir)
      ? readdirSync(dir)
          .filter((f) => f.startsWith('team'))
          .flatMap((f) => (statSync(join(dir, f)).isDirectory() ? readdirSync(join(dir, f)).map((x) => join(f, x)) : [f]))
      : [];
    for (const f of files) expect(read(`broker-portal/lib/mcp/tools/${f}`)).not.toMatch(/cloud_/);
  });

  it("ticks: the brokerage's own (reviewer_checked), never the agent's (is_checked)", () => {
    for (const fn of [...READERS, '_mcp_team_org', '_mcp_team_visible', '_mcp_team_gate', '_mcp_team_run']) expect(stmt(fn)).not.toContain('is_checked');
    expect(stmt('_mcp_r_team_submission')).toContain("'broker_checked', i.reviewer_checked,");
    expect(stmt('_mcp_r_team_submission')).toContain('(count(*) FILTER (WHERE i.is_required AND i.reviewer_checked))::integer AS req_ok');
    expect(stmt('_mcp_r_team_missing')).toContain('AND i.is_required AND NOT i.reviewer_checked) x');
    for (const r of ['_mcp_r_team_submission', '_mcp_r_team_missing']) expect(stmt(r)).toContain('h.removed_at_review_at IS NULL');
  });

  it("the shown set: never 'uploading', the latest version only; every reader uses it; the list is the Reports rows", () => {
    const vis = stmt('_mcp_team_visible').split('\n');
    expect(vis).toContain("     AND s.status <> 'uploading'                                                                   /*VIS:not_uploading*/");
    expect(vis).toContain(
      "                      WHERE c.parent_submission_id = s.id AND c.status <> 'uploading' AND c.organization_id = p_org)",
    );
    expect(vis).toContain('     AND NOT EXISTS (SELECT 1 FROM public.transaction_submissions c                                /*VIS:latest*/');
    for (const r of ['_mcp_r_team_submission', '_mcp_r_team_missing', '_mcp_r_team_report']) {
      const s = stmt(r);
      expect(s).toContain('public._mcp_team_visible(p_org)');
      expect(s.split('public.transaction_submissions').length).toBe(s.split('IN (SELECT v.submission_id FROM public._mcp_team_visible(p_org) v)').length);
    }
    expect(stmt('_mcp_r_team_submissions')).toContain('public.broker_report_submissions_rows_multi(p_org, NULL::uuid, v_st, v_ag,');
    expect(stmt('_mcp_r_team_submissions')).not.toContain('public.transaction_submissions');
  });

  it('the brokerage rule: one rule, eleven ANDed predicates bound to one membership, the explicit organization checked', () => {
    const body = flat(stmt('_mcp_team_org'));
    const m = body.match(
      /^WITH q AS \( SELECT m\.organization_id AS org, o\.name, m\.role FROM public\.organization_members m JOIN public\.organizations o ON o\.id = m\.organization_id JOIN public\.org_ai_settings s ON s\.organization_id = m\.organization_id WHERE (.*?)\), p AS \(SELECT q\.org FROM q WHERE q\.org = p_org\) SELECT jsonb_build_object\( 'organization_id', CASE WHEN p_org IS NOT NULL THEN \(SELECT p\.org FROM p\) WHEN \(SELECT count\(\*\) FROM q\) = 1 THEN \(SELECT q\.org FROM q\) END, /,
    );
    expect(m).not.toBeNull();
    const where = (m as RegExpMatchArray)[1].trim();
    expect(where).not.toMatch(/\b(OR|NOT)\b/i);
    expect(where.split(/\s+AND\s+/).map((c) => c.trim()).sort()).toEqual(
      [
        'm.user_id = p_uid',
        'p_uid = auth.uid()',
        "m.role IN ('broker', 'admin', 'it_admin')",
        "m.license_status = 'active'",
        'o.personal_owner_user_id IS NULL',
        's.team_tools_enabled',
        "coalesce(public._org_feature_allowed(m.organization_id, 'ai_team_tools'), false)",
        "coalesce(public._org_feature_allowed(m.organization_id, 'broker_portal_access'), false)",
        "coalesce(public._org_feature_allowed(m.organization_id, 'broker_reports'), false)",
        "public.org_report_scope(m.organization_id) = 'all'",
        'public.can_review_submission(m.organization_id)',
      ].sort(),
    );
    expect(stmt('_mcp_team_org').split('\n')[1]).toBe("RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$");
  });

  it('the gate reads the rule on every call, then logs the brokerage, then counts it (60 a minute)', () => {
    const g = stmt('_mcp_team_gate');
    const rule = '    v_o := public._mcp_team_org(g.user_id, p_org);                                               /*GATE:org_rule*/';
    expect(g.split('\n').filter((l) => l === rule)).toHaveLength(1);
    const pos = [
      g.indexOf(rule),
      g.indexOf('UPDATE public.mcp_call_log SET organization_id = v_org WHERE id = g.call_id;'),
      g.indexOf("public._mcp_bump('call_org_team:' || v_org::text, interval '1 minute', 60)"),
    ];
    expect(pos[0]).toBeGreaterThan(0);
    expect(pos[1]).toBeGreaterThan(pos[0]);
    expect(pos[2]).toBeGreaterThan(pos[1]);
    expect(g).toContain("PERFORM set_config('transaction_read_only', 'on', true);");
  });

  it.each(TOOLS)('tool %s (%s): secret, its own name at _mcp_enter, version, arguments, the gate, the reader', (tool, fn) => {
    const s = stmt(fn);
    const marks = [
      '_mcp_secret_ok(p_secret)',
      `_mcp_enter(p_at_digest, p_resource, '${tool}')`,
      '_mcp_conn_team(g.connection_id)',
      '/*TOOL:args*/',
      ...(tool === 'list_team_brokerages' ? [] : ['public._mcp_team_gate(g, p_organization_id, v_t0)']),
      tool === 'list_team_brokerages'
        ? `public._mcp_team_run(g, NULL::uuid, '${tool}'`
        : `public._mcp_team_run(g, (v_o ->> 'organization_id')::uuid, '${tool}'`,
    ];
    const pos = marks.map((x) => s.indexOf(x));
    for (const x of marks) expect(s.split(x)).toHaveLength(2);
    expect([...pos].sort((x, y) => x - y)).toEqual(pos);
  });

  it("_mcp_enter: a team tool needs 'mcp:team', every other tool keeps the T1 rule; the approval page for team tools is 4", () => {
    const e = stmt('_mcp_enter');
    expect(e).toContain(
      `AND CASE WHEN p_tool IN (${TOOLS.map(([t]) => `'${t}'`).join(', ')})\n              THEN c.scope = 'mcp:team'`,
    );
    expect(e).toContain("ELSE (c.scope IN ('mcp:read', 'mcp:todos') OR p_tool = 'get_status') END;");
    expect(stmt('_mcp_team_min_notice').split('\n')[2]).toBe('  SELECT 4');
    expect(MIG).not.toMatch(/UPDATE\s+public\.mcp_settings/);
  });

  it('call log: the tool list is the earlier list (read from the migrations) plus the five; organization_id is new', () => {
    const files = readdirSync(join(REPO, 'supabase/migrations'))
      .filter((f) => f.endsWith('.sql') && f.slice(0, 14) < V)
      .sort();
    let before: string[] = [];
    for (const f of files) {
      const t = read(`supabase/migrations/${f}`);
      const i = t.lastIndexOf('ALTER TABLE public.mcp_call_log ADD CONSTRAINT mcp_call_log_tool_check');
      if (i >= 0) before = [...t.slice(i, t.indexOf(';', i)).matchAll(/'([a-z_]+)'/g)].map((m) => m[1]);
    }
    expect(before).toContain('list_checklist_templates');
    expect(before).toContain('attach_template');
    const i = MIG.lastIndexOf('ALTER TABLE public.mcp_call_log ADD CONSTRAINT mcp_call_log_tool_check');
    const after = [...MIG.slice(i, MIG.indexOf(';', i)).matchAll(/'([a-z_]+)'/g)].map((m) => m[1]);
    expect(after).toEqual([...before, ...TOOLS.map(([t]) => t)]);
    expect(MIG).toContain('ALTER TABLE public.mcp_call_log ADD COLUMN organization_id uuid NULL;');
  });
});
