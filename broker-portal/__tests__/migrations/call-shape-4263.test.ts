/**
 * BACKLOG-4263 — a test call that must roll back ends in its result RAISE; a file that commits by design does not.
 *
 * A harness call is sent as ONE transaction and rolls back only because its last statement raises. Removing that
 * RAISE, putting a statement after it, or a COMMIT in the middle would make it commit. This test reads the committed
 * files (the same rule as supabase/tests/backlog-4263-sync2-t/call_shape.py, which each folder's gen.py check and the
 * two concurrency offline checks run):
 *   rolled_back: exactly one final result block (a DO whose body ends in an unconditional RAISE EXCEPTION '<MARKER> ...'),
 *                it is the last top-level statement, nothing after it, no top-level transaction control;
 *   commits:     no top-level transaction control, and it does not end in a result block;
 *   fragment:    no top-level transaction control.
 * The concurrency folders declare each file's class (and the line of its first write) in concurrency/README.md.
 * What this cannot see: it splits statements with its own quote/dollar/comment-aware scanner, not PostgreSQL's parser
 * (call_shape.py cross-checks that split against pglast where it is installed); and it reads files, not the calls
 * run.sh composes from them (the offline checks record those and check that the guard is the first statement of each).
 */

import { readFileSync, readdirSync } from 'fs';
import { join } from 'path';

const T = join(__dirname, '../../../supabase/tests');
const read = (p: string): string => readFileSync(join(T, p), 'utf8').replace(/\r\n?/g, '\n');

/** index just past the block comment opening at i; PostgreSQL nests block comments */
function commentEnd(text: string, start: number): number {
  let depth = 0;
  let i = start;
  while (i < text.length) {
    if (text.startsWith('/*', i)) {
      depth += 1;
      i += 2;
    } else if (text.startsWith('*/', i)) {
      depth -= 1;
      i += 2;
      if (depth === 0) return i;
    } else i += 1;
  }
  return text.length;
}

/** the words and semicolons of text, with comments, strings, quoted names and dollar-quoted texts blanked */
function codeWords(text: string): string[] {
  let out = '';
  let i = 0;
  const n = text.length;
  while (i < n) {
    if (text.startsWith('--', i)) {
      const j = text.indexOf('\n', i);
      i = j < 0 ? n : j;
      out += ' ';
      continue;
    }
    if (text.startsWith('/*', i)) {
      i = commentEnd(text, i);
      out += ' ';
      continue;
    }
    const c = text[i];
    if (c === "'" || c === '"') {
      let j = i + 1;
      for (;;) {
        j = text.indexOf(c, j);
        if (j < 0 || text[j + 1] !== c) break;
        j += 2;
      }
      i = j < 0 ? n : j + 1;
      out += ' ';
      continue;
    }
    if (c === '$' && (i === 0 || !/[A-Za-z0-9_]/.test(text[i - 1]))) {
      const m = /^\$([A-Za-z_][A-Za-z0-9_]*)?\$/.exec(text.slice(i));
      if (m) {
        const j = text.indexOf(m[0], i + m[0].length);
        i = j < 0 ? n : j + m[0].length;
        out += ' ';
        continue;
      }
    }
    out += c;
    i += 1;
  }
  return out.match(/[A-Za-z_][A-Za-z0-9_]*|;/g) ?? [];
}

/** ways a DO body can end without raising (the same rule as call_shape.exit_paths) */
function exitPaths(body: string): string[] {
  const w = codeWords(body).map((x) => x.toUpperCase());
  const stack: string[] = [];
  const bad: string[] = [];
  for (let i = 0; i < w.length; i += 1) {
    const x = w[i];
    const nxt = w[i + 1] ?? '';
    const prev = i ? w[i - 1] : '';
    if (x === 'BEGIN') stack.push('B');
    else if (x === 'CASE') stack.push('C');
    else if (x === 'LOOP') stack.push('L');
    else if (x === 'END') {
      if (nxt === 'IF') i += 1;
      else if (nxt === 'LOOP' || nxt === 'CASE') {
        const k = stack.lastIndexOf(nxt[0]);
        if (k >= 0) stack.splice(k, 1);
        i += 1;
      } else stack.pop();
    } else if (x === 'RETURN') bad.push('RETURN');
    else if (x === 'EXIT' || x === 'CONTINUE') {
      if (!stack.includes('L')) bad.push(`${x} outside a loop`);
      else if (nxt !== 'WHEN' && nxt !== ';') bad.push(`${x} ${nxt} (a labelled ${x})`);
    } else if (x === 'EXCEPTION' && prev !== 'RAISE' && stack.length === 1 && stack[0] === 'B') bad.push('an EXCEPTION handler on the outermost block');
  }
  return bad;
}

