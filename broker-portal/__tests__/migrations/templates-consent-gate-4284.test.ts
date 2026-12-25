/**
 * BACKLOG-4284 PR-5 — migration 20261217120000 (approval page version 3: the consent gate of the checklist template
 * tools), read as text.
 *
 * Holds: the bump is 2 -> 3 only (any other version refuses); it runs after LOCK of the request table and after the
 * pre-check, with lock_timeout first; the migration creates, replaces, drops and grants nothing; the bodies it relies on
 * (the gate, the message permission, the expiring trigger, PR-2's attach tool) are pinned at the md5 of the files that
 * wrote them; no later migration redefines the gate or changes the setting; the rollback refuses while a version-3
 * connection exists and puts 2 back; PR-2's rollback refuses while this version is in the ledger. CI has no database:
 * behaviour is proven by the rolled-back hosted-test call supabase/tests/backlog-4284/harness-4284c-c9b.sql (C9b).
 */

import { createHash } from 'crypto';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const V = '20261217120000';
const MIGDIR = 'supabase/migrations';
const FILE = `${MIGDIR}/${V}_backlog_4284_templates_consent_gate.sql`;
const ROLLBACK = `supabase/tests/backlog-4284/rollback-${V}.sql`;
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const SQL = read(FILE);
const RB = read(ROLLBACK);
const md5 = (s: string): string => createHash('md5').update(s, 'utf8').digest('hex');
const MIGRATIONS = readdirSync(join(REPO, MIGDIR)).filter((f) => f.endsWith('.sql')).sort();

/** md5 of the body of public.<name> in a migration file (exactly one CREATE of it there) */
function bodyMd5(file: string, name: string): string {
  const all = [...read(`${MIGDIR}/${file}`).matchAll(new RegExp(`CREATE OR REPLACE FUNCTION public\\.${name}\\([\\s\\S]*?AS (\\$\\w*\\$)([\\s\\S]*?)\\1`, 'g'))];
  if (all.length !== 1) throw new Error(`${name} in ${file}: ${all.length} CREATE statements`);
  return md5(all[0][2]);
}
/** the files that CREATE public.<name>, in version order */
const writersOf = (name: string): string[] =>
  MIGRATIONS.filter((f) => new RegExp(`CREATE OR REPLACE FUNCTION public\\.${name}\\(`).test(read(`${MIGDIR}/${f}`)));

const PINNED: Array<[string, string, string]> = [
  ['_mcp_templates_min_notice', '()', '20261217100000_backlog_4284_templates_read_side.sql'],
  ['_mcp_conn_templates', '(uuid)', '20261217100000_backlog_4284_templates_read_side.sql'],
  ['_mcp_conn_reads_messages', '(uuid)', '20261123140000_backlog_4263_mcp_message_tools.sql'],
  ['_mcp_notice_change_expires_requests', '()', '20261123150000_backlog_4263_ai_approval_notice_2.sql'],
  ['mcp_attach_template', '(text,bytea,text,text,text,text)', '20261217110000_backlog_4284_templates_write_side.sql'],
];

