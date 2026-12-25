/**
 * BACKLOG-4276 PR-2 (T2) — migration 20261220160000 (broker AI team tools, database side). CI has no database: file
 * text only. The rolled-back database controls are supabase/tests/backlog-4276/harness-4276t2-controls-*.sql.
 *
 * TEXT checks: they read the generated SQL and execute nothing.
 * 1. The generator is registered (ci.yml gates; apply-wrappers CASES).
 * 2. Grants: the five tools and mcp_team_access EXECUTE anon only; the readers postgres only; the rule and the shown set
 *    mcp_reader only; nothing else to any API role.
 * 3. Readers: owner mcp_reader, STABLE SECURITY DEFINER, the brokerage rule re-checked first; no cloud_ object (and no
 *    portal team tool file names one); never is_checked (the agent's own tick); the brokerage's ticks only.
 * 4. The shown set: never 'uploading', the latest version only; every reader that reads transaction_submissions uses it;
 *    the list reuses the Reports row function.
 * 5. The brokerage rule: one rule, every predicate ANDed and bound to the same membership, the explicit organization
 *    checked; read on every call (the gate), before the call is logged against the brokerage or counted.
 * 6. Every tool: secret, its own name at _mcp_enter, the approval-page version, arguments, the gate, the reader.
 * 7. _mcp_enter: a team tool needs 'mcp:team'; the call-log tool list is the earlier list plus the five.
 * 8. Notes, message and attachment counts are filtered by the submission read (four whole lines pinned).
 * 9. Approval-page version 4 is reserved for the team wording (pm_comments 007dc7dc on BACKLOG-4276): no migration but a
 *    later BACKLOG-4276 one that refuses unless the page is 3 may set mcp_settings.notice_version to 4 or more.
 */