/** top-level statements, comments removed, string and dollar-quoted text kept */
function statements(text: string): string[] {
  const out: string[] = [];
  let cur = '';
  let i = 0;
  const n = text.length;
  while (i < n) {
    if (text.startsWith('--', i)) {
      const j = text.indexOf('\n', i);
      i = j < 0 ? n : j;
      continue;
    }
    if (text.startsWith('/*', i)) {
      i = commentEnd(text, i);
      cur += ' ';
      continue;
    }
    const c = text[i];
    if (c === "'") {
      let j = i + 1;
      for (;;) {
        j = text.indexOf("'", j);
        if (j < 0 || text[j + 1] !== "'") break;
        j += 2;
      }
      if (j < 0) j = n - 1;
      cur += text.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    if (c === '"') {
      let j = text.indexOf('"', i + 1);
      if (j < 0) j = n - 1;
      cur += text.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    if (c === '$' && (i === 0 || !/[A-Za-z0-9_]/.test(text[i - 1]))) {
      const m = /^\$([A-Za-z_][A-Za-z0-9_]*)?\$/.exec(text.slice(i));
      if (m) {
        const tag = m[0];
        let j = text.indexOf(tag, i + tag.length);
        if (j < 0) j = n - tag.length;
        cur += text.slice(i, j + tag.length);
        i = j + tag.length;
        continue;
      }
    }
    if (c === ';') {
      if (cur.trim()) out.push(cur.trim());
      cur = '';
      i += 1;
      continue;
    }
    cur += c;
    i += 1;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

const TXN = /^(COMMIT|END|ROLLBACK|ABORT|BEGIN|START\s+TRANSACTION|SAVEPOINT|RELEASE|PREPARE\s+TRANSACTION)\b/i;

function resultBlock(st: string): boolean {
  const m = /^DO\s+(\$[A-Za-z_0-9]*\$)([\s\S]*)\1\s*$/i.exec(st);
  if (!m) return false;
  const body = statements(m[2]);
  if (body.length < 2 || !/^END$/i.test(body[body.length - 1].trim())) return false;
  const last = body[body.length - 2].trim().replace(/^(DECLARE\b[\s\S]*?\bBEGIN|BEGIN)\s+/i, '');
  return /^RAISE\s+EXCEPTION\s+'[A-Z][A-Z0-9_]*\b[^']*'/i.test(last) && exitPaths(m[2]).length === 0;
}

function problems(kind: string, text: string): string[] {
  const st = statements(text);
  const bad = st.filter((s) => TXN.test(s)).map((s) => `transaction control: ${s.slice(0, 30)}`);
  if (kind === 'rolled_back') {
    const finals = st.map((s, i) => (resultBlock(s) ? i : -1)).filter((i) => i >= 0);
    if (finals.length !== 1) bad.push(`${finals.length} result blocks`);
    else if (finals[0] !== st.length - 1) bad.push(`${st.length - 1 - finals[0]} statement(s) after the result block`);
    if (st.length && !text.trimEnd().endsWith(';') && statements(text.slice(text.lastIndexOf(';') + 1)).length) bad.push('text after the last statement');
  }
  if (kind === 'commits' && st.length && resultBlock(st[st.length - 1])) bad.push('ends in a result RAISE');
  return bad;
}

const FOLDERS: Record<string, Record<string, string>> = {
  'backlog-4263-sync2-s1': { 'harness-s1.sql': 'rolled_back', 'apply-20261123100000.sql': 'commits', 'rollback-20261123100000.sql': 'commits' },
  'backlog-4263-sync2-s2': { 'harness-s2.sql': 'rolled_back', 'apply-20261123130000.sql': 'commits', 'rollback-20261123130000.sql': 'commits' },
  'backlog-4263-sync2-t': {
    'harness-t.sql': 'rolled_back', 'harness-t-controls.sql': 'rolled_back', 'harness-t-mutants.sql': 'rolled_back',
    'harness-t-fixtures.sql': 'rolled_back', 'harness-t-structure.sql': 'rolled_back',
    'apply-20261123140000.sql': 'commits', 'rollback-20261123140000.sql': 'commits',
  },
  'backlog-4263-sync2-n': {
    'harness-n.sql': 'rolled_back', 'harness-n-fixtures.sql': 'rolled_back', 'harness-n-structure.sql': 'rolled_back',
    'apply-20261123150000.sql': 'commits', 'rollback-20261123150000.sql': 'commits',
  },
  'backlog-4266': {
    'harness-4266.sql': 'rolled_back', 'harness-4266-fixtures.sql': 'rolled_back', 'harness-4266-structure.sql': 'rolled_back',
    'apply-20261123170000.sql': 'commits', 'rollback-20261123170000.sql': 'commits', 'dryrun-foreign-rows.sql': 'fragment',
  },
  'backlog-4265': {
    'harness-4265.sql': 'rolled_back', 'harness-4265-fixtures.sql': 'rolled_back', 'harness-4265-structure.sql': 'rolled_back',
    'apply-20261123160000.sql': 'commits', 'rollback-20261123160000.sql': 'commits', 'dryrun-foreign-rows.sql': 'fragment',
  },
  'backlog-4263-sync2-w': {
    'harness-w-fixtures.sql': 'rolled_back', 'harness-w-structure.sql': 'rolled_back', 'harness-w-controls.sql': 'rolled_back',
    'harness-w-mutants-1.sql': 'rolled_back', 'harness-w-mutants-2.sql': 'rolled_back', 'harness-w-mutants-3.sql': 'rolled_back',
    'harness-w-mutants-4.sql': 'rolled_back', 'harness-w-bound-probe.sql': 'rolled_back', 'harness-w-cap.sql': 'rolled_back',
    'apply-20261123180000.sql': 'commits', 'rollback-20261123180000.sql': 'commits', 'dryrun-foreign-rows.sql': 'fragment',
  },
  'backlog-4271-m1': {
    'harness-m1-fixtures.sql': 'rolled_back', 'harness-m1-structure.sql': 'rolled_back', 'harness-m1-controls-1.sql': 'rolled_back',
    'harness-m1-controls-2.sql': 'rolled_back', 'harness-m1-controls-3.sql': 'rolled_back', 'harness-m1-controls-4.sql': 'rolled_back',
    'harness-m1-controls-5.sql': 'rolled_back', 'harness-m1-controls-6.sql': 'rolled_back', 'harness-m1-controls-7.sql': 'rolled_back', 'harness-m1-mutants-1.sql': 'rolled_back',
    'harness-m1-mutants-2.sql': 'rolled_back', 'harness-m1-mutants-3.sql': 'rolled_back', 'harness-m1-mutants-4.sql': 'rolled_back',
    'harness-m1-mutants-5.sql': 'rolled_back', 'harness-m1-mutants-6.sql': 'rolled_back', 'harness-m1-mutants-7.sql': 'rolled_back',
    'apply-20261203100000.sql': 'commits', 'rollback-20261203100000.sql': 'commits', 'dryrun-eligible-rows.sql': 'fragment',
  },
  'backlog-4271-m2': {
    'harness-m2-fixtures.sql': 'rolled_back', 'harness-m2-structure.sql': 'rolled_back', 'harness-m2-controls-1.sql': 'rolled_back',
    'harness-m2-controls-2.sql': 'rolled_back', 'harness-m2-controls-3.sql': 'rolled_back', 'harness-m2-controls-4.sql': 'rolled_back',
    'harness-m2-controls-5.sql': 'rolled_back', 'harness-m2-controls-6.sql': 'rolled_back', 'harness-m2-mutants-1.sql': 'rolled_back', 'harness-m2-mutants-2.sql': 'rolled_back',
    'harness-m2-mutants-3.sql': 'rolled_back', 'harness-m2-mutants-4.sql': 'rolled_back', 'harness-m2-mutants-5.sql': 'rolled_back', 'harness-m2-mutants-6.sql': 'rolled_back',
    'harness-m2-cap.sql': 'rolled_back', 'harness-m2-capture.sql': 'rolled_back',
    'apply-20261203110000.sql': 'commits', 'rollback-20261203110000.sql': 'commits',
  },
  'backlog-4271-w': {
    'harness-wr-fixtures.sql': 'rolled_back', 'harness-wr-structure.sql': 'rolled_back', 'harness-wr-controls-1.sql': 'rolled_back', 'harness-wr-controls-2.sql': 'rolled_back',
    'harness-wr-controls-3.sql': 'rolled_back', 'harness-wr-controls-4.sql': 'rolled_back', 'harness-wr-controls-5.sql': 'rolled_back', 'harness-wr-controls-6.sql': 'rolled_back',
    'harness-wr-mutants-1.sql': 'rolled_back', 'harness-wr-mutants-2.sql': 'rolled_back', 'harness-wr-mutants-3.sql': 'rolled_back', 'harness-wr-mutants-4.sql': 'rolled_back',
    'harness-wr-mutants-5.sql': 'rolled_back',
  },
  'backlog-4263-sync2-erase': {
    'apply-20261123110000.sql': 'commits', 'apply-20261123120000.sql': 'commits', 'rollback-20261123110000.sql': 'commits',
    'rollback-20261123120000.sql': 'commits',
  },
  'backlog-4272-held-prod': {
    'apply-20261112170000.sql': 'commits',
    'apply-20261112180000.sql': 'commits',
    'apply-20261112190000.sql': 'commits',
    'apply-20261114110000.sql': 'commits',
    'apply-20261114130000.sql': 'commits',
    'apply-20261114140000.sql': 'commits',
    'apply-20261116100000.sql': 'commits',
    'apply-20261116120000.sql': 'commits',
    'apply-20261117120000.sql': 'commits',
    'postcheck-20261112170000.sql': 'commits',
    'postcheck-20261112180000.sql': 'commits',
    'postcheck-20261112190000.sql': 'commits',
    'postcheck-20261114110000.sql': 'commits',
    'postcheck-20261114130000.sql': 'commits',
    'postcheck-20261114140000.sql': 'commits',
    'postcheck-20261116100000.sql': 'commits',
    'postcheck-20261116120000.sql': 'commits',
    'stage-20261112170000-nas.sql': 'rolled_back',
    'stage-20261112180000-nas.sql': 'rolled_back',
    'stage-20261112190000-nas.sql': 'rolled_back',
    'stage-20261114110000-nas.sql': 'rolled_back',
    'stage-20261114130000-nas.sql': 'rolled_back',
    'stage-20261114140000-nas.sql': 'rolled_back',
    'stage-20261116100000-nas.sql': 'rolled_back',
    'stage-20261116120000-nas.sql': 'rolled_back',
    'stage-today-nas.sql': 'rolled_back',
    'undo-20261112170000.sql': 'commits',
    'undo-20261112180000.sql': 'commits',
    'undo-20261112190000.sql': 'commits',
    'undo-20261114110000.sql': 'commits',
    'undo-20261114130000.sql': 'commits',
    'undo-20261114140000.sql': 'commits',
    'undo-20261116100000.sql': 'commits',
    'undo-20261116120000.sql': 'commits',
  },
};
/** the file whose check passes the same classes to call_shape.gen_check */
const CHECKER: Record<string, string> = { 'backlog-4263-sync2-erase': 'harness.py' };

const WRITE = /^(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|GRANT|REVOKE|TRUNCATE|COMMENT|DO)\b|\bpublic\.__[A-Z]+_FN__\(|\bpublic\.cloud_\w+\(|pg_stat_statements_reset\(/i;
/** line of the first top-level statement that writes or may write (call_shape.first_write), or 'none' */
function firstWrite(text: string): string {
  for (const st of statements(text)) {
    if (WRITE.test(st)) {
      const k = text.indexOf(st.slice(0, 40));
      return String(text.slice(0, k).split('\n').length);
    }
  }
  return 'none';
}
const readmeClasses = (p: string): Record<string, string> =>
  Object.fromEntries([...read(p).matchAll(/^\| `([\w.-]+\.(?:sql|tpl))` \| (rolled_back|commits|fragment) \|/gm)].map((m) => [m[1], m[2]]));
/** the classes dict a folder's check passes to call_shape.gen_check, read from its source */
function checkerClasses(folder: string): Record<string, string> {
  const src = read(`${folder}/${CHECKER[folder] ?? 'gen.py'}`);
  const m = [...src.matchAll(/\.gen_check\([^{]*(\{[^}]*\})\)/g)];
  expect(m.length).toBe(1);
  return JSON.parse(m[0][1].replace(/'/g, '"'));
}



type Sites = { non_calls: string[]; helpers: string[]; producer: string; hand_built: string[]; compose_outputs: string[] };
const esc = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
/** the line without its shell comment: a # at the start of a word, outside quotes (call_shape._sh_code) */
function shCode(line: string): string {
  let q: string | null = null;
  for (let i = 0; i < line.length; i += 1) {
    const c = line[i];
    if (q === '"' && c === '\\') {
      i += 1;
      continue;
    }
    if (q) {
      if (c === q) q = null;
    } else if (c === "'" || c === '"') q = c;
    else if (c === '#' && (i === 0 || /\s/.test(line[i - 1]))) return line.slice(0, i).trimEnd();
  }
  return line.trimEnd();
}
/** the same reading of a run.sh as call_shape.transport_sites: [sent file names, problems] */
function transportSites(text: string, rules: Sites): [string[], string[]] {
  const code = text.replace(/\r\n/g, '\n').split('\n').map(shCode);
  const stripped = code.map((x) => x.trim());
  const bad = new Set<string>();
  const sent: [number, string][] = [];
  let func: string | null = null;
  code.forEach((x, k) => {
    const no = k + 1;
    const m = /^\s*([A-Za-z_]\w*)\(\)\s*\{/.exec(x);
    if (m) func = m[1];
    const mentions = (x.match(/\$\{?(?:K|K_REAL|SQL_TRANSPORT|T4263N_RUNNER)(?![A-Za-z0-9_])|\.claude\/bin\/kt-sql/g) ?? []).length;
    const names = [...x.matchAll(/(?:^|[\s(;&|])"?\$K"?\s+"\$tmp\/([A-Za-z0-9_.$-]+)"/g)].map((y) => y[1]);
    if (mentions > names.length && !rules.non_calls.includes(x.trim())) bad.add(`run.sh:${no}: a mention of $K that is neither an invocation of a guarded file nor a pinned non-call`);
    for (const nm of names) {
      if (/^\$[1-9]$/.test(nm) && func) {
        const i = Number(nm[1]);
        const f: string = func;
        const calls = stripped.filter((c) => new RegExp(`^${esc(f)}\\s`).test(c) && c.split(/\s+/).length > i).map((c) => c.split(/\s+/)[i]);
        if (!calls.length) bad.add(`run.sh:${no}: ${nm} inside ${f}() is never given a file`);
        for (const c of calls) sent.push([no, c]);
      } else if (nm.includes('$')) bad.add(`run.sh:${no}: a sent file name that is not fixed: ${nm}`);
      else sent.push([no, nm]);
    }
    if (func && (x.trim() === '}' || (m && x.trimEnd().endsWith('}')))) func = null;
  });
  for (const want of [...rules.non_calls, ...rules.helpers, ...rules.hand_built]) if (!stripped.includes(want)) bad.add(`pinned line not in run.sh: ${want.slice(0, 90)}`);
  for (const [no, nm] of sent) {
    const e = esc(nm);
    const w = new RegExp(`>\\s*"\\$tmp/${e}"`);
    const produced = rules.compose_outputs.includes(nm)
      || stripped.some((c) => new RegExp(`${rules.producer.replace('{N}', e)}(?=[\\s;]|$)`).test(c)) || rules.hand_built.some((h) => w.test(h));
    if (!produced) bad.add(`run.sh:${no}: ${nm} is sent but built by no guarded helper`);
    const touch = new RegExp(`\\$\\{?tmp\\}?/${e}(?![\\w.-])`);
    const invokes = (c: string): boolean => [...c.matchAll(/(?:^|[\s(;&|])"?\$K"?\s+"\$tmp\/([A-Za-z0-9_.$-]+)"/g)].some((y) => y[1] === nm);
    for (const c of stripped) if (touch.test(c) && !rules.hand_built.includes(c) && !invokes(c)) bad.add(`${nm} is touched outside the guarded helpers and its call: ${c.slice(0, 90)}`);
  }
  const uniq = [...new Set(sent.map(([, n]) => n))].sort();
  if (uniq.length < 5) bad.add(`only ${uniq.length} sent files found: the scan is not reading this run.sh`);
  return [uniq, [...bad].sort()];
}

describe('BACKLOG-4263 call shape', () => {
  for (const [folder, classes] of Object.entries(FOLDERS)) {
    it(`${folder}: every .sql file is declared, rolled-back calls end in their result RAISE, committing files do not`, () => {
      const files = readdirSync(join(T, folder)).filter((f) => f.endsWith('.sql')).sort();
      expect(files).toEqual(Object.keys(classes).sort());
      for (const [f, kind] of Object.entries(classes)) expect(`${f} ${problems(kind, read(`${folder}/${f}`)).join('; ')}`).toBe(`${f} `);
      expect(Object.values(classes).length).toBeGreaterThan(2);
    });
    it(`${folder}: the classes agree in three places (this test, the folder's check, the README table)`, () => {
      expect(readmeClasses(`${folder}/README.md`)).toEqual(classes);
      expect(checkerClasses(folder)).toEqual(classes);
    });
  }

  for (const folder of ['backlog-4263-sync2-s1/concurrency', 'backlog-4263-sync2-erase/concurrency']) {
    it(`${folder}: the README declares every file's class and first write, and each file has its class's shape`, () => {
      const rows = [...read(`${folder}/README.md`).matchAll(/^\| `([\w.-]+\.sql)` \| (rolled_back|commits|fragment) \| (none|\d+) \|/gm)];
      const table = Object.fromEntries(rows.map((m) => [m[1], m[2]]));
      const files = readdirSync(join(T, folder)).filter((f) => f.endsWith('.sql')).sort();
      expect(Object.keys(table).sort()).toEqual(files);
      for (const [f, kind] of Object.entries(table)) expect(`${f} ${problems(kind, read(`${folder}/${f}`)).join('; ')}`).toBe(`${f} `);
      for (const m of rows) if (m[2] !== 'fragment') expect(`${m[1]} first write ${firstWrite(read(`${folder}/${m[1]}`))}`).toBe(`${m[1]} first write ${m[3]}`);
      expect(Object.values(table).filter((k) => k === 'commits').length).toBeGreaterThan(3);
    });
  }

  // BACKLOG-4272 K1: the race pair R8e (kit K-I): session 1 of each pair and the race setup/teardown commit; the rest end in
  // their result RAISE. The classes agree in three places: this dict, gen.py's RACE_FILE_CLASSES and the README's race table.
  const RACES_M1: Record<string, string> = {
    'races/races-e-a.sql': 'commits', 'races/races-e-b.sql': 'rolled_back', 'races/races-e-pre.sql': 'rolled_back',
    'races/races-e-m-a.sql': 'commits', 'races/races-e-m-b.sql': 'rolled_back', 'races/races-e-m-pre.sql': 'rolled_back',
    'races/race-setup.sql': 'commits', 'races/race-teardown.sql': 'commits', 'races/fp-db.sql': 'rolled_back',
    'races/r0-rehearsal.sql': 'rolled_back', 'races/r0m-rehearsal-teardown-order.sql': 'rolled_back',
    'races/r0m2-rehearsal-teardown-order-unchecked.sql': 'rolled_back',
  };
  it('backlog-4271-m1/races: every .sql file is declared and has its class\'s shape; the classes agree in three places', () => {
    const files = readdirSync(join(T, 'backlog-4271-m1/races')).filter((f) => f.endsWith('.sql')).map((f) => `races/${f}`).sort();
    expect(files).toEqual(Object.keys(RACES_M1).sort());
    for (const [f, kind] of Object.entries(RACES_M1)) expect(`${f} ${problems(kind, read(`backlog-4271-m1/${f}`)).join('; ')}`).toBe(`${f} `);
    const table = Object.fromEntries([...read('backlog-4271-m1/README.md').matchAll(/^\| `(races\/[\w.-]+\.sql)` \| (rolled_back|commits) \|/gm)].map((m) => [m[1], m[2]]));
    expect(table).toEqual(RACES_M1);
    const src = read('backlog-4271-m1/gen.py');
    const m = /^RACE_FILE_CLASSES = (\{[^}]*\})$/m.exec(src);
    expect(m).not.toBeNull();
    expect(JSON.parse((m as RegExpExecArray)[1].replace(/'/g, '"'))).toEqual(RACES_M1);
    expect(Object.values(RACES_M1).filter((k) => k === 'commits').length).toBe(4);
  });

  // BACKLOG-4273 K5: WB-P, the two-session pair for the busy bound (dry-run database only, outside the kit): its setup and
  // teardown commit; both sessions, the twins, the precondition and the rehearsal end in their result RAISE. The classes agree in three
  // places: this dict, two-session/wbp.py's WBP_FILE_CLASSES and the two-session README's table.
  const WBP_W: Record<string, string> = {
    'two-session/wbp-setup.sql': 'commits', 'two-session/wbp-pre.sql': 'rolled_back', 'two-session/wbp-s1.sql': 'rolled_back',
    'two-session/wbp-s2.sql': 'rolled_back', 'two-session/wbp-s2-t1.sql': 'rolled_back', 'two-session/wbp-s2-t2.sql': 'rolled_back',
    'two-session/wbp-teardown.sql': 'commits', 'two-session/wbp-rehearse.sql': 'rolled_back',
  };
  it('backlog-4271-w/two-session: every .sql file is declared and has its class\'s shape; the classes agree in three places', () => {
    const files = readdirSync(join(T, 'backlog-4271-w/two-session')).filter((f) => f.endsWith('.sql')).map((f) => `two-session/${f}`).sort();
    expect(files).toEqual(Object.keys(WBP_W).sort());
    for (const [f, kind] of Object.entries(WBP_W)) expect(`${f} ${problems(kind, read(`backlog-4271-w/${f}`)).join('; ')}`).toBe(`${f} `);
    const table = Object.fromEntries([...read('backlog-4271-w/two-session/README.md').matchAll(/^\| `(two-session\/[\w.-]+\.sql)` \| (rolled_back|commits) \|/gm)].map((m) => [m[1], m[2]]));
    expect(table).toEqual(WBP_W);
    const m = /^WBP_FILE_CLASSES = (\{[^}]*\})$/m.exec(read('backlog-4271-w/two-session/wbp.py'));
    expect(m).not.toBeNull();
    expect(JSON.parse((m as RegExpExecArray)[1].replace(/'/g, '"'))).toEqual(WBP_W);
    expect(Object.values(WBP_W).filter((k) => k === 'commits').length).toBe(2);
  });

  // BACKLOG-4272 K6: the desktop recorded pass (K4): both stage files end in their result RAISE. The classes agree in three
  // places: this dict, desktop.py's FILES (the stage files it writes) and the README's desktop-pass table.
  const DESKTOP_M1: Record<string, string> = {
    'desktop-pass/dp-newids.sql': 'rolled_back', 'desktop-pass/dp-real.sql': 'rolled_back',
  };
  it('backlog-4271-m1/desktop-pass: every .sql file is declared and has its class\'s shape; the classes agree in three places', () => {
    const files = readdirSync(join(T, 'backlog-4271-m1/desktop-pass')).filter((f) => f.endsWith('.sql')).map((f) => `desktop-pass/${f}`).sort();
    expect(files).toEqual(Object.keys(DESKTOP_M1).sort());
    for (const [f, kind] of Object.entries(DESKTOP_M1)) expect(`${f} ${problems(kind, read(`backlog-4271-m1/${f}`)).join('; ')}`).toBe(`${f} `);
    const table = Object.fromEntries([...read('backlog-4271-m1/README.md').matchAll(/^\| `(desktop-pass\/[\w.-]+\.sql)` \| (rolled_back|commits) \|/gm)].map((m) => [m[1], m[2]]));
    expect(table).toEqual(DESKTOP_M1);
    const src = read('backlog-4271-m1/desktop.py');
    expect(src).toMatch(/^DIR = 'desktop-pass'$/m);
    const written = [...src.matchAll(/^ {4}f'\{DIR\}\/([\w.-]+\.sql)': /gm)].map((m) => `desktop-pass/${m[1]}`).sort();
    expect(written).toHaveLength(2);
    expect(written).toEqual(Object.keys(DESKTOP_M1).sort());
  });

  // BACKLOG-4272 K6b-3: the BACKLOG-4273 req folder (generated by its gen.py, which has no class table): every stage ends
  // in its result RAISE; the apply and rollback files commit. Declared here only; the folder is read as merged.
  const REQ_4273: Record<string, string> = {
    'apply-20261207100000.sql': 'commits', 'rollback-20261207100000.sql': 'commits',
    'harness-req-r0.sql': 'rolled_back', 'harness-req-probe.sql': 'rolled_back',
    'harness-req-controls-fix.sql': 'rolled_back', 'harness-req-controls-m1.sql': 'rolled_back',
    'harness-req-controls-m2.sql': 'rolled_back', 'harness-req-controls-m3.sql': 'rolled_back',
    'harness-req-c6-clean.sql': 'rolled_back', 'harness-req-c6-grant_added.sql': 'rolled_back',
    'harness-req-c6-no_search_path.sql': 'rolled_back', 'harness-req-c6-owner_changed.sql': 'rolled_back',
    'harness-req-c6-pre_read_not_kept.sql': 'rolled_back', 'harness-req-c6-run_twice.sql': 'rolled_back',
    'harness-req-c6-security_definer.sql': 'rolled_back', 'harness-req-rollback.sql': 'rolled_back',
    'harness-req-rollback-alone.sql': 'rolled_back',
  };
  it('backlog-4273-req: every .sql file is declared and has its class\'s shape', () => {
    const files = readdirSync(join(T, 'backlog-4273-req')).filter((f) => f.endsWith('.sql')).sort();
    expect(files).toEqual(Object.keys(REQ_4273).sort());
    for (const [f, kind] of Object.entries(REQ_4273)) expect(`${f} ${problems(kind, read(`backlog-4273-req/${f}`)).join('; ')}`).toBe(`${f} `);
    expect(Object.values(REQ_4273).filter((k) => k === 'rolled_back').length).toBe(15);
    expect(Object.values(REQ_4273).filter((k) => k === 'commits').length).toBe(2);
  });

  // BACKLOG-4271 S3-A part 1 (migration 20261209100000): the folder's stage files and its two-session files
  const S3A_4271: Record<string, string> = {
    'apply-20261209100000.sql': 'commits',
    'harness-s3a-c6-clean.sql': 'rolled_back',
    'harness-s3a-c6-column_write_authenticated.sql': 'rolled_back',
    'harness-s3a-c6-grant_purge_authenticated.sql': 'rolled_back',
    'harness-s3a-c6-grant_setter_anon.sql': 'rolled_back',
    'harness-s3a-c6-helper_public.sql': 'rolled_back',
    'harness-s3a-c6-notices_rls_off.sql': 'rolled_back',
    'harness-s3a-c6-purge_names_settings.sql': 'rolled_back',
    'harness-s3a-c6-purges_select_authenticated.sql': 'rolled_back',
    'harness-s3a-c6-run_twice.sql': 'rolled_back',
    'harness-s3a-c6-setter_not_definer.sql': 'rolled_back',
    'harness-s3a-c6-step_written_elsewhere.sql': 'rolled_back',
    'harness-s3a-controls-active_copy.sql': 'rolled_back',
    'harness-s3a-controls-and_not_or.sql': 'rolled_back',
    'harness-s3a-controls-batched_no_job.sql': 'rolled_back',
    'harness-s3a-controls-bytes_ge.sql': 'rolled_back',
    'harness-s3a-controls-bytes_without_job.sql': 'rolled_back',
    'harness-s3a-controls-claim_no_caller_check.sql': 'rolled_back',
    'harness-s3a-controls-claim_no_lease.sql': 'rolled_back',
    'harness-s3a-controls-done_no_caller_check.sql': 'rolled_back',
    'harness-s3a-controls-done_no_status_guard.sql': 'rolled_back',
    'harness-s3a-controls-expire_raise_only.sql': 'rolled_back',
    'harness-s3a-controls-fix.sql': 'rolled_back',
    'harness-s3a-controls-flag_left_on.sql': 'rolled_back',
    'harness-s3a-controls-gate_noflag.sql': 'rolled_back',
    'harness-s3a-controls-gen_not_raised.sql': 'rolled_back',
    'harness-s3a-controls-imp_late.sql': 'rolled_back',
    'harness-s3a-controls-live_24h.sql': 'rolled_back',
    'harness-s3a-controls-live_nomode.sql': 'rolled_back',
    'harness-s3a-controls-live_nostep.sql': 'rolled_back',
    'harness-s3a-controls-lower_gated.sql': 'rolled_back',
    'harness-s3a-controls-notice_on_repeat.sql': 'rolled_back',
    'harness-s3a-controls-off_gen_kept.sql': 'rolled_back',
    'harness-s3a-controls-off_no_delete.sql': 'rolled_back',
    'harness-s3a-controls-off_no_reset.sql': 'rolled_back',
    'harness-s3a-controls-on_no_purge_check.sql': 'rolled_back',
    'harness-s3a-controls-purge_all_owners.sql': 'rolled_back',
    'harness-s3a-controls-purge_row_outside_unit.sql': 'rolled_back',
    'harness-s3a-controls-ready_nocoalesce.sql': 'rolled_back',
    'harness-s3a-controls-ready_noswitch.sql': 'rolled_back',
    'harness-s3a-controls-rows_across_owners.sql': 'rolled_back',
    'harness-s3a-controls-rows_ge.sql': 'rolled_back',
    'harness-s3a-controls-rows_term_removed.sql': 'rolled_back',
    'harness-s3a-controls-rows_without_job.sql': 'rolled_back',
    'harness-s3a-r0.sql': 'rolled_back',
    'harness-s3a-rollback-alone.sql': 'rolled_back',
    'harness-s3a-rollback-owed.sql': 'rolled_back',
    'harness-s3a-rollback.sql': 'rolled_back',
    'rollback-20261209100000.sql': 'commits',
    // S3-A part 2 (migration 20261209110000, gen3b.py)
    'apply-20261209110000.sql': 'commits',
    'harness-s3b-c6-arm_public.sql': 'rolled_back',
    'harness-s3b-c6-clean.sql': 'rolled_back',
    'harness-s3b-c6-grant_erase_authenticated.sql': 'rolled_back',
    'harness-s3b-c6-grant_writer_anon.sql': 'rolled_back',
    'harness-s3b-c6-no_v3a.sql': 'rolled_back',
    'harness-s3b-c6-run_twice.sql': 'rolled_back',
    'harness-s3b-c6-step_written_elsewhere.sql': 'rolled_back',
    'harness-s3b-c6-writer_not_definer.sql': 'rolled_back',
    'harness-s3b-controls-arm_b_off.sql': 'rolled_back',
    'harness-s3b-controls-arm_le.sql': 'rolled_back',
    'harness-s3b-controls-arm_no_null.sql': 'rolled_back',
    'harness-s3b-controls-arm_one_window.sql': 'rolled_back',
    'harness-s3b-controls-erase_delete.sql': 'rolled_back',
    'harness-s3b-controls-erase_dry_writes.sql': 'rolled_back',
    'harness-s3b-controls-erase_no_caller_check.sql': 'rolled_back',
    'harness-s3b-controls-erase_no_owner.sql': 'rolled_back',
    'harness-s3b-controls-fix.sql': 'rolled_back',
    'harness-s3b-dry-partb.sql': 'rolled_back',
    'harness-s3b-pc-clean.sql': 'rolled_back',
    'harness-s3b-pc-index-owner-only.sql': 'rolled_back',
    'harness-s3b-controls-limit_null_one.sql': 'rolled_back',
    'harness-s3b-controls-more_false.sql': 'rolled_back',
    'harness-s3b-controls-no_byte_cap.sql': 'rolled_back',
    'harness-s3b-controls-vanish_no_relock.sql': 'rolled_back',
    'harness-s3b-controls-vanish_unhandled.sql': 'rolled_back',
    'harness-s3b-controls-future_ge.sql': 'rolled_back',
    'harness-s3b-controls-future_none.sql': 'rolled_back',
    'harness-s3b-controls-future_writer_only.sql': 'rolled_back',
    'harness-s3b-controls-list_no_owner.sql': 'rolled_back',
    'harness-s3b-controls-list_no_stale.sql': 'rolled_back',
    'harness-s3b-controls-no_active_gate.sql': 'rolled_back',
    'harness-s3b-controls-no_all_switch.sql': 'rolled_back',
    'harness-s3b-controls-no_date_check.sql': 'rolled_back',
    'harness-s3b-controls-no_level_gate.sql': 'rolled_back',
    'harness-s3b-controls-no_stale_rule.sql': 'rolled_back',
    'harness-s3b-controls-owners_no_caller_check.sql': 'rolled_back',
    'harness-s3b-controls-owners_no_step.sql': 'rolled_back',
    'harness-s3b-controls-tomb_delete.sql': 'rolled_back',
    'harness-s3b-controls-tomb_level_gate.sql': 'rolled_back',
    'harness-s3b-controls-tomb_no_install.sql': 'rolled_back',
    'harness-s3b-controls-tomb_no_owner.sql': 'rolled_back',
    'harness-s3b-controls-version0.sql': 'rolled_back',
    'harness-s3b-controls-w_no_owner.sql': 'rolled_back',
    'harness-s3b-controls-window_from_row.sql': 'rolled_back',
    'harness-s3b-controls-window_one_channel.sql': 'rolled_back',
    'harness-s3b-r0.sql': 'rolled_back',
    'harness-s3b-rollback-a-first.sql': 'rolled_back',
    'harness-s3b-rollback-alone.sql': 'rolled_back',
    'harness-s3b-rollback-order.sql': 'rolled_back',
    'harness-s3b-rollback-rows.sql': 'rolled_back',
    'harness-s3b-rollback.sql': 'rolled_back',
    'rollback-20261209110000.sql': 'commits',
    // S3-B part 1 (migration 20261210110000, a placeholder version until claimed; gen4a.py)
    'apply-20261210110000.sql': 'commits',
    'harness-v4a-c6-account_authenticated.sql': 'rolled_back',
    'harness-v4a-c6-account_of_mcp_reader.sql': 'rolled_back',
    'harness-v4a-c6-clean.sql': 'rolled_back',
    'harness-v4a-c6-helper_volatile.sql': 'rolled_back',
    'harness-v4a-c6-least_on_level.sql': 'rolled_back',
    'harness-v4a-c6-no_v3b.sql': 'rolled_back',
    'harness-v4a-c6-run_twice.sql': 'rolled_back',
    'harness-v4a-c6-second_inserter.sql': 'rolled_back',
    'harness-v4a-c6-trigger_disabled.sql': 'rolled_back',
    'harness-v4a-c6-view_not_definer.sql': 'rolled_back',
    'harness-v4a-controls-acclist_days_from_account.sql': 'rolled_back',
    'harness-v4a-controls-account_level_default_all.sql': 'rolled_back',
    'harness-v4a-controls-account_not_own.sql': 'rolled_back',
    'harness-v4a-controls-approve_no_checks.sql': 'rolled_back',
    'harness-v4a-controls-approve_no_email_eq.sql': 'rolled_back',
    'harness-v4a-controls-approve_no_gen.sql': 'rolled_back',
    'harness-v4a-controls-approve_no_level_eq.sql': 'rolled_back',
    'harness-v4a-controls-approve_no_text_eq.sql': 'rolled_back',
    'harness-v4a-controls-approve_unstamped_ok.sql': 'rolled_back',
    'harness-v4a-controls-ceiling_not_stamped.sql': 'rolled_back',
    'harness-v4a-controls-claim_no_caller_check.sql': 'rolled_back',
    'harness-v4a-controls-claim_old_keys.sql': 'rolled_back',
    'harness-v4a-controls-days_account_email.sql': 'rolled_back',
    'harness-v4a-controls-days_check_dropped.sql': 'rolled_back',
    'harness-v4a-controls-days_plain_least.sql': 'rolled_back',
    'harness-v4a-controls-days_trigger_off.sql': 'rolled_back',
    'harness-v4a-controls-days_trigger_widen_ok.sql': 'rolled_back',
    'harness-v4a-controls-fix.sql': 'rolled_back',
    'harness-v4a-controls-helper_drift_no_switch.sql': 'rolled_back',
    'harness-v4a-controls-notice_no_ceiling.sql': 'rolled_back',
    'harness-v4a-controls-rank_else1.sql': 'rolled_back',
    'harness-v4a-controls-rank_lower.sql': 'rolled_back',
    'harness-v4a-controls-rank_text_least.sql': 'rolled_back',
    'harness-v4a-controls-scope_account_only.sql': 'rolled_back',
    'harness-v4a-controls-scope_no_switch.sql': 'rolled_back',
    'harness-v4a-controls-scope_unknown_null.sql': 'rolled_back',
    'harness-v4a-controls-view_days_swapped.sql': 'rolled_back',
    'harness-v4a-prebuild.sql': 'rolled_back',
    'harness-v4a-r0.sql': 'rolled_back',
    'harness-v4a-rollback-3b-first.sql': 'rolled_back',
    'harness-v4a-rollback-all-conn.sql': 'rolled_back',
    'harness-v4a-rollback-alone.sql': 'rolled_back',
    'harness-v4a-rollback-order.sql': 'rolled_back',
    'harness-v4a-rollback-v4b-applied.sql': 'rolled_back',
    'harness-v4a-rollback.sql': 'rolled_back',
    'rollback-20261210110000.sql': 'commits',
  };
  const S3A_4271_TS: Record<string, string> = {
    'ts-lower-vs-off-s1.sql': 'commits',
    'ts-lower-vs-off-s2.sql': 'rolled_back',
    'ts-off-first-s1.sql': 'rolled_back',
    'ts-off-first-s2.sql': 'rolled_back',
    'ts-off-vs-lower-s1.sql': 'commits',
    'ts-off-vs-lower-s2.sql': 'rolled_back',
    'ts-off-vs-purge-s1.sql': 'commits',
    'ts-off-vs-purge-s2.sql': 'rolled_back',
    'ts-on-vs-purge-s1.sql': 'commits',
    'ts-on-vs-purge-s2.sql': 'rolled_back',
    'ts-purge-vs-off-s1.sql': 'commits',
    'ts-purge-vs-off-s2.sql': 'rolled_back',
    'ts-purge-vs-on-s1.sql': 'commits',
    'ts-purge-vs-on-s2.sql': 'rolled_back',
    'ts-setter-first-s1.sql': 'rolled_back',
    'ts-setter-first-s2.sql': 'rolled_back',
    'ts-setup.sql': 'commits',
    'ts-teardown.sql': 'commits',
    'tsb-arm-then-deal-s1.sql': 'commits',
    'tsb-arm-then-deal-s2.sql': 'rolled_back',
    'tsb-deal-vs-scope-s1.sql': 'rolled_back',
    'tsb-deal-vs-scope-s2.sql': 'rolled_back',
    'tsb-erase-then-resend-s1.sql': 'commits',
    'tsb-erase-then-resend-s2.sql': 'rolled_back',
    'tsb-erase-vs-resend-s1.sql': 'rolled_back',
    'tsb-erase-vs-resend-s2.sql': 'rolled_back',
    'tsb-lower-vs-scope-s1.sql': 'rolled_back',
    'tsb-lower-vs-scope-s2.sql': 'rolled_back',
    'tsb-off-vs-scope-s1.sql': 'rolled_back',
    'tsb-off-vs-scope-s2.sql': 'rolled_back',
    'tsb-resend-vs-erase-s1.sql': 'rolled_back',
    'tsb-resend-vs-erase-s2.sql': 'rolled_back',
    'tsb-scope-vs-deal-s1.sql': 'rolled_back',
    'tsb-scope-vs-deal-s2.sql': 'rolled_back',
    'tsb-scope-vs-lower-s1.sql': 'rolled_back',
    'tsb-scope-vs-lower-s2.sql': 'rolled_back',
    'tsb-scope-vs-off-s1.sql': 'rolled_back',
    'tsb-scope-vs-off-s2.sql': 'rolled_back',
    'tsb-setter-vs-erase-s1.sql': 'rolled_back',
    'tsb-setter-vs-erase-s2.sql': 'rolled_back',
    'tsb-setup.sql': 'commits',
    'tsb-teardown.sql': 'commits',
    'tv4a-app-vs-off-s1.sql': 'rolled_back',
    'tv4a-app-vs-off-s2.sql': 'rolled_back',
    'tv4a-app-vs-set-s1.sql': 'rolled_back',
    'tv4a-app-vs-set-s2.sql': 'rolled_back',
    'tv4a-off-vs-app-s1.sql': 'rolled_back',
    'tv4a-off-vs-app-s2.sql': 'rolled_back',
    'tv4a-req-held-vs-app-restore_removed-s1.sql': 'rolled_back',
    'tv4a-req-held-vs-app-restore_removed-s2.sql': 'rolled_back',
    'tv4a-req-held-vs-app-s1.sql': 'rolled_back',
    'tv4a-req-held-vs-app-s2.sql': 'rolled_back',
    'tv4a-set-view-commit-s1.sql': 'commits',
    'tv4a-set-view-commit-s2.sql': 'rolled_back',
    'tv4a-set-vs-app-s1.sql': 'rolled_back',
    'tv4a-set-vs-app-s2.sql': 'rolled_back',
    'tv4a-set-vs-view-s1.sql': 'rolled_back',
    'tv4a-set-vs-view-s2.sql': 'rolled_back',
    'tv4a-setup.sql': 'commits',
    'tv4a-teardown.sql': 'commits',
    'tv4a-view-vs-set-s1.sql': 'rolled_back',
    'tv4a-view-vs-set-s2.sql': 'rolled_back',
  };
  // S3-A part 2: the C-CAP-ERASE fixture (setup and teardown commit; their dry-run twins and the measure roll back)
  const S3A_4271_CAP: Record<string, string> = {
    'cap-dry-setup.sql': 'rolled_back',
    'cap-dry-teardown.sql': 'rolled_back',
    'cap-measure.sql': 'rolled_back',
    'cap-setup.sql': 'commits',
    'cap-teardown.sql': 'commits',
  };
  it('backlog-4271-s3a: every .sql file is declared and has its class\'s shape', () => {
    const files = readdirSync(join(T, 'backlog-4271-s3a')).filter((f) => f.endsWith('.sql')).sort();
    expect(files).toEqual(Object.keys(S3A_4271).sort());
    for (const [f, kind] of Object.entries(S3A_4271)) expect(`${f} ${problems(kind, read(`backlog-4271-s3a/${f}`)).join('; ')}`).toBe(`${f} `);
    expect(Object.values(S3A_4271).filter((k) => k === 'rolled_back').length).toBe(143);
    expect(Object.values(S3A_4271).filter((k) => k === 'commits').length).toBe(6);
    const ts = readdirSync(join(T, 'backlog-4271-s3a/two-session')).filter((f) => f.endsWith('.sql')).sort();
    expect(ts).toEqual(Object.keys(S3A_4271_TS).sort());
    for (const [f, kind] of Object.entries(S3A_4271_TS)) expect(`${f} ${problems(kind, read(`backlog-4271-s3a/two-session/${f}`)).join('; ')}`).toBe(`${f} `);
    expect(Object.values(S3A_4271_TS).filter((k) => k === 'rolled_back').length).toBe(47);
    expect(Object.values(S3A_4271_TS).filter((k) => k === 'commits').length).toBe(15);
    const cap = readdirSync(join(T, 'backlog-4271-s3a/cap-erase')).filter((f) => f.endsWith('.sql')).sort();
    expect(cap).toEqual(Object.keys(S3A_4271_CAP).sort());
    for (const [f, kind] of Object.entries(S3A_4271_CAP)) expect(`${f} ${problems(kind, read(`backlog-4271-s3a/cap-erase/${f}`)).join('; ')}`).toBe(`${f} `);
  });

  // BACKLOG-4268 PR-1 (migration 20261210100000, backlog-4268/gen.py): the stage files and the two-session files
  const N4268: Record<string, string> = {
    'apply-20261210100000.sql': 'commits',
    'harness-4268-c6-ack_no_search_path.sql': 'rolled_back',
    'harness-4268-c6-backoff_public.sql': 'rolled_back',
    'harness-4268-c6-clean.sql': 'rolled_back',
    'harness-4268-c6-grant_list_authenticated.sql': 'rolled_back',
    'harness-4268-c6-list_not_definer.sql': 'rolled_back',
    'harness-4268-c6-no_default.sql': 'rolled_back',
    'harness-4268-c6-no_s3b.sql': 'rolled_back',
    'harness-4268-c6-run_twice.sql': 'rolled_back',
    'harness-4268-c6-truncate_authenticated.sql': 'rolled_back',
    'harness-4268-controls-ack_cap.sql': 'rolled_back',
    'harness-4268-controls-ack_no_caller.sql': 'rolled_back',
    'harness-4268-controls-ack_scope.sql': 'rolled_back',
    'harness-4268-controls-cap_account.sql': 'rolled_back',
    'harness-4268-controls-cap_connect.sql': 'rolled_back',
    'harness-4268-controls-cap_move.sql': 'rolled_back',
    'harness-4268-controls-claim_no_caller.sql': 'rolled_back',
    'harness-4268-controls-duejit_account.sql': 'rolled_back',
    'harness-4268-controls-duejit_connect.sql': 'rolled_back',
    'harness-4268-controls-duejit_move.sql': 'rolled_back',
    'harness-4268-controls-fix.sql': 'rolled_back',
    'harness-4268-controls-gaveup_write.sql': 'rolled_back',
    'harness-4268-controls-guard_account.sql': 'rolled_back',
    'harness-4268-controls-guard_connect.sql': 'rolled_back',
    'harness-4268-controls-guard_move.sql': 'rolled_back',
    'harness-4268-controls-keep_account.sql': 'rolled_back',
    'harness-4268-controls-keep_connect.sql': 'rolled_back',
    'harness-4268-controls-keep_move.sql': 'rolled_back',
    'harness-4268-controls-list_alerted.sql': 'rolled_back',
    'harness-4268-controls-list_grant_anon.sql': 'rolled_back',
    'harness-4268-controls-leasejit_account.sql': 'rolled_back',
    'harness-4268-controls-leasejit_connect.sql': 'rolled_back',
    'harness-4268-controls-leasejit_move.sql': 'rolled_back',
    'harness-4268-controls-list_no_caller.sql': 'rolled_back',
    'harness-4268-controls-nocount_account.sql': 'rolled_back',
    'harness-4268-controls-nocount_connect.sql': 'rolled_back',
    'harness-4268-controls-nocount_move.sql': 'rolled_back',
    'harness-4268-controls-nonull.sql': 'rolled_back',
    'harness-4268-controls-nosched_account.sql': 'rolled_back',
    'harness-4268-controls-nosched_connect.sql': 'rolled_back',
    'harness-4268-controls-nosched_move.sql': 'rolled_back',
    'harness-4268-controls-notime_account.sql': 'rolled_back',
    'harness-4268-controls-notime_connect.sql': 'rolled_back',
    'harness-4268-controls-notime_move.sql': 'rolled_back',
    'harness-4268-controls-rearm_keeps.sql': 'rolled_back',
    'harness-4268-controls-reset_account.sql': 'rolled_back',
    'harness-4268-controls-reset_connect.sql': 'rolled_back',
    'harness-4268-controls-reset_move.sql': 'rolled_back',
    'harness-4268-controls-stale_account.sql': 'rolled_back',
    'harness-4268-controls-stale_connect.sql': 'rolled_back',
    'harness-4268-controls-stale_move.sql': 'rolled_back',
    'harness-4268-controls-tried_null_only.sql': 'rolled_back',
    'harness-4268-controls-tried_write.sql': 'rolled_back',
    'harness-4268-dry-partb.sql': 'rolled_back',
    'harness-4268-legacy.sql': 'rolled_back',
    'harness-4268-pc-clean.sql': 'rolled_back',
    'harness-4268-pc-giveup_cols.sql': 'rolled_back',
    'harness-4268-pc-giveup_type.sql': 'rolled_back',
    'harness-4268-prebuild-fix.sql': 'rolled_back',
    'harness-4268-prebuild-guard.sql': 'rolled_back',
    'harness-4268-r0.sql': 'rolled_back',
    'harness-4268-rollback-a-while-applied.sql': 'rolled_back',
    'harness-4268-rollback-alone.sql': 'rolled_back',
    'harness-4268-rollback-order.sql': 'rolled_back',
    'harness-4268-rollback-unalerted.sql': 'rolled_back',
    'harness-4268-rollback-v4a.sql': 'rolled_back',
    'harness-4268-rollback.sql': 'rolled_back',
    'rollback-20261210100000.sql': 'commits',
  };
  const N4268_TS: Record<string, string> = {
    'ts-neither-s1.sql': 'commits',
    'ts-neither-s2.sql': 'rolled_back',
    'ts-outer-s1.sql': 'commits',
    'ts-outer-s2.sql': 'rolled_back',
    'ts-real-s1.sql': 'commits',
    'ts-real-s2.sql': 'rolled_back',
    'ts-reset.sql': 'commits',
    'ts-setup.sql': 'commits',
    'ts-teardown.sql': 'commits',
  };
  it('backlog-4268: every .sql file is declared and has its class\'s shape', () => {
    const files = readdirSync(join(T, 'backlog-4268')).filter((f) => f.endsWith('.sql')).sort();
    expect(files).toEqual(Object.keys(N4268).sort());
    for (const [f, kind] of Object.entries(N4268)) expect(`${f} ${problems(kind, read(`backlog-4268/${f}`)).join('; ')}`).toBe(`${f} `);
    expect(Object.values(N4268).filter((k) => k === 'rolled_back').length).toBe(66);
    expect(Object.values(N4268).filter((k) => k === 'commits').length).toBe(2);
    const ts = readdirSync(join(T, 'backlog-4268/two-session')).filter((f) => f.endsWith('.sql')).sort();
    expect(ts).toEqual(Object.keys(N4268_TS).sort());
    for (const [f, kind] of Object.entries(N4268_TS)) expect(`${f} ${problems(kind, read(`backlog-4268/two-session/${f}`)).join('; ')}`).toBe(`${f} `);
    expect(Object.values(N4268_TS).filter((k) => k === 'rolled_back').length).toBe(3);
    expect(Object.values(N4268_TS).filter((k) => k === 'commits').length).toBe(6);
  });

  // BACKLOG-4271 S3-A pre-sitting kit and PR-0 volume kit: two plain reads (fragments), the rolled-back reads and
  // measurements, and the committing volume files (setup, grow, shrink, teardown)
  const S3A_VOL_4271: Record<string, string> = {
    'presit-fp-cols.sql': 'fragment',
    'presit-fp-pre.sql': 'fragment',
    'presit-read.sql': 'rolled_back',
    'vol-census.sql': 'rolled_back',
    'vol-dry-grow-f-t1.sql': 'rolled_back',
    'vol-dry-grow-f-t2.sql': 'rolled_back',
    'vol-dry-grow-f-t3.sql': 'rolled_back',
    'vol-dry-grow-g.sql': 'rolled_back',
    'vol-dry-setup.sql': 'rolled_back',
    'vol-dry-shrink-f-th.sql': 'rolled_back',
    'vol-dry-shrink-f-tq.sql': 'rolled_back',
    'vol-dry-teardown.sql': 'rolled_back',
    'vol-grow-f-t1.sql': 'commits',
    'vol-grow-f-t2.sql': 'commits',
    'vol-grow-f-t3.sql': 'commits',
    'vol-grow-g.sql': 'commits',
    'vol-m-off-f.sql': 'rolled_back',
    'vol-m-off-g.sql': 'rolled_back',
    'vol-m-purge-g.sql': 'rolled_back',
    'vol-m-purge.sql': 'rolled_back',
    'vol-m-scan.sql': 'rolled_back',
    'vol-setup.sql': 'commits',
    'vol-shrink-f-th.sql': 'commits',
    'vol-shrink-f-tq.sql': 'commits',
    'vol-state.sql': 'rolled_back',
    'vol-teardown.sql': 'commits',
  };
  it('backlog-4271-s3a-vol: every .sql file is declared and has its class\'s shape', () => {
    const files = readdirSync(join(T, 'backlog-4271-s3a-vol')).filter((f) => f.endsWith('.sql')).sort();
    expect(files).toEqual(Object.keys(S3A_VOL_4271).sort());
    for (const [f, kind] of Object.entries(S3A_VOL_4271)) expect(`${f} ${problems(kind, read(`backlog-4271-s3a-vol/${f}`)).join('; ')}`).toBe(`${f} `);
    expect(Object.values(S3A_VOL_4271).filter((k) => k === 'rolled_back').length).toBe(16);
    expect(Object.values(S3A_VOL_4271).filter((k) => k === 'commits').length).toBe(8);
  });

  const SITES: Record<string, Sites> = JSON.parse(read('backlog-4263-sync2-t/call_sites.json'));
  const SENT: Record<string, number> = { 'backlog-4263-sync2-s1/concurrency': 14, 'backlog-4263-sync2-erase/concurrency': 12, 'backlog-4263-sync2-n/two-session': 11 };
  for (const [folder, n] of Object.entries(SENT)) {
    it(`${folder}: every $K call in run.sh, read from the script, sends a file built guard first`, () => {
      const [names, bad] = transportSites(read(`${folder}/run.sh`), SITES[folder]);
      expect(bad).toEqual([]);
      expect(names.length).toBe(n);
    });
  }

  it('backlog-4263-sync2-n/two-session: the README classes, compose.py and call_sites.json name the same composed texts', () => {
    const table = readmeClasses('backlog-4263-sync2-n/two-session/README.md');
    const src = read('backlog-4263-sync2-n/two-session/compose.py');
    const block = src.slice(src.indexOf("    files = {'precheck.sql'"), src.indexOf('    os.makedirs(outdir'));
    const composed = [...block.matchAll(/'([\w.-]+\.(?:sql|tpl))':/g)].map((m) => m[1]).sort();
    expect(Object.keys(table).sort()).toEqual(composed);
    expect([...SITES['backlog-4263-sync2-n/two-session'].compose_outputs].sort()).toEqual(composed.filter((f) => f.endsWith('.sql')));
    expect(composed.length).toBe(11);
  });

  it('the result-detail rule: R3/R4 are on for the fourteen harness folders listed (backlog-4271-m1 with its recorded exemption, BACKLOG-4272 K6c), R1/R2 for backlog-4265', () => {
    const rd = read('backlog-4263-sync2-t/result_detail.py');
    const shared = /^SHARED = \(([^)]*)\)/m.exec(rd);
    expect(shared).not.toBeNull();
    const names = [...(shared as RegExpExecArray)[1].matchAll(/'([\w-]+)'/g)].map((m) => m[1]).sort();
    expect(names).toEqual(['backlog-4263-sync2-erase', 'backlog-4263-sync2-n', 'backlog-4263-sync2-s1', 'backlog-4263-sync2-s2',
      'backlog-4263-sync2-t', 'backlog-4263-sync2-w', 'backlog-4265', 'backlog-4266', 'backlog-4268', 'backlog-4271-m1', 'backlog-4271-m2', 'backlog-4271-s3a', 'backlog-4271-s3a-vol', 'backlog-4271-w',
      'backlog-4273-req']);
    expect(rd).toContain("    'backlog-4265': True,");
    expect(rd).toContain('    if name in SHARED:\n        out += folder_shared(here)');
  });

  it('the result-detail rule keeps every database-wide function of each folder in its list', () => {
    const rd = read('backlog-4263-sync2-t/result_detail.py');
    const block = rd.slice(rd.indexOf('DBWIDE = {'), rd.indexOf('}', rd.indexOf('DBWIDE = {')) + 1);
    const lists = Object.fromEntries([...block.matchAll(/'([\w-]+)':\s*\[([^\]]*)\]/g)].map((m) => [m[1], [...m[2].matchAll(/'([\w.]+)'/g)].map((x) => x[1]).sort()]));
    expect(lists).toEqual({
      'backlog-4263-sync2-erase': ['cloud_blob_erase_claim', 'cloud_blob_erase_finish', 'cloud_blob_erase_note', 'cloud_blob_erase_scrub',
        'cloud_blob_erase_secret', 'pg_temp.claim', 'pg_temp.finish', 'pg_temp.scrub'],
      'backlog-4263-sync2-s1': ['cloud_computer_move_notice_claim'],
      'backlog-4266': ['ai_app_notice_claim'],
      'backlog-4265': ['cloud_blob_erase_claim', 'cloud_blob_erase_scrub'],
      'backlog-4263-sync2-t': [], 'backlog-4263-sync2-s2': [], 'backlog-4263-sync2-n': [], 'backlog-4263-sync2-w': [],
      'backlog-4271-m1': ['cloud_blob_erase_claim', 'cloud_blob_erase_finish', 'cloud_blob_erase_scrub'],
      'backlog-4271-m2': ['ai_app_notice_claim'], 'backlog-4271-w': ['ai_app_notice_claim'], 'backlog-4273-req': [],
      'backlog-4271-s3a': ['cloud_account_notice_claim', 'cloud_off_purge', 'cloud_scope_erase_owners', 'pg_temp.own', 'pg_temp.purge'],
      'backlog-4271-s3a-vol': ['cloud_off_purge'],
      'backlog-4268': ['ai_app_notice_claim', 'cloud_account_notice_claim', 'cloud_computer_move_notice_claim', 'pg_temp.glist', 'pg_temp.nclaim',
        'security_notice_gave_up_list'],
    });
  });

  it('the result-detail recorded exemption (BACKLOG-4272 K6c) is the exact seven entries, applies to backlog-4271-m1 only, and is applied through check()', () => {
    const rd = read('backlog-4263-sync2-t/result_detail.py');
    const start = rd.indexOf('EXEMPT = (');
    const block = rd.slice(start, rd.indexOf('\n)\n', start));
    const entry = /\(\s*'([^']*)',\s*'([^']*)',\s*'([0-9a-f]{32})',\s*(\d+),\s*'([^']*)',\s*'([^']*)',\s*'([^']*)'\s*\)/g;
    const got = [...block.matchAll(entry)].map((m) => [m[1], m[2], m[3], Number(m[4]), m[5], m[6], m[7]]);
    const rule = 'R4 database-wide answer passed to set_config';
    const c3 = 'backlog-4271-m1/model.py:221,243 (dry-run D1-4), :351-371 (composed run), :410 (window D2); hosted test database window, recorded on the tracker';
    const f = 'backlog-4271-m1';
    expect(got).toEqual([
      [f, 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 547, rule, 'latent-fallback', c3],
      [f, 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 582, rule, 'real-pattern-guarded', c3],
      [f, 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 586, rule, 'rule-conservative', c3],
      [f, 'harness-m1-controls-3.sql', '6028f974928eaaa0f15f9b9b64a5de35', 615, rule, 'rule-conservative', c3],
      [f, 'harness-m1-mutants-2.sql', 'c57c665f484afdc469d717635812b699', 567, rule, 'rule-conservative', 'backlog-4271-m1/model.py:224,246 (dry-run D1-10)'],
      [f, 'harness-m1-mutants-2.sql', 'c57c665f484afdc469d717635812b699', 571, rule, 'rule-conservative', 'backlog-4271-m1/model.py:224,246 (dry-run D1-10)'],
      [f, 'harness-m1-mutants-3.sql', '0353485c256d4252b67f4588f321b26e', 633, rule, 'rule-conservative', 'backlog-4271-m1/model.py:225,247 (dry-run D1-11)'],
    ]);
    // every parenthesised group in the block is an entry the pattern read (none skipped by a typo)
    expect((block.match(/^    \('/gm) ?? []).length).toBe(7);
    expect(rd).toContain("EXEMPT_FOLDER = 'backlog-4271-m1'");
    expect(rd).toContain("    if name == EXEMPT_FOLDER:\n        out, problems = apply_exempt(here, out)");
    expect(rd).toContain('if md5[file] != want:');
    expect(rd).toContain('if folder != EXEMPT_FOLDER:');
    expect(rd).toContain("print('result-detail: %d exemption(s) applied in %s (recorded exemption, BACKLOG-4272 K6c): %s'");
    expect(rd).toContain('hit = [i for i, f in enumerate(found) if i not in used and f[0] == file and f[1] == line and f[2].startswith(rule)]');
  });

  it('T-S: after 20261123180000 the applied check raises one declared refusal, read from the ledger and the body md5s', () => {
    for (const f of ['harness-t.sql', 'harness-t-fixtures.sql', 'harness-t-structure.sql', 'harness-t-controls.sql', 'harness-t-mutants.sql']) {
      const h = read(`backlog-4263-sync2-t/${f}`);
      expect(h).toContain("    IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261123180000') AND ");
      expect(h).toContain("      RAISE EXCEPTION 'H4263T_LATER %', jsonb_build_object('later_version', '20261123180000');");
    }
    const g = read('backlog-4263-sync2-t/gen.py');
    expect(g).toContain("    return [f'not applicable after {W_VERSION} (declared)'], True");
    expect(g).toContain("    if got != {'later_version': W_VERSION} or not msg[m.end() + end:].startswith('\\nCONTEXT:'):");
  });

  it('after 20261203100000: every stage guard of s2, w and t refuses once, and nothing else in it changed', () => {
    const hunk = (m: string): string =>
      "  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261203100000') THEN\n" +
      `    RAISE EXCEPTION '${m} %', jsonb_build_object('later_version', '20261203100000');\n  END IF;\n`;
    const files: Array<[string, string]> = [
      ['backlog-4263-sync2-s2/harness-s2.sql', 'H4263S2_LATER'],
      ...['harness-t.sql', 'harness-t-fixtures.sql', 'harness-t-structure.sql', 'harness-t-controls.sql', 'harness-t-mutants.sql'].map(
        (f) => [`backlog-4263-sync2-t/${f}`, 'H4263T_LATER'] as [string, string]),
      ...['fixtures', 'structure', 'controls', 'mutants-1', 'mutants-2', 'mutants-3', 'mutants-4', 'cap', 'bound-probe'].map(
        (f) => [`backlog-4263-sync2-w/harness-w-${f}.sql`, 'H4263W_LATER'] as [string, string]),
    ];
    for (const [f, m] of files) {
      const h = read(f);
      expect(`${f} ${h.split(hunk(m)).length - 1}`).toBe(`${f} 1`);
      // the refusal is the last statement of the guard block, the guard is the first block
      expect(h.indexOf(hunk(m))).toBeLessThan(h.indexOf('$guard4263') + 2000);
    }
    expect(read('backlog-4263-sync2-erase/harness.py')).toContain('  END IF;\n""" + M1_HUNK + """END\n$guard4263e$;"""');
  });

  it('S1: the rollback step declares one outcome after 20261123130000, read from the ledger and the body md5', () => {
    const h = read('backlog-4263-sync2-s1/harness-s1.sql');
    expect(h).toContain("later := EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261123130000')");
    expect(h).toContain("PERFORM pg_temp.rec('rollback', to_jsonb('ERROR ' || SQLSTATE));");
    expect(h).toContain("PERFORM pg_temp.rec('rollback_declared_refusal', to_jsonb(SQLSTATE = 'P0001'\n      AND SQLERRM LIKE 'ROLLBACK 20261123100000: public.cloud_upsert_messages(uuid,uuid,uuid,jsonb) is not at the body 20261123100000 wrote (md5 %)'));");
    const g = read('backlog-4263-sync2-s1/gen.py');
    expect(g).toContain("    if later and rb == 'ERROR P0001' and declared:\n        out.append('rollback: not applicable after 20261123130000 (declared)')");
  });

  it('apply-20261123120000.sql is the migration text unchanged, then its ledger row', () => {
    const w = read('backlog-4263-sync2-erase/apply-20261123120000.sql');
    const m = readFileSync(join(T, '../migrations/20261123120000_backlog_4263_cloud_blob_erase_schedule.sql'), 'utf8').replace(/\r\n?/g, '\n');
    expect(w.endsWith(`\n${m}\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('20261123120000', 'backlog_4263_cloud_blob_erase_schedule', ARRAY[]::text[]);\n`)).toBe(true);
  });

  it('the shared cases (call_shape_cases.json) get the same verdict here as in call_shape.py selftest', () => {
    const cases: { name: string; kind: string; text: string; ok: boolean; rules?: Sites }[] = JSON.parse(read('backlog-4263-sync2-t/call_shape_cases.json'));
    expect(cases.length).toBeGreaterThan(50);
    for (const c of cases) {
      const n = c.kind === 'sites' ? transportSites(c.text, c.rules as Sites)[1].length : problems(c.kind, c.text).length;
      expect(`${c.name}: ${n === 0}`).toBe(`${c.name}: ${c.ok}`);
    }
  });

  it('the rule sees the shapes that would commit', () => {
    const ok = "SELECT 1;\nDO $e$ BEGIN RAISE EXCEPTION 'X_RESULT %', 1; END $e$;\n";
    expect(problems('rolled_back', ok)).toEqual([]);
    expect(problems('rolled_back', ok.replace('RAISE EXCEPTION', 'RAISE NOTICE'))).not.toEqual([]);
    expect(problems('rolled_back', ok + 'SELECT 2;\n')).not.toEqual([]);
    expect(problems('rolled_back', 'COMMIT;\n' + ok)).not.toEqual([]);
    expect(problems('commits', ok)).not.toEqual([]);
    expect(problems('rolled_back', "DO $e$ BEGIN IF true THEN RAISE EXCEPTION 'X_RESULT %', 1; END IF; END $e$;")).not.toEqual([]);
  });
});
