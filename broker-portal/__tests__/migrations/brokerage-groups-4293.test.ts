/**
 * BACKLOG-4293 P1: migration 20261230100000 (brokerage groups: tables, write functions, the group predicate). Text checks
 * on the generated files (supabase/tests/backlog-4293/gen.py writes them; `gen.py check` and `selftest` run in CI). The
 * runtime controls are the rolled-back harness calls in that folder (written, not sent).
 *
 * Rules held here: every new function revokes EXECUTE from PUBLIC, anon, authenticated and service_role and grants it to
 * authenticated only where callers need it; every SECURITY DEFINER function reads auth.uid(); the new tables have RLS,
 * SELECT only for authenticated, nothing for anon, no TRUNCATE; the four bodies other items pin are never redefined; the
 * group clause keeps its archived, role, viewer and submitter terms; the rollback drops what the migration created.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string) => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261230100000';
const MIG = read(`supabase/migrations/${V}_backlog_4293_groups.sql`);
const RB = read(`supabase/tests/backlog-4293/rollback-${V}.sql`);

const FUNCS: Record<string, { args: string; definer: boolean; grant: boolean }> = {
  _org_group_admin_ok: { args: 'uuid, uuid', definer: false, grant: false },
  _org_group_clause: { args: 'uuid, uuid, uuid', definer: false, grant: false },
  can_review_submission_of: { args: 'uuid, uuid', definer: true, grant: true },
  my_reviewed_organization_groups: { args: '', definer: true, grant: true },
  create_organization_group: { args: 'uuid, text', definer: true, grant: true },
  rename_organization_group: { args: 'uuid, text', definer: true, grant: true },
  archive_organization_group: { args: 'uuid', definer: true, grant: true },
  set_organization_group_members: { args: 'uuid, jsonb', definer: true, grant: true },
};
const TABLES = ['public.organization_groups', 'public.organization_group_members'];
const PINNED = ['can_review_submission', 'broker_report_scope', 'org_report_scope', 'broker_report_submissions_rows_multi'];

/** the CREATE statement of public.<fn> through its '$fn$;' line, plus the REVOKE / GRANT lines right after it */
function stmt(text: string, fn: string): string {
  const i = text.indexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
  if (i < 0) return '';
  const end = text.indexOf('\n$fn$;\n', i) + 7;
  let out = text.slice(i, end);
  for (const line of text.slice(end).split('\n')) {
    if (line.startsWith('REVOKE ') || line.startsWith('GRANT ')) out += `${line}\n`;
    else break;
  }
  return out;
}
const noComments = (t: string) => t.replace(/--[^\n]*/g, '');

