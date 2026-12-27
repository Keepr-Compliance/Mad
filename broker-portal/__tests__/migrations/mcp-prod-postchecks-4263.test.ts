/**
 * BACKLOG-4263 — CI tripwire for the production post-checks in supabase/tests/backlog-4263-prod/.
 *
 * WHAT THIS CAN PROVE: that the post-check files agree with the migration files at HEAD. CI has no database.
 * - one post-check per hosted-MCP migration (a new one without a post-check turns this red);
 * - every function body a post-check pins has the md5 of the body in the migration text (extracted here,
 *   independently of gen.py), and each file pins exactly the functions its migration defines;
 * - each post-check is one read-only SELECT: no data-changing or schema-changing keyword outside string
 *   literals, no count(*), no literal UUID;
 * - labels: only four kinds may be REPORT ONLY, and no assertion about PUBLIC, anon, authenticated, service_role or
 *   mcp_reader is REPORT ONLY (one named service_role exception for tables created before the lane);
 * - named finals: the list comes from the generator (expected.json named_finals); every final below the highest
 *   version is frozen at its recorded md5, and postcheck-final-249.sql at 009878b2f45895b40c95b8f7524e047f.
 * The post-checks themselves were run on the test project (supabase/tests/backlog-4263-prod-verify/verify-run.sql and
 * verify-controls.sql).
 */

import { createHash } from 'crypto';
import { existsSync, readFileSync, readdirSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const MIGRATIONS = join(REPO, 'supabase/migrations');
const DIR = join(REPO, 'supabase/tests/backlog-4263-prod');
const VERIFY_DIR = join(REPO, 'supabase/tests/backlog-4263-prod-verify');
const FIRST = '20261118100000';
const LAST = '20261118190000';
const read = (p: string): string => readFileSync(p, 'utf8').replace(/\r\n?/g, '\n');
const md5 = (s: string): string => createHash('md5').update(s, 'utf8').digest('hex');

/**
 * The lane's migrations: every file in the version range, and every later migration that names an mcp_, _mcp_,
 * cloud_, _cloud_ or ai_app_ object, a brokerage-group object, or an object the groups migrations replaced or altered
 * (BACKLOG-4293), or an object of the AI connections switch (BACKLOG-4297). It needs its own post-check, or an entry in NOT_LANE with the reason. gen.py holds the same pattern.
 */
const NOT_LANE: Record<string, string> = {};
const LANE_OBJECT =
  /\b_?(mcp|cloud)_\w+|\bai_app_\w+|organization_group|\b_org_group_\w+|\w*ai_connection\w*|\b_?org_ai_disconnect_\w+|\bdisconnect_org_ai_apps\b|\b(can_review_submission_of|my_fully_reviewed_organizations|my_reviewable_submitters|group_review_scope_for)\b|\b(guard_status_history_append_only|set_submission_checklist_reviewer_check|(add|remove|restore)_submission_checklist_at_review)\b|\bPOLICY\s+("[^"]+"|\S+)\s+ON\s+(public\.)?(transaction_submissions|submission_attempts)\b/;
const LANE = readdirSync(MIGRATIONS)
  .filter((f) => f.endsWith('.sql') && f.slice(0, 14) >= FIRST && !(f in NOT_LANE))
  .filter((f) => f.slice(0, 14) <= LAST || LANE_OBJECT.test(readFileSync(join(MIGRATIONS, f), 'utf8')))
  .sort();
const VERSIONS = LANE.map((f) => f.slice(0, 14));
/**
 * postcheck-final.sql is the state after the ten files FIRST .. LAST (production runs it before any later lane
 * migration). The named finals come from the generator (expected.json named_finals): postcheck-<name>.sql is the state
 * after every lane version up to and including its last; the versions are re-derived here from the migration files.
 */
type NamedFinal = { name: string; last: string; versions: string[]; frozen_md5: string | null };
const EXPECTED = JSON.parse(readFileSync(join(REPO, 'supabase/tests/backlog-4263-prod/expected.json'), 'utf8')) as {
  named_finals: NamedFinal[];
  frozen_finals: Record<string, string>;
};
const NAMED: NamedFinal[] = EXPECTED.named_finals;
const FINALS: Array<[string, string[]]> = [
  ['final', VERSIONS.filter((v) => v <= LAST)],
  ...NAMED.map((f) => [f.name, VERSIONS.filter((v) => v <= f.last)] as [string, string[]]),
];
/** frozen independently of the generator: the 2.49 final's bytes as they were applied */
const FINAL_249_MD5 = '009878b2f45895b40c95b8f7524e047f';

/** name -> body (dollar-quoted text exactly as written) of each top-level CREATE FUNCTION, last definition wins. */
function bodies(sql: string): Map<string, string> {
  const out = new Map<string, string>();
  const re = /^CREATE (?:OR REPLACE )?FUNCTION public\.(\w+)\(/gm;
  let m: RegExpExecArray | null;
  while ((m = re.exec(sql)) !== null) {
    const as = /\bAS (\$[A-Za-z_]*\$)/g;
    as.lastIndex = m.index;
    const a = as.exec(sql);
    if (!a) throw new Error(`${m[1]}: no body`);
    const start = a.index + a[0].length;
    const end = sql.indexOf(a[1], start);
    if (end < 0) throw new Error(`${m[1]}: body not closed`);
    out.set(m[1], sql.slice(start, end));
  }
  return out;
}
/** Signatures as the post-checks write them: name(type,type) with PostgreSQL's type names. */
const TYPE: Record<string, string> = { timestamptz: 'timestamp with time zone', int: 'integer', int4: 'integer', int8: 'bigint', bool: 'boolean' };
const types = (args: string[]): string => args.map((t) => t.trim().toLowerCase().replace(/\s+/g, ' ')).map((t) => TYPE[t] ?? t).join(',');
/** Top-level comma split of an argument list (no nested parentheses in these migrations' argument types). */
const splitArgs = (a: string): string[] => a.split(',').map((x) => x.trim()).filter(Boolean);
const dropped = (sql: string): string[] =>
  [...sql.matchAll(/^DROP FUNCTION (?:IF EXISTS )?public\.(\w+)\(([^)]*)\)/gm)].map((m) => `${m[1]}(${types(splitArgs(m[2]))})`);
/** Signatures of the top-level CREATE FUNCTIONs (each argument: name type [DEFAULT ...]). */
const created = (sql: string): string[] =>
  [...sql.matchAll(/^CREATE (?:OR REPLACE )?FUNCTION public\.(\w+)\(([^)]*)\)/gm)].map(
    (m) => `${m[1]}(${types(splitArgs(m[2]).map((x) => x.replace(/\s+DEFAULT\s+.*$/is, '').trim().split(/\s+/).slice(1).join(' ')))})`,
  );

