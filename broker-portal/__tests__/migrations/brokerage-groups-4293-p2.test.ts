/**
 * BACKLOG-4293 P2: migration 20261230110000 (the group predicate wired into the submission readers). Text checks on
 * the generated files (supabase/tests/backlog-4293/gen_p2.py writes them; `gen_p2.py check` and `selftest` run in CI).
 * The runtime controls are the rolled-back harness calls in that folder (written, not sent).
 *
 * Rules held here, read independently of the generator: each of the five functions is its last definition with only
 * the declared edits (the row read selects submitted_by; the gate calls the predicate once, the organization-wide check
 * is gone); the UPDATE policy keeps its broker / admin role list in both arms and ANDs the predicate into both; the
 * SELECT policy keeps "own" and is not re-targeted; the attempts policy keeps its report-access arm as a separate OR;
 * no grant, revoke, drop or new policy; the policies come after the functions; the rollback restores every old text.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string) => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261230110000';
const MIG = read(`supabase/migrations/${V}_backlog_4293_wire_readers.sql`);
const RB = read(`supabase/tests/backlog-4293/rollback-${V}.sql`);
const PRED = 'public.can_review_submission_of';

/** name -> [source migration, the edits P2 declares] */
const FUNCS: Record<string, [string, [string, string][]]> = {
  guard_status_history_append_only: [
    '20260929130000_backlog_3608_status_history_client_appends.sql',
    [['IF NOT public.can_review_submission(OLD.organization_id) THEN', `IF NOT ${PRED}(OLD.organization_id, OLD.submitted_by) THEN`]],
  ],
  set_submission_checklist_reviewer_check: [
    '20260929120000_backlog_3607_checklist_add_remove.sql',
    [
      ['         ts.organization_id, ts.status\n    INTO v_row', '         ts.organization_id, ts.status, ts.submitted_by\n    INTO v_row'],
      ['NOT public.can_review_submission(v_row.organization_id)', `NOT ${PRED}(v_row.organization_id, v_row.submitted_by)`],
    ],
  ],
  add_submission_checklist_at_review: [
    '20261001054306_backlog_3618_agent_checklist_templates.sql',
    [
      ['  SELECT ts.id, ts.organization_id, ts.status\n    INTO v_sub', '  SELECT ts.id, ts.organization_id, ts.status, ts.submitted_by\n    INTO v_sub'],
      ['NOT public.can_review_submission(v_sub.organization_id)', `NOT ${PRED}(v_sub.organization_id, v_sub.submitted_by)`],
    ],
  ],
  remove_submission_checklist_at_review: [
    '20261031230000_backlog_3968_checklist_text_links.sql',
    [
      ['  SELECT ts.id AS rm_sub_id, ts.organization_id, ts.status\n    INTO v_rm', '  SELECT ts.id AS rm_sub_id, ts.organization_id, ts.status, ts.submitted_by\n    INTO v_rm'],
      ['NOT public.can_review_submission(v_rm.organization_id)', `NOT ${PRED}(v_rm.organization_id, v_rm.submitted_by)`],
    ],
  ],
  restore_submission_checklist_at_review: [
    '20260929120000_backlog_3607_checklist_add_remove.sql',
    [['NOT public.can_review_submission(v_rs.organization_id)', `NOT ${PRED}(v_rs.organization_id, v_rs.submitted_by)`]],
  ],
};

/** the body of the LAST definition of public.<fn> in a text, quoted with $$ or $fn$ */
function lastBody(text: string, fn: string): string {
  const i = text.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
  if (i < 0) return '';
  const m = /AS (\$\$|\$fn\$)\n/.exec(text.slice(i));
  if (!m) return '';
  const a = i + m.index + m[0].length - 1;
  const end = text.indexOf(`\n${m[1]};\n`, a);
  return text.slice(a, end + 1);
}
const once = (t: string, a: string, b: string) => (t.split(a).length === 2 ? t.replace(a, b) : `EDIT-MISSED ${a}`);
const noComments = (t: string) => t.replace(/--[^\n]*/g, '');
const policy = (t: string, name: string) => {
  const i = t.indexOf(`ALTER POLICY ${name} `);
  return i < 0 ? '' : t.slice(i, t.indexOf(';\n', i) + 2);
};
const OLD_SELECT = 'public.can_review_submission(organization_id))';
const ROLE_LIST = "ARRAY['broker'::character varying, 'admin'::character varying]";
const REPORT_ARM = "    OR (SELECT public.report_my_access('submissions')) IS NOT NULL\n";

