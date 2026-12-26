// @vitest-environment jsdom

/**
 * BACKLOG-4275: the plan editor shows no note on the attachment-storage row. The note returns, with its test, when the
 * cloud erase job is switched on (git history of this file and of FeatureToggleList.tsx). Real FeatureToggleList; the
 * definition is the row migration 20261221100000 inserts. Identifiers are placeholders.
 * Control: the VALUE_NOTES entry put back -> red.
 */

import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/admin-queries', () => ({ updatePlanFeature: vi.fn() }));

import { FeatureToggleList } from '@/app/dashboard/plans/components/FeatureToggleList';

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
  it('is not shown on the storage row', () => {
    render(
      <FeatureToggleList planId="p1" planTier="team" features={[row(STORAGE), row(OTHER)]} allFeatures={[STORAGE, OTHER]} dependencies={[]} canManage />,
    );
    expect(screen.getByText('cloud_file_quota_mb')).toBeTruthy();
    expect(screen.queryByText(/If you lower this/)).toBeNull();
  });
});
