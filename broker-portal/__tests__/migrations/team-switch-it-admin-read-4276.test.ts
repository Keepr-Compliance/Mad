/**
 * BACKLOG-4276 q27 (T6): migration 20261229110000 lets an active IT admin of THAT brokerage read the AI team tools switch
 * (get_org_ai_team_tools). Text checks on the generated files (supabase/tests/backlog-4276/gen_t6.py writes them;
 * `gen_t6.py check`, `selftest` and the negative control run in CI). The runtime controls are the rolled-back calls
 * harness-4276t6-s0-structure.sql and harness-4276t6-controls-1.sql (written, not sent).
 *
 * What must hold: the getter differs from 20261220180000's only in its role line (admin or it_admin) and that line's
 * note; the five answer keys the portal's parser requires are unchanged; the setter is not written (it still refuses an IT
 * admin); grants: REVOKE ALL from every API role, EXECUTE to authenticated only; the rollback restores the old statement.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = join(__dirname, '..', '..', '..');
const read = (p: string) => readFileSync(join(REPO, p), 'utf8').replace(/\r\n?/g, '\n');
const V = '20261229110000';
const MIG = read(`supabase/migrations/${V}_backlog_4276_it_admin_switch_read.sql`);
const OLD = read('supabase/migrations/20261220180000_backlog_4276_team_switch_read.sql');
const RB = read(`supabase/tests/backlog-4276/rollback-${V}.sql`);

function stmt(text: string, fn: string): string {
  const i = text.lastIndexOf(`CREATE OR REPLACE FUNCTION public.${fn}(`);
  if (i < 0) throw new Error(`${fn} not found`);
  const end = text.indexOf('\n$fn$;\n', i) + 7;
  let out = text.slice(i, end);
  for (const line of text.slice(end).split('\n')) {
    if (line.startsWith('REVOKE ') || line.startsWith('GRANT ')) out += `${line}\n`;
    else break;
  }
  return out;
}

const NEW_GETTER = stmt(MIG, 'get_org_ai_team_tools');
const OLD_GETTER = stmt(OLD, 'get_org_ai_team_tools');

describe('20261229110000: IT admins read the switch', () => {
  it('the member check admits admin or it_admin, and nothing else changed in the getter but that line and its note', () => {
    const oldLines = OLD_GETTER.split('\n');
    const newLines = NEW_GETTER.split('\n');
    const removed = oldLines.filter((l) => !newLines.includes(l));
    const added = newLines.filter((l) => !oldLines.includes(l));
    expect(removed.map((l) => l.trim())).toEqual([
      "-- the setter's member check (set_org_ai_team_tools, 20261220150000), byte for byte",
      "AND m.role = 'admin'                                                         /*SET:admin*/",
    ]);
    expect(added.filter((l) => !l.trim().startsWith('--')).map((l) => l.trim())).toEqual([
      "AND m.role IN ('admin', 'it_admin')                                          /*GET:admin_or_it_admin*/",
    ]);
    expect(NEW_GETTER).not.toMatch(/'broker'|'agent'/);
    // the other member terms stay: this organization, active licence, not a personal organization
    expect(NEW_GETTER).toContain('WHERE m.organization_id = p_org');
    expect(NEW_GETTER).toContain("AND m.license_status = 'active'");
    expect(NEW_GETTER).toContain('AND o.personal_owner_user_id IS NULL) THEN');
  });

  it('the answer keys are the five the portal parser accepts', () => {
    for (const k of ["'ok', true", "'team_tools_enabled'", "'plan_allows'", "'updated_by'", "'updated_at'"]) {
      expect(NEW_GETTER).toContain(k);
    }
  });

  it('the setter is not written; it stays pinned before and after', () => {
    expect(MIG).not.toContain('FUNCTION public.set_org_ai_team_tools(');
    expect(MIG.match(/cd24338598397e6ec644ccb315ca30a3/g)?.length).toBe(2);
    expect(MIG.match(/CREATE OR REPLACE FUNCTION/g)?.length).toBe(1);
  });

  it('grants: REVOKE ALL from every API role, then EXECUTE to authenticated only; SECURITY DEFINER, empty search_path', () => {
    expect(NEW_GETTER.split('\n').filter((l) => l.startsWith('REVOKE ') || l.startsWith('GRANT '))).toEqual([
      'REVOKE ALL ON FUNCTION public.get_org_ai_team_tools(uuid) FROM PUBLIC, anon, authenticated, service_role;',
      'GRANT EXECUTE ON FUNCTION public.get_org_ai_team_tools(uuid) TO authenticated;',
    ]);
    expect(NEW_GETTER).toContain("STABLE SECURITY DEFINER SET search_path = ''");
  });

  it('the pre-check pins the getter at 20261220180000 and the rollback restores that statement byte for byte', () => {
    const pre = MIG.slice(MIG.indexOf('DO $pre4276t6$'), MIG.indexOf('$pre4276t6$;'));
    expect(pre).toContain("('public.get_org_ai_team_tools(uuid)', '71a83e5ededd57137f7c415ea98e9813')");
    expect(RB.split(OLD_GETTER).length - 1).toBe(1);
    expect(RB.indexOf('$pre4276t6rb$;')).toBeLessThan(RB.indexOf(OLD_GETTER));
  });
});