describe('migration 20261217120000 (approval page version 3)', () => {
  it.each(PINNED)('pins %s%s at the body its last writer %s wrote', (name, sig, file) => {
    expect(writersOf(name).pop()).toBe(file);
    expect(SQL).toContain(`('public.${name}${sig}', '${bodyMd5(file, name)}')`);
  });

  it('the gate is min notice 3 since 20261217100000 and the post-check holds it there with no API role', () => {
    expect(read(`${MIGDIR}/20261217100000_backlog_4284_templates_read_side.sql`)).toMatch(
      /FUNCTION public\._mcp_templates_min_notice\(\)\nRETURNS integer LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS \$fn\$\n {2}SELECT 3\n\$fn\$;/,
    );
    expect(SQL).toContain("('min notice is 3', public._mcp_templates_min_notice() = 3)");
    expect(SQL).toContain("NOT has_function_privilege('anon', p.oid, 'EXECUTE')");
  });

  it('creates, replaces, drops, alters and grants nothing', () => {
    const code = SQL.split('\n').filter((l) => !l.startsWith('--')).join('\n');
    expect(code).not.toMatch(/\b(CREATE|DROP|ALTER|GRANT|REVOKE|TRUNCATE)\b/);
    expect(code).not.toMatch(/\bINSERT\b|\bDELETE\b/);
    expect(code.match(/\bUPDATE public\./g)).toEqual(['UPDATE public.']);
  });

  it('order: lock_timeout first, pre-check, LOCK of the request table, the bump, post-check', () => {
    const at = (s: string) => {
      const i = SQL.indexOf(s);
      if (i < 0 || SQL.indexOf(s, i + 1) >= 0) throw new Error(`not exactly once: ${s}`);
      return i;
    };
    const code = SQL.split('\n').filter((l) => l.trim() !== '' && !l.startsWith('--'));
    expect(code[0]).toBe("SET LOCAL lock_timeout = '3s';");
    const order = [
      "SET LOCAL lock_timeout = '3s';",
      'DO $pre4284c$',
      'LOCK TABLE public.mcp_authorization_requests IN EXCLUSIVE MODE;',
      'DO $bump4284c$',
      'DO $post4284c$',
    ].map(at);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
  });

  it('the bump: version 2 only, read FOR UPDATE, set to 3 on the single settings row; any other version refuses', () => {
    expect(SQL).toContain('SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;');
    expect(SQL).toContain('IF v IS DISTINCT FROM 2 THEN');
    expect(SQL).toContain('UPDATE public.mcp_settings s SET notice_version = 3, updated_at = now() WHERE s.id;');
    expect(SQL).toMatch(/IF \(SELECT s\.notice_version FROM public\.mcp_settings s WHERE s\.id\) IS DISTINCT FROM 2 THEN +\/\*PRE:version\*\//);
    expect(SQL).toContain("IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261217120000') THEN");
    expect(SQL).toContain("('version is 3', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 3)");
    expect(SQL).toContain("WHERE q.status = 'pending' AND q.expires_at > '-infinity'");
  });

  it('the expiring trigger is required, enabled, on mcp_settings', () => {
    expect(SQL).toContain("t.tgname = 'mcp_settings_notice_change_expires_requests' AND NOT t.tgisinternal AND t.tgenabled = 'O'");
  });

  it('no later migration redefines the gate, the message permission or the trigger, or sets the notice version', () => {
    const later = MIGRATIONS.filter((f) => f.slice(0, 14) > V);
    for (const f of later) {
      const t = read(`${MIGDIR}/${f}`);
      for (const [name] of PINNED) expect([f, new RegExp(`FUNCTION public\\.${name}\\(`).test(t)]).toEqual([f, false]);
      // BACKLOG-4276 PR-3: the one later bump, 3 -> 4 (the team wording; claims 007dc7dc, 3b820590), refusing unless 3 —
      // its guard is checked in team-readers-4276.test.ts; every other later migration still must not set the version
      if (f === '20261220170000_backlog_4276_team_wording.sql') continue;
      // BACKLOG-4275 PR-2a re-creates get_my_cloud_autosave_state, whose body compares the Keepr Cloud settings row's own
      // notice version (`s.notice_version = v_cur`): a comparison of another table, not a write of the approval version
      // BACKLOG-4275 PR-2b re-creates set_my_cloud_autosave unchanged in that part: turning Keepr Cloud on writes the
      // Keepr Cloud settings row's own notice version (`SET enabled = true, notice_version = p_notice_version`), not the
      // approval version (mcp_settings)
      const u = f === '20261221110000_backlog_4275_file_writes.sql' ? t.split('s.notice_version = v_cur').join('')
        : f === '20261221115000_backlog_4275_files_off.sql' ? t.split('SET enabled = true, notice_version = p_notice_version').join('') : t;
      expect([f, /notice_version\s*=/.test(u)]).toEqual([f, false]);
    }
  });

  it('every gate on a connection version in the migrations is one of the two known ones (messages >= 2, templates >= min notice)', () => {
    const hits: string[] = [];
    for (const f of MIGRATIONS) {
      for (const l of read(`${MIGDIR}/${f}`).split('\n')) {
        if (/\bc\.notice_version\s*(>=|>|=|<)/.test(l) && !l.trim().startsWith('--')) hits.push(`${f}: ${l.trim()}`);
      }
    }
    expect(hits).toEqual([
      '20261123140000_backlog_4263_mcp_message_tools.sql: AND c.notice_version >= 2)   /*PERM:version*/',
      '20261217100000_backlog_4284_templates_read_side.sql: AND c.notice_version >= public._mcp_templates_min_notice())   /*TPLGATE:version*/',
      // BACKLOG-4276 T2: the team tools' own gate (_mcp_team_min_notice, 4: above today's page)
      '20261220160000_backlog_4276_team_readers.sql: AND c.notice_version >= public._mcp_team_min_notice())                         /*TEAMCONN:version*/',
      // BACKLOG-4276 team connect: T2's gate again (the function is replaced, its gate is not changed), and the templates
      // gate read the other way: which connections connecting again would help
      '20261220200000_backlog_4276_team_connect.sql: AND c.notice_version >= public._mcp_team_min_notice())                         /*TEAMCONN:version*/',
      '20261220200000_backlog_4276_team_connect.sql: AND c.notice_version < public._mcp_templates_min_notice()                  /*RECONNECT:version*/',
      // BACKLOG-4275 PR-1: the files gate (_mcp_files_min_notice, 5: above today's page)
      '20261221100000_backlog_4275_files_gate.sql: AND c.notice_version >= public._mcp_files_min_notice())   /*FILESGATE:version*/',
    ]);
  });
});

describe('rollback-20261217120000.sql', () => {
  it('lock_timeout first, then the request table lock, the pre-check, 3 -> 2, the ledger row, the post-check', () => {
    const code = RB.split('\n').filter((l) => l.trim() !== '' && !l.startsWith('--'));
    expect(code[0]).toBe("SET LOCAL lock_timeout = '3s';");
    expect(code[1]).toBe('LOCK TABLE public.mcp_authorization_requests IN EXCLUSIVE MODE;');
    const i = (s: string) => RB.indexOf(s);
    expect(i('DO $pre4284crb$')).toBeLessThan(i('UPDATE public.mcp_settings s SET notice_version = 2'));
    expect(i('UPDATE public.mcp_settings s SET notice_version = 2')).toBeLessThan(i("DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261217120000';"));
    expect(i("DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261217120000';")).toBeLessThan(i('DO $post4284crb$'));
  });

  it('refuses while any connection holds version 3 or later, when the setting is not 3, or when a later version is in the ledger', () => {
    expect(RB).toContain('SELECT count(*) INTO n FROM public.mcp_connections c WHERE c.notice_version >= 3;');
    expect(RB).toContain('IF v IS DISTINCT FROM 3 THEN');
    expect(RB).toContain("IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217120000') THEN");
    expect(RB).toContain('UPDATE public.mcp_settings s SET notice_version = 2, updated_at = now() WHERE s.id AND s.notice_version = 3;');
    expect(RB).toContain("('version is 2', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) = 2)");
  });

  it("PR-2's rollback refuses while this version is in the ledger (so this rollback runs first)", () => {
    expect(read('supabase/tests/backlog-4284/rollback-20261217110000.sql')).toContain(
      "IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217110000') THEN",
    );
  });
});
