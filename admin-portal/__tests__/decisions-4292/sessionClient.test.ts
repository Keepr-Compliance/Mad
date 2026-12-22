/**
 * BACKLOG-4292: the decisions code never reaches for a server or service-role
 * client. pm_answer_decision is not granted to service_role and refuses anything
 * but a signed-in portal session, so a server-side call would always fail; reads
 * and comments through it would be recorded as an agent. Runtime half: detail.test.tsx
 * mocks '@/lib/supabase/server' to throw and counts zero uses while answering.
 * Limit: this proves which client the code uses, not that PostgREST arrives as
 * authenticator; only a real answer in the preview proves that.
 */
import { readFileSync, readdirSync, statSync } from 'fs';
import path from 'path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(__dirname, '../..');

function filesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = path.join(dir, name);
    return statSync(p).isDirectory() ? filesUnder(p) : [p];
  });
}

function decisionsSectionOfQueries(): string {
  const s = readFileSync(path.join(root, 'lib/pm-queries.ts'), 'utf8');
  const start = s.indexOf('Decisions (BACKLOG-4292)');
  const end = s.indexOf('Runtime validation helpers');
  expect(start).toBeGreaterThan(0);
  expect(end).toBeGreaterThan(start);
  return s.slice(start, end);
}

describe('decisions use the signed-in browser client only (BACKLOG-4292)', () => {
  const files = [
    ...filesUnder(path.join(root, 'app/dashboard/pm/decisions')),
    path.join(root, 'app/dashboard/pm/components/DecisionsPanel.tsx'),
    path.join(root, 'lib/pm-decision-display.ts'),
    path.join(root, 'lib/pm-decisions/use-decisions-waiting-count.ts'),
    path.join(root, 'lib/pm-decisions/use-viewer-is-decision-owner.ts'),
    path.join(root, 'lib/pm-decision-wording.ts'),
    path.join(root, 'components/layout/Sidebar.tsx'),
  ];

  it('scans a non-empty set of files', () => {
    expect(files.length).toBeGreaterThanOrEqual(9);
  });

  it.each(files.map((f) => [path.relative(root, f)]))('%s imports no server client', (rel) => {
    const src = readFileSync(path.join(root, rel), 'utf8');
    expect(src).not.toMatch(/supabase\/server|createServiceClient|SUPABASE_SERVICE_ROLE_KEY/);
  });

  it('lib/pm-queries.ts: every decisions wrapper uses createClient() from the browser module', () => {
    const queries = readFileSync(path.join(root, 'lib/pm-queries.ts'), 'utf8');
    expect(queries).toMatch(/^import \{ createClient \} from '@\/lib\/supabase\/client';$/m);
    const section = decisionsSectionOfQueries();
    expect(section).not.toMatch(/supabase\/server|createServiceClient/);
    const rpcs = section.match(/supabase\.rpc\('pm_[a-z_]+'/g) ?? [];
    expect(rpcs).toEqual([
      "supabase.rpc('pm_get_decision_detail'",
      "supabase.rpc('pm_list_item_decisions'",
      "supabase.rpc('pm_answer_decision'",
      "supabase.rpc('pm_add_decision_comment'",
      "supabase.rpc('pm_list_decisions'",
      "supabase.rpc('pm_decisions_waiting_count'",
      "supabase.rpc('pm_decision_viewer_is_owner'",
    ]);
    expect((section.match(/const supabase = createClient\(\);/g) ?? []).length).toBe(rpcs.length);
  });
});
