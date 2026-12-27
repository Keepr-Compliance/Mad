/**
 * BACKLOG-4321 - migration 20270116100000 (public.website_downloads), read as text.
 *
 * Holds the exact statements of the file with comments removed and whitespace collapsed: the columns, the three checks,
 * the index, row level security, every grant and revoke, and the one policy. CI has no database, so this shows what the
 * file says, not how a database behaves.
 */

import { readFileSync, readdirSync } from 'fs';
import { join } from 'path';

const MIGRATIONS = join(__dirname, '../../../supabase/migrations');
const FILE = '20270116100000_backlog_4321_website_downloads.sql';
const T = 'public.website_downloads';

/** The file's statements in order: comments removed, whitespace collapsed. No literal in the file holds `--` or `;`. */
const STATEMENTS = readFileSync(join(MIGRATIONS, FILE), 'utf8')
  .replace(/\/\*[\s\S]*?\*\//g, ' ')
  .replace(/--.*$/gm, '')
  .replace(/\s+/g, ' ')
  .split(';')
  .map((s) => s.trim())
  .filter((s) => s !== '');
const SQL = STATEMENTS.join(';\n');
const starting = (re: RegExp): string[] => STATEMENTS.filter((s) => re.test(s));

const CREATE_TABLE = `CREATE TABLE ${T} ( `;
/** The items between the outer parentheses of CREATE TABLE, split at top-level commas. */
function tableItems(): string[] {
  const all = starting(/^CREATE TABLE\b/i);
  expect(all).toHaveLength(1);
  expect(all[0].startsWith(CREATE_TABLE)).toBe(true);
  expect(all[0].endsWith(' )')).toBe(true);
  const items: string[] = [''];
  let depth = 0;
  for (const c of all[0].slice(CREATE_TABLE.length, -2)) {
    if (c === '(') depth += 1;
    if (c === ')') depth -= 1;
    if (c === ',' && depth === 0) items.push('');
    else items[items.length - 1] += c;
  }
  return items.map((i) => i.trim());
}
const isConstraint = (i: string): boolean => i.startsWith('CONSTRAINT ');
const constraint = (name: string): string[] => tableItems().filter((i) => i.startsWith(`CONSTRAINT ${name} `));

describe('BACKLOG-4321: migration 20270116100000', () => {
  it('is the only file with its version', () => {
    expect(readdirSync(MIGRATIONS).filter((f) => f.startsWith(FILE.slice(0, 14)))).toEqual([FILE]);
  });

  it('sets lock_timeout as its first statement, once', () => {
    expect(STATEMENTS[0]).toBe("SET LOCAL lock_timeout = '3s'");
    expect(SQL.match(/lock_timeout/gi)).toHaveLength(1);
  });

  it('creates the table with exactly these columns', () => {
    expect(tableItems().filter((i) => !isConstraint(i))).toEqual([
      'id uuid PRIMARY KEY DEFAULT gen_random_uuid()',
      'email text NOT NULL',
      'platform text NOT NULL',
      'source text NOT NULL',
      'created_at timestamptz NOT NULL DEFAULT now()',
    ]);
  });

  it('has three constraints', () => {
    expect(tableItems().filter(isConstraint)).toHaveLength(3);
  });

  it('checks the length and shape of email', () => {
    expect(constraint('website_downloads_email_check')).toEqual([
      "CONSTRAINT website_downloads_email_check CHECK (char_length(email) BETWEEN 3 AND 320 AND position('@' in email) > 1)",
    ]);
  });

  it('allows exactly mac-arm, mac-intel and windows as platform', () => {
    expect(constraint('website_downloads_platform_check')).toEqual([
      "CONSTRAINT website_downloads_platform_check CHECK (platform IN ('mac-arm', 'mac-intel', 'windows'))",
    ]);
  });

  it('allows exactly download_page, home and portal as source', () => {
    expect(constraint('website_downloads_source_check')).toEqual([
      "CONSTRAINT website_downloads_source_check CHECK (source IN ('download_page', 'home', 'portal'))",
    ]);
  });

  it('creates one index, newest first', () => {
    expect(starting(/^CREATE (UNIQUE )?INDEX\b/i)).toEqual([
      `CREATE INDEX website_downloads_created_idx ON ${T} (created_at DESC, id DESC)`,
    ]);
  });

  it('enables row level security', () => {
    expect(starting(/^ALTER\b/i)).toEqual([`ALTER TABLE ${T} ENABLE ROW LEVEL SECURITY`]);
  });

  it('revokes everything from PUBLIC, anon, authenticated and service_role', () => {
    expect(starting(/^REVOKE ALL\b/i)).toEqual([
      `REVOKE ALL ON TABLE ${T} FROM PUBLIC, anon, authenticated, service_role`,
    ]);
  });

  it('revokes TRUNCATE from anon and authenticated', () => {
    expect(starting(/^REVOKE TRUNCATE\b/i)).toEqual([`REVOKE TRUNCATE ON TABLE ${T} FROM anon, authenticated`]);
  });

  it('grants exactly three things and nothing else', () => {
    expect(starting(/^GRANT\b/i)).toEqual([
      `GRANT INSERT ON TABLE ${T} TO service_role`,
      `GRANT SELECT (id, created_at) ON TABLE ${T} TO service_role`,
      `GRANT SELECT ON TABLE ${T} TO authenticated`,
    ]);
    expect(SQL.match(/\bGRANT\b/gi)).toHaveLength(3);
  });

  it('has exactly one policy: SELECT for authenticated with users.view', () => {
    expect(starting(/\bPOLICY\b/i)).toEqual([
      `CREATE POLICY website_downloads_staff_select ON ${T} FOR SELECT TO authenticated ` +
        "USING ((SELECT public.has_any_permission((SELECT auth.uid()), ARRAY['users.view'])))",
    ]);
  });

  it('creates no function, trigger or job and writes no row', () => {
    expect(SQL).not.toMatch(/\bCREATE (OR REPLACE )?(CONSTRAINT )?(FUNCTION|PROCEDURE|TRIGGER)\b/i);
    expect(SQL).not.toMatch(/\bcron\./i);
    expect(SQL).not.toMatch(/\bINSERT INTO\b/i);
  });

  it('holds these ten statements in this order and no other', () => {
    expect(STATEMENTS.map((s) => s.split(' ').slice(0, 2).join(' '))).toEqual([
      'SET LOCAL',
      'CREATE TABLE',
      'CREATE INDEX',
      'ALTER TABLE',
      'REVOKE ALL',
      'REVOKE TRUNCATE',
      'GRANT INSERT',
      'GRANT SELECT',
      'GRANT SELECT',
      'CREATE POLICY',
    ]);
  });
});
