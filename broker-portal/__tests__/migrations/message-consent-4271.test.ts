/**
 * BACKLOG-4271 step 3, S3-B part 1 — migration 20261220100000 (message consent, "V_4a"; it replaces the retired
 * placeholder 20261210110000). CI has no database: file text only.
 *
 * 1. The generator is registered in every list (apply-wrappers CASES, ci.yml gates).
 * 2. Every new or replaced function: REVOKE from PUBLIC, anon, authenticated, service_role, then EXECUTE to one role at
 *    most (the keyed account helper and the connection helpers to none); every SECURITY DEFINER body checks its caller.
 * 3. Lock order: view and approve set a bounded lock_timeout, then take the person's settings row FOR SHARE, then the
 *    request row (the level setter and the turn-off take the settings row FOR UPDATE first).
 * 4. Approve accepts only a stamped request whose generation, level and both windows equal the locked settings row, and
 *    copies the stamp to the connection.
 * 5. Exactly one body in the migration inserts into mcp_connections; no least()/greatest() on a level text.
 * 6. The 20261209110000 rollback refuses while 20261220100000 is applied.
 * 7. CN-1/CN-2: ai_app_notice_claim is replaced from BACKLOG-4268's body (20261210100000), keeping its retry policy, and
 *    the rollback puts that body back; CN-4: the migration never writes notice_version, and it applies after 4284's.
 */
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261220100000';
const V_RETIRED = '20261210110000';
const MIG = read(`supabase/migrations/${V}_backlog_4271_message_consent.sql`);
const stmt = (name: string): string => {
  const start = MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`);
  expect(start).toBeGreaterThan(0);
  const tag = /AS (\$\w*\$)/.exec(MIG.slice(start))![1];
  const end = MIG.indexOf(`${tag};`, MIG.indexOf(`AS ${tag}`, start) + tag.length + 3);
  return MIG.slice(start, end);
};
const body = (name: string): string => {
  const s = stmt(name);
  const tag = /AS (\$\w*\$)/.exec(s)![1];
  return s.slice(s.indexOf(`AS ${tag}`) + tag.length + 3);
};
const FUNCS: Record<string, string | null> = {
  _mcp_scope_rank: 'mcp_reader', _mcp_scope_account_of: null, _mcp_scope_account: 'mcp_reader', _mcp_conn_message_scope: null,
  _mcp_conn_message_days: null, mcp_authorize_view: 'authenticated', mcp_authorize_approve: 'authenticated', mcp_exchange_code: 'anon',
  ai_app_notice_claim: 'service_role', mcp_list_my_connection_access: 'authenticated', _mcp_connection_days_fixed: null,
};
const LOCK_TIMEOUT = "SET LOCAL lock_timeout = '1000ms';";
const SETTINGS_LOCK = 'FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR SHARE;';
const REQUEST_UPDATE = 'UPDATE public.mcp_authorization_requests r';

describe(`BACKLOG-4271 S3-B part 1: migration ${V}`, () => {
  it('is registered in the apply-wrappers cases and the CI gates', () => {
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(
      `apply: 'supabase/tests/backlog-4271-s3a/apply-${V}.sql',`);
    const ci = read('.github/workflows/ci.yml');
    for (const g of ['gate "$T/backlog-4271-s3a/gen4a.py" check', 'gate "$T/backlog-4271-s3a/gen4a.py" selftest',
      'negative "$T/backlog-4271-s3a/gen4a.py" selftest --control-green-ok']) expect(ci).toContain(g);
  });

  it('revokes every function from the four roles and grants EXECUTE to one role at most; definers check their caller', () => {
    for (const [f, role] of Object.entries(FUNCS)) {
      expect(MIG).toMatch(new RegExp(`^REVOKE ALL ON FUNCTION public\\.${f}\\([^)]*\\) FROM PUBLIC, anon, authenticated, service_role;$`, 'm'));
      const grants = [...MIG.matchAll(new RegExp(`^GRANT EXECUTE ON FUNCTION public\\.${f}\\([^)]*\\) TO (\\w+);$`, 'gm'))].map((m) => m[1]);
      expect(`${f}: ${grants.join(',')}`).toBe(`${f}: ${role ?? ''}`);
      const s = stmt(f);
      const head = s.slice(0, s.search(/AS \$\w*\$/));
      expect(head).toContain("SET search_path = ''");
      if (head.includes('SECURITY DEFINER')) {
        const b = body(f);
        const check = role === 'service_role' ? b.includes("IF auth.role() IS DISTINCT FROM 'service_role' THEN")
          : role === 'anon' ? b.includes('IF public._mcp_secret_ok(p_secret) IS NOT TRUE THEN') : b.includes('auth.uid()');
        expect(`${f}: ${check}`).toBe(`${f}: true`);
      }
    }
  });

  it.each(['mcp_authorize_view', 'mcp_authorize_approve'])('%s: bounded wait, then the settings row, then the request row', (f) => {
    const b = body(f);
    const t = b.indexOf(LOCK_TIMEOUT);
    const s = b.indexOf(SETTINGS_LOCK);
    const r = b.indexOf(REQUEST_UPDATE);
    expect([t >= 0, s > t, r > s]).toEqual([true, true, true]);
    // the caller's lock_timeout is saved before the 1 s limit and put back after the lock and in the handler, so the
    // limit never reaches the request row (a raw 55P03 outside the handler otherwise)
    const save = b.indexOf("v_lt := current_setting('lock_timeout');");
    const restore = "PERFORM set_config('lock_timeout', v_lt, true);";
    const h = b.indexOf('EXCEPTION WHEN lock_not_available THEN');
    const r1 = b.indexOf(restore, s);
    const r2 = b.indexOf(restore, h);
    expect([save >= 0 && save < t, r1 > s && r1 < h, r2 > h && r2 < r, b.split(restore).length - 1]).toEqual([true, true, true, 2]);
    expect(b).toContain(`EXCEPTION WHEN lock_not_available THEN\n    ${restore}`);
    // nothing names the request table before the settings lock except the %ROWTYPE declaration
    expect(b.slice(0, s).replace('public.mcp_authorization_requests%ROWTYPE', '')).not.toContain('mcp_authorization_requests');
  });

  it('approve accepts only what the page showed, and copies it to the connection', () => {
    const b = body('mcp_authorize_approve');
    const where = b.slice(b.indexOf(REQUEST_UPDATE), b.indexOf('RETURNING r.* INTO v_req;'));
    for (const g of ['AND r.message_scope_generation_shown IS NOT NULL', 'AND r.message_scope_generation_shown = v_gen',
      'AND r.message_scope_shown = v_shown', 'AND r.message_text_days_shown IS NOT DISTINCT FROM v_td',
      'AND r.message_email_days_shown IS NOT DISTINCT FROM v_ed']) expect(where).toContain(g);
    expect(b).toContain('v_req.message_scope_shown, v_req.message_text_days_shown, v_req.message_email_days_shown');
    expect(body('mcp_authorize_view')).toContain('message_scope_shown = v_shown, message_text_days_shown = v_td,');
  });

  it('one body inserts into mcp_connections; levels are compared as ranks only', () => {
    const inserters = Object.keys(FUNCS).filter((f) => /INSERT\s+INTO\s+public\.mcp_connections\b/.test(body(f)));
    expect(inserters).toEqual(['mcp_authorize_approve']);
    for (const f of Object.keys(FUNCS)) expect(`${f}: ${/(least|greatest)\s*\(\s*[a-z_]+\.message_scope/i.test(body(f))}`).toBe(`${f}: false`);
  });

  it('the 20261209110000 rollback refuses while this migration is applied', () => {
    const rb = read('supabase/tests/backlog-4271-s3a/rollback-20261209110000.sql');
    const refusal = rb.indexOf(`'${V} is applied: roll it back first'`);
    expect(refusal).toBeGreaterThan(0);
    expect(refusal).toBeLessThan(rb.indexOf("RAISE EXCEPTION 'ROLLBACK 20261209110000"));
    expect(rb).toContain("pg_catalog.to_regprocedure('public._mcp_scope_account_of(uuid)') IS NOT NULL");
  });

  const M4268 = read('supabase/migrations/20261210100000_backlog_4268_notice_retry.sql');
  const claimIn = (t: string): string => {
    const a = t.indexOf('CREATE OR REPLACE FUNCTION public.ai_app_notice_claim(');
    expect(a).toBeGreaterThanOrEqual(0);
    return t.slice(a, t.indexOf('$fn$;', t.indexOf('AS $fn$', a) + 7) + 5);
  };
  const POST_4268 = /\('ai_app_notice_claim body', .*? IS NOT DISTINCT FROM '([0-9a-f]{32})'\)/.exec(M4268)![1];

  it("CN-1: the claim keeps 4268's retry policy and the pre-check pins 4268's body", () => {
    const mine = claimIn(MIG);
    for (const line of claimIn(M4268).split('\n').filter((l) => /next_attempt_at|first_attempt_at|_security_notice_giveup|GIVEUP:|KEEP:/.test(l))) {
      expect(mine).toContain(line);
    }
    expect(mine.split('next_attempt_at').length).toBe(claimIn(M4268).split('next_attempt_at').length);
    expect(mine.split('next_attempt_at').length - 1).toBeGreaterThan(0);
    expect(POST_4268).toBe('4fbeead18575fcfe0f9cf116f469ed85');
    expect(MIG.slice(0, MIG.indexOf("RAISE EXCEPTION 'BACKLOG-4271 S3-B"))).toContain(`('public.ai_app_notice_claim(integer)', '${POST_4268}')`);
  });

  // The two consent edits, copied from gen4a.py CLAIM_EDITS (RETURNING +3 columns; KEYS:claim +3 keys).
  const CLAIM_EDITS: Array<[string, string]> = [
    ['    RETURNING n.id, n.user_id, n.provider, n.replaced, n.connected_at, n.attempts, n.can_change_todos)',
      '    RETURNING n.id, n.user_id, n.provider, n.replaced, n.connected_at, n.attempts, n.can_change_todos,\n' +
      '              n.message_scope_max, n.message_text_days, n.message_email_days)'],
    ["                                               'can_change_todos', u.can_change_todos) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/",
      "                                               'can_change_todos', u.can_change_todos,\n" +
      "                                               'message_scope_max', u.message_scope_max, 'message_text_days', u.message_text_days,\n" +
      "                                               'message_email_days', u.message_email_days) ORDER BY u.connected_at, u.id), '[]'::jsonb)   /*KEYS:claim*/"],
  ];

  it("CN-1b: the claim is 4268's body with exactly the two consent edits, in the migration and the apply file", () => {
    let expected = claimIn(M4268);
    for (const [a, b] of CLAIM_EDITS) {
      expect(expected.split(a).length - 1).toBe(1);
      expected = expected.replace(a, b);
    }
    expect(claimIn(MIG)).toBe(expected);
    expect(claimIn(read(`supabase/tests/backlog-4271-s3a/apply-${V}.sql`))).toBe(expected);
  });

  it("CN-2: the rollback puts 4268's claim back byte for byte and its post-check pins it", () => {
    const rb = read(`supabase/tests/backlog-4271-s3a/rollback-${V}.sql`);
    expect(claimIn(rb)).toBe(claimIn(M4268));
    expect(rb).toContain(`to_regprocedure('public.ai_app_notice_claim(integer)')) IS NOT DISTINCT FROM '${POST_4268}'`);
  });

  it('CN-3/CN-4: applies after every other migration in the tree that it follows, never writes notice_version; the retired version is gone', () => {
    const files = readdirSync(join(REPO, 'supabase/migrations')).sort();
    expect(files.filter((f) => f.startsWith(V_RETIRED))).toEqual([]);
    expect(files.filter((f) => f.startsWith('20261217')).every((f) => f < `${V}_`)).toBe(true);
    expect(MIG.replace(/--[^\n]*/g, '')).not.toMatch(/\bnotice_version\s*=[^=]/i);
    expect(body('mcp_authorize_approve')).toContain("/*SCOPE:approve*/, s.notice_version, 'pending',");
    // 4284's template gate reads notice_version: this migration leaves it and _mcp_conn_templates alone
    expect(MIG).not.toContain('_mcp_conn_templates');
    expect(MIG).not.toContain('_mcp_templates_min_notice');
  });
});
