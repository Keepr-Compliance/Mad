/**
 * BACKLOG-4288 — text checks on the migration that sets automatic-vacuum
 * storage parameters on public.cloud_messages and public.cloud_message_links,
 * and on its rollback file.
 *
 * Checks, over the SQL text with comments stripped:
 *   - lock_timeout is set before the first ALTER;
 *   - exactly two ALTER TABLE statements, on exactly the two tables, each
 *     setting exactly the expected keys to exactly the expected values;
 *   - the post-check DO block raises and its expected list equals the values
 *     set by the ALTERs;
 *   - no ALTER ROLE, no function DDL, no GRANT/REVOKE, no row DML;
 *   - the rollback RESETs exactly the same keys on exactly the same tables.
 *
 * Reads repo text only. The settings' effect was measured on the hosted test
 * project (see BACKLOG-4288).
 */

import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const MIGRATION = 'supabase/migrations/20261216100000_backlog_4288_message_tables_autovacuum.sql';
const ROLLBACK = 'supabase/tests/backlog-4288/rollback-20261216100000.sql';

const TABLES = ['public.cloud_message_links', 'public.cloud_messages'];
const EXPECTED: Record<string, string> = {
  autovacuum_vacuum_insert_scale_factor: '0.02',
  autovacuum_vacuum_scale_factor: '0.02',
};

function read(rel: string): string {
  return readFileSync(join(REPO, rel), 'utf8').replace(/\r\n?/g, '\n');
}

/** Remove block comments, then `--` comments outside single quotes. */
function stripSqlComments(sql: string): string {
  return sql
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .split('\n')
    .map((line) => {
      let inQuote = false;
      for (let i = 0; i < line.length; i++) {
        const c = line[i];
        if (c === "'") inQuote = !inQuote;
        else if (!inQuote && c === '-' && line[i + 1] === '-') return line.slice(0, i);
      }
      return line;
    })
    .join('\n');
}

/** Split on `;` outside dollar-quoted bodies; collapse whitespace. */
function statements(sql: string): string[] {
  const out: string[] = [];
  let cur = '';
  let tag: string | null = null;
  for (let i = 0; i < sql.length; i++) {
    if (sql[i] === '$') {
      const m = /^\$[A-Za-z0-9_]*\$/.exec(sql.slice(i));
      if (m) {
        if (tag === null) tag = m[0];
        else if (tag === m[0]) tag = null;
        cur += m[0];
        i += m[0].length - 1;
        continue;
      }
    }
    if (sql[i] === ';' && tag === null) {
      out.push(cur);
      cur = '';
    } else cur += sql[i];
  }
  out.push(cur);
  return out.map((s) => s.replace(/\s+/g, ' ').trim()).filter((s) => s.length > 0);
}

const ALTER_SET_RE = /^ALTER TABLE (\S+) SET \((.*)\)$/i;
const ALTER_RESET_RE = /^ALTER TABLE (\S+) RESET \((.*)\)$/i;

function parseSet(body: string): Record<string, string> {
  const kv: Record<string, string> = {};
  for (const part of body.split(',')) {
    const [k, v] = part.split('=').map((x) => x.trim());
    kv[k] = v;
  }
  return kv;
}

const MIG_TEXT = stripSqlComments(read(MIGRATION));
const MIG = statements(MIG_TEXT);
const RB = statements(stripSqlComments(read(ROLLBACK)));

describe('BACKLOG-4288 migration 20261216100000', () => {
  const alters = MIG.filter((s) => /^ALTER\b/i.test(s));

  it('sets lock_timeout before the first ALTER', () => {
    const lockIdx = MIG.findIndex((s) => /^SET LOCAL lock_timeout = '3s'$/i.test(s));
    const firstAlter = MIG.findIndex((s) => /^ALTER\b/i.test(s));
    expect(lockIdx).toBeGreaterThanOrEqual(0);
    expect(firstAlter).toBeGreaterThan(lockIdx);
  });

  it('has exactly one ALTER TABLE ... SET per table, on exactly the two message tables', () => {
    expect(alters).toHaveLength(2);
    const tables = alters.map((s) => (ALTER_SET_RE.exec(s) ?? [])[1]).sort();
    expect(tables).toEqual(TABLES);
  });

  it('each ALTER sets exactly the expected keys to the expected values', () => {
    for (const s of alters) {
      const m = ALTER_SET_RE.exec(s);
      expect(m).not.toBeNull();
      expect(parseSet(m![2])).toEqual(EXPECTED);
    }
  });

  it('has a post-check that raises and expects exactly the values set', () => {
    const post = MIG.filter((s) => /^DO \$post4288\$/.test(s));
    expect(post).toHaveLength(1);
    expect(post[0]).toMatch(/IF bad IS NOT NULL THEN RAISE EXCEPTION/);
    expect(post[0]).toMatch(/c\.reloptions @> expected AND c\.reloptions <@ expected/);
    const arr = /expected text\[\] := ARRAY\[([^\]]*)\]/.exec(post[0]);
    expect(arr).not.toBeNull();
    const listed = arr![1].split(',').map((x) => x.trim().replace(/^'|'$/g, '')).sort();
    const fromAlter = Object.entries(EXPECTED).map(([k, v]) => `${k}=${v}`).sort();
    expect(listed).toEqual(fromAlter);
    for (const t of TABLES) expect(post[0]).toContain(`'${t}'::regclass`);
  });

  it('contains nothing else: no ALTER ROLE, function DDL, grants, or row DML', () => {
    expect(MIG_TEXT).not.toMatch(/\bALTER\s+ROLE\b/i);
    expect(MIG_TEXT).not.toMatch(/\b(CREATE|ALTER|DROP)\s+(OR\s+REPLACE\s+)?(FUNCTION|PROCEDURE|TRIGGER)\b/i);
    expect(MIG_TEXT).not.toMatch(/\b(GRANT|REVOKE)\b/i);
    expect(MIG_TEXT).not.toMatch(/\b(INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|TRUNCATE)\b/i);
    const kinds = MIG.map((s) => s.split(' ').slice(0, 2).join(' ').toUpperCase());
    expect(kinds.sort()).toEqual(['ALTER TABLE', 'ALTER TABLE', 'DO $POST4288$', 'SET LOCAL']);
  });
});

describe('BACKLOG-4288 rollback-20261216100000', () => {
  it('RESETs exactly the keys the migration sets, on exactly the same tables', () => {
    const resets = RB.filter((s) => /^ALTER\b/i.test(s));
    expect(resets).toHaveLength(2);
    const seen: Record<string, string[]> = {};
    for (const s of resets) {
      const m = ALTER_RESET_RE.exec(s);
      expect(m).not.toBeNull();
      seen[m![1]] = m![2].split(',').map((x) => x.trim()).sort();
    }
    expect(Object.keys(seen).sort()).toEqual(TABLES);
    for (const t of TABLES) expect(seen[t]).toEqual(Object.keys(EXPECTED).sort());
  });

  it('sets lock_timeout first and has a raising post-check', () => {
    expect(RB[0]).toBe("SET LOCAL lock_timeout = '3s'");
    const post = RB.filter((s) => /^DO \$post4288rb\$/.test(s));
    expect(post).toHaveLength(1);
    // the reloptions check and the ledger check each raise
    expect(post[0]).toMatch(/IF bad IS NOT NULL THEN RAISE EXCEPTION/);
    expect(post[0]).toMatch(/schema_migrations WHERE version = '20261216100000'\) THEN RAISE EXCEPTION/);
    for (const k of Object.keys(EXPECTED)) expect(post[0]).toContain(`'${k}'`);
  });
});