/** every rule, as one list of problems (empty = all hold): the mutation controls run it on edited copies */
function problems(mig: string, rb: string): string[] {
  const out: string[] = [];
  const created = [...mig.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(/g)].map((m) => m[1]).sort();
  if (created.join() !== Object.keys(FUNCS).sort().join()) out.push(`creates ${created.join()}`);
  for (const [fn, want] of Object.entries(FUNCS)) {
    const s = stmt(mig, fn);
    if (!s) {
      out.push(`${fn} missing`);
      continue;
    }
    const head = s.slice(0, s.indexOf('$fn$'));
    if (head.includes('SECURITY DEFINER') !== want.definer) out.push(`${fn}: SECURITY DEFINER ${!want.definer}`);
    if (!head.includes("SET search_path = ''")) out.push(`${fn}: search_path`);
    if (want.definer && !s.includes('auth.uid()')) out.push(`${fn}: definer without auth.uid()`);
    const grants = s.split('\n').filter((l) => l.startsWith('REVOKE ') || l.startsWith('GRANT '));
    const expected = [`REVOKE ALL ON FUNCTION public.${fn}(${want.args}) FROM PUBLIC, anon, authenticated, service_role;`];
    if (want.grant) expected.push(`GRANT EXECUTE ON FUNCTION public.${fn}(${want.args}) TO authenticated;`);
    if (grants.join('\n') !== expected.join('\n')) out.push(`${fn}: grants ${grants.join(' | ')}`);
  }
  for (const l of mig.split('\n').filter((x) => x.startsWith('GRANT '))) {
    if (/TRUNCATE|\bALL\b|\banon\b|PUBLIC/.test(l)) out.push(`grant too wide: ${l}`);
    if (l.includes(' ON TABLE ') && !/^GRANT SELECT ON TABLE public\.organization_group(s|_members) TO authenticated;$/.test(l)) out.push(`table grant: ${l}`);
  }
  for (const t of TABLES) {
    if (!mig.includes(`CREATE TABLE ${t} (`)) out.push(`${t} not created`);
    if (!mig.includes(`ALTER TABLE ${t} ENABLE ROW LEVEL SECURITY;`)) out.push(`${t} without RLS`);
    if (!mig.includes(`REVOKE ALL ON TABLE ${t} FROM PUBLIC, anon, authenticated, service_role;`)) out.push(`${t} without REVOKE ALL`);
    if (!rb.includes(`DROP TABLE ${t};`)) out.push(`rollback keeps ${t}`);
  }
  const body = noComments(mig);
  for (const p of [...PINNED.map((f) => `FUNCTION public.${f}(`), '_cloud_todo_apply_op', '_mcp_todo_call']) {
    if (body.includes(p)) out.push(`names ${p}`);
  }
  for (const p of PINNED) {
    if ((mig.match(new RegExp(`'public\\.${p}\\(`, 'g')) ?? []).length < 2) out.push(`${p} not pinned before and after`);
  }
  // BACKLOG-4276 q30 (20261229100000) applies first: required in the pre-check; rows_multi pinned at its body
  const pre = mig.slice(0, mig.indexOf('$pre4293p1$;'));
  if (!pre.includes("('ledger 20261229100000 present (BACKLOG-4276 q30 must be applied first)', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261229100000'))"))
    out.push('pre-check does not require 20261229100000 (q30)');
  if (mig.includes("'08ea53083ce7d6f57a3a735617fcb4ef'") || (mig.match(/'c1dc3b9ccb70ddb66a75aa7bd92697ae'/g) ?? []).length < 2)
    out.push('rows_multi not pinned at the q30 body c1dc3b9c');
  const clause = stmt(mig, '_org_group_clause');
  for (const term of [
    "w.role IN ('admin', 'it_admin')",
    'WHERE w.organization_id = p_org AND w.user_id = p_viewer',
    'AND z.archived_at IS NULL)',
    "r.group_role IN ('broker', 'admin')",
    'AND g.archived_at IS NULL',
    'AND r.user_id = p_viewer',
    'AND a.user_id = p_submitter))',
    'WHERE r.organization_id = p_org',
    '    p_submitter IS NOT DISTINCT FROM p_viewer ',
  ]) {
    if (!clause.includes(term)) out.push(`clause lacks ${term}`);
  }
  // who reads a group's membership: the person, a brokerage admin / IT admin, a reviewer of that live group
  const roster = stmt(mig, 'my_reviewed_organization_groups');
  for (const term of ['WHERE v.user_id = (SELECT auth.uid())', "AND v.group_role IN ('broker', 'admin')", 'AND lg.archived_at IS NULL', 'AND public.can_review_submission(v.organization_id)']) {
    if (!roster.includes(term)) out.push(`reviewed groups lacks ${term}`);
  }
  const at = mig.indexOf('CREATE POLICY organization_group_members_select ON public.organization_group_members\n  FOR SELECT TO authenticated\n');
  const policy = at < 0 ? '' : mig.slice(at, mig.indexOf(';\n', at));
  if (!policy.includes('    user_id = (SELECT auth.uid())\n') || !policy.endsWith('    OR group_id IN (SELECT public.my_reviewed_organization_groups())\n  )')) out.push('membership policy arms');
  if (policy.includes('FROM public.organization_group_members')) out.push('membership policy reads its own table (recursion)');
  if (at < mig.indexOf('CREATE OR REPLACE FUNCTION public.my_reviewed_organization_groups(')) out.push('membership policy before the function it calls');
  if (!rb.includes('DROP POLICY organization_group_members_select ON public.organization_group_members;\n')) out.push('rollback keeps the membership policy');
  const pred = stmt(mig, 'can_review_submission_of');
  if (!/SELECT public\.can_review_submission\(p_org_id\)\s+\/\*CRO:gate\*\/\n\s+AND public\._org_group_clause\(\(SELECT auth\.uid\(\)\), p_org_id, p_submitter\)/.test(pred)) {
    out.push('predicate is not can_review_submission(org) AND the clause for auth.uid()');
  }
  const admin = stmt(mig, '_org_group_admin_ok');
  for (const term of ['m.organization_id = p_org', 'm.user_id = p_uid', "m.role IN ('admin', 'it_admin')", 'o.personal_owner_user_id IS NULL']) {
    if (!admin.includes(term)) out.push(`admin check lacks ${term}`);
  }
  for (const fn of ['create_organization_group', 'rename_organization_group', 'archive_organization_group', 'set_organization_group_members']) {
    if (!stmt(mig, fn).includes('public._org_group_admin_ok(v_uid, ')) out.push(`${fn}: no admin check`);
  }
  if (!mig.includes('ON DELETE CASCADE ON UPDATE CASCADE')) out.push('member foreign key does not cascade');
  for (const [fn, want] of Object.entries(FUNCS)) {
    if (!rb.includes(`DROP FUNCTION public.${fn}(${want.args});`)) out.push(`rollback keeps ${fn}`);
  }
  if (/\bCASCADE\b/.test(noComments(rb))) out.push('rollback uses CASCADE');
  return out;
}

