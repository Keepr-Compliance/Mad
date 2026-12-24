/**
 * BACKLOG-4297 P1: migration 20270101100000, the brokerage switch for AI app connections (foundation). Text checks on
 * the generated files (supabase/tests/backlog-4297/gen.py writes them; `gen.py check` and `selftest` run in CI). The
 * runtime controls are the rolled-back harness calls in supabase/tests/backlog-4297 (written, not sent).
 *
 * Rules: ADDS objects only (no existing function, table or policy is created, replaced, altered or dropped); every
 * function REVOKE ALL from PUBLIC, anon, authenticated, service_role, then EXECUTE only to its callers (setter and
 * reader: authenticated; predicate: nobody); both tables REVOKE ALL (TRUNCATE included) with row security on; the
 * setter and reader are SECURITY DEFINER with an empty search_path and refuse a NULL auth.uid(), a support session and
 * anyone who is not an active admin or IT admin of that brokerage, before the table is touched; the predicate reads its
 * argument only, never auth.uid(), and a missing row means on.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const normalise = (text: string): string => text.replace(/\r\n?/g, '\n');
const read = (p: string) => normalise(readFileSync(join(REPO, p), 'utf8'));
const V = '20270101100000';
const MIG_PATH = `supabase/migrations/${V}_backlog_4297_ai_connections_switch.sql`;
const MIG = read(MIG_PATH);
const RB = read(`supabase/tests/backlog-4297/rollback-${V}.sql`);
const NEW_FUNCS = ['ai_connections_allowed', 'get_org_ai_connections', 'set_org_ai_connections'];
const NEW_TABLES = ['org_ai_connection_settings', 'org_ai_connection_settings_audit'];

/** the CREATE statement of public.<fn>, through its closing $fn$; line, plus the REVOKE / GRANT lines right after it */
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
const body = (s: string) => s.slice(s.indexOf('$fn$') + 4, s.lastIndexOf('$fn$'));
const grantsOf = (s: string) => s.split('\n').filter((l) => l.startsWith('REVOKE ') || l.startsWith('GRANT '));
function memberCheck(s: string): string {
  const a = s.indexOf('  IF NOT EXISTS (SELECT 1\n');
  const endMark = "    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n  END IF;\n";
  const b = s.indexOf(endMark, a);
  if (a < 0 || b < 0) return '';
  return s.slice(a, b + endMark.length);
}

/** the caller check's WHERE condition split on top-level AND; null when there is none. An OR anywhere, or any
 *  parenthesis inside the condition, is returned as one term so the comparison below fails. */
const CALLER_TERMS = [
  "m.license_status = 'active'",
  "m.organization_id = p_org",
  "m.role IN ('admin', 'it_admin')",
  'm.user_id = v_uid',
  'o.personal_owner_user_id IS NULL',
];
function callerTerms(check: string): string[] | null {
  const m = check.match(/\bWHERE\b([\s\S]*?)\) THEN\b/);
  if (!m) return null;
  const cond = m[1].replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/\s+/g, ' ').trim();
  if (/\bOR\b/i.test(cond)) return [`OR in: ${cond}`];
  const terms: string[] = [];
  let depth = 0;
  let cur = '';
  for (const word of cond.split(' ')) {
    if (depth === 0 && /^AND$/i.test(word)) {
      terms.push(cur.trim());
      cur = '';
      continue;
    }
    depth += (word.match(/\(/g) ?? []).length - (word.match(/\)/g) ?? []).length;
    cur += ` ${word}`;
  }
  terms.push(cur.trim());
  return terms.sort();
}

/** comments removed, whitespace collapsed */
const normaliseSql = (t: string) => t.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/--[^\n]*/g, ' ').replace(/\s+/g, ' ').trim();
/** the caller-check block of the setter and the reader, normalised: the plain table reference with its alias in FROM,
 *  one JOIN, the five AND terms, the not_allowed refusal */
const CALLER_CHECK =
  'IF NOT EXISTS (SELECT 1 FROM public.organization_members m JOIN public.organizations o ON o.id = m.organization_id ' +
  "WHERE m.organization_id = p_org AND m.user_id = v_uid AND m.role IN ('admin', 'it_admin') AND m.license_status = 'active' " +
  "AND o.personal_owner_user_id IS NULL) THEN RETURN jsonb_build_object('ok', false, 'error', 'not_allowed'); END IF;";

