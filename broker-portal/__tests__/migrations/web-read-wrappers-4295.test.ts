/**
 * BACKLOG-4295 PR-1: migration 20261231100000, the four web_ read wrappers for the portal's My deals pages. Text checks
 * on the generated files (supabase/tests/backlog-4295/gen.py writes them; `gen.py check` and `selftest` run in CI). The
 * runtime controls are the rolled-back harness calls harness-4295-*.sql (written, not sent).
 *
 * Rules: EXECUTE revoked from PUBLIC, anon, authenticated, service_role, then granted to authenticated only; VOLATILE
 * SECURITY DEFINER with an empty search_path; the owner is auth.uid() (no claim set, no owner parameter); refusals in the
 * order signed in, support session, entitlement, input, budget; the reader frame returned unchanged; needs-review
 * messages listed by default; the message readers always called with p_files false; no existing function redefined.
 */

import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const normalise = (text: string): string => text.replace(/\r\n?/g, '\n');
const read = (p: string) => normalise(readFileSync(join(REPO, p), 'utf8'));
const V = '20261231100000';
const MIG_PATH = `supabase/migrations/${V}_backlog_4295_web_read_wrappers.sql`;
const MIG = read(MIG_PATH);
const RB = read(`supabase/tests/backlog-4295/rollback-${V}.sql`);

const FNS: Record<string, { sig: string; readers: string[] }> = {
  web_list_deals: { sig: 'text, text, integer, text', readers: ['_mcp_r_list_deals'] },
  web_get_deal: { sig: 'text, text', readers: ['_mcp_r_get_deal', '_mcp_r_deal_checklists'] },
  web_list_deal_messages: { sig: 'text, text, text, integer, text', readers: ['_mcp_r_list_deal_messages'] },
  web_get_message: { sig: 'text, integer', readers: ['_mcp_r_get_message'] },
};

/** the CREATE statement of public.<fn>, through its closing $fn$; line, plus the REVOKE / GRANT lines right after it */
function stmt(text: string, fn: string): string {
  const i = text.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
  if (i < 0) return '';
  const end = text.indexOf('\n$fn$;\n', i) + 7;
  let out = text.slice(i, end);
  for (const line of text.slice(end).split('\n')) {
    if (line.startsWith('REVOKE ') || line.startsWith('GRANT ')) out += `${line}\n`;
    else break;
  }
  return out;
}
const grantsOf = (s: string) => s.split('\n').filter((l) => l.startsWith('REVOKE ') || l.startsWith('GRANT '));

const GUARDS = [
  "  IF v_uid IS NULL THEN\n    RETURN public._mcp_refuse('not_signed_in');",
  "  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN",
  "  IF public.cloud_autosave_entitled() IS NOT TRUE THEN",
  "    RETURN public._mcp_refuse('invalid_input');",
  "  v_b := public._mcp_bump('web_read_min:' || v_uid::text, interval '1 minute', 120);",
  "    v_b := public._mcp_bump('web_read_day:' || v_uid::text, interval '1 day', 10000);",
  "      PERFORM set_config('transaction_read_only', 'on', true);",
];

/** every rule below, as one list of problems (empty = all hold): the mutation controls run it on edited copies */
function wrapperProblems(fn: string, s: string): string[] {
  const out: string[] = [];
  if (!s) return [`${fn}: missing`];
  const { sig, readers } = FNS[fn];
  if (s.split('\n')[1] !== "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$") {
    out.push(`${fn}: not VOLATILE SECURITY DEFINER with an empty search_path`);
  }
  const want = [
    `REVOKE ALL ON FUNCTION public.${fn}(${sig}) FROM PUBLIC, anon, authenticated, service_role;`,
    `GRANT EXECUTE ON FUNCTION public.${fn}(${sig}) TO authenticated;`,
  ];
  if (grantsOf(s).join('\n') !== want.join('\n')) out.push(`${fn}: grants ${grantsOf(s).join(' | ')}`);
  if (!s.includes('  v_uid uuid := auth.uid();\n')) out.push(`${fn}: the owner is not auth.uid()`);
  if (/request\.jwt/.test(s)) out.push(`${fn}: sets a JWT claim`);
  const params = s.slice(s.indexOf('(') + 1, s.indexOf(')'));
  if (/owner|user/.test(params)) out.push(`${fn}: a parameter names an owner or user`);
  let at = -1;
  for (const g of GUARDS) {
    const i = s.indexOf(g);
    if (i < 0) out.push(`${fn}: missing ${g.trim().slice(0, 60)}`);
    else if (i < at) out.push(`${fn}: out of order ${g.trim().slice(0, 60)}`);
    else at = i;
  }
  for (const r of readers) {
    const i = s.indexOf(`:= public.${r}(`) >= 0 ? s.indexOf(`:= public.${r}(`) : s.indexOf(`ELSE public.${r}(`);
    if (i < 0) out.push(`${fn}: does not call ${r}`);
    else if (i < at) out.push(`${fn}: ${r} called before the guards`);
  }
  if (fn === 'web_list_deal_messages' || fn === 'web_get_message') {
    const calls = [...s.matchAll(/:= public\._mcp_r_(?:list_deal_messages|get_message)\(([\s\S]*?)\);/g)].map((m) => m[1]);
    if (calls.length !== 1 || !/,\s*false$/.test(calls[0])) out.push(`${fn}: the reader is not called with p_files false`);
  }
  if ((s.match(/RETURN jsonb_build_object\('ok', true, 'result', v_res\);/g) ?? []).length !== 1) {
    out.push(`${fn}: the reader frame is not returned unchanged`);
  }
  if (/\b(INSERT|UPDATE|DELETE)\b|_mcp_enter|_mcp_finish|mcp_message_reads|call_user:/.test(s)) out.push(`${fn}: writes or logs`);
  return out;
}

