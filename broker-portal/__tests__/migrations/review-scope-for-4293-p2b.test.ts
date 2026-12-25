/**
 * BACKLOG-4293 P2b: migration 20270102100000 (public.group_review_scope_for). Text checks on the generated files
 * (supabase/tests/backlog-4293-p2b/gen_p2b.py writes them; its `check` and `selftest` run in CI). The runtime controls are the
 * rolled-back harness calls in that folder (written, not sent).
 *
 * Rules held here, read independently of the generator: one new function and nothing else; EXECUTE for service_role only; the
 * null-safe check of the request role comes first; the answer is read from the two P2 sets, no reviewer condition is written
 * a second time; the block that sets the claims always ends in an exception; the four refusal codes and the answer keys are
 * the ones the portal parses; the rollback drops this function only and refuses under a later version.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string) => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20270102100000';
const F = 'public.group_review_scope_for';
const MIG = read(`supabase/migrations/${V}_backlog_4293_review_scope_for.sql`);
const RB = read(`supabase/tests/backlog-4293-p2b/rollback-${V}.sql`);
const noComments = (t: string) => t.replace(/--[^\n]*/g, '').replace(/\/\*[\s\S]*?\*\//g, '');
const GRANTS =
  `REVOKE ALL ON FUNCTION ${F}(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\n` +
  `GRANT EXECUTE ON FUNCTION ${F}(uuid, uuid) TO service_role;\n`;

/** every rule, as one list of problems (empty = all hold): the edit controls below run it on edited copies */
function problems(mig: string, rb: string): string[] {
  const out: string[] = [];
  const text = noComments(mig);
  const parts = text.split('$fn$');
  if (parts.length !== 3) return ['not exactly one function'];
  const [before, body, after] = parts;
  const header = before.slice(before.indexOf('CREATE OR REPLACE FUNCTION'));
  if (header !== `CREATE OR REPLACE FUNCTION ${F}(p_viewer uuid, p_org uuid)\nRETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS `)
    out.push('signature, mode or search_path');
  if (!after.startsWith(`;\n${GRANTS}\n`)) out.push('grants');
  const rest = (before + after.replace(GRANTS, '')).replace(/'(?:[^']|'')*'/g, "''").replace(header, '');
  if (/\b(GRANT|REVOKE|DROP|ALTER|INSERT|UPDATE|DELETE|TRUNCATE|CREATE)\b/.test(rest)) out.push('more than the function');
  const steps = body.slice(body.indexOf('BEGIN') + 5).trim();
  if (!steps.startsWith("IF auth.role() IS DISTINCT FROM 'service_role' THEN")) out.push('role check not first, or not null-safe');
  for (const w of ['can_review', 'member_status', 'license_status', 'group_role', 'it_admin', 'organization_group_members', '_org_group_clause', 'org_billing'])
    if (body.includes(w)) out.push(`the rule written again: ${w}`);
  for (const s of ['my_fully_reviewed_organizations()', 'my_reviewable_submitters()']) if (body.split(`public.${s}`).length !== 2) out.push(`${s} not read once`);
  if (!/FROM public\.my_reviewable_submitters\(\) s\s+WHERE s\.organization_id = p_org ORDER BY s\.submitter_id\)/.test(body)) out.push('submitters not limited to the brokerage');
  const claims = body.lastIndexOf('set_config(');
  const undo = body.indexOf("RAISE EXCEPTION USING ERRCODE = 'GS000'");
  if (claims < 0 || undo < claims || body.slice(undo).split('\n')[1].trim() !== 'EXCEPTION') out.push('the claims are not always undone');
  if ((body.match(/set_config\(/g) ?? []).length !== 3 || (body.match(/, true\);/g) ?? []).length !== 3) out.push('claims: three settings, transaction-local');
  const reasons = [...body.matchAll(/'reason', '(\w+)'/g)].map((m) => m[1]).sort().join();
  if (reasons !== 'missing_argument,not_a_member,not_service_role,unreadable') out.push(`reasons ${reasons}`);
  if (!body.includes("RETURN jsonb_build_object('ok', true, 'has_groups', v_groups, 'whole_org', v_whole, 'submitters', to_jsonb(v_subs));")) out.push('answer keys');
  for (const v of ['20261230100000', '20261230110000']) if (!mig.includes(`'ledger ${v} present'`)) out.push(`${v} not required`);
  const plainRb = noComments(rb);
  if ((plainRb.match(/^DROP [^\n]*/gm) ?? []).join() !== `DROP FUNCTION ${F}(uuid, uuid);` || plainRb.includes('CASCADE')) out.push('rollback: drops');
  if ((plainRb.match(/^DELETE [^\n]*/gm) ?? []).join() !== `DELETE FROM supabase_migrations.schema_migrations WHERE version = '${V}';`) out.push('rollback: ledger');
  if (!rb.includes(`m.version > '${V}'`)) out.push('rollback: later versions');
  return out;
}

describe('BACKLOG-4293 P2b migration 20270102100000', () => {
  it('holds every rule', () => {
    expect(problems(MIG, RB)).toEqual([]);
  });

  const controls: [string, string, string, string][] = [
    ['executable by authenticated', 'mig', '(uuid, uuid) TO service_role;', '(uuid, uuid) TO service_role, authenticated;'],
    ['the role check gone', 'mig', "IF auth.role() IS DISTINCT FROM 'service_role' THEN", 'IF false THEN'],
    ['the role check not null-safe', 'mig', "auth.role() IS DISTINCT FROM 'service_role'", "auth.role() <> 'service_role'"],
    ['invoker', 'mig', 'VOLATILE SECURITY DEFINER', 'VOLATILE SECURITY INVOKER'],
    ['the whole brokerage from the group clause alone', 'mig', 'p_org IN (SELECT public.my_fully_reviewed_organizations())', 'public._org_group_clause(p_viewer, p_org, NULL)'],
    ['submitters of every brokerage', 'mig', 'WHERE s.organization_id = p_org ORDER BY', 'ORDER BY'],
    ['the claims left behind', 'mig', "RAISE EXCEPTION USING ERRCODE = 'GS000', MESSAGE = 'scope read';", 'NULL;'],
    ['a claim set for the session', 'mig', "set_config('request.jwt.claim.sub', p_viewer::text, true)", "set_config('request.jwt.claim.sub', p_viewer::text, false)"],
    ['an unreadable state answered as empty', 'mig', "jsonb_build_object('ok', false, 'reason', 'unreadable')", "jsonb_build_object('ok', true)"],
    ['a renamed key', 'mig', "'whole_org', v_whole", "'whole', v_whole"],
    ['a table grant', 'mig', `${GRANTS}`, `${GRANTS}GRANT SELECT ON public.organization_groups TO service_role;\n`],
    ['the rollback keeps the function', 'rb', `DROP FUNCTION ${F}(uuid, uuid);\n`, ''],
    ['the rollback under a later version', 'rb', `m.version > '${V}'`, "m.version > '99999999999999'"],
  ];
  it.each(controls)('edit control: %s goes red', (_what, which, from, to) => {
    const src = which === 'mig' ? MIG : RB;
    expect(src.split(from).length).toBe(2);
    const edited = src.replace(from, to);
    expect(edited).not.toBe(src);
    expect(problems(which === 'mig' ? edited : MIG, which === 'rb' ? edited : RB).length).toBeGreaterThan(0);
  });
});
