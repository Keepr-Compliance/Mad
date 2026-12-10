/**
 * BACKLOG-4268 PR-1 — migration 20261210100000 (security notice retry policy). CI has no database: file text only.
 *
 * 1. The harness folder backlog-4268 is registered in every list a harness folder must be in: roles.py FOLDERS,
 *    result_detail.py SHARED / DBWIDE / SAFE_EXTRA, the call-shape declaration, the apply-wrapper CASES, the CI gate
 *    lines, the production kit (its own post-check and an appended final; no earlier final changed).
 * 2. The three claims: no age cut-off, no 5-claim cap, the next try set at claim, one minute of slack in the due and the
 *    lease filters, the give-up rule on BOTH terms, and the same answer keys as the statements they replace.
 * 3. The give-up list and acknowledgement: one writer of gave_up_at and alert_tried_at, SKIP LOCKED plus the outer
 *    filter, the acknowledgement limited to unacknowledged failed rows and 500 ids.
 * 4. Grants: every function revokes from PUBLIC, anon, authenticated and service_role; only the four service_role
 *    functions are granted, each SECURITY DEFINER with search_path '' and a caller check first.
 * 5. The rollback: the old claim statements byte for byte; refuses while 20261210110000 is applied.
 */

import { readFileSync, readdirSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const FOLDER = 'backlog-4268';
const V = '20261210100000';
const MIG = read(`supabase/migrations/${V}_backlog_4268_notice_retry.sql`);
const APPLY = read(`supabase/tests/${FOLDER}/apply-${V}.sql`);
const ROLLBACK = read(`supabase/tests/${FOLDER}/rollback-${V}.sql`);
const GEN = read(`supabase/tests/${FOLDER}/gen.py`);

const CLAIMS: Record<string, [string, string, string]> = {
  // name: [table, event column, merged migration holding the replaced statement]
  ai_app_notice_claim: ['ai_app_connect_notices', 'connected_at', '20261203110000_backlog_4271_message_readers.sql'],
  cloud_computer_move_notice_claim: ['cloud_computer_move_notices', 'moved_at', '20261123100000_backlog_4263_one_computer.sql'],
  cloud_account_notice_claim: ['cloud_account_notices', 'created_at', '20261209100000_backlog_4271_message_scope_setting.sql'],
};

/** the CREATE statement of public.<name>( through its closing dollar tag */
function stmt(src: string, name: string): string {
  const a = src.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`);
  expect(a).toBeGreaterThanOrEqual(0);
  expect(src.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`, a + 1)).toBe(-1);
  const tag = /AS (\$fn?\$)/.exec(src.slice(a)) as RegExpExecArray;
  const close = src.indexOf(`${tag[1]};`, a + tag.index + tag[0].length);
  return src.slice(a, close + tag[1].length + 1);
}
const keysOf = (s: string): string[] => [...s.slice(s.indexOf('jsonb_build_object(')).matchAll(/'(\w+)', u\./g)].map((m) => m[1]).sort();

describe('BACKLOG-4268: the harness folder is in every list', () => {
  it('roles.py FOLDERS', () => {
    const t = read('supabase/tests/backlog-4263-sync2-t/roles.py');
    expect((/^FOLDERS = \[([^\]]*)\]/m.exec(t) as RegExpExecArray)[1]).toContain(`'${FOLDER}'`);
  });

  it('result_detail.py SHARED, DBWIDE (the three claims and the list) and SAFE_EXTRA (boolean-only helpers)', () => {
    const t = read('supabase/tests/backlog-4263-sync2-t/result_detail.py');
    expect((/^SHARED = \(([^)]*)\)/m.exec(t) as RegExpExecArray)[1]).toContain(`'${FOLDER}'`);
    const dbwide = t.slice(t.indexOf('DBWIDE = {'), t.indexOf('\n}', t.indexOf('DBWIDE = {')));
    for (const n of [...Object.keys(CLAIMS), 'security_notice_gave_up_list', 'pg_temp.nclaim', 'pg_temp.glist']) expect(dbwide).toContain(`'${n}'`);
    expect(t).toContain(`'${FOLDER}': {'listed', 'listed_some', 'ckeys', 'lshape'}}`);
  });

  it('the call-shape declaration, the apply-wrapper CASES and the CI gate', () => {
    expect(read('broker-portal/__tests__/migrations/call-shape-4263.test.ts')).toContain(`readdirSync(join(T, '${FOLDER}'))`);
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(`apply: 'supabase/tests/${FOLDER}/apply-${V}.sql',`);
    const ci = read('.github/workflows/ci.yml');
    for (const l of [`gate "$T/${FOLDER}/gen.py" check`, `gate "$T/${FOLDER}/gen.py" selftest`, `negative "$T/${FOLDER}/gen.py" selftest --control-green-ok`]) {
      expect(ci).toContain(l);
    }
  });

  it('the production kit: its post-check, an appended final, the previous final frozen', () => {
    const kit = read('supabase/tests/backlog-4263-prod/gen.py');
    expect(kit).toContain(`'${V}': ('$pre4268$', '$post4268$')`);
    expect(kit).toContain(`('final-4268', '${V}')]`);
    expect(kit).toContain("'final-s3a2': '9df1362dbb368a7626509de6663341b9'");
    const files = readdirSync(join(REPO, 'supabase/tests/backlog-4263-prod'));
    expect(files).toEqual(expect.arrayContaining([`postcheck-${V}.sql`, 'postcheck-final-4268.sql']));
    expect(read('supabase/tests/backlog-4263-prod/apply-order.txt')).toContain(`${V} | ${V}_backlog_4268_notice_retry.sql |`);
  });
});