/** every rule, as one list of problems (empty = all hold): the edit controls below run it on edited copies */
function problems(mig: string, rb: string): string[] {
  const out: string[] = [];
  const body = noComments(mig);
  for (const [fn, [src, edits]] of Object.entries(FUNCS)) {
    const old = lastBody(read(`supabase/migrations/${src}`), fn);
    const want = edits.reduce((b, [a, c]) => once(b, a, c), old);
    const got = lastBody(mig, fn);
    if (!old || want.includes('EDIT-MISSED')) out.push(`${fn}: source moved`);
    if (got !== want) out.push(`${fn}: not the last definition with exactly the declared edits`);
    if (got.split(`${PRED}(`).length !== 2 || got.includes('public.can_review_submission(')) out.push(`${fn}: gate`);
    if (lastBody(rb, fn) !== old) out.push(`${fn}: rollback does not restore the old body`);
  }
  const created = [...mig.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(/g)].map((m) => m[1]).sort();
  if (created.join() !== Object.keys(FUNCS).sort().join()) out.push(`creates ${created.join()}`);
  const upd = policy(mig, 'transaction_submissions_update_public');
  if (upd.split(`AND ${PRED}(organization_id, submitted_by))`).length !== 3) out.push('update: predicate not ANDed into both arms');
  if (upd.split(ROLE_LIST).length !== 3 || upd.includes('it_admin')) out.push('update: role list not kept (IT admins must not approve)');
  if (!upd.includes('  WITH CHECK (')) out.push('update: WITH CHECK missing');
  // apart from the predicate the policy is the 4019 text, word for word (no own-submission case beside the role list)
  const upd4019 = policy(read('supabase/migrations/20261020220000_backlog_4019_auto_renew.sql'), 'transaction_submissions_update_public');
  if (!upd4019 || upd.split(`(NOT public.org_billing_service_off(organization_id))\n        AND ${PRED}(organization_id, submitted_by))`).join('(NOT public.org_billing_service_off(organization_id)))') !== upd4019)
    out.push('update: more than the predicate changed');
  const sel = policy(mig, 'transaction_submissions_select_public');
  if (!sel.includes('USING (submitted_by = (SELECT auth.uid())') || !sel.includes(`OR ${PRED}(organization_id, submitted_by));`)) out.push('select: own + predicate');
  const att = policy(mig, 'submission_attempts_select');
  if (!att.includes(REPORT_ARM) || !att.includes(`    OR ${PRED}(organization_id, user_id)\n`)) out.push('attempts: arms');
  const alters = body.match(/^ALTER POLICY [^\n]*/gm) ?? [];
  if (alters.length !== 3 || alters.some((a) => a.includes(' TO '))) out.push('policies: three expression changes only, no role change');
  for (const w of ['GRANT ', 'REVOKE ', 'DROP ', 'CREATE POLICY', 'CREATE TABLE', '_cloud_todo_apply_op', '_mcp_todo_call', 'FUNCTION public.can_review_submission(',
    'FUNCTION public.broker_report_scope(', 'FUNCTION public.org_report_scope(', 'FUNCTION public.broker_report_submissions_rows_multi(']) {
    if (body.replace(/\$fn\$[\s\S]*?\$fn\$/g, '').includes(w)) out.push(`names ${w.trim()}`);
  }
  if (body.lastIndexOf('\n$fn$;\n') > body.indexOf('ALTER POLICY')) out.push('policies are not last');
  if (!mig.includes("'ledger 20261230100000 present'")) out.push('pre-check: P1 not required');
  // BACKLOG-4276 q30 (20261229100000) replaced broker_report_submissions_rows_multi: its body is pinned, never the old one
  if (mig.includes("'08ea53083ce7d6f57a3a735617fcb4ef'") || (mig.match(/'c1dc3b9ccb70ddb66a75aa7bd92697ae'/g) ?? []).length !== 2)
    out.push('rows_multi not pinned at the q30 body c1dc3b9c (pre- and post-check)');
  if (!rb.includes(`USING (submitted_by = (SELECT auth.uid())\n         OR ${OLD_SELECT};`)) out.push('rollback: select policy not restored');
  if (rb.includes(`AND ${PRED}(`) || !rb.includes(`    OR can_review_submission(organization_id)\n`)) out.push('rollback: policies not restored');
  if (/CASCADE|DROP /.test(noComments(rb))) out.push('rollback: DROP / CASCADE');
  return out;
}

