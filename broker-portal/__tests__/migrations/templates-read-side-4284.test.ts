/**
 * BACKLOG-4284 PR-1 — migration 20261217100000 (checklist templates for AI apps, read side), read as text.
 *
 * Holds: the gate ships closed (approval-page version 3); the grants (revoke by default, then only the caller); the list
 * tool's gate order; the template-visibility rule lives in ONE function and the reader carries no copy of it; the
 * post-check pins equal the bodies in the file; the tool CHECK restates the whole earlier list plus the two names and
 * no later migration redefines it; the rollback file pins the same bodies. CI has no database: the behaviour is proven
 * by the rolled-back hosted-test calls in supabase/tests/backlog-4284 (build.py).
 */

import { createHash } from 'crypto';
import { readFileSync, readdirSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const V = '20261217100000';
const FILE = `supabase/migrations/${V}_backlog_4284_templates_read_side.sql`;
const ROLLBACK = `supabase/tests/backlog-4284/rollback-${V}.sql`;
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const SQL = read(FILE);
const md5 = (s: string): string => createHash('md5').update(s, 'utf8').digest('hex');

/** name -> [signature as REVOKE/GRANT write it, regprocedure text, body between the $fn$ quotes] */
function functions(sql: string): Map<string, { sig: string; body: string }> {
  const out = new Map<string, { sig: string; body: string }>();
  for (const m of sql.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(([\s\S]*?)\)\s*RETURNS[\s\S]*?\$fn\$([\s\S]*?)\$fn\$;/g)) {
    out.set(m[1], { sig: m[2], body: m[3] });
  }
  return out;
}
const FNS = functions(SQL);
const body = (n: string): string => {
  const f = FNS.get(n);
  if (!f) throw new Error(`no function ${n}`);
  return f.body;
};

const NEW: Record<string, { args: string; grant: string | null }> = {
  _mcp_pick_org_from: { args: 'jsonb', grant: null },
  _mcp_pick_org: { args: 'uuid', grant: null },
  _mcp_templates_min_notice: { args: '', grant: null },
  _mcp_conn_templates: { args: 'uuid', grant: null },
  _mcp_templates_org: { args: 'uuid', grant: 'mcp_reader' },
  _mcp_templates_visible: { args: 'uuid', grant: 'mcp_reader' },
  _mcp_r_list_templates: { args: 'boolean, integer, uuid', grant: 'postgres' },
  mcp_template_access: { args: 'text, bytea, text', grant: 'anon' },
  mcp_list_checklist_templates: { args: 'text, bytea, text, boolean, text', grant: 'anon' },
};