/** The function rows a post-check pins: name -> md5. */
function pinned(pc: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const m of pc.matchAll(/^ {4}\('public\.(\w+)\([^)]*\)', '([0-9a-f]{32})',/gm)) {
    if (out.has(m[1])) throw new Error(`${m[1]} pinned twice`);
    out.set(m[1], m[2]);
  }
  return out;
}
const absent = (pc: string): string[] =>
  [...pc.slice(pc.indexOf('gone(sig)'), pc.indexOf('rel(name')).matchAll(/\('public\.(\w+\([^)]*\))'/g)].map((m) => m[1]);

/**
 * The SQL with comments and string literals removed: `--` to end of line, `/* ... *\/` blocks and '...' literals (with
 * '' escapes). A "..." identifier keeps its inner text, so a quoted name ("set_config"(...)) is scanned like a bare one. A dollar-quoted body is kept as code (so a DO block's or function's text stays
 * visible to the keyword scan), and the files here must hold none.
 */
function code(pc: string, quoted?: string[]): string {
  let out = '';
  let i = 0;
  while (i < pc.length) {
    if (pc.startsWith('--', i)) {
      const j = pc.indexOf('\n', i);
      i = j < 0 ? pc.length : j;
    } else if (pc.startsWith('/*', i)) {
      const j = pc.indexOf('*/', i + 2);
      if (j < 0) throw new Error('unclosed comment');
      out += ' ';
      i = j + 2;
    } else if (pc[i] === '"') {
      const j = pc.indexOf('"', i + 1);
      if (j < 0) throw new Error('unclosed identifier');
      out += pc.slice(i + 1, j);
      quoted?.push(pc.slice(i + 1, j));
      i = j + 1;
    } else if (pc[i] === "'") {
      let j = i + 1;
      for (;;) {
        j = pc.indexOf("'", j);
        if (j < 0) throw new Error('unclosed literal');
        if (pc[j + 1] === "'") j += 2;
        else break;
      }
      out += "''";
      i = j + 1;
    } else {
      out += pc[i];
      i += 1;
    }
  }
  return out;
}

const REPORT_KINDS = [
  'grants to other roles',
  'check definition text',
  'index predicate text',
  'pre-lane table grants to service_role',
];
const API = ['PUBLIC', 'anon', 'authenticated', 'service_role', 'mcp_reader'];
/** The rows of one VALUES CTE, each as its list of single-quoted values. */
function cte(pc: string, head: string): string[][] {
  const i = pc.indexOf(`${head} AS (VALUES\n`);
  if (i < 0) return [];
  const body = pc.slice(i, pc.indexOf(')),\n', i) + 2);
  return [...body.matchAll(/^ {4}\((.*)\),?$/gm)].map((m) => [...m[1].matchAll(/'((?:[^']|'')*)'/g)].map((x) => x[1]));
}

/**
 * Every name followed by `(` in the production folder's .sql files, in three groups. Derived by running the scanner
 * below over the eleven files, not written by hand:
 *   POSTCHECK_LIST_CALLS=1 npx jest --config broker-portal/jest.config.js \
 *     broker-portal/__tests__/migrations/mcp-prod-postchecks-4263.test.ts -t 'allowlisted'
 * A name outside these groups (set_config, nextval, pg_advisory_lock, dblink, pg_sleep, ...) turns the test red.
 */
const ALLOWED_FUNCTIONS = new Set<string>([
  'acldefault', 'aclexplode', 'array_to_string', 'coalesce', 'current_database', 'format_type', 'has_function_privilege',
  'md5', 'pg_get_constraintdef', 'pg_get_expr', 'regexp_matches', 'string_agg', 'substr', 'to_regclass',
  'to_regprocedure', 'to_regrole', 'unnest',
  // BACKLOG-4272 (postcheck-20261203110000.sql, postcheck-final-m2.sql): the retired tables' column privileges and the
  // functions whose body names a retired table; both read the catalogue only
  'has_any_column_privilege', 'strpos',
  // BACKLOG-4271 S3-A part 2 (postcheck-20261209110000.sql, postcheck-final-s3a2.sql): each index key as the catalogue
  // prints it, so an expression key is read (catalogue only)
  'pg_get_indexdef',
  // BACKLOG-4268 (postcheck-20261210100000.sql, postcheck-final-4268.sql): a function's result as the catalogue prints it
  // (OUT columns, SETOF), for functions last defined from RESULT_FROM on (catalogue only)
  'pg_get_function_result',
  // BACKLOG-4276 (postcheck-20261220150000.sql on, postcheck-final-4276t1.sql on): a function's return type and result
  // read without depending on search_path, a type outside pg_catalog as schema.name (catalogue only)
  'quote_ident',
  // BACKLOG-4293 (postcheck-20261230100000.sql on): a policy's text as an md5, without 'public.' and with white space
  // collapsed (text functions on what the catalogue prints)
  'replace', 'regexp_replace',
  // BACKLOG-4294 phase 2 (postcheck-20270108100000.sql on): whether mcp_reader may create in public (catalogue only)
  'has_schema_privilege',
  // BACKLOG-4306 (postcheck-20270111100000.sql on): a trigger's whole definition as the catalogue prints it (catalogue only)
  'pg_get_triggerdef',
]);
const ALLOWED_KEYWORDS = new Set<string>(['all', 'and', 'as', 'else', 'exists', 'filter', 'from', 'in', 'lateral', 'select', 'then', 'values', 'where']);
/**
 * CTE and alias names. Accepted only where they are defined, with a list of plain column names: `name(a, b) AS (` (a CTE)
 * or `) name(a, b)` / `ORDINALITY name(a, b)` (an alias). Anywhere else the same name is a call and turns the test red.
 */
const ALLOWED_ALIASES = new Set<string>([
  'anon_want', 'auth_want', 'cdef', 'checks', 'col', 'con', 'fn', 'fx', 'gone', 'idx', 'ipred', 'job', 'led', 'rel',
  'rule', 'rx', 'sweep_want', 'u', 'x',
  // BACKLOG-4263 P11: the trigger and data-value assertions (postcheck-20261123150000.sql, postcheck-final-249.sql)
  'trg', 'dat',
]);
const COLS = String.raw`\(\s*[A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*\s*\)`;
/**
 * The only quoted identifiers the files use, derived by the same scan (it prints POSTCHECK_QUOTED). Any other "..." —
 * a quoted function name or keyword such as "exists"( — turns the test red, as does a Unicode-escape name (U& / UESCAPE).
 */
const ALLOWED_QUOTED = new Set<string>(['C', 'char']);
/** `name(` tokens in comment- and literal-free SQL (a schema prefix such as pg_catalog. is dropped). */
const calls = (c: string): string[] => [...c.matchAll(/([A-Za-z_][A-Za-z0-9_]*)\s*\(/g)].map((m) => m[1].toLowerCase());
/** The `name(` tokens that are not allowed at their position. */
function badCalls(c: string): string[] {
  const bad: string[] = [];
  for (const m of c.matchAll(/([A-Za-z_][A-Za-z0-9_]*)\s*\(/g)) {
    const name = m[1].toLowerCase();
    if (ALLOWED_FUNCTIONS.has(name) || ALLOWED_KEYWORDS.has(name)) continue;
    if (ALLOWED_ALIASES.has(name)) {
      const at = m.index! + m[0].length - 1;
      const before = c.slice(0, m.index!);
      const after = c.slice(at);
      const cols = new RegExp(`^${COLS}`).exec(after);
      const cteDef = cols !== null && /^\s*AS\s*\(/i.test(after.slice(cols[0].length));
      const aliasDef = cols !== null && /(\)|\bORDINALITY)\s*$/i.test(before);
      if (cteDef || aliasDef) continue;
    }
    bad.push(name);
  }
  return bad;
}
/** Row locks and SELECT ... INTO, which the write-keyword list does not cover. */
const NOT_READ_ONLY = /\bINTO\b|\bFOR\s+(?:NO\s+KEY\s+UPDATE|UPDATE|KEY\s+SHARE|SHARE)\b/i;
/** Write statements and anything that can change state; matched after comments and literals are removed. */
const WRITE =
  /\b(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP|GRANT|REVOKE|TRUNCATE|SET\s+ROLE|SET|DO|COMMENT|SECURITY\s+LABEL|CALL|COPY|REFRESH|VACUUM|LOCK)\b/gi;

const MIG = new Map(LANE.map((f) => [f.slice(0, 14), read(join(MIGRATIONS, f))]));
const FILE = (k: string): string => join(DIR, `postcheck-${k}.sql`);

// Migrations that write rows only (no object, grant or schedule): version -> what it does. Each holds exactly
// `SET LOCAL lock_timeout` and one DO block (rowsOnlyStatements), and its post-check pins the ledger row.
const ROWS_ONLY: Record<string, string> = {
  '20261220120000': 'BACKLOG-4271 PR-B: fills cloud_message_links.sort_at on rows written before 20261220110000',
};
/** the top-level statements of a migration, comments removed, each cut to its first word ('DO') or kept whole (SET) */
function rowsOnlyStatements(sql: string): string[] {
  const noComments = sql.replace(/--[^\n]*/g, '');
  const out: string[] = [];
  let rest = noComments.trim();
  while (rest.length > 0) {
    const doTag = /^DO\s+(\$\w*\$)/.exec(rest);
    if (doTag) {
      const end = rest.indexOf(doTag[1], doTag[0].length);
      out.push('DO');
      rest = rest.slice(rest.indexOf(';', end + doTag[1].length) + 1).trim();
    } else {
      const semi = rest.indexOf(';');
      out.push(rest.slice(0, semi).trim());
      rest = rest.slice(semi + 1).trim();
    }
  }
  return out;
}

describe('BACKLOG-4263 production post-checks', () => {
  it('has one post-check per hosted-MCP migration, and no other', () => {
    expect(VERSIONS.length).toBeGreaterThanOrEqual(10);
    const files = readdirSync(DIR)
      .filter((f) => /^postcheck-\d{14}\.sql$/.test(f))
      .map((f) => f.slice(10, 24))
      .sort();
    expect(files).toEqual(VERSIONS);
    for (const [k] of FINALS) expect(existsSync(FILE(k))).toBe(true);
  });

  // BACKLOG-4293: the three groups migrations. Every object they create, replace or alter must match LANE_OBJECT by its own
  // name, so a later migration that touches only that object is selected too.
  const GROUPS = ['20261230100000', '20261230110000', '20270102100000'];
  const groupsObjects = (sql: string): string[] =>
    [
      ...sql.replace(/--[^\n]*/g, '').matchAll(
        /^(?:CREATE (?:OR REPLACE )?(?:UNIQUE )?(?:TABLE|FUNCTION|INDEX|TRIGGER|VIEW|TYPE|SEQUENCE)|ALTER (?:TABLE|FUNCTION)|DROP (?:TABLE|FUNCTION|INDEX)(?: IF EXISTS)?) (?:public\.)?(\w+)|^(?:CREATE|ALTER|DROP) (POLICY (?:IF EXISTS )?\w+ ON public\.\w+)/gm,
      ),
    ].map((m) => m[1] ?? m[2]);
  it('every object the groups migrations create, replace or alter matches the lane pattern by its own name', () => {
    const found = new Map(GROUPS.map((v) => [v, [...new Set(groupsObjects(MIG.get(v) ?? ''))].sort()]));
    // P1: two tables, three indexes, eight functions, two policies; P2: seven functions, three policies; P2b: one function
    expect(GROUPS.map((v) => found.get(v)!.length)).toEqual([15, 10, 1]);
    for (const v of GROUPS) for (const o of found.get(v)!) expect(`${v} ${o} ${LANE_OBJECT.test(o)}`).toBe(`${v} ${o} true`);
  });
  it('gen.py selects migrations with the same pattern', () => {
    const gen = read(join(DIR, 'gen.py'));
    const at = gen.indexOf('LANE_OBJECT = re.compile(');
    const parts = [...gen.slice(at, gen.indexOf('\nTEN = ', at)).matchAll(/r'([^'\n]*)'/g)].map((m) => m[1]);
    expect(parts.length).toBeGreaterThan(1);
    expect(parts.join('')).toBe(LANE_OBJECT.source);
  });

  // BACKLOG-4276: which plans include ai_team_tools is a setting. Written out here, independently of gen.py's boundary.
  it('every named final through 20261221100000 or later pins the default of ai_team_tools and reads no plan row', () => {
    const later = NAMED.filter((f) => f.last >= '20261221100000');
    expect(later.map((f) => f.name)).toEqual(expect.arrayContaining(['final-4275f1', 'final-4275f2', 'final-4275f3', 'final-4276t6', 'final-4295w1', 'final-4297p1', 'final-4293p2b', 'final-4275trim', 'final-4297p2', 'final-4294p1', 'final-4294p2', 'final-4297n', 'final-4305', 'final-4306']));
    for (const f of later) {
      const pc = read(FILE(f.name));
      expect(`${f.name} ${pc.includes('plan_features')}`).toBe(`${f.name} false`);
      expect(`${f.name} ${pc.split("('feature ai_team_tools default', 'false')").length - 1}`).toBe(`${f.name} 1`);
    }
  });

  it('the named finals: the last covers the highest version, every final below it is frozen at its md5', () => {
    expect(NAMED.length).toBeGreaterThanOrEqual(1);
    expect(NAMED[0].name).toBe('final-249');
    expect(NAMED[NAMED.length - 1].last).toBe(VERSIONS[VERSIONS.length - 1]);
    for (const f of NAMED) expect(`${f.name} ${f.versions.join(',')}`).toBe(`${f.name} ${VERSIONS.filter((v) => v <= f.last).join(',')}`);
    const below = NAMED.filter((f) => f.last < VERSIONS[VERSIONS.length - 1]).map((f) => f.name);
    expect(Object.keys(EXPECTED.frozen_finals).sort()).toEqual(['final', ...below].sort());
    for (const [name, m] of Object.entries(EXPECTED.frozen_finals)) expect(`${name} ${md5(read(FILE(name)))}`).toBe(`${name} ${m}`);
    expect(EXPECTED.frozen_finals['final-249']).toBe(FINAL_249_MD5);
    expect(md5(read(FILE('final-249')))).toBe(FINAL_249_MD5);
  });

  // lines 8-20 (BACKLOG-4272): the pending held files' post-checks, by path relative to apply-order.txt; the four lines
  // production already has (20261112200000, 20261112210000, 20261112220000, 20261114100000) keep '-'
  const HELD_POSTCHECK: Record<string, string> = Object.fromEntries([
    ...['20261112170000', '20261112180000', '20261112190000', '20261114110000', '20261114130000', '20261114140000', '20261116100000', '20261116120000']
      .map((x) => [x, `../backlog-4272-held-prod/postcheck-${x}.sql`]),
    ['20261117120000', '../backlog-4257-prod/postcheck-20261117120000.sql'],
  ]);
  it('apply-order.txt lists every migration file from 20261112170000 in version order, transport lock_timeout unless the first statement sets it', () => {
    const lines = read(join(DIR, 'apply-order.txt')).split('\n').filter((l) => /^\d{14} \| /.test(l));
    const files = readdirSync(MIGRATIONS).filter((f) => f.endsWith('.sql') && f.slice(0, 14) >= '20261112170000').sort();
    expect(lines.map((l) => l.split(' | ')[1])).toEqual(files);
    for (const l of lines) {
      const [v, f, m, flag, pc] = l.split(' | ');
      const text = read(join(MIGRATIONS, f));
      // false only when the first statement (comments aside) is a top-level SET LOCAL lock_timeout
      const none = !/^\s*SET\s+LOCAL\s+lock_timeout\s*=\s*'\d+(?:ms|s)'\s*;/i.test(text.replace(/--[^\n]*/g, ''));
      expect(`${f} ${v === f.slice(0, 14)} ${m} ${flag}`).toBe(`${f} true ${md5(text)} transport_lock_timeout: ${none}`);
      expect(`${f} ${pc}`).toBe(`${f} postcheck: ${VERSIONS.includes(v) ? `postcheck-${v}.sql` : HELD_POSTCHECK[v] ?? '-'}`);
      // a post-check named by a relative path exists
      if (pc.startsWith('postcheck: ../')) expect(existsSync(join(DIR, pc.slice('postcheck: '.length)))).toBe(true);
    }
    expect(lines.find((l) => l.startsWith('20261119100000 '))).toContain('transport_lock_timeout: true');
  });

  it.each(VERSIONS)('postcheck-%s pins exactly the functions its migration defines, at the body md5 of the migration text', (v) => {
    const pc = read(FILE(v));
    const defined = bodies(MIG.get(v)!);
    const pins = pinned(pc);
    // a schedule-only migration defines no function; its post-check pins the cron job instead. A migration that only
    // revokes table privileges (BACKLOG-4265) pins the grants of the relations it names. A migration that only sets a
    // setting (BACKLOG-4284 PR-5: mcp_settings.notice_version 2 -> 3) pins the value it sets. A rows-only migration (named
    // in ROWS_ONLY) has nothing but its own DO block after lock_timeout; its post-check pins its ledger row.
    if (v in ROWS_ONLY) {
      expect(defined.size).toBe(0);
      expect(rowsOnlyStatements(MIG.get(v)!)).toEqual(["SET LOCAL lock_timeout = '3s'", 'DO']);
      expect(pc).toContain(`SELECT 'ledger row ' || l.version, 'ledger row', 'true',`);
    } else if (defined.size === 0)
      expect(cte(pc, 'job(name, want)').length + cte(pc, 'rx(name, src, role, want, kind)').length + cte(pc, 'dat(name, want)').length).toBeGreaterThan(0);
    else expect(defined.size).toBeGreaterThan(0);
    expect([...pins.keys()].sort()).toEqual([...defined.keys()].sort());
    for (const [name, body] of defined) expect(`${name} ${pins.get(name)}`).toBe(`${name} ${md5(body)}`);
    expect(absent(pc).sort()).toEqual(dropped(MIG.get(v)!).filter((s) => !created(MIG.get(v)!).includes(s)).sort());
    expect(pc).toContain(`(migration file md5 ${md5(MIG.get(v)!)})`);
  });

  it.each(FINALS)('postcheck-%s pins every function of its migrations at its latest body, and the dropped ones as absent', (k, versions) => {
    const latest = new Map<string, string>();
    const live = new Set<string>();
    for (const v of versions) {
      for (const s of dropped(MIG.get(v)!)) {
        live.delete(s);
        latest.delete(s.slice(0, s.indexOf('(')));
      }
      for (const s of created(MIG.get(v)!)) live.add(s);
      for (const [n, b] of bodies(MIG.get(v)!)) latest.set(n, b);
    }
    const pc = read(FILE(k));
    const pins = pinned(pc);
    expect([...pins.keys()].sort()).toEqual([...latest.keys()].sort());
    for (const [name, body] of latest) expect(`${name} ${pins.get(name)}`).toBe(`${name} ${md5(body)}`);
    const everDropped = versions.flatMap((v) => dropped(MIG.get(v)!)).filter((s) => !live.has(s));
    expect(absent(pc).sort()).toEqual([...new Set(everDropped)].sort());
    for (const v of versions) expect(pc).toContain(`('${v}')`);
    for (const v of VERSIONS.filter((x) => !versions.includes(x))) expect(pc).not.toContain(`('${v}')`);
  });

  it('the production folder holds only read-only files: no verify-* file, and no write statement in any .sql file', () => {
    const files = readdirSync(DIR);
    expect(files.filter((f) => f.startsWith('verify-'))).toEqual([]);
    const sql = files.filter((f) => f.endsWith('.sql')).sort();
    expect(sql.length).toBe(VERSIONS.length + FINALS.length);
    for (const f of sql) {
      const c = code(read(join(DIR, f)));
      expect(`${f}: ${(c.match(WRITE) || []).join(',')}`).toBe(`${f}: `);
      expect(`${f}: ${c.includes('$')}`).toBe(`${f}: false`);
      expect(`${f}: ${(c.match(NOT_READ_ONLY) || []).join(',')}`).toBe(`${f}: `);
    }
  });

  it('the production folder calls only allowlisted names', () => {
    const sql = readdirSync(DIR).filter((f) => f.endsWith('.sql')).sort();
    const per = sql.map((f) => [f, calls(code(read(join(DIR, f))))] as const);
    const seen = new Set(per.flatMap(([, names]) => names));
    if (process.env.POSTCHECK_LIST_CALLS) console.log(`POSTCHECK_CALLS ${JSON.stringify([...seen].sort())}`);
    expect(seen.size).toBeGreaterThan(10);
    const quoted = sql.flatMap((f) => {
      const q: string[] = [];
      code(read(join(DIR, f)), q);
      return q.map((x) => [f, x] as const);
    });
    if (process.env.POSTCHECK_LIST_CALLS) console.log(`POSTCHECK_QUOTED ${JSON.stringify([...new Set(quoted.map(([, x]) => x))].sort())}`);
    expect(quoted.length).toBeGreaterThan(0);
    for (const [f, x] of quoted) expect(`${f}: "${x}" ${ALLOWED_QUOTED.has(x)}`).toBe(`${f}: "${x}" true`);
    for (const f of sql) expect(`${f}: ${(code(read(join(DIR, f))).match(/U&|\bUESCAPE\b/gi) || []).join(',')}`).toBe(`${f}: `);
    const allowed = new Set([...ALLOWED_FUNCTIONS, ...ALLOWED_KEYWORDS, ...ALLOWED_ALIASES]);
    expect([...seen].filter((n) => !allowed.has(n))).toEqual([]);
    for (const f of sql) expect(`${f}: ${badCalls(code(read(join(DIR, f)))).join(',')}`).toBe(`${f}: `);
  });

  it('the production folder holds no backslash (no E-string can shift the literal scan)', () => {
    const sql = readdirSync(DIR).filter((f) => f.endsWith('.sql')).sort();
    expect(sql.length).toBe(VERSIONS.length + FINALS.length);
    for (const f of sql) expect(`${f}: ${read(join(DIR, f)).includes('\\')}`).toBe(`${f}: false`);
  });

  it('the test-database controls file starts with the guard that refuses production, before any write', () => {
    const vc = read(join(VERIFY_DIR, 'verify-controls.sql'));
    const first = code(vc).trimStart();
    expect(first.startsWith('DO $guard4263verify$')).toBe(true);
    const g = vc.slice(vc.indexOf('DO $guard4263verify$'), vc.indexOf('$guard4263verify$;') + 18);
    expect(code(vc.slice(0, vc.indexOf('DO $guard4263verify$'))).trim()).toBe('');
    expect(g).toContain("to_regclass('public.pm_backlog_items')");
    expect(g).toMatch(/IF n > 100 OR coalesce\(\(SELECT s\.n_live_tup FROM pg_catalog\.pg_stat_user_tables s [^\n]*\) > 100 THEN\n\s+RAISE EXCEPTION 'verify-controls\.sql refuses to run: TEST DATABASE ONLY/);
    // the same checks are the first statements inside the block that writes
    const head = 'DO $guard4263verify$\nDECLARE n bigint := 0;\nBEGIN\n';
    expect(g.startsWith(head)).toBe(true);
    const checks = g.slice(head.length, g.indexOf('END\n$guard4263verify$'));
    expect(checks).toContain('RAISE EXCEPTION');
    const block = vc.slice(vc.indexOf('DO $controls4263prod$'));
    expect(block.length).toBeGreaterThan(0);
    const body = block.slice(block.indexOf('\nBEGIN\n') + '\nBEGIN\n'.length);
    expect(body.startsWith(checks)).toBe(true);
    const between = code(vc.slice(vc.indexOf('$guard4263verify$;') + 18, vc.indexOf('DO $controls4263prod$'))).trim();
    expect(between).toBe("SET LOCAL lock_timeout = '';");
    expect(g).toMatch(/IF NOT EXISTS \(SELECT 1 FROM auth\.users u WHERE md5\(u\.id::text\) = '[0-9a-f]{32}'\) THEN\n\s+RAISE EXCEPTION/);
    expect(vc.split('\n')[0]).toContain('must never be run on production');
    expect(read(join(VERIFY_DIR, 'verify-run.sql')).split('\n')[0]).toContain('must never be run on production');
  });

  it.each([...VERSIONS, ...FINALS.map((f) => f[0])])('postcheck-%s is one read-only SELECT', (k) => {
    const pc = read(FILE(k));
    const c = code(pc);
    expect(c).not.toMatch(new RegExp(WRITE.source, 'i'));
    expect(c).not.toMatch(/\b(EXECUTE|PERFORM|BEGIN|COMMIT|RESET|MERGE)\b/i);
    expect(c).not.toContain('$');
    // word start: a function name ending in ...account( (BACKLOG-4271 _mcp_scope_account()) is not a count(
    expect(pc).not.toMatch(/\bcount\s*\(/i);
    expect(pc).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i);
    expect(pc).not.toMatch(/@[a-z0-9-]+\.[a-z]/i);
    expect(c.trim()).toMatch(/^WITH\b/);
    expect(c.split(';').length).toBe(2);
    expect(c.trim().endsWith(';')).toBe(true);
    expect(pc).toContain(`'POSTCHECK ${k} FAILED: '`);
  });

  it.each([...VERSIONS, ...FINALS.map((f) => f[0])])('postcheck-%s labels: report-only only for the four named kinds, never for an API role', (k) => {
    const pc = read(FILE(k));
    const rules = [...pc.slice(pc.indexOf('rule(kind, must) AS (VALUES'), pc.indexOf('checks(id, kind')).matchAll(/\('([^']+)', (true|false)\)/g)];
    expect(rules.length).toBeGreaterThan(5);
    const report = rules.filter((r) => r[2] === 'false').map((r) => r[1]);
    for (const kind of report) expect(REPORT_KINDS).toContain(kind);
    expect(pc).toContain('coalesce(r.must, true)');
    const isReport = (kind: string): boolean => report.includes(kind);
    const fx = cte(pc, 'fx(sig, role, want, kind)');
    const rx = cte(pc, 'rx(name, src, role, want, kind)');
    if (!(k in ROWS_ONLY)) expect(fx.length + rx.length + cte(pc, 'job(name, want)').length + cte(pc, 'dat(name, want)').length).toBeGreaterThan(0);
    for (const [sig, role, , kind] of fx) {
      if (API.includes(role)) expect(`${sig} ${role} ${isReport(kind)}`).toBe(`${sig} ${role} false`);
    }
    for (const [name, src, role, , kind] of rx) {
      const allowed = role === 'service_role' && src === 'table' && kind === 'pre-lane table grants to service_role';
      if (API.includes(role) && !allowed) expect(`${name} ${role} ${isReport(kind)}`).toBe(`${name} ${role} false`);
    }
    expect(pc).toMatch(/AS postcheck,\n\s+coalesce\(f\.rep, ''\) AS report_only/);
  });

  /**
   * BACKLOG-4272: what migration 20261203110000's own post-check requires, read from the migration text (not from
   * gen.py), is MUST HOLD in its post-check and in every named final that covers it.
   */
  const M2 = '20261203110000';
  it.each([M2, ...NAMED.filter((f) => f.last >= M2).map((f) => f.name)])('postcheck-%s pins what migration 20261203110000 requires of the catalogue', (k) => {
    const mig = MIG.get(M2)!;
    const post = mig.slice(mig.indexOf('DO $post4271m2$'));
    const pc = read(FILE(k));
    const rules = new Map([...pc.slice(pc.indexOf('rule(kind, must) AS (VALUES'), pc.indexOf('checks(id, kind')).matchAll(/\('([^']+)', (true|false)\)/g)].map((r) => [r[1], r[2]]));
    const must = (kind: string): string => `${kind} ${rules.get(kind)}`;
    // the policy layer the readers rely on: command, roles, USING and WITH CHECK as the migration's post-check states them
    const pol = /p\.tablename = 'cloud_deals' AND p\.policyname = 'cloud_deals_select_own' AND p\.permissive = 'PERMISSIVE' AND p\.cmd = 'SELECT' AND p\.roles = '\{(\w+)\}' AND p\.qual = '((?:[^']|'')*)' AND p\.with_check IS NULL/.exec(post);
    expect(pol).not.toBeNull();
    const lit = (x: string): string => `'${x.replace(/'/g, "''")}'`;
    const polRow = (want: string): string => `(${lit('cloud_deals')}, ${lit('cloud_deals_select_own')}, ${lit(want)})`;
    expect(pc).toContain(polRow(`select to ${pol![1]} permissive`));
    expect(pc).toContain(polRow(pol![2].replace(/''/g, "'")));
    expect(pc).toContain(polRow('(none)'));
    for (const kind of ['policy', 'policy qual text', 'policy with check text', 'pre-lane table grants api role', 'column', 'function security_definer', 'function config', 'trigger', 'data value'])
      expect(must(kind)).toBe(`${kind} true`);
    // authenticated's SELECT on the two retired tables is revoked
    expect(mig).toMatch(/^REVOKE SELECT ON TABLE public\.cloud_deal_messages, public\.cloud_deal_files FROM authenticated;$/m);
    const rx = cte(pc, 'rx(name, src, role, want, kind)').map((r) => r.join(' | '));
    for (const t of ['cloud_deal_messages', 'cloud_deal_files']) expect(rx).toContain(`${t} | table | authenticated |  | pre-lane table grants api role`);
    // the two new columns and the read-log deal key that became nullable
    const col = cte(pc, 'col(tbl, name, want)').map((r) => r.join(' | '));
    expect(col).toEqual(expect.arrayContaining(['mcp_connections | message_scope_max | text not null', 'mcp_message_reads | cloud_deal_id | uuid',
      'ai_app_connect_notices | can_change_todos | boolean not null']));
    // the readers: security definer, empty search_path, owned by mcp_reader, executable by mcp_reader and by no API role
    const fn = cte(pc, 'fn(sig, md5, owner, secdef, vol, lang, config, ret, strict, leak, par)');
    const fx = cte(pc, 'fx(sig, role, want, kind)').map((r) => r.join(' | '));
    // BACKLOG-4275 PR-1 (20261221100000) adds a last argument p_files boolean to both readers: a final at or after it pins them there
    const pFiles = (NAMED.find((f) => f.name === k)?.last ?? k) >= '20261221100000' ? ',boolean' : '';
    for (const sig of [`_mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid${pFiles})`, `_mcp_r_get_message(uuid,integer${pFiles})`]) {
      const r = fn.find((x) => x[0] === `public.${sig}`)!;
      expect(`${sig} ${r[2]} ${r[3]} ${r[6]}`).toBe(`${sig} mcp_reader true search_path=""`);
      for (const role of API) expect(fx).toContain(`public.${sig} | ${role} | ${role === 'mcp_reader'} | function execute api role`);
    }
    // the triggers on mcp_connections that keep the scope and the message scope fixed
    const trg = cte(pc, 'trg(name, tbl, want)').map((r) => r[0]);
    expect(trg).toEqual(expect.arrayContaining(['mcp_connections_scope_fixed', 'mcp_connections_scope_max_fixed']));
    // no function names a retired table; no API role holds a column privilege on one; cloud_deals has one policy
    expect(post).toContain('retired_named_by_no_function');
    const dat = cte(pc, 'dat(name, want)').map((r) => r.join(' | '));
    expect(dat).toEqual(expect.arrayContaining(['policies on cloud_deals | cloud_deals_select_own',
      'column privileges of anon, authenticated, service_role on cloud_deal_messages, cloud_deal_files | (none)',
      'functions in public naming cloud_deal_messages or cloud_deal_files | (none)']));
  });

  it('the apply file for 20261118100000 holds the migration as it is at HEAD', () => {
    const apply = read(join(REPO, 'supabase/tests/backlog-4263/apply-20261118100000.sql'));
    const mig = MIG.get(FIRST)!;
    expect(apply).toContain(`file md5 ${md5(mig)}`);
    expect(apply.includes(mig)).toBe(true);
    expect(apply).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i);
  });
});