describe('BACKLOG-4293 P2 migration 20261230110000', () => {
  it('holds every rule', () => {
    expect(problems(MIG, RB)).toEqual([]);
  });

  it('lies inside the reserved range and needs P1', () => {
    expect(V >= '20261230100000' && V <= '20261230190000').toBe(true);
    expect(MIG).toContain("SET LOCAL lock_timeout = '3s';");
  });

  // edit controls: each copy breaks one rule; the rule list must name it
  const controls: [string, string, string, string][] = [
    ['the predicate dropped from WITH CHECK', 'mig', `        AND (NOT public.org_billing_service_off(organization_id))\n        AND ${PRED}(organization_id, submitted_by))\n  );`,
      '        AND (NOT public.org_billing_service_off(organization_id)))\n  );'],
    ['the role list replaced by the predicate', 'mig', "AND ((reviewer_using.role)::text = ANY ((ARRAY['broker'::character varying, 'admin'::character varying])::text[]))", 'AND true'],
    ['it_admin added', 'mig', "ARRAY['broker'::character varying, 'admin'::character varying])::text[]))\n             AND public.member_status_grants_access((reviewer_check",
      "ARRAY['broker'::character varying, 'admin'::character varying, 'it_admin'::character varying])::text[]))\n             AND public.member_status_grants_access((reviewer_check"],
    ['the own case beside the role list', 'mig', '        AND (organization_id IN (\n          SELECT reviewer_check.organization_id', '        AND (submitted_by = (SELECT auth.uid()) OR organization_id IN (\n          SELECT reviewer_check.organization_id'],
    ['the select policy re-targeted', 'mig', 'ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions\n',
      'ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions TO public\n'],
    ['the report arm dropped', 'mig', REPORT_ARM, ''],
    ['a gate left organization-wide', 'mig', `NOT ${PRED}(v_sub.organization_id, v_sub.submitted_by)`, 'NOT public.can_review_submission(v_sub.organization_id)'],
    ['the tick passing the caller as submitter', 'mig', `${PRED}(v_row.organization_id, v_row.submitted_by)`, `${PRED}(v_row.organization_id, v_uid)`],
    ['the guard left organization-wide', 'mig', `IF NOT ${PRED}(OLD.organization_id, OLD.submitted_by) THEN`, 'IF NOT public.can_review_submission(OLD.organization_id) THEN'],
    ['a grant added', 'mig', "SET LOCAL lock_timeout = '3s';\n", "SET LOCAL lock_timeout = '3s';\nGRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO anon;\n"],
    ['the rollback keeps the narrowed list', 'rb', `USING (submitted_by = (SELECT auth.uid())\n         OR ${OLD_SELECT};`, `USING (submitted_by = (SELECT auth.uid())\n         OR ${PRED}(organization_id, submitted_by));`],
  ];
  it.each(controls)('edit control: %s goes red', (_what, which, from, to) => {
    const src = which === 'mig' ? MIG : RB;
    expect(src.split(from).length).toBe(2);
    const edited = src.replace(from, to);
    expect(edited).not.toBe(src);
    expect(problems(which === 'mig' ? edited : MIG, which === 'rb' ? edited : RB).length).toBeGreaterThan(0);
  });
});
