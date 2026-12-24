/**
 * BACKLOG-4276 q30: migration 20261229100000, broker_report_submissions_rows_multi with the brokerage's rows read once.
 * Text checks on the generated files (supabase/tests/backlog-4276-q30/gen.py writes them; `gen.py check` and `selftest`
 * run in CI). The runtime controls are the rolled-back harness files in that folder (written, not sent).
 *
 * Terms: the body only changes; the new core is the rewrite measured on the hosted test database (probe_vis.py "rows_multi
 * F1"); everything else is 20261114100000's statement byte for byte (header, filters, sorts, grants); SECURITY INVOKER;
 * the pre-check pins 20261114100000's body (md5 08ea5308) and 20261220190000 in the ledger; the rollback restores the old
 * statement byte for byte.
 */

import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const normalise = (text: string): string => text.replace(/\r\n?/g, '\n');
const read = (p: string) => normalise(readFileSync(join(REPO, p), 'utf8'));
const md5 = (s: string): string => createHash('md5').update(s, 'utf8').digest('hex');
const V = '20261229100000';
const FN = 'broker_report_submissions_rows_multi';
const MIG = read(`supabase/migrations/${V}_backlog_4276_submissions_rows_linear.sql`);
const RB = read(`supabase/tests/backlog-4276-q30/rollback-${V}.sql`);
const APPLY = read(`supabase/tests/backlog-4276-q30/apply-${V}.sql`);
const SRC = read('supabase/migrations/20261114100000_backlog_3513_submissions_rows_multi.sql');
const PROBE = read('supabase/tests/backlog-4276/probe_vis.py');
const OLD_PIN = '08ea53083ce7d6f57a3a735617fcb4ef';

/** the CREATE statement of the function, through its closing $function$; line, plus a blank line and the REVOKE / GRANT lines */
function stmt(text: string): string {
  const i = text.indexOf(`CREATE OR REPLACE FUNCTION public.${FN}(`);
  if (i < 0) throw new Error(`${FN} not found`);
  const end = text.indexOf('\n$function$;\n', i) + '\n$function$;\n'.length;
  let out = text.slice(i, end);
  const lines = text.slice(end).split('\n');
  if (lines[0] === '') {
    out += '\n';
    lines.shift();
  }
  for (const line of lines) {
    if (line.startsWith('REVOKE ') || line.startsWith('GRANT ')) out += `${line}\n`;
    else break;
  }
  return out;
}
const prosrc = (s: string): string => s.slice(s.indexOf('$function$') + '$function$'.length, s.lastIndexOf('$function$'));

// the measured rewrite (probe_vis.py RM_CTE and RM_FROM_F1), and the text it replaces (RM_FROM_OLD)
const CTE =
  "WITH ok AS MATERIALIZED (\n  SELECT * FROM public.transaction_submissions s\n   WHERE s.organization_id = p_org\n" +
  "     AND s.status <> 'uploading'\n     AND (v_eff = 'all' OR s.submitted_by = v_uid))\n";
const FROM_OLD =
  '    FROM public.transaction_submissions s\n   WHERE s.organization_id = p_org\n' +
  "     AND s.status <> 'uploading'\n     AND (v_eff = 'all' OR s.submitted_by = v_uid)\n     AND NOT EXISTS (\n" +
  '           SELECT 1 FROM public.transaction_submissions c\n            WHERE c.parent_submission_id = s.id\n' +
  "              AND c.status <> 'uploading'\n              AND c.organization_id = p_org\n" +
  "              AND (v_eff = 'all' OR c.submitted_by = v_uid))\n";
const FROM_NEW = '    FROM ok s\n   WHERE NOT EXISTS (SELECT 1 FROM ok c WHERE c.parent_submission_id = s.id)\n';
const once = (hay: string, needle: string): boolean => hay.split(needle).length === 2;