/** function and table names that earlier migrations already write */
function earlierNames(): { fns: Set<string>; tabs: Set<string> } {
  const fns = new Set<string>();
  const tabs = new Set<string>();
  for (const f of readdirSync(join(REPO, 'supabase', 'migrations')).sort()) {
    if (!f.endsWith('.sql') || f.slice(0, 14) >= V) continue;
    const t = read(`supabase/migrations/${f}`);
    for (const m of t.matchAll(/FUNCTION\s+(?:public\.)?"?([a-z_0-9]+)"?\s*\(/gi)) fns.add(m[1].toLowerCase());
    for (const m of t.matchAll(/CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:public\.)?"?([a-z_0-9]+)/gi)) tabs.add(m[1].toLowerCase());
  }
  return { fns, tabs };
}
const EARLIER = earlierNames();

/** every rule, as one list of problems (empty = all hold): the mutation controls below run it on edited copies */
function problems(mig: string, rb: string): string[] {
  const out: string[] = [];
  const made = [...mig.matchAll(/CREATE OR REPLACE FUNCTION public\.([a-z_0-9]+)\(/g)].map((m) => m[1]).sort();
  if (made.join() !== NEW_FUNCS.join()) out.push(`creates functions ${made.join()}`);
  const madeTabs = [...mig.matchAll(/CREATE TABLE public\.([a-z_0-9]+) /g)].map((m) => m[1]).sort();
  if (madeTabs.join() !== NEW_TABLES.join()) out.push(`creates tables ${madeTabs.join()}`);
  for (const n of NEW_FUNCS) if (EARLIER.fns.has(n)) out.push(`${n} already written by an earlier migration`);
  for (const n of NEW_TABLES) if (EARLIER.tabs.has(n)) out.push(`table ${n} already exists in an earlier migration`);
  for (const m of mig.matchAll(/^\s*(ALTER\s+TABLE|ALTER\s+FUNCTION|DROP\s+\w+|CREATE\s+(?:OR\s+REPLACE\s+)?(?:POLICY|TRIGGER|VIEW|RULE))\s+([^\s;]+)/gim)) {
    const target = m[2].replace('public.', '');
    if (!(/^ALTER\s+TABLE/i.test(m[1]) && NEW_TABLES.includes(target))) out.push(`${m[1]} ${m[2]}: changes an object this run may not change`);
  }
  for (const t of NEW_TABLES) {
    if (!mig.includes(`REVOKE ALL ON TABLE public.${t} FROM PUBLIC, anon, authenticated, service_role;`)) out.push(`${t}: privileges not revoked`);
    if (!mig.includes(`ALTER TABLE public.${t} ENABLE ROW LEVEL SECURITY;`)) out.push(`${t}: row security off`);
  }
  if (/GRANT\s+[^;]*\bON\s+TABLE\b/i.test(mig)) out.push('a GRANT on a table');

  const want: Record<string, string[]> = {
    ai_connections_allowed: ['REVOKE ALL ON FUNCTION public.ai_connections_allowed(uuid) FROM PUBLIC, anon, authenticated, service_role;'],
    set_org_ai_connections: [
      'REVOKE ALL ON FUNCTION public.set_org_ai_connections(uuid, boolean) FROM PUBLIC, anon, authenticated, service_role;',
      'GRANT EXECUTE ON FUNCTION public.set_org_ai_connections(uuid, boolean) TO authenticated;',
    ],
    get_org_ai_connections: [
      'REVOKE ALL ON FUNCTION public.get_org_ai_connections(uuid) FROM PUBLIC, anon, authenticated, service_role;',
      'GRANT EXECUTE ON FUNCTION public.get_org_ai_connections(uuid) TO authenticated;',
    ],
  };
  for (const fn of NEW_FUNCS) {
    const s = stmt(mig, fn);
    if (grantsOf(s).join('\n') !== want[fn].join('\n')) out.push(`${fn} grants: ${grantsOf(s).join(' | ')}`);
  }
  const allMigGrants = mig.split('\n').filter((l) => l.startsWith('GRANT '));
  if (allMigGrants.length !== 2) out.push(`${allMigGrants.length} GRANT lines, expected 2`);

  // the predicate
  const a = stmt(mig, 'ai_connections_allowed');
  if (!/LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS \$fn\$/.test(a)) out.push('predicate: not a SECURITY INVOKER sql function with an empty search_path');
  if (/auth\./.test(body(a))) out.push('predicate: reads auth.* (it must answer for its argument only)');
  // the whole answer is "a person, AND no off row": nothing may be OR-ed in front of or around it
  if (!/^\n  SELECT p_user IS NOT NULL\s+\/\*ALLOW:person\*\/\n     AND NOT EXISTS \(\n/.test(body(a)) || /\bOR\b/.test(body(a)))
    out.push('predicate: not exactly "p_user IS NOT NULL AND NOT EXISTS (an off row)"');
  if (!/NOT EXISTS \(/.test(body(a)) || !/JOIN public\.org_ai_connection_settings s ON/.test(body(a)) || /LEFT JOIN/.test(body(a)))
    out.push('predicate: a missing row is not read as on (an off row must be required to refuse)');
  if (!/s\.connections_enabled IS FALSE\)/.test(body(a))) out.push('predicate: does not refuse on an off row');
  if (/license_status|m\.role/.test(body(a))) out.push('predicate: filters members by role or license status (every membership counts)');
  if (!/o\.personal_owner_user_id IS NULL/.test(body(a))) out.push('predicate: personal organizations count');

  // setter and reader
  const check = memberCheck(stmt(mig, 'set_org_ai_connections'));
  if (!check.includes("AND m.role IN ('admin', 'it_admin')") || !check.includes("AND m.license_status = 'active'")
      || !check.includes('AND m.user_id = v_uid') || !check.includes('WHERE m.organization_id = p_org')
      || !check.includes('AND o.personal_owner_user_id IS NULL'))
    out.push('setter: the member check is not an active admin or IT admin of that brokerage');
  // SR review b1693a88 S1: the caller check, parsed. Its WHERE condition must be exactly these five terms joined by AND,
  // with no OR anywhere (an OR widens it: "AND m.user_id = v_uid OR m.user_id = v_uid AND m.role = 'it_admin'" lets an IT
  // admin of any brokerage through, and every term still appears in the text)
  // SR delta dfb42fa8: the WHOLE caller-check block, FROM and JOIN included, pinned as normalised text (a subquery in
  // the FROM that relabels every membership as p_org keeps every WHERE term and still lets any admin through)
  for (const fn of ['set_org_ai_connections', 'get_org_ai_connections']) {
    const s = stmt(mig, fn);
    if (s.split('  IF NOT EXISTS (SELECT 1\n').length - 1 !== 1) out.push(`${fn}: not exactly one caller-check block`);
    const got = normaliseSql(memberCheck(s));
    if (got !== CALLER_CHECK) out.push(`${fn}: the caller-check block is not the pinned text: ${got}`);
  }
  for (const fn of ['set_org_ai_connections', 'get_org_ai_connections']) {
    const terms = callerTerms(memberCheck(stmt(mig, fn)));
    if (terms === null) out.push(`${fn}: the caller check has no WHERE ... ) THEN condition`);
    else if (terms.join(' | ') !== CALLER_TERMS.join(' | ')) out.push(`${fn}: the caller check is not exactly ${CALLER_TERMS.join(' AND ')}: ${terms.join(' | ')}`);
  }
  for (const fn of ['set_org_ai_connections', 'get_org_ai_connections']) {
    const s = stmt(mig, fn);
    if (!/SECURITY DEFINER SET search_path = '' AS \$fn\$/.test(s)) out.push(`${fn}: not SECURITY DEFINER with an empty search_path`);
    if (memberCheck(s) !== check || !check) out.push(`${fn}: the member check is not the shared block`);
    const at = (needle: string) => s.indexOf(needle);
    const order = [
      at('  IF v_uid IS NULL THEN\n'),
      at('  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN'),
      at('  IF p_org IS NULL'),
      at('  IF NOT EXISTS (SELECT 1\n'),
      at('public.org_ai_connection_settings '),
    ];
    if (order.some((x) => x < 0) || order.join() !== [...order].sort((x, y) => x - y).join()) out.push(`${fn}: a refusal is missing or runs after the table is read`);
  }
  if (!stmt(mig, 'get_org_ai_connections').includes("'connections_enabled', coalesce(v_on, true)")) out.push('reader: a missing row is not read as on');
  if (!/connections_enabled boolean NOT NULL DEFAULT true/.test(mig)) out.push('table: the default is not on');

  // rollback
const at = (x: string) => rb.indexOf(x);
  const order = [
    'LOCK TABLE public.organizations, auth.users, public.org_ai_connection_settings, public.org_ai_connection_settings_audit IN ACCESS EXCLUSIVE MODE;',
    'v_off := (SELECT count(*) FROM public.org_ai_connection_settings s WHERE s.connections_enabled IS FALSE);',
    'IF v_off > 0 AND v_ack IS NULL THEN',
    'ELSIF v_ack IS NOT NULL AND v_ack IS DISTINCT FROM v_off::text THEN',
    'INSERT INTO public._rollback_4297_ai_connection_settings (',
    'INSERT INTO public._rollback_4297_ai_connection_settings_audit (',
    'DROP TABLE public.org_ai_connection_settings_audit;',
  ].map(at);
  if (order.some((n, k) => n < 0 || (k > 0 && n < order[k - 1]))) out.push('rollback: lock, count, acknowledgement, copy, drop are not all there in that order');
  for (const t of ['_rollback_4297_ai_connection_settings', '_rollback_4297_ai_connection_settings_audit'])
    if (!rb.includes(`REVOKE ALL ON TABLE public.${t} FROM PUBLIC, anon, authenticated, service_role;`) || !rb.includes(`ALTER TABLE public.${t} ENABLE ROW LEVEL SECURITY;`) || /^GRANT /m.test(rb))
      out.push(`rollback: ${t} is not private`);
  if (!rb.includes('p.prosrc ~ \'(ai_connections_allowed|org_ai_connection_settings)\'')) out.push('rollback: does not refuse while another function names the predicate');
  if (rb.indexOf('$pre4297p1rb$;') < 0 || rb.indexOf('DROP FUNCTION public.get_org_ai_connections(uuid);') < rb.indexOf('$pre4297p1rb$;'))
    out.push('rollback: drops before its pre-check');
  return out;
}

describe('BACKLOG-4297 P1 migration 20270101100000 (AI app connections switch)', () => {
  it('holds every rule', () => {
    expect(problems(MIG, RB)).toEqual([]);
  });

  it('the apply file is the migration unchanged, then exactly one ledger row', () => {
    const apply = read(`supabase/tests/backlog-4297/apply-${V}.sql`);
    expect(apply).toContain(MIG);
    expect(apply.match(/INSERT INTO supabase_migrations\.schema_migrations/g)).toHaveLength(1);
    expect(apply).toContain(`VALUES ('${V}', 'backlog_4297_ai_connections_switch', ARRAY[]::text[]);`);
  });

  it('the version is inside the range claimed for BACKLOG-4297 and no other migration uses it', () => {
    expect(V >= '20270101100000' && V <= '20270101190000').toBe(true);
    const same = readdirSync(join(REPO, 'supabase', 'migrations')).filter((f) => f.startsWith(V));
    expect(same).toEqual([`${V}_backlog_4297_ai_connections_switch.sql`]);
  });

  // Mutation controls: each edit must apply (asserted) and must turn the rules red.
  const controls: Array<[string, 'mig' | 'mig2' | 'rb', string, string]> = [
    ['the predicate answers true always', 'mig', '  SELECT p_user IS NOT NULL ', '  SELECT true OR p_user IS NOT NULL '],
    ['the predicate reads auth.uid()', 'mig', 'WHERE m.user_id = p_user ', 'WHERE m.user_id = auth.uid() '],
    ['the default flipped in the predicate (no row = off)', 'mig', '         JOIN public.org_ai_connection_settings s ON', '         LEFT JOIN public.org_ai_connection_settings s ON'],
    ['the default flipped in the reader', 'mig', "coalesce(v_on, true)", "coalesce(v_on, false)"],
    ['the default flipped in the table', 'mig', 'connections_enabled boolean NOT NULL DEFAULT true', 'connections_enabled boolean NOT NULL DEFAULT false'],
    ['the predicate counts active members only', 'mig', '          AND o.personal_owner_user_id IS NULL ', "          AND m.license_status = 'active' AND o.personal_owner_user_id IS NULL "],
    ['the setter caller check dropped', 'mig', "                    AND m.role IN ('admin', 'it_admin')                                          /*SET:role*/\n                    AND m.license_status = 'active'                                              /*SET:active*/\n                    AND o.personal_owner_user_id IS NULL) THEN                                   /*SET:brokerage*/\n    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n  END IF;\n  -- create", "                    AND true) THEN\n    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');\n  END IF;\n  -- create"],
    // SR review b1693a88 S1, the reviewer's exact text (setter and reader: both lines, so the shared-block rule alone holds)
    ['an IT admin of any brokerage passes the caller check (reviewer mutation, both statements)', 'mig2', 'AND m.user_id = v_uid ', "AND m.user_id = v_uid OR m.user_id = v_uid AND m.role = 'it_admin' "],
    // SR delta dfb42fa8, the reviewer's defeat of the WHERE parser (both statements): every membership relabelled as p_org
    ['the caller-check FROM replaced by a subquery that relabels every membership as p_org (both statements)', 'mig2',
     '                   FROM public.organization_members m\n                   JOIN public.organizations o ON o.id = m.organization_id\n                  WHERE m.organization_id = p_org',
     '                   FROM (SELECT p_org AS organization_id, x.user_id, x.role, x.license_status FROM public.organization_members x) m\n                   JOIN public.organizations o ON o.id = m.organization_id\n                  WHERE m.organization_id = p_org'],
    ['the setter support guard dropped', 'mig', "  END IF;\n  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                         /*SET:support*/\n    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');\n  END IF;\n  IF p_org IS NULL OR p_enabled IS NULL", "  END IF;\n  IF p_org IS NULL OR p_enabled IS NULL"],
    ['the predicate granted to authenticated', 'mig', 'FROM PUBLIC, anon, authenticated, service_role;\n\n-- ============================================================================ new: the switch\n', 'FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION public.ai_connections_allowed(uuid) TO authenticated;\n\n-- ============================================================================ new: the switch\n'],
    ['TRUNCATE granted on the switch table', 'mig', 'REVOKE ALL ON TABLE public.org_ai_connection_settings FROM PUBLIC, anon, authenticated, service_role;\n', 'REVOKE ALL ON TABLE public.org_ai_connection_settings FROM PUBLIC, anon, authenticated, service_role;\nGRANT TRUNCATE ON TABLE public.org_ai_connection_settings TO authenticated;\n'],
    ['an existing function replaced', 'mig', '-- ============================================================================ post-check\n', 'CREATE OR REPLACE FUNCTION public._mcp_enter(p bytea)\nRETURNS void LANGUAGE sql AS $fn$ SELECT 1 $fn$;\n-- ============================================================================ post-check\n'],
    ['an existing table altered', 'mig', '-- ============================================================================ post-check\n', 'ALTER TABLE public.org_ai_settings ADD COLUMN x boolean;\n-- ============================================================================ post-check\n'],
    ['the rollback off-row refusal dropped', 'rb', 'IF v_off > 0 AND v_ack IS NULL THEN', 'IF false THEN'],
    ['the rollback accepting any acknowledged number', 'rb', 'ELSIF v_ack IS NOT NULL AND v_ack IS DISTINCT FROM v_off::text THEN', 'ELSIF false THEN'],
    ['the rollback without its lock', 'rb', 'LOCK TABLE public.organizations, auth.users, public.org_ai_connection_settings, public.org_ai_connection_settings_audit IN ACCESS EXCLUSIVE MODE;', ''],
    ['a rollback holding table readable', 'rb', 'REVOKE ALL ON TABLE public._rollback_4297_ai_connection_settings FROM PUBLIC, anon, authenticated, service_role;', 'GRANT SELECT ON TABLE public._rollback_4297_ai_connection_settings TO authenticated;'],
  ];
  it.each(controls)('control: %s turns the rules red', (_what, where, from, to) => {
    const src = where === 'rb' ? RB : MIG;
    // the mutation applies exactly once ('mig2': exactly twice, in the setter and the reader)
    expect(src.split(from).length - 1).toBe(where === 'mig2' ? 2 : 1);
    const mutated = src.split(from).join(to);
    expect(mutated).not.toBe(src);
    const got = where === 'rb' ? problems(MIG, mutated) : problems(mutated, RB);
    expect(got.length).toBeGreaterThan(0);
  });
});
