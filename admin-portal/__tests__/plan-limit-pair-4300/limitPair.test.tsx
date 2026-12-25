// @vitest-environment jsdom

/**
 * BACKLOG-4300 — the transaction limit and its Unlimited switch are one row on the plan
 * page. Replaces the BACKLOG-4149 cap note. Real FeatureToggleList; the two definitions
 * and their plan values are transcribed from the live rows (read-only, 2026-12-24).
 * Identifiers are placeholders.
 *
 * Controls: number left enabled while Unlimited is on -> "greys the number" red; value
 * cleared when Unlimited turns on -> "greys the number" and "sends only" red.
 */

import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { updatePlanFeature } = vi.hoisted(() => ({ updatePlanFeature: vi.fn() }));
vi.mock('@/lib/admin-queries', () => ({ updatePlanFeature }));

import { FeatureToggleList } from '@/app/dashboard/plans/components/FeatureToggleList';

const LIMIT = {
  id: 'fd-limit', key: 'max_transaction_size', name: 'Max Transaction Size',
  description: 'Maximum number of transactions per organization',
  category: 'compliance', value_type: 'integer', default_value: '10', min_tier: null as string | null,
  created_at: '2026-01-01',
};
const UNLIMITED = {
  ...LIMIT, id: 'fd-unl', key: 'unlimited_transactions', name: 'Unlimited transactions',
  description: 'Exports any transaction without an unlock or a credit. Off unless a plan or an organization override turns it on (BACKLOG-3675).',
  category: 'export', value_type: 'boolean', default_value: 'false',
};
const plain = (key: string, category: string) => ({
  ...UNLIMITED, id: `fd-${key}`, key, name: key, description: 'Other feature', category,
});
const AUDIT = plain('audit_log', 'compliance');
const PDF = plain('pdf_export', 'export');

const row = (def: typeof LIMIT, enabled: boolean, value: string) => ({
  id: `pf-${def.id}`, plan_id: 'p1', feature_id: def.id, enabled, value, feature_definitions: def,
});

function renderPlan(
  unlimitedOn: boolean,
  { unlimited = UNLIMITED, limitEnabled = true, dependencies = [] as Array<{ feature_key: string; depends_on_key: string }> } = {},
) {
  return render(
    <FeatureToggleList
      planId="p1"
      planTier="team"
      features={[row(LIMIT, limitEnabled, '100'), row(unlimited, unlimitedOn, String(unlimitedOn))]}
      allFeatures={[LIMIT, AUDIT, unlimited, PDF]}
      dependencies={dependencies}
      canManage
    />,
  );
}
const number = () => screen.getByRole('spinbutton') as HTMLInputElement;
const unlimitedSwitch = () => screen.getByRole('switch', { name: 'Unlimited' }) as HTMLButtonElement;
const search = (value: string) => fireEvent.change(screen.getByLabelText('Search features'), { target: { value } });
async function save() {
  fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
  const buttons = screen.getAllByRole('button', { name: 'Save Changes' });
  fireEvent.click(buttons[buttons.length - 1]);
  await waitFor(() => expect(screen.getByText('Changes saved')).toBeTruthy());
}

beforeEach(() => updatePlanFeature.mockReset().mockResolvedValue({ error: null }));
afterEach(cleanup);

describe('transaction limit and Unlimited as one row (BACKLOG-4300)', () => {
  it('renders the pair once, on the limit row, without the old row or note', () => {
    renderPlan(true);
    expect(screen.getAllByRole('switch')).toHaveLength(3);
    const limitRow = screen.getByText('max_transaction_size').closest('div[class*="px-6"]')!;
    expect(limitRow.contains(unlimitedSwitch())).toBe(true);
    expect(limitRow.querySelectorAll('[role="switch"]')).toHaveLength(1);
    expect(screen.queryByText('unlimited_transactions')).toBeNull();
    expect(screen.queryByText(/^Not applied while/)).toBeNull();
  });

  it.each([true, false])('shows what Unlimited does on the row, with Unlimited on = %s', (on) => {
    renderPlan(on);
    const limitRow = screen.getByText('max_transaction_size').closest('div[class*="px-6"]')!;
    expect(limitRow.contains(screen.getByText(UNLIMITED.description))).toBe(true);
  });

  it('greys the number while Unlimited is on, keeps its value, and gives it back when off', () => {
    renderPlan(false);
    expect(number().disabled).toBe(false);
    fireEvent.change(number(), { target: { value: '250' } });
    fireEvent.click(unlimitedSwitch());
    expect(unlimitedSwitch().getAttribute('aria-checked')).toBe('true');
    expect(number().disabled).toBe(true);
    expect(number().value).toBe('250');
    fireEvent.click(unlimitedSwitch());
    expect(number().disabled).toBe(false);
    expect(number().value).toBe('250');
  });

  it('the number is editable with Unlimited off even when the limit row itself is stored as off', () => {
    renderPlan(false, { limitEnabled: false });
    expect(number().disabled).toBe(false);
  });

  it('sends only Unlimited when only the switch changed', async () => {
    renderPlan(false);
    fireEvent.click(unlimitedSwitch());
    await save();
    expect(updatePlanFeature.mock.calls).toEqual([['p1', 'fd-unl', true, 'false']]);
  });

  it('sends one call for each when both changed', async () => {
    renderPlan(true);
    fireEvent.click(unlimitedSwitch());
    fireEvent.change(number(), { target: { value: '50' } });
    await save();
    expect(updatePlanFeature.mock.calls).toEqual([
      ['p1', 'fd-unl', false, 'true'],
      ['p1', 'fd-limit', true, '50'],
    ]);
  });

  it('a tier-locked Unlimited locks the switch and leaves the number editable', () => {
    renderPlan(false, { unlimited: { ...UNLIMITED, min_tier: 'enterprise' } });
    expect(unlimitedSwitch().disabled).toBe(true);
    expect(screen.getByText('Enterprise+')).toBeTruthy();
    expect(number().disabled).toBe(false);
  });

  it('Unlimited still asks before turning on a feature it depends on', () => {
    renderPlan(false, { dependencies: [{ feature_key: 'unlimited_transactions', depends_on_key: 'pdf_export' }] });
    fireEvent.click(unlimitedSwitch());
    expect(screen.getByText('Enable Required Dependencies')).toBeTruthy();
    expect(unlimitedSwitch().getAttribute('aria-checked')).toBe('false');
  });

  it.each(['unlimited', 'unlimited_transactions', 'without an unlock', 'max_transaction_size', 'Max Transaction'])(
    'search finds the row by "%s" and counts it once',
    (query) => {
      renderPlan(false);
      search(query);
      expect(screen.getAllByRole('switch')).toEqual([unlimitedSwitch()]);
      expect(screen.getByText('Showing 1 of 3 features')).toBeTruthy();
    },
  );

  it('Select All in either category leaves the pair alone', async () => {
    renderPlan(false, { limitEnabled: false });
    screen.getAllByRole('button', { name: 'Select All' }).forEach((b) => fireEvent.click(b));
    expect(screen.getAllByRole('button', { name: 'Deselect All' })).toHaveLength(2);
    expect(unlimitedSwitch().getAttribute('aria-checked')).toBe('false');
    await save();
    expect(updatePlanFeature.mock.calls.map((c) => c[1]).sort()).toEqual(['fd-audit_log', 'fd-pdf_export']);
  });
});
