/**
 * BACKLOG-4272 — the rehearsal calls' commit seal and the scheduled-job judgement. CI has no database: file text only.
 *
 * 1. The baseline prediction judges the scheduled-job set: exactly production's six jobs with their schedules, all
 *    active. The six pairs are typed here from the coordinator's production read, independently of gen.py, so a
 *    changed schedule in the generator turns this red even though the generator's own outputs stay self-consistent.
 * 2. Every generated rolled-back call starts with the seal, exactly once, before any other statement; the seal probe
 *    ends with the identical text and holds no result RAISE; no call text holds SET CONSTRAINTS.
 */

import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const DIR = 'supabase/tests/backlog-4272-rehearsal';
const read = (p: string): string => readFileSync(join(REPO, DIR, p), 'utf8').replace(/\r\n?/g, '\n');

// production's six scheduled jobs (coordinator's read, pm_comments b72b1b05, E5)
const SIX: Array<[string, string]> = [
  ['billing-drain-live', '* * * * *'],
  ['cleanup-expired-token-claims', '*/5 * * * *'],
  ['purge-audit-log-pii', '23 * * * *'],
  ['purge-expired-support-attachments', '17 * * * *'],
  ['purge-learn-pilot-reports', '17 4 * * *'],
  ['submission-sweep', '41 * * * *'],
];

const CALLS = [
  'c0-structure.sql',
  'c1-block-b.sql',
  'c2-block-c.sql',
  'c3-block-d.sql',
  'c4-block-e.sql',
  'c4a-block-e1.sql',
  'c4b-block-e2.sql',
];

/** the call text without its leading comment lines */
const body = (t: string): string => t.replace(/^(--[^\n]*\n)+/, '');
const sealOf = (t: string): string => {
  const b = body(t);
  const end = b.indexOf('\n$r4272_seal$;\n');
  return end < 0 ? '' : b.slice(0, end + '\n$r4272_seal$;\n'.length);
};
const sealIn = (t: string): string => {
  const start = t.indexOf('DO $r4272_seal$\n');
  const end = t.indexOf('\n$r4272_seal$;\n');
  return start < 0 || end < 0 ? '' : t.slice(start, end + '\n$r4272_seal$;\n'.length);
};

describe('BACKLOG-4272 rehearsal: scheduled-job set', () => {
  const preds = read('PREDICTIONS.txt');
  const baseLines = preds.split('\n').filter((l) => /^ {3}base {9}baseline read/.test(l));

  it('has one base prediction per call', () => {
    expect(baseLines).toHaveLength(CALLS.length);
  });

  it('every base prediction judges exactly the six production jobs, all active', () => {
    const want = SIX.map(([n, s]) => `${n} | ${s} | active`).sort();
    for (const l of baseLines) {
      const m = l.match(/named_set=(\{.*\})$/);
      expect(m).not.toBeNull();
      const got = JSON.parse((m as RegExpMatchArray)[1]).cron as string[];
      expect([...got].sort()).toEqual(want);
    }
  });

  it('the jobs base fix 3 schedules are the same six pairs (MANIFEST)', () => {
    const rows = read('MANIFEST.txt')
      .split('\n')
      .filter((l) => l.startsWith('BF3 cron | '))
      .map((l) => l.split(' | ').slice(1, 3) as [string, string]);
    expect(rows.sort()).toEqual([...SIX].sort());
  });
});

describe('BACKLOG-4272 rehearsal: commit seal', () => {
  const seal0 = sealOf(read('c0-structure.sql'));

  it('the seal is a deferred constraint trigger armed by one insert', () => {
    expect(seal0.startsWith('DO $r4272_seal$\n')).toBe(true);
    expect(seal0).toContain('DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION pg_temp.r4272_seal_fn()');
    expect(seal0).toContain("RAISE EXCEPTION 'R4272_SEAL: this call never commits';");
    expect(seal0.match(/INSERT INTO pg_temp\.r4272_seal_t/g)).toHaveLength(1);
    expect(seal0.match(/EXCEPTION WHEN/g)).toHaveLength(1);
    expect(seal0).toContain("RAISE EXCEPTION 'R4272_REFUSED seal: %', SQLERRM;");
    expect(seal0).not.toContain('R4272_RESULT');
  });

  it.each(CALLS)('%s starts with the identical seal, once, and holds no SET CONSTRAINTS', (f) => {
    const t = read(f);
    expect(sealOf(t)).toBe(seal0);
    expect(t.split('DO $r4272_seal$\n')).toHaveLength(2);
    expect(t).not.toMatch(/SET\s+CONSTRAINTS/i);
    expect(t).toContain("'seal', 'armed'");
  });

  it('the seal probe ends with the identical seal and holds no result RAISE', () => {
    const t = read('seal-probe.sql');
    expect(sealIn(t)).toBe(seal0);
    expect(t.endsWith(seal0)).toBe(true);
    expect(t).not.toContain('R4272_RESULT');
    expect(t).not.toMatch(/SET\s+CONSTRAINTS/i);
  });
});
