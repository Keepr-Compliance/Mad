// @vitest-environment jsdom

/**
 * BACKLOG-4299 — the search box on a plan's feature list. Real FeatureToggleList and
 * SearchInput; the save call is captured. Fixture ids are placeholders.
 *
 * Control: handleSave sending only the shown features -> "still saved" red.
 */

import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { updatePlanFeature } = vi.hoisted(() => ({ updatePlanFeature: vi.fn() }));
vi.mock('@/lib/admin-queries', () => ({ updatePlanFeature }));

import { FeatureToggleList } from '@/app/dashboard/plans/components/FeatureToggleList';

const def = (key: string, name: string, category: string) => ({
  id: `fd-${key}`, key, name, description: null, category, value_type: 'boolean',
  default_value: 'false', min_tier: null, created_at: '2026-01-01',
});
const DEFS = [
  def('team_insights', 'Reports', 'access'),
  def('sso_login', 'Single Sign-On', 'access'),
  def('email_sync', 'Email Sync', 'sync'),
  def('broker_text_view', 'Text View', 'export'),
  def('desktop_text_export', 'Text Export', 'export'),
];

function renderList(dependencies: Array<{ feature_key: string; depends_on_key: string }> = []) {
  return render(
    <FeatureToggleList planId="p1" planTier="team" features={[]} allFeatures={DEFS} dependencies={dependencies} canManage />,
  );
}
const box = () => screen.getByLabelText('Search features') as HTMLInputElement;
const search = (value: string) => fireEvent.change(box(), { target: { value } });
const switchFor = (key: string) =>
  screen.getByText(key).closest('div[class*="px-6"]')!.querySelector('[role="switch"]') as HTMLButtonElement;
const headings = () => screen.getAllByRole('heading').map((h) => h.textContent);

beforeEach(() => updatePlanFeature.mockReset().mockResolvedValue({ error: null }));
afterEach(cleanup);

describe('plan feature search (BACKLOG-4299)', () => {
  it('filters as you type and drops empty categories and sub-groups', () => {
    renderList();
    expect(headings()).toEqual(['Sync', 'Export', 'Broker Portal', 'Desktop App', 'access']);
    expect(screen.queryByText(/^Showing/)).toBeNull();

    search('desktop_text');
    expect(headings()).toEqual(['Export', 'Desktop App']);
    expect(screen.getAllByRole('switch')).toHaveLength(1);
    expect(screen.getByText('Showing 1 of 5 features').getAttribute('aria-live')).toBe('polite');
  });

  it('says so when nothing matches', () => {
    renderList();
    search('zzz');
    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    expect(screen.getByText('No features match your search.')).toBeTruthy();
    expect(screen.getByText('Showing 0 of 5 features')).toBeTruthy();
  });

  it('the clear button and Escape both restore the full list', () => {
    renderList();
    expect(screen.queryByRole('button', { name: 'Clear search' })).toBeNull();
    search('reports');
    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(box().value).toBe('');
    expect(document.activeElement).toBe(box());
    expect(screen.getAllByRole('switch')).toHaveLength(5);

    search('reports');
    fireEvent.keyDown(box(), { key: 'Escape' });
    expect(box().value).toBe('');
    expect(screen.getAllByRole('switch')).toHaveLength(5);
  });

  it('a change hidden by the search is still unsaved and still saved', async () => {
    renderList();
    fireEvent.click(switchFor('team_insights'));
    search('email');
    expect(screen.queryByText('team_insights')).toBeNull();
    expect(screen.getByText('Unsaved changes')).toBeTruthy();
    fireEvent.click(switchFor('email_sync'));

    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
    const saveButtons = screen.getAllByRole('button', { name: 'Save Changes' });
    fireEvent.click(saveButtons[saveButtons.length - 1]);
    await waitFor(() => expect(screen.getByText('Changes saved')).toBeTruthy());
    expect(updatePlanFeature.mock.calls).toEqual([
      ['p1', 'fd-team_insights', true, 'false'],
      ['p1', 'fd-email_sync', true, 'false'],
    ]);
  });

  it('a dependency confirmation names a feature the search hides', () => {
    renderList([{ feature_key: 'team_insights', depends_on_key: 'email_sync' }]);
    search('team_insights');
    expect(screen.queryByText('email_sync')).toBeNull();
    fireEvent.click(switchFor('team_insights'));
    expect(screen.getByText('Enable Required Dependencies')).toBeTruthy();
    expect(screen.getByText('Email Sync', { selector: 'li' })).toBeTruthy();
  });

  it('Select All is off, with a reason, while searching and works again after clearing', () => {
    renderList();
    search('reports');
    const button = screen.getByRole('button', { name: 'Select All' }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(button.title).toBe('Clear the search to select all');
    fireEvent.click(button);
    expect(switchFor('team_insights').getAttribute('aria-checked')).toBe('false');

    search('');
    const all = screen.getAllByRole('button', { name: 'Select All' }) as HTMLButtonElement[];
    expect(all.every((b) => !b.disabled && !b.title)).toBe(true);
    fireEvent.click(all[all.length - 1]);
    expect(switchFor('team_insights').getAttribute('aria-checked')).toBe('true');
    expect(switchFor('sso_login').getAttribute('aria-checked')).toBe('true');
  });
});