describe('BACKLOG-4295 PR-1 migration 20261231100000 (web read wrappers)', () => {
  it('is the only file with its version and starts with lock_timeout', () => {
    expect(readdirSync(join(REPO, 'supabase/migrations')).filter((f) => f.startsWith(V))).toEqual([MIG_PATH.split('/').pop()]);
    expect(MIG.split('\nDO $pre4295w1$')[0]).toContain("\nSET LOCAL lock_timeout = '3s';\n");
  });

  it('creates exactly the four wrappers and grants nothing else', () => {
    const created = [...MIG.matchAll(/^CREATE OR REPLACE FUNCTION public\.(\w+)\(/gm)].map((m) => m[1]);
    expect(created).toEqual(Object.keys(FNS));
    expect(MIG.split('\n').filter((l) => l.startsWith('GRANT '))).toHaveLength(4);
  });

  it.each(Object.keys(FNS))('%s: definer, grants, owner from the JWT, guards in order, frame unchanged', (fn) => {
    expect(wrapperProblems(fn, stmt(MIG, fn))).toEqual([]);
  });

  it('lists needs-review messages by default (q18 labels)', () => {
    expect(stmt(MIG, 'web_list_deal_messages')).toContain("p_review IS NOT DISTINCT FROM 'linked_only'");
  });

  it('calls and pins the message readers with the signatures the earlier migrations leave', () => {
    const files = readdirSync(join(REPO, 'supabase/migrations')).filter((f) => f.endsWith('.sql') && f < `${V}_`).sort();
    for (const [reader, sig] of [
      ['_mcp_r_list_deal_messages', 'uuid,text,boolean,integer,timestamptz,uuid,boolean'],
      ['_mcp_r_get_message', 'uuid,integer,boolean'],
    ]) {
      const defs = files.flatMap((f) => [
        ...read(`supabase/migrations/${f}`).matchAll(new RegExp(`^CREATE OR REPLACE FUNCTION public\\.${reader}\\(([^)]*)\\)[\\s\\S]*?\\bAS (\\$\\w*\\$)([\\s\\S]*?)\\2`, 'gm')),
      ]);
      const last = defs[defs.length - 1];
      expect(last[1].split(',').map((p) => p.trim().split(/\s+/)[1]).join(',')).toBe(sig);
      const md5 = createHash('md5').update(last[3], 'utf8').digest('hex');
      expect(MIG).toContain(`('public.${reader}(${sig})', '${md5}')`);
      expect(MIG).toContain(`public._mcp_reader_ok('public.${reader}(${sig})'::regprocedure)`);
    }
  });

  it('redefines no function an earlier migration defines', () => {
    const earlier = readdirSync(join(REPO, 'supabase/migrations')).filter((f) => f.endsWith('.sql') && f < `${V}_`);
    const defined = new Set<string>();
    for (const f of earlier) {
      for (const m of read(`supabase/migrations/${f}`).matchAll(/CREATE (?:OR REPLACE )?FUNCTION public\.(\w+)\(/g)) defined.add(m[1]);
    }
    const mine = [...MIG.matchAll(/^CREATE OR REPLACE FUNCTION public\.(\w+)\(/gm)].map((m) => m[1]);
    expect(mine.filter((f) => defined.has(f))).toEqual([]);
  });

  it('the rollback drops the four after its pre-check', () => {
    for (const [fn, { sig }] of Object.entries(FNS)) {
      const drop = `DROP FUNCTION public.${fn}(${sig});`;
      expect(RB).toContain(drop);
      expect(RB.indexOf('$pre4295w1rb$;')).toBeLessThan(RB.indexOf(drop));
    }
  });

  // mutation controls: each likely wrong build, applied to a copy of the generated statement, must be red
  const MUTANTS: Array<[string, string, string, string]> = [
    ['owner from the request', 'web_get_deal', '      v_deal := public._mcp_r_get_deal(',
      "      PERFORM set_config('request.jwt.claim.sub', p_deal_id, true);\n      v_deal := public._mcp_r_get_deal("],
    ['owner as a parameter', 'web_get_message', 'web_get_message(p_message_id text, p_part integer)', 'web_get_message(p_message_id text, p_part integer, p_owner uuid)'],
    ['entitlement missing', 'web_list_deals', "  IF public.cloud_autosave_entitled() IS NOT TRUE THEN", '  IF false THEN'],
    ['support session allowed', 'web_list_deal_messages', '  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN', '  IF false THEN'],
    ['labels dropped', 'web_get_message', "'result', v_res);", "'result', v_res #- '{message,deals}');"],
    ['grant to anon', 'web_get_deal', 'TO authenticated;\n', 'TO authenticated, anon;\n'],
    ['security invoker', 'web_list_deals', 'VOLATILE SECURITY DEFINER', 'VOLATILE SECURITY INVOKER'],
    ['the AI connection bucket', 'web_get_deal', "'web_read_min:'", "'call_user:'"],
    ['files opened in the list', 'web_list_deal_messages', 'v_key, v_id, false);', 'v_key, v_id, true);'],
    ['files opened in one message', 'web_get_message', 'coalesce(p_part, 1), false);', 'coalesce(p_part, 1), true);'],
  ];
  it.each(MUTANTS)('mutation control: %s goes red', (_what, fn, from, to) => {
    const s = stmt(MIG, fn);
    expect(s.split(from)).toHaveLength(2); // the mutation applies exactly once
    expect(wrapperProblems(fn, s.replace(from, to)).length).toBeGreaterThan(0);
  });
});