describe('BACKLOG-4284 PR-1: migration 20261217100000', () => {
  it('creates exactly the nine functions', () => {
    expect([...FNS.keys()].sort()).toEqual(Object.keys(NEW).sort());
  });

  it('the gate ships closed: the template tools need approval-page version 3', () => {
    expect(body('_mcp_templates_min_notice').trim()).toBe('SELECT 3');
    expect(body('_mcp_conn_templates')).toContain('c.notice_version >= public._mcp_templates_min_notice()');
    expect(SQL).toContain("('min notice is 3', public._mcp_templates_min_notice() = 3)");
    // the stored approval-page version is not changed here
    expect(SQL).not.toMatch(/UPDATE\s+public\.mcp_settings/i);
  });

  it('every function: REVOKE from the four roles, then GRANT only to its caller (full signature)', () => {
    for (const [n, { args, grant }] of Object.entries(NEW)) {
      expect(SQL).toContain(`REVOKE ALL ON FUNCTION public.${n}(${args}) FROM PUBLIC, anon, authenticated, service_role;`);
      const grants = [...SQL.matchAll(new RegExp(`GRANT EXECUTE ON FUNCTION public\\.${n}\\(([^)]*)\\) TO (\\w+);`, 'g'))].map((m) => `${m[1]}|${m[2]}`);
      expect(grants).toEqual(grant ? [`${args}|${grant}`] : []);
    }
    // the public wrappers check the portal secret first
    for (const n of ['mcp_template_access', 'mcp_list_checklist_templates']) {
      expect(body(n).indexOf('_mcp_secret_ok(p_secret)')).toBeGreaterThan(0);
      expect(body(n).indexOf('_mcp_secret_ok(p_secret)')).toBeLessThan(body(n).indexOf('mcp_tokens') < 0 ? Infinity : body(n).indexOf('mcp_tokens'));
    }
  });

  it('the list tool: secret, enter, write gate, version gate, arguments, then the reader', () => {
    const b = body('mcp_list_checklist_templates');
    const at = (s: string): number => {
      const i = b.indexOf(s);
      expect(i).toBeGreaterThanOrEqual(0);
      return i;
    };
    const order = [
      at('_mcp_secret_ok(p_secret)'),
      at("_mcp_enter(p_at_digest, p_resource, 'list_checklist_templates')"),
      at('_mcp_conn_can_write(g.connection_id) IS NOT TRUE'),
      at('_mcp_conn_templates(g.connection_id) IS NOT TRUE'),
      at('/*ARG:cursor*/'),
      at('public._mcp_r_list_templates(p_include_items IS TRUE, v_key, v_id)'),
    ];
    expect([...order].sort((x, y) => x - y)).toEqual(order);
    // write gate: read_only; version gate: reconnect_needed, logged 'refused'
    expect(b).toMatch(/GATE:write\*\/\s*PERFORM public\._mcp_finish\(g\.call_id, 'read_only', 0, v_t0\);\s*RETURN public\._mcp_refuse\('read_only'\);/);
    expect(b).toMatch(/GATE:version\*\/\s*PERFORM public\._mcp_finish\(g\.call_id, 'refused', 0, v_t0\);\s*RETURN public\._mcp_refuse\('reconnect_needed'\);/);
    // the claims are set only inside the read-only block that is always rolled back
    expect(b.indexOf("set_config('transaction_read_only', 'on', true)")).toBeLessThan(b.indexOf("set_config('request.jwt.claims'"));
    expect(b).toContain("RAISE EXCEPTION USING ERRCODE = 'MC000'");
  });

  it('template access: write permission AND the version gate', () => {
    const b = body('mcp_template_access');
    expect(b).toContain('public._mcp_conn_can_write(v_conn) IS TRUE');
    expect(b).toContain('AND public._mcp_conn_templates(v_conn) IS TRUE');
  });

  it('the visibility rule lives in one function; the reader calls it and carries no copy', () => {
    const vis = body('_mcp_templates_visible');
    expect(vis).toContain('t.organization_id = (SELECT public._mcp_templates_org(p_uid))');
    expect(vis).toContain('t.archived_at IS NULL');
    expect(vis).toContain('(t.owner_user_id IS NULL OR t.owner_user_id = p_uid)');
    const org = body('_mcp_templates_org');
    expect(org).toContain('public._mcp_pick_org(p_uid)');
    expect(org).toContain('p_uid = auth.uid()');
    expect(org).toContain("public.check_feature_access(o.org, 'transaction_checklists') ->> 'allowed') = 'true'");
    const r = body('_mcp_r_list_templates');
    expect(r).toContain('x.id IN (SELECT v.template_id FROM public._mcp_templates_visible(v_uid) v)');
    for (const copy of ['archived_at', 'owner_user_id IS NULL OR', 'owner_user_id =', 'check_feature_access', 'get_user_org_ids', '_mcp_pick_org(', 'organization_members']) {
      expect(r).not.toContain(copy);
    }
    // no function of this migration picks organizations with get_user_org_ids
    expect(SQL).not.toContain('get_user_org_ids');
  });

  it('pages with items: item cap, the per-template byte fallback (octet_length), items_omitted in the about text', () => {
    const r = body('_mcp_r_list_templates');
    expect(r).toContain('AND (p_include_items IS NOT TRUE OR n.rk = 1 OR n.cum_n <= 200)),');
    expect(r).toContain('p_include_items IS TRUE AND (k.n > 200');
    expect(r).toContain("OR octet_length((b.j0 || jsonb_build_object('items', it.items))::text) > 60000) AS omit");
    // the items of a template of more than 200 items are never read into the aggregate
    expect(r).toContain('WHERE p_include_items IS TRUE AND k.n <= 200 AND i.template_id = k.id) it),');
    expect(r).toContain("WHEN r.omit THEN r.j0 || jsonb_build_object('items_omitted', true)");
    expect(r).toContain('WHERE s.cum <= 80000 OR s.rk = 1 /*BOUND:bytes*/');
    expect(r).toContain("items_omitted true (present only then)");
    expect(r).not.toMatch(/[^_]length\(\(b\.j0/);
  });

  it('no later migration redefines _mcp_pick_org_from (the parity answer is of this body)', () => {
    const later = readdirSync(join(REPO, 'supabase/migrations')).filter((f) => f.endsWith('.sql') && f.slice(0, 14) > V);
    expect(later.filter((f) => /FUNCTION\s+public\._mcp_pick_org_from\s*\(/.test(read(`supabase/migrations/${f}`)))).toEqual([]);
  });

  it('the pick: active (exact text), brokerage first, created_at NULLs last, then member id', () => {
    const b = body('_mcp_pick_org_from');
    expect(b).toContain("x.e ->> 'license_status' = 'active'");
    expect(b).toContain("ORDER BY coalesce((x.e -> 'is_personal') = 'true'::jsonb, false),");
    expect(b).toContain("(x.e ->> 'created_at')::timestamptz ASC NULLS LAST,");
    expect(b).toContain("(x.e ->> 'member_id')::uuid ASC");
    expect(b).toContain('LIMIT 1');
    expect(body('_mcp_pick_org')).toContain('WHERE m.user_id = p_uid');
  });

  it('the post-check and the rollback pin the bodies in this file', () => {
    const rb = read(ROLLBACK);
    for (const n of Object.keys(NEW)) {
      const want = md5(body(n));
      const sig = n === '_mcp_r_list_templates' ? 'boolean,integer,uuid' : NEW[n].args.replace(/, /g, ',');
      expect(SQL).toContain(`('public.${n}(${sig})', '${want}'`);
      expect(rb).toContain(`('public.${n}(${sig})', '${want}')`);
    }
  });

  it('the reader is owned by mcp_reader; the rest by the migration role', () => {
    const before = SQL.indexOf('SET ROLE mcp_reader;');
    const after = SQL.indexOf('RESET ROLE;');
    const at = SQL.indexOf('CREATE OR REPLACE FUNCTION public._mcp_r_list_templates(');
    expect(before).toBeGreaterThan(0);
    expect(at).toBeGreaterThan(before);
    expect(at).toBeLessThan(after);
    expect(SQL.match(/SET ROLE /g)).toHaveLength(1);
    expect(SQL).toContain('REVOKE CREATE ON SCHEMA public FROM mcp_reader;');
  });

  it('the tool CHECK: the 20261123140000 list plus the two names, and no later migration redefines it', () => {
    const lists = (s: string): string[][] =>
      [...s.matchAll(/ADD CONSTRAINT mcp_call_log_tool_check\s+CHECK \(tool IS NULL OR tool IN \(([^)]*)\)\)/g)].map((m) =>
        [...m[1].matchAll(/'([a-z_]+)'/g)].map((x) => x[1]));
    const before = lists(read('supabase/migrations/20261123140000_backlog_4263_mcp_message_tools.sql'));
    const mine = lists(SQL);
    expect(before).toHaveLength(1);
    expect(mine).toHaveLength(1);
    expect(mine[0]).toEqual([...before[0], 'list_checklist_templates', 'attach_template']);
    const later = readdirSync(join(REPO, 'supabase/migrations')).filter((f) => f.endsWith('.sql') && f.slice(0, 14) > '20261123140000');
    const redefine = later.filter((f) => read(`supabase/migrations/${f}`).includes('ADD CONSTRAINT mcp_call_log_tool_check'));
    // BACKLOG-4276 T2 (20261220160000) redefines it as this list plus the five team tool names
    expect(redefine).toEqual([`${V}_backlog_4284_templates_read_side.sql`, '20261220160000_backlog_4276_team_readers.sql']);
    // 'refused' and 'read_only' are already allowed call-log outcomes (the latest outcome CHECK)
    const outcome = read('supabase/migrations/20261118130000_backlog_4263_mcp_todo_write_tools.sql');
    expect(outcome).toMatch(/mcp_call_log_outcome_check[\s\S]*'read_only', 'refused'/);
    expect(later.filter((f) => read(`supabase/migrations/${f}`).includes('ADD CONSTRAINT mcp_call_log_outcome_check'))).toEqual([]);
  });

  it('one top-level lock_timeout of 3s, first; the rollback in a direct child folder of supabase/tests', () => {
    expect(SQL.match(/^SET LOCAL lock_timeout = '3s';$/gm)).toHaveLength(1);
    expect(SQL.indexOf("SET LOCAL lock_timeout = '3s';")).toBeLessThan(SQL.indexOf('DO $pre4284$'));
    expect(read(ROLLBACK).match(/^SET LOCAL lock_timeout = '3s';$/gm)).toHaveLength(1);
    expect(ROLLBACK.split('/')).toHaveLength(4);
  });
});
