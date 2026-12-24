/**
 * The status colours of the Submissions list, table and phone card — BACKLOG-4295.
 *
 * Both pills are parts My deals uses too (components/submission/ListParts.tsx), so a change made for My deals can reach
 * this list. The REAL page; the mocks and rows are transcribed from ./list.test.tsx, whose suite checks the words only.
 */

import { render, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import React from 'react';
import { FIXTURE_BROKERAGE_ORG_ID, createPostgrestEmulator, type Row } from '../helpers/postgrestEmulator';
import { submissionRow } from '../helpers/submissionRows';
import { ORG_WITHOUT_PLAN_FEATURES, withFeature } from '../fixtures/orgFeatures';

const mockEmulator = createPostgrestEmulator();

jest.mock('@/lib/impersonation-guards', () => ({
  getDataClient: jest.fn(async () => ({
    client: { from: (t: string) => mockEmulator.from(t) },
    impersonation: null,
    organizationId: null,
  })),
  getTargetOrganizationId: (id: string | null) => id || undefined,
}));
jest.mock('@/lib/feature-gate', () => {
  const actual = jest.requireActual('@/lib/feature-gate');
  return {
    ...actual,
    getOrgFeatures: jest.fn(async (orgId: string) =>
      withFeature({ ...ORG_WITHOUT_PLAN_FEATURES, org_id: orgId }, 'broker_portal_access', true)
    ),
  };
});
jest.mock('@/lib/auth/portalAccess', () => ({ requireFullPortalAccess: jest.fn(async () => ({ ok: true })) }));
jest.mock('@/components/submission/SubmissionListClient', () => ({
  SubmissionListClient: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
jest.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Error(`redirect:${to}`);
  },
  usePathname: () => '/dashboard/submissions',
  useRouter: () => ({ push: jest.fn(), refresh: jest.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

import SubmissionsPage from '@/app/dashboard/submissions/page';

const AGENT = '00000000-0000-4000-8000-0000003904a1'; // pii-allow-uuid: invented fixture id
const IDS = [
  '00000000-0000-4000-8000-000000390401', // pii-allow-uuid: invented fixture id
  '00000000-0000-4000-8000-000000390402', // pii-allow-uuid: invented fixture id
  '00000000-0000-4000-8000-000000390403', // pii-allow-uuid: invented fixture id
];
const STATUSES: [status: string, label: string, colour: string][] = [
  ['submitted', 'Submitted', 'bg-blue-100 text-blue-800'],
  ['needs_changes', 'Needs Changes', 'bg-orange-100 text-orange-800'],
  ['approved', 'Approved', 'bg-green-100 text-green-800'],
];

it('each status keeps its colour, in the table and on the phone cards', async () => {
  mockEmulator.reset();
  mockEmulator.set({
    rows: {
      transaction_submissions: STATUSES.map(
        ([status], i): Row => ({
          ...submissionRow({
            id: IDS[i],
            organizationId: FIXTURE_BROKERAGE_ORG_ID,
            submittedBy: AGENT,
            status,
            parentSubmissionId: null,
            createdAt: `2026-09-0${3 - i}T00:00:00Z`,
            address: `${i + 1} Example Rd, Fixture City, CA 90000, USA`,
          }),
          version: 1,
        })
      ),
    },
  });
  render(await SubmissionsPage({ searchParams: Promise.resolve({}) }));
  const table = document.querySelector('tbody') as HTMLElement;
  const cards = document.querySelector('[data-slot=submission-cards]') as HTMLElement;
  for (const [, label, colour] of STATUSES) {
    expect(within(table).getByText(label).className).toContain(colour);
    expect(within(cards).getByText(label).className).toContain(colour);
  }
});
