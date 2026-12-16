/**
 * BACKLOG-4284 PR-1 — the organization pick, database side of the parity corpus.
 *
 * supabase/tests/backlog-4284/org-pick-corpus.json is run on both sides. The desktop side runs in the root jest
 * (electron/services/__tests__/orgPickParity-4284.test.ts drives the real getActiveOrganizationMembershipOutcome; this
 * portal jest config cannot load electron/). The database side is public._mcp_pick_org_from on every case, run in a
 * rolled-back hosted-test call (supabase/tests/backlog-4284/harness-4284-controls.sql); its answer is saved in
 * answers/org-pick-sql.json together with md5(prosrc) of the function as the database ran it and the md5 of the
 * migration text the call applied. This test holds:
 *   - the saved answer covers every corpus case and equals `expected` on each;
 *   - it was taken from the function body now in the migration, and from the committed migration text (a changed
 *     body or file needs a new run).
 * CI has no database: a stale or missing run is what this catches, not a wrong pick in a live database.
 */

import { createHash } from 'crypto';
import { readFileSync } from 'fs';
import { join } from 'path';

const REPO = join(__dirname, '../../..');
const read = (p: string): string => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const CORPUS = JSON.parse(read('supabase/tests/backlog-4284/org-pick-corpus.json')) as {
  cases: { name: string; expected: string | null }[];
};
const ANSWER = JSON.parse(read('supabase/tests/backlog-4284/answers/org-pick-sql.json')) as {
  pick_from_md5: string;
  migration_md5: string;
  cases: Record<string, string | null>;
};
const MIG = read('supabase/migrations/20261217100000_backlog_4284_templates_read_side.sql');

describe('BACKLOG-4284: the database organization pick against the parity corpus', () => {
  it('the saved run is of the function body now in the migration', () => {
    const body = /FUNCTION public\._mcp_pick_org_from\([\s\S]*?\$fn\$([\s\S]*?)\$fn\$/.exec(MIG)![1];
    expect(ANSWER.pick_from_md5).toBe(createHash('md5').update(body, 'utf8').digest('hex'));
  });

  it('the saved run applied the committed migration text (md5 of the file, as the harness recorded it)', () => {
    expect(ANSWER.migration_md5).toBe(createHash('md5').update(MIG, 'utf8').digest('hex'));
  });

  it('the saved run covers exactly the corpus cases', () => {
    expect(Object.keys(ANSWER.cases).sort()).toEqual(CORPUS.cases.map((c) => c.name).sort());
  });

  it.each(CORPUS.cases.map((c) => [c.name, c.expected] as const))('%s', (name, expected) => {
    expect(ANSWER.cases[name] ?? null).toBe(expected);
  });
});
