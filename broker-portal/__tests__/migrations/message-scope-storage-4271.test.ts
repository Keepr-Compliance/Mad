/**
 * BACKLOG-4271 step 3, S3-A part 2 — migration 20261209110000 (message scope storage). CI has no database: file text only.
 *
 * 1. The folder's generator for this migration is registered in every list (apply-wrappers CASES, ci.yml gates).
 * 2. Every new or replaced function: REVOKE from PUBLIC, anon, authenticated, service_role, then EXECUTE to one role at
 *    most; every SECURITY DEFINER body checks its caller inside.
 * 3. The two job-role functions write none of the 19 relations of service-role-revoke-4265.test.ts (they read the
 *    settings row and fence blobs only through _cloud_fence_unreferenced, as cloud_blob_erase_scrub does).
 * 4. scope_step_at is written by cloud_scope_erase_owners only, and only on a live run.
 * 5. The writer refuses a message time past now() plus the skew, and the erase arm treats one as aged (both read the
 *    one skew function).
 * 6. The 20261209100000 rollback refuses while 20261209110000 is applied.
 */
import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const MIG = read('supabase/migrations/20261209110000_backlog_4271_message_scope_storage.sql');
const body = (name: string): string => {
  const start = MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`);
  expect(start).toBeGreaterThan(0);
  const open = MIG.indexOf('AS $f$', start) + 'AS $f$'.length;
  return MIG.slice(open, MIG.indexOf('$f$;', open));
};
const FUNCS: Record<string, string | null> = {
  _cloud_scope_future_skew: null, _cloud_scope_arm: null, cloud_upsert_scope_messages: 'authenticated', cloud_tombstone: 'authenticated',
  cloud_list_install_rows: 'authenticated', cloud_scope_erase_owners: 'service_role', cloud_scope_erase: 'service_role',
};
const REL19 = ['cloud_deal_messages', 'cloud_deal_files', 'cloud_blobs', 'mcp_settings', 'mcp_redirect_allowlist', 'mcp_oauth_clients',
  'mcp_authorization_requests', 'mcp_connections', 'mcp_authorization_codes', 'mcp_tokens', 'mcp_rate_counters', 'mcp_call_log',
  'cloud_deals', 'cloud_deal_parties', 'cloud_deal_checklists', 'cloud_deal_checklist_items', 'cloud_autosave_settings', 'member_addons'];

describe('BACKLOG-4271 S3-A part 2: migration 20261209110000', () => {
  it('is registered in the apply-wrappers cases and the CI gates', () => {
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(
      "apply: 'supabase/tests/backlog-4271-s3a/apply-20261209110000.sql',");
    const ci = read('.github/workflows/ci.yml');
    for (const g of ['gate "$T/backlog-4271-s3a/gen3b.py" check', 'gate "$T/backlog-4271-s3a/gen3b.py" selftest',
      'negative "$T/backlog-4271-s3a/gen3b.py" selftest --control-green-ok']) expect(ci).toContain(g);
  });

  it('revokes every function from the four roles and grants EXECUTE to one role at most; definers check their caller', () => {
    for (const [f, role] of Object.entries(FUNCS)) {
      expect(MIG).toMatch(new RegExp(`^REVOKE ALL ON FUNCTION public\\.${f}\\([^)]*\\) FROM PUBLIC, anon, authenticated, service_role;$`, 'm'));
      const grants = [...MIG.matchAll(new RegExp(`^GRANT EXECUTE ON FUNCTION public\\.${f}\\([^)]*\\) TO (\\w+);$`, 'gm'))].map((m) => m[1]);
      expect(`${f}: ${grants.join(',')}`).toBe(`${f}: ${role ?? ''}`);
      const head = MIG.slice(MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${f}(`), MIG.indexOf('AS $f$', MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${f}(`)));
      expect(head).toContain("SET search_path = ''");
      if (head.includes('SECURITY DEFINER')) {
        const b = body(f);
        expect(role === 'service_role' ? b.includes("IF auth.role() IS DISTINCT FROM 'service_role' THEN") : b.includes('auth.uid()')).toBe(true);
      }
    }
  });

  it('the job-role functions write none of the 19 relations', () => {
    for (const f of ['cloud_scope_erase_owners', 'cloud_scope_erase']) {
      const hits = REL19.filter((r) => new RegExp(`(INSERT\\s+INTO|UPDATE|DELETE\\s+FROM|TRUNCATE)\\s+(public\\.)?${r}\\b`).test(body(f)));
      expect(`${f}: ${hits.join(',')}`).toBe(`${f}: `);
    }
  });

  it('scope_step_at is written only by cloud_scope_erase_owners, in its live branch', () => {
    for (const f of Object.keys(FUNCS)) {
      const n = (body(f).match(/scope_step_at\s*=/g) ?? []).length;
      expect(`${f} ${n}`).toBe(`${f} ${f === 'cloud_scope_erase_owners' ? 1 : 0}`);
    }
    const b = body('cloud_scope_erase_owners');
    expect(b.indexOf('IF NOT p_dry_run THEN')).toBeGreaterThan(0);
    expect(b.indexOf('IF NOT p_dry_run THEN') < b.indexOf('SET scope_step_at = now()')).toBe(true);
  });

  it('a future message time: refused by the writer, aged by the erase arm, through the one skew function', () => {
    expect(body('cloud_upsert_scope_messages')).toContain("ELSIF v_when > now() + public._cloud_scope_future_skew() THEN\n        v_reason := 'future_date';");
    expect(body('_cloud_scope_arm')).toContain('p_when > now() + public._cloud_scope_future_skew()');
    expect(body('_cloud_scope_future_skew')).toContain("SELECT interval '1 day'");
  });

  it('the writer writes a vanished row again and never answers a stored status without the row', () => {
    const b = body('cloud_upsert_scope_messages');
    const vanished = b.indexOf('IF cur.id IS NULL THEN                                                                    /*SCOPEW:vanished*/');
    const relock = b.indexOf('/*SCOPEW:relock*/');
    const status = b.indexOf('v_status := public._cloud_row_status(');
    expect(vanished).toBeGreaterThan(0);
    expect(vanished < relock && relock < status).toBe(true);
    expect(b.slice(vanished, relock)).toContain('INSERT INTO public.cloud_messages');
    expect(b.slice(vanished, relock)).toContain('FOR UPDATE;');
    const inv = b.indexOf('/*SCOPEW:invariant*/');
    expect(inv).toBeGreaterThan(status);
    expect(inv < b.lastIndexOf("RETURN jsonb_build_object('ok', true, 'results', out);")).toBe(true);
  });

  it('a NULL erase limit means the default 1000', () => {
    expect(body('cloud_scope_erase')).toContain('least(greatest(coalesce(p_limit, 1000), 1), 5000)');
  });

  it('the 20261209100000 rollback refuses while 20261209110000 is applied', () => {
    const rb = read('supabase/tests/backlog-4271-s3a/rollback-20261209100000.sql');
    expect(rb).toContain("pg_catalog.to_regprocedure('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)') IS NOT NULL");
    expect(rb).toContain("bad := bad || '20261209110000 is applied: roll it back first'::text;");
  });
});
