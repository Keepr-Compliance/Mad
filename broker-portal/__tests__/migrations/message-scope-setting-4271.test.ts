/**
 * BACKLOG-4271 step 3, S3-A part 1 — migration 20261209100000 (message level setting). CI has no database: file text only.
 *
 * 1. The harness folder backlog-4271-s3a is registered in every list a harness folder must be in: roles.py FOLDERS,
 *    result_detail.py SHARED and DBWIDE, the call-shape declaration, the apply-wrapper CASES and the CI gate lines.
 *    Three of those lists have no test of their own that sees a missing folder.
 * 2. The turn-off thresholds: the generator's THRESHOLD_BYTES and THRESHOLD_ROWS are the values in the migration's two
 *    threshold functions, the turn-off compares against both (either one over), and the production post-check pins both.
 * 3. The migration's service_role functions name none of the 19 relations of service-role-revoke-4265.test.ts, and the
 *    level is written only through the setter's flag.
 */

import { readFileSync, readdirSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const FOLDER = 'backlog-4271-s3a';
const MIG = read('supabase/migrations/20261209100000_backlog_4271_message_scope_setting.sql');
const GEN = read(`supabase/tests/${FOLDER}/gen.py`);

describe('BACKLOG-4271 S3-A: the harness folder is in every list', () => {
  it('roles.py FOLDERS', () => {
    const t = read('supabase/tests/backlog-4263-sync2-t/roles.py');
    const block = /^FOLDERS = \[([^\]]*)\]/m.exec(t);
    expect(block).not.toBeNull();
    expect((block as RegExpExecArray)[1]).toContain(`'${FOLDER}'`);
  });

  it('result_detail.py SHARED and DBWIDE (with the purge and the notice claim)', () => {
    const t = read('supabase/tests/backlog-4263-sync2-t/result_detail.py');
    const shared = /^SHARED = \(([^)]*)\)/m.exec(t);
    expect(shared).not.toBeNull();
    expect((shared as RegExpExecArray)[1]).toContain(`'${FOLDER}'`);
    const dbwide = t.slice(t.indexOf('DBWIDE = {'), t.indexOf('}', t.indexOf('DBWIDE = {')));
    expect(dbwide).toContain(`'${FOLDER}': ['cloud_off_purge', 'cloud_account_notice_claim', 'pg_temp.purge', 'cloud_scope_erase_owners', 'pg_temp.own']`);
  });

  it('the call-shape declaration of its files and two-session files', () => {
    const t = read('broker-portal/__tests__/migrations/call-shape-4263.test.ts');
    expect(t).toContain(`it('${FOLDER}: every .sql file is declared and has its class\\'s shape'`);
    expect(t).toContain(`readdirSync(join(T, '${FOLDER}'))`);
    expect(t).toContain(`readdirSync(join(T, '${FOLDER}/two-session'))`);
  });

  it('the apply-wrapper CASES', () => {
    const t = read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts');
    expect(t).toContain(`apply: 'supabase/tests/${FOLDER}/apply-20261209100000.sql',`);
  });

  it('the CI harness gates: check, selftest and the negative control', () => {
    const t = read('.github/workflows/ci.yml');
    expect(t).toContain(`gate "$T/${FOLDER}/gen.py" check`);
    expect(t).toContain(`gate "$T/${FOLDER}/gen.py" selftest`);
    expect(t).toContain(`negative "$T/${FOLDER}/gen.py" selftest --control-green-ok`);
  });
});

// The pre-sitting kit and PR-0's volume kit (no migration): the same lists, and no apply file anywhere.
describe('BACKLOG-4271 S3-A: the volume harness folder is in every list', () => {
  const VOL = 'backlog-4271-s3a-vol';

  it('roles.py FOLDERS', () => {
    const t = read('supabase/tests/backlog-4263-sync2-t/roles.py');
    const block = /^FOLDERS = \[([^\]]*)\]/m.exec(t);
    expect(block).not.toBeNull();
    expect((block as RegExpExecArray)[1]).toContain(`'${VOL}'`);
  });

  it('result_detail.py SHARED and DBWIDE (with the purge)', () => {
    const t = read('supabase/tests/backlog-4263-sync2-t/result_detail.py');
    const shared = /^SHARED = \(([^)]*)\)/m.exec(t);
    expect(shared).not.toBeNull();
    expect((shared as RegExpExecArray)[1]).toContain(`'${VOL}'`);
    const dbwide = t.slice(t.indexOf('DBWIDE = {'), t.indexOf('}', t.indexOf('DBWIDE = {')));
    expect(dbwide).toContain(`'${VOL}': ['cloud_off_purge']`);
  });

  it('the call-shape declaration of its files', () => {
    const t = read('broker-portal/__tests__/migrations/call-shape-4263.test.ts');
    expect(t).toContain(`it('${VOL}: every .sql file is declared and has its class\\'s shape'`);
    expect(t).toContain(`readdirSync(join(T, '${VOL}'))`);
  });

  it('no apply file: nothing in the folder and no apply-wrapper CASES entry', () => {
    const files = readdirSync(join(REPO, `supabase/tests/${VOL}`));
    expect(files.filter((f) => /^(apply|rollback)-/.test(f))).toEqual([]);
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).not.toContain(VOL);
  });

  it('the CI harness gates: check, selftest and the negative control', () => {
    const t = read('.github/workflows/ci.yml');
    expect(t).toContain(`gate "$T/${VOL}/gen.py" check`);
    expect(t).toContain(`gate "$T/${VOL}/gen.py" selftest`);
    expect(t).toContain(`negative "$T/${VOL}/gen.py" selftest --control-green-ok`);
  });
});