describe('BACKLOG-4293 P1 migration text', () => {
  it('uses a reserved version', () => {
    expect(Number(V)).toBeGreaterThanOrEqual(20261230100000);
    expect(Number(V)).toBeLessThanOrEqual(20261230190000);
  });

  it('holds every rule', () => {
    expect(problems(MIG, RB)).toEqual([]);
  });

  it('runs pre-check, tables, functions, post-check in that order', () => {
    const at = (s: string) => MIG.indexOf(s);
    const order = [at('$pre4293p1$;'), at('CREATE TABLE public.organization_groups'), at('CREATE OR REPLACE FUNCTION'), at('DO $post4293p1$')];
    expect(order.every((n) => n >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
  });

  it('writes no rows and changes no existing object outside function bodies', () => {
    const outside = noComments(MIG).replace(/\$fn\$[\s\S]*?\$fn\$/g, '');
    for (const w of ['INSERT INTO', 'UPDATE public.', 'DELETE FROM', 'DROP ', 'ALTER POLICY', 'CREATE TRIGGER', 'DISABLE ROW LEVEL SECURITY']) {
      expect(`${w}: ${outside.includes(w)}`).toBe(`${w}: false`);
    }
  });
});

describe('BACKLOG-4293 P1 mutation controls (each edit must turn a rule red)', () => {
  const plants: Array<[string, 'mig' | 'rb', string, string]> = [
    ['REVOKE removed', 'mig', 'REVOKE ALL ON FUNCTION public.can_review_submission_of(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\n', ''],
    ['predicate granted to anon', 'mig', 'GRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO authenticated;', 'GRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO authenticated, anon;'],
    ['clause granted', 'mig', 'REVOKE ALL ON FUNCTION public._org_group_clause(uuid, uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\n', 'REVOKE ALL ON FUNCTION public._org_group_clause(uuid, uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION public._org_group_clause(uuid, uuid, uuid) TO authenticated;\n'],
    ['TRUNCATE granted', 'mig', 'GRANT SELECT ON TABLE public.organization_groups TO authenticated;', 'GRANT SELECT, TRUNCATE ON TABLE public.organization_groups TO authenticated;'],
    ['RLS not enabled', 'mig', 'ALTER TABLE public.organization_group_members ENABLE ROW LEVEL SECURITY;\n', ''],
    ['archived group counts', 'mig', 'AND z.archived_at IS NULL)', ')'],
    ['archived group grants', 'mig', '                  AND g.archived_at IS NULL ', '                  '],
    ['any group role reviews', 'mig', "r.group_role IN ('broker', 'admin')", 'true'],
    ['viewer ignored', 'mig', 'AND r.user_id = p_viewer', 'AND true'],
    ['submitter ignored', 'mig', 'AND a.user_id = p_submitter))', 'AND true))'],
    ['wide arm in any organization', 'mig', 'WHERE w.organization_id = p_org AND w.user_id = p_viewer', 'WHERE w.user_id = p_viewer'],
    ['admins narrowed', 'mig', "w.role IN ('admin', 'it_admin')", 'false'],
    ['org gate dropped', 'mig', 'SELECT public.can_review_submission(p_org_id)                                                    /*CRO:gate*/\n     AND ', 'SELECT '],
    ['own arm dropped', 'mig', 'p_submitter IS NOT DISTINCT FROM p_viewer ', 'false '],
    ['own arm outside the role gate', 'mig', '  SELECT public.can_review_submission(p_org_id) ', '  SELECT p_submitter IS NOT DISTINCT FROM (SELECT auth.uid()) OR public.can_review_submission(p_org_id) '],
    ['a reviewer reads every group', 'mig', 'WHERE v.user_id = (SELECT auth.uid()) ', 'WHERE true '],
    ['any member reads the group', 'mig', "v.group_role IN ('broker', 'admin')", 'true'],
    ['archived group roster', 'mig', 'AND lg.archived_at IS NULL', 'AND true'],
    ['suspended reviewer reads the roster', 'mig', 'AND public.can_review_submission(v.organization_id)', 'AND true'],
    ['membership policy open', 'mig', 'OR group_id IN (SELECT public.my_reviewed_organization_groups())', 'OR true'],
    ['predicate invoker', 'mig', 'RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER', 'RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER'],
    ['writer any role', 'mig', "       AND m.role IN ('admin', 'it_admin')  ", "       AND m.role IN ('admin', 'it_admin', 'broker')  "],
    ['writer any org', 'mig', 'WHERE m.organization_id = p_org ', 'WHERE true '],
    ['pinned body redefined', 'mig', "SET LOCAL lock_timeout = '3s';", "SET LOCAL lock_timeout = '3s';\nCREATE OR REPLACE FUNCTION public.can_review_submission(p uuid) RETURNS boolean LANGUAGE sql AS $x$ SELECT true $x$;"],
    ['member key not cascading', 'mig', 'ON DELETE CASCADE ON UPDATE CASCADE', 'ON UPDATE CASCADE'],
    ['q30 ledger term dropped', 'mig', "    ('ledger 20261229100000 present (BACKLOG-4276 q30 must be applied first)', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261229100000')),\n", ''],
    ['pre-q30 rows_multi pin back', 'mig', "'c1dc3b9ccb70ddb66a75aa7bd92697ae')\n  ) c(k, ok)\n   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION 'MIGRATION", "'08ea53083ce7d6f57a3a735617fcb4ef')\n  ) c(k, ok)\n   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION 'MIGRATION"],
    ['rollback keeps the predicate', 'rb', 'DROP FUNCTION public.can_review_submission_of(uuid, uuid);\n', ''],
    ['rollback keeps a table', 'rb', 'DROP TABLE public.organization_groups;\n', ''],
    ['rollback with CASCADE', 'rb', 'DROP TABLE public.organization_groups;', 'DROP TABLE public.organization_groups CASCADE;'],
  ];

  it.each(plants)('%s', (_what, file, oldText, newText) => {
    const base = file === 'mig' ? MIG : RB;
    // the mutation must apply: the anchor matches exactly once and the text changes
    expect(base.split(oldText)).toHaveLength(2);
    const mutated = base.replace(oldText, newText);
    expect(mutated).not.toBe(base);
    const got = file === 'mig' ? problems(mutated, RB) : problems(MIG, mutated);
    expect(got.length).toBeGreaterThan(0);
  });
});