describe('BACKLOG-4268: the migration', () => {
  it('the apply file holds the migration once, then its ledger row', () => {
    expect(APPLY.split(MIG)).toHaveLength(2);
    expect(APPLY.trimEnd().endsWith(`VALUES ('${V}', 'backlog_4268_notice_retry', ARRAY[]::text[]);`)).toBe(true);
  });

  it('lock_timeout first; no statement that cannot run in a transaction; no index', () => {
    expect(MIG.indexOf("SET LOCAL lock_timeout = '3s';")).toBeLessThan(MIG.indexOf('DO $pre4268$'));
    for (const w of ['CONCURRENTLY', 'VACUUM', 'COMMIT;', 'statement_timeout', 'CREATE INDEX']) expect(MIG).not.toContain(w);
  });

  it.each(Object.entries(CLAIMS))('%s: the new policy, and the answer keys of the statement it replaces', (name, [tbl, ev, merged]) => {
    const s = stmt(MIG, name);
    const old = stmt(read(`supabase/migrations/${merged}`), name);
    expect(keysOf(s)).toEqual(keysOf(old));
    expect(s).not.toMatch(/attempts\s*<\s*5/);
    expect(s).not.toMatch(/attempts\s*>=\s*5/);
    expect(s).not.toContain("interval '2 days'");
    expect(s).toContain("AND (x.lease_until IS NULL OR x.lease_until <= now() + interval '1 minute')   /*LEASE:free*/");
    expect(s).toContain("AND (x.next_attempt_at IS NULL OR x.next_attempt_at <= now() + interval '1 minute')   /*DUE:next*/");
    expect(s).toContain('first_attempt_at = coalesce(n.first_attempt_at, now()),   /*FIRST:keep*/');
    expect(s).toContain('next_attempt_at = now() + public._security_notice_backoff(n.attempts + 1)   /*NEXT:claim*/');
    expect(s).toContain('AND x.first_attempt_at <= now() - v_after   /*GIVEUP:time*/');
    expect(s).toContain('AND x.attempts >= v_min   /*GIVEUP:count*/');
    expect(s).toContain(`(x.status = 'failed' AND x.alerted_at IS NOT NULL AND x.${ev} < now() - interval '90 days')`);
    expect(s).toContain(`UPDATE public.${tbl} n`);
    expect(s.indexOf("IF auth.role() IS DISTINCT FROM 'service_role' THEN")).toBeLessThan(s.indexOf('_security_notice_giveup'));
  });

  it('the policy constants: backoff 5, 5, 10, 15, 30, then 60 minutes; give up after 24 hours AND 8 claims (owner question Q1)', () => {
    const b = stmt(MIG, '_security_notice_backoff');
    expect([...b.matchAll(/THEN interval '(\d+) minutes'/g)].map((m) => Number(m[1]))).toEqual([5, 5, 10, 15, 30]);
    expect(b).toContain("ELSE interval '60 minutes' END");
    expect(stmt(MIG, '_security_notice_giveup')).toContain("SELECT interval '24 hours', 8");
    expect(GEN).toContain("GIVEUP_AFTER = '24 hours'");
    expect(GEN).toContain('GIVEUP_MIN_CLAIMS = 8');
    expect(GEN).toContain('INCLUDE_ACCOUNT_COPY = True');
  });

  it('the list: one writer of gave_up_at and alert_tried_at; SKIP LOCKED and the outer filter, per copy', () => {
    const s = stmt(MIG, 'security_notice_gave_up_list');
    for (const m of ['/*GAVEUP:write*/', '/*TRIED:write*/', '/*OFFER:skip*/', '/*OFFER:outer*/', '/*OFFER:inner*/']) {
      expect(s.split(m)).toHaveLength(4);
    }
    expect(s.split('gave_up_at = coalesce(n.gave_up_at, now()),').length).toBe(4);
    expect(s.split('FOR UPDATE SKIP LOCKED)   /*OFFER:skip*/').length).toBe(4);
    expect(MIG.split('gave_up_at = ').length - 1).toBe(3);
    expect(MIG.split('alert_tried_at = now()').length - 1).toBe(3);
  });

  it('the acknowledgement: failed rows not yet acknowledged only, at most 500 ids, NULL refused', () => {
    const s = stmt(MIG, 'security_notice_gave_up_ack');
    expect(s).toContain('IF p_ids IS NULL OR cardinality(p_ids) > 500 THEN   /*ACK:cap*/');
    expect(s.split("WHERE n.id = ANY (p_ids) AND n.status = 'failed' AND n.alerted_at IS NULL;   /*ACK:scope*/")).toHaveLength(4);
  });

  it('grants: revoked from every API role; only the four service_role functions granted, each a checked SECURITY DEFINER', () => {
    const creates = [...MIG.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(/g)].map((m) => m[1]);
    expect(creates.sort()).toEqual(['_security_notice_backoff', '_security_notice_giveup', ...Object.keys(CLAIMS),
      'security_notice_gave_up_ack', 'security_notice_gave_up_list'].sort());
    for (const n of creates) {
      expect(MIG).toMatch(new RegExp(`REVOKE ALL ON FUNCTION public\\.${n}\\([^)]*\\) FROM PUBLIC, anon, authenticated, service_role;`));
      const s = stmt(MIG, n);
      expect(s).toContain("SET search_path = ''");
      if (n.startsWith('_')) {
        expect(s).not.toContain('SECURITY DEFINER');
        expect(MIG).not.toMatch(new RegExp(`GRANT EXECUTE ON FUNCTION public\\.${n}\\(`));
      } else {
        expect(s).toContain('SECURITY DEFINER');
        expect(s).toMatch(/\nBEGIN\n {2}IF auth\.role\(\) IS DISTINCT FROM 'service_role' THEN {3}\/\*CALLER:[a-z_]+\*\/\n {4}RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';/);
        expect([...MIG.matchAll(new RegExp(`GRANT EXECUTE ON FUNCTION public\\.${n}\\([^)]*\\) TO (\\w+);`, 'g'))].map((m) => m[1])).toEqual(['service_role']);
      }
    }
    expect(MIG).not.toMatch(/GRANT [A-Z, ]+ ON TABLE/);
  });
});

describe('BACKLOG-4268: the rollback', () => {
  it.each(Object.entries(CLAIMS))('puts back %s byte for byte with its grants', (name, [, , merged]) => {
    const src = read(`supabase/migrations/${merged}`);
    const old = stmt(src, name);
    const withGrants = src.slice(src.indexOf(old), src.indexOf(`GRANT EXECUTE ON FUNCTION public.${name}(integer) TO service_role;`, src.indexOf(old)))
      + `GRANT EXECUTE ON FUNCTION public.${name}(integer) TO service_role;`;
    expect(ROLLBACK.split(withGrants)).toHaveLength(2);
  });

  it('refuses on bodies before it names a new column; then while 20261210110000 is applied; then while an alert is unacknowledged', () => {
    const first = ROLLBACK.indexOf("RAISE EXCEPTION 'ROLLBACK");
    const pre = ROLLBACK.slice(ROLLBACK.indexOf('DO $pre4268rb$'), first);
    for (const c of ['next_attempt_at', 'first_attempt_at', 'gave_up_at', 'alerted_at', 'alert_tried_at']) expect(pre).not.toContain(c);
    const v4a = ROLLBACK.indexOf("m.version = '20261210110000'");
    expect(v4a).toBeGreaterThan(first);
    expect(ROLLBACK.indexOf('a given-up notice is stored whose alert was not acknowledged')).toBeGreaterThan(v4a);
    expect(GEN).toContain("V4A = '20261210110000'");
  });
});
