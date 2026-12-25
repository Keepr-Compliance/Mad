// @vitest-environment jsdom

/**
 * BACKLOG-4275: the attachment-storage row of the plan editor says what lowering it does. Real FeatureToggleList; the
 * definition is the row migration 20261221100000 inserts. Identifiers are placeholders.
 * Control: the note removed from the row, or one word changed -> the first test red.
 */

import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/admin-queries', () => ({ updatePlanFeature: vi.fn() }));

import { FeatureToggleList } from '@/app/dashboard/plans/components/FeatureToggleList';

const NOTE =
  'If you lower this, people over the new limit lose their oldest online copies after 24 hours. Files on their computers stay.';
const STORAGE = {
  id: 'fd-storage', key: 'cloud_file_quota_mb', name: 'Attachment storage (MB)',
  description: 'Attachment storage per person in MB, read by public._cloud_file_quota_mb (BACKLOG-4275). An organization override value wins over the plan value; a missing, malformed or negative value reads as the default.',
  category: 'sync', value_type: 'integer', default_value: '5120', min_tier: null as string | null, created_at: '2026-01-01',
};
const OTHER = { ...STORAGE, id: 'fd-other', key: 'max_transaction_size', name: 'Max Transaction Size', description: 'Other limit' };
const row = (def: typeof STORAGE) => ({
  id: `pf-${def.id}`, plan_id: 'p1', feature_id: def.id, enabled: true, value: def.default_value, feature_definitions: def,
});

afterEach(cleanup);

describe('attachment storage note (BACKLOG-4275)', () => {
  it('shows the approved wording once, on the storage row only', () => {
    render(
      <FeatureToggleList planId="p1" planTier="team" features={[row(STORAGE), row(OTHER)]} allFeatures={[STORAGE, OTHER]} dependencies={[]} canManage />,
    );
    const note = screen.getByText(NOTE);
    const storageRow = screen.getByText('cloud_file_quota_mb').closest('div[class*="px-6"]')!;
    const otherRow = screen.getByText('max_transaction_size').closest('div[class*="px-6"]')!;
    expect(storageRow.contains(note)).toBe(true);
    expect(otherRow.contains(note)).toBe(false);
  });

  it('shows nothing when the plan has no storage row', () => {
    render(<FeatureToggleList planId="p1" planTier="team" features={[row(OTHER)]} allFeatures={[OTHER]} dependencies={[]} canManage />);
    expect(screen.queryByText(NOTE)).toBeNull();
  });
});
