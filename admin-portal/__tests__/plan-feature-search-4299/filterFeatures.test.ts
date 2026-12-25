/**
 * BACKLOG-4299 — the pure filter behind the plan page's feature search.
 *
 * Control: drop `fd.key` from the searched text -> "matches the key" red.
 */

import { describe, expect, it } from 'vitest';
import { filterFeatures, isFeatureSearchActive } from '@/lib/plan-feature-search';

const f = (key: string, name: string, description: string | null, category: string) => ({ key, name, description, category });
const FEATURES = [
  f('team_insights', 'Reports', 'Charts for the whole office', 'access'),
  f('sso_login', 'Single Sign-On', null, 'access'),
  f('email_sync', 'Email Sync', 'Import mail from Outlook', 'sync'),
  f('desktop_email_export', 'Email Export', 'Save mail as PDF', 'export'),
];
const keys = (query: string) => filterFeatures(FEATURES, query).map((fd) => fd.key);

describe('filterFeatures (BACKLOG-4299)', () => {
  it('matches the name', () => expect(keys('Reports')).toEqual(['team_insights']));
  // "sso_" is in no name, description or category.
  it('matches the key', () => expect(keys('sso_')).toEqual(['sso_login']));
  it('matches the description', () => expect(keys('outlook')).toEqual(['email_sync']));
  it('matches the category', () => expect(keys('access')).toEqual(['team_insights', 'sso_login']));
  it('ignores case', () => expect(keys('rEPORTS')).toEqual(['team_insights']));
  it('trims and collapses whitespace', () => expect(keys('  email   sync ')).toEqual(['email_sync']));
  it('needs every word, in any field and order', () => {
    expect(keys('mail pdf')).toEqual(['desktop_email_export']);
    expect(keys('reports outlook')).toEqual([]);
  });
  it('returns nothing when nothing matches', () => expect(keys('zzz')).toEqual([]));
  it('returns everything in order for an empty or blank query', () => {
    expect(filterFeatures(FEATURES, '')).toEqual(FEATURES);
    expect(filterFeatures(FEATURES, '   ')).toEqual(FEATURES);
    expect(isFeatureSearchActive('   ')).toBe(false);
  });
});