describe('BACKLOG-4271 S3-A: the turn-off thresholds', () => {
  const num = (name: string): string => {
    const m = new RegExp(`^${name} = ([1-9][0-9]*)$`, 'm').exec(GEN);
    expect(m).not.toBeNull();
    return (m as RegExpExecArray)[1];
  };
  const fnBody = (name: string): string => {
    const start = MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}() RETURNS bigint`);
    expect(start).toBeGreaterThan(0);
    const open = MIG.indexOf('AS $f$', start) + 'AS $f$'.length;
    return MIG.slice(open, MIG.indexOf('$f$;', open)).trim();
  };

  it('the generator sets both as positive whole numbers and the migration functions return them', () => {
    expect(fnBody('_cloud_off_inline_max_bytes')).toBe(`SELECT ${num('THRESHOLD_BYTES')}::bigint`);
    expect(fnBody('_cloud_off_inline_max_rows')).toBe(`SELECT ${num('THRESHOLD_ROWS')}::bigint`);
  });

  it('the turn-off takes the batched path when either term is over, and only with a live erase job', () => {
    expect(MIG).toContain('v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())\n'
      + '               AND public._cloud_erase_job_live();');
  });

  it('the production post-check of 20261209100000 pins both values', () => {
    const pc = read('supabase/tests/backlog-4263-prod/postcheck-20261209100000.sql');
    expect(pc).toContain(`('turn-off byte threshold set', 'true')`);
    expect(pc).toContain(`('turn-off row threshold set', 'true')`);
    expect(pc).toContain(`strpos(p.prosrc, 'SELECT ${num('THRESHOLD_BYTES')}::bigint') > 0`);
    expect(pc).toContain(`strpos(p.prosrc, 'SELECT ${num('THRESHOLD_ROWS')}::bigint') > 0`);
  });
});

describe('BACKLOG-4271 S3-A: service_role bodies and the level gate', () => {
  const RELS = ['cloud_deal_messages', 'cloud_deal_files', 'cloud_blobs', 'mcp_settings', 'mcp_redirect_allowlist', 'mcp_oauth_clients',
    'mcp_authorization_requests', 'mcp_connections', 'mcp_authorization_codes', 'mcp_tokens', 'mcp_rate_counters', 'mcp_call_log',
    'cloud_deals', 'cloud_deal_parties', 'cloud_deal_checklists', 'cloud_deal_checklist_items', 'cloud_autosave_settings',
    'member_addons', 'mcp_call_log_id_seq'];
  const body = (name: string): string => {
    const start = MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`);
    expect(start).toBeGreaterThan(0);
    const open = MIG.indexOf('AS $f$', start) + 'AS $f$'.length;
    return MIG.slice(open, MIG.indexOf('$f$;', open));
  };

  it('every function granted to service_role in this migration names none of the 19 relations', () => {
    const granted = [...MIG.matchAll(/^GRANT EXECUTE ON FUNCTION public\.(\w+)\([^)]*\) TO service_role;$/gm)].map((m) => m[1]).sort();
    expect(granted).toEqual(['cloud_account_notice_claim', 'cloud_account_notice_done', 'cloud_off_purge']);
    for (const f of granted) {
      const hits = RELS.filter((r) => new RegExp(`\\b${r}\\b`).test(body(f)));
      expect(`${f}: ${hits.join(',')}`).toBe(`${f}: `);
    }
  });

  it('the setter sets the flag on just before its one settings write and off right after', () => {
    const b = body('set_my_cloud_message_scope');
    const on = b.indexOf("set_config('keepr.scope_setter', 'on', true)");
    const write = b.indexOf('UPDATE public.cloud_autosave_settings x');
    const off = b.indexOf("set_config('keepr.scope_setter', 'off', true)");
    expect(on).toBeGreaterThan(0);
    expect(on < write && write < off).toBe(true);
    expect((b.match(/UPDATE public\.cloud_autosave_settings/g) ?? []).length).toBe(1);
    expect(body('_cloud_message_scope_gate')).toContain("current_setting('keepr.scope_setter', true) = 'on'");
  });

  it('lock order: the settings row before requests, the purge row, deals, messages and the AI-app disconnect', () => {
    const before = (fn: string, lead: string, followers: string[]): string[] => {
      const b = body(fn);
      const i = b.indexOf(lead);
      return followers.filter((f) => i < 0 || b.indexOf(f) < 0 || b.indexOf(f) < i).map((f) => `${fn}: ${f}`);
    };
    expect([
      ...before('set_my_cloud_message_scope', 'FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR UPDATE',
        ['UPDATE public.mcp_authorization_requests', 'UPDATE public.cloud_autosave_settings', 'INSERT INTO public.cloud_account_notices']),
      ...before('set_my_cloud_autosave', 'PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR UPDATE',
        ['public.cloud_off_purges', 'DELETE FROM public.cloud_deals', 'DELETE FROM public.cloud_messages', 'public._mcp_disconnect_all_for(v_uid']),
      ...before('set_my_cloud_autosave', 'INSERT INTO public.cloud_off_purges', ['DELETE FROM public.cloud_deals', 'DELETE FROM public.cloud_messages']),
      ...before('cloud_off_purge', 'FOR UPDATE SKIP LOCKED', ['DELETE FROM public.cloud_messages']),
    ]).toEqual([]);
  });

  it('the impersonation refusal comes before every write in the setter', () => {
    const b = body('set_my_cloud_message_scope');
    const imp = b.indexOf('_mcp_impersonating(v_uid)');
    const firstWrite = Math.min(...['UPDATE public.', 'INSERT INTO public.', 'DELETE FROM public.'].map((w) => b.indexOf(w)).filter((i) => i >= 0));
    expect(imp).toBeGreaterThan(0);
    expect(imp).toBeLessThan(firstWrite);
  });
});