/** every rule below, as one list of problems (empty = all hold): the mutation controls run it on edited copies */
function problems(mig: string, rb: string): string[] {
  const out: string[] = [];
  const oldStmt = stmt(SRC);
  const s = stmt(mig);
  const expected = oldStmt.replace('  RETURN QUERY\n', `  RETURN QUERY\n${CTE}`).replace(FROM_OLD, FROM_NEW);
  if (s !== expected) out.push('the statement is not 20261114100000\'s with the measured core');
  const head = (x: string) => x.slice(0, x.indexOf('#variable_conflict use_column\n'));
  if (head(s) !== head(oldStmt)) out.push('the header is not 20261114100000\'s');
  if (!/\nLANGUAGE plpgsql\nSTABLE\nSECURITY INVOKER\nSET search_path = public\nAS \$function\$\n/.test(s) || /SECURITY DEFINER/.test(mig)) {
    out.push('not SECURITY INVOKER with search_path public');
  }
  if (!s.includes('WITH ok AS MATERIALIZED (')) out.push('the CTE is not MATERIALIZED');
  const grants = (x: string) => x.split('\n').filter((l) => l.startsWith('REVOKE ') || l.startsWith('GRANT '));
  if (grants(mig).join('\n') !== grants(oldStmt).join('\n')) out.push(`grants: ${grants(mig).join(' | ')}`);
  if ((mig.match(/CREATE /g) ?? []).length !== 1) out.push('more than one CREATE');
  const code = mig.replace(/--[^\n]*/g, '');
  for (const w of ['INSERT ', 'UPDATE ', 'DELETE ', 'ALTER ', 'DROP ', 'TRUNCATE']) if (code.includes(w)) out.push(`migration: ${w.trim()}`);
  const pre = mig.slice(0, mig.indexOf('CREATE OR REPLACE FUNCTION'));
  if (!pre.includes(`IS NOT DISTINCT FROM '${OLD_PIN}'`)) out.push('the pre-check does not pin the old body');
  if (!pre.includes("m.version = '20261220190000'") || !pre.includes(`m.version = '${V}'`)) out.push('the pre-check does not read the ledger');
  const post = mig.slice(mig.indexOf('DO $post4276q30$'));
  if (!post.includes(`IS NOT DISTINCT FROM '${md5(prosrc(expected.slice(0, expected.indexOf('\n$function$;') + 12)))}'`)) {
    out.push('the post-check does not pin the new body');
  }
  if (!post.includes("current_setting('q30.fp', true)")) out.push('the post-check does not compare the ACL with what the pre-check read');
  if (stmt(rb) !== oldStmt) out.push('the rollback does not restore 20261114100000\'s statement');
  if (rb.indexOf('$pre4276q30rb$;') > rb.indexOf('CREATE OR REPLACE FUNCTION')) out.push('the rollback restores before its pre-check');
  if (!rb.includes(`DELETE FROM supabase_migrations.schema_migrations WHERE version = '${V}';`)) out.push('the rollback keeps the ledger row');
  return out;
}

describe('migration 20261229100000 (BACKLOG-4276 q30)', () => {
  it('the measured rewrite text is the one in probe_vis.py', () => {
    expect(PROBE.includes(`RM_FROM_F1 = """${FROM_NEW}"""`)).toBe(true);
    expect(PROBE.includes(`RM_FROM_OLD = """${FROM_OLD}"""`)).toBe(true);
    expect(PROBE.includes('RM_CTE = ("WITH ok AS MATERIALIZED (\\n  SELECT * FROM public.transaction_submissions s\\n   WHERE s.organization_id = p_org\\n"')).toBe(true);
    expect(once(stmt(SRC), FROM_OLD)).toBe(true);
  });

  it('every rule holds on the committed files', () => {
    expect(problems(MIG, RB)).toEqual([]);
  });

  it('the old body is the one every pin names', () => {
    expect(md5(prosrc(stmt(SRC).slice(0, stmt(SRC).indexOf('\n$function$;') + 12)))).toBe(OLD_PIN);
  });

  it('the apply file holds the migration text once, then its ledger row', () => {
    expect(APPLY.split(MIG)).toHaveLength(2);
    expect(APPLY.endsWith(`${MIG}\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('${V}', 'backlog_4276_submissions_rows_linear', ARRAY[]::text[]);\n`)).toBe(true);
  });

  it('the rollback says it runs before the 4276 rollbacks', () => {
    expect(RB).toContain('ORDER: run this FIRST, before rollback-20261220190000.sql');
  });

  // mutation controls: each edit must be caught by problems()
  const MUTANTS: Array<[string, () => [string, string]]> = [
    ['CTE not materialized', () => [MIG.replace('WITH ok AS MATERIALIZED (', 'WITH ok AS ('), RB]],
    ['SECURITY DEFINER', () => [MIG.replace('\nSECURITY INVOKER\n', '\nSECURITY DEFINER\n'), RB]],
    ['a filter dropped', () => [MIG.replace("     AND (v_agents IS NULL OR s.submitted_by = ANY (v_agents))\n", ''), RB]],
    ['a tie-break changed', () => [MIG.replace('     s.created_at DESC, s.id DESC\n', '     s.created_at DESC, s.id ASC\n'), RB]],
    ['the latest-version rule lost', () => [MIG.replace('   WHERE NOT EXISTS (SELECT 1 FROM ok c WHERE c.parent_submission_id = s.id)\n', '   WHERE true\n'), RB]],
    ['grant to anon', () => [MIG.replace(' TO authenticated;\n', ' TO authenticated, anon;\n'), RB]],
    ['pre-check pin changed', () => [MIG.replace(`IS NOT DISTINCT FROM '${OLD_PIN}'`, "IS NOT DISTINCT FROM 'x'"), RB]],
    ['rollback one character off', () => [MIG, RB.replace('BEGIN\n  v_eff :=', 'BEGIN\n   v_eff :=')]],
    ['rollback keeps the ledger row', () => [MIG, RB.replace(`DELETE FROM supabase_migrations.schema_migrations WHERE version = '${V}';\n`, '')]],
  ];
  it.each(MUTANTS)('mutation control: %s is caught', (_name, make) => {
    const [m, r] = make();
    expect(m === MIG && r === RB).toBe(false); // the edit applied
    expect(problems(m, r).length).toBeGreaterThan(0);
  });
});