import { readdirSync, readFileSync, existsSync, statSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261220160000';
const MIG = read(`supabase/migrations/${V}_backlog_4276_team_readers.sql`);
const stmt = (name: string): string => {
  const start = MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`);
  expect(start).toBeGreaterThan(0);
  expect(MIG.indexOf(`CREATE OR REPLACE FUNCTION public.${name}(`, start + 1)).toBe(-1);
  const end = MIG.indexOf('\n$fn$;\n', start);
  expect(end).toBeGreaterThan(start);
  return MIG.slice(start, end);
};
const flat = (s: string): string =>
  s
    .slice(s.indexOf('$fn$') + 4)
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/--[^\n]*/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
// the line directly above `CREATE OR REPLACE FUNCTION public.<fn>(`
const lineBefore = (fn: string): string => {
  const lines = MIG.split('\n');
  const i = lines.findIndex((l) => l.startsWith(`CREATE OR REPLACE FUNCTION public.${fn}(`));
  expect(i).toBeGreaterThan(0);
  return lines[i - 1];
};
const grantsTo = (fn: string): string[] =>
  [...MIG.matchAll(new RegExp(`GRANT EXECUTE ON FUNCTION public\\.${fn}\\([^)]*\\) TO ([\\w, ]+);`, 'g'))].map((m) => m[1]);

const READERS = ['_mcp_r_team_brokerages', '_mcp_r_team_submissions', '_mcp_r_team_submission', '_mcp_r_team_missing', '_mcp_r_team_report'];
const TOOLS: Array<[string, string]> = [
  ['list_team_brokerages', 'mcp_team_list_brokerages'],
  ['list_team_submissions', 'mcp_team_list_submissions'],
  ['get_team_submission', 'mcp_team_get_submission'],
  ['list_missing_items', 'mcp_team_list_missing_items'],
  ['team_report', 'mcp_team_report'],
];
const RECHECK =
  "  IF p_org IS NULL OR (public._mcp_team_org(auth.uid(), p_org) ->> 'organization_id') IS DISTINCT FROM p_org::text THEN   /*READER:recheck*/";

describe('BACKLOG-4276 T2 migration 20261220160000', () => {
  it('the generator is registered in CI and its apply file in the apply-wrapper cases', () => {
    const ci = read('.github/workflows/ci.yml');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t2.py" check');
    expect(ci).toContain('gate "$T/backlog-4276/gen_t2.py" selftest');
    expect(read('broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts')).toContain(`supabase/tests/backlog-4276/apply-${V}.sql`);
  });

  it('grants: tools and mcp_team_access anon only, readers postgres only, the rule and the shown set mcp_reader only', () => {
    for (const [tool, fn] of TOOLS) {
      expect(grantsTo(fn)).toEqual(['anon']);
      expect(MIG).toContain(`-- Intentionally callable by anon: MCP tool call ${tool} from the broker portal server`);
      expect(lineBefore(fn)).toMatch(/^-- Intentionally callable by anon: \S/);
      expect(stmt(fn).split('\n')[1]).toBe("RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$");
    }
    expect(grantsTo('mcp_team_access')).toEqual(['anon']);
    // the Migration Grants Check needs the marker on every function granted to anon, mcp_team_access included
    expect(lineBefore('mcp_team_access')).toBe(
      '-- Intentionally callable by anon: the broker portal server asks whether a connection is a team connection for its tool list (portal secret and token checked inside)',
    );
    const anonGranted = [...MIG.matchAll(/GRANT EXECUTE ON FUNCTION public\.(\w+)\([^)]*\) TO anon;/g)].map((m) => m[1]).sort();
    expect(anonGranted).toEqual(['mcp_team_access', ...TOOLS.map(([, fn]) => fn)].sort());
    for (const fn of anonGranted) expect(lineBefore(fn)).toMatch(/^-- Intentionally callable by anon: \S/);
    for (const r of READERS) expect(grantsTo(r)).toEqual(['postgres']);
    expect(grantsTo('_mcp_team_org')).toEqual(['mcp_reader']);
    expect(grantsTo('_mcp_team_visible')).toEqual(['mcp_reader']);
    for (const fn of ['_mcp_team_min_notice', '_mcp_conn_team', '_mcp_team_gate', '_mcp_team_run']) expect(grantsTo(fn)).toEqual([]);
    // every new function revokes from every API role
    const created = [...MIG.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(/g)].map((m) => m[1]).filter((n) => n !== '_mcp_enter');
    expect(created).toHaveLength(17);
    for (const n of created) expect(MIG).toMatch(new RegExp(`REVOKE ALL ON FUNCTION public\\.${n}\\([^)]*\\) FROM PUBLIC, anon, authenticated, service_role;`));
  });

  it('readers: owner mcp_reader, STABLE SECURITY DEFINER, the brokerage rule first', () => {
    const a = MIG.indexOf('SET ROLE mcp_reader;');
    const b = MIG.indexOf('RESET ROLE;');
    for (const r of READERS) {
      const s = stmt(r);
      expect(MIG.indexOf(s)).toBeGreaterThan(a);
      expect(MIG.indexOf(s)).toBeLessThan(b);
      expect(s.split('\n')[1]).toBe("RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$");
      if (r === '_mcp_r_team_brokerages') expect(s).toContain('v jsonb := public._mcp_team_org(auth.uid(), NULL);');
      else expect(s.split('BEGIN\n')[1].split('\n')[0]).toBe(RECHECK);
    }
  });

  // the cloud_ tripwire: a team reader that names a cloud_ object (the agent's own Keepr Cloud copy, e.g. cloud_deals
  // joined by organization_id) is the likely wrong build; so is a portal team tool that does
  it('no team reader names a cloud_ object, and no portal team tool file does', () => {
    for (const r of READERS) expect(stmt(r)).not.toMatch(/cloud_/i);
    const dir = join(REPO, 'broker-portal/lib/mcp/tools');
    const files = existsSync(dir)
      ? readdirSync(dir)
          .filter((f) => f.startsWith('team'))
          .flatMap((f) => (statSync(join(dir, f)).isDirectory() ? readdirSync(join(dir, f)).map((x) => join(f, x)) : [f]))
      : [];
    for (const f of files) expect(read(`broker-portal/lib/mcp/tools/${f}`)).not.toMatch(/cloud_/);
  });

  it("ticks: the brokerage's own (reviewer_checked), never the agent's (is_checked)", () => {
    for (const fn of [...READERS, '_mcp_team_org', '_mcp_team_visible', '_mcp_team_gate', '_mcp_team_run']) expect(stmt(fn)).not.toContain('is_checked');
    expect(stmt('_mcp_r_team_submission')).toContain("'broker_checked', i.reviewer_checked,");
    expect(stmt('_mcp_r_team_submission')).toContain('(count(*) FILTER (WHERE i.is_required AND i.reviewer_checked))::integer AS req_ok');
    expect(stmt('_mcp_r_team_missing')).toContain('AND i.is_required AND NOT i.reviewer_checked) x');
    for (const r of ['_mcp_r_team_submission', '_mcp_r_team_missing']) expect(stmt(r)).toContain('h.removed_at_review_at IS NULL');
  });

  it("the shown set: never 'uploading', the latest version only; every reader uses it; the list is the Reports rows", () => {
    const vis = stmt('_mcp_team_visible').split('\n');
    expect(vis).toContain("     AND s.status <> 'uploading'                                                                   /*VIS:not_uploading*/");
    expect(vis).toContain(
      "                      WHERE c.parent_submission_id = s.id AND c.status <> 'uploading' AND c.organization_id = p_org)",
    );
    expect(vis).toContain('     AND NOT EXISTS (SELECT 1 FROM public.transaction_submissions c                                /*VIS:latest*/');
    for (const r of ['_mcp_r_team_submission', '_mcp_r_team_missing', '_mcp_r_team_report']) {
      const s = stmt(r);
      expect(s).toContain('public._mcp_team_visible(p_org)');
      expect(s.split('public.transaction_submissions').length).toBe(s.split('IN (SELECT v.submission_id FROM public._mcp_team_visible(p_org) v)').length);
    }
    expect(stmt('_mcp_r_team_submissions')).toContain('public.broker_report_submissions_rows_multi(p_org, NULL::uuid, v_st, v_ag,');
    expect(stmt('_mcp_r_team_submissions')).not.toContain('public.transaction_submissions');
  });

  it('the brokerage rule: one rule, eleven ANDed predicates bound to one membership, the explicit organization checked', () => {
    const body = flat(stmt('_mcp_team_org'));
    const m = body.match(
      /^WITH q AS \( SELECT m\.organization_id AS org, o\.name, m\.role FROM public\.organization_members m JOIN public\.organizations o ON o\.id = m\.organization_id JOIN public\.org_ai_settings s ON s\.organization_id = m\.organization_id WHERE (.*?)\), p AS \(SELECT q\.org FROM q WHERE q\.org = p_org\) SELECT jsonb_build_object\( 'organization_id', CASE WHEN p_org IS NOT NULL THEN \(SELECT p\.org FROM p\) WHEN \(SELECT count\(\*\) FROM q\) = 1 THEN \(SELECT q\.org FROM q\) END, /,
    );
    expect(m).not.toBeNull();
    const where = (m as RegExpMatchArray)[1].trim();
    expect(where).not.toMatch(/\b(OR|NOT)\b/i);
    expect(where.split(/\s+AND\s+/).map((c) => c.trim()).sort()).toEqual(
      [
        'm.user_id = p_uid',
        'p_uid = auth.uid()',
        "m.role IN ('broker', 'admin', 'it_admin')",
        "m.license_status = 'active'",
        'o.personal_owner_user_id IS NULL',
        's.team_tools_enabled',
        "coalesce(public._org_feature_allowed(m.organization_id, 'ai_team_tools'), false)",
        "coalesce(public._org_feature_allowed(m.organization_id, 'broker_portal_access'), false)",
        "coalesce(public._org_feature_allowed(m.organization_id, 'broker_reports'), false)",
        "public.org_report_scope(m.organization_id) = 'all'",
        'public.can_review_submission(m.organization_id)',
      ].sort(),
    );
    expect(stmt('_mcp_team_org').split('\n')[1]).toBe("RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$");
  });

  it('the gate reads the rule on every call, then logs the brokerage, then counts it (60 a minute)', () => {
    const g = stmt('_mcp_team_gate');
    const rule = '    v_o := public._mcp_team_org(g.user_id, p_org);                                               /*GATE:org_rule*/';
    expect(g.split('\n').filter((l) => l === rule)).toHaveLength(1);
    const pos = [
      g.indexOf(rule),
      g.indexOf('UPDATE public.mcp_call_log SET organization_id = v_org WHERE id = g.call_id;'),
      g.indexOf("public._mcp_bump('call_org_team:' || v_org::text, interval '1 minute', 60)"),
    ];
    expect(pos[0]).toBeGreaterThan(0);
    expect(pos[1]).toBeGreaterThan(pos[0]);
    expect(pos[2]).toBeGreaterThan(pos[1]);
    expect(g).toContain("PERFORM set_config('transaction_read_only', 'on', true);");
    // the brokerage it goes on with is the one the rule returned, never the one asked for
    expect(g.split('\n').filter((l) => l === "  v_org := (v_o ->> 'organization_id')::uuid;")).toHaveLength(1);
    expect(g.split('v_org :=')).toHaveLength(2);
  });

  it('notes, message count and attachment count are those of the submission read', () => {
    const s = stmt('_mcp_r_team_submission');
    const lines = s.split('\n');
    for (const l of [
      "           'message_count', (SELECT count(*) FROM public.submission_messages m WHERE m.submission_id = s.id),       /*COUNT:messages*/",
      "           'attachment_count', (SELECT count(*) FROM public.submission_attachments a WHERE a.submission_id = s.id), /*COUNT:attachments*/",
      "           'notes_total', (SELECT count(*) FROM public.submission_comments k WHERE k.submission_id = s.id),",
      '                WHERE k.submission_id = s.id',
    ])
      expect([l.trim(), lines.filter((x) => x === l).length]).toEqual([l.trim(), 1]);
    expect(s.split('.submission_id = s.id')).toHaveLength(5);
  });

  it.each(TOOLS)('tool %s (%s): secret, its own name at _mcp_enter, version, arguments, the gate, the reader', (tool, fn) => {
    const s = stmt(fn);
    const marks = [
      '_mcp_secret_ok(p_secret)',
      `_mcp_enter(p_at_digest, p_resource, '${tool}')`,
      '_mcp_conn_team(g.connection_id)',
      '/*TOOL:args*/',
      ...(tool === 'list_team_brokerages' ? [] : ['public._mcp_team_gate(g, p_organization_id, v_t0)']),
      tool === 'list_team_brokerages'
        ? `public._mcp_team_run(g, NULL::uuid, '${tool}'`
        : `public._mcp_team_run(g, (v_o ->> 'organization_id')::uuid, '${tool}'`,
    ];
    const pos = marks.map((x) => s.indexOf(x));
    for (const x of marks) expect(s.split(x)).toHaveLength(2);
    expect([...pos].sort((x, y) => x - y)).toEqual(pos);
  });

  it("_mcp_enter: a team tool needs 'mcp:team', every other tool keeps the T1 rule; the approval page for team tools is 4", () => {
    const e = stmt('_mcp_enter');
    expect(e).toContain(
      `AND CASE WHEN p_tool IN (${TOOLS.map(([t]) => `'${t}'`).join(', ')})\n              THEN c.scope = 'mcp:team'`,
    );
    expect(e).toContain("ELSE (c.scope IN ('mcp:read', 'mcp:todos') OR p_tool = 'get_status') END;");
    expect(stmt('_mcp_team_min_notice').split('\n')[2]).toBe('  SELECT 4');
    // the comparison itself, whole line: a lowered gate (e.g. min_notice() - 1) is red here, not only in the 4284 tripwire
    const conn = stmt('_mcp_conn_team').split('\n');
    expect(
      conn.filter((l) => l === '                    AND c.notice_version >= public._mcp_team_min_notice())                         /*TEAMCONN:version*/'),
    ).toHaveLength(1);
    expect(MIG.split('c.notice_version >=')).toHaveLength(2);
    expect(MIG).not.toMatch(/UPDATE\s+public\.mcp_settings/);
  });

  it('call log: the tool list is the earlier list (read from the migrations) plus the five; organization_id is new', () => {
    const files = readdirSync(join(REPO, 'supabase/migrations'))
      .filter((f) => f.endsWith('.sql') && f.slice(0, 14) < V)
      .sort();
    let before: string[] = [];
    for (const f of files) {
      const t = read(`supabase/migrations/${f}`);
      const i = t.lastIndexOf('ALTER TABLE public.mcp_call_log ADD CONSTRAINT mcp_call_log_tool_check');
      if (i >= 0) before = [...t.slice(i, t.indexOf(';', i)).matchAll(/'([a-z_]+)'/g)].map((m) => m[1]);
    }
    expect(before).toContain('list_checklist_templates');
    expect(before).toContain('attach_template');
    const i = MIG.lastIndexOf('ALTER TABLE public.mcp_call_log ADD CONSTRAINT mcp_call_log_tool_check');
    const after = [...MIG.slice(i, MIG.indexOf(';', i)).matchAll(/'([a-z_]+)'/g)].map((m) => m[1]);
    expect(after).toEqual([...before, ...TOOLS.map(([t]) => t)]);
    expect(MIG).toContain('ALTER TABLE public.mcp_call_log ADD COLUMN organization_id uuid NULL;');
  });
});

// ------------------------------------------------------------------------------------------------ approval-page version 4
// Claims on record (pm_comments 007dc7dc on BACKLOG-4276): 4 = BACKLOG-4276 PR-3 team wording; 5 = BACKLOG-4275
// attachments; each bump refuses unless the page is the version before it. Team tools open at 4 (_mcp_team_min_notice),
// so a bump to 4 or more that is not the team-wording migration would open them without the team wording. The version-5
// migration has to be added below by name when it exists, and its page has to keep the team paragraph.
type Bump = { file: string; value: string };
// BACKLOG-4276 PR-3 (SR delta 52569254 S3): every rule below reads the code with comments removed, line and block, also
// inside DO and function bodies (a guard written only in a comment is no guard).
// SR 96220d83 S1: a scanner in one pass, so a comment marker inside a literal or inside another comment hides nothing.
// '...' strings ('' escapes; E'...' also backslash escapes) and "..." identifiers are kept as they are. A $tag$...$tag$
// body closes at the first $tag$, as Postgres reads it, and its inside is scanned the same way (DO and function bodies
// are code). -- comments run to the end of the line; /* */ comments nest and become one space. Anything unterminated
// string, identifier or block comment throws, since it would hide the rest of the file; an unclosed body is code.
const stripComments = (text: string): string => {
  const out: string[] = [];
  let i = 0;
  let from = 0;
  const n = text.length;
  const keepTo = (j: number) => {
    out.push(text.slice(from, j));
    from = j;
  };
  while (i < n) {
    const c = text[i];
    const d = text[i + 1];
    if (c === '-' && d === '-') {
      keepTo(i);
      const e = text.indexOf('\n', i);
      i = from = e < 0 ? n : e;
    } else if (c === '/' && d === '*') {
      keepTo(i);
      let depth = 0;
      let j = i;
      do {
        if (j >= n) throw new Error(`unterminated block comment at ${i}`);
        if (text[j] === '/' && text[j + 1] === '*') (depth++, (j += 2));
        else if (text[j] === '*' && text[j + 1] === '/') (depth--, (j += 2));
        else j++;
      } while (depth > 0);
      out.push(' ');
      i = from = j;
    } else if (c === "'" || c === '"') {
      const backslash = c === "'" && /[Ee]/.test(text[i - 1] ?? '') && !/[A-Za-z0-9_$]/.test(text[i - 2] ?? '');
      let j = i + 1;
      for (;;) {
        if (j >= n) throw new Error(`unterminated ${c === '"' ? 'quoted identifier' : 'string'} at ${i}`);
        if (backslash && text[j] === '\\') j += 2;
        else if (text[j] === c && text[j + 1] === c) j += 2;
        else if (text[j] === c) break;
        else j++;
      }
      i = j + 1;
    } else if (c === '$' && !/[A-Za-z0-9_$]/.test(text[i - 1] ?? '')) {
      const m = /^\$([A-Za-z_][A-Za-z0-9_]*)?\$/.exec(text.slice(i, i + 64));
      if (!m) {
        i++;
        continue;
      }
      // an unclosed body (a fragment) is scanned as code to the end: that hides nothing
      const found = text.indexOf(m[0], i + m[0].length);
      const close = found < 0 ? n : found;
      keepTo(i + m[0].length);
      out.push(stripComments(text.slice(from, close)));
      i = from = close;
      keepTo(Math.min(n, close + m[0].length));
      i = from;
    } else i++;
  }
  keepTo(n);
  return out.join('');
};
const settingsVersionWrites = (file: string, text: string): Bump[] => {
  const code = stripComments(text);
  const out: Bump[] = [];
  for (const m of code.matchAll(/UPDATE\s+(?:ONLY\s+)?(?:public\.)?mcp_settings\b[^;]*?\bSET\b([^;]*?)(?:\bWHERE\b[^;]*)?;/gi))
    for (const a of m[1].matchAll(/\bnotice_version\s*=\s*([^,;]+?)\s*(?:,|$)/gi)) out.push({ file, value: a[1].trim() });
  for (const m of code.matchAll(/INSERT\s+INTO\s+(?:public\.)?mcp_settings\s*\(([^)]*)\)/gi))
    if (/\bnotice_version\b/i.test(m[1])) out.push({ file, value: '(insert)' });
  for (const m of code.matchAll(/ALTER\s+TABLE\s+(?:ONLY\s+)?(?:public\.)?mcp_settings\b[^;]*?\bnotice_version\b[^;]*?\bSET\s+DEFAULT\s+([^;\s,]+)/gi))
    out.push({ file, value: m[1] });
  return out;
};
// The one migration later than T2 allowed to name mcp_settings and notice_version together: the team-wording bump
// (BACKLOG-4276 PR-3, version 20261220170000, claim 3b820590). The version-5 migration (BACKLOG-4275) is added here by
// name when it exists, with its own guard rule (refuse unless 4) and a page that keeps the team paragraph.
const TEAM_WORDING = '20261220170000_backlog_4276_team_wording.sql';
const LATER_ALLOWED = [TEAM_WORDING];
/** Later migrations that READ the setting and never write the table (by file name): any write statement on mcp_settings,
 * of any column, is a problem. 20261220200000: approve stamps the version on a connection, as before. */
const TEAM_CONNECT = '20261220200000_backlog_4276_team_connect.sql';
/** 20270105100000: the same two connect-page functions with one more check; they read the version as before. */
const SWITCH_ENFORCE = '20270105100000_backlog_4297_ai_connections_enforce.sql';
const LATER_READS_ONLY = [TEAM_CONNECT, SWITCH_ENFORCE];
const SETTINGS_WRITE =
  /\b(?:UPDATE|INSERT\s+INTO|MERGE\s+INTO|DELETE\s+FROM|ALTER\s+TABLE|TRUNCATE(?:\s+TABLE)?|COPY)\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:public\.)?mcp_settings\b/i;
const TEAM_BUMP = 'UPDATE public.mcp_settings s SET notice_version = 4, updated_at = now() WHERE s.id';
/** The allow-listed bump's guard, read on the comment-stripped code: the setting is read FOR UPDATE into v, a refusal
 * unless v is 3 comes before the one write, and every statement that writes and names notice_version is that write. */
const guardProblems = (file: string, text: string): string[] => {
  const code = stripComments(text);
  const bad: string[] = [];
  const writes = code
    .split(';')
    .map((s) => s.replace(/\s+/g, ' ').trim())
    .filter((s) => /\bnotice_version\b/i.test(s))
    // a write keyword in the code itself: string literals (a privilege list) and row locks (FOR UPDATE) do not count
    .filter((s) => /\b(UPDATE|INSERT|ALTER|MERGE|COPY|DELETE)\b/i.test(s.replace(/'(?:[^']|'')*'/g, "''").replace(/\bFOR\s+UPDATE\b/gi, '')));
  if (writes.length !== 1 || writes[0] !== TEAM_BUMP) bad.push(`${file}: the only write of notice_version must be "${TEAM_BUMP}" (found ${JSON.stringify(writes)})`);
  const read = code.search(/SELECT\s+s\.notice_version\s+INTO\s+v\s+FROM\s+public\.mcp_settings\s+s\s+WHERE\s+s\.id\s+FOR\s+UPDATE\s*;/);
  const guard = code.search(/IF\s+v\s+IS\s+DISTINCT\s+FROM\s+3\s+THEN\s+RAISE\s+EXCEPTION\b/);
  const write = code.indexOf(TEAM_BUMP);
  if (read < 0 || guard < 0 || write < 0 || !(read < guard && guard < write)) bad.push(`${file}: no refusal unless 3 (read FOR UPDATE, then IF v IS DISTINCT FROM 3 THEN RAISE) before the write`);
  return bad;
};
/** Any migration later than T2 whose code names both mcp_settings and notice_version: allowed only by file name, and then
 * only with the guard. */
const laterProblems = (file: string, text: string): string[] => {
  if (!(file.slice(0, 14) > V)) return [];
  const code = stripComments(text);
  if (!(/\bmcp_settings\b/i.test(code) && /\bnotice_version\b/i.test(code))) return [];
  if (LATER_READS_ONLY.includes(file)) return SETTINGS_WRITE.test(code) ? [`${file}: allow-listed to read mcp_settings only, and writes it`] : [];
  if (!LATER_ALLOWED.includes(file)) return [`${file}: names mcp_settings and notice_version and is not allow-listed by file name`];
  return guardProblems(file, text);
};
const versionProblems = (file: string, text: string): string[] =>
  settingsVersionWrites(file, text)
    .filter((b) => !(/^\d+$/.test(b.value) && Number(b.value) < 4))
    .filter((b) => !(LATER_ALLOWED.includes(file) && b.value === '4' && guardProblems(file, text).length === 0))
    .map((b) => `${b.file}: sets mcp_settings.notice_version to ${b.value}`);

describe('approval-page version 4 is the team wording (claim 007dc7dc)', () => {
  const files = readdirSync(join(REPO, 'supabase/migrations'))
    .filter((f) => f.endsWith('.sql'))
    .sort();

  it('finds the bumps that exist (2, 3 and the team wording 4), so an empty result means something', () => {
    const all = files.flatMap((f) => settingsVersionWrites(f, read(`supabase/migrations/${f}`)));
    expect(all).toEqual([
      { file: '20261123150000_backlog_4263_ai_approval_notice_2.sql', value: '2' },
      { file: '20261217120000_backlog_4284_templates_consent_gate.sql', value: '3' },
      { file: TEAM_WORDING, value: '4' },
    ]);
  });

  it('no migration sets mcp_settings.notice_version to 4 or more, except the allow-listed team-wording one with its guard', () => {
    expect(files.flatMap((f) => versionProblems(f, read(`supabase/migrations/${f}`)))).toEqual([]);
  });

  it('no migration later than T2 names mcp_settings and notice_version unless allow-listed by file name, with its guard', () => {
    expect(files.filter((f) => f.slice(0, 14) > V && LATER_ALLOWED.includes(f))).toEqual([TEAM_WORDING]);
    expect(files.flatMap((f) => laterProblems(f, read(`supabase/migrations/${f}`)))).toEqual([]);
    expect(guardProblems(TEAM_WORDING, read(`supabase/migrations/${TEAM_WORDING}`))).toEqual([]);
  });

  it('the later-migration rule fires on the shapes the plain sweep misses (probes P3, P4, P5)', () => {
    const later = '20261230100000_backlog_4275_attachments.sql';
    const guard = 'DO $b$ DECLARE v smallint; BEGIN\n  SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;\n  IF v IS DISTINCT FROM 3 THEN\n    RAISE EXCEPTION \'no\';\n  END IF;\n';
    const end = 'END $b$;\n';
    const ok = guard + `  ${TEAM_BUMP};\n` + end;
    // P3: a row-constructor SET; P4: INSERT ... ON CONFLICT DO UPDATE SET; both invisible to the plain sweep
    const p3 = 'UPDATE public.mcp_settings SET (notice_version, updated_at) = (4, now()) WHERE id;';
    const p4 = 'INSERT INTO public.mcp_settings (id) VALUES (true) ON CONFLICT (id) DO UPDATE SET notice_version = 4;';
    expect(versionProblems(later, p3)).toEqual([]);
    expect(versionProblems(later, p4)).toEqual([]);
    expect(laterProblems(later, p3)).toHaveLength(1);
    expect(laterProblems(later, p4)).toHaveLength(1);
    // in the allow-listed file too: an extra write next to the real bump
    expect(laterProblems(TEAM_WORDING, ok + p3)).toHaveLength(1);
    expect(laterProblems(TEAM_WORDING, ok + p4)).toHaveLength(1);
    // P5: the guard only in a comment (a line comment, a trailing comment, a block comment)
    const bumpOnly = `DO $b$ BEGIN\n  ${TEAM_BUMP};\nEND $b$;\n`;
    expect(laterProblems(TEAM_WORDING, '-- IF v IS DISTINCT FROM 3 THEN RAISE EXCEPTION\n' + bumpOnly)).not.toEqual([]);
    expect(laterProblems(TEAM_WORDING, 'SELECT 1; -- SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE; IF v IS DISTINCT FROM 3 THEN RAISE EXCEPTION\n' + bumpOnly)).not.toEqual([]);
    expect(laterProblems(TEAM_WORDING, '/* SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE; IF v IS DISTINCT FROM 3 THEN RAISE EXCEPTION */\n' + bumpOnly)).not.toEqual([]);
    expect(versionProblems(TEAM_WORDING, '-- IF v IS DISTINCT FROM 3 THEN RAISE EXCEPTION\n' + bumpOnly)).toHaveLength(1);
    // the guard after the write, or refusing unless 2
    expect(laterProblems(TEAM_WORDING, `DO $b$ DECLARE v smallint; BEGIN\n  ${TEAM_BUMP};\n` + guard.split('BEGIN\n')[1] + end)).not.toEqual([]);
    expect(laterProblems(TEAM_WORDING, ok.replace('FROM 3', 'FROM 2'))).not.toEqual([]);
    // a comment naming both is not code; a later file reading neither is fine; the real shape passes
    expect(laterProblems(later, '-- mcp_settings.notice_version is read elsewhere\nSELECT 1;')).toEqual([]);
    expect(laterProblems(TEAM_WORDING, ok)).toEqual([]);
    // the read-only allow-list: the real file passes; any write of the table added to it does not
    for (const name of LATER_READS_ONLY) {
      const connect = read(`supabase/migrations/${name}`);
      expect(laterProblems(name, connect)).toEqual([]);
      for (const write of [p3, p4, `${TEAM_BUMP};`, 'ALTER TABLE ONLY public.mcp_settings ALTER COLUMN notice_version SET DEFAULT 9;'])
        expect(laterProblems(name, `${connect}\n${write}\n`)).toHaveLength(1);
    }
    // a file at or before T2 is the plain sweep's
    expect(laterProblems('20261220160000_backlog_4276_team_readers.sql', p3)).toEqual([]);
  });

  it('comments are found by a scanner, not a regex: a comment marker inside a string or another comment hides nothing (probes P6, P7)', () => {
    const later = '20261230100000_backlog_4275_attachments.sql';
    const bump9 = 'UPDATE public.mcp_settings s SET notice_version = 9 WHERE s.id;';
    // P6: a "/*" inside a line comment, a "*/" in a later line comment; the UPDATE between them is code
    const p6 = `-- a note mentioning /* here\n${bump9}\n-- end */\n`;
    // P7: a "--" inside a string literal; the rest of the line is code
    const p7 = `SELECT '--'; ${bump9}\n`;
    // P8: a "--" inside a dollar-quoted string; P9: inside a quoted identifier
    const p8 = `SELECT $x$--$x$; ${bump9}\n`;
    const p9 = `SELECT 1 AS "--"; ${bump9}\n`;
    for (const p of [p6, p7, p8, p9]) {
      expect(versionProblems(later, p)).toEqual([`${later}: sets mcp_settings.notice_version to 9`]);
      expect(laterProblems(later, p)).toHaveLength(1);
    }
    // the guard written only in a comment INSIDE the DO body, in the allow-listed file
    const inBody = `DO $b$ DECLARE v smallint; BEGIN\n  -- SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;\n  /* IF v IS DISTINCT FROM 3 THEN RAISE EXCEPTION 'no'; END IF; */\n  ${TEAM_BUMP};\nEND $b$;\n`;
    expect(laterProblems(TEAM_WORDING, inBody)).not.toEqual([]);
    // nested block comments close at the outer */; text after it is code
    expect(stripComments(`/* a /* b */ still comment */ ${bump9}`)).toBe(`  ${bump9}`);
    // literals are kept as they are, '' and E'\\'' escapes included; only comments go
    expect(stripComments("SELECT 'it''s -- not a comment', E'\\' -- x', \"a\"\"--\" -- gone\nx")).toBe("SELECT 'it''s -- not a comment', E'\\' -- x', \"a\"\"--\" \nx");
    // an unterminated literal or comment hides the rest of the file, so it is refused
    for (const t of ["SELECT 'abc", '/* abc', '/* a /* b */', 'SELECT "abc']) expect(() => stripComments(t)).toThrow(/unterminated/);
    // an unclosed $tag$ body (a fragment) is read as code to the end, its comments removed
    expect(stripComments(`DO $q$ BEGIN -- note\n  ${bump9}`)).toBe(`DO $q$ BEGIN \n  ${bump9}`);
  });

  it('the rule fires on planted text', () => {
    const later = '20261230100000_backlog_4275_attachments.sql';
    const team = TEAM_WORDING;
    const guard = 'DO $b$ DECLARE v smallint; BEGIN\n  SELECT s.notice_version INTO v FROM public.mcp_settings s WHERE s.id FOR UPDATE;\n  IF v IS DISTINCT FROM 3 THEN\n    RAISE EXCEPTION \'no\';\n  END IF;\n';
    const bump = (v: string): string => `UPDATE public.mcp_settings s SET notice_version = ${v}, updated_at = now() WHERE s.id;\n`;
    expect(versionProblems(later, guard + bump('4'))).toHaveLength(1);
    expect(versionProblems(later, bump('5'))).toHaveLength(1);
    expect(versionProblems(later, bump('notice_version + 1'))).toHaveLength(1);
    expect(versionProblems(later, 'UPDATE public.mcp_settings SET notice_version=4 WHERE id;')).toHaveLength(1);
    expect(versionProblems(later, 'UPDATE mcp_settings SET notice_version = 4 WHERE id;')).toHaveLength(1); // unqualified
    expect(versionProblems(later, 'ALTER TABLE public.mcp_settings ALTER COLUMN notice_version SET DEFAULT 4;')).toHaveLength(1);
    expect(versionProblems(later, 'INSERT INTO public.mcp_settings (id, notice_version) VALUES (true, 4);')).toHaveLength(1);
    expect(versionProblems(team, bump('4'))).toHaveLength(1); // no refuse-unless-3 guard
    expect(versionProblems(team, guard + bump('5'))).toHaveLength(1);
    expect(versionProblems('20261201100000_backlog_4276_old.sql', guard + bump('4'))).toHaveLength(1); // not allow-listed
    expect(versionProblems(team, guard + bump('4'))).toEqual([]);
    expect(versionProblems(later, bump('3'))).toEqual([]);
    expect(versionProblems(later, '-- UPDATE public.mcp_settings s SET notice_version = 4 WHERE s.id;')).toEqual([]);
  });
});
